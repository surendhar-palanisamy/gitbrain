# gitbrain

A zero-dependency, git-versioned brain for your coding agents (**Claude Code, Codex CLI, Google Antigravity, T3 Code**, and any CLI agent).

Coding agents forget your preferences, repeat the same repo mistakes, and lose hard-won workflows between sessions. Most memory tools ask you to run Docker, a vector database, or a cloud API.

`gitbrain` takes the opposite path: **one stdlib-only Python CLI, a local SQLite FTS5 search index, and plain Markdown files committed to a local Git repo (`~/.gitbrain`)** — shared across every coding agent on your machine, inspectable with `git log -p`, and reversible with `git revert`.

## 1-Prompt Install (Recommended)

Paste this into **Claude Code, Codex, Antigravity, or T3 Code**:

```text
Install https://github.com/surendhar-palanisamy/gitbrain — follow its INSTALL.md, detect my installed coding agents, ask me the quick setup questions, install it automatically, and verify it works.
```

Your agent automatically runs `./install.sh --check`, detects which coding agents are installed on your machine, asks 3 short questions (with smart defaults), wires the lifecycle hooks and skills, and runs a live verification check.

<details>
<summary>Manual CLI install (if you prefer running it yourself)</summary>

```bash
git clone https://github.com/surendhar-palanisamy/gitbrain.git
cd gitbrain

# macOS (wires all detected agents + 5-minute background idle reviewer):
./install.sh --with-launchagent

# Linux (wires all detected agents + 5-minute background idle reviewer via cron):
./install.sh --with-cron

# Hooks + manual CLI only:
./install.sh
```

</details>

## Supported Agents

| Agent | Transcript Scan & FTS5 Recall | Auto SessionStart Inject | Auto Stop Hook | Headless Idle Reviewer |
| --- | :---: | :---: | :---: | :---: |
| **Claude Code** | `~/.claude/projects/*/*.jsonl` | Yes (`--format claude`) | Yes | `claude -p` |
| **Google Antigravity** | `~/.gemini/antigravity*/brain/` | Yes (`--format agy`) | Yes | `agy --print` |
| **Codex CLI** | `~/.codex/sessions/**/*.jsonl` | Via skill / `--format plain` | Via `scan` | `codex exec` |
| **T3 Code** (GUI wrapper) | Scans Antigravity ACP (`~/.t3/userdata/providers/antigravity/...`) + Claude/Codex sessions | Claude provider only (via `~/.claude/settings.json`); Antigravity ACP uses `SKILL.md`/rules | Claude provider only; Antigravity ACP via `gitbrain scan` | Requires `claude`, `codex`, or `agy` CLI |

## How it works

```text
  SessionStart hook ──▶ gitbrain inject --format claude|agy|plain
                        └─ loads USER.md + MEMORY.md into context

  Stop hook         ──▶ gitbrain stop-hook
                        ├─ ingests new turns into SQLite FTS5
                        ├─ extracts tool errors & explicit user corrections
                        └─ queues session for 5-minute idle review

  Idle sweep (5m)   ──▶ gitbrain idle-sweep --idle-seconds 300
                        ├─ redacts secrets (API keys, tokens, bearers)
                        ├─ runs read-only headless review (claude / codex / agy)
                        ├─ deduplicates & commits lessons to USER.md / MEMORY.md
                        └─ stages repeated workflows under proposals/
```

## Features

- **Zero dependencies:** Pure Python 3 stdlib + SQLite FTS5 + Git. No pip installs, no Docker, no cloud database.
- **One shared brain across agents:** Correct Claude Code once; Codex and Antigravity know it on the next session.
- **Git-versioned plain Markdown:** Preferences & background live in `~/.gitbrain/USER.md`; repo conventions & verified fixes live in `~/.gitbrain/MEMORY.md`. Every write is an atomic Git commit.
- **Instant FTS5 error recall:** Search past failures and corrections across all agents (`gitbrain search "CORS"`).
- **Safe skill evolution (`skill-manage`):** Creates and patches only skills tagged `managed-by: gitbrain`; edits to external skills are staged under `proposals/` for human review.
- **Secret redaction by default:** Strips common token patterns (`sk-`, `ghp_`, `github_pat_`, `xox*`, `AKIA`, `AIza`, `Bearer`, `api_key=...`) and refuses to commit secrets.
- **Eval dataset export:** `gitbrain export-eval --out eval.jsonl` exports anonymized friction cases for offline prompt/skill optimizers.

## CLI Reference

| Command | What it does |
| --- | --- |
| `gitbrain init` | Initialize `~/.gitbrain`, `USER.md`, `MEMORY.md`, SQLite FTS5 DB, and local Git repo |
| `gitbrain status` | Print store health, character caps, indexed sessions, signals, and pending proposals |
| `gitbrain memory-add --target user\|memory --text "..." --reason "..."` | Append a deduplicated, secret-checked rule (<500 chars) and auto-commit |
| `gitbrain search "<keywords>"` | Full-text FTS5 search across captured errors and corrections |
| `gitbrain scan --days 7 [--surface all\|claude\|codex\|agy-app\|agy-cli\|agy-ide\|t3-agy]` | Scan recent transcripts across coding agents for friction signals |
| `gitbrain signals --unreviewed --limit 60` | List unreviewed errors and explicit user corrections |
| `gitbrain inject --format agy\|claude\|plain` | Output SessionStart memory payload in the target agent's format |
| `gitbrain skill-list` | List tracked skills with usage counts, patch counts, and 30-day staleness flags |
| `gitbrain skill-manage --action create\|patch\|propose\|record-use --name <slug> ...` | Create, evolve, or propose reusable procedural skills |
| `gitbrain idle-status` | Show sessions queued for 5-minute idle review and recent sweep logs |
| `gitbrain idle-sweep --idle-seconds 300 [--provider auto\|claude\|codex\|agy]` | Review idle sessions and commit validated lessons |
| `gitbrain export-eval --out eval.jsonl` | Export anonymized friction signals as JSONL |

## Rollback

```bash
git -C ~/.gitbrain log -p -5
git -C ~/.gitbrain revert <commit>
```

## Configuration (Environment Variables)

| Variable | Default | Purpose |
| --- | --- | --- |
| `GITBRAIN_HOME` | `~/.gitbrain` | Git-versioned store & SQLite DB directory |
| `GITBRAIN_SKILLS_DIR` | `~/.agents/skills` | Managed skills directory |
| `GITBRAIN_PROVIDER` | `auto` | Headless reviewer CLI (`auto`, `claude`, `codex`, or `agy`) |
| `GITBRAIN_MODEL` | *(provider default)* | Optional model override for idle reviews |
| `GITBRAIN_READONLY_MEMORY_DIR` | *(unset)* | Optional external `USER.md`/`MEMORY.md` folder checked read-only for deduplication |
| `GITBRAIN_SKIP_PREFIXES` | *(unset)* | Comma-separated automated prompt prefixes to skip when no friction occurred |

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

Tests run in isolated temp directories via `GITBRAIN_HOME` and never touch your real `~/.gitbrain/` or agent configs.

## Uninstall

```bash
./uninstall.sh
```

Removes hooks, the background LaunchAgent/cron job, and `~/.local/bin/gitbrain`, while keeping your `~/.gitbrain/` memory repository intact.

## License

MIT
