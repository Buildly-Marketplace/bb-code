import importlib.metadata
from pathlib import Path
import shutil
import sys

target = Path(sys.argv[1])
target.mkdir(parents=True, exist_ok=True)
for package in importlib.metadata.distributions():
    name = package.metadata['Name']
    directory = target / name
    directory.mkdir(exist_ok=True)
    (directory / 'METADATA.txt').write_text(package.read_text('METADATA') or name)
    for file in package.files or []:
        if any(word in str(file).lower() for word in ('license', 'copying', 'notice')):
            source = package.locate_file(file)
            if source.is_file():
                shutil.copy2(source, directory / file.name)
# The frozen Python framework ships its own license; also retain this explicit copy.
import sysconfig
python_license = Path(sysconfig.get_path('stdlib')) / 'LICENSE.txt'
if python_license.exists():
    shutil.copy2(python_license, target / 'Python-LICENSE.txt')
