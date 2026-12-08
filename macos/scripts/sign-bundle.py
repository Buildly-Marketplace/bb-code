from pathlib import Path
import subprocess
import sys

app = Path(sys.argv[1])
identity = sys.argv[2]
entitlements = Path(__file__).resolve().parents[1] / 'entitlements.plist'
args = ['codesign', '--force', '--sign', identity]
if identity == '-':
    args += ['--timestamp=none']
else:
    args += ['--timestamp' if identity.startswith('Developer ID Application:') else '--timestamp=none',
             '--options', 'runtime', '--entitlements', str(entitlements)]
magic = {b'\xcf\xfa\xed\xfe', b'\xce\xfa\xed\xfe', b'\xca\xfe\xba\xbe', b'\xbe\xba\xfe\xca'}
for path in sorted(app.rglob('*')):
    if path.is_file() and not path.is_symlink():
        with path.open('rb') as stream:
            header = stream.read(4)
        if header in magic:
            subprocess.run([*args, str(path)], check=True, capture_output=True)
for framework in sorted(app.rglob('*.framework'), key=lambda p: len(p.parts), reverse=True):
    subprocess.run([*args, str(framework)], check=True)
subprocess.run([*args, str(app)], check=True)
