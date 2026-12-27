import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parent.parent / "bin" / "agy_evolve.py"


class AgyEvolveTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        self.store_dir = root / "store"
        self.skills_dir = root / "skills"
        self.ro_dir = root / "readonly-mem"
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        self.ro_dir.mkdir(parents=True, exist_ok=True)
        self.env = os.environ.copy()
        self.env["AGY_EVOLVE_STORE_DIR"] = str(self.store_dir)
        self.env["AGY_EVOLVE_SKILLS_DIR"] = str(self.skills_dir)
        self.env["AGY_EVOLVE_READONLY_MEMORY_DIR"] = str(self.ro_dir)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            env=self.env,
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
        data1 = json.loads(add1.stdout)
        self.assertTrue(data1["ok"])
        self.assertTrue(data1["committed"])

        # Duplicate is skipped cleanly
        add2 = self.run_cli(
            "memory-add",
            "--target",
            "memory",
            "--text",
            "Always run pytest -q before pushing.",
        )
        self.assertEqual(add2.returncode, 0)
        data2 = json.loads(add2.stdout)
        self.assertEqual(data2.get("skipped"), "duplicate_in_agy_memory")

        # Secret pattern is refused
        secret_res = self.run_cli(
            "memory-add",
            "--target",
            "memory",
            "--text",
            "Use token ghp_1234567890abcdefghij1234567890 for API calls.",
        )
        self.assertNotEqual(secret_res.returncode, 0)
        self.assertIn("refused", secret_res.stdout)

        # Read-only external memory deduplication works when configured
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

    def test_skill_manage_create_patch_propose_and_protect_external(self) -> None:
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
            "Repeated manual checklist",
        )
        self.assertEqual(created.returncode, 0, created.stderr)
        self.assertTrue((self.skills_dir / "deploy-check" / "SKILL.md").is_file())

        # Record use
        used = self.run_cli("skill-manage", "--action", "record-use", "--name", "deploy-check")
        self.assertEqual(used.returncode, 0)

        # External skill cannot be patched directly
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

        # Propose stages cleanly under proposals/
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
        proposals = list((self.store_dir / "proposals").glob("*-external-tool.md"))
        self.assertEqual(len(proposals), 1)

    def test_inject_and_idle_status(self) -> None:
        self.run_cli("init")
        self.run_cli(
            "memory-add",
            "--target",
            "user",
            "--text",
            "Keep status updates short and outcome-first.",
        )
        inj = self.run_cli("inject")
        self.assertEqual(inj.returncode, 0, inj.stderr)
        self.assertIn("Keep status updates short", inj.stdout)

        idle = self.run_cli("idle-status")
        self.assertEqual(idle.returncode, 0, idle.stderr)
        self.assertEqual(json.loads(idle.stdout)["pending_idle_reviews"], [])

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
        self.assertFalse(report["store_exists"])


if __name__ == "__main__":
    unittest.main()
