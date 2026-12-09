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

| OpenMinion building block | How Bounty Radar uses it |
|---|---|
| Agent execution | `Agent.run()` with instructions + `forced_tools` so every scan actually fetches all three sources |
| Tools | Three `@tool(min_scope="READ_ONLY", idempotent=True)` fetchers: `fetch_makefun_competitions`, `fetch_dorahacks_events`, `fetch_superteam_listings` |
| Sessions | Durable `session_id` (`bounty-radar-daily`) keeps the conversation across runs |
| Memory | `seen.json` records bounty ids already reported, so re-runs only surface genuinely new arrivals (seeded with the bounties the user already entered) |
| Permissions | All tools are read-only, so the default action policy runs them without confirmation prompts |
| Provider abstraction | The model backend is a config choice, not code: DeepSeek proxy by default, Cortensor Portal as a one-line swap (see Setup) |
| Diagnostics | `python -m bounty_radar.tools` and `check --fetch-only` verify the whole data layer with no model needed |

The agent's qualification bar (in its instructions): free to enter, prize ≥ $50,
deadline ≥ 24 h away, doable by one AI-assisted builder, no in-person / passport /
phone-verification / on-camera requirement, and not already entered.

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

**Default backend — DeepSeek via an OpenAI-compatible proxy:**

```bash
openminion setup \
  --provider custom-openai-compatible \
  --api-format openai-compatible \
  --base-url http://127.0.0.1:7863/v1 \
  --model deepseek-chat \
  --agent bounty-radar \
  --no-focus
```

Replace `--base-url` / `--model` with your own OpenAI-compatible endpoint and
model id. (List the models your endpoint serves with
`curl <base-url>/models`.)

**Alternative backend — Cortensor Portal (the hackathon's own platform):**

```bash
export CORTENSOR_API_KEY="..."
openminion setup --provider cortensor-portal --agent bounty-radar --no-focus
```

Portal is an experimental hosted path and can be slow; the agent works with
either backend because the provider is only a config choice.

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

A scan saves its report to `reports/<UTC-timestamp>.md` and records the
reported bounty ids in `seen.json`, so the next run only shows new arrivals.
Use a different configured agent profile with `--agent <id>` and a different
config file with `--config <path>`.

## Demo (for the submission video)

```bash
bash demo.sh
```

Runs the data-layer self-test, then the full agent scan, then shows the saved
report and the updated seen store — the whole flow in about three minutes.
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
  (8 open events, correct prizes and deadlines).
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
  `http.client.IncompleteRead` in `urllib` (the same failure mode as the
  Delphi helper's 98 KB markets file). Fixed in `tools._get_json`: on
  `IncompleteRead` it uses the partial body when it parses, otherwise it
  falls back to `curl`, which tolerates these responses. Verified live.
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
  filter now requires `status == "open"` as well as a future deadline.
- **No model backend on the build machine.** The DeepSeek proxy the project
  defaults to runs on the operator's machine, and Cortensor Portal needs a
  signup + API key. So the agent is deliberately provider-agnostic: the
  backend is a config file, and `--fetch-only` lets anyone verify the data
  layer with no model at all.

## What should improve

- **DoraHacks coverage is featured-only.** The `_payload.json` route returns
  the featured/banner events (8 at the time of writing), not the full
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

Apache-2.0. Built with OpenMinion 0.1 (Apache-2.0). Not affiliated with
make.fun, DoraHacks, Superteam, or Cortensor.
