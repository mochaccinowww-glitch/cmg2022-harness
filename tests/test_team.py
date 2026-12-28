import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from team import REVIEWS, SPECIALISTS, audit, capacity, plan

EXAMPLE = ROOT / "examples/audit"


class AllocationTest(unittest.TestCase):
    def test_seat_limits_and_coverage(self):
        self.assertEqual(plan()["budget_including_lead"], 8)
        self.assertEqual(plan("simple")["child_work"], [])
        for tier, expected in (("economy", 4), ("standard", 8), ("high", 12)):
            for task, topics in SPECIALISTS.items():
                with self.subTest(tier=tier, task=task):
                    p = plan(task, tier, children=32)
                    self.assertFalse(p["execution_authorized"])
                    self.assertEqual(len(p["child_work"]), expected - 1)
                    self.assertEqual(p["child_work"][:2], [["recompute"], ["challenge"]])
                    self.assertCountEqual([duty for group in p["child_work"] for duty in group],
                                          [*REVIEWS, *topics])
        self.assertEqual(plan(total=16, children=32)["effective_ceiling"], 16)
        self.assertEqual(plan(total=16, children=3)["effective_ceiling"], 4)
        self.assertEqual(plan(tier="high", focus=["fluids"])["child_work"][-1], ["fluids"])
        self.assertEqual(plan(children=1)["independent_review"], "separate_waves")
        self.assertEqual(plan(children=0)["independent_review"], "unavailable")
        self.assertEqual(capacity("economy", active=6)["room_for_new_children"], 0)
        self.assertEqual(capacity("economy", active=2)["room_for_new_children"], 1)
        for inputs in ({"total": 0}, {"children": -1}, {"tier": "economy", "total": 12},
                       {"active": True}, {"tier": "invalid"}):
            with self.assertRaises(ValueError):
                capacity(**{"tier": None, **inputs})


class ReplayTest(unittest.TestCase):
    def setUp(self):
        self.record = json.loads((EXAMPLE / "review.json").read_text(encoding="utf-8"))
        self.events = self.record["events"]

    def test_replay_and_metadata(self):
        result = audit(EXAMPLE, self.record, final=True)
        self.assertEqual(result["peak_including_lead"], 3)
        self.assertEqual(result["active_including_lead"], 1)
        self.assertEqual(result["missing_reviews"], [])
        self.events[0]["requested_model"] = "requested"
        self.assertIsNone(audit(EXAMPLE, self.record)["work"][0]["observed_model"])
        self.events[0]["observed_model"] = "actual"
        with self.assertRaisesRegex(ValueError, "metadata_source"):
            audit(EXAMPLE, self.record)
        self.events[0].update(observed_model=23, metadata_source="test")
        with self.assertRaisesRegex(ValueError, "observed_model"):
            audit(EXAMPLE, self.record)

    def test_same_person_cannot_relabel_a_review(self):
        self.events[1], self.events[2] = self.events[2], self.events[1]
        self.events[2].update(at=self.events[1]["at"], agent="example-one")
        with self.assertRaisesRegex(ValueError, "distinct"):
            audit(EXAMPLE, self.record)
        self.events[0]["agent"] = self.record["lead"]
        with self.assertRaisesRegex(ValueError, "lead"):
            audit(EXAMPLE, self.record)

    def test_missing_tampered_and_duplicate_evidence(self):
        missing = self.events.pop()
        self.assertEqual(audit(EXAMPLE, self.record)["missing_reviews"], ["challenge"])
        with self.assertRaisesRegex(ValueError, "independent"):
            audit(EXAMPLE, self.record, final=True)
        self.events.append(missing)
        missing["evidence"] = self.events[2]["evidence"].copy()
        with self.assertRaisesRegex(ValueError, "distinct"):
            audit(EXAMPLE, self.record)
        missing["evidence"]["recount.txt"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "Evidence changed"):
            audit(EXAMPLE, self.record)
        self.record["cases"]["export-a"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "manifest"):
            audit(EXAMPLE, self.record)

    def test_downgrade_prior_work_and_cumulative_counts(self):
        self.record.update(tier="standard", children=32)
        at = self.events[1]["at"]
        extra = [dict(at=at, action="start", agent=f"worker-{i}", role=f"topic-{i}") for i in range(5)]
        self.events[2:2] = extra
        self.events.insert(7, dict(at=at, action="switch", tier="economy", reason="limit now four"))
        self.events.insert(8, dict(at=at, action="start", agent="new", role="data"))
        with self.assertRaisesRegex(ValueError, "slot"):
            audit(EXAMPLE, self.record)
        self.events.pop(8)
        current = audit(EXAMPLE, self.record)
        self.assertEqual(current["remaining_slots"], 0)
        self.assertEqual(current["active_including_lead"], 6)
        at = self.events[-1]["at"]
        for i in range(5):
            self.events.append(dict(at=at, action="finish", agent=f"worker-{i}", status="completed", result="ok"))
        for agent in ("new-1", "new-2", "worker-0"):
            self.events.append(dict(at=at, action="start", agent=agent, role="report"))
            self.events.append(dict(at=at, action="finish", agent=agent, status="completed", result="ok"))
        result = audit(EXAMPLE, self.record, final=True)
        self.assertEqual((result["unique_children"], result["assignments"], result["peak_including_lead"],
                          result["active_including_lead"]), (9, 10, 8, 1))
        self.assertEqual(result["current_ceiling"], 4)

    def test_failed_review_and_order(self):
        self.events[2]["status"] = "failed"
        with self.assertRaisesRegex(ValueError, "independent"):
            audit(EXAMPLE, self.record, final=True)
        self.events[1]["at"] = "2024-01-01T00:00:00Z"
        with self.assertRaisesRegex(ValueError, "chronological"):
            audit(EXAMPLE, self.record)

    def test_original_inputs_cannot_stand_in_for_reviews(self):
        for event, name in zip(self.events[2:], ["export-a", "export-b"]):
            manifest = json.loads((EXAMPLE / "registry" / (name + ".json")).read_text(encoding="utf8"))
            event["evidence"] = {f"cases/{name}/export.csv": manifest["files"]["export.csv"]}
        with self.assertRaisesRegex(ValueError, "distinct"):
            audit(EXAMPLE, self.record, final=True)

    def test_null_switch_and_wrong_role(self):
        for key in ("tier", "total", "children"):
            self.events.insert(0, dict(at=self.events[0]["at"], action="switch", reason="typo", **{key: None}))
            with self.assertRaisesRegex(ValueError, "null"):
                audit(EXAMPLE, self.record)
            self.events.pop(0)
        self.events[2]["role"] = "challenge"
        with self.assertRaisesRegex(ValueError, "role"):
            audit(EXAMPLE, self.record)
