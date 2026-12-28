import json
import hashlib
import os
import subprocess
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import batch
from harness import execute


class BatchTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        execute(SimpleNamespace(command="init", project=self.root))
        for name in ("a", "b"):
            src = self.root / "cases" / name
            src.mkdir()
            (src / "model.dat").write_text("synthetic test input only")
            execute(SimpleNamespace(command="register", project=self.root, id=name,
                                    entry="model.dat", parent=None, note="test"))
        self.plan = self.root / "batch.json"
        self.plan.write_text(json.dumps({"cases": ["a", "b"]}))

    def test_preview_and_execution(self):
        def stub(argv, cwd, **kwargs):
            self.assertEqual(argv[1:], ["-f", "model.dat"])
            for ext in ("out", "sr3"):
                (cwd / ("model." + ext)).write_bytes(b"synthetic fixture")
            return SimpleNamespace(returncode=0)

        with patch.dict(os.environ, CMG_GEM_EXE=sys.executable), patch("batch.subprocess.run", side_effect=stub) as runner:
            self.assertEqual(batch.run(self.root, self.plan, None)["prepared"], 2)
            runner.assert_not_called()
            self.assertFalse((self.root / "runs").exists())
            result = batch.run(self.root, self.plan, "first", execute=True)
            self.assertEqual(result["awaiting_native_review"], ["a", "b"])
            with self.assertRaises(FileExistsError):
                batch.run(self.root, self.plan, "first", execute=True)
            self.assertEqual(runner.call_count, 2)
            self.assertFalse((self.root / "cases/a/model.out").exists())

    def test_missing_outputs_stop_and_changed_input_blocks_preview(self):
        with patch.dict(os.environ, CMG_GEM_EXE=sys.executable), patch("batch.subprocess.run", return_value=SimpleNamespace(returncode=0)) as runner:
            with self.assertRaisesRegex(ValueError, "stopped at a"):
                batch.run(self.root, self.plan, "first", execute=True)
            runner.assert_called_once()
        self.assertFalse((self.root / "runs/first/b").exists())
        (self.root / "cases/a/model.dat").write_text("changed")
        with self.assertRaisesRegex(ValueError, "modified"):
            batch.run(self.root, self.plan, None)

    def test_exclusive_across_attempts_and_exact_plan(self):
        original = self.plan.read_bytes()
        preview = batch.run(self.root, self.plan, None)
        self.plan.write_text('{"cases":["b"]}', encoding="utf8")
        with self.assertRaisesRegex(ValueError, "Plan changed"):
            batch.run(self.root, self.plan, "changed", True, expect_plan=preview["plan_sha256"])
        self.plan.write_bytes(original)

        def stub(argv, cwd, **kwargs):
            self.plan.write_text('{"cases":["b"]}', encoding="utf8")
            with self.assertRaisesRegex(ValueError, "batch lock"):
                batch.run(self.root, self.plan, "other", True)
            for ext in ("out", "sr3"):
                (cwd / ("model." + ext)).write_bytes(b"ok")
            return SimpleNamespace(returncode=0)

        with patch.dict(os.environ, CMG_GEM_EXE=sys.executable), patch("batch.subprocess.run", side_effect=stub):
            batch.run(self.root, self.plan, "one", True)
        self.assertFalse((self.root / "runs/other").exists())
        meta = json.loads((self.root / "runs/one/batch.json").read_text(encoding="utf8"))
        self.assertEqual(meta["plan_sha256"], hashlib.sha256(original).hexdigest())
        self.assertEqual(meta["cases"], ["a", "b"])
        self.assertFalse(batch.inspect_attempt(self.root, "one")["active_or_stale_lock"])
        (self.root / "runs/one/a/model.sr3").write_bytes(b"xx")
        with self.assertRaisesRegex(ValueError, "changed output"):
            batch.inspect_attempt(self.root, "one")

    def test_failed_case_retry_and_no_replay_of_successful_case(self):
        def stub(argv, cwd, **kwargs):
            if cwd.name == "b" and cwd.parent.name == "first":
                return SimpleNamespace(returncode=7)
            for ext in ("out", "sr3"):
                (cwd / ("model." + ext)).write_bytes(b"ok")
            return SimpleNamespace(returncode=0)

        with patch.dict(os.environ, CMG_GEM_EXE=sys.executable), patch("batch.subprocess.run", side_effect=stub):
            with self.assertRaisesRegex(ValueError, "stopped at b"):
                batch.run(self.root, self.plan, "first", True)
            first = batch.inspect_attempt(self.root, "first")
            self.assertEqual(first["states"], {"a": "awaiting_native_review", "b": "failed"})
            with self.assertRaisesRegex(ValueError, "Retry requires"):
                batch.run(self.root, self.plan, "again", True, retry_from="first")
            self.plan.write_text('{"cases":["b"]}', encoding="utf8")
            result = batch.run(self.root, self.plan, "again", True, retry_from="first")
            self.assertEqual(result["awaiting_native_review"], ["b"])
            self.assertFalse((self.root / "runs/again/a").exists())
            with self.assertRaisesRegex(ValueError, "Already retried"):
                batch.run(self.root, self.plan, "third", True, retry_from="first")
            self.assertEqual(batch.inspect_attempt(self.root, "first")["retried_by"], {"b": "again"})
            receipt = self.root / "runs/again/b/result.json"
            data = json.loads(receipt.read_text(encoding="utf8"))
            receipt.write_text(json.dumps(dict(data, status="failed")), encoding="utf8")
            with self.assertRaisesRegex(ValueError, "Unexpected result"):
                batch.inspect_attempt(self.root, "again")

    def test_changed_registered_version_after_preview(self):
        fingerprint = batch.run(self.root, self.plan, None)["inputs_sha256"]
        manifest = self.root / "registry/a.json"
        manifest.write_text(manifest.read_text(encoding="utf8") + "\n", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "since preview"):
            batch.run(self.root, self.plan, "changed", True, expect_inputs=fingerprint)
        self.assertFalse((self.root / "runs").exists())

    def test_orphan_solver_files_do_not_enable_automatic_retry(self):
        with patch.dict(os.environ, CMG_GEM_EXE=sys.executable), patch(
                "batch.subprocess.run", return_value=SimpleNamespace(returncode=2)):
            with self.assertRaisesRegex(ValueError, "stopped"):
                batch.run(self.root, self.plan, "attempt", True)
        job = self.root / "runs/attempt/a"
        (job / "result.json").unlink()
        (job / "launch.json").unlink()
        self.assertTrue((job / "console.log").exists())
        self.assertEqual(batch.inspect_attempt(self.root, "attempt")["states"]["a"], "unknown_after_launch")
        with self.assertRaisesRegex(ValueError, "Unresolved"):
            batch.run(self.root, self.plan, None, retry_from="attempt")

    def test_modified_launch_and_invalid_plan(self):
        with patch.dict(os.environ, CMG_GEM_EXE=sys.executable), patch(
                "batch.subprocess.run", return_value=SimpleNamespace(returncode=2)):
            with self.assertRaisesRegex(ValueError, "stopped"):
                batch.run(self.root, self.plan, "attempt", True)
        launch = self.root / "runs/attempt/a/launch.json"
        launch.write_text("{}", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "Launch record"):
            batch.inspect_attempt(self.root, "attempt")
        self.plan.write_text('{"cases":["a"],"solver":"different"}', encoding="utf8")
        with self.assertRaisesRegex(ValueError, "Expected only"):
            batch.run(self.root, self.plan, None)

    def test_interruption_requires_reconciliation(self):
        with patch.dict(os.environ, CMG_GEM_EXE=sys.executable), patch(
                "batch.subprocess.run", side_effect=KeyboardInterrupt) as solver:
            with self.assertRaises(KeyboardInterrupt):
                batch.run(self.root, self.plan, "cut", True)
            interim = batch.inspect_attempt(self.root, "cut")
            self.assertTrue(interim["active_or_stale_lock"])
            self.assertEqual(interim["states"], {"a": "unknown_after_launch", "b": "not_started"})
            with self.assertRaisesRegex(ValueError, "batch lock"):
                batch.run(self.root, self.plan, "different", True)
            with self.assertRaisesRegex(ValueError, "Unresolved"):
                batch.run(self.root, self.plan, None, retry_from="cut")
            solver.assert_called_once()

    def test_second_dispatcher_in_another_process(self):
        # Save the real process launcher before the parent GEM call is replaced.
        invoke = subprocess.run
        script = str(Path(batch.__file__).resolve())
        other = [sys.executable, script, "--project", str(self.root), "--plan", str(self.plan),
                 "--attempt", "second", "--execute"]

        def stub(argv, cwd, **kwargs):
            contender = invoke(other, capture_output=True, text=True, timeout=15)
            self.assertNotEqual(contender.returncode, 0)
            self.assertIn("Project batch lock exists", contender.stderr)
            self.assertFalse((self.root / "runs/second").exists())
            return SimpleNamespace(returncode=2)

        with patch.dict(os.environ, CMG_GEM_EXE=sys.executable), patch(
                "batch.subprocess.run", side_effect=stub) as solver:
            with self.assertRaisesRegex(ValueError, "stopped at a"):
                batch.run(self.root, self.plan, "first", True)
            solver.assert_called_once()
