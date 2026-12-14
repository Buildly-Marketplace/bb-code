"""Validate release/package versions before building or publishing installers."""
from pathlib import Path
import argparse
import plistlib
import re
import tomllib


def release_version(root: Path, tag: str | None = None) -> str:
    version = tomllib.loads((root / 'pyproject.toml').read_text())['project']['version']
    if not re.fullmatch(r'(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)', version):
        raise ValueError('Use a stable major.minor.patch version for installer releases.')
    native = plistlib.loads((root / 'macos/Info.plist').read_bytes())['CFBundleShortVersionString']
    package = re.search(r'__version__\s*=\s*[\'"]([^\'"]+)', (root / 'bb_code/__init__.py').read_text())
    catalog = re.search(r'^version:\s*(\S+)', (root / 'BUILDLY.yaml').read_text(), re.MULTILINE)
    if not package or not catalog or {native, package[1], catalog[1], version} != {version}:
        raise ValueError('pyproject.toml, bb_code/__init__.py, macos/Info.plist, and BUILDLY.yaml versions must agree.')
    if tag is not None and tag not in {version, 'v' + version}:
        raise ValueError(f'Release tag must be v{version} (or {version}) for this checkout.')
    return version


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tag')
    args = parser.parse_args()
    try: print(release_version(Path(__file__).resolve().parents[1], args.tag))
    except ValueError as error: parser.exit(1, str(error) + '\n')
