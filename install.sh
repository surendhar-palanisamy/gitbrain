#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STORE_DIR="${GITBRAIN_HOME:-$HOME/.gitbrain}"
LOCAL_BIN="$HOME/.local/bin"

CHECK_ONLY=0
WITH_LAUNCHAGENT=0
WITH_CRON=0
AGENTS_CSV="auto"
PROVIDER="${GITBRAIN_PROVIDER:-auto}"
MODEL="${GITBRAIN_MODEL:-}"
READONLY_MEMORY="${GITBRAIN_READONLY_MEMORY_DIR:-}"
SKIP_PREFIXES="${GITBRAIN_SKIP_PREFIXES:-}"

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
    --agents)
      AGENTS_CSV="${2:-auto}"
      shift 2
      ;;
    --provider)
      PROVIDER="${2:-auto}"
      shift 2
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
  --check                   Print JSON environment & agent detection report and exit
  --agents <csv|auto>       Comma-separated agents to wire: claude,codex,agy (default: auto)
  --with-launchagent        Install and load macOS 5-minute idle review LaunchAgent
  --with-cron               Install 1-minute Linux cron entry for idle-sweep (5-min idle)
  --provider <name>         Headless reviewer CLI: auto|claude|codex|agy (default: auto)
  --model <name>            Optional model override for idle reviews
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
  "$PYTHON_BIN" - "$STORE_DIR" <<'PY'
import json, pathlib, platform, shutil, sys

home = pathlib.Path.home()
store_dir = pathlib.Path(sys.argv[1]).expanduser()
plist = home / "Library" / "LaunchAgents" / "com.gitbrain.idle.plist"

claude_cli = shutil.which("claude")
codex_cli = shutil.which("codex")
agy_cli = shutil.which("agy") or (str(home / ".local" / "bin" / "agy") if (home / ".local" / "bin" / "agy").is_file() else None)

detected = []
if claude_cli or (home / ".claude").is_dir():
    detected.append("claude")
if codex_cli or (home / ".codex").is_dir():
    detected.append("codex")
if agy_cli or (home / ".gemini" / "config").is_dir():
    detected.append("agy")

report = {
    "os": platform.system(),
    "python3": sys.executable,
    "python_version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
    "python_ok": sys.version_info >= (3, 10),
    "git": shutil.which("git"),
    "detected_agents": detected,
    "claude_cli": claude_cli,
    "codex_cli": codex_cli,
    "agy_cli": agy_cli,
    "store_dir": str(store_dir),
    "store_exists": (store_dir / "MEMORY.md").is_file(),
    "launchagent_exists": plist.is_file(),
}
print(json.dumps(report, indent=2))
PY
  exit 0
fi

echo "==> Installing gitbrain CLI into $STORE_DIR/bin/gitbrain"
mkdir -p "$STORE_DIR/bin" "$LOCAL_BIN" "$HOME/.agents/skills/gitbrain"
cp "$REPO_DIR/bin/gitbrain" "$STORE_DIR/bin/gitbrain"
chmod +x "$STORE_DIR/bin/gitbrain"
ln -sf "$STORE_DIR/bin/gitbrain" "$LOCAL_BIN/gitbrain"

echo "==> Installing gitbrain skill into $HOME/.agents/skills/gitbrain/SKILL.md"
cp "$REPO_DIR/skills/gitbrain/SKILL.md" "$HOME/.agents/skills/gitbrain/SKILL.md"

echo "==> Initializing gitbrain store ($STORE_DIR)"
GITBRAIN_HOME="$STORE_DIR" "$PYTHON_BIN" "$STORE_DIR/bin/gitbrain" init

echo "==> Wiring detected coding agents ($AGENTS_CSV)"
"$PYTHON_BIN" - "$AGENTS_CSV" "$STORE_DIR/bin/gitbrain" "$REPO_DIR/skills/gitbrain/SKILL.md" <<'PY'
import json, pathlib, shutil, sys

agents_arg, bin_path, skill_src = sys.argv[1:4]
home = pathlib.Path.home()

if agents_arg == "auto":
    agents = []
    if shutil.which("claude") or (home / ".claude").is_dir():
        agents.append("claude")
    if shutil.which("codex") or (home / ".codex").is_dir():
        agents.append("codex")
    if shutil.which("agy") or (home / ".gemini" / "config").is_dir():
        agents.append("agy")
else:
    agents = [a.strip().lower() for a in agents_arg.split(",") if a.strip()]

skill_text = pathlib.Path(skill_src).read_text(encoding="utf-8")

# 1. Google Antigravity (~/.gemini/config/hooks.json + skills/gitbrain)
if "agy" in agents:
    cfg = home / ".gemini" / "config"
    (cfg / "skills" / "gitbrain").mkdir(parents=True, exist_ok=True)
    (cfg / "skills" / "gitbrain" / "SKILL.md").write_text(skill_text, encoding="utf-8")
    hooks_path = cfg / "hooks.json"
    data = json.loads(hooks_path.read_text(encoding="utf-8")) if hooks_path.is_file() else {}
    data["gitbrain"] = {
        "SessionStart": [{"type": "command", "command": f"python3 {bin_path} inject --format agy", "timeout": 5}],
        "Stop": [{"type": "command", "command": f"python3 {bin_path} stop-hook", "timeout": 10}],
    }
    hooks_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"  - Wired Antigravity hooks ({hooks_path}) & skill")

# 2. Claude Code (~/.claude/settings.json + ~/.claude/skills/gitbrain)
if "claude" in agents:
    claude_dir = home / ".claude"
    (claude_dir / "skills" / "gitbrain").mkdir(parents=True, exist_ok=True)
    (claude_dir / "skills" / "gitbrain" / "SKILL.md").write_text(skill_text, encoding="utf-8")
    settings_path = claude_dir / "settings.json"
    data = json.loads(settings_path.read_text(encoding="utf-8")) if settings_path.is_file() else {}
    hooks = data.setdefault("hooks", {})

    def upsert_claude_hook(event: str, cmd: str) -> None:
        entries = hooks.setdefault(event, [])
        # Remove previous gitbrain entries to keep idempotent
        entries[:] = [
            e for e in entries
            if not any("gitbrain" in str(h.get("command", "")) for h in (e.get("hooks") or []) if isinstance(h, dict))
        ]
        entries.append({"hooks": [{"type": "command", "command": cmd}]})

    upsert_claude_hook("SessionStart", f"python3 {bin_path} inject --format claude")
    upsert_claude_hook("Stop", f"python3 {bin_path} stop-hook")
    settings_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"  - Wired Claude Code hooks ({settings_path}) & skill")

# 3. Codex CLI (~/.codex/skills/gitbrain)
if "codex" in agents:
    codex_skill = home / ".codex" / "skills" / "gitbrain"
    codex_skill.mkdir(parents=True, exist_ok=True)
    (codex_skill / "SKILL.md").write_text(skill_text, encoding="utf-8")
    print(f"  - Installed Codex skill ({codex_skill / 'SKILL.md'})")

if not agents:
    print("  - No specific agent configs detected; installed universal CLI & ~/.agents/skills/gitbrain")
PY

if [[ "$WITH_LAUNCHAGENT" -eq 1 ]]; then
  if [[ "$(uname -s)" != "Darwin" ]]; then
    echo "Warning: --with-launchagent is macOS-only. Use --with-cron on Linux."
  else
    PLIST_DIR="$HOME/Library/LaunchAgents"
    PLIST_PATH="$PLIST_DIR/com.gitbrain.idle.plist"
    mkdir -p "$PLIST_DIR"
    "$PYTHON_BIN" - "$REPO_DIR/templates/com.gitbrain.idle.plist.tmpl" "$PLIST_PATH" \
      "$PYTHON_BIN" "$STORE_DIR" "$HOME" "$PROVIDER" "$MODEL" "$READONLY_MEMORY" "$SKIP_PREFIXES" <<'PY'
import pathlib, sys
from xml.sax.saxutils import escape

tmpl_path, out_path, py_bin, store_dir, home_dir, provider, model, ro_mem, skip_pref = sys.argv[1:]
extra_env = f"    <key>GITBRAIN_HOME</key>\n    <string>{escape(store_dir)}</string>\n"
if provider:
    extra_env += f"    <key>GITBRAIN_PROVIDER</key>\n    <string>{escape(provider)}</string>\n"
if model:
    extra_env += f"    <key>GITBRAIN_MODEL</key>\n    <string>{escape(model)}</string>\n"
if ro_mem:
    extra_env += f"    <key>GITBRAIN_READONLY_MEMORY_DIR</key>\n    <string>{escape(ro_mem)}</string>\n"
if skip_pref:
    extra_env += f"    <key>GITBRAIN_SKIP_PREFIXES</key>\n    <string>{escape(skip_pref)}</string>\n"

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
  ENV_PREFIX="GITBRAIN_HOME=$(printf '%q' "$STORE_DIR") GITBRAIN_PROVIDER=$(printf '%q' "$PROVIDER")"
  [[ -n "$MODEL" ]] && ENV_PREFIX="$ENV_PREFIX GITBRAIN_MODEL=$(printf '%q' "$MODEL")"
  [[ -n "$READONLY_MEMORY" ]] && ENV_PREFIX="$ENV_PREFIX GITBRAIN_READONLY_MEMORY_DIR=$(printf '%q' "$READONLY_MEMORY")"
  [[ -n "$SKIP_PREFIXES" ]] && ENV_PREFIX="$ENV_PREFIX GITBRAIN_SKIP_PREFIXES=$(printf '%q' "$SKIP_PREFIXES")"
  CRON_LINE="* * * * * $ENV_PREFIX $PYTHON_BIN $STORE_DIR/bin/gitbrain idle-sweep --idle-seconds 300 >> $STORE_DIR/state/cron.log 2>&1 # gitbrain"
  (crontab -l 2>/dev/null | grep -v "# gitbrain" || true; echo "$CRON_LINE") | crontab -
  echo "==> Installed cron job for idle-sweep"
fi

echo ""
echo "Done! Verify with:"
echo "  $STORE_DIR/bin/gitbrain status"
