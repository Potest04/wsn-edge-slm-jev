"""Replay a captured paced run on a Linux gateway without running Cooja on the board."""

import argparse
import asyncio
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

from confirmed_experiment import METHODS, drive, verify
from context_experiment import write_json
from cooja import MARKER
from live_experiment import ROOT, model_server, read_events, stop, validate, log
from live_gateway import LiveGateway
from operator_control import DYNAMIC_POLICY, OperatorControl


def scenario(capture):
    observed = read_events(capture / "gateway.jsonl")
    cutoff = {row["start_ms"] + 2000: row["cutoff_us"] for row in observed if row["event"] == "window"}
    events = []
    for line in (capture / "events.log").read_text(encoding="utf-8").splitlines():
        match = MARKER.fullmatch(line)
        if match and match[3] in ("GEN", "RECV"):
            events.append((int(match[1]), f"MONO,{{source_ns}},{line}"))
    if not events:
        raise ValueError("Expected captured source and collector events")
    for boundary in range(80_000, 94_001, 2000):
        instant = cutoff.get(boundary, (boundary + 100) * 1000)
        events.append((instant, f"CLOSE,{boundary},{instant}"))
    for instant in range(78_000_000, 94_100_000, 100_000):
        events.append((instant, f"CLOCK,{instant}"))
    return sorted(events, key=lambda x: x[0])


async def pace(reader, events):
    host_start_ns = time.monotonic_ns()
    sim_start_us = events[0][0]
    for sim_us, message in events:
        deadline = host_start_ns + 1000 * (sim_us - sim_start_us)
        await asyncio.sleep(max(0, (deadline - time.monotonic_ns()) / 1e9))
        line = message.format(source_ns=time.monotonic_ns())
        reader.feed_data((line + "\n").encode())
    reader.feed_data(b"DONE\n")
    reader.feed_eof()


def model_cpu_seconds(process):
    if not process:
        return None
    fields = Path(f"/proc/{process.pid}/stat").read_text().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")


def clock_sample():
    before = time.monotonic_ns()
    epoch = time.time_ns()
    return epoch, (before + time.monotonic_ns()) // 2


async def run(args, process):
    commands = []
    events = scenario(args.capture)
    with tempfile.TemporaryDirectory(prefix="wsn-board-") as stage, (
        args.out / "gateway.jsonl"
    ).open("x", encoding="utf-8", buffering=1) as audit:
        receiver = await asyncio.create_subprocess_exec(
            sys.executable, str(ROOT / "live_gateway.py"), str(args.out / "receiver.jsonl"),
            stdout=asyncio.subprocess.PIPE,
        )
        try:
            port = int(await asyncio.wait_for(receiver.stdout.readline(), 8))
            operator = OperatorControl(lambda event, **fields: log(audit, event, **fields), args.model_port)
            path = Path(stage) / "operator" / "control.sock"
            async with await operator.serve(path):
                gateway = LiveGateway(DYNAMIC_POLICY, port, audit, operator=operator)
                reader = asyncio.StreamReader()
                before, cpu_before = model_cpu_seconds(process), time.process_time_ns()
                started, started_monotonic = clock_sample()
                print(f"measurement_start_ns={started}", flush=True)
                async with asyncio.TaskGroup() as tasks:
                    tasks.create_task(drive(path, args.method, commands))
                    tasks.create_task(pace(reader, events))
                    tasks.create_task(asyncio.wait_for(gateway.run(reader), 30))
                if await asyncio.wait_for(receiver.wait(), 5):
                    raise ValueError("The receiver failed")
                ended, ended_monotonic = clock_sample()
                print(f"measurement_end_ns={ended}", flush=True)
                cpu = (time.process_time_ns() - cpu_before) / 1e9
                model_cpu = model_cpu_seconds(process) - before if process else None
        finally:
            await stop(receiver)
    for name in ("trace.csv", "network.json"):
        shutil.copyfile(args.capture / name, args.out / name)
    result = {**validate(args.out, DYNAMIC_POLICY), **verify(args.out, args.method, commands)}
    write_json(args.out / "board-replay.json", {
        **result, "measurement_start_ns": started, "measurement_end_ns": ended,
        "measurement_monotonic_start_ns": started_monotonic,
        "measurement_monotonic_end_ns": ended_monotonic,
        "gateway_and_replay_cpu_s": round(cpu, 4), "model_cpu_s": round(model_cpu, 4) if process else None,
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--method", choices=METHODS, required=True)
    parser.add_argument("--model-port", type=int, default=8091)
    parser.add_argument("--model", type=Path, default=ROOT / ".cache/qwen.gguf")
    parser.add_argument("--server", type=Path, default=ROOT / ".cache/llama/llama-b12318/llama-server")
    args = parser.parse_args()
    args.policies = (DYNAMIC_POLICY,) if args.method == "assisted" else ()
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=False)
    with model_server(args) as process:
        asyncio.run(run(args, process))
