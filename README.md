# gitbrain

**Zero-daemon, Git-backed error recall and durable memory across Claude Code, Codex CLI, and Google Antigravity.**

Coding agents hit the same build failures, forget repo conventions, and lose user corrections the moment you switch sessions or tools. Most memory tools expect you to run a Node/Bun daemon, a vector database, or a cloud sync server.

`gitbrain` takes the minimalist path: **one stdlib-only Python 3 CLI, a local SQLite FTS5 error index, and allowlisted plain Markdown files committed to a local Git repository (`~/.gitbrain`)**. Everything works offline by default, every memory write is auditable with `git log -p`, and any bad entry reverts cleanly with `git revert`.

## 30-Second Example (Claude Code → Codex Recall)

```bash
# 1. Initialize the local Git store + SQLite FTS5 index
gitbrain init

# 2. Scan recent Claude Code, Codex, Antigravity, and T3 Code transcripts locally
gitbrain scan --days 7

# 3. Recall an error from yesterday's Claude Code session while working in Codex
gitbrain search "Error: EADDRINUSE"
# [error] 2026-12-27T17:14 codex-ab12: [shell] (exit 1) [Error:] [EADDRINUSE] port 3000

# 4. Save a verified rule to Git-versioned Markdown (checked for secrets & duplicates)
gitbrain memory-add \
  --target memory \
  --text "Kill stale Next.js worker on port 3000 before starting local preview." \
  --reason "Verified fix for EADDRINUSE in this repo"

# 5. Inspect or roll back anytime
git -C ~/.gitbrain log -p -1
git -C ~/.gitbrain revert HEAD
```

## 1-Prompt Install (Recommended)

Paste this into **Claude Code, Codex, Antigravity, or T3 Code**:

```text
Install https://github.com/surendhar-palanisamy/gitbrain — follow its INSTALL.md, detect my installed coding agents, ask me the quick setup questions, install it automatically, and verify it works.
```

Your agent runs `./install.sh --check`, shows which agents are present, asks 3 quick questions, wires hooks/skills without touching unrelated user config, and runs a live verification check.

<details>
<summary>Manual CLI install</summary>

```bash
git clone https://github.com/surendhar-palanisamy/gitbrain.git
cd gitbrain

# Hooks + manual CLI + local scan/search (100% offline):
./install.sh

# Optional: add 5-minute background idle reviewer (proposal-only by default):
./install.sh --with-launchagent   # macOS
./install.sh --with-cron          # Linux
```

</details>

## Supported Agents

| Agent | Transcript Scan & FTS5 Recall | SessionStart Context Inject | Stop Hook Ingestion | Headless Idle Reviewer (`idle-sweep`) |
| --- | :---: | :---: | :---: | :---: |
| **Claude Code** | `~/.claude/projects/*/*.jsonl` | Auto (`--format claude`) | Auto | `claude -p --tools "" --no-session-persistence` |
| **Google Antigravity** | `~/.gemini/antigravity*/brain/` | Auto (`--format agy`) | Auto | `agy --mode plan --sandbox --print` |
| **Codex CLI** | `~/.codex/sessions/**/*.jsonl` | Manual (`--format plain` / skill) | Manual (`gitbrain scan`) | `codex exec --sandbox read-only --ephemeral` |
| **T3 Code** (GUI wrapper) | Antigravity ACP (`~/.t3/userdata/providers/antigravity/...`) + Claude/Codex sessions | Claude provider only (via `~/.claude/settings.json`); Antigravity ACP uses `SKILL.md`/rules | Claude provider only; Antigravity ACP via `gitbrain scan` | Requires `claude`, `codex`, or `agy` CLI |

## How It Works

```text
  Offline Core (zero LLM calls, zero network)
  ───────────────────────────────────────────
  SessionStart ──▶ gitbrain inject --format claude|agy|plain
                   └─ loads USER.md + MEMORY.md (token-capped at 16k chars)

  Stop / scan  ──▶ gitbrain stop-hook  (or: gitbrain scan --days 7)
                   ├─ normalizes Claude, Codex, Antigravity, T3 Code JSONL
                   ├─ indexes redacted tool errors & corrections in SQLite FTS5
                   └─ queues idle sessions for optional review

  Optional Idle Review (opt-in via LaunchAgent, cron, or manual command)
  ──────────────────────────────────────────────────────────────────────
  idle-sweep   ──▶ gitbrain idle-sweep --idle-seconds 300
                   ├─ runs sandboxed reviewer CLI in an empty temp dir
                   ├─ stages lesson & skill proposals in proposals/ (default)
                   └─ commits directly only when --auto-commit is explicitly set
```

## Security, Privacy & Limitations

- **What stays 100% local:** `init`, `scan`, `search`, `signals`, `memory-add`, `inject`, `skill-manage`, `status`, and `export-eval` make zero network calls and require no LLM API keys.
- **What leaves your machine (only during `idle-sweep`):** Running `gitbrain idle-sweep` sends **only** secret-redacted error signals and a short redacted conversation excerpt to whichever CLI provider you already authenticate with (`claude`, `codex`, or `agy`). Existing `USER.md`, `MEMORY.md`, and any external read-only memory directory are **never** sent in reviewer prompts (deduplication happens locally). `claude` and `codex` receive prompts over `stdin`; `agy --print` receives its prompt via CLI argument. Note that only `claude` enforces full tool denial (`--tools ""`); `codex` (`--sandbox read-only`) and `agy` (`--mode plan --sandbox`) block writes in an empty working directory rather than disabling every read tool. If you want strictly offline operation, skip `--with-launchagent` / `--with-cron`.
- **Proposal-only by default:** Because transcripts are untrusted input, `idle-sweep` stages suggested lessons as local Markdown files in `~/.gitbrain/proposals/` (and logs a local digest under `~/.gitbrain/reviews/`) instead of modifying `USER.md` or `MEMORY.md` directly. Pass `--auto-commit` (or set `GITBRAIN_AUTO_COMMIT=1`) only if you explicitly want unattended memory edits.
- **Strict Git allowlist:** `~/.gitbrain/.gitignore` excludes `state/`, `bin/`, and `*.db*`, and `git_commit` refuses to stage anything outside allowlisted Markdown paths (`USER.md`, `MEMORY.md`, `proposals/`, `reviews/`, `archive/`, `skills/`). Your SQLite transcript index is never committed to Git history.
- **Secret filtering limits:** Built-in regexes block and redact common tokens (API keys, GitHub/npm/Slack/AWS tokens, JWTs, PEM headers, `Bearer`, `Cookie`, DB credentials in URLs, `password=`/`secret=`) across `memory-add` (even with `--force`), `skill-manage`, commit messages, and review digests. Regex matching is defense-in-depth, not a formal DLP guarantee — review proposals before committing sensitive repos.
- **Token-bounded injection:** `inject` defaults to `16,000` characters total (`GITBRAIN_INJECT_MAX_CHARS`, roughly ~4k tokens), preserving the Markdown header plus the most recent entries so SessionStart prompts do not silently explode.

## CLI Reference

| Command | What it does |
| --- | --- |
| `gitbrain --version` | Print `gitbrain` version (`0.1.1`) |
| `gitbrain init` | Initialize `~/.gitbrain`, `.gitignore`, `USER.md`, `MEMORY.md`, SQLite FTS5 DB, and local Git repo |
| `gitbrain status` | Print store health, character caps, indexed sessions, signals, and pending proposals |
| `gitbrain memory-add --target user\|memory --text "..." --reason "..."` | Locked, secret-checked, deduplicated append + allowlisted Git commit |
| `gitbrain search "<query>" [--raw-fts]` | Safe FTS5 search across captured errors and corrections (auto-escapes punctuation like `Error:` or `can't`) |
| `gitbrain scan --days 7 [--surface all\|claude\|codex\|agy-app\|agy-cli\|agy-ide\|t3-agy] [--no-queue]` | Scan recent transcripts for errors/corrections and queue active sessions for optional idle review |
| `gitbrain signals --unreviewed --limit 60` | List unreviewed errors and explicit user corrections |
| `gitbrain inject --format agy\|claude\|plain` | Output token-bounded SessionStart memory payload in the target agent's format |
| `gitbrain skill-list` | List tracked skills with usage counts, patch counts, and 30-day staleness flags |
| `gitbrain skill-manage --action create\|patch\|propose\|archive\|record-use --name <slug>` | Manage `managed-by: gitbrain` skills and sync updates to installed agent skill dirs |
| `gitbrain idle-status` | Show sessions queued for idle review, failure counts, and recent log lines |
| `gitbrain idle-sweep --idle-seconds 300 [--provider auto\|claude\|codex\|agy] [--auto-commit]` | Run sandboxed review of quiet sessions (proposal-only unless `--auto-commit`) |
| `gitbrain export-eval --out eval.jsonl` | Export secret-redacted, path- and email-scrubbed friction signals as JSONL |

## Configuration (Environment Variables)

| Variable | Default | Purpose |
| --- | --- | --- |
| `GITBRAIN_HOME` | `~/.gitbrain` | Git-versioned store & SQLite DB directory |
| `GITBRAIN_SKILLS_DIR` | `~/.agents/skills` | Primary managed skills directory |
| `GITBRAIN_INJECT_MAX_CHARS` | `16000` | Max characters injected at SessionStart |
| `GITBRAIN_PROVIDER` | `auto` | Headless reviewer CLI (`auto`, `claude`, `codex`, or `agy`) |
| `GITBRAIN_MODEL` | *(provider default)* | Optional model override for idle reviews |
| `GITBRAIN_AUTO_COMMIT` | `0` | Set `1` to opt in to unattended lesson commits during `idle-sweep` |
| `GITBRAIN_READONLY_MEMORY_DIR` | *(unset)* | Optional external `USER.md`/`MEMORY.md` folder checked read-only for deduplication |
| `GITBRAIN_SKIP_PREFIXES` | *(unset)* | Comma-separated automated prompt prefixes to skip during idle reviews |

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

Tests run in isolated temporary directories and cover Git allowlisting, `git revert` rollback, FTS5 punctuation escaping, secret refusal, mock headless `idle-sweep` (proposal-only, `--auto-commit`, and failure retry), and isolated-`HOME` `install.sh` / `uninstall.sh` hook preservation.

## Uninstall

```bash
./uninstall.sh
```

Removes LaunchAgent/cron entries, `~/.local/bin/gitbrain`, gitbrain hooks (preserving any unrelated hooks sharing the same Claude entry), and managed `gitbrain` skill copies while preserving your learned memory in `~/.gitbrain/`.

## License

MIT
