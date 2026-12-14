# Bounty Radar

A bounty-tracking AI agent built with **OpenMinion 0.1** for **Cortensor Hackathon #5**
(DoraHacks, deadline 2026-12-19).

**Job in one sentence:** Bounty Radar watches make.fun, DoraHacks, and Superteam
Earn for new free bounties and hackathons, filters them against the user's
criteria, and returns a ranked Markdown report — so a builder never misses a
free bounty worth entering.

## How it works

One OpenMinion `Agent` with a durable session (`bounty-radar-daily`), three
read-only tools, and a fixed instruction set:

| Component | How Bounty Radar uses it |
|---|---|
| OpenMinion: Agent execution | `Agent.run()` with instructions + `forced_tools` so every scan actually fetches all three sources |
| OpenMinion: Tools | Three `@tool(min_scope="READ_ONLY", idempotent=True)` fetchers: `fetch_makefun_competitions`, `fetch_dorahacks_events`, `fetch_superteam_listings` |
| OpenMinion: Sessions | Durable `session_id` (`bounty-radar-daily`) keeps the conversation across runs |
| OpenMinion: Permissions | All tools are annotated `min_scope="READ_ONLY", idempotent=True`, and the example config (`.openminion/agents.example.json`) sets `action_policy.mode = "bypass"` so unattended scans do not pause for interactive confirmation |
| OpenMinion: Provider abstraction | The model backend is a config choice, not code: tested with `qwen4-max` via a local DashScope-compatible OpenAI proxy (`http://127.0.0.1:18081/v1`); Cortensor Portal is invite-only and was not live-tested (see Setup) |
| App state (not OpenMinion Memory API) | `seen.json` is managed directly via Python stdlib `json` (seeded with initially entered bounties, then updated after each clean scan with all fetched bounty ids) and injected into the task prompt as already seen / entered ids |
| Diagnostics | `python -m bounty_radar.tools` and `check --fetch-only` verify the whole data layer with no model needed |

The agent's qualification bar (in its instructions): free to enter, prize ≥ $50,
deadline ≥ 24 h away, doable by one AI-assisted builder, no in-person / passport /
phone-verification / on-camera requirement, and not already seen / entered.

## Setup

Requires Python 3.11+.

```bash
git clone https://github.com/line-gram/bounty-radar.git
cd bounty-radar
python3 -m pip install -r requirements.txt   # installs openminion 0.1.x
```

### 1. Configure a model backend

The agent loads its provider from a project config (`.openminion/agents.json`).
Generate it with the OpenMinion setup command — this is the supported path,
so the file is not hand-written in the repo (a template is in
`.openminion/agents.example.json`).

**Submission backend — `qwen4-max` via a local DashScope-compatible OpenAI proxy:**

```bash
openminion setup \
  --provider custom-openai-compatible \
  --api-format openai-compatible \
  --base-url http://127.0.0.1:18081/v1 \
  --model qwen4-max \
  --agent bounty-radar \
  --no-focus
```

Replace `--base-url` / `--model` with your own OpenAI-compatible endpoint and
model id (make sure the model is also set under `providers.<provider-id>.model`,
as shown in `.openminion/agents.example.json`). List the models your endpoint
serves with `curl <base-url>/models`. Keep
`runtime.chat_turn_timeout_seconds` at 300 or higher in the config (as in
`.openminion/agents.example.json`): the SDK default of 90 s is too short for a
three-source scan and will raise `TurnTimeoutError`.

**Alternative backend (untested / invite-only) — Cortensor Portal:**

```bash
export CORTENSOR_API_KEY="..."
openminion setup --provider cortensor-portal --agent bounty-radar --no-focus
```

Note: Cortensor Portal is invite-only with no public self-registration page and
was **not live-tested** for this submission (see `BUILDING_BLOCKS.md` and
`WHAT_WE_LEARNED.md`). The command above reflects OpenMinion's config-only
provider switching and has not been verified end-to-end against Portal.

### 2. (Optional) Superteam listings

Superteam's agent-listings API needs a Bearer agent key. Without it, the
Superteam source is skipped gracefully and the report says so. To enable it:

```bash
export SUPERTEAM_API_KEY="..."
```

No key is ever read from disk or stored in the repo.

## Run

```bash
# Full agent scan: fetch all three sources, rank, print + save the report.
python3 bounty_radar.py check

# Data layer only (no model, no OpenMinion import): verifies the fetchers.
python3 bounty_radar.py check --fetch-only

# Same as the self-test above (all three sources, compact output).
python3 -m bounty_radar.tools

# Show the ids already seen / entered.
python3 bounty_radar.py seen
```

A clean, verified scan saves its report to `reports/<UTC-timestamp>.md` and
records all bounty ids returned by the fetchers in `seen.json` (so re-runs
treat previously fetched items as already seen / entered). Failed or unverified
runs exit non-zero and do not write a report or modify `seen.json`.
Use a different configured agent profile with `--agent <id>` and a different
config file with `--config <path>`.
If you install the package with `pip install .`, you can also invoke the CLI
directly as `bounty-radar check` or `bounty-radar seen`.

Tests (offline, all network calls mocked):
`pip install pytest && python -m pytest tests/ -q` — 39 tests covering the
fetch layer, tool degradation, run validation, and CLI state protection.

## Demo (for the submission video)

```bash
bash demo.sh
```

Runs the data-layer self-test, then the full agent scan, then lists the three
most recent saved report filenames (`ls -t reports/ | head -3`) and prints the
first entries of `seen.json` — the whole flow in about three minutes.
The video is a screen recording of this script; no voice or camera is needed.
The recorded demo is [`demo.mp4`](demo.mp4) (1–5 min, no voice).

## Submission notes

- [BUILDING_BLOCKS.md](BUILDING_BLOCKS.md) — the OpenMinion building blocks
  tested, what worked, and what did not.
- [WHAT_WE_LEARNED.md](WHAT_WE_LEARNED.md) — findings and actionable
  product feedback.

## What worked

- **make.fun** has a clean public JSON API (`GET /api/competitions`, 50 items)
  with everything needed to filter: `entryFeeUsd`, `deadline`, `status`,
  `rewardAmount`, `category`, `skills`. Verified live.
- **DoraHacks** exposes its data through Nuxt `_payload.json` files: the
  listing page's payload gives the featured events, and each event's own
  payload carries the full record (title, `bonusPrice`/`bonusToken`,
  `timelineStart`/`timelineEnd`, `venueForm`, description). Verified live
  (up to 8 featured banner slugs in the payload; 6 open events returned after
  deadline filtering in the 2026-12-08/09 scans, with accurate prizes and
  deadlines).
- **OpenMinion's Python API is small and sufficient**: `Agent` +
  `@tool(min_scope="READ_ONLY", idempotent=True)` + `forced_tools` + a
  durable `session_id` covers the whole agent. The `tool_agent.py`,
  `sessions.py`, and `provider_switching.py` examples map directly onto
  this project.
- **The data layer is independently testable**: the fetchers are pure stdlib
  Python with no OpenMinion import, so `python -m bounty_radar.tools`
  proves the pipeline without any model configured.

## What broke (and how it was fixed)

- **make.fun's API breaks `urllib`.** The ~57 KB chunked response raises
  `http.client.IncompleteRead` in `urllib`. Fixed in `tools._get_json`: on
  `IncompleteRead` it uses the partial body when it parses, otherwise it
  falls back to `curl -f`, which tolerates chunked responses while still
  failing on HTTP 4xx/5xx errors. Verified live.
- **DoraHacks' JSON list API is not publicly documented.** `/api/hackathons`
  404s and `/api/v1/...` routes hit the WAF "Human Verification" page; the
  listing page itself is client-side rendered, so its HTML contains no event
  data. Fixed by reading the Nuxt `_payload.json` files instead (see above).
  The WAF also blocks plain `curl` (no User-Agent); a browser User-Agent is
  required.
- **The `entryFeeUsd` field is inconsistent.** Free competitions report it as
  `None`, paid ones as a string (`"0.50"`), and `entryFeesUsd` as `"0.00"`.
  The filter now parses the fee numerically and treats unparseable/missing
  as free. Also, 49 of the 50 feed items are `status: "resolved"` — the
  filter now requires `status in (None, "open")` as well as a future deadline.
- **Intermittent local backend availability during development.** The local
  DashScope-compatible proxy was initially unavailable on the build machine
  (later restarted on 2026-12-08 for full model-backed scans; see
  `BUILDING_BLOCKS.md`), and Cortensor Portal is invite-only. So the agent is
  deliberately provider-agnostic: the backend is a config file, and
  `--fetch-only` lets anyone verify the data layer with no model at all.

## What should improve

- **DoraHacks coverage is featured-only.** The `_payload.json` route returns
  the featured/banner events (up to 8 featured banners, of which 6 were still
  open in the 2026-12-08/09 scans), not the full
  paginated listing. The fix is to identify the list API the DoraHacks
  frontend calls once its JS is rendered (or to use an official API if one
  is published) and add it as a fourth fetcher.
- **Superteam needs a key to contribute.** Without `SUPERTEAM_API_KEY` the
  source is skipped. A public, keyless listing endpoint (or a documented
  agent-eligibility flag) would make this source work out of the box.
- **Cortensor Portal as the default backend.** Portal is the hackathon's own
  inference path; making it the default (with a documented free tier / trial
  key for hackathon builders) would let judges run the agent with zero
  local-model setup.
- **OpenMinion custom-provider docs.** The `openminion setup` flow generates
  the config, but the exact `agents.json` schema for a custom
  OpenAI-compatible provider (provider id, credential env var) is not
  spelled out in the package docs — a one-page config reference with a
  complete example would help builders who configure by hand.

## Known limitations

- DoraHacks: featured events only (see above).
- Superteam: skipped unless `SUPERTEAM_API_KEY` is set.
- The agent reports bounties; it does not enter them (entering needs the
  user's own accounts, and paid entries need the user's funds).
- Deadlines are compared in UTC; the report prints the deadline as returned
  by each source.

## License

[MIT](LICENSE). Built with OpenMinion 0.1 (Apache-2.0). Not affiliated with
make.fun, DoraHacks, Superteam, or Cortensor.
