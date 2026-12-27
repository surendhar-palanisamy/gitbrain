#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STORE_DIR="${AGY_EVOLVE_STORE_DIR:-$HOME/.gemini/self-evolution}"
CONFIG_DIR="$HOME/.gemini/config"
SKILLS_DIR="${AGY_EVOLVE_SKILLS_DIR:-$CONFIG_DIR/skills}"
HOOKS_FILE="$CONFIG_DIR/hooks.json"
WITH_LAUNCHAGENT=0

for arg in "$@"; do
  case "$arg" in
    --with-launchagent) WITH_LAUNCHAGENT=1 ;;
    -h|--help)
      echo "Usage: ./install.sh [--with-launchagent]"
      echo "  --with-launchagent  Install and load the macOS 5-minute idle review LaunchAgent"
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 1
      ;;
  esac
done

PYTHON_BIN="$(command -v python3 || true)"
if [[ -z "$PYTHON_BIN" ]]; then
  echo "Error: python3 is required." >&2
  exit 1
fi

echo "==> Installing agy_evolve.py into $STORE_DIR/bin/"
mkdir -p "$STORE_DIR/bin" "$SKILLS_DIR/self-evolution" "$CONFIG_DIR"
cp "$REPO_DIR/bin/agy_evolve.py" "$STORE_DIR/bin/agy_evolve.py"
chmod +x "$STORE_DIR/bin/agy_evolve.py"

echo "==> Installing self-evolution skill into $SKILLS_DIR/self-evolution/SKILL.md"
cp "$REPO_DIR/skills/self-evolution/SKILL.md" "$SKILLS_DIR/self-evolution/SKILL.md"

echo "==> Initializing store ($STORE_DIR)"
"$PYTHON_BIN" "$STORE_DIR/bin/agy_evolve.py" init

echo "==> Wiring SessionStart and Stop hooks in $HOOKS_FILE"
"$PYTHON_BIN" - "$HOOKS_FILE" "$STORE_DIR/bin/agy_evolve.py" <<'PY'
import json, pathlib, sys

hooks_path = pathlib.Path(sys.argv[1])
bin_path = sys.argv[2]

data = {}
if hooks_path.is_file():
    try:
        data = json.loads(hooks_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"Refusing to overwrite invalid JSON in {hooks_path}: {exc}")

data["agy-self-evolution"] = {
    "SessionStart": [
        {"type": "command", "command": f"python3 {bin_path} inject", "timeout": 5}
    ],
    "Stop": [
        {"type": "command", "command": f"python3 {bin_path} stop-hook", "timeout": 10}
    ],
}

hooks_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
print(f"Updated {hooks_path}")
PY

if [[ "$WITH_LAUNCHAGENT" -eq 1 ]]; then
  if [[ "$(uname -s)" != "Darwin" ]]; then
    echo "Warning: --with-launchagent is macOS-only. On Linux, run idle-sweep via cron or a systemd user timer."
  else
    PLIST_DIR="$HOME/Library/LaunchAgents"
    PLIST_PATH="$PLIST_DIR/com.agy.self-evolution-idle.plist"
    mkdir -p "$PLIST_DIR"
    sed \
      -e "s|__PYTHON3__|$PYTHON_BIN|g" \
      -e "s|__STORE_DIR__|$STORE_DIR|g" \
      -e "s|__HOME__|$HOME|g" \
      "$REPO_DIR/templates/com.agy.self-evolution-idle.plist.tmpl" > "$PLIST_PATH"
    launchctl unload "$PLIST_PATH" 2>/dev/null || true
    launchctl load "$PLIST_PATH"
    echo "==> Loaded macOS LaunchAgent: $PLIST_PATH"
  fi
fi

echo ""
echo "Done! Verify with:"
echo "  python3 $STORE_DIR/bin/agy_evolve.py status"
