"""PyInstaller entry: private workers never depend on an external Python."""
import os
from pathlib import Path
import runpy
import sys

if getattr(sys, 'frozen', False):
    resources = Path(sys.executable).resolve().parents[1]
    tools = resources / 'tools'
    os.environ['PATH'] = str(tools) + os.pathsep + os.environ.get('PATH', '/usr/bin:/bin:/usr/sbin:/sbin')
    os.environ['BB_CODE_OPENCODE_BIN'] = str(tools / 'opencode')
    os.environ['GIT_EXEC_PATH'] = str(tools)
    os.environ['GIT_TEMPLATE_DIR'] = str(resources / 'git-templates')

if len(sys.argv) >= 3 and sys.argv[1] == '--bb-internal':
    module = sys.argv[2]
    if module not in {'bb_code.process_guard', 'bb_code.model_prepare', 'bb_code.labs_mcp'}:
        raise SystemExit('Unknown internal worker')
    sys.argv = [module, *sys.argv[3:]]
    runpy.run_module(module, run_name='__main__')
elif len(sys.argv) >= 2 and sys.argv[1] == '--desktop':
    from bb_code.desktop import main
    sys.argv.pop(1)
    main()
elif len(sys.argv) >= 2 and sys.argv[1] == '--bcode':
    from bb_code.launcher import main
    main(sys.argv[2:])
else:
    from bb_code.cli import app
    app()
