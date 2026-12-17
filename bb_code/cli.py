from __future__ import annotations

import json as _json
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.console import Console
from rich.panel import Panel
from rich.text import Text

from .repo_cli import repo_app
from .model_router import (
    PROVIDER_DEFAULTS,
    SUPPORTED_PROVIDERS,
    ModelError,
    ModelNotFoundError,
    ModelTimeoutError,
    OllamaClient,
    OllamaNotRunningError,
    OpenAICompatibleClient,
    SpecialistClient,
    create_client,
)
from .diagnostics import SelfDiagnosticEngine
from .planner import create_plan
from .repo_context import scan_repository
from .run_panel import (
    cancel_run,
    clear_completed,
    complete_run,
    fail_run,
    get_run,
    list_runs,
    recent_runs,
    start_run,
)
from .settings import AgentSettings, load_settings, resolve_settings, save_settings
from .utils import BB_DIR, context_path, ensure_bb_dirs, relative
from .web_ui import serve_workspace
from .buildly_mcp import buildly_mcp_status, detect_local_mode, list_available_tools
from .opencode_runner import get_runner, TERMINAL
from .opencode import opencode_status, install_runtime
import time
import subprocess


app = typer.Typer(
    help="Buildly Code: a safe local-first planning CLI for coding tasks.",
    no_args_is_help=True,
)
settings_app = typer.Typer(help="Manage Buildly Code model and provider settings.")
app.add_typer(repo_app,name="repo")
app.add_typer(settings_app, name="settings")
runs_app = typer.Typer(help="Inspect and manage Buildly Code agent runs.")
app.add_typer(runs_app, name="runs")
console = Console()


@app.command()
def init() -> None:
    """Create the local Buildly Code workspace."""
    repo_root = Path.cwd()
    ensure_bb_dirs(repo_root)
    console.print("[green]Created local Buildly Code workspace:[/green]")
    console.print(f"- {relative(repo_root / '.bb', repo_root)}/")
    console.print(f"- {relative(repo_root / '.bb' / 'plans', repo_root)}/")
    console.print(f"- {relative(repo_root / '.bb' / 'cache', repo_root)}/")


@app.command()
def onboard(
    ollama_url: Annotated[
        str,
        typer.Option("--ollama-url", help="Local or remote Ollama base URL."),
    ] = "http://localhost:11434",
    model: Annotated[
        str,
        typer.Option("--model", "-m", help="Default Ollama model."),
    ] = "qwen2.5-coder:7b",
    timeout: Annotated[
        int,
        typer.Option("--timeout", help="Default model timeout in seconds."),
    ] = 120,
    test_connection: Annotated[
        bool,
        typer.Option("--test/--no-test", help="Test the configured model after saving."),
    ] = True,
) -> None:
    """Create .bb workspace and save model settings."""
    repo_root = Path.cwd()
    settings = AgentSettings(
        provider="ollama",
        ollama_url=ollama_url,
        model=model,
        timeout_seconds=timeout,
    )
    target = save_settings(repo_root, settings)
    console.print(f"[green]Saved settings to[/green] {relative(target, repo_root)}")
    if test_connection:
        _test_settings(settings)


@settings_app.command("show")
def show_settings() -> None:
    """Show effective Buildly Code settings."""
    repo_root = Path.cwd()
    settings = resolve_settings(repo_root)
    console.print(Panel(Text(settings.to_json()), title="Buildly Code Settings", expand=False))


@settings_app.command("set")
def set_settings(
    provider: Annotated[
        str | None,
        typer.Option(
            "--provider",
            help=f"Model provider. One of: {', '.join(SUPPORTED_PROVIDERS)}.",
        ),
    ] = None,
    ollama_url: Annotated[
        str | None,
        typer.Option("--ollama-url", help="Local or remote Ollama base URL."),
    ] = None,
    api_base_url: Annotated[
        str | None,
        typer.Option("--api-base-url", help="Remote API base URL (openai, anthropic, openai-compatible)."),
    ] = None,
    api_key_env_var: Annotated[
        str | None,
        typer.Option("--api-key-env-var", help="Environment variable holding the remote API key."),
    ] = None,
    model: Annotated[
        str | None,
        typer.Option("--model", "-m", help="Default model name for the selected provider."),
    ] = None,
    timeout: Annotated[
        int | None,
        typer.Option("--timeout", help="Default model timeout in seconds."),
    ] = None,
    buildly_mcp_url: Annotated[
        str | None,
        typer.Option("--buildly-mcp-url", help="Explicit Buildly/Buster MCP URL for SSE mode."),
    ] = None,
    buildly_mcp_local_command: Annotated[
        str | None,
        typer.Option("--buildly-mcp-local-command", help="Local stdio command for a Buildly/Buster MCP server."),
    ] = None,
    agent_mode: Annotated[
        str | None,
        typer.Option("--agent-mode", help="Plan mode: single or split."),
    ] = None,
    split_model: Annotated[
        list[str] | None,
        typer.Option("--split-model", help="Split-model override as role:model, repeatable."),
    ] = None,
    split_api_key_env_var: Annotated[
        list[str] | None,
        typer.Option("--split-api-key-env-var", help="Per-role API key env var as role:ENV_VAR, repeatable."),
    ] = None,
) -> None:
    """Update persisted Buildly Code settings."""
    repo_root = Path.cwd()
    current = load_settings(repo_root)
    next_provider = provider or current.provider
    normalized = _normalize_provider(next_provider)
    if normalized not in {*SUPPORTED_PROVIDERS, "buildly", "buster", "buildly/buster"}:
        console.print("[red]Unsupported provider.[/red] See settings providers.")
        raise typer.Exit(code=1)
    updated = current.with_overrides(
        provider=normalized,
        ollama_url=ollama_url,
        api_base_url=api_base_url,
        api_key_env_var=api_key_env_var,
        model=model,
        timeout_seconds=timeout,
        buildly_mcp_url=buildly_mcp_url,
        buildly_mcp_local_command=buildly_mcp_local_command,
        agent_mode=agent_mode or current.agent_mode,
        split_model_overrides=_parse_key_value_overrides(split_model, current.split_model_overrides),
        split_api_key_env_vars=_parse_key_value_overrides(split_api_key_env_var, current.split_api_key_env_vars),
    )
    target = save_settings(repo_root, updated)
    console.print(f"[green]Saved settings to[/green] {relative(target, repo_root)}")


@settings_app.command("test")
def test_settings() -> None:
    """Test the configured model provider."""
    settings = resolve_settings(Path.cwd())
    _test_settings(settings)


@settings_app.command("providers")
def list_providers() -> None:
    """List supported model providers and how to configure each one."""
    for name in SUPPORTED_PROVIDERS:
        defaults = PROVIDER_DEFAULTS[name]
        env_var = defaults["api_key_env_var"] or "(none — local)"
        console.print(f"[bold]{name}[/bold]")
        console.print(f"  default model: {defaults['model']}")
        console.print(f"  default base url: {defaults['base_url'] or '(none — set --api-base-url)'}")
        console.print(f"  API key env var: {env_var}")


@app.command()
def understand() -> None:
    """Scan the current repository and save .bb/context.md."""
    repo_root = Path.cwd()
    ensure_bb_dirs(repo_root)
    repo_context = scan_repository(repo_root)
    markdown = repo_context.to_markdown()
    target = context_path(repo_root)
    target.write_text(markdown, encoding="utf-8")

    console.print(Panel(Text(markdown), title="Repository Summary", expand=False))
    console.print(f"[green]Saved context to[/green] {relative(target, repo_root)}")


@app.command()
def plan(
    task_description: Annotated[str, typer.Argument(help="Task to plan.")],
    model: Annotated[
        str | None,
        typer.Option("--model", "-m", help="Ollama model name."),
    ] = None,
    ollama_url: Annotated[
        str | None,
        typer.Option("--ollama-url", help="Ollama base URL."),
    ] = None,
    timeout: Annotated[
        int | None,
        typer.Option("--timeout", help="Ollama generation timeout in seconds."),
    ] = None,
) -> None:
    """Generate an implementation plan using the configured Ollama model."""
    repo_root = Path.cwd()
    ensure_bb_dirs(repo_root)

    target_context = context_path(repo_root)
    if not target_context.exists():
        repo_context = scan_repository(repo_root)
        target_context.write_text(repo_context.to_markdown(), encoding="utf-8")
        console.print(f"[yellow]Generated missing context at[/yellow] {relative(target_context, repo_root)}")

    settings = resolve_settings(
        repo_root,
        ollama_url=ollama_url,
        model=model,
        timeout_seconds=timeout,
    )
    context_markdown = target_context.read_text(encoding="utf-8")
    client = create_client(settings.provider_config_for_mode("plan"))

    try:
        target = create_plan(repo_root, task_description, context_markdown, client)
    except OllamaNotRunningError:
        console.print("[red]Ollama is not running or is unreachable.[/red]")
        console.print(f"Start Ollama or confirm it is available at {settings.ollama_url}.")
        raise typer.Exit(code=1)
    except ModelNotFoundError:
        console.print(f"[red]Model not found:[/red] {settings.model}")
        console.print(f"Install it with: ollama pull {settings.model}")
        raise typer.Exit(code=1)
    except ModelTimeoutError as exc:
        console.print(f"[red]Ollama timed out:[/red] {exc}")
        console.print("Try a smaller model or increase the timeout with --timeout.")
        raise typer.Exit(code=1)
    except ModelError as exc:
        console.print(f"[red]Planning failed:[/red] {exc}")
        raise typer.Exit(code=1)

    console.print(f"[green]Saved plan to[/green] {relative(target, repo_root)}")


@app.command()
def diagnose(
    error: Annotated[
        str | None,
        typer.Option("--error", help="Error text to include in the diagnostic report."),
    ] = None,
    error_file: Annotated[
        Path | None,
        typer.Option("--error-file", help="Path to a file containing error output."),
    ] = None,
    write_report: Annotated[
        bool,
        typer.Option("--write-report/--no-write-report", help="Save report to .bb/diagnostics.md."),
    ] = True,
    check_model: Annotated[
        bool,
        typer.Option("--check-model/--skip-model", help="Check configured model availability."),
    ] = True,
    repair: Annotated[
        str | None,
        typer.Option("--repair", help="Apply a listed safe repair key."),
    ] = None,
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Approve the requested safe repair."),
    ] = False,
) -> None:
    """Run reusable self-diagnostics and optional safe repairs."""
    repo_root = Path.cwd()
    settings = resolve_settings(repo_root)
    engine = SelfDiagnosticEngine(repo_root, settings)

    if repair:
        if not yes:
            console.print("[red]Repair requires explicit approval.[/red]")
            console.print(f"Re-run with: bcode --cli -- diagnose --repair {repair} --yes")
            raise typer.Exit(code=1)
        result = engine.apply_safe_repair(repair)
        console.print(f"[{_status_color(result.status)}]{result.status.upper()}[/] {result.message}")
        if result.status == "fail":
            raise typer.Exit(code=1)

    error_context = _load_error_context(error, error_file)
    report = engine.run(error_context=error_context, check_model=check_model)
    markdown = report.to_markdown()
    console.print(Panel(Text(markdown), title="Self Diagnostic", expand=False))

    if write_report:
        ensure_bb_dirs(repo_root)
        target = repo_root / ".bb" / "diagnostics.md"
        target.write_text(markdown, encoding="utf-8")
        console.print(f"[green]Saved diagnostic report to[/green] {relative(target, repo_root)}")

    if report.has_failures:
        raise typer.Exit(code=1)


@app.command()
def buildly_status(
    json: Annotated[
        bool,
        typer.Option("--json", help="Print Buildly/Buster MCP status as JSON."),
    ] = False,
) -> None:
    """Show optional Buildly/Buster MCP connection status."""
    repo_root = Path.cwd()
    settings = resolve_settings(repo_root)
    status = buildly_mcp_status(settings)
    if json:
        console.print_json(data=status)
    else:
        _report_buildly_status(repo_root, settings)


@app.command()
def buildly_tools(
    json: Annotated[
        bool,
        typer.Option("--json", help="Print Buildly/Buster MCP tool info as JSON."),
    ] = False,
) -> None:
    """Show optional Buildly/Buster MCP tool discovery info."""
    repo_root = Path.cwd()
    settings = resolve_settings(repo_root)
    info = list_available_tools(settings)
    if json:
        console.print_json(data=info)
    else:
        tools = info.get("tools") or []
        if not tools:
            console.print("[yellow]Manage and test MCP connections in the workspace; enabled tools run in approval-gated Agent sessions.[/yellow]")
        else:
            console.print(f"[green]{info.get('toolCount', len(tools))} available tool{'s' if info.get('toolCount') != 1 else ''}:[/green]")
            for tool in tools:
                console.print(f"- {tool.get('name')}")
        if info.get("error"):
            console.print(f"[yellow]Note: {info['error']}[/yellow]")


@app.command()
def ui(
    path: Annotated[Path, typer.Argument(help="Workspace folder to open.")] = Path("."),
    host: Annotated[str, typer.Option("--host", help="Host to bind.")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", "-p", help="Port to bind.")] = 8787,
    open_browser: Annotated[
        bool,
        typer.Option("--open/--no-open", help="Open the browser automatically."),
    ] = True,
) -> None:
    """Open the optional VS Code-like workspace web UI."""
    serve_workspace(path, host=host, port=port, open_browser=open_browser)


def _normalize_provider(value: str) -> str:
    text = str(value or "").strip().lower()
    aliases = {
        "buildly/buster": "buildly/buster",
        "buster": "buster",
    }
    return aliases.get(text, text or "ollama")


def _report_buildly_status(repo_root: Path, settings: AgentSettings) -> None:
    status = buildly_mcp_status(settings)
    if not status.get("enabled"):
        console.print("[yellow]Buildly/Buster MCP is not enabled for this workspace.[/yellow]")
        return
    console.print("[green]Buildly/Buster MCP status:[/green]")
    console.print(f"- status={status.get('status')}")
    console.print(f"- provider={status.get('provider') or 'inherited'}")
    console.print(f"- model={status.get('model') or 'unspecified'}")
    if status.get("activeUrl"):
        console.print(f"- active_url={status['activeUrl']}")
    console.print(f"- active_transport={status.get('activeTransport') or 'none'}")


def _report_buildly_status_cli(settings: AgentSettings) -> None:
    status = buildly_mcp_status(settings)
    if not status.get("enabled"):
        console.print("[yellow]Buildly/Buster MCP is not enabled for the current settings.[/yellow]")
        return
    console.print("[green]Buildly/Buster MCP status:[/green]")
    console.print(f"- status={status.get('status')}")
    console.print(f"- provider={status.get('provider') or 'inherited'}")
    console.print(f"- model={status.get('model') or 'unspecified'}")
    if status.get("activeUrl"):
        console.print(f"- active_url={status['activeUrl']}")
    console.print(f"- active_transport={status.get('activeTransport') or 'none'}")


def _test_settings(settings: AgentSettings) -> None:
    if is_buildly_mcp_settings(settings):
        console.print("[yellow]Use MCP Connections in the workspace to test this server.[/yellow]")
        _report_buildly_status_cli(settings)
        return
    if settings.provider not in SUPPORTED_PROVIDERS:
        console.print(f"[red]Unsupported provider:[/red] {settings.provider}")
        console.print(f"Choose one of: {', '.join(SUPPORTED_PROVIDERS)}")
        raise typer.Exit(code=1)
    config = settings.provider_config()
    try:
        client = create_client(config)
    except ModelError as exc:
        console.print(f"[red]Provider test failed:[/red] {exc}")
        raise typer.Exit(code=1)
    try:
        if isinstance(client, OllamaClient):
            client.ensure_model_available()
        else:
            client.generate("Reply with exactly: ok")
    except OllamaNotRunningError:
        console.print("[red]Ollama is not running or is unreachable.[/red]")
        console.print(f"Confirm it is available at {settings.ollama_url}.")
        raise typer.Exit(code=1)
    except ModelNotFoundError:
        console.print(f"[red]Model not found:[/red] {settings.model}")
        console.print(f"Install it with: ollama pull {settings.model}")
        raise typer.Exit(code=1)
    except ModelTimeoutError as exc:
        console.print(f"[red]Ollama timed out:[/red] {exc}")
        raise typer.Exit(code=1)
    except ModelError as exc:
        console.print(f"[red]Provider test failed:[/red] {exc}")
        raise typer.Exit(code=1)
    endpoint = config.base_url
    console.print(f"[green]Connected to[/green] {endpoint} [green]with model[/green] {config.model}")


def is_buildly_mcp_settings(settings: AgentSettings) -> bool:
    normalized = _normalize_provider(settings.provider)
    if normalized in {"buildly", "buster", "buildly/buster"}:
        return True
    if str(getattr(settings, "api_base_url", "") or "").strip() or str(getattr(settings, "buildly_mcp_url", "") or "").strip():
        return True
    return bool(str(getattr(settings, "buildly_mcp_local_command", "") or "").strip())


def _load_error_context(error: str | None, error_file: Path | None) -> str:
    parts: list[str] = []
    if error:
        parts.append(error)
    if error_file:
        try:
            parts.append(error_file.read_text(encoding="utf-8", errors="replace"))
        except OSError as exc:
            parts.append(f"Could not read error file `{error_file}`: {exc}")
    return "\n\n".join(part.strip() for part in parts if part.strip())


def _status_color(status: str) -> str:
    if status == "pass":
        return "green"
    if status == "warn":
        return "yellow"
    return "red"


def _parse_key_value_overrides(raw_items: list[str] | None, existing: dict[str, str] | None) -> dict[str, str]:
    merged = dict(existing or {})
    if not raw_items:
        return merged
    for item in raw_items:
        if ":" not in item:
            continue
        key, value = item.split(":", 1)
        key = key.strip().lower()
        value = value.strip()
        if key and value:
            merged[key] = value
    return merged


@runs_app.command("list")
def runs_list(
    limit: Annotated[
        int,
        typer.Option("--limit", help="Maximum recent runs to render."),
    ] = 20,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print runs as JSON."),
    ] = False,
) -> None:
    """Show recent agent runs, newest first."""
    repo_root = Path.cwd()
    ensure_bb_dirs(repo_root)
    items = recent_runs(repo_root / BB_DIR / "runs.json", limit=limit)[::-1]
    if json_output:
        console.print_json(data={"runs": items})
        return
    if not items:
        console.print("[muted]No runs recorded yet.[/muted]")
        return
    console.print("[bold]Recent agent runs[/bold]")
    for run in items:
        console.print(
            f"- {run.get('id', '')} | {run.get('status', 'unknown')} | {run.get('provider', 'unknown')} | {run.get('label', '')}"
        )


@runs_app.command("show")
def runs_show(
    run_id: Annotated[str, typer.Argument(help="Run id to inspect.")],
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print run as JSON."),
    ] = False,
) -> None:
    """Show a single agent run."""
    repo_root = Path.cwd()
    ensure_bb_dirs(repo_root)
    run = get_run(repo_root / BB_DIR / "runs.json", run_id)
    if run is None:
        console.print("[red]Run not found.[/red]")
        raise typer.Exit(code=1)
    if json_output:
        console.print_json(data=run)
        return
    console.print(
        Panel(
            Text(
                "\n".join(
                    [
                        f"ID: {run.get('id', '')}",
                        f"Status: {run.get('status', 'unknown')}",
                        f"Provider: {run.get('provider', 'unknown')}",
                        f"Label: {run.get('label', '') or '—'}",
                        f"Description: {run.get('description', '') or '—'}",
                        f"Started: {run.get('started_at', '') or '—'}",
                        f"Finished: {run.get('finished_at', '') or '—'}",
                        f"Summary: {run.get('summary', '') or '—'}",
                        f"Files changed: {', '.join(run.get('files_changed', [])) or '—'}",
                        f"Details: {_json.dumps(run.get('details', {}))}",
                    ]
                )
            ),
            title=f"Run {run.get('id', '')}",
            expand=False,
        )
    )


@runs_app.command("start")
def runs_start(
    label: Annotated[str, typer.Argument(help="Human-readable run label.")],
    provider: Annotated[
        str,
        typer.Option(help="Provider tag: opencode, buster, buildly, local."),
    ] = "unknown",
) -> None:
    """Start a new agent run entry."""
    repo_root = Path.cwd()
    ensure_bb_dirs(repo_root)
    run = start_run(repo_root / BB_DIR / "runs.json", label, provider)
    console.print(f"[green]Started run[/green] {run['id']} [{run['status']}] {label}")


@runs_app.command("complete")
def runs_complete(
    run_id: Annotated[str, typer.Argument(help="Run id to complete.")],
    summary: Annotated[str, typer.Option("--summary", help="Run summary.")] = "",
    files_changed: Annotated[
        str,
        typer.Option("--files-changed", help="Comma-separated changed paths."),
    ] = "",
) -> None:
    """Mark a run as completed."""
    repo_root = Path.cwd()
    ensure_bb_dirs(repo_root)
    run = complete_run(
        repo_root / BB_DIR / "runs.json",
        run_id,
        summary,
        [item.strip() for item in files_changed.split(",") if item.strip()],
    )
    console.print(f"[green]Completed run[/green] {run['id']} [{run['status']}] {run.get('summary', '')}")


@runs_app.command("fail")
def runs_fail(
    run_id: Annotated[str, typer.Argument(help="Run id to mark failed.")],
    error: Annotated[str, typer.Option("--error", help="Failure message.")] = "Run failed",
) -> None:
    """Mark a run as failed."""
    repo_root = Path.cwd()
    ensure_bb_dirs(repo_root)
    run = fail_run(repo_root / BB_DIR / "runs.json", run_id, error)
    console.print(f"[red]Failed run[/red] {run['id']} [{run['status']}] {run.get('summary', '')}")


@runs_app.command("cancel")
def runs_cancel(
    run_id: Annotated[str, typer.Argument(help="Run id to cancel.")],
) -> None:
    """Cancel an active run."""
    repo_root = Path.cwd()
    ensure_bb_dirs(repo_root)
    run = cancel_run(repo_root / BB_DIR / "runs.json", run_id)
    console.print(f"[yellow]Cancelled run[/yellow] {run['id']} [{run['status']}]")


@runs_app.command("clear")
def runs_clear() -> None:
    """Remove completed runs from the run panel."""
    repo_root = Path.cwd()
    ensure_bb_dirs(repo_root)
    cleared = clear_completed(repo_root / BB_DIR / "runs.json")
    console.print(f"[green]Cleared {cleared} completed run(s).[/green]")


opencode_app = typer.Typer(help="OpenCode status and run bridge.")
app.add_typer(opencode_app, name="opencode")


@opencode_app.command("install")
def opencode_install(
    prefix: Annotated[Path | None, typer.Option(help="Private runtime installation directory.")] = None,
) -> None:
    """Install the supported agent runtime, including from a wheel installation."""
    try:
        binary = install_runtime(prefix)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        console.print(str(exc), markup=False)
        raise typer.Exit(code=1)
    console.print(f"Installed agent runtime: {binary}", markup=False)
    if prefix is not None:
        console.print(f"Set BB_CODE_OPENCODE_BIN={binary} when starting Buildly Code.", markup=False)


@opencode_app.command("status")
def opencode_status_cmd() -> None:
    """Show OpenCode CLI/daemon/auth status."""
    repo_root = Path.cwd()
    ensure_bb_dirs(repo_root)
    status = opencode_status()
    console.print_json(data={"opencode": status})


@opencode_app.command("run")
def opencode_run(
    task: Annotated[str, typer.Argument(help="Task/prompt text for the OpenCode run.")],
    label: Annotated[str, typer.Option("--label", help="Run label shown in Buildly Code.")] = "",
) -> None:
    """Start an OpenCode run and track it in the Buildly Code run panel."""
    repo_root = Path.cwd()
    ensure_bb_dirs(repo_root)
    try:
        runner = get_runner(repo_root)
        run = runner.start(repo_root, task, load_settings(repo_root))
    except (ValueError, OSError) as exc:
        console.print(str(exc), markup=False)
        raise typer.Exit(code=1)
    run_id = run["id"]
    if label:
        runner.store.update_run(run_id, label=label)
    console.print(f"Run {run_id}; Ctrl-C cancels execution.")
    seen: set[str] = set()
    try:
        while True:
            run = runner.store.get_run(run_id)
            if run["status"] in TERMINAL:
                console.print_json(data=run)
                if run["status"] != "completed":
                    raise typer.Exit(code=1)
                return
            for permission in run["details"].get("permissions", []):
                if permission["id"] in seen:
                    continue
                console.print_json(data=permission)
                answer = typer.confirm("Allow this tool action once?", default=False)
                runner.reply(run_id, permission["id"], "once" if answer else "reject")
                seen.add(permission["id"])
            time.sleep(.5)
    except (KeyboardInterrupt, EOFError):
        runner.cancel(run_id)
        raise typer.Exit(code=130)
    finally:
        runner.close()



@app.command("staged")
def staged(task: str, check: str = typer.Option(...), scope: str = ".", repo: Path = Path("."), ollama: str = "", model: str = "", issue: int = 0, resume: Path = None, fallback: str = "") -> None:
    """Plan and test incremental changes in a private clone of committed HEAD."""
    from .staged import execute
    settings = load_settings(repo.resolve())
    if ollama or model:
        settings = AgentSettings(ollama_url=ollama or settings.ollama_url, model=model or settings.model)
    try:
        execute(repo.resolve(), scope, task, check, settings, issue=issue,resume=resume,fallback=fallback)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        console.print(str(exc), markup=False)
        raise typer.Exit(1)


@app.command("publish-staged")
def publish_staged(candidate: Path, github: str = typer.Option(...), base: str = "main", issue: int = 0, send: bool = False, comment: bool = False) -> None:
    """Preview a staged pull request. --send pushes and creates a draft PR."""
    from .staged import publish
    try:
        publish(candidate, github, base, issue, send, comment)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        console.print(str(exc), markup=False)
        raise typer.Exit(1)




@app.command("pilot")
def pilot_command(plan: Path, python: Path, trusted: bool = False, resume: bool = False) -> None:
    """Discover Python interfaces and generate pytest harnesses in a disposable checkout."""
    if not trusted:
        raise typer.BadParameter("Generated tests execute code. Use --trusted only in an isolated checkout.")
    from .pilot import pilot
    pilot(Path.cwd(), _json.loads(plan.read_text()), python.absolute(), resume)


@app.command("accept")
def acceptance_command(
    plan: Path, reports: Path,
    check: Annotated[list[str], typer.Option("--check-arg")],
    trusted: bool = False, resume: bool = False,
) -> None:
    """Generate acceptance fixtures and recovery plans before verified local edits."""
    if not trusted:
        raise typer.BadParameter("Review the checker and use a disposable checkout")
    from .acceptance import run
    run(Path.cwd(), _json.loads(plan.read_text()), check, reports, resume)


@app.command("recover")
def recover_command(
    plan: Path,
    check: Annotated[list[str], typer.Option("--check-arg")],
    trusted: bool = False,
    resume: bool = False,
) -> None:
    """Apply a reviewed JSON step plan in a disposable local candidate."""
    if not trusted:
        raise typer.BadParameter("Review the steps and verifier before using --trusted")
    from .recovery import recover
    recover(Path.cwd(), _json.loads(plan.read_text()), check, resume=resume)


@app.command("deliver")
def deliver_command(
    brief: Path,
    output: Annotated[list[str], typer.Option("--output")],
    check: Annotated[list[str], typer.Option("--check-arg")],
    trusted: bool = False,
    resume: bool = False,
) -> None:
    """Plan and test new files in a disposable checkout, using only local Ollama."""
    if not trusted:
        raise typer.BadParameter("Use --trusted only for a reviewed check in a disposable checkout")
    from .delivery import deliver
    deliver(Path.cwd(), brief.read_text(), output, check, resume)


if __name__ == "__main__":
    app()
