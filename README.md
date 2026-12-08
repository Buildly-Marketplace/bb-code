# Buildly Code

Local-first coding with Buster, project groups, and approval-gated agents.

```bash
bcode .                         # Open this folder in the Mac app (browser fallback elsewhere)
bcode ~/Projects/Client --web   # Open the browser workspace
bcode . --cli                  # Open the terminal workspace
bcode . --cli -- understand    # Run a terminal command in this project
```

The macOS installer includes **Buildly Code.app**, its standalone backend and agent runtime, and the `bcode` launcher in `/usr/local/bin`. The Python package is `buildly-code`; the legacy `bb-code` and `build` commands remain compatible. Existing `.bb` repository settings, `~/.bb-code` profiles/usage, environment variables, and Keychain credentials are retained. The implementation's `bb_code` module remains import-compatible. Native recent-project and editor preferences migrate from the previous app identity.


Buildly Code is a local-first CLI that scans a repository and generates a practical implementation plan with an Ollama model running locally or on a trusted network host.

The default planner is intentionally small. Optional agent execution is available through the Runs panel:

- No silent file editing
- Optional approval-gated OpenCode execution in isolated Git worktrees
- No background daemon
- No vendor API requirement
- No VS Code extension

## Requirements

- Python 3.11+
- Ollama running locally or on a trusted network host
- The default model installed if you use the default settings:

```bash
ollama pull qwen3.5:9b
```

## Install

Recommended local install:

```bash
/path/to/bb-code/ops/install.sh
```

The installer creates an isolated virtual environment at `~/.bb-code/venv` and links `bcode` plus legacy aliases into `~/.local/bin`, so `bcode .` works from any repository. If `~/.local/bin` is not on your path:

```bash
export PATH="$HOME/.local/bin:$PATH"
```

Use a specific Python 3.11+ executable:

```bash
/path/to/bb-code/ops/install.sh --python /path/to/python3.11
```

Editable install from the project directory:

```bash
pip install -e .
```

For local development:

```bash
pip install -e ".[dev]"
pytest -q
```

## Optional Integrations

Buildly Code links to ForgeOps / k8s-monitor when the submodule is installed:

```bash
git submodule update --init --recursive integrations/k8s-monitor
```

Start ForgeOps separately when you want the live Kubernetes dashboard:

```bash
cd integrations/k8s-monitor
python main.py
```

Then use the `K8s Monitor` button in the Buildly Code Run panel to open the dashboard link.

If `bcode` is not on your shell path after installation, run it through the Python environment that installed it or add that environment's `bin/` directory to `PATH`.

## Commands

Initialize Buildly Code storage in the current repository:

```bash
bcode --cli -- init
```

This creates:

```text
.bb/
.bb/plans/
.bb/cache/
```

Onboard a local or remote Ollama model:

```bash
bcode --cli -- onboard --ollama-url http://alderaan.home:11434 --model gemma3:latest --timeout 180
```

This writes:

```text
.bb/settings.json
```

Scan the current repository and save context:

```bash
bcode --cli -- understand
```

This writes:

```text
.bb/context.md
```

Generate an implementation plan:

```bash
bcode --cli -- plan "Add login system"
```

This writes a Markdown plan to:

```text
.bb/plans/add-login-system.md
```

Show or update settings:

```bash
bcode --cli -- settings show
bcode --cli -- settings set --ollama-url http://alderaan.home:11434 --model gemma3:latest
bcode --cli -- settings test
```

Use a different Ollama model:

```bash
bcode --cli -- plan "Add login system" --model codellama:7b
```

Use a longer generation timeout:

```bash
bcode --cli -- plan "Add login system" --timeout 300
```

Use a different Ollama URL:

```bash
bcode --cli -- plan "Add login system" --ollama-url http://localhost:11434
```

Use a remote Ollama host:

```bash
bcode --cli -- plan "Add login system" --ollama-url http://alderaan.home:11434 --model gemma3
```

You can also set defaults with environment variables:

```bash
export BB_CODE_OLLAMA_URL=http://alderaan.home:11434
export BB_CODE_MODEL=gemma3:latest
bcode --cli -- plan "Add login system"
```

Run self-diagnostics:

```bash
bcode --cli -- diagnose
```

Include an error message:

```bash
bcode --cli -- diagnose --error "Model not found: gemma3"
```

Apply a listed safe repair with explicit approval:

```bash
bcode --cli -- diagnose --repair regenerate-context --yes
```

The self-diagnostic module can create missing Buildly Code workspace files and regenerate context. It does not silently edit source code. Code fixes are reported as suggestions/plans for user review.

Open the optional VS Code-like web UI:

```bash
build .
```

If the default port is already in use, Buildly Code shows the listening process and asks before stopping it. You can also choose a different port:

```bash
build . --port 8790
```

Equivalent terminal command:

```bash
bcode --cli -- ui .
```

The web UI includes:

- Explorer for one folder or a parent folder containing multiple repos
- Search across filenames and text
- Source control status
- Run panel for diagnostics and tests
- Editor-style file viewing
- Python and JavaScript syntax highlighting
- Lightweight lint diagnostics for Python and JavaScript files
- Agent chat on the right
- Agent, Plan, Debug, and Hints modes
- Scrollable chat responses with a loading indicator while the model is thinking
- Approval-gated suggested edits with per-file Apply buttons
- Diagnostics and repository context panels
- Buildly guidance for Python-first, Docker-first, cloud-native app work

The UI can inspect multiple files and suggest multi-file changes. It does not silently edit files; suggested edits require an explicit Apply click for each file.

## Repository Scanning

`bcode --cli -- understand` looks for:

- `README.md`
- `bb_code/`
- `devdocs/`
- `pyproject.toml`
- `requirements.txt`
- `package.json`
- `Dockerfile`
- `docker-compose.yml`
- `src/`
- `app/`
- `tests/`

## Plan Format

Plans include these required sections:

- Feature Summary
- Relevant Files
- Implementation Steps
- Risks
- Test Plan
- Documentation Updates
- Open Questions

## Error Handling

If Ollama is not running, Buildly Code prints a clear startup message and exits.

If the configured model is missing, Buildly Code prints the `ollama pull ...` command to install it.

If a model call times out, Buildly Code suggests using a smaller model or increasing `--timeout`.

## Agent execution

Install the supported runtime with `bcode --cli -- opencode install`, configure a tool-capable Ollama or OpenAI-compatible model in Settings, then open **Agent Chat → Start agent**. Approve each edit/command, follow live output, cancel execution, and review the resulting patch. Runs use isolated worktrees, including your current nonignored changes, and do not modify your source checkout.

The foreground equivalent is `bcode --cli -- opencode run "Fix the failing test"`. See [agent configuration and review workflow](devdocs/ops/configuration.md#opencode-agent-execution) for model context, isolation, cleanup, and limitations.

## Native Mac client

The first SwiftUI client embeds the existing workspace UI and bundles its Python backend, local Git, and agent runtime into one `.pkg` installer. See [Mac installation, building, and testing](macos/README.md). The current build targets Apple Silicon; public release signing/notarization is a separate release prerequisite.


### Project editor and agent activity

The desktop and browser UI include a locally bundled Monaco editor, lazy folder Explorer, filename search (Cmd/Ctrl+P), editable tabs, and save (Cmd/Ctrl+S). Saved tab paths and expanded folders reopen per workspace. Unsaved drafts prompt before leaving; saves reject stale revisions if another process changed the file. The project picker browses directories and recent workspaces. Explorer, chat, and the bottom panel can be resized or collapsed.

Agent Activity shows observed tool operations, command results, and changed files in the isolated checkout. Click a changed file for a read-only before/after comparison. “Follow files” is opt-in; opening your source code pauses following. Switching projects requires finishing or cancelling the active agent run.

### Bring your own provider credentials

Alderaan/Ollama remains the default, with no automatic cloud fallback. Open AI providers & usage from Settings or the provider indicator above chat. Optional OpenAI, Claude/Anthropic, and Grok/xAI profiles have model discovery and explicit per-workspace selection. New runs use that selection; existing runs retain their original provider.

On macOS, saved API keys use the login Keychain. Uncheck storage to keep a key only in the current backend process. Other platforms support session keys and environment variables. `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, and `XAI_API_KEY` take precedence over stored credentials. Keys are not saved in repository settings or browser preferences.

Usage tracks provider-reported tokens from Buildly Code advice and managed agent calls on this computer, grouped by provider/model and filterable by workspace and time. It includes local usage, input/output and cached tokens, and run references. It does not import account-wide usage, infer dollar charges, or treat missing counts as known zero. Profiles and the SQLite ledger live in `~/.bb-code` (override with `BB_CODE_DATA_DIR`).


### Project groups and folder organization

Open **Projects & folders** from the project name in the title bar. Add multiple named top-level folders (for example Clients, Brands, and Personal), choose a default browsing folder with the star, and browse/open projects inside them. Removing a group removes only its shortcut. Group preferences are machine-local in `~/.bb-code/project-library.json`.

Use **New folder** to create nested folders in a saved group, or the **Organize files and folders** activity button for the current project. Right-click an Explorer item to move or rename it. Destinations must stay within the selected project/group; moves never replace existing destinations. Save drafts and finish active agent runs before reorganizing. Moving source files does not rewrite language imports or project build settings.

### MCP connections

Open **MCP connections** (the ⇄ activity button) to configure Buildly or additional remote HTTP/SSE and local stdio servers. The Buildly preset reads `BUILDLY_MCP_URL`, then the existing workspace `buildly_mcp_url` or `buildly_mcp_local_command`. A configured Buildly URL is passed as `BUILDLY_MCP_URL` to managed child processes; Buildly Code does not edit shell startup files. If neither source is configured, enter the existing service endpoint once in the preset.

Save and test a connection, then enable it for one project, a saved project group, or all projects. More-specific settings override broader defaults; **Use inherited setting** removes an override. Connections are off until explicitly enabled. Changes apply to new Agent runs. Enabled connections must connect successfully before a run proceeds; tools use the same approval UI as edits and commands. MCP credentials and connections do not select a cloud model; Alderaan remains the default model route.

Remote servers support bearer tokens from an environment variable or macOS Keychain/session storage. OAuth-only sign-in is not included in this version. Local servers use an explicit executable/argument array and the backend's environment; prefer absolute executable paths in the native app. Server runtimes such as Node, Python, or Docker are not installed automatically. Connection definitions and inheritance live in `~/.bb-code/mcp-connections.json`, outside repositories. Avoid secrets in command arguments and endpoint URLs.

Validation: `BB_TEST_MCP_RUNTIME=1 python -m pytest -q tests/test_project_library_mcp.py` exercises actual pinned-runtime stdio and HTTP handshakes. `python macos/scripts/smoke-mcp.py` uses a deterministic local model fixture to verify tool approval; add `--live` to use Alderaan.
