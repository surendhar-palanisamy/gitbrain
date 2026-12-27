#!/usr/bin/env bash
set -euo pipefail

STORE_DIR="${GITBRAIN_HOME:-$HOME/.gitbrain}"
SKILLS_DIR="${GITBRAIN_SKILLS_DIR:-$HOME/.agents/skills}"
PLIST_PATH="$HOME/Library/LaunchAgents/com.gitbrain.idle.plist"
PYTHON_BIN="$(command -v python3 || true)"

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

if [[ -n "$PYTHON_BIN" ]]; then
  "$PYTHON_BIN" - "$SKILLS_DIR" <<'PY'
import json, pathlib, shutil, sys

home = pathlib.Path.home()
skills_dir = pathlib.Path(sys.argv[1]).expanduser()


def is_gitbrain_hook(item: object) -> bool:
    if not isinstance(item, dict):
        return False
    cmd = str(item.get("command", ""))
    return "bin/gitbrain" in cmd or "gitbrain inject" in cmd or "gitbrain stop-hook" in cmd


# 1. Clean Antigravity hooks.json
agy_hooks = home / ".gemini" / "config" / "hooks.json"
if agy_hooks.is_file():
    data = json.loads(agy_hooks.read_text(encoding="utf-8"))
    if "gitbrain" in data:
        del data["gitbrain"]
        agy_hooks.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        print(f"Removed gitbrain hooks from {agy_hooks}")

# 2. Clean Claude Code settings.json while preserving unrelated hooks in shared entries
claude_settings = home / ".claude" / "settings.json"
if claude_settings.is_file():
    data = json.loads(claude_settings.read_text(encoding="utf-8"))
    hooks = data.get("hooks") or {}
    changed = False
    for ev in ("SessionStart", "Stop"):
        if ev in hooks and isinstance(hooks[ev], list):
            updated_entries = []
            for entry in hooks[ev]:
                if not isinstance(entry, dict) or not isinstance(entry.get("hooks"), list):
                    updated_entries.append(entry)
                    continue
                remaining = [h for h in entry["hooks"] if not is_gitbrain_hook(h)]
                if len(remaining) != len(entry["hooks"]):
                    changed = True
                if remaining:
                    new_entry = dict(entry)
                    new_entry["hooks"] = remaining
                    updated_entries.append(new_entry)
            hooks[ev] = updated_entries
    if changed:
        claude_settings.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        print(f"Removed gitbrain hooks from {claude_settings}")

# 3. Remove managed gitbrain skill copies installed across agent directories
skill_candidates = [
    skills_dir / "gitbrain",
    home / ".agents" / "skills" / "gitbrain",
    home / ".claude" / "skills" / "gitbrain",
    home / ".codex" / "skills" / "gitbrain",
    home / ".gemini" / "config" / "skills" / "gitbrain",
]
seen = set()
for sdir in skill_candidates:
    resolved = str(sdir.resolve()) if sdir.exists() else str(sdir)
    if resolved in seen or not sdir.is_dir():
        continue
    seen.add(resolved)
    skill_md = sdir / "SKILL.md"
    if skill_md.is_file() and "managed-by: gitbrain" in skill_md.read_text(encoding="utf-8", errors="replace"):
        skill_md.unlink()
        try:
            sdir.rmdir()
            print(f"Removed installed skill: {sdir}")
        except OSError:
            print(f"Removed {skill_md} (kept non-empty directory {sdir} with user files)")
PY
fi

echo "Done. Your learned memory under $STORE_DIR was preserved."
