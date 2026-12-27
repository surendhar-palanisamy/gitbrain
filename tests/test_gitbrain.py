import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parent.parent / "bin" / "gitbrain"


class GitbrainTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        self.store_dir = root / "store"
        self.skills_dir = root / "skills"
        self.ro_dir = root / "readonly-mem"
        self.transcripts_dir = root / "transcripts"
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        self.ro_dir.mkdir(parents=True, exist_ok=True)
        self.transcripts_dir.mkdir(parents=True, exist_ok=True)

        self.env = os.environ.copy()
        self.env["GITBRAIN_HOME"] = str(self.store_dir)
        self.env["GITBRAIN_SKILLS_DIR"] = str(self.skills_dir)
        self.env["GITBRAIN_READONLY_MEMORY_DIR"] = str(self.ro_dir)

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

    def test_init_and_status(self) -> None:
        res = self.run_cli("init")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue((self.store_dir / "MEMORY.md").is_file())
        self.assertTrue((self.store_dir / "USER.md").is_file())
        self.assertTrue((self.store_dir / ".git").is_dir())

        status = self.run_cli("status")
        self.assertEqual(status.returncode, 0, status.stderr)
        payload = json.loads(status.stdout)
        self.assertEqual(payload["store"], str(self.store_dir))
        self.assertEqual(payload["signals_unreviewed"], 0)

    def test_memory_add_dedup_and_secret_refusal(self) -> None:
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
        self.assertEqual(json.loads(add2.stdout).get("skipped"), "duplicate_in_agy_memory")

        secret_res = self.run_cli(
            "memory-add",
            "--target",
            "memory",
            "--text",
            "Use token ghp_1234567890abcdefghij1234567890 for API calls.",
        )
        self.assertNotEqual(secret_res.returncode, 0)
        self.assertIn("refused", secret_res.stdout)

        (self.ro_dir / "USER.md").write_text(
            "- Prefer dark mode in terminal apps.\n", encoding="utf-8"
        )
        add3 = self.run_cli(
            "memory-add",
            "--target",
            "user",
            "--text",
            "Prefer dark mode in terminal apps.",
        )
        self.assertEqual(add3.returncode, 0)
        self.assertEqual(json.loads(add3.stdout).get("skipped"), "already_in_readonly_memory")

    def test_inject_all_three_formats(self) -> None:
        self.run_cli("init")
        self.run_cli(
            "memory-add",
            "--target",
            "user",
            "--text",
            "Keep status updates short and outcome-first.",
        )

        # Antigravity format
        agy = self.run_cli("inject", "--format", "agy")
        self.assertEqual(agy.returncode, 0, agy.stderr)
        agy_obj = json.loads(agy.stdout)
        self.assertIn("injectSteps", agy_obj)

        # Claude Code format
        claude = self.run_cli("inject", "--format", "claude")
        self.assertEqual(claude.returncode, 0, claude.stderr)
        claude_obj = json.loads(claude.stdout)
        self.assertEqual(claude_obj["hookSpecificOutput"]["hookEventName"], "SessionStart")
        self.assertIn("Keep status updates short", claude_obj["hookSpecificOutput"]["additionalContext"])

        # Plain Markdown format (Codex / T3 Code / generic)
        plain = self.run_cli("inject", "--format", "plain")
        self.assertEqual(plain.returncode, 0, plain.stderr)
        self.assertIn("Keep status updates short", plain.stdout)

    def test_multi_agent_transcript_ingestion_and_fts_search(self) -> None:
        self.run_cli("init")

        # 1. Claude Code transcript (correction + tool_result error)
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
                    "content": [{"type": "tool_result", "is_error": True, "content": "ModuleNotFoundError: canvas"}],
                },
            },
            {"type": "user", "message": {"role": "user", "content": "Never use yarn here, always use npm."}},
        ]
        claude_file.write_text("\n".join(json.dumps(x) for x in claude_lines) + "\n", encoding="utf-8")

        # 2. Codex CLI transcript (user correction + function_call_output exit code 1)
        codex_dir = self.transcripts_dir / "codex"
        codex_dir.mkdir()
        codex_file = codex_dir / "sess-codex.jsonl"
        codex_lines = [
            {"type": "event_msg", "payload": {"type": "user_message", "message": "Don't touch migrations manually."}},
            {"type": "response_item", "payload": {"type": "function_call", "name": "shell"}},
            {"type": "response_item", "payload": {"type": "function_call_output", "output": "Process exited with code: 1\nError: EADDRINUSE port 3000"}},
        ]
        codex_file.write_text("\n".join(json.dumps(x) for x in codex_lines) + "\n", encoding="utf-8")

        # 3. Stop-hook works for Claude Code payload format
        stop = self.run_cli(
            "stop-hook",
            stdin_text=json.dumps({"session_id": "claude-hook-1", "transcript_path": str(claude_file)}),
        )
        self.assertEqual(stop.returncode, 0, stop.stderr)

        # Scan Codex transcript via GITBRAIN_EXTRA_TRANSCRIPT_ROOTS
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

        # Search catches BOTH Claude and Codex errors via FTS5
        s1 = self.run_cli("search", "ModuleNotFoundError")
        self.assertEqual(s1.returncode, 0)
        self.assertIn("ModuleNotFoundError", s1.stdout)

        s2 = self.run_cli("search", "EADDRINUSE")
        self.assertEqual(s2.returncode, 0)
        self.assertIn("EADDRINUSE", s2.stdout)

    def test_skill_manage_and_external_protection(self) -> None:
        self.run_cli("init")
        body_file = pathlib.Path(self.tmp.name) / "skill-body.md"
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
        )
        self.assertEqual(created.returncode, 0, created.stderr)
        skill_text = (self.skills_dir / "deploy-check" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("managed-by: gitbrain", skill_text)

        ext_dir = self.skills_dir / "external-tool"
        ext_dir.mkdir(parents=True)
        (ext_dir / "SKILL.md").write_text("---\nname: external-tool\n---\nExternal.\n", encoding="utf-8")
        patch_ext = self.run_cli(
            "skill-manage",
            "--action",
            "patch",
            "--name",
            "external-tool",
            "--body-file",
            str(body_file),
        )
        self.assertNotEqual(patch_ext.returncode, 0)

        prop = self.run_cli(
            "skill-manage",
            "--action",
            "propose",
            "--name",
            "external-tool",
            "--body-file",
            str(body_file),
            "--reason",
            "Suggest adding retry step",
        )
        self.assertEqual(prop.returncode, 0, prop.stderr)
        self.assertEqual(len(list((self.store_dir / "proposals").glob("*-external-tool.md"))), 1)

    def test_installer_preflight_check(self) -> None:
        installer = SCRIPT.parent.parent / "install.sh"
        res = subprocess.run(
            ["bash", str(installer), "--check"],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        report = json.loads(res.stdout)
        self.assertTrue(report["python_ok"])
        self.assertEqual(report["store_dir"], str(self.store_dir))
        self.assertIsInstance(report["detected_agents"], list)


if __name__ == "__main__":
    unittest.main()
