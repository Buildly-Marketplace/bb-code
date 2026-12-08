import pytest


@pytest.fixture(autouse=True)
def isolate_user_usage(tmp_path, monkeypatch):
    monkeypatch.setenv('BB_CODE_DATA_DIR', str(tmp_path / 'user-data'))
