import plistlib
from pathlib import Path
import runpy
import pytest

release_version = runpy.run_path(str(Path(__file__).parents[1] / 'ops/release-version.py'))['release_version']


def test_release_versions_and_tag_must_match(tmp_path):
    (tmp_path/'macos').mkdir();(tmp_path/'bb_code').mkdir()
    (tmp_path/'pyproject.toml').write_text('[project]\nversion="0.5.0"\n')
    (tmp_path/'bb_code/__init__.py').write_text('__version__ = "0.5.0"')
    (tmp_path/'BUILDLY.yaml').write_text('version: 0.5.0\n')
    (tmp_path/'macos/Info.plist').write_bytes(plistlib.dumps({'CFBundleShortVersionString':'0.5.0'}))
    assert release_version(tmp_path,'v0.5.0')=='0.5.0'
    for tag in ['v0.4.0','main','v0.5.0;command','0.5.0-beta']:
        with pytest.raises(ValueError):release_version(tmp_path,tag)
    (tmp_path/'bb_code/__init__.py').write_text('__version__ = "0.4.0"')
    with pytest.raises(ValueError):release_version(tmp_path)


def test_current_release_metadata_is_consistent():
    assert release_version(Path(__file__).parents[1])
