#!/usr/bin/env bash
# Bounty Radar — demo script for a ~3 minute screen recording.
#
# Run from the repo root. It shows, in order:
#   1. the data layer working (all three sources, no model needed)
#   2. the full OpenMinion agent run (needs a configured provider)
#   3. the saved report + the seen-store update
#
# Before step 2, configure a provider (see README.md "Setup"). If no
# provider is configured, step 2 prints the setup hint and exits cleanly.

set -u
cd "$(dirname "$0")"

echo "=== 1/3  data layer (no model needed) ==="
python3 -m bounty_radar.tools
echo
echo "=== 2/3  agent scan (OpenMinion) ==="
if [ -f .openminion/agents.json ]; then
  python3 bounty_radar.py check
else
  echo "(skipped: no .openminion/agents.json yet — run the setup in README.md, then re-run this script)"
fi
echo
echo "=== 3/3  saved report + seen store ==="
ls -t reports/ 2>/dev/null | head -3
python3 bounty_radar.py seen 2>/dev/null | head -10
echo
echo "done."
