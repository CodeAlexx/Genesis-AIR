#!/usr/bin/env python3
"""Whole-run cadence for a profile-playback TSV (raw rows from tests/playback_timing.py).

Thresholds are the existing Genesis ones (window_timing.py / playback_timing.py): a picture
more than two frames behind the heard frame is late; a shown-frame jump > 1 skips positions;
no early pictures; prepared <= 2. Adds per-minute rows so a slowdown over time (R25: falling
after ~3 minutes) is visible, and optional RSS samples (from rss_sampler output) for memory
growth. Dev/oracle tool: run through ~/h3-air/bin/capped.sh.
"""
import argparse
import csv
import json
import math
import statistics


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("tsv")
    parser.add_argument("--fps", type=float, required=True)
    parser.add_argument("--rss")
    parser.add_argument("--report")
    parser.add_argument("--warmup", type=float, default=1.0)
    args = parser.parse_args()
    rows = []
    with open(args.tsv, encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            rows.append({k: int(v) for k, v in row.items()})
    t0 = rows[0]["wall_ns"]
    steady = [r for r in rows if r["samples"] >= args.warmup * 48000]
    changed = []
    previous = None
    for r in steady:
        if r["shown_frame"] != previous:
            changed.append(r)
            previous = r["shown_frame"]
    jumps = [b["shown_frame"] - a["shown_frame"] for a, b in zip(changed, changed[1:])]
    skipped = sum(max(0, j - 1) for j in jumps)
    backward = sum(1 for j in jumps if j < 0)
    late = [r for r in changed if r["heard_frame"] - r["shown_frame"] > 2]
    early = [r for r in steady if r["shown_frame"] > r["heard_frame"]]
    gaps = [(b["wall_ns"] - a["wall_ns"]) / 1e6 for a, b in zip(changed, changed[1:])]
    minutes = {}
    for a, b, j in zip(changed, changed[1:], jumps):
        m = int((b["wall_ns"] - t0) / 60e9)
        slot = minutes.setdefault(m, dict(pictures=0, skipped=0, late=0, max_gap_ms=0.0))
        slot["pictures"] += 1
        slot["skipped"] += max(0, j - 1)
        slot["late"] += int(b["heard_frame"] - b["shown_frame"] > 2)
        slot["max_gap_ms"] = max(slot["max_gap_ms"], (b["wall_ns"] - a["wall_ns"]) / 1e6)
    lag = [(r["samples"] / 48000 - r["shown_frame"] / args.fps) * 1000 for r in steady]
    span = (changed[-1]["wall_ns"] - changed[0]["wall_ns"]) / 1e9 if len(changed) > 1 else 0.0
    result = dict(scope="profile-playback: production preview/audio tasks + retained painter, headless, null audio clock (Linux); native presenter excluded",
                  tsv=args.tsv, rows=len(rows), steady_rows=len(steady), seconds=span,
                  changed_pictures=len(changed), pictures_per_second=(len(changed) - 1) / span if span else 0,
                  first_shown=changed[0]["shown_frame"] if changed else None,
                  last_shown=changed[-1]["shown_frame"] if changed else None,
                  skipped_positions=skipped, backward_jumps=backward,
                  late_over_two_frames=len(late), early_rows=len(early),
                  max_prepared=max(r["prepared"] for r in rows),
                  drained_queue_rows=sum(1 for r in steady if r["queued"] == 0),
                  picture_gap_ms=dict(median=statistics.median(gaps), p95=sorted(gaps)[math.ceil(len(gaps) * .95) - 1],
                                      maximum=max(gaps)) if gaps else None,
                  lag_ms=dict(median=statistics.median(lag), maximum=max(lag)) if lag else None,
                  per_minute={str(k): v for k, v in sorted(minutes.items())})
    if args.rss:
        samples = []
        with open(args.rss, encoding="utf-8") as handle:
            for line in handle:
                parts = line.split()
                if len(parts) >= 3 and parts[0] != "t":
                    samples.append((float(parts[0]), int(parts[1]), int(parts[2])))
        if samples:
            def window(index, first):
                end = samples[0][0] + 60 if first else samples[-1][0] - 60
                chosen = [s[index] for s in samples if (s[0] <= end if first else s[0] >= end)]
                return max(chosen) if chosen else None
            result["rss_kb"] = dict(samples=len(samples),
                                    app_first_minute_max=window(1, True), app_last_minute_max=window(1, False),
                                    app_max=max(s[1] for s in samples),
                                    worker_first_minute_max=window(2, True), worker_last_minute_max=window(2, False),
                                    worker_max=max(s[2] for s in samples))
    encoded = json.dumps(result, indent=2)
    if args.report:
        with open(args.report, "w", encoding="utf-8") as handle:
            handle.write(encoded + "\n")
    print(encoded)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
