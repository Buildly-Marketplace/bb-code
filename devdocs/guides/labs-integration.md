# ProductLabs integration

Buildly Code includes a purpose-built, read-only Labs adapter instead of embedding a full bb-agent-manager fork. It reuses the upstream API contract, not its model routing, memory/workflow automation, or server deployment stack. Existing generic Buildly MCP connections remain available.

## Configuration

1. Open **ProductLabs** or **MCP Connections → Buildly Labs · built-in local MCP**.
2. Set the Labs HTTPS URL (default `https://productlabs.app`). HTTP is accepted only for loopback development fixtures. `/api` and `/api/v1` suffixes are normalized.
3. Create a token in Labs Settings → API keys with `read:products` and `read:backlog`. Save it in Keychain or the backend session. `LABS_API_TOKEN` overrides stored tokens. Tokens are bound to the configured server URL. No token values are returned to the browser after saving.
4. Fetch Products & repos, select a product, and link it to the current folder. Use the existing project picker for another local checkout. A product can link to multiple folders; its product cards can open those saved folders.
5. Browse work items and select **Add to agent prompt**. This composes a task; it does not start execution. Choose the desired model before sending.
6. Optionally enable Labs MCP for new agent runs in that folder. All three tools are read-only and use the existing agent approval policy. The model/provider is unchanged.

Settings and folder links live in the user data directory's `labs.json`, not the Git repository. Changing servers clears product links and opt-ins. Remove saved tokens in Labs settings; environment credentials remain until removed from the environment. Existing runs retain their launch-time settings and credentials until stopped.

## API contract and scope

| UI/tools | Endpoint | Behavior |
|---|---|---|
| Products / repositories | `GET /api/v1/products` | One page; reads repository URL fields on products and their metadata |
| Features / issues | `GET /api/v1/backlog` | Product-filtered page, then filter by `type` / `item_type` |
| Punchlist | `GET /api/v1/punchlist` | Product-filtered page using Bearer-token team access |
| Tasks | `GET /api/v1/tasks` | Product-filtered page using Bearer-token team access |

Uses `Authorization: Bearer`, no redirects, and no remote mutations. Features/issues preserve the upstream next offset even when filtering returns no matches. Pages default to 25 items, max 100; responses are capped at 2 MiB, descriptions at 8,000 characters. Requests have a 10-second socket timeout and a 10-second read budget; MCP allows 25 seconds. Only normalized work-item fields are returned. There is no unbounded prefetch or persistent response cache.

Repository URLs come from `github_repo_url`, `repository_url`, or `repo_url` at product/metadata level. This is not a separate GitHub repository inventory or automatic clone service. OAuth browser login, remote status updates, comment writes, and full bidirectional synchronization are outside this first version.

Compatibility sources:
- [bb-agent-manager Labs tools](https://github.com/Buildly-Labs/bb-agent-manager/blob/main/bb_agent_manager/tools/buildly_labs.py), reviewed blob `e12c74e4b39fd2a10f19a6ffb13c8b8536f255bd`.
- Local Labs HTMX frontend `app/public_api.py` and `app/products.py`, checkout `16b0ae0d57247e981a129a0f2d8e87b00929e4b7`, for punchlist/tasks Bearer authentication and repository metadata.
- [MCP stdio](https://modelcontextprotocol.io/specification/2025-06-18/basic/transports) and [lifecycle](https://modelcontextprotocol.io/specification/2025-06-18/basic/lifecycle).

Authenticated production Labs compatibility needs a user-provided token. Local contract tests do not prove a particular deployed Labs version exposes every endpoint; unsupported endpoints show a clear error.

## Runtime and performance

`labs_client.py` is shared by the UI and `labs_mcp.py`. The MCP worker uses Python standard-library JSON-RPC over stdio. It exposes `labs_products`, `labs_work_items`, and `labs_repositories`, with no model dependencies or listeners. Startup and tool discovery do not contact Labs; the worker blocks on stdin when idle. The existing agent process supervisor owns its lifecycle. Browsing uses the existing backend directly and does not spawn a worker.

Initial measurement on this development Mac, source Python worker: 147.6 ms cold handshake, 22,496 KiB RSS initially and 17,248 KiB after two idle seconds; accumulated CPU remained 0.09 seconds across that idle interval. This is a sample, not a cross-machine guarantee or a measurement of the entire application. Disabled integration creates zero additional processes. Run `python ops/benchmark-labs.py` to reproduce without a Labs token/network call. A packaged worker can be supplied as command arguments. The extracted 0.4.0 Mac worker also passed a real stdio-to-fixture-HTTP request: first launch was 1,810.8 ms, next launch 207.1 ms; idle RSS settled at 24,352 / 19,776 KiB, with CPU time unchanged across each two-second idle sample. The first sample ran concurrently with other package checks. These measurements exclude the main app and OpenCode runtime.

For other MCP clients, use `bcode-labs-mcp` after installing the Python package, or the Mac bundle's `Contents/Resources/backend/buildly-code-backend --bb-internal bb_code.labs_mcp`. Supply `LABS_BASE_URL`, `LABS_API_TOKEN`, and optional `BUILDLY_PRODUCT_UUID` through your client's secret/environment mechanism. No credentials belong in tool arguments.

## Verification

- `python -m pytest tests/test_labs.py -q`: real fixture HTTP reads, pagination/filtering, credential isolation, request limits, disabled behavior, and real stdio lifecycle/tool execution.
- `BB_TEST_MCP_RUNTIME=1 python -m pytest tests/test_labs.py -q`: also verifies discovery through the pinned OpenCode runtime.
- Start `python tests/browser/serve.py`, then `node tests/browser/labs.cjs`: disposable Labs fixture, no background fetch, repository links, product bindings, pagination, HTML escaping, prompt review, punchlist, and reload.
- Full Python and browser regression suites cover the existing IDE and approval flows.

Release verification for 0.4.0: 148 Python tests passed, one unrelated opt-in test skipped; all four browser suites passed. Extracted installer signature, bundled backend/assets, owner-disconnect shutdown, and the frozen Labs worker fixture request passed. Production Labs authentication was not exercised because no Labs credential was configured.

## ProductLabs and optional GitHub comparison

ProductLabs owns issue state. Refresh uses the product-linked bearer-token backlog API. ProductLabs installations may use either product_id or product_uuid, so both query fields carry the same ID. Rows explicitly identifying another product are discarded. A missing link or failed request never triggers a GitHub fallback.

Use Developer tools in the ProductLabs dialog to compare the current linked product with the folder's GitHub origin. The comparison reads the current backlog page and 25 recent GitHub issues. Only the github_issue_url field on the record or in metadata determines a match. Text in issue descriptions never selects a repository. This is a review aid, not a write operation.

Before enabling write synchronization, verify the ProductLabs deployment's issue mapping and permissions. Its product-key write API uses different credentials from the read-only team token. Keep sync server-side, store stable external IDs and require preview and confirmation for publication. Test idempotent retries and conflicting edits before enabling writes.
