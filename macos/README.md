# Buildly Code for Mac — first native client

SwiftUI manages the window, repository picker, recent repositories, notifications, and backend lifecycle. WKWebView embeds the Buildly Code UI, including model settings, approval controls, cancellation, and retained diffs. Agent execution remains in the Python backend.

## Install and connect

Open `dist/macos/buildly-code-0.5.0-arm64.pkg` and install into `/Applications`. Launch **Buildly Code**, choose a Git repository with an initial commit, and open **Model Settings**. For Alderaan, select Ollama, enter `http://alderaan.home:11434`, and choose `qwen3.5:9b`. Save settings and test the connection. Model settings are per workspace.

On macOS versions with local-network privacy, allow **Buildly Code** access when prompted. If model discovery fails, use **Help → Local Network Access…** and enable the app in System Settings. Permissions granted to Terminal do not automatically grant access to the Finder-launched app. The app does not change privacy settings for you.

Python, the native OpenCode executable, and local Git commands are inside the app bundle. Homebrew, npm, and a separate Python installation are not required to launch the app or its backend. Model weights are not included. Your projects still need their own language toolchains and dependencies; Python test actions prefer the repository's `.venv/bin/python`.

The current installer is built for **Apple Silicon**, targeting **macOS 13+**. Actual validation is on this development Mac; older macOS and Intel are not yet validated. Build on an Intel Mac to create an x86_64 installer. This is not a universal binary.

## Build one installer

Build prerequisites: Xcode command-line tools with Swift, uv, npm, and network access. No third-party Swift packages are used.

```sh
macos/scripts/build-installer.sh
```

The script creates a standalone Python backend with PyInstaller, builds SwiftUI, embeds the exact OpenCode version, compiles Git with a macOS 13 deployment target, collects licenses/source, signs the app, and creates the product installer and SHA-256 file. Build logs are under `build/macos-*.log`. The build downloads portable CPython 3.12.13 through uv and isolates dependencies in `build/macos-portable-venv`. A Mach-O audit rejects newer deployment targets, external Homebrew/library references, or symlinks escaping the app.

Git is built without HTTP transports or Perl/Tcl helpers. Its GPL license, matching source archive, and build recipe are included in the app. No root helper, launch daemon, login item, or external service is installed. Removing the app removes the bundled backend; project `.bb` history/worktrees are retained.

## Signing and distribution

By default, the build uses an ad-hoc app signature and an unsigned installer for local development. An Apple Development identity can be used for local testing and stable app identity. Neither is a notarized public release.

For distribution, supply **Developer ID Application** and **Developer ID Installer** identities, plus a configured notarytool keychain profile:

```sh
MACOS_SIGN_ID='Developer ID Application: Your Name (TEAMID)' \
MACOS_INSTALLER_SIGN_ID='Developer ID Installer: Your Name (TEAMID)' \
MACOS_NOTARY_PROFILE='bb-code-notary' \
macos/scripts/build-installer.sh
```

The current machine has development/distribution identities but no Developer ID signing identities. Public release signing and notarization therefore remain a release prerequisite. Do not disable Gatekeeper to distribute this build.

## Lifecycle and local API

The shell directly launches `Contents/Resources/backend/buildly-code-backend --desktop --workspace PATH`. The backend binds an OS-assigned loopback port and sends one JSON readiness record over stdout. All desktop HTTP routes require the ephemeral HttpOnly cookie, and mutations also require the existing CSRF token. WKWebView uses an ephemeral data store and confines navigation to that backend's origin; external links open in the default browser.

The shell owns the backend's stdin pipe. Quit or owner death closes that pipe, stops managed agents, and shuts down the server. Subprocess supervisors also stop their private agent runtimes if the backend dies. Switching repositories stops the previous backend; active runs require confirmation first. Tokens are not written to disk during normal use. Logs: `~/Library/Logs/Buildly Code/desktop-backend.log`.

## Verification

```sh
.venv/bin/python -m pytest -q
pkgutil --expand-full dist/macos/buildly-code-0.5.0-arm64.pkg /tmp/bb-code-expanded
python3 macos/scripts/smoke-test.py \
  "/tmp/bb-code-expanded/buildly-code-component.pkg/Payload/Buildly Code.app" \
  --ollama http://alderaan.home:11434
```

The package smoke test runs with a minimal PATH, checks bundled tools/assets/authentication, and optionally uses a disposable calculator repository with real Alderaan inference. It approves only the calculator edit and exact test command, verifies a failed test becomes a passing test, checks the original checkout is unchanged, cancels a second run, and verifies clean owner-disconnect shutdown. It does not send your project to the model.

To test the Finder-launched shell and its owned backend against Alderaan, close other Buildly Code instances and add `--native --report-dir dist/macos/test-results` to the smoke-test command. This launches the extracted app through LaunchServices, checks the real WKWebView and model discovery, performs the same approved coding workflow, and quits normally. Native tests require a logged-in GUI session and granted local-network access. An Apple-issued development identity can be selected with `MACOS_SIGN_ID` for local validation.

For a real native WebKit check, launch the app with `--workspace /path/to/disposable/repo --ui-smoke-output /tmp/bb-code-ui.json`. This opt-in diagnostic opens Model Settings, reports actual model-discovery success, and saves an app-content PNG alongside the JSON. It does not submit tasks or approve tools. The additional QA-only `--connection-file /tmp/connection.json` option writes the ephemeral backend connection with mode 0600; never use that option in a normal launcher or share its contents.

Sources: [PyInstaller macOS packaging](https://pyinstaller.org/en/stable/feature-notes.html), [Apple local-network privacy](https://developer.apple.com/documentation/technotes/tn3179-understanding-local-network-privacy).

The installer also installs `/usr/local/bin/bcode`. `bcode /path/to/project` sends an open-folder event to the native app, including when it is already running. `--web` serves a browser workspace; `--cli` opens a terminal command loop. Commands after `--` run directly in the selected project. The Dock icon uses the approved Buster artwork with the bcode wordmark.

## Release updates

The native app's **Check for Updates…** menu checks `Buildly-Marketplace/bb-code` releases. Checks and downloads default to automatic, with six-hour checks while the app is open. Verified packages are cached; installation is user-confirmed and blocked by active runs or unsaved edits. See [release-updates.md](../devdocs/guides/release-updates.md) for release asset naming, signing secrets, workflow setup, and tests.
