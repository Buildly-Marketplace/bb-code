"""Retain dependency notices from the exact portable Python build."""
import hashlib
import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys

import requests

root = Path(__file__).resolve().parents[2]
target = Path(sys.argv[1])
target.mkdir(parents=True, exist_ok=True)
build = (Path(sys.base_prefix) / 'BUILD').read_text().strip()
version = platform.python_version()
arch = 'aarch64' if platform.machine() == 'arm64' else 'x86_64'
name = f'cpython-{version}+{build}-{arch}-apple-darwin-pgo+lto-full.tar.zst'
cache = root / 'build/macos-downloads'
archive = cache / name
receipt = archive.with_suffix('.json')
if receipt.exists():
    asset = json.loads(receipt.read_text())
else:
    response = requests.get(f'https://api.github.com/repos/astral-sh/python-build-standalone/releases/tags/{build}', timeout=30)
    response.raise_for_status()
    asset = next(a for a in response.json()['assets'] if a['name'] == name)
    receipt.write_text(json.dumps(asset, indent=2))
if not archive.exists():
    with requests.get(asset['browser_download_url'], stream=True, timeout=60) as response:
        response.raise_for_status()
        with archive.open('wb') as stream:
            shutil.copyfileobj(response.raw, stream)
digest = 'sha256:' + hashlib.sha256(archive.read_bytes()).hexdigest()
if digest != asset['digest']:
    raise SystemExit('Portable Python source/license archive checksum mismatch')
files = subprocess.check_output(['tar', '-tf', str(archive)], text=True).splitlines()
for name in files:
    if name.startswith('python/licenses/') and not name.endswith('/'):
        (target / Path(name).name).write_bytes(subprocess.check_output(['tar', '-xOf', str(archive), name]))
(target / 'PYTHON.json').write_bytes(subprocess.check_output(['tar', '-xOf', str(archive), 'python/PYTHON.json']))
(target / 'SOURCE.json').write_text(json.dumps({'url': asset['browser_download_url'], 'digest': digest}, indent=2))
print(f'Included portable Python {version} ({build}) dependency licenses')
