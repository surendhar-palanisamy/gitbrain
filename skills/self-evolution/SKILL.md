---
name: self-evolution
description: >-
  Self-evolution workflow for Google Antigravity. Use when the user corrects a
  mistake, shares a durable preference, asks to review recent sessions for
  lessons, searches past session errors or fixes, creates or patches a learned
  skill, or asks to run curation/rollback on learned memory.
---

<!-- managed-by: agy-self-evolution -->

# Antigravity Self-Evolution

Antigravity stores git-versioned learned state in `~/.gemini/self-evolution/`
and loads it automatically at every session start via the `agy-self-evolution` hook.

Engine: `python3 ~/.gemini/self-evolution/bin/agy_evolve.py`

## 1. In-Session Learning (Fast Capture)

When the user corrects your approach or you solve a non-obvious environment or
repo problem, record one concise, verified fact immediately:

- User preference, background, or habit:
  `python3 ~/.gemini/self-evolution/bin/agy_evolve.py memory-add --target user --text "<concise rule>" --reason "<what triggered it>"`
- Environment fact, repo convention, or verified fix:
  `python3 ~/.gemini/self-evolution/bin/agy_evolve.py memory-add --target memory --text "<concise fact>" --reason "<what verified it>"`

Rules:
- Never store secrets, tokens, passwords, or ephemeral one-off task details.
- Keep each entry under 500 characters and state the exact rule or fix.

## 2. Recall Past Errors & Corrections (SQLite FTS5)

Before debugging a familiar failure, search prior Antigravity sessions:
`python3 ~/.gemini/self-evolution/bin/agy_evolve.py search "<keywords>"`

## 3. Capture or Evolve Reusable Skills

Only create or patch a skill after a multi-step procedure actually worked in a
real session:

- Create a new managed skill:
  `python3 ~/.gemini/self-evolution/bin/agy_evolve.py skill-manage --action create --name <kebab-name> --description "<when to use>" --body-file <path> --reason "<why>"`
- Patch an existing managed skill (`managed-by: agy-self-evolution` only):
  `python3 ~/.gemini/self-evolution/bin/agy_evolve.py skill-manage --action patch --name <kebab-name> --body-file <path> --reason "<why>"`
- Propose a risky change or any change to an unmanaged/external skill:
  `python3 ~/.gemini/self-evolution/bin/agy_evolve.py skill-manage --action propose --name <kebab-name> --body-file <path> --reason "<why>"`
- Record skill usage (helps curation):
  `python3 ~/.gemini/self-evolution/bin/agy_evolve.py skill-manage --action record-use --name <kebab-name>`

Never overwrite or archive external skills; stage suggested changes via `--action propose`.

## 4. Automatic 5-Minute Idle Review & Manual Curation

Every `Stop` hook marks the conversation pending for automatic review after
5 minutes of inactivity. When the idle reviewer is enabled, `idle-sweep --idle-seconds 300`
runs every 60 seconds, skips active chats, invokes read-only headless `agy` with
strict JSON schema validation, applies safe deduplicated memory entries, stages
proposals, and logs to `~/.gemini/self-evolution/state/idle.log`.

Check pending idle reviews:
`python3 ~/.gemini/self-evolution/bin/agy_evolve.py idle-status`

For a manual sweep across recent sessions:
1. `python3 ~/.gemini/self-evolution/bin/agy_evolve.py status`
2. `python3 ~/.gemini/self-evolution/bin/agy_evolve.py scan --days 2`
3. `python3 ~/.gemini/self-evolution/bin/agy_evolve.py signals --unreviewed --limit 60`
4. Record durable facts via `memory-add` and stage multi-step workflow proposals via `skill-manage --action propose`.
5. Check `skill-list` for stale managed skills (`STALE`, 0 uses after 30 days).
6. Write a dated digest to `~/.gemini/self-evolution/reviews/<YYYY-MM-DD>.md`.
7. Mark processed signals reviewed: `python3 ~/.gemini/self-evolution/bin/agy_evolve.py mark-reviewed --max-signal-id <highest_id>`

## 5. Rollback & Export

- Inspect history: `git -C ~/.gemini/self-evolution log -p -5`
- Undo a learned change: `git -C ~/.gemini/self-evolution revert <commit>`
- Export anonymized friction cases to JSONL:
  `python3 ~/.gemini/self-evolution/bin/agy_evolve.py export-eval --out ~/.gemini/self-evolution/state/eval.jsonl`
