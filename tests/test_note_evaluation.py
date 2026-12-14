import argparse
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from confirmed_experiment import compare_notes, run_eval, verify_matched_runs
from operator_context import Profile


class NoteEvaluationTests(unittest.IsolatedAsyncioTestCase):
    def test_matched_comparison_requires_same_inputs_and_complete_results(self):
        with tempfile.TemporaryDirectory() as directory:
            before, after = [Path(directory) / name for name in ("before", "after")]
            setup = {"model_sha256": "model", "notes_sha256": "fixture"}
            rows = [dict(method=method, id="case", prediction=None, expected=None, exact=True,
                         false_draft=False) for method in ("keyword", "unguarded", "assisted")]
            for folder in (before, after):
                folder.mkdir()
                (folder / "provenance.json").write_text(json.dumps(setup), encoding="utf-8")
            (before / "note-results.json").write_text(json.dumps(rows), encoding="utf-8")
            output = after / "note-results.json"
            rows[-1].update(prediction={"zone": "hall", "action": "raw", "duration_s": 2},
                            false_draft=True, exact=False)
            output.write_text(json.dumps(rows[::-1]), encoding="utf-8")
            diff = compare_notes(before, after)
            self.assertEqual(diff["after"]["assisted"]["false_drafts"], 1)
            self.assertEqual(len(diff["changed_predictions"]), 1)
            output.write_text(json.dumps(rows + rows[:1]), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicated"):
                compare_notes(before, after)
            output.write_text(json.dumps(rows), encoding="utf-8")
            setup["notes_sha256"] = "other"
            (after / "provenance.json").write_text(json.dumps(setup), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "same fixture"):
                compare_notes(before, after)

    def test_equal_byte_counts_can_hide_different_records(self):
        rows = [dict(topology="mesh", seed=17, method=method, trace_sha256="same",
                     lab_raw_records=2, hall_samples_summarized=0, udp_payload_bytes=2)
                for method in ("structured", "assisted")]
        first = [{"payload": "01"}, {"payload": "02"}]
        with patch("confirmed_experiment.read_events", side_effect=[first, first[::-1]]):
            verify_matched_runs(Path("."), rows)
        with patch("confirmed_experiment.read_events", side_effect=[first, [first[0], first[0]]]):
            with self.assertRaisesRegex(ValueError, "Different UDP payloads"):
                verify_matched_runs(Path("."), rows)

    async def test_note_only_reports_actual_calls_and_rejects_transport_errors(self):
        notes = [
            {"id": "request", "text": "Preserve the original lab values for six seconds.",
             "expected": {"zone": "lab", "action": "raw", "seconds": 6}},
            {"id": "status", "text": "The lab link recovered.",
             "expected": {"zone": "none", "action": "none", "seconds": 0}},
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture = root / "notes.json"
            fixture.write_text(json.dumps(notes), encoding="utf-8")
            for error in (None, "TimeoutError"):
                out = root / ("success" if not error else "failure")
                out.mkdir()
                args = argparse.Namespace(notes=fixture, manual=False, notes_only=True, out=out, model_port=1)
                ok = Profile("lab", "raw", 6), {"error": None}
                with (
                    patch("confirmed_experiment.slm_profile", side_effect=[ok, (None, {"error": error})]),
                    patch("operator_context.slm_profile", return_value=ok),
                    patch("builtins.print"),
                ):
                    if error:
                        with self.assertRaisesRegex(ValueError, "Incomplete note"):
                            await run_eval(args)
                    else:
                        await run_eval(args)
                summary = json.loads((out / "note-summary.json").read_text(encoding="utf-8"))
                self.assertEqual(summary["unguarded"]["errors"], int(bool(error)))
                self.assertEqual(summary["unguarded"]["model_calls"], 2)
                self.assertEqual(summary["assisted"]["model_calls"], 1)
                self.assertEqual(summary["assisted"]["correct_profiles"], 1)
                self.assertEqual(summary["keyword"]["model_calls"], 0)
                rows = json.loads((out / "note-results.json").read_text(encoding="utf-8"))
                result = next(r for r in rows if r["id"] == "status" and r["method"] == "unguarded")
                self.assertEqual(result["exact"], error is None)
