import asyncio
import unittest
from unittest.mock import patch

from operator_context import explicit_scope
from operator_control import OperatorControl


NOTE = "Send raw lab readings for six seconds."


class OperatorControlTests(unittest.IsolatedAsyncioTestCase):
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
            task = asyncio.create_task(self.control.dispatch({"op": "draft", "method": "assisted", "text": NOTE}))
            await asyncio.wait_for(started.wait(), 1)
            await self.control.dispatch({"op": "cancel", "zone": "lab"})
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
