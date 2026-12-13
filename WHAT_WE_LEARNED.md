# What We Learned

Bounty Radar — Cortensor Hackathon #5 submission. Findings from building and
running the agent, verified 2026-12-08.

## Model choice matters more than SDK surface

With identical instructions, tools, and session, only qwen4-max finished the
scan cleanly. The cheap coder model (qwen3-coder-flash) mis-called tools and
never started the loop; the mid-tier model (qwen-plus) ran but errored at the
closure judge. **Budget for the model that actually completes the loop, not
the cheapest one that looks sufficient.** For agent builders, a model
compatibility note (which models reliably drive tool loops) would be more
useful than a raw model list.

## Keep the data layer model-free

The fetchers are pure stdlib Python with no OpenMinion import, so
`python -m bounty_radar.tools` and `check --fetch-only` verify the whole
pipeline with no model configured. That separation paid off twice: it proved
the data layer while no backend was reachable, and it let us test the
fetchers independently of model behaviour. **Design agents so the data path
is verifiable without a model.**

## An "encouraged" hosted path that is invite-only creates real friction

Cortensor Portal is the hackathon's encouraged hosted-model path, but it has
no public self-registration page — access is by invitation / hackathon
coordination only, and the coordination date on the hackathon page was still
"TBD" at submission time. We built the agent provider-agnostic instead and
were not penalised (the rules say so explicitly), but a trial key for
hackathon participants would let judges run the agent with zero local-model
setup. **If a hosted path is encouraged, give builders a key to use it.**

## OpenMinion custom-provider config needs a one-page reference

The `openminion setup` flow generates `.openminion/agents.json`, but the
exact schema for a custom OpenAI-compatible provider (provider id,
credential env var, model field location) is not spelled out in the package
docs. We learned by trial that the model must be set in the *provider*
section (`providers.<provider-id>.model`, e.g.,
`providers.custom-openai-compatible.model` in `.openminion/agents.example.json`),
not only on the agent — the factory
falls back to a default model id that 404s otherwise — and that the default
90s turn timeout can be too short for a three-source scan (for our live runs
we raised it to 300s in the local untracked `.openminion/agents.json`; note
that `bounty_radar/agent.py` does not currently hardcode `timeout_seconds` and
`.openminion/agents.example.json` leaves the timeout at the SDK default).
**A complete example config in the docs would save every builder this
debugging round.**

## DoraHacks coverage is featured-only

The `_payload.json` route returns the featured/banner events (up to 8 featured
banners in the payload, of which 6 were still open after deadline filtering in
the 2026-12-08/09 scans), not the full paginated listing. That is enough for a daily
radar of headline hackathons, but a non-featured new hackathon could slip
through. The next fetcher to add is the list API the DoraHacks frontend
calls once its JS is rendered (or an official API if one is published).
