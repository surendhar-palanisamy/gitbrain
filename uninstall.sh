#!/usr/bin/env bash
set -euo pipefail

HOOKS_FILE="$HOME/.gemini/config/hooks.json"
PLIST_PATH="$HOME/Library/LaunchAgents/com.agy.self-evolution-idle.plist"

if [[ "$(uname -s)" == "Darwin" && -f "$PLIST_PATH" ]]; then
  launchctl unload "$PLIST_PATH" 2>/dev/null || true
  rm -f "$PLIST_PATH"
  echo "Removed LaunchAgent: $PLIST_PATH"
fi

if [[ -f "$HOOKS_FILE" ]]; then
  python3 - "$HOOKS_FILE" <<'PY'
import json, pathlib, sys
p = pathlib.Path(sys.argv[1])
data = json.loads(p.read_text(encoding="utf-8"))
if "agy-self-evolution" in data:
    del data["agy-self-evolution"]
    p.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"Removed agy-self-evolution entry from {p}")
PY
fi

echo "Done. Your learned memory under ~/.gemini/self-evolution/ was preserved."
