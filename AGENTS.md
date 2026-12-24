# AGENTS.md

Guidance for coding agents (Claude Code loads it through `CLAUDE.md`; Codex reads it directly). Also read [GUIDELINES.md](GUIDELINES.md): architecture rules, testing and code style. Path-scoped rules are in `.claude/rules/`, and task skills in `.claude/skills/`.

## Project Overview

Property Shared is a FastAPI service + pure-Python core library for UK property data. It integrates:
- **PPD** (Price Paid Data) - Land Registry transactions via SPARQL/Linked Data API
- **EPC** - Energy Performance Certificates (requires API credentials)
- **Rightmove** - Property listings via scraping with built-in politeness
- **Planning** - UK council planning applications via vision-guided browser automation (99 verified councils)
- **Stamp Duty** - SDLT calculator with April 2025 bands, additional property/FTB/non-resident surcharges
- **Block Analyzer** - Groups PPD transactions by building to find bulk-buy opportunities
- **Companies House** - Company search and lookup via free API (requires API key)
- **ONS area rents** - Official average private rents by local authority (Price Index of Private Rents, OGL), from a packaged monthly file; no network call and no key

## Commands

```bash
# Install dependencies (dev tooling installs by default via [dependency-groups])
uv sync

# Run API server
uv run --extra api --env-file .env property-api              # production mode
uv run --extra api --env-file .env uvicorn app.main:app --reload  # dev mode with reload

# Run CLI (core mode - no server needed)
uv run --extra cli property-cli meta
uv run --extra cli property-cli ppd comps "SW1A 1AA" --months 24
uv run --extra cli property-cli rightmove search-url "SW1A 1AA"
uv run --extra cli property-cli calc stamp-duty 300000
uv run --extra cli property-cli ppd blocks "B1 1AA"
uv run --extra cli property-cli companies search "Tesco"
uv run --extra cli property-cli analysis yield "NG1 1AA"
uv run --extra cli property-cli analysis rental "NG1 1AA"

# CLI targeting running API (add --api-url)
uv run --extra cli property-cli ppd comps "SW1A 1AA" --api-url http://localhost:8000

# Full validation (lockfile check, pre-commit, all extras, full suite) —
# run this, don't hand-assemble the extras yourself; it's the same
# entrypoint CI and the release gate use.
./scripts/validate.sh                        # unit tests (mocked)
RUN_LIVE_TESTS=1 ./scripts/validate.sh        # + live network tests

# Single test
uv run --extra api --extra apps --extra cli pytest tests/test_ppd_service_live.py -v
```

## Git safety

Before any git mutation (checkout/switch/reset/rebase/clean/commit --amend):
confirm `git status` and `git branch --show-current` name the intended
worktree and branch. Use `-C <path>` or a `cd` you've checked the exit code
of — never assume the shell's cwd. If a prerequisite command fails, stop;
don't run the next step against whatever directory you happen to be in.
Re-check branch/status after the final edit or rebase, not only before.
`reset --hard`, `clean -f`, or discarding uncommitted work needs explicit
user approval every time — never an automatic recovery step.

## Fly.io Deployment — Two Apps, One Repo

This repo deploys to **two separate Fly.io apps** with different Dockerfiles and configs:

| App | Fly config | Dockerfile | URL | What it is |
|-----|-----------|-----------|-----|------------|
| `property-shared` | `fly.toml` | `Dockerfile` | property-shared.fly.dev | FastAPI REST API (`/v1/`) + the canonical MCP surface (`/mcp`), `/health`, 2GB RAM |
| `propertydata` | `fly.app.toml` | `Dockerfile.app` | propertydata.fly.dev | The same MCP surface served standalone (transition only), `/health`, 512MB |

There is **one MCP surface**, `property_app` (#101). `property-shared.fly.dev/mcp` is the canonical endpoint: it serves `property_app`'s tools and Prefab dashboards plus the older tool names (`register_legacy_tools` in `app/mcp/server.py`). `propertydata.fly.dev/mcp` serves `property_app` alone until its retirement is decided; keep both working until then. Dashboards render in hosts that support MCP Apps; every dashboard also returns a text summary for hosts that don't.

**Restricted sources** (`property_app/access.py`): everything built on Rightmove data (listing tools, the rent and yield tools and dashboards, legacy `rental_analysis`/`property_yield`, `/v1/rightmove/*`, `/v1/analysis/*`) is switched off unless `RESTRICTED_SOURCES_ENABLED=true` (off by default and in both Fly configs; turning it on is an owner decision), then needs a key from `RIGHTMOVE_API_KEYS` (Bearer or `X-API-Key`) on both endpoints, for authorised internal testing only, and fails closed when no keys are set. `property_dashboard` and `/v1/property/report` fall back to Land Registry data without a key. Gated tools (and `property_dashboard`) are excluded from the response cache. New capabilities use source-neutral names (`listing_search`, not `rightmove_search`) and say where their data came from.

**Metrics** are not public: set `METRICS_PORT` to serve Prometheus on a private port (Fly scrapes it via `[metrics]` in `fly.toml`). `/health` reports `version` and `git_sha`.

**Releasing and refreshing the snapshot:** see
[`docs/ops/release-and-refresh-runbook.md`](docs/ops/release-and-refresh-runbook.md).
A code release and a snapshot refresh are independent operations — a refresh
needs no version bump and no deploy. Release by publishing a GitHub Release, not
by deploying locally: `fly deploy` ships the working directory, not a commit.
Publishing a release deploys both Fly apps, so it is the owner's decision.

CI (`ci.yml`) runs on pull requests only, not on pushes to `main`: a PR's green
check can be stale against current `main`, so re-run `./scripts/validate.sh` on
the merged `main` before a release.

**Deploy manually:**
```bash
# property-shared (default)
fly deploy --ha=false

# propertydata (must specify config)
fly deploy --config fly.app.toml --ha=false
```

**CI (release.yml)** — runs both on `release: published`. Requires two GitHub secrets:
- `FLY_API_TOKEN` — scoped to `property-shared` (`fly tokens create deploy -a property-shared`)
- `FLY_API_TOKEN_PROPERTYDATA` — scoped to `propertydata` (`fly tokens create deploy -a propertydata`)

## Architecture

```
property_core/              # Pure Python library (no FastAPI, no DB assumptions)
├── models/                 # Domain Pydantic models
│   ├── ppd.py              # PPDTransaction, PPDCompsResponse, SubjectProperty, etc.
│   ├── epc.py              # EPCData
│   ├── rightmove.py        # RightmoveListing, RightmoveListingDetail
│   ├── report.py           # PropertyReport, YieldAnalysis, RentalAnalysis, etc.
│   ├── block.py            # BlockUnit, BlockBuilding, BlockAnalysisResponse
│   └── companies_house.py  # CompanyRecord, CompanySearchResult, CompanyOfficer
├── ppd_client.py           # Transport: Land Registry SPARQL + Linked Data API → typed models
├── epc_client.py           # Transport: EPC registry (async) → typed EPCData models
├── rightmove_scraper.py    # Transport: listings scraper (sync) → typed Pydantic models
├── rightmove_location.py   # Transport: search URL builder (sync)
├── postcode_client.py      # Transport: postcodes.io → typed PostcodeResult model
├── companies_house_client.py # Transport: Companies House API (sync httpx, basic auth)
├── ppd_service.py          # Domain service: PPD comps, search, stats (sync)
├── planning_service.py     # Domain service: council matching + URL building (sync)
├── report_service.py       # Orchestrator: multi-source aggregation (async)
├── rental_service.py       # Rental analysis with optional yield calculation (async)
├── yield_service.py        # Yield analysis: PPD sales + Rightmove rentals → YieldAnalysis
├── area_rent_service.py    # ONS official area rents + yield from authorised figures (no listing data)
├── interpret.py            # Opt-in interpretation helpers (classify_yield, generate_insights, etc.)
├── enrichment.py           # EPC enrichment pipeline + compute_enriched_stats()
├── address_matching.py     # Fuzzy address matching for EPC enrichment
├── stamp_duty.py           # SDLT calculator: April 2025 bands, surcharges, FTB relief
├── block_service.py        # Block analyzer: groups PPD transactions by building
├── planning_scraper.py     # Vision-guided planning portal scraper (Playwright + OpenAI)
└── planning_councils.json  # Verified council database (99 councils, 6 system types)

app/                        # FastAPI service (thin HTTP wrapper)
├── api/v1/                 # Versioned routers (import directly from property_core)
├── mcp/server.py           # Plain FastMCP server — tools only, no Prefab UI (property-shared.fly.dev/mcp)
├── schemas/                # API envelope models (convenience re-exports from core)
├── core/config.py          # Settings via pydantic-settings (reads .env)
└── web/                    # Demo UI at /demo

property_cli/               # Typer CLI (imports only from property_core)
└── main.py                 # All commands; --api-url switches to HTTP mode

property_app/               # FastMCP MCP app server (4th consumer of property_core)
├── server.py               # FastMCP tools + Prefab dashboards entry point
├── tools.py                # @mcp.tool() definitions
└── dashboards/             # Prefab UI dashboard views

tools/                      # Local operator tooling. NOT in the published wheel.
├── ons_pipr/               # Builds property_core/data/ons_pipr.json from an ONS release workbook
└── ppd_snapshot/           # PPD snapshot build + validation pipeline, and the
                            # local shadow-corpus rehearsal. Local build only;
                            # distribution scope is determined but its hosting
                            # and transport are not designed or built — see
                            # docs/ops/ppd-snapshot-build.md
```

**Three-layer separation**:
- Transport clients (HTTP/SPARQL → typed Pydantic models)
- Domain services (orchestration → typed Pydantic models)
- Consumer layers: API, MCP app, CLI (all import directly from property_core)

**Data flow**: Consumer → Core service (domain logic) → Core client (network)

## Key Patterns

- **Dual-mode CLI**: Commands call `property_core` directly by default (fast, offline-capable). Add `--api-url` to route through the HTTP API instead.
- **Domain service guardrails**: `property_core/ppd_service.py` enforces limits (MAX_LIMIT=200, FORM_MAX_LIMIT=50) and normalizes responses. API routers are thin wrappers.
- **`raw` field pattern**: Transport-parsed models carry a `raw: dict | None` field (PPDTransaction, EPCData, RightmoveListing, CompanyRecord, PostcodeResult). Report, block, planning, and aggregate models do NOT have raw fields.
- **Core returns data, consumers interpret**: `property_core` services return raw numbers only (yield %, counts, price differences). Interpretation labels ("strong"/"weak", "good"/"insufficient", key insights) are generated by consumers using opt-in helpers from `property_core.interpret` — `classify_yield()`, `classify_data_quality()`, `classify_price_position()`, `estimate_value_range()`, `generate_insights()`.
- **Configurable defaults**: Parameters have defaults but are overridable — `auto_escalate=False`, `additional_property=False`, `filter_outliers=True`, `property_type="F"`, `thin_market_threshold=5`.
- **Area stats**: `PPDCompsResponse` includes `percentile_25`, `percentile_75` for price quartiles. When an address is provided and found, also includes `subject_price_percentile` (0-100) and `subject_vs_median_pct` (e.g., +10.8 means 10.8% above median).
- **EPC enrichment**: PPD comps can be enriched with EPC floor area via `enrich_epc=true` on the comps endpoint (or `--enrich-epc` in CLI). Groups comps by postcode, runs ONE summary search per distinct postcode, selects a unique candidate per comp (identity evidence only — an exact UPRN, or an exact address up to case, punctuation and a leading `Flat`/`Apartment` designator — refusing rather than guessing otherwise), then fetches ONLY that certificate — cached by certificate number. Attaches derived fields (`epc_floor_area_sqm`, `price_per_sqft`, `epc_rating`, etc.) plus the matched cert (`epc_match`), `epc_match_score` (always 100) and `epc_match_method` (`uprn` / `exact_address` / `address_designator_normalized`). Comps with no unique match are left un-enriched. After enrichment, call `compute_enriched_stats()` to populate `median_price_per_sqft` and `epc_match_rate`.
- **Standalone rental analysis**: `analyze_rentals(postcode, purchase_price=N, filter_outliers=True)` returns rental market stats (median/average rent, listing count) with optional gross yield calculation. Rental range uses IQR-based outlier filtering by default.
- **Station distance rounding**: `fetch_listing()` rounds station distances to 1 decimal place (e.g., "1.9 miles" not "1.8666295329683218 miles").
- **Live test gating**: Tests making real network calls check `RUN_LIVE_TESTS=1` and skip gracefully on 503 or missing credentials.

## Environment Variables

Create a `.env` file in the repo root (gitignored) with the variables you need.

> **Leave optional variables out entirely rather than assigning them empty.**
> `KEY=` sets an empty string, which is not the same as unset: `os.getenv("KEY",
> "default")` returns `""`, so the default never applies. This bit the EPC live
> tests, which sent an empty postcode upstream.

Key variables:
- `EPC_API_TOKEN` - Required for EPC endpoints (GOV.UK Bearer API, England & Wales).
  `EPC_API_EMAIL` / `EPC_API_KEY` are deprecated: the service they authenticated against was retired.
- `RIGHTMOVE_DELAY_SECONDS` - Rate limit delay (default 0.6s)
- `OPENAI_API_KEY` - Required for planning scraper (vision extraction)
- `PLAYWRIGHT_PROXY_URL` - Optional residential proxy for planning scraper (councils block datacenter IPs)
- `COMPANIES_HOUSE_API_KEY` - Required for Companies House endpoints (free key from https://developer.company-information.service.gov.uk/)
- `COMPANIES_HOUSE_SANDBOX` - Set to `true` to use sandbox API (default `false`)

## Using as a Library

Install from PyPI: `pip install property-shared`

```python
# Services and functions
from property_core import PPDService, PlanningService, PropertyReportService
from property_core import PricePaidDataClient, EPCClient, RightmoveLocationAPI, PostcodeClient
from property_core import CompaniesHouseClient, analyze_blocks
from property_core import fetch_listings, fetch_listing, analyze_rentals
from property_core import calculate_yield, calculate_stamp_duty
from property_core import enrich_comps_with_epc, compute_enriched_stats

# Models (available at top level since v1.2)
from property_core import (
    PPDTransaction, PPDCompsResponse, PPDTransactionRecord,
    EPCData, RightmoveListing, RightmoveListingDetail,
    PropertyReport, YieldAnalysis, RentalAnalysis,
    BlockAnalysisResponse, CompanyRecord, StampDutyResult,
)

# Planning scraper (requires playwright, openai)
from property_core.planning_scraper import scrape_planning_application, search_planning_by_postcode
```

## MCP Servers

One MCP surface (`property_app`), served at two addresses during the transition:

| Address | Entry point | What it serves |
|--------|------|-----|
| `property-shared.fly.dev/mcp` (canonical) | `app/main.py` → `property_app.server.create_http_app()` | `property_app` tools and dashboards + legacy tool names |
| `propertydata.fly.dev/mcp` | `property_app/server.py` | `property_app` tools and dashboards |

Add new tools to `property_app`, not `app/mcp/server.py` (which now only holds the legacy-name registrations). Local dev: `.mcp.json` includes `property-shared-local` pointing to `http://localhost:8000/mcp` (running via `property-api`).
