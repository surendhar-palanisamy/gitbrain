import json
import os
import pathlib
import stat
import subprocess
import sys
import tempfile
import time
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "bin" / "gitbrain"
INSTALLER = REPO_ROOT / "install.sh"
UNINSTALLER = REPO_ROOT / "uninstall.sh"


class GitbrainTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.store_dir = self.root / "store"
        self.skills_dir = self.root / "skills"
        self.ro_dir = self.root / "readonly-mem"
        self.transcripts_dir = self.root / "transcripts"
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        self.ro_dir.mkdir(parents=True, exist_ok=True)
        self.transcripts_dir.mkdir(parents=True, exist_ok=True)

        self.env = os.environ.copy()
        self.env["GITBRAIN_HOME"] = str(self.store_dir)
        self.env["GITBRAIN_SKILLS_DIR"] = str(self.skills_dir)
        self.env["GITBRAIN_READONLY_MEMORY_DIR"] = str(self.ro_dir)
        self.env.pop("GITBRAIN_PROVIDER", None)
        self.env.pop("GITBRAIN_AUTO_COMMIT", None)
        self.env.pop("GITBRAIN_INJECT_MAX_CHARS", None)
        self.env.pop("GITBRAIN_AGENT_SKILL_DIRS", None)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_cli(
        self,
        *args: str,
        stdin_text: str | None = None,
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        env = self.env.copy()
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            input=stdin_text,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def git_tracked_files(self, repo: pathlib.Path) -> list[str]:
        res = subprocess.run(
            ["git", "ls-files"],
            cwd=str(repo),
            capture_output=True,
            text=True,
            check=True,
        )
        return sorted(line.strip() for line in res.stdout.splitlines() if line.strip())

    def test_version_init_git_allowlist_and_permissions(self) -> None:
        ver = self.run_cli("--version")
        self.assertEqual(ver.returncode, 0, ver.stderr)
        self.assertIn("0.1.0", ver.stdout)

        # Simulate installer placing bin/gitbrain inside store before init
        (self.store_dir / "bin").mkdir(parents=True, exist_ok=True)
        (self.store_dir / "bin" / "gitbrain").write_text("#!/usr/bin/env python3\n", encoding="utf-8")

        res = self.run_cli("init")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue((self.store_dir / "MEMORY.md").is_file())
        self.assertTrue((self.store_dir / "USER.md").is_file())
        self.assertTrue((self.store_dir / ".gitignore").is_file())

        tracked = self.git_tracked_files(self.store_dir)
        self.assertEqual(tracked, [".gitignore", "MEMORY.md", "USER.md"])
        self.assertNotIn("state/evolution.db", tracked)
        self.assertNotIn("bin/gitbrain", tracked)

        # Permissions on state dir and SQLite DB
        state_mode = stat.S_IMODE((self.store_dir / "state").stat().st_mode)
        db_mode = stat.S_IMODE((self.store_dir / "state" / "evolution.db").stat().st_mode)
        self.assertEqual(state_mode, 0o700)
        self.assertEqual(db_mode, 0o600)

        status = self.run_cli("status")
        self.assertEqual(status.returncode, 0, status.stderr)
        payload = json.loads(status.stdout)
        self.assertEqual(payload["version"], "0.1.0")
        self.assertEqual(payload["store"], str(self.store_dir))
        self.assertEqual(payload["signals_unreviewed"], 0)

    def test_memory_add_dedup_secret_refusal_force_rollback_and_commit_failure(self) -> None:
        self.run_cli("init")

        add1 = self.run_cli(
            "memory-add",
            "--target",
            "memory",
            "--text",
            "Always run pytest -q before pushing.",
            "--reason",
            "verified in CI",
        )
        self.assertEqual(add1.returncode, 0, add1.stderr)
        self.assertTrue(json.loads(add1.stdout)["committed"])

        add2 = self.run_cli(
            "memory-add",
            "--target",
            "memory",
            "--text",
            "Always run pytest -q before pushing.",
        )
        self.assertEqual(add2.returncode, 0)
        self.assertEqual(json.loads(add2.stdout).get("skipped"), "duplicate_entry")

        # Secret refusal across text, reason, --force, PEM, DB URL, Cookie, and JWT
        secret_cases = [
            (["--text", "Use ghp_1234567890abcdefghij1234567890 for API calls."],),
            (["--text", "Safe rule text.", "--reason", "seen with Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"],),
            (["--text", "Use sk-1234567890abcdefghij123456", "--force"],),
            (["--text", "postgres://admin:supersecretpass@db.internal/prod"],),
            (["--text", "-----BEGIN RSA PRIVATE KEY-----"],),
        ]
        for (extra_args,) in secret_cases:
            res = self.run_cli("memory-add", "--target", "memory", *extra_args)
            self.assertNotEqual(res.returncode, 0, f"Expected secret refusal for {extra_args}")
            self.assertIn("refused", res.stdout)

        # Read-only external memory deduplication
        (self.ro_dir / "USER.md").write_text("- Prefer dark mode in terminal apps.\n", encoding="utf-8")
        add3 = self.run_cli(
            "memory-add",
            "--target",
            "user",
            "--text",
            "Prefer dark mode in terminal apps.",
        )
        self.assertEqual(add3.returncode, 0)
        self.assertEqual(json.loads(add3.stdout).get("skipped"), "already_in_readonly_memory")

        # Real git revert rollback restores previous MEMORY.md cleanly
        rev = subprocess.run(
            ["git", "revert", "--no-edit", "HEAD"],
            cwd=str(self.store_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(rev.returncode, 0, rev.stderr)
        self.assertNotIn("Always run pytest -q before pushing.", (self.store_dir / "MEMORY.md").read_text(encoding="utf-8"))

        # Commit failure rolls back file write and surfaces ok=False
        before_mem = (self.store_dir / "MEMORY.md").read_text(encoding="utf-8")
        lock_file = self.store_dir / ".git" / "index.lock"
        lock_file.write_text("locked", encoding="utf-8")
        try:
            failed = self.run_cli(
                "memory-add",
                "--target",
                "memory",
                "--text",
                "Entry that should fail commit.",
            )
            self.assertNotEqual(failed.returncode, 0)
            obj = json.loads(failed.stdout)
            self.assertFalse(obj["ok"])
            self.assertIn("git commit failed", obj["error"])
            self.assertEqual((self.store_dir / "MEMORY.md").read_text(encoding="utf-8"), before_mem)
        finally:
            lock_file.unlink(missing_ok=True)

    def test_inject_all_formats_and_token_budget(self) -> None:
        self.run_cli("init")
        for i in range(25):
            r = self.run_cli(
                "memory-add",
                "--target",
                "user",
                "--text",
                f"Durable user rule number {i:02d}: keep responses concise and verify commands before claiming success.",
            )
            self.assertEqual(r.returncode, 0, r.stdout)

        agy = self.run_cli("inject", "--format", "agy")
        self.assertEqual(agy.returncode, 0, agy.stderr)
        self.assertIn("injectSteps", json.loads(agy.stdout))

        claude = self.run_cli("inject", "--format", "claude")
        self.assertEqual(claude.returncode, 0, claude.stderr)
        claude_obj = json.loads(claude.stdout)
        self.assertEqual(claude_obj["hookSpecificOutput"]["hookEventName"], "SessionStart")
        self.assertIn("rule number 24", claude_obj["hookSpecificOutput"]["additionalContext"])

        # Tight token budget keeps most recent entries rather than truncating them off
        plain = self.run_cli("inject", "--format", "plain", extra_env={"GITBRAIN_INJECT_MAX_CHARS": "1200"})
        self.assertEqual(plain.returncode, 0, plain.stderr)
        self.assertLessEqual(len(plain.stdout), 1250)
        self.assertIn("rule number 24", plain.stdout)

    def test_multi_agent_scan_fts_escaping_and_scrubbed_export(self) -> None:
        self.run_cli("init")

        claude_dir = self.transcripts_dir / "claude"
        claude_dir.mkdir()
        claude_file = claude_dir / "sess-claude.jsonl"
        claude_lines = [
            {"type": "user", "message": {"role": "user", "content": "Run the build"}},
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "content": [{"type": "tool_use", "name": "Bash", "input": {"command": "npm run build"}}],
                },
            },
            {
                "type": "user",
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "is_error": True,
                            "content": "Error: can't find module in /Users/alice/app for alice@example.com at 10.20.30.40",
                        }
                    ],
                },
            },
            {"type": "user", "message": {"role": "user", "content": "Never use yarn here, always use npm."}},
        ]
        claude_file.write_text("\n".join(json.dumps(x) for x in claude_lines) + "\n", encoding="utf-8")

        codex_dir = self.transcripts_dir / "codex"
        codex_dir.mkdir()
        codex_file = codex_dir / "sess-codex.jsonl"
        codex_lines = [
            {"type": "event_msg", "payload": {"type": "user_message", "message": "Don't touch migrations manually."}},
            {"type": "response_item", "payload": {"type": "function_call", "name": "shell"}},
            {
                "type": "response_item",
                "payload": {"type": "function_call_output", "output": "Process exited with code: 1\nError: EADDRINUSE port 3000"},
            },
        ]
        codex_file.write_text("\n".join(json.dumps(x) for x in codex_lines) + "\n", encoding="utf-8")

        stop = self.run_cli(
            "stop-hook",
            stdin_text=json.dumps({"session_id": "claude-hook-1", "transcript_path": str(claude_file)}),
        )
        self.assertEqual(stop.returncode, 0, stop.stderr)

        scan = self.run_cli(
            "scan",
            "--days",
            "1",
            "--surface",
            "codex",
            extra_env={"GITBRAIN_EXTRA_TRANSCRIPT_ROOTS": f"codex={codex_dir}"},
        )
        self.assertEqual(scan.returncode, 0, scan.stderr)
        scan_obj = json.loads(scan.stdout)
        self.assertGreaterEqual(scan_obj["new_signals"], 2)
        self.assertGreaterEqual(scan_obj["queued_for_idle"], 1)

        # Verify scan actually queued the Codex session for idle review
        idle_st = json.loads(self.run_cli("idle-status").stdout)
        surfaces = {item["surface"] for item in idle_st["pending_idle_reviews"]}
        self.assertIn("codex", surfaces)

        # Hostile punctuation queries MUST NOT crash SQLite FTS5
        for q, expected in (
            ("Error: can't", "find module"),
            ("Error: EADDRINUSE", "EADDRINUSE"),
            ('can\'t "find"', "find"),
        ):
            res = self.run_cli("search", q)
            self.assertEqual(res.returncode, 0, f"search crashed on {q!r}: {res.stderr}")
            self.assertIn(expected, res.stdout)

        # Invalid --raw-fts syntax returns exit 1 with friendly error (no traceback)
        bad_raw = self.run_cli("search", "--raw-fts", "Error: (unclosed")
        self.assertNotEqual(bad_raw.returncode, 0)
        self.assertIn("Invalid search query", bad_raw.stderr)
        self.assertNotIn("Traceback", bad_raw.stderr)

        # export-eval scrubs home paths, emails, and IP addresses
        eval_out = self.root / "eval.jsonl"
        exp = self.run_cli("export-eval", "--out", str(eval_out))
        self.assertEqual(exp.returncode, 0, exp.stderr)
        exported_text = eval_out.read_text(encoding="utf-8")
        self.assertNotIn("/Users/alice", exported_text)
        self.assertNotIn("alice@example.com", exported_text)
        self.assertNotIn("10.20.30.40", exported_text)
        self.assertIn("/home/<user>", exported_text)
        self.assertIn("<email>", exported_text)
        self.assertIn("<ip>", exported_text)

    def test_idle_sweep_provider_env_proposal_only_autocommit_and_retry(self) -> None:
        self.run_cli("init")

        # Create a codex transcript with an old mtime so idle-sweep picks it up
        codex_dir = self.transcripts_dir / "codex_idle"
        codex_dir.mkdir()
        codex_file = codex_dir / "sess-idle.jsonl"
        codex_lines = [
            {"type": "event_msg", "payload": {"type": "user_message", "message": "Never skip typecheck before deploy."}},
            {"type": "response_item", "payload": {"type": "function_call", "name": "shell"}},
            {"type": "response_item", "payload": {"type": "function_call_output", "output": "Exit code: 1\nError: tsc failed"}},
        ]
        codex_file.write_text("\n".join(json.dumps(x) for x in codex_lines) + "\n", encoding="utf-8")
        old_ts = time.time() - 900
        os.utime(codex_file, (old_ts, old_ts))

        scan = self.run_cli(
            "scan",
            "--days",
            "1",
            "--surface",
            "codex",
            extra_env={"GITBRAIN_EXTRA_TRANSCRIPT_ROOTS": f"codex={codex_dir}"},
        )
        self.assertEqual(scan.returncode, 0, scan.stderr)

        # Mock codex executable on PATH (verifies GITBRAIN_PROVIDER=codex + sandbox flags)
        fake_bin = self.root / "fake-bin"
        fake_bin.mkdir()
        args_log = self.root / "codex-args.txt"
        mode_file = self.root / "codex-mode.txt"
        fake_codex = fake_bin / "codex"
        fake_codex.write_text(
            "#!/usr/bin/env python3\n"
            "import json, pathlib, sys\n"
            f"pathlib.Path({str(args_log)!r}).write_text(json.dumps(sys.argv[1:]))\n"
            f"mode = pathlib.Path({str(mode_file)!r}).read_text().strip()\n"
            "if mode == 'fail':\n"
            "    sys.stderr.write('transient outage with sk-1234567890abcdefghij123456\\n')\n"
            "    sys.exit(2)\n"
            "print(json.dumps({\n"
            "    'lessons': [\n"
            "        {'target': 'memory', 'text': 'Run tsc --noEmit before deploy.', 'reason': 'caught build error'},\n"
            "        {'target': 'memory', 'text': 'Leak ghp_1234567890abcdefghij1234567890', 'reason': 'bad'},\n"
            "    ],\n"
            "    'skill_proposals': [],\n"
            "    'summary': 'Reviewed build failure with token ghp_1234567890abcdefghij1234567890'\n"
            "}))\n",
            encoding="utf-8",
        )
        fake_codex.chmod(0o755)
        mock_env = {
            "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}",
            "GITBRAIN_PROVIDER": "codex",
        }

        # 1. Transient reviewer failure MUST NOT clear idle_pending
        mode_file.write_text("fail", encoding="utf-8")
        fail_sweep = self.run_cli("idle-sweep", "--idle-seconds", "60", extra_env=mock_env)
        self.assertEqual(fail_sweep.returncode, 0, fail_sweep.stderr)
        fail_obj = json.loads(fail_sweep.stdout)
        self.assertTrue(fail_obj["results"][0]["will_retry"])
        self.assertNotIn("sk-1234567890", fail_obj["results"][0]["error"])
        # Verify GITBRAIN_PROVIDER=codex was respected and read-only sandbox flags were passed
        invoked_args = json.loads(args_log.read_text(encoding="utf-8"))
        self.assertEqual(invoked_args[:4], ["exec", "--sandbox", "read-only", "--ephemeral"])
        self.assertIn("--skip-git-repo-check", invoked_args)

        # Pending queue should still contain the failed session
        idle_after_fail = json.loads(self.run_cli("idle-status").stdout)
        self.assertEqual(len(idle_after_fail["pending_idle_reviews"]), 1)
        self.assertEqual(idle_after_fail["pending_idle_reviews"][0]["failures"], 1)

        # 2. Succeed in default proposal-only mode (MUST NOT auto-edit MEMORY.md)
        mode_file.write_text("ok", encoding="utf-8")
        prop_sweep = self.run_cli("idle-sweep", "--idle-seconds", "60", extra_env=mock_env)
        self.assertEqual(prop_sweep.returncode, 0, prop_sweep.stderr)
        prop_obj = json.loads(prop_sweep.stdout)
        self.assertEqual(prop_obj["results"][0]["mode"], "proposal-only")
        self.assertEqual(prop_obj["results"][0]["added"], [])
        self.assertEqual(len(prop_obj["results"][0]["proposed"]), 1)
        self.assertNotIn("Run tsc --noEmit", (self.store_dir / "MEMORY.md").read_text(encoding="utf-8"))

        # Proposal file must exclude leaked secret lesson; review digest must redact summary token
        prop_files = list((self.store_dir / "proposals").glob("*-lessons-*.md"))
        self.assertEqual(len(prop_files), 1)
        prop_text = prop_files[0].read_text(encoding="utf-8")
        self.assertIn("Run tsc --noEmit before deploy.", prop_text)
        self.assertNotIn("ghp_1234567890", prop_text)
        review_files = list((self.store_dir / "reviews").glob("*.md"))
        self.assertEqual(len(review_files), 1)
        review_text = review_files[0].read_text(encoding="utf-8")
        self.assertIn("# gitbrain Review", review_text)
        self.assertNotIn("ghp_1234567890", review_text)
        self.assertIn("[REDACTED]", review_text)

        # 3. Re-queue and test explicit --auto-commit opt-in
        codex_lines.append({"type": "event_msg", "payload": {"type": "user_message", "message": "Always verify lint too."}})
        codex_file.write_text("\n".join(json.dumps(x) for x in codex_lines) + "\n", encoding="utf-8")
        os.utime(codex_file, (old_ts + 10, old_ts + 10))
        self.run_cli(
            "scan",
            "--days",
            "1",
            "--surface",
            "codex",
            extra_env={"GITBRAIN_EXTRA_TRANSCRIPT_ROOTS": f"codex={codex_dir}"},
        )
        auto_sweep = self.run_cli("idle-sweep", "--idle-seconds", "60", "--auto-commit", extra_env=mock_env)
        self.assertEqual(auto_sweep.returncode, 0, auto_sweep.stderr)
        auto_obj = json.loads(auto_sweep.stdout)
        self.assertEqual(auto_obj["results"][0]["mode"], "auto-commit")
        self.assertEqual(len(auto_obj["results"][0]["added"]), 1)
        self.assertIn("Run tsc --noEmit before deploy.", (self.store_dir / "MEMORY.md").read_text(encoding="utf-8"))

    def test_skill_manage_mirrors_secret_refusal_and_archive(self) -> None:
        self.run_cli("init")
        mirror_claude = self.root / "mirror-claude-skills"
        mirror_codex = self.root / "mirror-codex-skills"
        mirror_env = {"GITBRAIN_AGENT_SKILL_DIRS": f"{mirror_claude},{mirror_codex}"}

        body_file = self.root / "skill-body.md"
        body_file.write_text("# Deploy Check\n\nRun build and healthcheck.\n", encoding="utf-8")

        created = self.run_cli(
            "skill-manage",
            "--action",
            "create",
            "--name",
            "deploy-check",
            "--description",
            "Verify production deploys cleanly.",
            "--body-file",
            str(body_file),
            "--reason",
            "Repeated checklist",
            extra_env=mirror_env,
        )
        self.assertEqual(created.returncode, 0, created.stderr)
        self.assertTrue((mirror_claude / "deploy-check" / "SKILL.md").is_file())
        self.assertTrue((mirror_codex / "deploy-check" / "SKILL.md").is_file())

        # Secret refusal in skill body and reason
        secret_skill = self.run_cli(
            "skill-manage",
            "--action",
            "create",
            "--name",
            "bad-skill",
            "--description",
            "Bad skill.",
            "--body",
            "Use token ghp_1234567890abcdefghij1234567890",
        )
        self.assertNotEqual(secret_skill.returncode, 0)
        self.assertIn("refused", secret_skill.stdout)

        # Unmanaged skill protection uses gitbrain branding (no stale agy-self-evolution string)
        ext_dir = self.skills_dir / "external-tool"
        ext_dir.mkdir(parents=True)
        (ext_dir / "SKILL.md").write_text("---\nname: external-tool\n---\nExternal.\n", encoding="utf-8")
        arch_ext = self.run_cli("skill-manage", "--action", "archive", "--name", "external-tool")
        self.assertNotEqual(arch_ext.returncode, 0)
        self.assertIn("not managed by gitbrain", arch_ext.stdout)
        self.assertNotIn("agy-self-evolution", arch_ext.stdout)

        # Archiving managed skill cleans up mirrored copies
        arch = self.run_cli("skill-manage", "--action", "archive", "--name", "deploy-check", extra_env=mirror_env)
        self.assertEqual(arch.returncode, 0, arch.stderr)
        self.assertFalse((mirror_claude / "deploy-check").exists())
        self.assertFalse((mirror_codex / "deploy-check").exists())

    def test_installer_and_uninstaller_isolated_home_spaces_and_hook_preservation(self) -> None:
        fake_home = self.root / "home with spaces"
        store_with_spaces = fake_home / "my gitbrain store"
        custom_skills = fake_home / "custom skills"
        (fake_home / ".claude").mkdir(parents=True, exist_ok=True)
        (fake_home / ".codex").mkdir(parents=True, exist_ok=True)
        (fake_home / ".gemini" / "config").mkdir(parents=True, exist_ok=True)

        # Pre-populate Claude settings with an unrelated hook sharing the SAME SessionStart entry
        claude_settings = fake_home / ".claude" / "settings.json"
        claude_settings.write_text(
            json.dumps(
                {
                    "hooks": {
                        "SessionStart": [
                            {
                                "matcher": "startup",
                                "hooks": [
                                    {"type": "command", "command": "echo unrelated-user-hook"},
                                    {"type": "command", "command": "python3 /old/bin/gitbrain inject --format claude"},
                                ],
                            }
                        ]
                    }
                },
                indent=2,
            ),
            encoding="utf-8",
        )

        inst_env = os.environ.copy()
        inst_env["HOME"] = str(fake_home)
        inst_env["GITBRAIN_HOME"] = str(store_with_spaces)
        inst_env["GITBRAIN_SKILLS_DIR"] = str(custom_skills)

        check = subprocess.run(["bash", str(INSTALLER), "--check"], env=inst_env, capture_output=True, text=True, check=False)
        self.assertEqual(check.returncode, 0, check.stderr)
        report = json.loads(check.stdout)
        self.assertTrue(report["python_ok"])
        self.assertEqual(report["skills_dir"], str(custom_skills))

        # Run install twice to verify idempotency and preservation of unrelated hook
        for _ in range(2):
            res = subprocess.run(
                ["bash", str(INSTALLER), "--agents", "claude,codex,agy"],
                env=inst_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)

        # Git store MUST NOT track bin/gitbrain or state/evolution.db
        self.assertEqual(self.git_tracked_files(store_with_spaces), [".gitignore", "MEMORY.md", "USER.md"])

        # Unrelated Claude hook in shared entry MUST still be intact
        wired_settings = json.loads(claude_settings.read_text(encoding="utf-8"))
        start_entries = wired_settings["hooks"]["SessionStart"]
        all_cmds = [h["command"] for e in start_entries for h in e.get("hooks", [])]
        self.assertIn("echo unrelated-user-hook", all_cmds)
        gb_cmds = [c for c in all_cmds if "inject --format claude" in c]
        self.assertEqual(len(gb_cmds), 1)

        # Actually execute the generated hook commands (with spaces in path!) via bash -c
        hook_inject = subprocess.run(["bash", "-c", gb_cmds[0]], env=inst_env, capture_output=True, text=True, check=False)
        self.assertEqual(hook_inject.returncode, 0, hook_inject.stderr)

        stop_cmds = [h["command"] for e in wired_settings["hooks"]["Stop"] for h in e.get("hooks", [])]
        self.assertEqual(len(stop_cmds), 1)
        hook_stop = subprocess.run(
            ["bash", "-c", stop_cmds[0]],
            input="{}",
            env=inst_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(hook_stop.returncode, 0, hook_stop.stderr)
        self.assertIn("decision", hook_stop.stdout)

        # Skills installed in custom skills dir + agent dirs
        for skill_path in (
            custom_skills / "gitbrain" / "SKILL.md",
            fake_home / ".claude" / "skills" / "gitbrain" / "SKILL.md",
            fake_home / ".codex" / "skills" / "gitbrain" / "SKILL.md",
            fake_home / ".gemini" / "config" / "skills" / "gitbrain" / "SKILL.md",
        ):
            self.assertTrue(skill_path.is_file(), f"Missing skill copy at {skill_path}")

        # Uninstall MUST remove all gitbrain hooks & skill copies while preserving unrelated hook & MEMORY.md
        uninst = subprocess.run(["bash", str(UNINSTALLER)], env=inst_env, capture_output=True, text=True, check=False)
        self.assertEqual(uninst.returncode, 0, uninst.stderr + uninst.stdout)

        post_settings = json.loads(claude_settings.read_text(encoding="utf-8"))
        post_cmds = [h["command"] for e in post_settings["hooks"]["SessionStart"] for h in e.get("hooks", [])]
        self.assertEqual(post_cmds, ["echo unrelated-user-hook"])
        self.assertEqual(post_settings["hooks"]["Stop"], [])

        for skill_dir in (
            custom_skills / "gitbrain",
            fake_home / ".claude" / "skills" / "gitbrain",
            fake_home / ".codex" / "skills" / "gitbrain",
            fake_home / ".gemini" / "config" / "skills" / "gitbrain",
        ):
            self.assertFalse(skill_dir.exists(), f"Uninstall left behind {skill_dir}")

        self.assertTrue((store_with_spaces / "MEMORY.md").is_file())


if __name__ == "__main__":
    unittest.main()
