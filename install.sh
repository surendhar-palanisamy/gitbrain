#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STORE_DIR="${AGY_EVOLVE_STORE_DIR:-$HOME/.gemini/self-evolution}"
CONFIG_DIR="$HOME/.gemini/config"
SKILLS_DIR="${AGY_EVOLVE_SKILLS_DIR:-$CONFIG_DIR/skills}"
HOOKS_FILE="$CONFIG_DIR/hooks.json"

CHECK_ONLY=0
WITH_LAUNCHAGENT=0
WITH_CRON=0
MODEL="${AGY_EVOLVE_MODEL:-gemini-helium-high}"
READONLY_MEMORY="${AGY_EVOLVE_READONLY_MEMORY_DIR:-}"
SKIP_PREFIXES="${AGY_EVOLVE_SKIP_PREFIXES:-}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --check)
      CHECK_ONLY=1
      shift
      ;;
    --with-launchagent)
      WITH_LAUNCHAGENT=1
      shift
      ;;
    --with-cron)
      WITH_CRON=1
      shift
      ;;
    --model)
      MODEL="${2:-}"
      shift 2
      ;;
    --readonly-memory)
      READONLY_MEMORY="${2:-}"
      shift 2
      ;;
    --skip-prefixes)
      SKIP_PREFIXES="${2:-}"
      shift 2
      ;;
    -h|--help)
      cat <<'HELP'
Usage: ./install.sh [options]
  --check                   Print JSON environment preflight report and exit
  --with-launchagent        Install and load macOS 5-minute idle review LaunchAgent
  --with-cron               Add 1-minute cron job for Linux idle-sweep (5-min idle)
  --model <name>            Model for idle reviews (default: gemini-helium-high)
  --readonly-memory <dir>   Optional read-only memory directory for deduplication
  --skip-prefixes <csv>     Comma-separated automated prompt prefixes to skip
HELP
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 1
      ;;
  esac
done

PYTHON_BIN="$(command -v python3 || true)"
if [[ -z "$PYTHON_BIN" ]]; then
  if [[ "$CHECK_ONLY" -eq 1 ]]; then
    echo '{"ok":false,"error":"python3 not found"}'
    exit 1
  fi
  echo "Error: python3 (>= 3.10) is required." >&2
  exit 1
fi

if [[ "$CHECK_ONLY" -eq 1 ]]; then
  "$PYTHON_BIN" - "$STORE_DIR" "$HOOKS_FILE" <<'PY'
import json, pathlib, platform, shutil, sys

store_dir = pathlib.Path(sys.argv[1]).expanduser()
hooks_file = pathlib.Path(sys.argv[2]).expanduser()
plist = pathlib.Path.home() / "Library" / "LaunchAgents" / "com.agy.self-evolution-idle.plist"
agy_path = shutil.which("agy") or (str(pathlib.Path.home() / ".local" / "bin" / "agy") if (pathlib.Path.home() / ".local" / "bin" / "agy").is_file() else None)

report = {
    "os": platform.system(),
    "python3": sys.executable,
    "python_version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
    "python_ok": sys.version_info >= (3, 10),
    "git": shutil.which("git"),
    "agy": agy_path,
    "store_dir": str(store_dir),
    "store_exists": (store_dir / "MEMORY.md").is_file(),
    "hooks_exists": hooks_file.is_file(),
    "launchagent_exists": plist.is_file(),
}
print(json.dumps(report, indent=2))
PY
  exit 0
fi

echo "==> Installing agy_evolve.py into $STORE_DIR/bin/"
mkdir -p "$STORE_DIR/bin" "$SKILLS_DIR/self-evolution" "$CONFIG_DIR"
cp "$REPO_DIR/bin/agy_evolve.py" "$STORE_DIR/bin/agy_evolve.py"
chmod +x "$STORE_DIR/bin/agy_evolve.py"

echo "==> Installing self-evolution skill into $SKILLS_DIR/self-evolution/SKILL.md"
cp "$REPO_DIR/skills/self-evolution/SKILL.md" "$SKILLS_DIR/self-evolution/SKILL.md"

echo "==> Initializing store ($STORE_DIR)"
AGY_EVOLVE_STORE_DIR="$STORE_DIR" AGY_EVOLVE_SKILLS_DIR="$SKILLS_DIR" \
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
    echo "Warning: --with-launchagent is macOS-only. Use --with-cron on Linux."
  else
    PLIST_DIR="$HOME/Library/LaunchAgents"
    PLIST_PATH="$PLIST_DIR/com.agy.self-evolution-idle.plist"
    mkdir -p "$PLIST_DIR"
    "$PYTHON_BIN" - "$REPO_DIR/templates/com.agy.self-evolution-idle.plist.tmpl" "$PLIST_PATH" \
      "$PYTHON_BIN" "$STORE_DIR" "$HOME" "$MODEL" "$READONLY_MEMORY" "$SKIP_PREFIXES" <<'PY'
import pathlib, sys
from xml.sax.saxutils import escape

tmpl_path, out_path, py_bin, store_dir, home_dir, model, ro_mem, skip_pref = sys.argv[1:]
extra_env = ""
if model:
    extra_env += f"    <key>AGY_EVOLVE_MODEL</key>\n    <string>{escape(model)}</string>\n"
if ro_mem:
    extra_env += f"    <key>AGY_EVOLVE_READONLY_MEMORY_DIR</key>\n    <string>{escape(ro_mem)}</string>\n"
if skip_pref:
    extra_env += f"    <key>AGY_EVOLVE_SKIP_PREFIXES</key>\n    <string>{escape(skip_pref)}</string>\n"

content = pathlib.Path(tmpl_path).read_text(encoding="utf-8")
content = (
    content.replace("__PYTHON3__", escape(py_bin))
    .replace("__STORE_DIR__", escape(store_dir))
    .replace("__HOME__", escape(home_dir))
    .replace("__EXTRA_ENV__", extra_env.rstrip("\n"))
)
pathlib.Path(out_path).write_text(content, encoding="utf-8")
PY
    launchctl unload "$PLIST_PATH" 2>/dev/null || true
    launchctl load "$PLIST_PATH"
    echo "==> Loaded macOS LaunchAgent: $PLIST_PATH"
  fi
fi

if [[ "$WITH_CRON" -eq 1 ]]; then
  ENV_PREFIX="AGY_EVOLVE_MODEL=$(printf '%q' "$MODEL")"
  [[ -n "$READONLY_MEMORY" ]] && ENV_PREFIX="$ENV_PREFIX AGY_EVOLVE_READONLY_MEMORY_DIR=$(printf '%q' "$READONLY_MEMORY")"
  [[ -n "$SKIP_PREFIXES" ]] && ENV_PREFIX="$ENV_PREFIX AGY_EVOLVE_SKIP_PREFIXES=$(printf '%q' "$SKIP_PREFIXES")"
  CRON_LINE="* * * * * $ENV_PREFIX $PYTHON_BIN $STORE_DIR/bin/agy_evolve.py idle-sweep --idle-seconds 300 >> $STORE_DIR/state/cron.log 2>&1 # agy-self-evolution"
  (crontab -l 2>/dev/null | grep -v "# agy-self-evolution" || true; echo "$CRON_LINE") | crontab -
  echo "==> Installed cron job for idle-sweep"
fi

echo ""
echo "Done! Verify with:"
echo "  python3 $STORE_DIR/bin/agy_evolve.py status"
