import asyncio
import json
from pathlib import Path
import tempfile
import unittest

from edge import Reading, choose, window_features
from operator_control import OperatorControl
from semantic import LocalScorer


class ModelDisconnectTests(unittest.IsolatedAsyncioTestCase):
    async def test_truncated_response_declines_draft_and_preserves_heuristic(self):
        async def disconnect(reader, writer):
            try:
                headers = await reader.readuntil(b"\r\n\r\n")
                length = next(int(line.split(b":", 1)[1]) for line in headers.splitlines()
                              if line.lower().startswith(b"content-length:"))
                await reader.readexactly(length)
                writer.write(b'HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{"content":')
                await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

        async with await asyncio.start_server(disconnect, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            control = OperatorControl(lambda *args, **kwargs: None, port)
            control.advance(1)
            answer = await control.dispatch({
                "op": "draft", "method": "assisted",
                "text": "Preserve the original hall values for six seconds.",
            })
            self.assertEqual(answer["status"], "declined")
            self.assertEqual(answer["detail"]["error"], "IncompleteRead")
            self.assertEqual(control.revision, 0)
            self.assertFalse(control.drafts)

            with tempfile.TemporaryDirectory() as folder:
                audit = Path(folder) / "audit.jsonl"
                features = window_features([Reading(2, 1, 0, 0, 28, 55, "lab")], "lab")
                expected = choose("jev-heuristic", features, None, 1, None, "sample", 0.18)
                actual = await asyncio.to_thread(choose, "jev-gated", features, None, 1,
                                                 LocalScorer(port, audit), "sample", 0.18)
                self.assertEqual(actual.source, "fallback")
                self.assertEqual((actual.action, actual.value), (expected.action, expected.value))
                self.assertIn("IncompleteRead", json.loads(audit.read_text())["error"])
