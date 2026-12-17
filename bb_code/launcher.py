"""bcode: open a project in the native app, browser, or terminal workspace."""
from __future__ import annotations
import argparse
import os
from pathlib import Path
import shlex
import subprocess
import sys


def native_app() -> Path | None:
    candidates=[]
    if os.getenv('BUILDLY_CODE_APP'):candidates.append(Path(os.environ['BUILDLY_CODE_APP']).expanduser())
    if getattr(sys,'frozen',False):
        candidates.extend(p for p in Path(sys.executable).resolve().parents if p.suffix=='.app')
    candidates.extend([Path('/Applications/Buildly Code.app'),Path.home()/'Applications/Buildly Code.app',
                       Path(__file__).resolve().parents[1]/'dist/macos/Buildly Code.app'])
    return next((p for p in candidates if (p/'Contents/MacOS/BuildlyCode').is_file()),None)


def terminal(root: Path, command: list[str]):
    from .cli import app
    from .opencode_runner import close_runner
    previous=Path.cwd()
    def execute(arguments):
        try:app(args=arguments,prog_name='bcode --cli --',standalone_mode=False)
        except (SystemExit,KeyboardInterrupt):pass
        except Exception as exc:print(str(exc),file=sys.stderr)
    try:
        os.chdir(root)
        if command:
            # Let command failures propagate for scripts and CI.
            app(args=command,prog_name='bcode --cli --')
            return
        print(f'Buildly Code · {root}\nType help for commands, open "folder" to switch projects, or exit.')
        if not sys.stdin.isatty():return
        while True:
            try:line=input('bcode> ').strip()
            except (EOFError,KeyboardInterrupt):print();break
            if not line:continue
            try:parts=shlex.split(line)
            except ValueError as exc:print(str(exc));continue
            if parts[0] in {'exit','quit'}:break
            if parts[0]=='open':
                target=Path(parts[1]).expanduser().resolve() if len(parts)==2 else None
                if target is None or not target.is_dir():print('Usage: open "existing folder"');continue
                close_runner(Path.cwd());os.chdir(target);print(f'Project: {target}');continue
            execute(['--help'] if parts==['help'] else parts)
    finally:
        close_runner(Path.cwd())
        os.chdir(previous)


def main(argv=None):
    values=list(sys.argv[1:] if argv is None else argv)
    command=[]
    if '--' in values:
        index=values.index('--');command=values[index+1:];values=values[:index]
    parser=argparse.ArgumentParser(prog='bcode',description='Buildly Code — open a folder as a project.')
    parser.add_argument('folder',nargs='?',default='.',help='Project folder (default: current directory)')
    actions=parser.add_mutually_exclusive_group()
    actions.add_argument('--new', action='store_true', help='Create a new folder and local Git repository on main')
    actions.add_argument('--init', action='store_true', help='Initialize local Git in an existing project folder')
    parser.add_argument('--init-only', action='store_true', help='Skip opening after --new or --init')
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument('--app',action='store_true',help='Open the native Mac app')
    modes.add_argument('--web',action='store_true',help='Serve the browser workspace')
    modes.add_argument('--cli',action='store_true',help='Open terminal workspace, or run a command after --')
    parser.add_argument('--host',default='127.0.0.1')
    parser.add_argument('--port','-p',type=int,default=8787)
    parser.add_argument('--no-open',action='store_true',help='Do not open the browser automatically')
    from . import __version__
    parser.add_argument('--version',action='version',version='Buildly Code '+__version__)
    args=parser.parse_args(values)
    if command and not args.cli:parser.error('Use --cli to run a terminal command after --')
    root=Path(args.folder).expanduser()
    if args.new or args.init:
        from .project_library import initialize_project
        try:
            root=initialize_project(root, create=args.new)
        except (ValueError, OSError) as exc:
            parser.error(str(exc))
        if args.init_only:
            print(f'Created local Git repository on main in {root}')
            return
    elif args.init_only:
        parser.error('--init-only requires --new or --init')
    root=root.resolve()
    if not root.is_dir():parser.error(f'Not a project folder: {root}')
    if args.cli:return terminal(root,command)
    app=native_app() if sys.platform=='darwin' else None
    if args.app or (app and not args.web):
        if app is None:parser.error('Install Buildly Code.app in Applications, or use --web / --cli')
        subprocess.run(['/usr/bin/open','-a',str(app),str(root)],check=True)
        return
    from .web_ui import serve_workspace
    serve_workspace(root,host=args.host,port=args.port,open_browser=not args.no_open)


if __name__=='__main__':main()
