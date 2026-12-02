"""Integrate a synchronized external power log over the board replay interval."""

import argparse
import csv
import json
import math
from pathlib import Path


def integrate(samples, start_ns, end_ns):
    """Return joules using interpolation at the boundaries and the trapezoid rule."""
    if start_ns >= end_ns or len(samples) < 2:
        raise ValueError("Expected a positive interval and at least two samples")
    if samples[0][0] > start_ns or samples[-1][0] < end_ns:
        raise ValueError("Power log must cover the entire marked interval")
    joules = 0.0
    for (t1, p1), (t2, p2) in zip(samples, samples[1:]):
        if t2 <= t1 or not all(math.isfinite(p) and p >= 0 for p in (p1, p2)):
            raise ValueError("Power samples must have increasing timestamps and finite, nonnegative watts")
        left, right = max(t1, start_ns), min(t2, end_ns)
        if left < right:
            left_watts = p1 + (p2 - p1) * (left - t1) / (t2 - t1)
            right_watts = p1 + (p2 - p1) * (right - t1) / (t2 - t1)
            joules += (right - left) / 1e9 * (left_watts + right_watts) / 2
    return joules


def meter_interval(measurement, max_clock_shift_ms):
    if not math.isfinite(max_clock_shift_ms) or max_clock_shift_ms < 0:
        raise ValueError("Maximum clock shift must be finite and nonnegative")
    start, end = (measurement[name] for name in ("measurement_start_ns", "measurement_end_ns"))
    try:
        elapsed = measurement["measurement_monotonic_end_ns"] - measurement["measurement_monotonic_start_ns"]
    except KeyError as error:
        raise ValueError("Replay must record both epoch and monotonic clock markers") from error
    if end <= start or elapsed <= 0 or abs(end - start - elapsed) > max_clock_shift_ms * 1e6:
        raise ValueError("Epoch and elapsed clocks disagree during the measurement")
    return start, end


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("measurement", type=Path, help="board-replay.json with start/end epoch nanoseconds")
    parser.add_argument("power_csv", type=Path, help="Synchronized timestamp_ns,watts readings")
    parser.add_argument("--max-clock-shift-ms", type=float, default=10)
    args = parser.parse_args()
    measurement = json.loads(args.measurement.read_text(encoding="utf-8"))
    with args.power_csv.open(newline="", encoding="utf-8") as handle:
        samples = [(int(r["timestamp_ns"]), float(r["watts"])) for r in csv.DictReader(handle)]
    start, end = meter_interval(measurement, args.max_clock_shift_ms)
    joules = integrate(samples, start, end)
    print(json.dumps({"method": measurement["method"], "seconds": (end - start) / 1e9,
                      "joules": joules}, indent=2))
