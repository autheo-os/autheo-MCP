# Autheo MCP — agent trust inspection prototype

Read-only MCP integration for Autheo DevHub and Marketplace. **60 tools / 5 resources**.
Built against the two source repositories pinned in [references/SOURCES.json](references/SOURCES.json).

## Frontend website

The [`frontend/`](frontend/README.md) directory contains the deployable product
website: an introduction to Autheo MCP, a searchable catalog of all 64 tools,
illustrative workflows, and platform-specific setup instructions.

```bash
python3 -m http.server 4173 --bind 127.0.0.1 --directory frontend
```

Open `http://127.0.0.1:4173`. See the [frontend guide](frontend/README.md) for
GitHub Pages and other static-host deployment options. The website does not host
the MCP server, request credentials, or execute Autheo operations.

## Optional agent trust inspection

This review branch extends v0.2 with **five read-only inspection tools** and
`autheo://agent-trust`. The sibling **Autheo Agent Environment** owns the local
prototype's identity, policy, simulated budgets, receipts and checkpoint handoffs.
MCP only verifies a short-lived signed public summary using an operator-pinned key.

```sh
python -m pip install -e '.[dev,trust]'
```

No private key, wallet custody, payment, approval override, mandate issuance or
live agent migration is exposed. No existing tool becomes policy-enforced simply
by enabling snapshot inspection. See [the trust bridge guide](docs/AGENT-TRUST.md).
This is a local prototype branch, not an activated production trust service.

## What works

- **Marketplace:** public listings/details/capacity, authenticated buyer orders,
  placement policies and settlement status, provider profile/listings/node bindings/
  orders/infrastructure reward accounting.
- **DevHub:** nodes, deployments, deployment resources, deployment-backed project
  discovery/settings, builds and log tails, overview/cluster/mesh/security/wallet reads.
- **Private bridge:** HMAC-signed L0 advertisement reads, with optional private-CA
  and client-certificate files for the gateway's mTLS transport.
- **Simulation:** exact-decimal listing price estimates. No reservation, checkout
  quote, payment, allocation, purchase or deployment is created.
- **Chain:** CometBFT read RPC and independently configured Cosmos REST reads.
- **THEO display prices:** Marketplace `/api/market/theo`, or an explicit JSON feed;
  stale/unavailable values are not used for conversions.

This is an implementation verified with local contract fixtures and real MCP stdio
sessions, **not proof of access to a live Autheo installation**. Configure actual
service URLs and credentials separately. No Gateway connector is enabled automatically.

## Run

```bash
python -m venv .venv
# Activate your environment, then:
python -m pip install -e '.[dev]'
autheo-mcp
# equivalent:
python -m autheo_mcp.server
```

On Windows, use the same commands inside a virtual environment on your preferred drive.

If `python -m venv` fails with "ensurepip is not available" (Debian/Ubuntu without
`python3-venv`, no sudo), create the venv without pip and bootstrap it:

```bash
python3 -m venv --without-pip .venv
curl -fsSL https://bootstrap.pypa.io/get-pip.py -o /tmp/get-pip.py
.venv/bin/python /tmp/get-pip.py
.venv/bin/python -m pip install -e '.[dev,trust]'
```

## Autheo testnet

Six read tools target the public Autheo testnet (EVM chain id 21270, Cosmos chain `autheo_21270-1`) and are always
on. They use fixed testnet endpoints (override with `AUTHEO_TESTNET_EVM_RPC`, `_COSMOS_RPC`, `_REST`, `_EXPLORER`, `_FAUCET`),
so they cannot reach another network whatever `AUTHEO_PROFILE` says. `AUTHEO_PROFILE=testnet` also points the generic
chain tools at the testnet and sets the bank denom to `aauth`.

| Tool | What it does |
| --- | --- |
| `autheo_testnet_status` | Live health: chain ids, block heights, gas price, sync, app version, bonded stake, explorer totals, faucet |
| `autheo_testnet_balance` | THEO balance for a `0x...` or `tautheo1...` address |
| `autheo_testnet_evm_rpc` | Allow-listed read-only EVM JSON-RPC methods |
| `autheo_testnet_cosmos_query` | GET on Cosmos REST (`/cosmos/`, `/ethermint/`, `/ibc/`, `/autheo/`) |
| `autheo_testnet_explorer` | GET on the Blockscout v2 API |
| `autheo_testnet_faucet_info` | Faucet URL (a web form; not automated) |

With `AUTHEO_ENABLE_WRITES=1` two more tools relay a transaction that was **already signed**: `autheo_testnet_send_raw_transaction`
and `autheo_testnet_broadcast_cosmos_tx`. Both preview unless `confirm=true`, check the endpoint's chain id first, and hold no key.

## DevHub write tools (opt-in)

The default server is read-only (60 tools). Set `AUTHEO_ENABLE_WRITES=1` to add ten tools that change DevHub:

`autheo_devhub_check_project_name` (read-only) tells you whether a name is free and `autheo_devhub_get_project` now answers not-found for a name that does not exist. A deploy with no `project` gets a readable name derived from the repository, the same in the preview and the confirmed call, and `wait=true` waits for the build and returns its url.

`autheo_devhub_deploy_git`, `autheo_devhub_redeploy_project`, `autheo_devhub_promote_deployment` (also rolls back),
`autheo_devhub_set_env_var`, `autheo_devhub_delete_env_var`, `autheo_devhub_attach_domain` and `autheo_devhub_delete_project` (permanent; needs `confirm_name`).

**Databases.** Read tools `autheo_devhub_list_databases`, `autheo_devhub_get_database` and `autheo_devhub_database_health` work by id or name. Write tools `autheo_devhub_create_database` (postgres, redis, blob, queue, vector, pubsub, realtime, sqlite or supabase, for a project; waits until ready), `autheo_devhub_delete_database` (permanent; needs `confirm_name`) and `autheo_devhub_rotate_database_credentials`. `autheo_devhub_database_health` adds `warnings` when apps may not be able to reach the database (no public database hostname, or an advertised endpoint on a different host than this DevHub). It reports healthy only when the status is ready and the mode is live, and also checks that the project received the connection env vars (`attached_to_project`). Create a database after the project exists, using the project name the deploy returned: a deploy whose name is taken gets a suffix (for example `datadeck-1ad2`). Secrets are never returned: DevHub injects the connection string into the project's environment, and the tools show only host, port, database, user and the names of the env vars an app receives.

With an API key the deployment listing is built from each project's production deployment, and a redeploy that DevHub answers 404 to reuses the repository remembered from the last deploy made through this MCP (kept in `~/.autheo-mcp/deployed-repos.json`, or `AUTHEO_MCP_STATE`).

Every write tool previews by default: it returns the request it would send and sends nothing until it is called with
`confirm=true`. Environment variable values are never echoed. Deploys follow the build with `autheo_devhub_get_build`
and `autheo_devhub_get_build_logs`. Blockchain write tools are not included; they come with the chain.

## Hosted DevHub (couchflare.com)

**Starting a DevHub-compatible project.** `autheo_devhub_format_template(project, site_dir)` returns every file of a static project that deploys on DevHub as is (one `vercel.json`, `fluid.json`, root redirect, `.vercelignore`, a starter site); `autheo_devhub_format_check(files)` checks a `{path: text}` file set against the format and says what to fix. Both are pure and read-only: the agent writes the files. Format reference: https://github.com/autheo-os/devhub-format.

**Where a deployed app lives.** The hosted DevHub deploys each project to
`https://<project>.couchflare.app`. `couchflare.com` is the backup address of the DevHub
dashboard and API (`https://couchflare.com/cloud`; the main address is
`https://dev.autheo.com/cloud`), not an app address, and it answers 200 for any
hostname, so never use it to check an app. With `AUTHEO_PROFILE=dev` the deploy tools
return the `couchflare.app` address and probe it. Set `AUTHEO_APPS_DOMAIN` to use a
different apps domain.

The hosted DevHub serves the Hive admin API under the **`/cloud`** prefix of its
web origin. The bare origin redirects to Clerk sign-in, so pointing
`AUTHEO_DEVHUB_URL` at `https://couchflare.com` fails with HTTP 307.

```bash
export AUTHEO_PROFILE=dev            # = AUTHEO_DEVHUB_URL=https://couchflare.com/cloud
export AUTHEO_HIVE_API_KEY=...        # DevHub → API keys; or AUTHEO_HIVE_JWT
export AUTHEO_HIVE_TEAM=personal      # or your team slug
autheo-mcp
```

`autheo_devhub_status` / health works without credentials (`/cloud/healthz`);
every data route answers 401 until a key or session is configured. Errors from
DevHub calls now name the likely fix (missing `/cloud`, missing/rejected
credentials, anonymous session) without reflecting response bodies. Explicit
`AUTHEO_*` variables always override the profile. The Marketplace is a separate
origin; `/cloud/v1/marketplace/*` is not served by the hosted DevHub.

All configuration comes from the process environment. `.env.example` documents
names but is not automatically loaded. Never put credentials in MCP tool arguments.

| Setting | Meaning / default |
| --- | --- |
| `AUTHEO_PROFILE` | `local` (default) or `dev` (hosted DevHub at `https://couchflare.com/cloud`); explicit variables win |
| `AUTHEO_DEVHUB_URL` | Hive admin API base; default `http://127.0.0.1:8786` (`https://couchflare.com/cloud` with `AUTHEO_PROFILE=dev`) |
| `AUTHEO_HIVE_JWT` / `AUTHEO_HIVE_API_KEY` | DevHub bearer identity; JWT takes precedence |
| `AUTHEO_HIVE_TEAM` | DevHub team; default `personal`; never forwarded to Marketplace |
| `AUTHEO_DEVHUB_PROJECTS` | Comma-separated project names used for discovery when the hosted API refuses the deployment listing for an API key |
| `AUTHEO_ENABLE_WRITES` | Set to `1` to register the ten DevHub write tools (off by default) |
| `AUTHEO_MARKETPLACE_API_URL` | Marketplace application origin; **unset by default** |
| `AUTHEO_MARKETPLACE_BEARER_TOKEN` | Valid Clerk Marketplace session for buyer/provider reads; roles verified upstream |
| `AUTHEO_MARKETPLACE_URL` | **Private** DevHub bridge origin; legacy default is DevHub URL, not the public Marketplace |
| `AUTHEO_MARKETPLACE_HMAC_KEY_ID` / `AUTHEO_MARKETPLACE_HMAC_SECRET` | Private bridge signing credentials |
| `AUTHEO_MARKETPLACE_CA_FILE` | Private gateway CA certificate file |
| `AUTHEO_MARKETPLACE_CERT_FILE` / `AUTHEO_MARKETPLACE_KEY_FILE` | Private gateway client certificate/key files; set both |
| `AUTHEO_RPC_URL` | CometBFT RPC; default `http://127.0.0.1:26657` |
| `AUTHEO_REST_URL` | Independent Cosmos REST base; default `http://127.0.0.1:1317` |
| `AUTHEO_EVM_RPC_URL` | Existing service client setting; no new EVM tools wired in this release |
| `AUTHEO_PRICE_FEED_URL` | Optional complete URL for JSON `{price_usd: number, status: "live"}`; also accepts Marketplace `priceUsd` |
| `AUTHEO_ORACLE_URL` | Legacy wallet-config base; fallback metadata only, not a USD oracle |
| `AUTHEO_REQUEST_TIMEOUT` | Seconds per HTTP request; default 30 |
| `AUTHEO_NETWORK` | Display label; default `autheo-mainnet`, not a chain verification |

Clerk sessions are expiring credentials, not fabricated API keys. Obtain/refresh
through the deployment's authorized sign-in flow. This MCP does not mint sessions
or select another tenant using tool parameters. Private mTLS files must be supplied
by the operator; the private gateway may not be reachable from a desktop network.

## First tools to use

1. `autheo_get_integration_guide` and `autheo_get_server_info` — local setup/capability map.
2. `autheo_marketplace_list_listings` — real commercial supply, optional type/region filters.
3. `autheo_marketplace_get_listing` and `autheo_marketplace_estimate_listing` — detail and
   local arithmetic; estimates explicitly say `authoritative_quote: false`.
4. `autheo_marketplace_list_orders`, `autheo_get_order`, placement/settlement tools —
   authenticated read-only lifecycle visibility.
5. `autheo_devhub_list_deployments`, `autheo_devhub_get_build_logs`, `autheo_devhub_status` —
   infrastructure inspection.

Resources: `autheo://network`, `autheo://marketplace`, `autheo://capabilities`,
`autheo://integrations`. Full tool list is discoverable using MCP `tools/list`.

## Important corrections from 0.1

- `/deployments` is the real DevHub listing route; `/healthz` returns plain text.
- DevHub has no general `/v1/projects`, `/v1/jobs`, or `/v1/estimate` in the pinned
  code. Project names are derived from deployments with `complete_inventory: false`;
  jobs map to build reads. Logs preserve `{ts_ms,line}` records from `lines`.
- `autheo_get_order` now reads a **Marketplace order**, not a DevHub deployment.
  Use `autheo_devhub_get_deployment` for deployments.
- `autheo_compute_quote` / `autheo_storage_quote` return unavailable/null pricing,
  never invented THEO rates. GPU requirements no longer silently get a CPU-only price.
- Legacy compute/storage searches inspect **reported hardware**, not purchasable
  inventory; missing capacity, price or reputation cannot satisfy a requested filter.
- Legacy `autheo_get_provider` and reputation tools remain DevHub-node inspection,
  not Marketplace provider identity. Use `autheo_marketplace_provider_view` for own
  commercial provider data; public listing responses contain provider summaries.
- Marketplace decimal THEO amounts remain strings. Local estimates require matching
  listing/time units; no hidden month/day conversion or assumed fees.
- Credentials are separated by client, redirects are refused, and DevHub/Marketplace HTTP errors
  do not reflect response bodies. No automatic retries or proxy-env credential routing.
- Unwired experimental modules under `tools/` and `resources/` are **not supported
  capabilities**. The registered surface is defined by `server.py`, not those files.

## Validation

```bash
python -m pytest tests -q
python -m ruff check src tests review/smoke_upgrade.py
python -m mypy src/autheo_mcp
python review/smoke_upgrade.py
```

The protocol check launches both module and console entrypoints, calls all 54 tools
against localhost fixtures, reads all five resources, checks semantic results and
invalid input, and rejects any non-read HTTP operation except read JSON-RPC.
See [docs/INTEGRATION-CONTRACTS.md](docs/INTEGRATION-CONTRACTS.md) for route evidence,
and [docs/UPGRADE-RESULTS.md](docs/UPGRADE-RESULTS.md) for the verification summary.
Generated test logs and local delivery records are not committed.

## Source and licensing

MCP package metadata retains its existing MIT designation. Upstream reference
repositories retain **their own terms**, not this package's license. In particular
DevHub's checked-in `LICENSE.md` is restrictive; it must not be described as MIT or
as freely redistributable. Only pinned repository URLs and commit identifiers are included here. Third-party
source snapshots are excluded from this PR and package builds. No backend deployment
or platform-source modifications were performed.

## Attribution

The v0.2 DevHub and Marketplace integration upgrade was contributed by
[SolutionsAsService](https://github.com/SolutionsAsService).
