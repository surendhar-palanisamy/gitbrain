# Agent-Guided Installation (`INSTALL.md`)

> For AI coding agents (Claude Code, Codex, Google Antigravity, T3 Code): when a user gives you this repo URL and asks you to install `gitbrain`, follow these 4 steps in order. Run the commands directly instead of dumping manual shell instructions on the user.

## Step 1 — Preflight Check (Auto-Detect Installed Agents)

Clone the repo (or use the current directory if already cloned) and run:

```bash
./install.sh --check
```

This prints a JSON report showing:
- `os`, `python3`, `python_ok` (>= 3.10), `git`
- Which coding agents & config directories are present: `detected_agents` (`claude`, `codex`, `agy`), `claude_cli`, `codex_cli`, `agy_cli`
- Existing store status (`store_dir`, `store_exists`, `launchagent_exists`)

If `python_ok` is `false` or `git` is missing, tell the user the exact 1-line install command (`brew install python git` on macOS, `sudo apt install python3 git` on Debian/Ubuntu) and wait.

## Step 2 — Ask 3 Short Setup Questions

Ask the user these 3 questions in one compact turn (state the recommended defaults so replying **"yes"** accepts everything):

1. **Agents to wire:** Show the agents detected in Step 1 (e.g., `claude`, `codex`, `agy`) and confirm wiring all of them into one shared `~/.gitbrain` store *(Recommended: all detected agents)*.
2. **Background 5-minute idle review:** Enable automatic review of quiet chats?
   - **macOS (Recommended):** Yes (`--with-launchagent`, runs every 60s, reviews chats idle >= 5 min)
   - **Linux (Recommended):** Yes (`--with-cron`) or manual sweeps only
   - **Reviewer CLI:** Auto-detect (`--provider auto`) or pin `claude`, `codex`, or `agy`.
3. **Starter preferences (optional):** Ask for 1–2 sentences about their stack, communication style, or rules to seed `USER.md` right away (and whether they have an existing memory folder to deduplicate against read-only).

Wait for the user's answer before running Step 3.

## Step 3 — Install Automatically

Run `./install.sh` with the user's choices:

```bash
# Example (macOS default):
./install.sh --with-launchagent --provider auto

# Optional flags:
#   --agents claude,codex,agy
#   --with-cron
#   --model <model-name>
#   --readonly-memory /path/to/existing/memories
#   --skip-prefixes "Daily report,Automated check"
```

If the user shared starter preferences in Step 2, save each concise rule (<500 chars) immediately:

```bash
~/.gitbrain/bin/gitbrain memory-add \
  --target user \
  --text "<user preference>" \
  --reason "Initial gitbrain setup"
```

## Step 4 — Verify Everything Works

Run all 3 checks and confirm exit code `0`:

```bash
~/.gitbrain/bin/gitbrain status
~/.gitbrain/bin/gitbrain inject --format plain >/dev/null && echo "inject OK"
~/.gitbrain/bin/gitbrain idle-status
```

Completion criterion: `status` reports the initialized Git repo at `~/.gitbrain`, hooks/skills are wired for every selected agent, `inject` succeeds, and (if enabled) the background idle reviewer is loaded.

Report a short checklist of what was installed, where `USER.md` and `MEMORY.md` live (`~/.gitbrain/`), and how to roll back (`git -C ~/.gitbrain revert <commit>`) or uninstall (`./uninstall.sh`).
