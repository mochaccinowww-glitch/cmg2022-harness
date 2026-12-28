import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from harness import snapshot
from physics import check, examine, load_export

EXAMPLE = ROOT / "examples/audit"


class ExportTest(unittest.TestCase):
    def setUp(self):
        self.config, self.rows, _ = load_export(EXAMPLE, "export-a", "mapping.json")

    def test_cross_export(self):
        result = examine(EXAMPLE, "export-a", "mapping.json", "export-b")
        self.assertLess(max(result["max_abs_delta"].values()), 1e-12)
        self.assertEqual(result["checks"]["max_abs_residual_kg"], 0)
        frames = result["checks"]["diagnostics"]
        self.assertEqual([d["bhp_role"] for d in frames], ["control", "candidate_response", "shut"])
        self.assertEqual([d["gor_sm3_sm3"] for d in frames], [100, 120, None])

    def test_physical_failures(self):
        for key, bad in (("sg", 0.8), ("sw", -0.2), ("bhp", 0), ("inventory", 640),
                         ("injected", 400), ("time", 10), ("oil", -1), ("control", "SHUT")):
            with self.subTest(field=key), self.assertRaises(ValueError):
                rows = [dict(row) for row in self.rows]
                rows[1][key] = bad
                check(self.config, rows)
        with self.assertRaisesRegex(ValueError, "window"):
            check(self.config, self.rows[:-1])
        self.rows[1]["oil"] = 0.001
        self.assertIsNone(check(self.config, self.rows)["diagnostics"][1]["gor_sm3_sm3"])

    def test_interval_residual_can_exceed_cumulative_tolerance(self):
        self.rows[1]["inventory"] -= 0.0009
        self.rows[2]["inventory"] += 0.0009
        report = check(self.config, self.rows)
        self.assertAlmostEqual(report["max_abs_residual_kg"], 0.0009)
        self.assertAlmostEqual(report["max_abs_interval_residual_kg"], 0.0018)
        self.assertIsNone(report["interval_tol_kg"])
        self.config["interval_tol_kg"] = 0.001
        with self.assertRaisesRegex(ValueError, "Interval balance"):
            check(self.config, self.rows)

    def test_mapping_and_scope_failures(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve() / "study"
        shutil.copytree(EXAMPLE, root)
        case = root / "cases/export-a"
        manifest = root / "registry/export-a.json"
        original = json.loads(manifest.read_text(encoding="utf-8"))
        for edits, match in (
            (dict(standard_conditions="different separator"), "scope"),
            (dict(accounting="open"), "boundary fluxes"),
            (dict(columns=dict(self.config["columns"], gas=["qg", "reservoir-m3/d"])), "unit"),
            (dict(source="../export.csv"), "Unregistered"),
            (dict(tolerance_basis=""), "metadata"),
            (dict(balance_tol_kg="nan"), "finite"),
        ):
            with self.subTest(field=next(iter(edits))):
                (case / "mapping.json").write_text(json.dumps({**self.config, **edits}), encoding="utf-8")
                manifest.write_text(json.dumps(dict(original, files=snapshot(case))), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, match):
                    examine(root, "export-a", "mapping.json", "export-b")
        (case / "export.csv").write_text("changed", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "modified"):
            examine(root, "export-a", "mapping.json")
