# Configuration Reference

bb-code is configured through CLI flags, environment variables, and `.bb/settings.json`.

## Environment Variables

| Variable | Description |
|----------|-------------|
| `BB_CODE_PROVIDER` | Model provider: `ollama` or `openai-compatible` |
| `BB_CODE_OLLAMA_URL` | Ollama base URL |
| `BB_CODE_API_BASE_URL` | OpenAI-compatible API base URL |
| `BB_CODE_API_KEY_ENV_VAR` | Environment variable containing the remote API key |
| `BB_CODE_MODEL` | Default model name |
| `BB_CODE_TIMEOUT_SECONDS` | Model request timeout |
| `BB_CODE_VENV` | Local virtual environment path for ops scripts |
| `HOST` | Web UI bind host for `ops/startup.sh` |
| `PORT` | Web UI port for `ops/startup.sh` |

## Local Settings

Use the Settings panel in the web UI, or:

```bash
bb-code settings set --provider ollama --ollama-url http://localhost:11434 --model qwen2.5-coder:7b
bb-code settings test
```

Settings are saved to `.bb/settings.json` in the launch workspace so they survive browser refreshes and server restarts.

## Kubernetes Diagnostics

If `kubectl` and `gcloud` are on `PATH`, bb-code can include read-only cluster diagnostics in platform reports. It does not switch contexts, authenticate, restart workloads, delete pods, or deploy images by default.

## ForgeOps / k8s-monitor Integration

bb-code tracks ForgeOps as an optional submodule:

```bash
git submodule update --init --recursive integrations/k8s-monitor
```

The web UI detects the submodule and shows a `K8s Monitor` Run-panel link to the default ForgeOps dashboard at `http://127.0.0.1:8000/`. bb-code does not start ForgeOps automatically because ForgeOps may read Kubernetes credentials and cluster resources.

## OpenCode agent execution

Install the isolated, pinned runtime once:

```bash
bb-code opencode install
```

This installs `opencode-ai@1.2.27` under `~/.bb-code/opencode`. It does not replace a global OpenCode or `lildax` installation. The adapter checks the exact runtime version before executing; the `lildax` v2 preview uses a different API and is not supported by this adapter.

Configure Ollama or an OpenAI-compatible endpoint through the existing Settings panel. Open **Agent Chat**, enter a task, and select **Start agent**. For terminal use:

```bash
bb-code opencode status
bb-code opencode run "Fix the failing unit test and run the relevant tests"
bb-code runs list --json
```

The CLI stays in the foreground and prompts for each approval. Ctrl-C cancels the actual session. In the UI, **Allow once**, **Reject**, and **Cancel/Stop** control the live runtime; **Allow all for this task** enables run-scoped automatic approvals after an explicit scope confirmation, and **Ask before actions** revokes future approvals (already authorized operations continue). The backend serializes permission replies and revocation, filters requests by session, and never persists this permission into a new run; output and tool results refresh while it runs. A completed session means the agent stopped normally, not that its answer or code has been independently verified. A failed operation followed by a successful retry of the same operation is recorded as recovered. Unresolved tool or command errors yield `needs_review`; runtime/provider failures yield `failed`. Both remain visible with tool evidence.

### Model context

For Ollama, bb-code checks that the selected model advertises tool support and creates/reuses a `bb-code-agent-<model-hash>:32k` profile with `num_ctx=32768` and temperature `0.2`. This shares the selected model's weights; it does not download another model or change the original model/server settings. The named profile prevents the OpenAI-compatible endpoint's default 4K context from truncating the agent's tools and instructions. The profile remains installed for reuse. A larger context consumes more memory; choose a smaller model if it does not fit.

For other OpenAI-compatible providers, the runtime advertises a 32K context and 4K output budget. Configure the inference server's actual context separately. Existing provider API-key environment variables are used; keys and ephemeral server passwords are not saved in the run record.

### Isolation and review

Runs require a Git repository with an initial commit, selected at its root. Each run creates a detached worktree under `.bb/agent-runs/<id>/worktree`. A temporary Git index snapshots tracked changes and nonignored untracked files without changing the user's index or branch. `.bb` is excluded. Ignored dependencies, environment files and submodule working trees are not copied; any setup commands require approval.

Edits and shell commands require individual or explicit task-wide approval; read/search tools are allowed. Delegated agents and interactive question tools are disabled. The private runtime binds only to loopback with a random password and isolated configuration/data directories. An isolated worktree is not an OS sandbox: inspect shell commands and requests for access outside it before approving them.

After execution, the run shows changed paths, the diff, tool results, and the full `changes.patch` location. The displayed diff is capped at 200,000 characters; the saved patch is complete. Review and test in the retained worktree, then apply the reviewed patch to the original repository if desired:

```bash
git apply --check /absolute/path/to/changes.patch
git apply /absolute/path/to/changes.patch
```

bb-code never merges, commits to your branch, or pushes automatically. Worktrees and patches are retained after cancellation/failure. Clear removes completed run records only, not their worktrees. Remove a reviewed worktree explicitly with `git worktree remove <path>` when no longer needed.

Only one bb-code process may manage a workspace's agent runs, and only one run executes at a time in that workspace. Read-only `runs list/show` commands remain available from other processes. The legacy bookkeeping commands cannot complete, fail, or cancel managed OpenCode runs. Use the owning Runs panel or foreground CLI.

On orderly shutdown, managed sessions are aborted and private servers stopped. A supervisor watches the owner process through a pipe and stops the private runtime and its process group if the owner dies. After a crash, persisted active records are marked failed when the manager restarts; partial worktrees remain available for review. Cancellation returns promptly with `cancelling`, then becomes `cancelled` after cleanup, including during model preparation.

| Variable | Description |
|----------|-------------|
| `BB_CODE_OPENCODE_BIN` | Explicit path to the supported OpenCode binary |
| `BB_CODE_OPENCODE_PREFIX` | Installation directory override for `ops/install-opencode.sh`; set `BB_CODE_OPENCODE_BIN` when using a nondefault directory |
| `BB_CODE_AGENT_TIMEOUT` | Execution timeout after model/worktree preparation, including approvals, in seconds (default 1800) |

The existing `opencode_url` setting is not used by this managed adapter. Arbitrary external daemons are deliberately not attached because their version, permissions, model configuration and lifecycle are not owned by bb-code.

### Verification

The offline integration suite uses a real subprocess and HTTP peer to exercise lifecycle and permissions without model downloads:

```bash
pytest -q
```

The opt-in test creates a disposable addition-bug repository, permits only its one-file edit and unit-test command, independently reruns the test, and asserts that the source checkout is unchanged:

```bash
BB_CODE_LIVE_OLLAMA=http://alderaan.home:11434 \
BB_CODE_LIVE_MODEL=qwen3.5:9b \
pytest -q tests/test_opencode_live.py
```

This adapter currently targets macOS/Linux (POSIX process groups and file locks).


### Shared agent interface and installed packages

Agent Chat starts the same approval-gated execution shown in Runs. Both views show live output, approvals, cancellation, tool evidence, and retained diffs; reload restores run history. Plan, Debug, and Hints provide advice only. The former Auto-apply toggle is removed. Changes stay in the isolated checkout for review.

Wheels include the browser assets and logo. Install the optional pinned runtime using `bb-code opencode install` (requires npm), including when installing bb-code from a wheel without this repository's `ops` directory. `--prefix PATH` supports a custom location; set `BB_CODE_OPENCODE_BIN` to the printed binary path.

The Docker image includes Git, Node/npm, the pinned runtime, browser assets, and an init process. It runs as UID 10001, so mounted workspaces must be writable by that user. Build with `docker build -t bb-code .` and run with `docker run --rm -p 8791:8791 -v /path/to/repo:/workspace bb-code`. Configure a model endpoint reachable from the container; `localhost` refers to the container itself.

Browser regression (requires Node and Playwright): start `.venv/bin/python tests/browser/serve.py`, then run `node tests/browser/agent.cjs`. Set `PLAYWRIGHT_MODULE` or `CHROME_PATH` for an existing Playwright/Chrome installation. The fixture uses disposable repositories and a fake runtime.

Chat status separates runtime health (`runtime_checked_at`) from observed output/tool changes (`activity_at`). A quiet model is not reported as making progress merely because the runtime responds. Poll failures/timeouts show an unconfirmed connection state and retry. Agent Activity no longer opens automatically.


### Project continuity

Every agent request still uses a separate isolated execution runtime, but now receives bounded project-scoped context: up to six prior terminal runs (9,000 characters total) and up to 6,000 characters from `.bb/project-context.md`, `buildly_memory/current-focus.md`, and `buildly_memory/project_overview.md`. Only records for the original project root are included. Run context persists across app restarts via `.bb/runs.json`; handoff notes can capture setup performed outside bcode. Plan/Debug/Hints also receive this project context. Their standalone advice responses are not currently persisted as agent-run history.

Keep durable setup facts in `.bb/project-context.md` (local, omitted from agent snapshots) or the tracked Buildly memory files. Record the date, actual source-project path, runtime/start instructions, account roles, and references to local credential storage. Do not put passwords or API keys in notes. The note text and recent reported answers are supplied to the currently selected model provider; local Ollama remains the default. No database or credential file is opened automatically.

The prompt distinguishes the original workspace from its execution snapshot: ignored databases and services may exist only in the original location. It labels old assistant responses as reports, not verified facts, and explicitly warns that a completed run does not mean changes were applied. Work in a different checkout remains a separate project; an explicit handoff note can point to it.

Chat answers use Markdown and grow naturally within the main timeline. Tool/diff sections appear only when populated, and reading older content is preserved during polling.

### Read-only review answers

Questions and review requests use a bounded source-inspection agent followed by a
separate answer agent. Explicit requests to review and then edit remain ordinary
coding runs. Inspection permits read/glob/grep only, uses the isolated checkout
and a Git source inventory, and has a six-step model budget. The answer agent has
no tool permissions and receives excerpts of observed evidence and project context.
Its two-step budget avoids OpenCode's final-step prefill on the first response.

A missing guessed read path is retained as an inspection warning, not an unresolved
execution failure. Permission errors and failed commands remain failures. Empty
answers and short promises to continue are marked as needing review. These checks
do not certify the factual accuracy of model prose. Review replies show the final
answer; tool details remain available without appending a command transcript.

### Model response limits

The runtime advertises a 32K context and an 8K response budget. A response ending
with length is incomplete, not a successful task. Buildly Code requests up to
two continuations in the same session and workspace, with the same permissions.
It asks the agent to inspect current state before retrying an interrupted edit
and to make small edits rather than rewrite entire files. Duplicate polls of
the truncated response cannot trigger additional continuations. Cancellation
and the overall run timeout still apply.

If the model exhausts both continuations, the run is marked needs_review with
an explicit incomplete-task message. Collected changes remain available.
Content-filter stops are not retried. Neither a larger budget nor continuation
certifies the model's implementation or test claims.

The specific OpenCode error "SSE read timed out" uses the same continuation path
and shares its two-attempt limit with output truncation. Other provider errors
are not automatically treated as recoverable. This avoids silently retrying
authentication failures or bypassing content filters.

An empty final answer also uses the shared two-attempt recovery budget. Repeated
empty answers are incomplete/needs_review even if every inspection tool succeeded.
The fallback phrase "Agent finished" is not sufficient to certify completion.
