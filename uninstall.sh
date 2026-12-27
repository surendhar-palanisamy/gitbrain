#!/usr/bin/env bash
set -euo pipefail

PLIST_PATH="$HOME/Library/LaunchAgents/com.gitbrain.idle.plist"

if [[ "$(uname -s)" == "Darwin" && -f "$PLIST_PATH" ]]; then
  launchctl unload "$PLIST_PATH" 2>/dev/null || true
  rm -f "$PLIST_PATH"
  echo "Removed LaunchAgent: $PLIST_PATH"
fi

if command -v crontab >/dev/null 2>&1; then
  if crontab -l 2>/dev/null | grep -q "# gitbrain"; then
    (crontab -l 2>/dev/null | grep -v "# gitbrain" || true) | crontab -
    echo "Removed cron entry for gitbrain"
  fi
fi

rm -f "$HOME/.local/bin/gitbrain"

python3 - <<'PY'
import json, pathlib

home = pathlib.Path.home()

# Clean Antigravity hooks.json
agy_hooks = home / ".gemini" / "config" / "hooks.json"
if agy_hooks.is_file():
    data = json.loads(agy_hooks.read_text(encoding="utf-8"))
    if "gitbrain" in data:
        del data["gitbrain"]
        agy_hooks.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        print(f"Removed gitbrain hooks from {agy_hooks}")

# Clean Claude Code settings.json
claude_settings = home / ".claude" / "settings.json"
if claude_settings.is_file():
    data = json.loads(claude_settings.read_text(encoding="utf-8"))
    hooks = data.get("hooks") or {}
    changed = False
    for ev in ("SessionStart", "Stop"):
        if ev in hooks and isinstance(hooks[ev], list):
            before = len(hooks[ev])
            hooks[ev] = [
                e for e in hooks[ev]
                if not any("gitbrain" in str(h.get("command", "")) for h in (e.get("hooks") or []) if isinstance(h, dict))
            ]
            if len(hooks[ev]) != before:
                changed = True
    if changed:
        claude_settings.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        print(f"Removed gitbrain hooks from {claude_settings}")
PY

echo "Done. Your learned memory under ~/.gitbrain/ was preserved."
