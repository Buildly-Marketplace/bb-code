"""Reject packages that silently depend on Homebrew or a newer macOS."""
from pathlib import Path
import re
import subprocess
import sys

app = Path(sys.argv[1]).resolve()
architecture = sys.argv[2]
failures = []
count = 0
for path in app.rglob('*'):
    if path.is_symlink():
        if not path.resolve().is_relative_to(app):
            failures.append(f'Symlink escapes app: {path}')
        continue
    if not path.is_file():
        continue
    with path.open('rb') as stream:
        magic = stream.read(4)
    if magic not in {b'\xcf\xfa\xed\xfe', b'\xce\xfa\xed\xfe', b'\xca\xfe\xba\xbe', b'\xbe\xba\xfe\xca'}:
        continue
    count += 1
    archs = subprocess.check_output(['lipo', '-archs', str(path)], text=True).split()
    if architecture not in archs:
        failures.append(f'Wrong architecture: {path}: {archs}')
    build = subprocess.check_output(['xcrun', 'vtool', '-show-build', str(path)], text=True)
    for version in re.findall(r'minos ([0-9.]+)', build):
        if tuple(map(int, version.split('.'))) > (13, 0, 0):
            failures.append(f'Requires macOS {version}: {path}')
    links = subprocess.check_output(['otool', '-L', str(path)], text=True)
    for line in links.splitlines():
        if not line.startswith('\t'):
            continue
        library = line.strip().split(' (')[0]
        if not library.startswith(('@', '/usr/lib/', '/System/Library/')):
            failures.append(f'External library {library}: {path}')
if failures:
    raise SystemExit('\n'.join(failures))
assert count, 'No Mach-O files found'
print(f'PASS: {count} Mach-O files support {architecture}/macOS 13 and have no external developer-library dependencies')
