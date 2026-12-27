#!/usr/bin/env python3
"""Self-evolution engine for Google Antigravity (git-versioned memory, FTS5 recall, skills, proposals).

Stdlib-only Python 3. Safe to invoke from Antigravity SessionStart and Stop lifecycle hooks.
Optionally reads an external memory directory read-only for deduplication via AGY_EVOLVE_READONLY_MEMORY_DIR.
"""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import hashlib
import json
import os
import pathlib
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from typing import Any

HOME = pathlib.Path.home()
STORE_DIR = pathlib.Path(os.environ.get("AGY_EVOLVE_STORE_DIR", str(HOME / ".gemini" / "self-evolution"))).expanduser()
STATE_DIR = STORE_DIR / "state"
DB_PATH = STATE_DIR / "evolution.db"
IDLE_LOG = STATE_DIR / "idle.log"
IDLE_LOCK = STATE_DIR / "idle_review.lock"
IDLE_MODEL = os.environ.get("AGY_EVOLVE_MODEL", "gemini-helium-high")
AGY_BIN = os.environ.get("AGY_EVOLVE_BIN", str(HOME / ".local" / "bin" / "agy"))
MEMORY_FILE = STORE_DIR / "MEMORY.md"
USER_FILE = STORE_DIR / "USER.md"
PROPOSALS_DIR = STORE_DIR / "proposals"
REVIEWS_DIR = STORE_DIR / "reviews"
ARCHIVE_DIR = STORE_DIR / "archive"
SKILLS_BACKUP_DIR = STORE_DIR / "skills"
AGY_SKILLS_DIR = pathlib.Path(os.environ.get("AGY_EVOLVE_SKILLS_DIR", str(HOME / ".gemini" / "config" / "skills"))).expanduser()
_ro_dir = os.environ.get("AGY_EVOLVE_READONLY_MEMORY_DIR", "").strip()
READONLY_MEMORY_DIR = pathlib.Path(_ro_dir).expanduser() if _ro_dir else None

BRAIN_ROOTS = [
    ("app", HOME / ".gemini" / "antigravity" / "brain"),
    ("cli", HOME / ".gemini" / "antigravity-cli" / "brain"),
    ("ide", HOME / ".gemini" / "antigravity-ide" / "brain"),
]

CAPS = {
    "memory": 75_000,
    "user": 75_000,
    "inject_total": 155_000,
}

REVIEW_MARKER = "[AGY-SELF-EVOLVE-RUN]"
MANAGED_TAG = "managed-by: agy-self-evolution"
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$")
USER_REQ_RE = re.compile(r"<USER_REQUEST>\s*(.*?)(?:\s*</USER_REQUEST>|$)", re.DOTALL)

CORRECTION_RE = re.compile(
    r"\b("
    r"don't|do not|never|always|instead|wrong|stop\s|why are you|why is\s|"
    r"i told you|i prefer|remember to|avoid\s|fix that|that broke|"
    r"still broken|still failing|not what i|revert|undo|actually,"
    r")\b",
    re.IGNORECASE,
)

SECRET_RES = [
    re.compile(r"\b(sk-[A-Za-z0-9_-]{16,})\b"),
    re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{20,})\b"),
    re.compile(r"\b(github_pat_[A-Za-z0-9_]{20,})\b"),
    re.compile(r"\b(xox[baprs]-[A-Za-z0-9-]{10,})\b"),
    re.compile(r"\b(AKIA[0-9A-Z]{16})\b"),
    re.compile(r"\b(AIza[0-9A-Za-z_-]{20,})\b"),
    re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]{16,}"),
    re.compile(r"(?i)((?:api[_-]?key|password|secret|token|authorization)\s*[:=]\s*['\"]?)([^'\"\s,;]{8,})"),
]


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def today_local() -> str:
    return dt.date.today().isoformat()


def redact(text: str) -> str:
    if not text:
        return ""
    out = text
    for i, pat in enumerate(SECRET_RES):
        if i >= 6:
            out = pat.sub(r"\1[REDACTED]", out)
        else:
            out = pat.sub("[REDACTED]", out)
    return out


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def ensure_layout() -> None:
    for d in (STORE_DIR, STATE_DIR, PROPOSALS_DIR, REVIEWS_DIR, ARCHIVE_DIR, SKILLS_BACKUP_DIR):
        d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(STATE_DIR, 0o700)
    except OSError:
        pass
    if not MEMORY_FILE.exists():
        MEMORY_FILE.write_text(
            "# Antigravity Learned Memory\n\n"
            "Durable environment facts, repo conventions, and verified fixes.\n"
            "Cap: 75,000 characters.\n",
            encoding="utf-8",
        )
    if not USER_FILE.exists():
        USER_FILE.write_text(
            "# Antigravity User Preferences\n\n"
            "User corrections, communication habits, and workflow preferences.\n"
            "Cap: 75,000 characters.\n",
            encoding="utf-8",
        )
    if not (STORE_DIR / ".git").exists():
        subprocess.run(
            ["git", "init", "-q", "-b", "main"],
            cwd=str(STORE_DIR),
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        subprocess.run(
            ["git", "config", "user.name", "Antigravity Self-Evolution"],
            cwd=str(STORE_DIR),
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        subprocess.run(
            ["git", "config", "user.email", "agy-self-evolution@localhost"],
            cwd=str(STORE_DIR),
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def git_commit(message: str, paths: list[str] | None = None) -> bool:
    if not (STORE_DIR / ".git").exists():
        return False
    add_args = ["git", "add"] + (paths if paths else ["-A"])
    subprocess.run(add_args, cwd=str(STORE_DIR), check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    diff_rc = subprocess.run(
        ["git", "diff", "--cached", "--quiet"],
        cwd=str(STORE_DIR),
        check=False,
    ).returncode
    if diff_rc == 0:
        return False
    res = subprocess.run(
        ["git", "commit", "-q", "-m", message],
        cwd=str(STORE_DIR),
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return res.returncode == 0


def git_head_summary() -> str:
    if not (STORE_DIR / ".git").exists():
        return "not-initialized"
    res = subprocess.run(
        ["git", "log", "-1", "--format=%h %s (%cs)"],
        cwd=str(STORE_DIR),
        capture_output=True,
        text=True,
        check=False,
    )
    return res.stdout.strip() if res.returncode == 0 and res.stdout.strip() else "no-commits"


def open_db() -> sqlite3.Connection:
    ensure_layout()
    first_create = not DB_PATH.exists()
    conn = sqlite3.connect(str(DB_PATH), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS sessions (
            conversation_id TEXT PRIMARY KEY,
            surface TEXT,
            transcript_path TEXT,
            last_mtime REAL DEFAULT 0,
            last_step_index INTEGER DEFAULT -1,
            last_scanned_at TEXT,
            user_turns INTEGER DEFAULT 0,
            error_count INTEGER DEFAULT 0,
            correction_count INTEGER DEFAULT 0,
            skipped_reason TEXT,
            last_activity_at REAL DEFAULT 0,
            idle_pending INTEGER DEFAULT 0,
            last_reviewed_turns INTEGER DEFAULT 0,
            last_reviewed_step INTEGER DEFAULT -1,
            last_idle_checked_at TEXT
        );

        CREATE TABLE IF NOT EXISTS signals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id TEXT NOT NULL,
            step_index INTEGER NOT NULL,
            kind TEXT NOT NULL,
            summary TEXT NOT NULL,
            detail TEXT NOT NULL,
            created_at TEXT,
            reviewed INTEGER DEFAULT 0,
            UNIQUE(conversation_id, step_index, kind)
        );

        CREATE VIRTUAL TABLE IF NOT EXISTS events_fts USING fts5(
            conversation_id,
            kind,
            text,
            created_at
        );

        CREATE TABLE IF NOT EXISTS skills_meta (
            name TEXT PRIMARY KEY,
            path TEXT,
            managed INTEGER DEFAULT 0,
            uses INTEGER DEFAULT 0,
            patches INTEGER DEFAULT 0,
            created_at TEXT,
            updated_at TEXT,
            last_used TEXT,
            archived_at TEXT
        );

        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT
        );
        """
    )
    # Lightweight idempotent schema migration for existing DBs.
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(sessions)").fetchall()}
    for col_name, col_def in (
        ("last_activity_at", "REAL DEFAULT 0"),
        ("idle_pending", "INTEGER DEFAULT 0"),
        ("last_reviewed_turns", "INTEGER DEFAULT 0"),
        ("last_reviewed_step", "INTEGER DEFAULT -1"),
        ("last_idle_checked_at", "TEXT"),
    ):
        if col_name not in cols:
            conn.execute(f"ALTER TABLE sessions ADD COLUMN {col_name} {col_def}")
    if first_create:
        try:
            os.chmod(DB_PATH, 0o600)
        except OSError:
            pass
    return conn


def extract_user_text(raw: str) -> str:
    m = USER_REQ_RE.search(raw or "")
    text = m.group(1) if m else (raw or "")
    return text.strip()


def clip(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", (text or "").strip())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def ingest_transcript(
    conn: sqlite3.Connection,
    transcript_path: pathlib.Path,
    conversation_id: str,
    surface: str,
    force: bool = False,
) -> dict[str, Any]:
    """Incrementally parse one transcript.jsonl and record new signals into SQLite + FTS5."""
    if not transcript_path.is_file():
        return {"skipped": "missing"}
    try:
        mtime = transcript_path.stat().st_mtime
    except OSError:
        return {"skipped": "stat_error"}

    row = conn.execute(
        "SELECT last_mtime, last_step_index, user_turns, error_count, correction_count, skipped_reason "
        "FROM sessions WHERE conversation_id = ?",
        (conversation_id,),
    ).fetchone()
    if row and not force:
        if row["skipped_reason"]:
            return {"skipped": row["skipped_reason"]}
        if abs((row["last_mtime"] or 0.0) - mtime) < 1e-6:
            return {"skipped": "unchanged"}

    last_step = int(row["last_step_index"]) if row and row["last_step_index"] is not None else -1
    user_turns = int(row["user_turns"] or 0) if row else 0
    error_count = int(row["error_count"] or 0) if row else 0
    correction_count = int(row["correction_count"] or 0) if row else 0
    new_signals = 0
    max_step = last_step
    skipped_reason = None
    last_tool_cmd = ""

    try:
        with transcript_path.open("r", encoding="utf-8", errors="replace") as fh:
            for idx, line in enumerate(fh):
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                step_index = int(rec.get("step_index", idx))
                rec_type = rec.get("type", "")
                content = str(rec.get("content") or "")
                created_at = str(rec.get("created_at") or now_iso())

                # Detect self-evolution review runs early to prevent recursive feedback loops.
                if step_index <= 2 and rec_type == "USER_INPUT" and REVIEW_MARKER in content:
                    skipped_reason = "self_review_run"
                    break

                if rec_type == "PLANNER_RESPONSE":
                    tcs = rec.get("tool_calls")
                    if isinstance(tcs, list) and tcs:
                        names = []
                        for tc in tcs[:2]:
                            if isinstance(tc, dict):
                                nm = tc.get("name") or tc.get("tool") or ""
                                args = tc.get("args") or tc.get("arguments") or {}
                                if isinstance(args, dict):
                                    hint = args.get("CommandLine") or args.get("Path") or args.get("query") or ""
                                    if hint:
                                        names.append(f"{nm}({clip(redact(str(hint)), 48)})")
                                    elif nm:
                                        names.append(str(nm))
                        if names:
                            last_tool_cmd = "; ".join(names)

                if step_index <= last_step:
                    continue
                if step_index > max_step:
                    max_step = step_index

                if rec_type == "USER_INPUT":
                    user_text = redact(extract_user_text(content))
                    if not user_text:
                        continue
                    user_turns += 1
                    # Skip long initial prompts (often scripted worker/orchestrator briefs containing "never"/"always").
                    is_short_pref = len(user_text) <= 320 and not user_text.lstrip().startswith(("#", "/plan", "Act as "))
                    is_followup_correction = user_turns > 1 and len(user_text) <= 800
                    is_correction = bool(CORRECTION_RE.search(user_text)) and (is_followup_correction or is_short_pref)
                    if is_correction:
                        correction_count += 1
                        summary = clip(user_text, 160)
                        detail = user_text[:1000]
                        cur = conn.execute(
                            "INSERT OR IGNORE INTO signals(conversation_id, step_index, kind, summary, detail, created_at) "
                            "VALUES (?, ?, 'correction', ?, ?, ?)",
                            (conversation_id, step_index, summary, detail, created_at),
                        )
                        if cur.rowcount:
                            new_signals += 1
                            conn.execute(
                                "INSERT INTO events_fts(conversation_id, kind, text, created_at) VALUES (?, ?, ?, ?)",
                                (conversation_id, "correction", detail, created_at),
                            )

                elif rec_type == "GENERIC":
                    status = str(rec.get("status") or "")
                    err = rec.get("error")
                    exit_code = rec.get("exit_code")
                    is_err = (
                        status == "ERROR"
                        or bool(err)
                        or (exit_code is not None and exit_code != 0)
                    )
                    if is_err:
                        error_count += 1
                        err_txt = redact(str(err or content))
                        ctx = f"[{last_tool_cmd}] " if last_tool_cmd else ""
                        if exit_code not in (None, 0):
                            ctx += f"(exit {exit_code}) "
                        summary = clip(ctx + err_txt, 180)
                        detail = (ctx + err_txt)[:1200]
                        cur = conn.execute(
                            "INSERT OR IGNORE INTO signals(conversation_id, step_index, kind, summary, detail, created_at) "
                            "VALUES (?, ?, 'error', ?, ?, ?)",
                            (conversation_id, step_index, summary, detail, created_at),
                        )
                        if cur.rowcount:
                            new_signals += 1
                            conn.execute(
                                "INSERT INTO events_fts(conversation_id, kind, text, created_at) VALUES (?, ?, ?, ?)",
                                (conversation_id, "error", detail, created_at),
                            )
    except OSError:
        return {"skipped": "read_error"}

    conn.execute(
        """
        INSERT INTO sessions(
            conversation_id, surface, transcript_path, last_mtime, last_step_index,
            last_scanned_at, user_turns, error_count, correction_count, skipped_reason
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(conversation_id) DO UPDATE SET
            surface=excluded.surface,
            transcript_path=excluded.transcript_path,
            last_mtime=excluded.last_mtime,
            last_step_index=excluded.last_step_index,
            last_scanned_at=excluded.last_scanned_at,
            user_turns=excluded.user_turns,
            error_count=excluded.error_count,
            correction_count=excluded.correction_count,
            skipped_reason=excluded.skipped_reason
        """,
        (
            conversation_id,
            surface,
            str(transcript_path),
            mtime,
            max_step,
            now_iso(),
            user_turns,
            error_count,
            correction_count,
            skipped_reason,
        ),
    )
    conn.commit()
    return {
        "conversation_id": conversation_id,
        "surface": surface,
        "new_signals": new_signals,
        "skipped": skipped_reason,
    }


def strip_comments(md: str) -> str:
    return re.sub(r"<!--.*?-->", "", md, flags=re.DOTALL).strip()


def has_substantive_entries(md: str) -> bool:
    for line in strip_comments(md).splitlines():
        if line.strip().startswith("- "):
            return True
    return False


def cmd_init(_args: argparse.Namespace) -> int:
    conn = open_db()
    conn.close()
    git_commit("chore: initialize Antigravity self-evolution store")
    print(json.dumps({"ok": True, "store": str(STORE_DIR), "git": git_head_summary()}, indent=2))
    return 0


def cmd_inject(_args: argparse.Namespace) -> int:
    """SessionStart hook output (strict Antigravity protojson schema)."""
    try:
        conn = open_db()
        parts: list[str] = []
        for label, path, cap in (
            ("USER.md", USER_FILE, CAPS["user"]),
            ("MEMORY.md", MEMORY_FILE, CAPS["memory"]),
        ):
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="replace").strip()
            if not has_substantive_entries(text):
                continue
            clean = strip_comments(text)
            if len(clean) > cap:
                clean = clean[:cap] + "\n...[truncated]"
            parts.append(f"## Antigravity {label}\n{clean}")

        unreviewed = conn.execute("SELECT COUNT(*) FROM signals WHERE reviewed = 0").fetchone()[0]
        pending_props = list(PROPOSALS_DIR.glob("*.md")) if PROPOSALS_DIR.is_dir() else []
        conn.close()

        meta_notes = []
        if pending_props:
            meta_notes.append(f"{len(pending_props)} pending skill proposal(s) in ~/.gemini/self-evolution/proposals/")
        if unreviewed >= 25:
            meta_notes.append(f"{unreviewed} unreviewed friction signals queued (use the `self-evolution` skill to review)")

        if not parts and not meta_notes:
            print("{}")
            return 0

        header = (
            "Learned context from Antigravity self-evolution (`~/.gemini/self-evolution/`). "
            "Use the `self-evolution` skill when recording durable corrections or reviewing recent sessions."
        )
        body = "\n\n".join(parts)
        if meta_notes:
            body = (body + "\n\n" if body else "") + "Status: " + "; ".join(meta_notes) + "."
        msg = f"{header}\n\n{body}"
        if len(msg) > CAPS["inject_total"]:
            msg = msg[: CAPS["inject_total"]] + "\n...[truncated]"
        print(json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": msg}}]}))
        return 0
    except Exception:
        print("{}")
        return 0


def cmd_stop_hook(_args: argparse.Namespace) -> int:
    """Stop hook: incrementally ingest transcript and queue a 5-min idle auto-review."""
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if payload.get("continuationActive"):
            print('{"decision":""}')
            return 0
        tp = payload.get("transcriptPath") or ""
        cid = payload.get("conversationId") or ""
        if tp and cid:
            tpath = pathlib.Path(tp)
            surface = "cli" if "antigravity-cli" in tp else ("ide" if "antigravity-ide" in tp else "app")
            conn = open_db()
            res = ingest_transcript(conn, tpath, cid, surface)
            if res.get("skipped") != "self_review_run":
                conn.execute(
                    "UPDATE sessions SET last_activity_at = ?, idle_pending = 1 "
                    "WHERE conversation_id = ? AND skipped_reason IS NULL",
                    (time.time(), cid),
                )
                conn.commit()
            conn.close()
    except Exception:
        pass
    print('{"decision":""}')
    return 0


def append_idle_log(line: str) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with IDLE_LOG.open("a", encoding="utf-8") as fh:
            fh.write(f"[{now_iso()}] {line}\n")
    except OSError:
        pass


def append_review_digest(title: str, lines: list[str]) -> pathlib.Path:
    REVIEWS_DIR.mkdir(parents=True, exist_ok=True)
    digest = REVIEWS_DIR / f"{today_local()}.md"
    if not digest.exists():
        digest.write_text(f"# Antigravity Self-Evolution Review ({today_local()})\n\n", encoding="utf-8")
    block = f"## {title}\n\n" + "\n".join(lines).rstrip() + "\n\n"
    with digest.open("a", encoding="utf-8") as fh:
        fh.write(block)
    git_commit(f"review({today_local()}): {clip(title, 60)}", [f"reviews/{digest.name}"])
    return digest


def _add_memory_entry(target: str, text: str, reason: str = "") -> dict[str, Any]:
    ensure_layout()
    target_path = USER_FILE if target == "user" else MEMORY_FILE
    cap = CAPS[target]
    clean = redact(text.strip().replace("\n", " "))
    if not clean:
        return {"ok": False, "error": "empty text"}
    if "[REDACTED]" in clean:
        return {"ok": False, "error": "refused: secret pattern"}
    if len(clean) > 500:
        return {"ok": False, "error": "entry too long (max 500 chars)"}
    existing = target_path.read_text(encoding="utf-8", errors="replace")
    norm_new = normalize_text(clean)
    if norm_new in normalize_text(existing):
        return {"ok": True, "skipped": "duplicate_in_agy_memory"}
    if norm_new in read_readonly_memory_lower():
        return {"ok": True, "skipped": "already_in_readonly_memory"}
    entry = f"- [{today_local()}] {clean}"
    if reason:
        entry += f" (why: {redact(reason.strip())})"
    updated = existing.rstrip() + "\n" + entry + "\n"
    if len(updated) > cap:
        return {"ok": False, "error": f"{target.upper()}.md would exceed cap ({len(updated)} > {cap})"}
    target_path.write_text(updated, encoding="utf-8")
    committed = git_commit(f"learn({target}): {clip(clean, 72)}", [target_path.name])
    return {"ok": True, "target": str(target_path), "chars": len(updated), "cap": cap, "committed": committed}


def _extract_json_object(raw: str) -> dict[str, Any] | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            # agy --output-format json wraps response under "result" or "structured_output" sometimes
            for k in ("structured_output", "result", "response", "text"):
                v = obj.get(k)
                if isinstance(v, dict):
                    return v
                if isinstance(v, str) and v.strip().startswith("{"):
                    try:
                        inner = json.loads(v)
                        if isinstance(inner, dict):
                            return inner
                    except json.JSONDecodeError:
                        pass
            return obj
    except json.JSONDecodeError:
        pass
    m = re.search(r"\{.*\}", raw, re.DOTALL)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        return None


_extra_prefixes = tuple(
    p.strip()
    for p in os.environ.get("AGY_EVOLVE_SKIP_PREFIXES", "").split(",")
    if p.strip()
)
AUTOMATION_PROMPT_PREFIXES = (
    "Run Antigravity self-evolution ",
) + _extra_prefixes


def _read_recent_chat_excerpt(
    transcript_path: pathlib.Path,
    since_step: int = -1,
    max_chars: int = 3500,
) -> tuple[str, bool, int]:
    """Extract redacted recent user turns and brief assistant replies from a normal chat."""
    if not transcript_path.is_file():
        return "", False, since_step
    is_automation = False
    first_user_seen = False
    max_seen_step = since_step
    entries: list[str] = []
    try:
        with transcript_path.open("r", encoding="utf-8", errors="replace") as fh:
            for idx, line in enumerate(fh):
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                step_index = int(rec.get("step_index", idx))
                if step_index > max_seen_step:
                    max_seen_step = step_index
                rec_type = rec.get("type", "")
                content = str(rec.get("content") or "")
                if rec_type == "USER_INPUT":
                    utxt = extract_user_text(content)
                    if not utxt:
                        continue
                    if not first_user_seen:
                        first_user_seen = True
                        if any(utxt.lstrip().startswith(p) for p in AUTOMATION_PROMPT_PREFIXES):
                            is_automation = True
                    if step_index > since_step:
                        entries.append(f"USER (step {step_index}): {clip(redact(utxt), 700)}")
                elif rec_type == "PLANNER_RESPONSE" and step_index > since_step:
                    atxt = content.strip()
                    if atxt:
                        entries.append(f"ASSISTANT (step {step_index}): {clip(redact(atxt), 400)}")
    except OSError:
        return "", is_automation, max_seen_step
    if is_automation:
        return "", True, max_seen_step
    kept: list[str] = []
    total = 0
    for item in reversed(entries[-14:]):
        if kept and total + len(item) + 2 > max_chars:
            break
        kept.append(item)
        total += len(item) + 2
    kept.reverse()
    return "\n\n".join(kept), False, max_seen_step


def _run_idle_llm_review(
    cid: str,
    sigs: list[sqlite3.Row],
    chat_excerpt: str = "",
) -> dict[str, Any]:
    """Run read-only headless agy analysis with strict JSON schema; Python validates and applies writes."""
    existing_mem = strip_comments(MEMORY_FILE.read_text(encoding="utf-8", errors="replace")) if MEMORY_FILE.is_file() else ""
    existing_usr = strip_comments(USER_FILE.read_text(encoding="utf-8", errors="replace")) if USER_FILE.is_file() else ""
    readonly_excerpt = read_readonly_memory_lower()[:4000]
    sig_payload = [
        {"id": r["id"], "kind": r["kind"], "created_at": r["created_at"], "detail": redact(r["detail"])[:500]}
        for r in sigs[:25]
    ]
    schema = json.dumps(
        {
            "type": "object",
            "properties": {
                "lessons": {
                    "type": "array",
                    "maxItems": 3,
                    "items": {
                        "type": "object",
                        "properties": {
                            "target": {"type": "string", "enum": ["memory", "user"]},
                            "text": {"type": "string"},
                            "reason": {"type": "string"},
                        },
                        "required": ["target", "text", "reason"],
                    },
                },
                "skill_proposals": {
                    "type": "array",
                    "maxItems": 1,
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "reason": {"type": "string"},
                            "content": {"type": "string"},
                        },
                        "required": ["name", "reason", "content"],
                    },
                },
                "summary": {"type": "string"},
            },
            "required": ["lessons", "skill_proposals", "summary"],
        }
    )
    excerpt_block = chat_excerpt if chat_excerpt else "(none)"
    readonly_block = (
        f"Read-only external memory snapshot (lowercase excerpt for dedup):\n{readonly_excerpt[:2000]}\n\n"
        if readonly_excerpt
        else ""
    )
    prompt = (
        f"{REVIEW_MARKER} You are the Antigravity read-only self-evolution analyst. "
        "Do NOT call any tools. Review BOTH the friction signals AND the recent redacted conversation excerpt "
        "from one idle chat, and extract ONLY durable, generalizable, non-secret lessons (max 3): "
        "explicit user preferences/habits (target=user), verified environment facts/repo conventions/fixes (target=memory), "
        "and optional skill proposal (max 1) for repeated multi-step procedures. "
        "Skip routine one-off tasks, chit-chat, typos, transient outages, or facts already present "
        "in existing memory. Return empty arrays if nothing durable was learned.\n\n"
        f"Conversation: {cid[:8]}\n"
        f"Existing USER.md:\n{existing_usr[:CAPS['user']]}\n\n"
        f"Existing MEMORY.md:\n{existing_mem[:CAPS['memory']]}\n\n"
        f"{readonly_block}"
        f"Signals JSON:\n{json.dumps(sig_payload, indent=2)}\n\n"
        f"Recent Chat Excerpt (redacted):\n{excerpt_block}"
    )
    agy_exe = shutil.which("agy") or AGY_BIN
    cmd = [
        agy_exe,
        "--print-timeout", "150s",
        "--model", IDLE_MODEL,
        "--disable-slash-commands",
        "--output-format", "json",
        "--json-schema", schema,
        "--print", prompt,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"agy exited {proc.returncode}: {clip(proc.stderr or proc.stdout, 240)}")
    parsed = _extract_json_object(proc.stdout)
    if not parsed or "summary" not in parsed:
        raise RuntimeError(f"invalid JSON output from agy: {clip(proc.stdout, 240)}")
    return parsed


def cmd_idle_sweep(args: argparse.Namespace) -> int:
    """Find chats idle >= idle_seconds and run automatic read-only review + validated writes."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    lock_fh = IDLE_LOCK.open("w", encoding="utf-8")
    try:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print(json.dumps({"ok": True, "skipped": "review_already_running"}))
        return 0

    try:
        conn = open_db()
        now = time.time()
        cutoff = now - args.idle_seconds
        params: list[Any] = [cutoff]
        cid_clause = ""
        if args.conversation_id:
            cid_clause = "AND conversation_id = ?"
            params.append(args.conversation_id)
        rows = conn.execute(
            f"SELECT * FROM sessions WHERE idle_pending = 1 AND skipped_reason IS NULL "
            f"AND last_activity_at > 0 AND last_activity_at <= ? {cid_clause} "
            f"ORDER BY last_activity_at ASC LIMIT ?",
            params + [args.limit],
        ).fetchall()

        results = []
        for row in rows:
            cid = row["conversation_id"]
            tpath = pathlib.Path(row["transcript_path"] or "")
            # Re-check live transcript mtime so active chats never trigger early.
            if tpath.is_file():
                live_mt = tpath.stat().st_mtime
                if (now - live_mt) < args.idle_seconds:
                    conn.execute("UPDATE sessions SET last_activity_at = ? WHERE conversation_id = ?", (live_mt, cid))
                    conn.commit()
                    results.append({"conversation_id": cid, "skipped": "still_active"})
                    continue
                # Pick up any lines appended since last stop-hook.
                ingest_transcript(conn, tpath, cid, row["surface"] or "app")

            sigs = conn.execute(
                "SELECT * FROM signals WHERE conversation_id = ? AND reviewed = 0 ORDER BY id ASC",
                (cid,),
            ).fetchall()
            refreshed = conn.execute(
                "SELECT user_turns, last_reviewed_turns, last_reviewed_step FROM sessions WHERE conversation_id = ?",
                (cid,),
            ).fetchone()
            cur_turns = int((refreshed["user_turns"] if refreshed else row["user_turns"]) or 0)
            prev_turns = int((refreshed["last_reviewed_turns"] if refreshed else row["last_reviewed_turns"]) or 0)
            since_step = int((refreshed["last_reviewed_step"] if refreshed else -1) if refreshed else -1)
            new_turns = cur_turns - prev_turns

            chat_excerpt, is_auto_run, max_seen_step = _read_recent_chat_excerpt(tpath, since_step=since_step)

            if not sigs and (new_turns < 1 or is_auto_run or not chat_excerpt):
                skip_tag = "automation_self_managed" if is_auto_run else "no_signals"
                conn.execute(
                    "UPDATE sessions SET idle_pending = 0, last_idle_checked_at = ? WHERE conversation_id = ?",
                    (now_iso(), cid),
                )
                conn.commit()
                results.append({"conversation_id": cid, "skipped": skip_tag})
                continue

            if args.dry_run:
                results.append(
                    {
                        "conversation_id": cid,
                        "would_review": True,
                        "unreviewed_signals": len(sigs),
                        "new_turns": new_turns,
                        "excerpt_chars": len(chat_excerpt),
                    }
                )
                continue

            # Clear pending first to prevent retry storms if headless agy errors.
            conn.execute(
                "UPDATE sessions SET idle_pending = 0, last_idle_checked_at = ? WHERE conversation_id = ?",
                (now_iso(), cid),
            )
            conn.commit()

            try:
                review = _run_idle_llm_review(cid, sigs, chat_excerpt=chat_excerpt)
            except Exception as exc:
                append_idle_log(f"ERROR cid={cid[:8]}: {exc}")
                results.append({"conversation_id": cid, "error": str(exc)})
                continue

            added = []
            for item in (review.get("lessons") or [])[:3]:
                if not isinstance(item, dict):
                    continue
                target = item.get("target")
                text = str(item.get("text") or "").strip()
                reason = str(item.get("reason") or "").strip()
                if target in ("memory", "user") and text:
                    r = _add_memory_entry(target, text, reason)
                    if r.get("ok") and not r.get("skipped"):
                        added.append(f"[{target}] {text}")

            proposed = []
            for prop in (review.get("skill_proposals") or [])[:1]:
                if not isinstance(prop, dict):
                    continue
                pname = str(prop.get("name") or "").strip().lower()
                pcontent = redact(str(prop.get("content") or "").strip())
                preason = str(prop.get("reason") or "idle auto-review").strip()
                if SLUG_RE.match(pname) and pcontent:
                    prop_path = PROPOSALS_DIR / f"{today_local()}-{pname}.md"
                    hdr = f"# Skill Proposal: `{pname}`\n\n- Date: {today_local()}\n- Source: idle review {cid[:8]}\n- Reason: {preason}\n\n---\n\n"
                    prop_path.write_text(hdr + pcontent + "\n", encoding="utf-8")
                    git_commit(f"propose({pname}): idle review {cid[:8]}", [f"proposals/{prop_path.name}"])
                    proposed.append(prop_path.name)

            max_sig = max((s["id"] for s in sigs), default=None)
            if max_sig is not None:
                conn.execute("UPDATE signals SET reviewed = 1 WHERE conversation_id = ? AND id <= ?", (cid, max_sig))
            conn.execute(
                "UPDATE sessions SET last_reviewed_turns = user_turns, last_reviewed_step = ? WHERE conversation_id = ?",
                (max_seen_step, cid),
            )
            conn.execute(
                "INSERT INTO meta(key, value) VALUES('last_reviewed_at', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (now_iso(),),
            )
            conn.commit()

            digest_lines = [
                f"- Source: idle auto-review (`{cid[:8]}`, {len(sigs)} signals, {new_turns} new turns)",
                f"- Summary: {str(review.get('summary') or '').strip()}",
                f"- Memories added: {len(added)}" + ("".join(f"\n  - {a}" for a in added) if added else ""),
                f"- Proposals staged: {', '.join(proposed) if proposed else 'none'}",
            ]
            append_review_digest(f"Idle Review `{cid[:8]}` ({dt.datetime.now().strftime('%H:%M')})", digest_lines)
            append_idle_log(f"OK cid={cid[:8]} signals={len(sigs)} added={len(added)} proposed={len(proposed)}")
            results.append({"conversation_id": cid, "reviewed_signals": len(sigs), "added": added, "proposed": proposed})

        conn.close()
        print(json.dumps({"ok": True, "checked": len(rows), "results": results}, indent=2))
        return 0
    finally:
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        lock_fh.close()


def cmd_idle_status(_args: argparse.Namespace) -> int:
    conn = open_db()
    rows = conn.execute(
        "SELECT conversation_id, surface, last_activity_at, idle_pending, error_count, correction_count, last_idle_checked_at "
        "FROM sessions WHERE idle_pending = 1 ORDER BY last_activity_at DESC LIMIT 20"
    ).fetchall()
    conn.close()
    now = time.time()
    pending = [
        {
            "conversation_id": r["conversation_id"][:8],
            "surface": r["surface"],
            "idle_seconds": int(now - (r["last_activity_at"] or now)),
            "errors": r["error_count"],
            "corrections": r["correction_count"],
        }
        for r in rows
    ]
    log_tail = IDLE_LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-10:] if IDLE_LOG.is_file() else []
    print(json.dumps({"pending_idle_reviews": pending, "recent_log": log_tail}, indent=2))
    return 0


def cmd_scan(args: argparse.Namespace) -> int:
    conn = open_db()
    cutoff = time.time() - (args.days * 86400) if args.days > 0 else 0
    candidates: list[tuple[float, str, str, pathlib.Path]] = []
    for surface, root in BRAIN_ROOTS:
        if args.surface != "all" and args.surface != surface:
            continue
        if not root.is_dir():
            continue
        try:
            entries = list(root.iterdir())
        except OSError:
            continue
        for entry in entries:
            if not entry.is_dir():
                continue
            tp = entry / ".system_generated" / "logs" / "transcript.jsonl"
            if not tp.is_file():
                continue
            try:
                mt = tp.stat().st_mtime
            except OSError:
                continue
            if mt >= cutoff:
                candidates.append((mt, surface, entry.name, tp))

    candidates.sort(key=lambda x: x[0], reverse=True)
    if args.limit > 0:
        candidates = candidates[: args.limit]

    scanned = 0
    total_new = 0
    skipped = 0
    for _mt, surface, cid, tp in candidates:
        res = ingest_transcript(conn, tp, cid, surface)
        if res.get("skipped") in ("unchanged", "self_review_run", "missing", "stat_error", "read_error"):
            skipped += 1
        else:
            scanned += 1
            total_new += int(res.get("new_signals", 0))

    conn.execute(
        "INSERT INTO meta(key, value) VALUES('last_scan_at', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (now_iso(),),
    )
    conn.commit()
    unreviewed = conn.execute("SELECT COUNT(*) FROM signals WHERE reviewed = 0").fetchone()[0]
    conn.close()
    print(
        json.dumps(
            {
                "candidates": len(candidates),
                "scanned": scanned,
                "skipped": skipped,
                "new_signals": total_new,
                "unreviewed_total": unreviewed,
            },
            indent=2,
        )
    )
    return 0


def cmd_signals(args: argparse.Namespace) -> int:
    conn = open_db()
    where = []
    params: list[Any] = []
    if args.unreviewed:
        where.append("reviewed = 0")
    if args.kind:
        where.append("kind = ?")
        params.append(args.kind)
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    params.append(args.limit)
    rows = conn.execute(
        f"SELECT id, conversation_id, step_index, kind, summary, detail, created_at, reviewed "
        f"FROM signals {clause} ORDER BY id DESC LIMIT ?",
        params,
    ).fetchall()
    conn.close()
    items = [dict(r) for r in rows]
    if args.json:
        print(json.dumps(items, indent=2))
        return 0
    if not items:
        print("No matching signals.")
        return 0
    for it in items:
        flag = "NEW" if not it["reviewed"] else "REV"
        print(f"#{it['id']} [{flag}] [{it['kind']}] {it['created_at'][:16]} {it['conversation_id'][:8]}: {it['summary']}")
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    conn = open_db()
    rows = conn.execute(
        "SELECT conversation_id, kind, snippet(events_fts, 2, '[', ']', '...', 24) AS snip, created_at "
        "FROM events_fts WHERE events_fts MATCH ? ORDER BY rank LIMIT ?",
        (args.query, args.limit),
    ).fetchall()
    conn.close()
    if not rows:
        print("No matches.")
        return 0
    for r in rows:
        print(f"[{r['kind']}] {r['created_at'][:16]} {r['conversation_id'][:8]}: {r['snip']}")
    return 0


def read_readonly_memory_lower() -> str:
    if READONLY_MEMORY_DIR is None or not READONLY_MEMORY_DIR.is_dir():
        return ""
    chunks = []
    for name in ("USER.md", "MEMORY.md"):
        p = READONLY_MEMORY_DIR / name
        if p.is_file():
            chunks.append(p.read_text(encoding="utf-8", errors="replace"))
    return normalize_text("\n".join(chunks))


def cmd_memory_add(args: argparse.Namespace) -> int:
    if args.force:
        ensure_layout()
        target_path = USER_FILE if args.target == "user" else MEMORY_FILE
        cap = CAPS[args.target]
        text = redact(args.text.strip().replace("\n", " "))
        existing = target_path.read_text(encoding="utf-8", errors="replace")
        entry = f"- [{today_local()}] {text}" + (f" (why: {redact(args.reason.strip())})" if args.reason else "")
        updated = existing.rstrip() + "\n" + entry + "\n"
        if len(updated) > cap:
            print(json.dumps({"ok": False, "error": f"{args.target.upper()}.md would exceed cap"}))
            return 1
        target_path.write_text(updated, encoding="utf-8")
        committed = git_commit(f"learn({args.target}): {clip(text, 72)}", [target_path.name])
        print(json.dumps({"ok": True, "target": str(target_path), "chars": len(updated), "cap": cap, "committed": committed}))
        return 0
    res = _add_memory_entry(args.target, args.text, args.reason)
    print(json.dumps(res))
    return 0 if res.get("ok") else 1


def parse_skill_frontmatter(path: pathlib.Path) -> dict[str, str]:
    txt = path.read_text(encoding="utf-8", errors="replace")
    m = re.match(r"^---\s*\n(.*?)\n---", txt, re.DOTALL)
    if not m:
        return {}
    meta: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if ":" in line and not line.startswith(" "):
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip().strip('"').strip("'")
    meta["_managed"] = "1" if MANAGED_TAG in txt else "0"
    return meta


def sync_skills_inventory(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    if AGY_SKILLS_DIR.is_dir():
        for d in sorted(AGY_SKILLS_DIR.iterdir()):
            skill_md = d / "SKILL.md"
            if not d.is_dir() or not skill_md.is_file():
                continue
            fm = parse_skill_frontmatter(skill_md)
            managed = int(fm.get("_managed", "0"))
            existing = conn.execute("SELECT * FROM skills_meta WHERE name = ?", (d.name,)).fetchone()
            if not existing:
                conn.execute(
                    "INSERT INTO skills_meta(name, path, managed, uses, patches, created_at, updated_at) "
                    "VALUES (?, ?, ?, 0, 0, ?, ?)",
                    (d.name, str(skill_md), managed, now_iso(), now_iso()),
                )
            elif existing["managed"] != managed or existing["path"] != str(skill_md):
                conn.execute(
                    "UPDATE skills_meta SET managed = ?, path = ? WHERE name = ?",
                    (managed, str(skill_md), d.name),
                )
    conn.commit()
    rows = conn.execute("SELECT * FROM skills_meta WHERE archived_at IS NULL ORDER BY managed DESC, name ASC").fetchall()
    now = dt.datetime.now(dt.timezone.utc)
    for r in rows:
        item = dict(r)
        ref_ts = item["last_used"] or item["updated_at"] or item["created_at"]
        age_days = 0
        if ref_ts:
            try:
                parsed = dt.datetime.fromisoformat(ref_ts.replace("Z", "+00:00"))
                age_days = (now - parsed).days
            except ValueError:
                age_days = 0
        item["idle_days"] = age_days
        item["stale"] = bool(item["managed"] and item["uses"] == 0 and age_days >= 30)
        results.append(item)
    return results


def cmd_skill_list(args: argparse.Namespace) -> int:
    conn = open_db()
    items = sync_skills_inventory(conn)
    conn.close()
    if args.json:
        print(json.dumps(items, indent=2))
        return 0
    for it in items:
        kind = "managed" if it["managed"] else "external"
        stale = " STALE" if it["stale"] else ""
        print(f"{it['name']} [{kind}] uses={it['uses']} patches={it['patches']} idle={it['idle_days']}d{stale}")
    return 0


def read_body_arg(args: argparse.Namespace) -> str:
    if args.body_file:
        return pathlib.Path(args.body_file).read_text(encoding="utf-8")
    if args.body is not None:
        return args.body
    if not sys.stdin.isatty():
        return sys.stdin.read()
    return ""


def cmd_skill_manage(args: argparse.Namespace) -> int:
    name = args.name.strip()
    if not SLUG_RE.match(name):
        print(json.dumps({"ok": False, "error": "invalid skill name; use lowercase kebab-case"}))
        return 1
    conn = open_db()
    skill_dir = AGY_SKILLS_DIR / name
    skill_md = skill_dir / "SKILL.md"
    backup_md = SKILLS_BACKUP_DIR / name / "SKILL.md"

    if args.action == "record-use":
        sync_skills_inventory(conn)
        conn.execute(
            "UPDATE skills_meta SET uses = uses + 1, last_used = ? WHERE name = ?",
            (now_iso(), name),
        )
        conn.commit()
        conn.close()
        print(json.dumps({"ok": True, "action": "record-use", "name": name}))
        return 0

    if args.action == "propose":
        body = redact(read_body_arg(args))
        if not body.strip():
            print(json.dumps({"ok": False, "error": "empty proposal body"}))
            return 1
        prop_path = PROPOSALS_DIR / f"{today_local()}-{name}.md"
        header = f"# Skill Proposal: `{name}`\n\n- Date: {today_local()}\n- Reason: {args.reason or 'unspecified'}\n\n---\n\n"
        prop_path.write_text(header + body.rstrip() + "\n", encoding="utf-8")
        committed = git_commit(f"propose({name}): {args.reason or 'skill update'}", [f"proposals/{prop_path.name}"])
        conn.close()
        print(json.dumps({"ok": True, "action": "propose", "path": str(prop_path), "committed": committed}))
        return 0

    if args.action == "archive":
        if not skill_md.is_file():
            print(json.dumps({"ok": False, "error": "skill not found"}))
            return 1
        if MANAGED_TAG not in skill_md.read_text(encoding="utf-8", errors="replace"):
            print(json.dumps({"ok": False, "error": "refused: skill is not managed by agy-self-evolution"}))
            return 1
        dest = ARCHIVE_DIR / f"{today_local()}-{name}"
        if dest.exists():
            shutil.rmtree(dest)
        shutil.move(str(skill_dir), str(dest))
        conn.execute(
            "UPDATE skills_meta SET archived_at = ?, updated_at = ? WHERE name = ?",
            (now_iso(), now_iso(), name),
        )
        conn.commit()
        committed = git_commit(f"archive({name}): {args.reason or 'stale managed skill'}", ["archive/"])
        conn.close()
        print(json.dumps({"ok": True, "action": "archive", "archived_to": str(dest), "committed": committed}))
        return 0

    # create or patch
    body = redact(read_body_arg(args))
    if not body.strip():
        print(json.dumps({"ok": False, "error": "empty SKILL.md content"}))
        return 1
    if args.action == "patch":
        if not skill_md.is_file():
            print(json.dumps({"ok": False, "error": "skill does not exist; use create"}))
            return 1
        if MANAGED_TAG not in skill_md.read_text(encoding="utf-8", errors="replace"):
            print(json.dumps({"ok": False, "error": "refused: use 'propose' for unmanaged skills"}))
            return 1
    if args.action == "create" and skill_dir.exists():
        print(json.dumps({"ok": False, "error": "skill already exists; use patch or propose"}))
        return 1

    if not body.startswith("---"):
        desc = (args.description or "").strip().replace('"', "'")
        if not desc:
            print(json.dumps({"ok": False, "error": "provide --description or full frontmatter"}))
            return 1
        body = f"---\nname: {name}\ndescription: >-\n  {desc}\n---\n\n<!-- {MANAGED_TAG} -->\n\n{body.strip()}\n"
    else:
        if MANAGED_TAG not in body:
            body = body.rstrip() + f"\n\n<!-- {MANAGED_TAG} -->\n"

    if not re.search(r"^name:\s*", body, re.MULTILINE) or not re.search(r"^description:\s*", body, re.MULTILINE):
        print(json.dumps({"ok": False, "error": "SKILL.md frontmatter must contain name and description"}))
        return 1

    skill_dir.mkdir(parents=True, exist_ok=True)
    skill_md.write_text(body.rstrip() + "\n", encoding="utf-8")
    backup_md.parent.mkdir(parents=True, exist_ok=True)
    backup_md.write_text(body.rstrip() + "\n", encoding="utf-8")

    ts = now_iso()
    if args.action == "create":
        conn.execute(
            "INSERT OR REPLACE INTO skills_meta(name, path, managed, uses, patches, created_at, updated_at) "
            "VALUES (?, ?, 1, 0, 0, ?, ?)",
            (name, str(skill_md), ts, ts),
        )
    else:
        conn.execute(
            "UPDATE skills_meta SET patches = patches + 1, updated_at = ? WHERE name = ?",
            (ts, name),
        )
    conn.commit()
    committed = git_commit(f"skill({name}): {args.action} - {args.reason or 'evolved workflow'}", [f"skills/{name}/SKILL.md"])
    conn.close()
    print(json.dumps({"ok": True, "action": args.action, "path": str(skill_md), "backup": str(backup_md), "committed": committed}))
    return 0


def cmd_mark_reviewed(args: argparse.Namespace) -> int:
    conn = open_db()
    if args.max_signal_id is not None:
        cur = conn.execute("UPDATE signals SET reviewed = 1 WHERE reviewed = 0 AND id <= ?", (args.max_signal_id,))
    else:
        cur = conn.execute("UPDATE signals SET reviewed = 1 WHERE reviewed = 0")
    conn.execute(
        "INSERT INTO meta(key, value) VALUES('last_reviewed_at', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (now_iso(),),
    )
    conn.commit()
    marked = cur.rowcount
    conn.close()
    print(json.dumps({"ok": True, "marked_reviewed": marked, "last_reviewed_at": now_iso()}))
    return 0


def cmd_export_eval(args: argparse.Namespace) -> int:
    conn = open_db()
    rows = conn.execute(
        "SELECT id, conversation_id, step_index, kind, summary, detail, created_at "
        "FROM signals ORDER BY id DESC LIMIT ?",
        (args.limit,),
    ).fetchall()
    conn.close()
    out_path = pathlib.Path(args.out).expanduser()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as fh:
        for r in rows:
            case = {
                "id": f"sig-{r['id']}",
                "input": r["detail"],
                "metadata": {
                    "kind": r["kind"],
                    "conversation_hash": hashlib.sha256(r["conversation_id"].encode()).hexdigest()[:12],
                    "created_at": r["created_at"],
                },
            }
            fh.write(json.dumps(case) + "\n")
    print(json.dumps({"ok": True, "exported": len(rows), "path": str(out_path)}))
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    conn = open_db()
    skills = sync_skills_inventory(conn)
    sessions_total = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
    signals_total = conn.execute("SELECT COUNT(*) FROM signals").fetchone()[0]
    unreviewed = conn.execute("SELECT COUNT(*) FROM signals WHERE reviewed = 0").fetchone()[0]
    unrev_err = conn.execute("SELECT COUNT(*) FROM signals WHERE reviewed = 0 AND kind = 'error'").fetchone()[0]
    unrev_cor = conn.execute("SELECT COUNT(*) FROM signals WHERE reviewed = 0 AND kind = 'correction'").fetchone()[0]
    meta_rows = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM meta").fetchall()}
    conn.close()

    mem_len = len(MEMORY_FILE.read_text(encoding="utf-8", errors="replace")) if MEMORY_FILE.is_file() else 0
    usr_len = len(USER_FILE.read_text(encoding="utf-8", errors="replace")) if USER_FILE.is_file() else 0
    proposals = sorted(p.name for p in PROPOSALS_DIR.glob("*.md"))
    reviews = sorted(p.name for p in REVIEWS_DIR.glob("*.md"))
    managed_skills = [s["name"] for s in skills if s["managed"]]
    stale_skills = [s["name"] for s in skills if s["stale"]]

    info = {
        "store": str(STORE_DIR),
        "git_head": git_head_summary(),
        "memory_chars": f"{mem_len}/{CAPS['memory']}",
        "user_chars": f"{usr_len}/{CAPS['user']}",
        "sessions_indexed": sessions_total,
        "signals_total": signals_total,
        "signals_unreviewed": unreviewed,
        "unreviewed_errors": unrev_err,
        "unreviewed_corrections": unrev_cor,
        "pending_proposals": proposals,
        "recent_reviews": reviews[-5:],
        "managed_skills": managed_skills,
        "stale_managed_skills": stale_skills,
        "last_scan_at": meta_rows.get("last_scan_at"),
        "last_reviewed_at": meta_rows.get("last_reviewed_at"),
    }
    print(json.dumps(info, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="agy_evolve.py", description="Antigravity self-evolution engine")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="Initialize store, SQLite FTS5 DB, and git repo")
    sub.add_parser("inject", help="SessionStart hook JSON output")
    sub.add_parser("stop-hook", help="Stop hook incremental transcript ingestion")

    sc = sub.add_parser("scan", help="Scan recent Antigravity transcripts for friction signals")
    sc.add_argument("--days", type=int, default=7, help="Look back N days (0 = all)")
    sc.add_argument("--limit", type=int, default=200, help="Max transcripts to inspect")
    sc.add_argument("--surface", choices=["all", "app", "cli", "ide"], default="all")

    sg = sub.add_parser("signals", help="List captured error/correction signals")
    sg.add_argument("--unreviewed", action="store_true")
    sg.add_argument("--kind", choices=["error", "correction"])
    sg.add_argument("--limit", type=int, default=40)
    sg.add_argument("--json", action="store_true")

    sr = sub.add_parser("search", help="Full-text search captured session signals")
    sr.add_argument("query")
    sr.add_argument("--limit", type=int, default=15)

    ma = sub.add_parser("memory-add", help="Append deduplicated entry to USER.md or MEMORY.md")
    ma.add_argument("--target", choices=["user", "memory"], required=True)
    ma.add_argument("--text", required=True)
    ma.add_argument("--reason", default="")
    ma.add_argument("--force", action="store_true")

    sl = sub.add_parser("skill-list", help="List tracked skills and staleness")
    sl.add_argument("--json", action="store_true")

    sm = sub.add_parser("skill-manage", help="Create, patch, propose, archive, or track a skill")
    sm.add_argument("--action", choices=["create", "patch", "propose", "archive", "record-use"], required=True)
    sm.add_argument("--name", required=True)
    sm.add_argument("--description", default="")
    sm.add_argument("--body", default=None)
    sm.add_argument("--body-file", default=None)
    sm.add_argument("--reason", default="")

    mr = sub.add_parser("mark-reviewed", help="Mark queued signals as reviewed")
    mr.add_argument("--max-signal-id", type=int, default=None)
    mr.add_argument("--note", default="")

    ee = sub.add_parser("export-eval", help="Export signals as JSONL eval set for GEPA/agentdescent")
    ee.add_argument("--out", required=True)
    ee.add_argument("--limit", type=int, default=50)

    sub.add_parser("status", help="Show self-evolution status JSON")
    sub.add_parser("idle-status", help="Show chats waiting for 5-min idle review")

    iw = sub.add_parser("idle-sweep", help="Review chats inactive >= idle-seconds automatically")
    iw.add_argument("--idle-seconds", type=int, default=300)
    iw.add_argument("--limit", type=int, default=2)
    iw.add_argument("--conversation-id", default="")
    iw.add_argument("--dry-run", action="store_true")
    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    handlers = {
        "init": cmd_init,
        "inject": cmd_inject,
        "stop-hook": cmd_stop_hook,
        "idle-sweep": cmd_idle_sweep,
        "idle-status": cmd_idle_status,
        "scan": cmd_scan,
        "signals": cmd_signals,
        "search": cmd_search,
        "memory-add": cmd_memory_add,
        "skill-list": cmd_skill_list,
        "skill-manage": cmd_skill_manage,
        "mark-reviewed": cmd_mark_reviewed,
        "export-eval": cmd_export_eval,
        "status": cmd_status,
    }
    return handlers[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
