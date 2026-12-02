"""Compare a confirmed instruction with matched raw and heuristic gateway runs."""

import argparse
import json
from pathlib import Path

from confirmed_experiment import START_MS, STOP_MS
from context_experiment import write_json
from live_experiment import read_events, validate


def compare(confirmed, baselines):
    rows = json.loads((confirmed / "summary.json").read_text(encoding="utf-8"))
    result = []
    for row in rows:
        if row["method"] != "structured":
            continue
        group = f"{row['topology']}-{row['seed']}"
        run = confirmed / f"{group}-structured"
        target = {(r["node"], r["seq"]) for r in read_events(run / "gateway.jsonl")
                  if r["event"] == "send" and r["kind"] == "raw" and r["node"] % 2 == 0
                  and START_MS <= r["start_ms"] < STOP_MS}
        if len(target) != row["lab_raw_records"]:
            raise ValueError(f"Unexpected inspection scope for {group}")
        for policy in ("raw", "jev-heuristic"):
            trial = baselines / group / f"01-{policy}"
            measured = validate(trial, policy)
            if row["trace_sha256"] != measured["trace_sha256"]:
                raise ValueError(f"Trace mismatch for {group}/{policy}")
            received = {(r["node"], r["seq"]) for r in read_events(trial / "receiver.jsonl")
                        if r["kind"] == "raw"}
            payload = measured["udp_payload_bytes"]
            result.append({
                "topology": row["topology"], "seed": row["seed"], "policy": policy,
                "target_records": len(target), "baseline_target_raw": len(target & received),
                "confirmed_target_raw": len(target), "baseline_udp_payload_bytes": payload,
                "confirmed_udp_payload_bytes": row["udp_payload_bytes"],
                "baseline_alerts_on_time": measured["alerts_on_time"],
                "baseline_max_alert_ms": measured["alert_source_to_receiver_max_ms"],
                "trace_sha256": measured["trace_sha256"],
            })
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirmed", type=Path, required=True)
    parser.add_argument("--baselines", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    write_json(args.out, compare(args.confirmed, args.baselines))
