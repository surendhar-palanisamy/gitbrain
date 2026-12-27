# agy-self-evolution

A zero-dependency, git-versioned self-evolution engine for **Google Antigravity (`agy`)** and local coding agents.

Most coding agents start every session with goldfish memory, or ask you to run a separate vector database, Docker stack, or cloud memory API. `agy-self-evolution` takes the opposite approach: one stdlib-only Python script, a local SQLite FTS5 index, and plain Markdown files committed to a local Git repo so every learned lesson is inspectable and reversible with `git revert`.

## 1-Prompt Install (Recommended)

Paste this directly into **Google Antigravity** (or T3 Code / Claude Code / Codex):

```text
Install https://github.com/surendhar-palanisamy/agy-self-evolution — follow its INSTALL.md, inspect my setup, ask me the quick config questions, install it automatically, and verify it works.
```

Your agent will automatically check prerequisites (`./install.sh --check`), ask 3 short questions (idle background review, model, optional starter preferences), wire the lifecycle hooks, and run a live verification check.

<details>
<summary>Manual CLI install (if you prefer running it yourself)</summary>

```bash
git clone https://github.com/surendhar-palanisamy/agy-self-evolution.git
cd agy-self-evolution

# macOS (with 5-minute background idle reviewer):
./install.sh --with-launchagent

# Linux (with 5-minute background idle reviewer via cron):
./install.sh --with-cron

# Hooks + manual mode only:
./install.sh
```

</details>

## How it works

```text
  SessionStart hook ──▶ agy_evolve.py inject
                        └─ loads USER.md + MEMORY.md into context

  Stop hook         ──▶ agy_evolve.py stop-hook
                        ├─ ingests new turns into SQLite FTS5
                        ├─ extracts errors & user corrections
                        └─ marks chat pending for idle review

  Idle sweep (5m)   ──▶ agy_evolve.py idle-sweep --idle-seconds 300
                        ├─ redacts secrets (API keys, tokens, bearers)
                        ├─ runs read-only headless `agy` with JSON schema
                        ├─ deduplicates and commits lessons to USER.md / MEMORY.md
                        └─ stages multi-step workflows as skill proposals
```

## Features

- **Dead-simple agent install:** Hand the repo URL to Antigravity; [`INSTALL.md`](INSTALL.md) drives preflight checks, quick Q&A, installation, and live verification automatically.
- **Stdlib-only Python 3:** Zero pip packages, zero Docker, zero external vector DB.
- **Git-versioned plain Markdown:** Durable preferences live in `USER.md`; environment facts, repo conventions, and verified fixes live in `MEMORY.md`. Every update is a clean Git commit you can inspect (`git log -p`) or undo (`git revert <sha>`).
- **SQLite FTS5 error & correction recall:** Search past failures and fixes across desktop, CLI, and IDE transcripts in milliseconds (`agy_evolve.py search "<keywords>"`).
- **Automatic 5-minute idle review:** A lightweight macOS `launchd` job (or Linux cron) reviews completed chats once they go quiet, validates structured JSON output, deduplicates entries, and logs every run.
- **Safe skill lifecycle (`skill-manage`):** Creates and patches only skills tagged `managed-by: agy-self-evolution`; risky changes or edits to external skills are staged under `proposals/` for human review instead of silently overwriting files.
- **Built-in secret redaction:** Strips common token patterns (`sk-`, `ghp_`, `github_pat_`, `xox*`, `AKIA`, `AIza`, `Bearer`, `api_key=...`) and refuses to commit redacted secrets into memory.
- **Eval export:** Export anonymized friction signals to JSONL (`export-eval`) for offline prompt/skill optimization (GEPA, `agentdescent`, etc.).

## CLI Reference

| Command | What it does |
| --- | --- |
| `init` | Initialize store directory, `USER.md`, `MEMORY.md`, SQLite FTS5 DB, and local Git repo |
| `status` | Print store health, character budget usage, indexed sessions, signals, and pending proposals |
| `memory-add --target user\|memory --text "..." --reason "..."` | Append a deduplicated, secret-checked fact (<500 chars) and auto-commit |
| `search "<keywords>"` | Full-text FTS5 search over captured session errors and corrections |
| `scan --days 2` | Incrementally scan recent Antigravity transcripts for friction signals |
| `signals --unreviewed --limit 60` | List unreviewed errors and explicit user corrections |
| `skill-list` | List tracked skills with usage counts, patch counts, and 30-day staleness flags |
| `skill-manage --action create\|patch\|propose\|record-use --name <slug> ...` | Manage reusable procedural skills safely |
| `idle-status` | Show chats queued for automatic idle review and recent sweep logs |
| `idle-sweep --idle-seconds 300` | Review chats inactive for at least 5 minutes |
| `export-eval --out eval.jsonl` | Export redacted friction signals as JSONL for offline evaluation |

## Rollback

Because `~/.gemini/self-evolution/` is a standard Git repository:

```bash
git -C ~/.gemini/self-evolution log -p -5
git -C ~/.gemini/self-evolution revert <commit>
```

## Configuration (Environment Variables)

| Variable | Default | Purpose |
| --- | --- | --- |
| `AGY_EVOLVE_STORE_DIR` | `~/.gemini/self-evolution` | Git-versioned store & SQLite DB directory |
| `AGY_EVOLVE_SKILLS_DIR` | `~/.gemini/config/skills` | Antigravity skills directory |
| `AGY_EVOLVE_MODEL` | `gemini-helium-high` | Model passed to headless `agy` during idle reviews |
| `AGY_EVOLVE_BIN` | `agy` on `$PATH` (or `~/.local/bin/agy`) | Path to the `agy` CLI binary |
| `AGY_EVOLVE_READONLY_MEMORY_DIR` | *(unset)* | Optional read-only `USER.md` / `MEMORY.md` directory checked only for deduplication |
| `AGY_EVOLVE_SKIP_PREFIXES` | *(unset)* | Comma-separated prompt prefixes for automated runs to skip when no friction occurred |

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

Tests run in isolated temporary directories via `AGY_EVOLVE_STORE_DIR` and never touch your real `~/.gemini/self-evolution/` store.

## Uninstall

```bash
./uninstall.sh
```

Removes the macOS LaunchAgent / cron entry and the `agy-self-evolution` hook from `~/.gemini/config/hooks.json`, while preserving your learned memory files under `~/.gemini/self-evolution/`.

## License

MIT
