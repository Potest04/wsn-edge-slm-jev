import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from operator_context import explicit_scope
from operator_control import OperatorControl, send_command


NOTE = "Send raw lab readings for six seconds."


class OperatorControlTests(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(hasattr(asyncio, "start_unix_server"), "Operator socket requires Unix")
    async def test_socket_decline_does_not_replace_an_existing_draft(self):
        with tempfile.TemporaryDirectory() as stage:
            path = Path(stage) / "operator" / "control.sock"
            async with await self.control.serve(path):
                draft = await send_command(path, {"op": "draft", "method": "assisted", "text": NOTE})
                declined = await send_command(path, {"op": "draft", "method": "assisted",
                                                      "text": "Don’t send hall summaries for two seconds."})
                self.assertEqual(declined["status"], "declined")
                self.assertNotIn("draft_id", declined)
                self.assertEqual((await send_command(path, {"op": "status"}))["revision"], 0)
                self.assertIsNone(self.control.at("lab", 82_000))
                approve = {"op": "approve", "draft_id": draft["draft_id"]}
                self.assertEqual((await send_command(path, approve))["status"], "scheduled")
                self.assertEqual((await send_command(path, approve))["status"], "error")
                self.assertEqual(self.control.at("lab", 82_000).profile.action, "raw")
                self.assertIsNone(self.control.at("hall", 82_000))

    async def test_development_requests_preserve_exact_profiles_until_approval(self):
        fixture = Path(__file__).with_name("operator-development.json")
        for case in json.loads(fixture.read_text(encoding="utf-8")):
            expected = case["expected"]
            if expected["action"] == "none":
                continue
            for method in ("assisted", "keyword"):
                with self.subTest(case=case["id"], method=method):
                    answer = await self.control.dispatch(
                        {"op": "draft", "method": method, "text": case["text"]})
                    self.assertEqual(answer["profile"], {"zone": expected["zone"],
                                                         "action": expected["action"],
                                                         "duration_s": expected["seconds"]})
                    self.assertIsNone(self.control.at(expected["zone"], 82_000))
        self.assertEqual(self.control.revision, 0)

    async def test_declined_notes_cannot_create_a_draft_or_change_policy(self):
        fixture = Path(__file__).with_name("operator-development.json")
        with patch("operator_context.slm_profile") as model:
            for case in json.loads(fixture.read_text(encoding="utf-8")):
                if case["expected"]["action"] != "none":
                    continue
                for method in ("assisted", "keyword"):
                    with self.subTest(case=case["id"], method=method):
                        result = await self.control.dispatch(
                            {"op": "draft", "method": method, "text": case["text"]})
                        self.assertEqual(result["status"], "declined")
                        self.assertNotIn("draft_id", result)
            model.assert_not_called()
        self.assertFalse(self.control.drafts)
        self.assertEqual(self.control.revision, 0)

    async def asyncSetUp(self):
        self.audit = []
        self.control = OperatorControl(lambda event, **fields: self.audit.append((event, fields)), 8091)
        self.control.advance(81_100_000)

    async def draft(self):
        return await self.control.dispatch({"op": "draft", "method": "keyword", "text": NOTE})

    async def test_confirmation_schedules_future_windows_and_cancellation_does_not_restore_history(self):
        draft = await self.draft()
        self.assertIsNone(self.control.at("lab", 82_000))
        confirm = {"op": "approve", "draft_id": draft["draft_id"],
                   "profile": {"zone": "lab", "action": "raw", "seconds": 2}}
        await self.control.dispatch(confirm)
        self.assertIsNone(self.control.at("lab", 80_000))
        self.assertEqual(self.control.at("lab", 82_000).profile.duration_s, 2)
        self.assertIsNone(self.control.at("hall", 82_000))
        self.assertIsNone(self.control.at("lab", 84_000))
        with self.assertRaisesRegex(ValueError, "already resolved"):
            await self.control.dispatch(confirm)
        self.control.advance(82_800_000)
        await self.control.dispatch({"op": "set", "profile":
                                     {"zone": "lab", "action": "raw", "seconds": 6}})
        self.control.advance(84_100_000)
        await self.control.dispatch({"op": "cancel", "zone": "lab"})
        self.assertEqual(self.control.at("lab", 84_000).number, 2)
        self.assertIsNone(self.control.at("lab", 86_000))
        self.assertIsNone(self.control.at("lab", 88_000))

    async def test_reject_stale_expired_and_ended_commands(self):
        rejected = await self.draft()
        await self.control.dispatch({"op": "reject", "draft_id": rejected["draft_id"]})
        with self.assertRaisesRegex(ValueError, "already resolved"):
            await self.control.dispatch({"op": "approve", "draft_id": rejected["draft_id"]})
        stale = await self.draft()
        await self.control.dispatch({"op": "cancel", "zone": "hall"})
        with self.assertRaisesRegex(ValueError, "stale"):
            await self.control.dispatch({"op": "approve", "draft_id": stale["draft_id"]})
        expired = await self.draft()
        self.control.advance(92_000_000)
        with self.assertRaisesRegex(ValueError, "expired"):
            await self.control.dispatch({"op": "approve", "draft_id": expired["draft_id"]})
        self.control.finished = True
        with self.assertRaisesRegex(ValueError, "outside"):
            await self.draft()

    async def test_revision_invalidates_a_model_result_that_was_still_running(self):
        started = asyncio.Event()
        completed = asyncio.Event()

        async def delayed(*args):
            started.set()
            await completed.wait()
            return None, {"source": "model"}

        with patch("operator_control.asyncio.to_thread", side_effect=delayed):
            command = {"op": "draft", "method": "assisted",
                       "text": "Preserve original hall values at native resolution for four seconds."}
            task = asyncio.create_task(self.control.dispatch(command))
            await asyncio.wait_for(started.wait(), 1)
            with self.assertRaisesRegex(ValueError, "Another assisted"):
                await self.control.dispatch(command)
            refusal = await self.control.dispatch({**command, "text": "Maybe send a lab summary for two seconds."})
            self.assertEqual(refusal["status"], "declined")
            draft = await self.control.dispatch({**command, "text": NOTE})
            self.assertEqual(draft["status"], "draft")
            self.assertFalse(draft["detail"]["called_model"])
            self.assertEqual(self.control.revision, 0)
            await self.control.dispatch({"op": "approve", "draft_id": draft["draft_id"]})
            completed.set()
            with self.assertRaisesRegex(ValueError, "changed"):
                await task
        self.assertFalse(self.control.drafts)

    def test_scope_abstains_when_time_or_zone_is_unsupported(self):
        self.assertEqual(explicit_scope(NOTE), ("lab", 6))
        for invalid in ("Send records for six seconds.", "Keep lab raw data for 60 seconds.",
                        "Lab summary for 0.6 seconds.", "Lab summary for -6 seconds.",
                        "Lab summary for six minutes.", "Lab and hall summaries for six seconds.",
                        "Raw lab data for two seconds then summaries for four seconds."):
            with self.subTest(invalid=invalid):
                self.assertIsNone(explicit_scope(invalid))
