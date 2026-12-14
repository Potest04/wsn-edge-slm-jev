"""Local operator control for a running gateway. Drafting alone has no effect."""

import argparse
import asyncio
from collections import OrderedDict, defaultdict
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import time

from operator_context import Profile, checked_model_draft, local_draft, parse_profile


WINDOW_MS = 2000
ZONES = ("lab", "hall")
DRAFT_LIFETIME_US = 10_000_000
MAX_DRAFTS = 16
MAX_CONTROL_LINE = 4096
DYNAMIC_POLICY = "confirmed-context"


@dataclass(frozen=True)
class Revision:
    number: int
    start_ms: int
    profile: Profile | None


@dataclass(frozen=True)
class Draft:
    profile: Profile
    revision: int
    expires_us: int


class OperatorControl:
    def __init__(self, audit, model_port=None):
        self.audit = audit
        self.model_port = model_port
        self.clock_us = None
        self.finished = False
        self.revision = 0
        self.history = defaultdict(list)
        self.drafts = OrderedDict()
        self.draft_id = 0
        self.model_lock = asyncio.Lock()

    def advance(self, clock_us):
        self.clock_us = max(self.clock_us or 0, clock_us)

    def at(self, zone, window_start_ms):
        for revision in reversed(self.history[zone]):
            if revision.start_ms <= window_start_ms:
                profile = revision.profile
                if profile and window_start_ms < revision.start_ms + profile.duration_s * 1000:
                    return revision
                break
        return None

    def schedule(self, zone, profile, source):
        start = (self.clock_us // (WINDOW_MS * 1000) + 1) * WINDOW_MS
        self.revision += 1
        revision = Revision(self.revision, start, profile)
        self.history[zone].append(revision)
        end = start + profile.duration_s * 1000 if profile else None
        payload = asdict(profile) if profile else None
        self.audit("profile_revision", zone=zone, start_ms=start, end_ms=end, profile=payload,
                   source=source, revision=revision.number, observed_sim_us=self.clock_us)
        return {"status": "scheduled", "zone": zone, "start_ms": start, "end_ms": end,
                "revision": revision.number}

    async def dispatch(self, command):
        if not isinstance(command, dict):
            raise ValueError("Expected a JSON command object")
        op = command.get("op")
        if op == "status":
            return {"status": "finished" if self.finished else "running", "sim_us": self.clock_us,
                    "revision": self.revision}
        if self.finished or self.clock_us is None:
            raise ValueError("Gateway is outside its controllable simulation interval")
        if op == "draft":
            return await self.propose(command.get("text"), command.get("method"))
        if op == "set":
            profile = parse_profile(command.get("profile"))
            if profile is None:
                raise ValueError("Use cancel to end a profile")
            return self.schedule(profile.zone, profile, "structured")
        if op == "cancel":
            zone = command.get("zone")
            if zone not in ZONES:
                raise ValueError("Expected lab or hall")
            return self.schedule(zone, None, "cancel")
        if op not in ("approve", "reject"):
            raise ValueError("Unknown operator command")

        draft_id = command.get("draft_id")
        if type(draft_id) is not int or draft_id not in self.drafts:
            raise ValueError("Unknown or already resolved draft")
        if op == "reject":
            self.drafts.pop(draft_id)
            self.audit("draft_rejected", draft_id=draft_id, observed_sim_us=self.clock_us)
            return {"status": "rejected"}
        draft = self.drafts[draft_id]
        if draft.revision != self.revision or self.clock_us >= draft.expires_us:
            self.drafts.pop(draft_id)
            raise ValueError("Draft is stale or expired")
        profile = parse_profile(command["profile"]) if "profile" in command else draft.profile
        if profile is None:
            raise ValueError("Use reject for an empty draft")
        self.drafts.pop(draft_id)
        self.audit("draft_approved", draft_id=draft_id, corrected=profile != draft.profile,
                   observed_sim_us=self.clock_us)
        return self.schedule(profile.zone, profile, "approved_draft")

    async def propose(self, note, method):
        if not isinstance(note, str) or not note.strip() or len(note) > 400:
            raise ValueError("Expected an operator note of 1–400 characters")
        input_revision = self.revision
        started_us = self.clock_us
        if method not in ("keyword", "assisted") or (method == "assisted" and self.model_port is None):
            raise ValueError("Unavailable drafting method")
        started_ns = time.monotonic_ns()
        profile, source = local_draft(note)
        detail = {"source": source, "called_model": False}
        if method == "assisted" and source == "needs_model":
            if self.model_lock.locked():
                raise ValueError("Another assisted draft is running")
            async with self.model_lock:
                profile, detail = await asyncio.to_thread(checked_model_draft, note, self.model_port)
        detail["latency_ms"] = round((time.monotonic_ns() - started_ns) / 1e6, 3)
        if self.finished:
            raise ValueError("The simulation ended while drafting")
        if input_revision != self.revision or self.clock_us >= started_us + DRAFT_LIFETIME_US:
            raise ValueError("Context changed or the note expired while drafting")
        self.draft_id += 1
        draft_id = self.draft_id
        payload = asdict(profile) if profile else None
        self.audit("draft_result", draft_id=draft_id, method=method, profile=payload,
                   requested_sim_us=started_us, completed_sim_us=self.clock_us, **detail)
        if profile is None:
            return {"status": "declined", "detail": detail}
        self.drafts[draft_id] = Draft(profile, input_revision, started_us + DRAFT_LIFETIME_US)
        if len(self.drafts) > MAX_DRAFTS:
            self.drafts.popitem(last=False)
        return {"status": "draft", "draft_id": draft_id, "profile": payload, "detail": detail}

    async def serve(self, path):
        async def handler(reader, writer):
            try:
                line = await asyncio.wait_for(reader.readline(), 10)
                if not line.endswith(b"\n"):
                    raise ValueError("Expected one newline-terminated JSON command")
                response = await self.dispatch(json.loads(line))
            except (ValueError, KeyError, TypeError, TimeoutError) as error:
                response = {"status": "error", "error": str(error)}
            try:
                writer.write((json.dumps(response) + "\n").encode())
                await writer.drain()
            except ConnectionError:
                # The command's audited result still applies if the client disconnects.
                pass
            finally:
                writer.close()

        path.parent.mkdir(mode=0o700, exist_ok=False)
        return await asyncio.start_unix_server(handler, path=str(path), limit=MAX_CONTROL_LINE)


async def send_command(path, command):
    reader, writer = await asyncio.open_unix_connection(str(path))
    try:
        writer.write((json.dumps(command, ensure_ascii=False) + "\n").encode())
        await writer.drain()
        return json.loads(await asyncio.wait_for(reader.readline(), 12))
    finally:
        writer.close()
        await writer.wait_closed()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("socket", type=Path)
    parser.add_argument("command", type=json.loads)
    args = parser.parse_args()
    result = asyncio.run(send_command(args.socket, args.command))
    print(json.dumps(result, indent=2))
    raise SystemExit(result["status"] == "error")
