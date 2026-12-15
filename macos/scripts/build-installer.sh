#!/bin/bash
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
cd "$ROOT"
ARCH=$(uname -m)
case "$ARCH" in arm64) NPM_ARCH=arm64;; x86_64) NPM_ARCH=x64;; *) echo "Unsupported architecture: $ARCH"; exit 1;; esac
export MACOSX_DEPLOYMENT_TARGET=13.0
BUILD="$ROOT/build"
OUT="$ROOT/dist/macos"
APP="$OUT/Buildly Code.app"
RES="$APP/Contents/Resources"
VENV="$BUILD/macos-portable-venv"
export UV_PYTHON_INSTALL_DIR="$BUILD/macos-python"
uv python install --no-bin 3.12.13
PYTHON_BIN=$(uv python find --managed-python 3.12.13)
VERSION=$("$PYTHON_BIN" ops/release-version.py)
GIT_VERSION=2.56.1
GIT_SHA=f0b0bf89264b9bd2e1c640363e7529643989da76281600473c50745cd34a607f
GIT_SRC="$BUILD/macos-downloads/git-$GIT_VERSION"
SIGN_ID=${MACOS_SIGN_ID:--}
mkdir -p "$BUILD/macos-downloads" "$OUT"
# A moved checkout can leave executable entry points with a broken Python symlink.
if [ -d "$VENV" ] && [ ! -x "$VENV/bin/python" ]; then
    mv "$VENV" "$(mktemp -d "$BUILD/previous-venv.XXXXXXXX")/venv"
fi
if ! "$VENV/bin/python" -m PyInstaller --version >/dev/null 2>&1; then
    "$PYTHON_BIN" -m venv "$VENV"
    "$VENV/bin/python" -m pip install 'pyinstaller==6.22.3'
fi
"$VENV/bin/python" -m pip install "$ROOT"
if [ ! -f "$GIT_SRC.tar.xz" ]; then
    curl --fail --location "https://www.kernel.org/pub/software/scm/git/git-$GIT_VERSION.tar.xz" -o "$GIT_SRC.tar.xz"
fi
printf '%s  %s\n' "$GIT_SHA" "$GIT_SRC.tar.xz" | shasum -a 256 --check
if [ ! -d "$GIT_SRC" ]; then tar -xf "$GIT_SRC.tar.xz" -C "$BUILD/macos-downloads"; fi
# Rebuild with a macOS 13 deployment target; use Git's C implementation.
if [ ! -f "$GIT_SRC/.bb-macos13-c-build" ]; then
make -C "$GIT_SRC" clean > "$BUILD/macos-git.log" 2>&1
make -C "$GIT_SRC" -j8 NO_RUST=YesPlease NO_GETTEXT=YesPlease NO_TCLTK=YesPlease NO_PERL=YesPlease NO_PYTHON=YesPlease NO_EXPAT=YesPlease NO_CURL=YesPlease git >> "$BUILD/macos-git.log" 2>&1
touch "$GIT_SRC/.bb-macos13-c-build"
fi
npm install --prefix "$BUILD/macos-runtime" --ignore-scripts --no-audit --no-fund "opencode-ai@1.2.27"
swift build --package-path macos -c release
"$VENV/bin/python" -m PyInstaller --noconfirm --clean --onedir --name buildly-code-backend --paths "$ROOT" --collect-all bb_code --hidden-import keyring.backends.macOS --hidden-import bb_code.desktop --hidden-import bb_code.labs_mcp --hidden-import bb_code.model_prepare --hidden-import bb_code.process_guard --distpath "$BUILD/macos-frozen" --workpath "$BUILD/macos-pyinstaller" --specpath "$BUILD" macos/backend_entry.py > "$BUILD/macos-freeze.log" 2>&1
# OUT is an owned build-artifact directory, never a source or installed application.
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$RES/tools" "$RES/git-templates" "$RES/licenses"
cp macos/.build/release/BuildlyCode "$APP/Contents/MacOS/BuildlyCode"
cp macos/Info.plist "$APP/Contents/Info.plist"
cp bb_code/static/buster-logo.png "$RES/BusterLogo.png"
cp -R "$BUILD/macos-frozen/buildly-code-backend" "$RES/backend"
cp "$GIT_SRC/git" "$RES/tools/git"
cp "$BUILD/macos-runtime/node_modules/opencode-darwin-$NPM_ARCH/bin/opencode" "$RES/tools/opencode"
cp LICENSE "$RES/licenses/Buildly-Code-LICENSE"
cp "$BUILD/macos-runtime/node_modules/opencode-ai/LICENSE" "$RES/licenses/OpenCode-LICENSE"
cp "$GIT_SRC/COPYING" "$RES/licenses/Git-COPYING"
cp "$GIT_SRC.tar.xz" "$RES/licenses/"
# Include the exact build recipe with Git's corresponding source.
cp macos/scripts/build-installer.sh "$RES/licenses/"
cp "$BUILD/macos-runtime/package-lock.json" "$RES/licenses/runtime-package-lock.json"
cp macos/THIRD-PARTY.md "$RES/licenses/"
"$VENV/bin/python" macos/scripts/collect-licenses.py "$RES/licenses/python"
"$VENV/bin/python" macos/scripts/collect-python-licenses.py "$RES/licenses/python-standalone"
mkdir -p "$BUILD/AppIcon.iconset"
for size in 16 32 128 256 512; do
    sips -z "$size" "$size" assets/branding/bcode-app-icon.png --out "$BUILD/AppIcon.iconset/icon_${size}x${size}.png" >/dev/null
    double=$((size * 2))
    sips -z "$double" "$double" assets/branding/bcode-app-icon.png --out "$BUILD/AppIcon.iconset/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$BUILD/AppIcon.iconset" -o "$RES/AppIcon.icns"
"$VENV/bin/python" macos/scripts/audit-bundle.py "$APP" "$ARCH"
# Sign nested Mach-O objects first. Ad-hoc signing is the local-development default.
"$VENV/bin/python" macos/scripts/sign-bundle.py "$APP" "$SIGN_ID"
codesign --verify --deep --strict "$APP"
pkgbuild --component "$APP" --install-location /Applications --identifier com.buildly.code --version ${VERSION} "$BUILD/buildly-code-component.pkg"
mkdir -p "$BUILD/bcode-cli-root/usr/local/bin"
cat > "$BUILD/bcode-cli-root/usr/local/bin/bcode" <<'LAUNCHER'
#!/bin/sh
exec "/Applications/Buildly Code.app/Contents/Resources/backend/buildly-code-backend" --bcode "$@"
LAUNCHER
chmod 755 "$BUILD/bcode-cli-root/usr/local/bin/bcode"
pkgbuild --root "$BUILD/bcode-cli-root" --install-location / --identifier com.buildly.code.cli --version ${VERSION} "$BUILD/buildly-code-cli.pkg"
cat > "$BUILD/buildly-code-distribution.xml" <<XML
<installer-gui-script minSpecVersion="2">
<title>Buildly Code ${VERSION}</title>
<options customize="never" require-scripts="false" hostArchitectures="$ARCH"/>
<allowed-os-versions><os-version min="13.0"/></allowed-os-versions>
<domains enable_localSystem="true" enable_currentUserHome="false" enable_anywhere="false"/>
<choices-outline><line choice="default"/><line choice="cli"/></choices-outline>
<choice id="default" visible="false"><pkg-ref id="com.buildly.code"/></choice>
<choice id="cli" visible="false"><pkg-ref id="com.buildly.code.cli"/></choice>
<pkg-ref id="com.buildly.code.cli" version="${VERSION}">buildly-code-cli.pkg</pkg-ref>
<pkg-ref id="com.buildly.code" version="${VERSION}">buildly-code-component.pkg</pkg-ref>
</installer-gui-script>
XML
PKG="$OUT/buildly-code-${VERSION}-$ARCH.pkg"
productbuild --distribution "$BUILD/buildly-code-distribution.xml" --package-path "$BUILD" "$PKG"
if [ -n "${MACOS_INSTALLER_SIGN_ID:-}" ]; then
    productsign --sign "$MACOS_INSTALLER_SIGN_ID" "$PKG" "$OUT/signed.pkg"
    mv "$OUT/signed.pkg" "$PKG"
fi
if [ -n "${MACOS_NOTARY_PROFILE:-}" ]; then
    if [ -n "${MACOS_NOTARY_KEYCHAIN:-}" ]; then
        xcrun notarytool submit "$PKG" --keychain-profile "$MACOS_NOTARY_PROFILE" --keychain "$MACOS_NOTARY_KEYCHAIN" --wait
    else
        xcrun notarytool submit "$PKG" --keychain-profile "$MACOS_NOTARY_PROFILE" --wait
    fi
    xcrun stapler staple "$PKG"
fi
shasum -a 256 "$PKG" > "$PKG.sha256"
printf '\nBuilt %s\n' "$PKG"
