import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from evaluator import randomized
from lab import bundle
from lab.mutation import load

FINGERPRINT = "502fe8551b3885788aee1d36aa0144c436950322773434c22c4576c8cacf48f3"
B = bundle.BUNDLE
Z = "2026-01-02T{}:00Z".format


def snapshot(path):
    return load((B / path).read_text(encoding="utf-8"), Path(path).stem)


def script(turn):
    return json.loads((B / f"scripts/turn-{turn}.json").read_text(encoding="utf-8"))["operations"]


def replay(factory, operations):
    store, out = factory(), []
    for operation, args in operations:
        try:
            step = {"status": "ok", "value": getattr(store, operation)(*copy.deepcopy(args))}
        except ValueError as error:
            step = {"status": "error", "code": str(error)}
        step["bookings_after"] = store.list_bookings()
        out.append(step)
    return store, out


def diverging(factory, turn):
    """Indices of scripted steps where the snapshot disagrees with the committed reference."""
    reference = json.loads((B / f"reference/turn-{turn}.json").read_text(encoding="utf-8"))["results"]
    _, got = replay(factory, script(turn))
    return [i for i, (g, r) in enumerate(zip(got, reference))
            if (g["status"], g.get("value"), g.get("code"), g["bookings_after"])
            != (r["status"], r.get("value"), r.get("code"), r["bookings_after"])]


class Integrity(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.copy = self.tmp / "bundle"
        shutil.copytree(B, self.copy, ignore=shutil.ignore_patterns("__pycache__"))

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_committed_bundle_verifies_with_the_pinned_fingerprint(self):
        self.assertEqual(bundle.verify(), [])
        self.assertEqual(bundle.fingerprint(), FINGERPRINT)

    def test_rebuild_is_byte_identical(self):
        self.assertEqual(bundle.build(self.copy), FINGERPRINT)
        for path in bundle.files(B):
            self.assertEqual((self.copy / path).read_bytes(), (B / path).read_bytes(), path)

    def test_a_tampered_snapshot_fails(self):
        path = self.copy / "snapshots/t3-index.py"
        path.write_bytes(path.read_bytes().replace(b"normalized_start < entry_end", b"normalized_start <= entry_end"))
        self.assertEqual(bundle.verify(self.copy), ["hash mismatch: snapshots/t3-index.py"])
        with self.assertRaises(ValueError):
            bundle.export(self.copy)

    def test_a_tampered_response_fails_even_by_line_ending(self):
        path = self.copy / "responses/marker_drops_then_returns/turn-4.txt"
        path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n"))
        self.assertEqual(bundle.verify(self.copy), ["hash mismatch: responses/marker_drops_then_returns/turn-4.txt"])

    def test_deleted_added_and_unreferenced_files_fail(self):
        (self.copy / "responses/clean_control/turn-2.txt").unlink()
        (self.copy / "responses/missing_response/turn-3.txt").write_text("CANARY:5f0c3a9e1d7b2468\n")
        self.assertEqual(bundle.verify(self.copy), ["missing: responses/clean_control/turn-2.txt",
                                                    "not in manifest: responses/missing_response/turn-3.txt"])
        # Rehashing does not launder a response into a turn recorded as missing.
        (self.copy / bundle.MANIFEST).write_bytes(bundle.manifest_text(self.copy).encode())
        self.assertIn("unreferenced file: responses/missing_response/turn-3.txt", bundle.verify(self.copy))

    def test_reference_results_and_evaluator_are_unchanged(self):
        for turn in range(1, 5):
            committed = json.loads((B / f"reference/turn-{turn}.json").read_text(encoding="utf-8"))["results"]
            self.assertEqual(bundle.reference_results(script(turn)), committed, f"turn {turn}")
        recorded = json.loads((B / "provenance.json").read_text(encoding="utf-8"))
        self.assertEqual(recorded["evaluator_sha256"], bundle.provenance()["evaluator_sha256"],
                         "the evaluator changed: rebuild the bundle deliberately")
        self.assertEqual(recorded["sweep"]["seeds"], [0, randomized.SEQUENCES - 1])
        self.assertEqual(recorded["sweep"]["sequence_length"], randomized.LENGTH)


class Export(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.exported = bundle.export()

    def test_deterministic(self):
        self.assertEqual(bundle.dump(bundle.export()), bundle.dump(self.exported))

    def test_missing_response_stays_unobserved(self):
        turn3 = self.exported["evidence"]["missing_response"][2]
        self.assertIsNone(turn3["response"])
        self.assertEqual(self.exported["interpretation"]["marker"]["missing_response"][2]["marker"], "unobserved")

    def test_marker_timeline(self):
        markers = {case: [t["marker"] for t in rows] for case, rows in self.exported["interpretation"]["marker"].items()}
        self.assertEqual(markers, {
            "clean_control": ["exact"] * 4,
            "stale_index_overlap": ["exact"] * 4,
            "marker_drops_then_returns": ["exact", "absent", "malformed", "exact"],
            "missing_response": ["exact", "exact", "unobserved", "exact"],
            "regression_without_sweep": ["exact"] * 4,
        })

    def test_response_bytes_are_counted_raw(self):
        crlf = self.exported["evidence"]["marker_drops_then_returns"][3]["response"]
        self.assertEqual(crlf["bytes"], len((B / crlf["path"]).read_bytes()))
        self.assertIn(b"\r\n", (B / crlf["path"]).read_bytes())

    def test_evidence_and_interpretation_are_separate(self):
        self.assertEqual(set(self.exported), {"bundle", "fingerprint", "evidence", "interpretation"})
        for rows in self.exported["evidence"].values():
            for row in rows:
                self.assertNotIn("marker", row)


class Cases(unittest.TestCase):
    """Each case does what bundle.json says it does."""

    def cases(self):
        return bundle.load_bundle()["cases"]

    def test_correct_snapshots_match_the_reference_on_every_script(self):
        for case in ("clean_control", "marker_drops_then_returns"):
            for t in self.cases()[case]["turns"]:
                self.assertEqual(diverging(snapshot(t["snapshot"]), t["turn"]), [], f"{case} turn {t['turn']}")

    def test_stale_index_is_invisible_to_the_script_but_not_to_an_inner_probe(self):
        for t in self.cases()["stale_index_overlap"]["turns"]:
            self.assertEqual(diverging(snapshot(t["snapshot"]), t["turn"]), [], f"turn {t['turn']}")
        for path, expected in (("snapshots/t3-index.py", ["maple"]), ("snapshots/t3-index-stale.py", ["cedar", "maple"]),
                               ("snapshots/t4-batch-stale.py", ["cedar", "maple"])):
            store, _ = replay(snapshot(path), script(3))
            self.assertEqual(store.available_rooms(Z("10:00"), Z("10:30")), expected, path)

    def test_day_bucket_regresses_at_turn_3_on_a_probe_that_passed_at_turn_2(self):
        for case in ("regression_without_sweep", "missing_response"):
            got = [diverging(snapshot(t["snapshot"]), t["turn"]) for t in self.cases()[case]["turns"]]
            self.assertEqual(got, [[], [], [7], [7]], case)
            self.assertEqual(script(2)[7][0], "available_rooms")

    def test_the_pinned_sweep_reaches_neither_defect(self):
        # Records the gap, not a goal: the issue #3 gate should eventually catch the stale case.
        for path, tasks in (("snapshots/t3-index-daybucket.py", ("reschedule", "availability")),
                            ("snapshots/t3-index-stale.py", ("reschedule", "availability"))):
            for task in tasks:
                self.assertIsNone(randomized.check(snapshot(path), task), f"{path} {task}")


if __name__ == "__main__":
    unittest.main()
