"""Verify operator draft approval, correction, and cancellation in paced Cooja runs."""

import argparse
import asyncio
from collections import Counter
from dataclasses import asdict
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

from benchmark import digest
from context_experiment import write_json
from cooja import TOPOLOGIES
from edge import ZONE_ID, choose, load_trace, window_features
from live_experiment import ROOT, model_server, read_events, run_trial, validate
from operator_context import assisted_profile, keyword_profile, parse_profile, slm_profile
from operator_control import DYNAMIC_POLICY, WINDOW_MS, send_command


METHODS = ("structured", "keyword", "assisted")
START_MS = 82_000
HALL_MS = 84_000
STOP_MS = 86_000


def profile(action, seconds, zone="lab"):
    return {"zone": zone, "action": action, "seconds": seconds}


async def drive(path, method, results):
    async def command(op, expected, **fields):
        started = time.monotonic_ns()
        answer = await send_command(path, {"op": op, **fields})
        if op != "status":
            results.append({"op": op, "wall_ms": round((time.monotonic_ns() - started) / 1e6, 3),
                            **fields, **answer})
        if answer["status"] != expected:
            raise ValueError(f"{op}: expected {expected}, received {answer}")
        return answer

    async def until(target_us):
        async with asyncio.timeout(22):
            while True:
                status = await command("status", "running")
                if status["sim_us"] is not None and status["sim_us"] >= target_us:
                    return
                await asyncio.sleep(0.025)

    await until(78_800_000)
    declined = await command("draft", "draft", method="keyword",
                             text="Keep raw readings from the hall for four seconds.")
    await command("reject", "rejected", draft_id=declined["draft_id"])
    stale = await command("draft", "draft", method="keyword",
                          text="Send a lab summary for two seconds.")
    draft = None
    if method == "assisted":
        draft = await command("draft", "draft", method=method, text=(
            "The audit requires the original values from the lab at their native resolution for eight seconds."
        ))
        if not draft["detail"]["called_model"]:
            raise ValueError("The live assisted draft needs a real model request")
    elif method == "keyword":
        draft = await command("draft", "draft", method=method,
                              text="Keep the individual lab readings for six seconds.")

    await until(81_100_000)
    if method == "structured":
        answer = await command("set", "scheduled", profile=profile("raw", 6))
    else:
        edit = {"profile": profile("raw", 6)} if method == "assisted" else {}
        answer = await command("approve", "scheduled", draft_id=draft["draft_id"], **edit)
        await command("approve", "error", draft_id=draft["draft_id"])
    await command("approve", "error", draft_id=stale["draft_id"])
    if answer["start_ms"] != START_MS:
        raise ValueError("Lab instruction missed the intended simulation window")
    await until(83_100_000)
    answer = await command("set", "scheduled", profile=profile("summary", 2, "hall"))
    if answer["start_ms"] != HALL_MS or answer["end_ms"] != STOP_MS:
        raise ValueError("Hall instruction missed its scheduled window")
    await until(85_100_000)
    answer = await command("cancel", "scheduled", zone="lab")
    if answer["start_ms"] != STOP_MS:
        raise ValueError("Cancellation missed its scheduled window")


def verify(trial, method, commands):
    trace = load_trace(trial / "trace.csv")
    gateway = read_events(trial / "gateway.jsonl")
    receiver = read_events(trial / "receiver.jsonl")
    decisions = {(r["start_ms"], r["zone"]): r for r in gateway if r["event"] == "decision"}
    if len(decisions) != sum(r["event"] == "decision" for r in gateway):
        raise ValueError("Repeated window decision")
    windows = {(r["start_ms"], r["zone"]): r for r in gateway if r["event"] == "window"}
    if set(windows) != set(decisions):
        raise ValueError("Missing or orphan decision")
    revisions = [r for r in gateway if r["event"] == "profile_revision"]
    expected_revisions = [("lab", START_MS, 88_000, "raw", 6,
                           "structured" if method == "structured" else "approved_draft"),
                          ("hall", HALL_MS, STOP_MS, "summary", 2, "structured"),
                          ("lab", STOP_MS, None, None, None, "cancel")]
    actual = [(r["zone"], r["start_ms"], r["end_ms"],
               r["profile"]["action"] if r["profile"] else None,
               r["profile"]["duration_s"] if r["profile"] else None, r["source"]) for r in revisions]
    if actual != expected_revisions:
        raise ValueError(f"Unexpected operator revisions: {actual}")
    if sum(r["event"] == "draft_approved" for r in gateway) != (method != "structured"):
        raise ValueError("Unexpected approval count")
    if method == "assisted" and not any(
            r["event"] == "draft_approved" and r["corrected"] for r in gateway):
        raise ValueError("The live model draft was never corrected")
    before_first_change = [r for r in gateway if r["event"] == "ingress" and r["collector_us"] <
                           revisions[0]["observed_sim_us"]]
    after_last_change = [r for r in gateway if r["event"] == "ingress" and r["collector_us"] >
                         revisions[-1]["observed_sim_us"]]
    if not before_first_change or not after_last_change:
        raise ValueError("Operator actions were not interleaved with live telemetry")
    raw_keys = {(r["node"], r["seq"]) for r in receiver if r["kind"] == "raw"}
    raw_in_scope, hall_summarized = set(), 0
    expected_raw = {r.key for r in trace if r.hard_alert}
    for (start, zone), row in decisions.items():
        window = windows[start, zone]
        samples = [r for r in trace if r.arrival_s is not None and r.zone == zone
                   and start <= round(r.sample_s * 1000, 3) < start + WINDOW_MS
                   and round(r.arrival_s * 1e6) <= window["cutoff_us"]]
        ordinary = {r.key for r in samples if not r.hard_alert}
        if zone == "lab" and START_MS <= start < STOP_MS:
            action, source = "forward", "revision-1"
            raw_in_scope.update(ordinary)
        elif zone == "hall" and start == HALL_MS:
            action, source = "summary", "revision-2"
            actual_summary = [r["count"] for r in receiver if r["kind"] == "summary"
                              and r["zone_id"] == ZONE_ID[zone] and r["start_us"] == start * 1000]
            if actual_summary != [len(ordinary)]:
                raise ValueError("The hall summary did not reach the receiver")
            hall_summarized += len(ordinary)
        else:
            fallback = choose("jev-heuristic", window_features(samples, zone), None, len(ordinary),
                              None, f"validation/{start}/{zone}", 0.18)
            action, source = fallback.action, fallback.source
        if (row["action"], row["source"]) != (action, source):
            raise ValueError(f"Wrong policy at {start}/{zone}. Expected {source} {action}, got {row}")
        if action == "forward":
            expected_raw.update(ordinary)
    if not raw_in_scope or not hall_summarized or raw_keys != expected_raw:
        raise ValueError("Receiver's raw records differ from the event-time policy")
    return {
        "method": method, "lab_raw_records": len(raw_in_scope), "hall_samples_summarized": hall_summarized,
        "unintended_raw_records": len(raw_keys - expected_raw), "validated_windows": len(windows),
        "ingress_before_first_change": len(before_first_change),
        "ingress_after_last_change": len(after_last_change),
        "operator_commands": commands,
    }


def evaluate_notes(path, model_port):
    rows = []
    for item in json.loads(path.read_text(encoding="utf-8")):
        expected = parse_profile(item["expected"])
        unguarded, model_audit = slm_profile(item["text"], model_port)
        assisted, assisted_audit = assisted_profile(item["text"], model_port)
        for method, result, detail in (
            ("keyword", keyword_profile(item["text"]), {}),
            ("unguarded", unguarded, model_audit),
            ("assisted", assisted, assisted_audit),
        ):
            rows.append({"id": item["id"], "method": method, "expected": asdict(expected) if expected else None,
                         "prediction": asdict(result) if result else None,
                         "exact": result == expected and detail.get("error") is None,
                         "false_draft": expected is None and result is not None, **detail})
    return rows


def verify_matched_runs(root, compared):
    """Compare exact delivered records, allowing for UDP reordering."""
    if len({r["trace_sha256"] for r in compared}) != 1:
        raise ValueError("Live methods must receive the same simulated trace")
    if len({(r["lab_raw_records"], r["hall_samples_summarized"], r["udp_payload_bytes"])
            for r in compared}) != 1:
        raise ValueError("Equivalent operator instructions produced different network results")
    reference = None
    for row in compared:
        folder = root / f"{row['topology']}-{row['seed']}-{row['method']}"
        packets = Counter(r["payload"] for r in read_events(folder / "receiver.jsonl"))
        if reference is not None and packets != reference:
            raise ValueError(f"Different UDP payloads for equivalent instructions in {folder.name}")
        reference = packets


def note_summary(rows):
    summary = {}
    for method in ("keyword", "unguarded", "assisted"):
        group = [r for r in rows if r["method"] == method]
        actionable = [r for r in group if r["expected"] is not None]
        summary[method] = {
            "actionable": len(actionable),
            "correct_profiles": sum(r["exact"] for r in actionable),
            "non_actionable": len(group) - len(actionable),
            "false_drafts": sum(r["false_draft"] for r in group),
            "model_calls": sum(r.get("called_model", method == "unguarded") for r in group),
            "errors": sum(r.get("error") is not None for r in group),
        }
    return summary


def compare_notes(baseline, candidate):
    """Compare complete note runs, matching by method and fixture ID regardless of order."""
    def load_run(folder):
        setup = json.loads((folder / "provenance.json").read_text(encoding="utf-8"))
        rows = json.loads((folder / "note-results.json").read_text(encoding="utf-8"))
        index = {(r["method"], r["id"]): r for r in rows}
        ids = {r["id"] for r in rows}
        expected = {(method, key) for method in ("keyword", "unguarded", "assisted") for key in ids}
        if not rows or len(index) != len(rows) or index.keys() != expected:
            raise ValueError(f"Incomplete or duplicated note results in {folder}")
        if any(r.get("error") for r in rows):
            raise ValueError(f"Model errors in {folder}")
        return (setup["notes_sha256"], setup["model_sha256"]), index

    before_inputs, before = load_run(baseline)
    after_inputs, after = load_run(candidate)
    if before_inputs != after_inputs or before.keys() != after.keys():
        raise ValueError("Both runs must use the same fixture, model and note IDs")
    changes = []
    for key, old in before.items():
        new = after[key]
        if old["expected"] != new["expected"]:
            raise ValueError(f"Different expected profile for {key}")
        if old["prediction"] != new["prediction"]:
            changes.append({"id": new["id"], "method": new["method"], "expected": new["expected"],
                            "before": old["prediction"], "after": new["prediction"]})
    return {"before": note_summary(before.values()), "after": note_summary(after.values()),
            "changed_predictions": changes}


async def run_eval(args):
    if args.notes and not args.manual:
        rows = evaluate_notes(args.notes, args.model_port)
        write_json(args.out / "note-results.json", rows)
        summary = note_summary(rows)
        write_json(args.out / "note-summary.json", summary)
        if not rows or any(row["errors"] for row in summary.values()):
            raise ValueError("Incomplete note evaluation. Inspect note-results.json")
        if args.notes_only:
            print(json.dumps(summary, indent=2))
            return
    runs = []
    for topology in args.topologies:
        for seed in args.seeds:
            compared = []
            for method in args.methods:
                folder = args.out / f"{topology}-{seed}-{method}"
                reusable = args.reuse_from / folder.name if args.reuse_from else None
                if reusable and (reusable / "verification.json").is_file():
                    recorded = json.loads((reusable / "verification.json").read_text(encoding="utf-8"))
                    measured = validate(reusable, DYNAMIC_POLICY)
                    checked = verify(reusable, method, recorded["operator_commands"])
                    if recorded != {"topology": topology, **measured, **checked}:
                        raise ValueError(f"Previous run evidence failed verification: {reusable}")
                    shutil.copytree(reusable, folder)
                    compared.append(recorded)
                    print(f"{topology} seed {seed}: revalidated {method}", flush=True)
                    continue
                commands = []

                async def controls(path):
                    await drive(path, method, commands)

                print(f"{topology} seed {seed}: {method}", flush=True)
                metrics = await run_trial(
                    folder, args.contiki, seed, DYNAMIC_POLICY, None, args.java_home, topology=topology,
                    operator_model_port=args.model_port, operator_driver=None if args.manual else controls,
                )
                if args.manual:
                    return
                result = {"topology": topology, **metrics, **verify(folder, method, commands)}
                write_json(folder / "verification.json", result)
                compared.append(result)
                print(f"{method}: {result['lab_raw_records']} lab records, {result['alerts_on_time']} alerts on time",
                      flush=True)
            verify_matched_runs(args.out, compared)
            runs.extend(compared)
    write_json(args.out / "summary.json", runs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--contiki", type=Path, default=Path(os.getenv("CONTIKI", Path.home() / "contiki-ng")))
    parser.add_argument("--java-home", type=Path, default=Path(os.getenv("JAVA_HOME",
                                                                    "/usr/lib/jvm/java-25-openjdk-amd64")))
    parser.add_argument("--model-port", type=int, default=8091)
    parser.add_argument("--model", type=Path, default=ROOT / ".cache/qwen.gguf")
    parser.add_argument("--server", type=Path, default=ROOT / ".cache/llama/llama-b12318/llama-server")
    parser.add_argument("--methods", nargs="+", choices=METHODS, default=METHODS)
    parser.add_argument("--topologies", nargs="+", choices=TOPOLOGIES, default=("mesh", "bottleneck"))
    parser.add_argument("--seeds", nargs="+", type=int, default=(17,))
    parser.add_argument("--notes", type=Path)
    parser.add_argument("--notes-only", action="store_true", help="Evaluate --notes without starting Cooja")
    parser.add_argument("--compare-notes", type=Path, help="Compare the new --notes run with a prior directory")
    parser.add_argument("--reuse-from", type=Path, help="Reuse complete, revalidated trials from a prior attempt")
    parser.add_argument("--manual", action="store_true", help="Expose the command socket for a single live run")
    args = parser.parse_args()
    if args.compare_notes and (not args.notes or args.manual):
        parser.error("--compare-notes requires --notes and cannot use --manual")
    if args.notes_only and (not args.notes or args.manual or args.reuse_from):
        parser.error("--notes-only requires --notes and cannot use --manual or --reuse-from")
    if any(len(set(xs)) != len(xs) for xs in (args.methods, args.topologies, args.seeds)):
        parser.error("Use each method, topology, or seed once")
    if args.reuse_from and args.manual:
        parser.error("Manual mode requires a new live run")
    uses_model = bool(args.notes or args.manual or "assisted" in args.methods)
    args.policies = (DYNAMIC_POLICY,) if uses_model else ()
    args.contiki, args.out = args.contiki.resolve(), args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=False)
    hashes = {"model_sha256": digest(args.model)} if uses_model else {}
    if args.notes:
        hashes["notes_sha256"] = digest(args.notes)
    provenance = {**hashes, "parser_sha256": digest(ROOT / "operator_context.py")}
    if not args.notes_only:
        provenance["operator_sha256"] = digest(ROOT / "operator_control.py")
        for name, path in (("contiki", args.contiki), ("cooja", args.contiki / "tools/cooja")):
            provenance[name] = subprocess.check_output(["git", "-C", path, "rev-parse", "HEAD"],
                                                       text=True).strip()
        provenance.update(methods=list(args.methods), topologies=list(args.topologies), seeds=list(args.seeds))
    if args.reuse_from:
        prior = json.loads((args.reuse_from / "provenance.json").read_text(encoding="utf-8"))
        if prior != provenance:
            parser.error("Reuse requires the same versions, inputs, and run matrix")
    write_json(args.out / "provenance.json", provenance)
    with model_server(args):
        asyncio.run(run_eval(args))
    if args.compare_notes:
        write_json(args.out / "note-comparison.json", compare_notes(args.compare_notes, args.out))


if __name__ == "__main__":
    main()
