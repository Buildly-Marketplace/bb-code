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

## Start a project

Choose **File → New Project** (⌘N) on Mac, pick a parent folder and enter a name. In the project library, browse to a parent folder and click **New project**. For an existing folder, use **Initialize Git here**. Both create a local repository on `main` and exclude bcode's `.bb/` state locally. They leave all project files unstaged. No GitHub connection or first commit is required for regular agent prompts.

Use `bcode --new ~/Projects/my-project` to create and open a project, or `bcode --init .` to initialize the current folder. Add `--cli` for terminal mode or `--init-only` to skip opening. For a folder that already has Git, use `bcode .`. Staged plans that clone committed history still need an initial commit.

## Requirements

- Python 3.11+
- Ollama running locally or on a trusted network host
- The default model installed if you use the default settings:

```bash
ollama pull qwen2.5-coder:14b
```

The default Alderaan coding model is Qwen 2.5 Coder 14B. Existing explicit
project and provider model overrides still take precedence.

For Rust edits in a project with a root Cargo.toml, the desktop agent looks
for a successful full `cargo test` after the last observed file edit.
It can request up to two continuations, shared with interrupted-response
recovery. Commands still use the normal approval policy. Filtered tests,
custom wrappers and shell-only edits need manual verification.

For slow local network streams set `BB_CODE_BUFFER_OLLAMA=1` before starting
a focused generation run. It receives each file in one response, so per-token
progress is unavailable.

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

## Model Providers

bb-code defaults to a local Ollama model, but you can point it at any of the
following providers instead, at your discretion:

| Provider | `--provider` value | Needs |
|---|---|---|
| Ollama (local or remote) | `ollama` | Nothing — just a reachable Ollama host |
| Custom OpenAI-compatible endpoint (e.g. a self-hosted Hermes model) | `openai-compatible` | `--api-base-url` and an API key env var |
| OpenAI (ChatGPT) | `openai` | `OPENAI_API_KEY` set in your environment |
| Anthropic (Claude) | `anthropic` | `ANTHROPIC_API_KEY` set in your environment |

List the supported providers and their defaults:

```bash
bb-code settings providers
```

Switch the default provider:

```bash
export ANTHROPIC_API_KEY=sk-ant-...
bb-code settings set --provider anthropic --model claude-sonnet-5
bb-code settings test
```

### Per-mode providers (web UI)

The workspace web UI (`bb-code ui`) has four work modes in the Agent Chat
panel — Agent, Plan, Debug, Hints. Each one can be pinned to a different
provider from the Settings panel, so you can, for example, keep local Ollama
as the default but send Agent-mode (multi-file change) requests to Claude
while Plan mode stays local. Any mode left on "(use default provider)" uses
the top-level provider setting. This is stored in `.bb/settings.json` under
`mode_providers`, e.g.:

```json
{
  "provider": "ollama",
  "mode_providers": { "agent": "anthropic" },
  "providers": { "anthropic": { "model": "claude-opus-5" } }
}
```

The optional `providers` block lets you override the model (or, if edited by
hand, the base URL / API key env var) used for a provider that isn't your
primary one.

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

The UI can inspect multiple files and suggest multi-file changes. It does not silently edit files; suggested edits require an explicit Apply click for each file (or the Auto-apply toggle).

Agent mode starts an approval-gated run by default. API clients can request edit suggestions by sending `"suggestOnly": true` in agent mode. This searches for relevant files and returns proposed edits, a plan for larger changes, or a suggestion to try another provider. It does not automatically switch providers.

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

Agent Chat keeps a live status above the conversation: elapsed time, current phase, runtime connection freshness, and time since the last output. Long quiet periods are shown explicitly. **Allow all for this task** approves subsequent edits, commands, external-path requests, and enabled MCP tools for that run after confirmation; **Ask before actions** revokes future automatic approvals. Commands and MCP tools can affect your machine or external services; the isolated checkout is not a security sandbox. Approval never carries into a new task.

Agent Activity opens only when you choose **Activity & changes** or its panel tab. It shows observed tool operations, command results, and changed files in the isolated checkout. Click a changed file for a read-only before/after comparison. “Follow files” is opt-in; opening your source code pauses following. Switching projects requires finishing or cancelling the active agent run.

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


### ProductLabs work queue (0.9.0 development)

Manage issues, priorities and status in [ProductLabs](https://productlabs.app). Link the folder to a product once, then select **Refresh issues**. Use **Manage in ProductLabs** to open the board and confirm the selected product before editing. GitHub is optional. Existing saved server URLs and folder links are preserved.

```sh
bcode . --cli -- repo issues
bcode . --cli -- repo issues --offset 25
bcode . --cli -- repo issues --compare
bcode . --cli -- repo issues --source github
```

The first two commands use only ProductLabs. The last two explicitly use the developer's authenticated GitHub CLI. Comparison reads one ProductLabs page and up to 25 recent open or closed GitHub issues for the repository. It matches only explicit GitHub issue URLs. An unmatched issue may be on a different page. No records are created, closed or updated by comparison. The separate GitHub repository manager commands remain available for developer workflows.


Choose **ProductLabs → Sign in with Buildly** and approve in your default browser. The panel loads products, or issues for a linked product. ProductLabs grants read and write for the two available scopes. Browsing and MCP access are read-only. The separate backend function `report_tested_issue` requires a linked product, an active OAuth session, a matching issue status and explicit test confirmation. It posts the test report as an issue comment and checks for a matching comment before and after posting. Board status stays unchanged. Agent completion never invokes it. The OAuth access token takes precedence over API keys, stays in backend memory, and expires with the server-issued lifetime or backend shutdown. Sign out clears this session. It does not remove saved keys or revoke credentials already passed to running MCP workers.

For administrators, register **Buildly Code** under [OAuth clients](https://productlabs.app/admin/oauth-clients) as a public native client with ID `buildly-code`, exact redirect `http://127.0.0.1:18798/oauth/callback`, scopes `products backlog`, and consent required. The app uses authorization code with PKCE S256. It needs no client secret. The browser must run on the same machine as the backend. The loopback listener closes after completion, cancellation, or five minutes.

**API token alternative**

Open **ProductLabs** in the activity bar (also available from MCP Connections). Save the Labs URL, then add an API token with `read:products` and `read:backlog` scopes. The hosted sites `https://productlabs.app` and `https://labs.buildly.io` share one bcode Keychain or session entry. Removing that entry affects both sites. Custom sites use separate entries. The backend checks `LABS_API_TOKEN` first for any configured endpoint, then `LABS_API_KEY` for the two hosted sites, then the session and Keychain. For hosted sites only, it also accepts bb-agent-manager’s `~/.buildly/token` as a fallback and sends both Bearer and X-API-Token headers. Removing a Keychain entry leaves this file intact. OAuth sessions in bb-agent-manager stay private to that process. Only set environment variables when you trust the configured endpoint. bcode does not scan project files for tokens.

Choose **Products & repos**. If the catalog contains multiple organizations, choose one first. The picker groups only products your login returns. Where the API omits a name, the picker shows the first eight characters of the organization ID. Choose **Link to this folder** to save the organization and product for that checkout. Select a product and browse **Features**, **Issues**, **Punchlist**, or **Tasks**. **Open [folder]** opens a previously linked checkout. Repository links come from Labs product metadata; this version does not clone repositories automatically. **Add to agent prompt** inserts one selected item for review before starting an agent. Labs data stays out of cloud model requests unless you select a cloud model and send it as context.

Enable **local Labs MCP** per folder to expose three read-only tools to Agent mode. The worker starts only with an enabled agent task and stops with its runtime. There are no scheduled syncs, watchers, embeddings, databases, containers, additional model processes, or new Python dependencies. Disabling Labs adds no worker process. Organization selection reads up to 1,000 products on demand. Issue and feature requests fetch one page at a time. A filtered page can be empty even when later pages contain matches. No Labs statuses or remote items are changed automatically.

See [Labs integration and performance](devdocs/guides/labs-integration.md) for API compatibility, limits, tests, and external MCP setup.

### Automatic Mac updates

Starting with 0.5.0, Buildly Code checks its GitHub repository at launch and every six hours while open, and downloads newer stable release installers automatically. Use **Buildly Code → Check for Updates…** to check manually or turn off automatic checks/downloads. An **Update ready…** button appears after checksum verification. Installation requires confirmation, no active agent tasks, and saved editor drafts; macOS Installer updates the frontend and backend together. Projects and settings remain in place.

Publish matching versioned installers through the included GitHub release workflow. See [release updates and one-time signing setup](devdocs/guides/release-updates.md).

### Staged feature development

Run the local Ollama planner against a trusted repository's **committed HEAD**.
It creates a persistent local clone and feature branch. Local uncommitted work and
ignored dependencies are excluded. Use an absolute interpreter path for a
virtual environment outside the clone. Test commands run without a shell.
A clone isolates Git changes but does not sandbox code execution. Use a
disposable development environment without live credentials or database access.

```sh
bcode --cli -- staged "Implement the feature and preserve existing reports" --scope modern --check "/absolute/path/to/venv/bin/python -m pytest -q" --issue 42
```

The command prints the candidate path. Its parent contains run.json with the
plan, base commit, and successful checkpoints. Each step must add application
code and tests, and pass the specified command. Pytest runs must keep every
previous passing test and add a new passing case. Django projects using
python -m pytest also run makemigrations --noinput. Failed steps are discarded
and retried twice. Inspect the diff and run independent acceptance tests before
publishing. Successful steps alone do not prove the entire feature is complete.

Preview a draft pull request with the candidate path printed above:

```sh
bcode --cli -- publish-staged /path/to/candidate --github OWNER/REPO --base main --issue 42
```

Add --send to push the tested branch and open a draft PR with the GitHub CLI.
Add --comment to also post a link on the specified issue. Requires Git push
access over HTTPS and authenticated gh. Issue references use Refs, leaving
closure to the reviewer. Incomplete, changed, dirty or stale candidates are
blocked. No force push or merge is attempted. Review the preview for sensitive
task text, local paths and model-generated descriptions before sending.

### Staged tasks in 0.7.0

Open **Staged task · Python** in Agent Chat. Type the goal in the composer, then use **Start staged**. The normal Send button keeps its existing behavior. The panel uses the local Ollama model and the project's `.venv/bin/python -m pytest -q`, under `modern/` for a modern Django project. Only use trusted repositories. Generated tests and Django migrations run with your user permissions, and a private Git clone is not an OS sandbox. Uncommitted project files are excluded.

The plan starts with 3–20 steps. A blocked step can split in two after three attempts, to a maximum depth of three splits and 40 total steps. The editor supports inserting before a Python symbol, replacing a single definition or appending content. Tests and migrations from earlier checkpoints are protected. **Pause** takes effect on a progress event. A running test can finish first. **Resume** copies the last verified commit into a fresh candidate and rechecks the baseline. In-progress edits are left in the prior clone. A run interrupted before a plan was saved must be restarted.

For the CLI, repeat the same task, repository, issue, scope and check with `--resume /path/to/candidate`. Add `--fallback qwen3.5:9b` to use another installed Ollama model on edit retries. On desktop the optional `code` split-model override supplies this setting. Neither option enables cloud fallback.

Local state is kept under `~/.bb-code/staged/` (or `$BB_CODE_STATE_DIR/staged/`). This includes full Git clones, test commands, goals, plans, changed code, checkpoint hashes and a per-project index of files and completed step titles. Desktop status is in `~/.bb-code/checkpoints/`. Keep secrets out of task descriptions and test arguments. Review disk usage periodically and retain any candidates you need before deleting old runs. A passing set of steps still needs independent acceptance tests and human review. Publication remains a separate explicit action.

### GitHub repository manager in 0.8.0

Use an authenticated GitHub CLI and a github.com origin. Run from the target repository. The dashboard shows open issues, pull requests and recent Actions runs.

```sh
bcode . --cli -- repo overview
bcode . --cli -- repo issue 1184
bcode . --cli -- repo review 1185
bcode . --cli -- repo create "Issue title" "Acceptance criteria"
```

Creating an issue requires adding --send. The first [TolaGrants draft](https://github.com/toladata/TolaGrants/pull/1185) used Qwen 2.5 Coder 14B on Alderaan. For a new open issue, choose a clean committed pytest project with a tests directory, a working .venv and one small Python module. Only use trusted issues and projects. The clone protects the working tree but generated tests run with your user permissions.

```sh
bcode . --cli -- repo solve NUMBER grants/adapter.py --scope modern --model qwen2.5-coder:14b --trusted
bcode . --cli -- repo publish CANDIDATE
bcode . --cli -- repo publish CANDIDATE --send --comment
```

Replace NUMBER and CANDIDATE with the issue number and printed clone path. Review all commits and the diff against the remote default branch before sending. Publishing includes any local prerequisite commits, creates a draft and optionally comments on the issue. Merging stays manual.

By default the solver uses Ollama only. To authorize a single paid implementation request after three unsuccessful local edits, configure the provider model and API key, then add --provider openai --allow-once or --provider anthropic --allow-once to solve. The request includes issue text, selected source and generated regression tests. Review these for sensitive content first. Only bcode requests are counted. To opt into recurring fallback, use repo rule openai grants/adapter.py --scope modern --enable and select --provider openai during solve. Use --revoke to remove the same rule. A rule is bound to the project path, origin, scope, module, provider and model.

See the [directory move checklist](plans/directory-move.md) and [desktop follow-up](plans/repository-manager.md).

## Historical LAN benchmarks from the local-model branch

Agent mode was benchmarked on four tasks (bug fix, cross-file rename, feature + test, CI
workflow edit) against models on a LAN Ollama host. With thinking off (the default for
agent edits):

| Model | Result | Notes |
|---|---|---|
| `qwen3.5-9b-64k` | 3/4, ~7–21 s per task | fastest; occasionally duplicates code on multi-edit renames |
| `gemma4-e4b-64k` | 3/4, ~6–22 s per task | most reliable on renames; weaker at "code + test" features |
| `qwen2.5:7b` | 1/4 | not recommended for agent edits (left the CI job it claimed to remove) |
| `qwen3.5-9b-64k` with thinking | 2/4, 30–150 s | thinking hurts agent edits — keep it for planning |

Settings that matter for local models:

- `think_modes` (default `["plan"]`): Plan mode reasons before answering (timeout 15 min);
  Agent/Debug/Hints stay fast. `think: true` / `BB_CODE_THINK=true` forces it everywhere.
- `num_ctx` (default automatic): keeps a model's own context (e.g. 64k variants), else 16k.
- Agent edits request JSON-constrained output, and multiple edits to one file are chained.

Always review agent edits (and run your tests) before applying — small local models still
make plausible-looking mistakes.

## Local multi-file delivery

Use a disposable checkout and a test program you trust. The check can run
generated code with your user permissions. A checkout isolates file changes
from the original project but does not sandbox code execution.

```sh
bcode /path/to/candidate --cli -- deliver /path/to/brief.md \
  --output src/rules.py --output tests/test_rules.py \
  --check-arg python3 --check-arg /path/to/check.py --trusted
```

Ollama proposes a goal, prerequisites and acceptance criteria for each approved
output. Bcode orders tasks by dependency and retries an invalid plan once.
A Markdown brief line such as `API.md: Describe src/api.rs` also makes the
document depend on the named output. Verified interfaces inform later steps.
The proposed criteria guide generation. Your checker decides what passes.

The checker receives
the relative filename as its final argument and then `--all` for integration.
Use a nonzero exit status to reject a step. A trusted integration check can
print `BCODE_REPAIR: src/rules.py` on its own line to target one approved file.
Bcode rechecks downstream files in dependency order, regenerating only those
that fail. It retries integration twice. On failure it restores files in the
repair scope to their state before integration repairs began. This rollback
does not cover side effects from the checker itself. Use `--resume` only on a candidate whose
existing outputs may be repaired. Passing files are rechecked and preserved.
There is no auto-commit or publish step. For each named interface in the
brief, start a line with the filename and a colon. Single-line example JSON
objects help the model distinguish arrays and nested dictionaries.

Desktop agent requests with multiple bullets also get an ordered checklist.
The CLI delivery loop provides the per-file test and rollback controls.
Rust failures can include public function signatures found in the local
Cargo registry for versions listed in Cargo.lock. Dependency inspection
does not install packages or change lockfiles.

Local Ollama requests share an advisory lock per host and port across bcode
processes using the same data directory. The operating system releases the
lock on process exit. A desktop agent holds it for its session, including
approval waits. Set BB_CODE_GPU_QUEUE_DIR to the same trusted, mounted directory on
multiple machines to coordinate bcode clients. The filesystem must support
advisory locking across hosts, and clients must use the same server name and
port. The lock contains no prompts or credentials. Unrelated clients do not
use the lock.
For focused delivery set `BB_CODE_GPU_DEFER=1` to give a different resident
model four seconds before requesting a switch. This is a bounded courtesy
delay because Ollama residency alone cannot identify an active job.

### Recover a small edit in an existing file

Use `bcode /path/to/disposable-copy --cli -- recover /path/to/steps.json --trusted --check-arg python3 --check-arg /path/to/verify.py` for a reviewed local plan. The command runs generated code through your verifier with your user permissions. Use a disposable checkout without credentials. Keep the plan and verifier outside the target checkout.

Each JSON array entry names a check, a relative output path and a generation goal.
An existing file requires one insertion mode. Use a unique literal `before` anchor,
a unique literal `replace` fragment, or `"append": true` to extend the file.

```json
[
  {"name":"parser","path":"src/parser.rs","goal":"Implement the parse function described in the API contract","before":"#[cfg(test)]"}
]
```

The verifier receives the step name as its last argument. It must reject missing
implementations, run cumulative assertions and exit nonzero on failure. The last
step also runs the verifier with `--all`. Use `--resume` to recheck and skip
passing steps. A failed attempt restores the target file, leaving earlier
verified edits intact. Other verifier side effects remain. Keep checks
independent from generated code and do not allow a failing check to edit tests.
After five unsuccessful attempts the command stops for review. It never commits
or pushes changes.

### Generate acceptance cases and recovery plans

Use `bcode /path/to/disposable-copy --cli -- accept /path/to/steps.json /path/to/reports --trusted --check-arg python3 --check-arg /path/to/verify.py`.
This local Ollama workflow extends the recover plan with a test contract.
Optional input and output lists restrict the model to a finite vocabulary.

```json
[
  {
    "name": "limit",
    "path": "src/limit.rs",
    "goal": "Implement a public Rust function valid(n:u32)->bool accepting lengths 1 through 100",
    "contract": "Input is a decimal length. Expected is yes or no. Include a boundary and a rejection.",
    "inputs": ["0", "1", "99", "100", "101"],
    "outputs": ["yes", "no"]
  }
]
```

The model supplies input and expected strings plus ordered repair suggestions.
The trusted project verifier receives two arguments after the configured
command, the external report directory and a stage. For `--red-limit`,
read `limit.json`, independently check its cases and reject ineffective
fixtures. For `limit`, run the generated cases against the edited candidate.
For `--all`, run the regression suite. Exit zero only on success. Never
evaluate fixture strings as code. Keep independent tests outside model control.

The same reports are rechecked on `--resume`. Use a new directory when the
contract changes. The model can reconsider its approach after two failed
attempts. It cannot choose the check command. Tests and generated changes
still execute locally with your permissions. Review the results before merge.

### Local Python pilot

For a disposable Python project, run `bcode pilot plan.json /absolute/path/to/isolated-python --trusted`. Configure local Ollama first. The interpreter or wrapper must support `-m pytest` and have the project dependencies. Use a sandbox with no secrets, network or writable source files for the test process. The CLI itself does **not** provide this isolation. It executes generated code and project test configuration.

Supply an ordered JSON list of new sibling modules. Optional `calls` lists target functions that must appear as calls in the harness. Use `checks` to provide a separate test brief. Otherwise the model uses the implementation goal for both.

```json
[{"path":"maps/catalog.py","goal":"search(entries, query) returns matching names, case insensitive","calls":["search"]}]
```

The pilot reads nearby Python declarations, simple SQLite table definitions and the field structure of explicitly named examples/*.json files without importing project code, asks the model for pytest cases and probes them against a deliberately broken module. It checks for a missing implementation, then holds the cases fixed during bounded code repairs and reruns earlier harnesses. Use `--resume` only on a reviewed partial run. It trusts existing files, rechecks completed steps and preserves tests when retrying missing modules. Run the project's regular suite and independent integration checks before adopting changes. A generated harness can misunderstand the requirements.

### Cross-module checks in Rust recovery plans

A `bcode recover` step can generate a separate Rust integration harness from a behavior contract. Place it before the implementation steps. For example, include a test module in the candidate crate, then request its source with this step in the JSON plan.

```json
{"name":"access_flow","path":"src/access_flow.rs","integration":["owner::grant","dashboard::snapshot"],"goal":"Use a disposable in-memory fixture. Grant one field and assert the resulting dashboard includes it for the correct app only. Supply the fixture and public signatures here."}
```

Give the model the real public contracts and fixture instructions in the goal. This generation call receives neither the implementation draft nor its repair prompt. The checker expects qualified calls in the same Rust test and an assertion. This is a structural check. Review the assertions and run the test.

Use a trusted verifier in an isolated disposable checkout. It receives the step name and must validate the harness, check the intended failure before implementation and execute the full suite for `--all`. Include at least one implementation step after an initially failing harness. The verifier must reject missing or skipped tests. Accepted harness files are frozen for subsequent steps in the run. Resume only reviewed candidates. Compiler diagnostics and recurring failures appear in the recovery log.

## Project task chats

Use **Tasks & chats** above the composer to create a named thread or return to
General chat for older runs. Select a project with a handoff to open it in a
new window. Open project browses other folders. Chats are indexed by resolved
project path in the local data directory's `tasks.sqlite3`. It contains
plaintext notes and replies. Protect that folder, exclude secrets and move
handoffs deliberately if you relocate a repository. This is local state,
outside Git. The project handoff note is shared across its threads.

For a linked folder select ProductLabs issues and add the issue to a new chat.
Review its scope before starting. Use Alderaan for routine updates. Assignment
is a planning label. The selected agent still requires an explicit send.
Named Alderaan agent tasks require an Ollama profile pointing at alderaan.home.
Human and Other assignments do not start external workers.

At each iteration record what changed, tests and skipped checks, remaining risks
and the next decision. Set Human review. For a second opinion paste a short
sanitized brief, choose OpenAI or Claude and confirm the individual call.
The API receives that brief and a fixed review instruction. It has no access
to the desktop chat, files or tools through this action. Provider usage is
recorded. Configure credentials and model first. The human chooses Changes
requested or Accepted. No automatic publication or Labs status update occurs.

### Sections within a delivery output

For local CLI delivery a Markdown output with three or more sentence-sized
requirements on one named brief line is split into sections. Use explicit
headings for precise control. A Python output can specify standalone function
signatures. Separate literal requirements with ` | `. For example

```text
GUIDE.md: # Setup :: Describe the environment | Python
GUIDE.md: ## Check :: Explain offline tests | pytest
rules.py: def enabled(): :: Disabled by default | return False
rules.py: def attempts(): :: Initial budget | return 3
```

Each section is generated and retried separately. An independent checker still
needs to verify behavior. Structural and literal checks run again on repair and
resume. A matching phrase alone cannot establish correctness.

### Chat keyboard controls

Return sends the current message. Shift+Return inserts a line break.
Use Up on the first line to recall older prompts and Down on the last line
to move forward. Moving past the newest prompt restores the unsent draft.
The composer recalls up to 200 sent prompts per project and task. Notes and
imported handoffs are excluded. The general chat also restores advice replies.
The agent button reads Start agent on a fresh task and Send for follow-ups.

### Local Plan recovery

In 0.9.5, an Ollama Plan request that times out after at most 90 seconds of
waiting for a generation response retries once on the same model. The retry
uses up to 4,096 context tokens, disables thinking, retains the current request
and the last 1,600 characters of reference context, and omits the workspace
snapshot. Bcode labels the result so you can check file references. Requests
over 7,000 characters ask you to shorten the task instead of silently cutting
requirements. This does not retry tool actions, switch providers, or interrupt
the local GPU queue.
