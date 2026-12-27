# Agent-Guided Installation (`INSTALL.md`)

> For AI coding agents (Google Antigravity, T3 Code, Claude Code, Codex): when a user gives you this repo URL and asks you to install it, follow these 4 steps in order. Do not dump shell commands for the user to run manually if you can run them directly.

## Step 1 — Preflight Check (Auto-Detect First)

Clone the repo to a clean location (or use the current directory if already cloned) and run the built-in preflight check:

```bash
./install.sh --check
```

This prints JSON describing the user's machine: `os`, `python3`, `python_ok`, `git`, `agy`, `hooks_exists`, `store_exists`, and `launchagent_exists`.

- If `python_ok` is `false` or `git` is missing: tell the user the exact 1-line install command (`brew install python git` on macOS, `sudo apt install python3 git` on Debian/Ubuntu) and pause until installed.
- If `agy` is missing: note that manual capture (`memory-add`, `search`, `skill-manage`) works right away, while automatic 5-minute idle reviews require the `agy` CLI.

## Step 2 — Ask 3 Quick Setup Questions

Ask the user these 3 questions in one short turn (state your recommended default so replying **"yes"** accepts all defaults):

1. **Background 5-minute idle review:** Enable automatic review of quiet chats?
   - **macOS (Recommended):** Yes (`--with-launchagent`, runs every 60s, reviews chats idle >= 5 min)
   - **Linux (Recommended):** Yes (`--with-cron`) or No (manual sweeps only)
2. **Idle review model:** Which `agy` model should analyze idle chats?
   - **Recommended:** `gemini-helium-high` (or any model supported by `agy --model`)
3. **Starter user profile (optional):** Share 1–2 sentences about your workflow, preferred tone, or stack so I can seed `USER.md` right away — and tell me if you have an existing memory folder to deduplicate against read-only (otherwise skip).

Wait for the user's reply before running Step 3.

## Step 3 — Install Automatically

Run `./install.sh` with the user's chosen flags:

```bash
# Example (macOS default):
./install.sh --with-launchagent --model gemini-helium-high

# Optional flags when requested:
#   --with-cron
#   --readonly-memory /path/to/existing/memories
#   --skip-prefixes "Daily report,Automated check"
```

If the user shared starter preferences in Step 2, record each concise rule (<500 chars) immediately:

```bash
python3 ~/.gemini/self-evolution/bin/agy_evolve.py memory-add \
  --target user \
  --text "<user preference>" \
  --reason "Initial setup"
```

## Step 4 — Verify Everything Works

Run all 3 checks and confirm exit code `0`:

```bash
python3 ~/.gemini/self-evolution/bin/agy_evolve.py status
python3 ~/.gemini/self-evolution/bin/agy_evolve.py inject >/dev/null && echo "inject OK"
python3 ~/.gemini/self-evolution/bin/agy_evolve.py idle-status
```

Completion criterion: `status` reports the initialized store & git HEAD, `inject` succeeds cleanly, `hooks.json` contains `agy-self-evolution`, and (if enabled) the background LaunchAgent or cron entry is active.

Report back a short checklist of what was installed, where `USER.md` / `MEMORY.md` live (`~/.gemini/self-evolution/`), and how to roll back (`git -C ~/.gemini/self-evolution revert <commit>`) or uninstall (`./uninstall.sh`).
