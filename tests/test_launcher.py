from pathlib import Path
import pytest
from bb_code import launcher


def test_native_open_handles_spaces_and_shell_characters(tmp_path,monkeypatch):
    folder=tmp_path/'Client $(not-a-command)';folder.mkdir()
    app=tmp_path/'Buildly Code.app'
    calls=[]
    monkeypatch.setattr(launcher.sys,'platform','darwin')
    monkeypatch.setattr(launcher,'native_app',lambda:app)
    monkeypatch.setattr(launcher.subprocess,'run',lambda args,**kwargs:calls.append(args))
    launcher.main([str(folder)])
    assert calls==[['/usr/bin/open','-a',str(app),str(folder)]]


def test_browser_explicit_and_nonmac_default(tmp_path,monkeypatch):
    calls=[]
    monkeypatch.setattr('bb_code.web_ui.serve_workspace',lambda root,**kwargs:calls.append((root,kwargs)))
    monkeypatch.setattr(launcher.sys,'platform','linux')
    launcher.main([str(tmp_path),'--web','--port','8799','--no-open'])
    assert calls[0]==(tmp_path,dict(host='127.0.0.1',port=8799,open_browser=False))
    with pytest.raises(SystemExit):launcher.main([str(tmp_path),'--app'])


def test_cli_command_runs_in_project_and_restores_cwd(tmp_path,monkeypatch):
    before=Path.cwd();calls=[]
    monkeypatch.setattr('bb_code.cli.app',lambda **kwargs:calls.append((Path.cwd(),kwargs['args'])))
    launcher.main([str(tmp_path),'--cli','--','understand'])
    assert calls==[(tmp_path,['understand'])]
    assert Path.cwd()==before


def test_missing_folder_never_launches(tmp_path,monkeypatch):
    monkeypatch.setattr(launcher.subprocess,'run',lambda *args,**kwargs:pytest.fail('Unexpected launch'))
    with pytest.raises(SystemExit):launcher.main([str(tmp_path/'missing')])
