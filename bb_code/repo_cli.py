"""GitHub repository commands."""

import json
from dataclasses import replace
from pathlib import Path

import typer

from . import delegation, work_items
from . import repository as repo
from .settings import resolve_settings

repo_app = typer.Typer(
    no_args_is_help=True,
    help="Browse ProductLabs issues and optional GitHub developer tools.",
)


def show(value):
    typer.echo(json.dumps(value, indent=2, ensure_ascii=False))


@repo_app.command()
def overview():
    show(repo.dashboard(Path.cwd()))


@repo_app.command()
def issue(number: int):
    show(repo.issue(Path.cwd(), number))


@repo_app.command()
def review(number: int):
    show(
        repo.github(
            Path.cwd(),
            "pr",
            "view",
            str(number),
            "--json",
            "url,title,isDraft,reviewDecision,reviews,statusCheckRollup,mergeable",
        )
    )


@repo_app.command()
def create(title: str, body: str, send: bool = False):
    target = repo.target(Path.cwd())
    show({"repository": target, "title": title, "body": body})
    if send:
        typer.echo(repo.gh(target, "issue", "create", "--title", title, "--body", body))


@repo_app.command()
def rule(
    provider: str,
    module: str,
    scope: str = ".",
    enable: bool = False,
    revoke: bool = False,
):
    """Allow one API edit per failed local solve for this exact project, module and model."""
    path, key = delegation.policy(Path.cwd(), scope, module, provider)
    if revoke:
        path.unlink(missing_ok=True)
    elif enable:
        path.write_text(json.dumps(key))
    show({"scope": key, "enabled": path.exists()})


@repo_app.command()
def solve(
    number: int,
    module: str,
    scope: str = ".",
    python: Path | None = None,
    model: str = "",
    trusted: bool = False,
    provider: str = "",
    allow_once: bool = False,
):
    """Run project and generated tests locally with your user permissions."""
    if not trusted:
        raise typer.BadParameter(
            "Use --trusted only for trusted issues and projects. Generated code runs outside a sandbox."
        )
    root = Path.cwd()
    settings = resolve_settings(root)
    if model:
        settings = replace(settings, model=model)
    interpreter = python.absolute() if python else root / scope / ".venv/bin/python"
    result = repo.solve(
        root,
        number,
        scope,
        module,
        interpreter,
        settings,
        cloud=delegation.fallback(root, scope, module, provider, allow_once),
    )
    show(repo.publish(result))


@repo_app.command()
def publish(candidate: Path, send: bool = False, comment: bool = False):
    """Preview all commits, or push and create a draft with --send."""
    show(repo.publish(candidate, send, comment))


@repo_app.command()
def issues(source: str = "productlabs", offset: int = 0, compare: bool = False):
    """Read the linked backlog. --source github or --compare explicitly contacts GitHub."""
    if compare and source != "productlabs":
        raise typer.BadParameter("Compare from ProductLabs only.")
    try:
        show(
            work_items.compare_github(Path.cwd(), offset)
            if compare
            else work_items.list_issues(Path.cwd(), offset, source)
        )
    except (ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
