---
name: gitbrain
description: >-
  Shared git-versioned memory, FTS5 error recall, and self-evolving skill
  workflow across Claude Code, Codex, Antigravity, and T3 Code. Use when the
  user corrects a mistake, shares a durable preference or background fact,
  searches past session errors or fixes, creates or patches a learned skill,
  or runs memory curation and rollback.
---

<!-- managed-by: gitbrain -->

# gitbrain

`gitbrain` stores git-versioned learned state in `~/.gitbrain/` and shares it
across all coding agents on this machine.

CLI: `gitbrain` (or `python3 ~/.gitbrain/bin/gitbrain`)

## 1. Fast In-Session Capture

When the user corrects your approach, shares durable background/preferences, or
you verify a non-obvious environment or repo fix, record one concise fact (<500 chars):

- User preference, background, or habit:
  `gitbrain memory-add --target user --text "<concise rule>" --reason "<what triggered it>"`
- Environment fact, repo convention, or verified fix:
  `gitbrain memory-add --target memory --text "<concise fact>" --reason "<what verified it>"`

Never store secrets, tokens, passwords, or ephemeral one-off scratch notes.

## 2. Recall Past Errors & Corrections (SQLite FTS5)

Before debugging a familiar failure, search across all agent transcripts:
`gitbrain search "<keywords>"`

## 3. Capture or Evolve Reusable Skills

Only codify a procedure after it succeeded in a real run:

- Create a new managed skill:
  `gitbrain skill-manage --action create --name <kebab-name> --description "<when to use>" --body-file <path> --reason "<why>"`
- Patch an existing managed skill (`managed-by: gitbrain` only):
  `gitbrain skill-manage --action patch --name <kebab-name> --body-file <path> --reason "<why>"`
- Propose a risky change or any change to an external/unmanaged skill:
  `gitbrain skill-manage --action propose --name <kebab-name> --body-file <path> --reason "<why>"`
- Record skill usage:
  `gitbrain skill-manage --action record-use --name <kebab-name>`

## 4. Manual Sweep & Curation

1. `gitbrain status`
2. `gitbrain scan --days 2`
3. `gitbrain signals --unreviewed --limit 60`
4. Record durable entries with `memory-add`; stage repeated workflows with `skill-manage --action propose`.
5. Check `gitbrain skill-list` for stale managed skills (`STALE`, 0 uses after 30 days).
6. Mark processed signals reviewed: `gitbrain mark-reviewed --max-signal-id <highest_id>`

## 5. Rollback & Export

- Inspect history: `git -C ~/.gitbrain log -p -5`
- Undo a learned change: `git -C ~/.gitbrain revert <commit>`
- Export anonymized friction cases: `gitbrain export-eval --out ~/.gitbrain/state/eval.jsonl`
