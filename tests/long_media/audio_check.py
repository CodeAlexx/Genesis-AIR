#!/usr/bin/env python3
"""Check an export's audio against its source, streamed in one-second blocks.

The make_source.sh tone carries its own sample index in R: R = 0.5 (n mod 4096 - 2048)/4096,
so every exported sample names the source sample it came from (mod 4096).
--mode exact (PCM exports): decode both files as float, compare sample by sample through the
  timeline mapping; report max abs error, the decoded index of every block, and the count of
  samples whose index differs from the expected one.
--mode correlate (lossy exports): per block, cross-correlate exported R with the source ramp
  over lags -2048..2047 and report the lag (expected 0) and the residual.
Mapping: a single clip, export sample t <- source sample t + --source-offset (samples).
Dev/oracle tool: run through ~/h3-air/bin/capped.sh.
"""
import argparse
import json
import subprocess
import sys

import numpy as np

RATE = 48000


def pcm(path, start=None, duration=None):
    command = ["ffmpeg", "-nostdin", "-v", "error"]
    if start is not None:
        command += ["-ss", str(start)]
    command += ["-i", path]
    if duration is not None:
        command += ["-t", str(duration)]
    command += ["-map", "0:a:0", "-ac", "2", "-ar", str(RATE), "-f", "f32le", "-"]
    process = subprocess.Popen(command, stdout=subprocess.PIPE)
    block = RATE * 2 * 4
    try:
        while True:
            data = process.stdout.read(block)
            if not data:
                break
            yield np.frombuffer(data[:len(data) // 8 * 8], dtype="<f4").reshape(-1, 2)
    finally:
        process.stdout.close()
        process.wait()


def ramp_index(values):
    return np.rint(values.astype(np.float64) * 8192.0 + 2048.0).astype(np.int64) % 4096


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("export")
    parser.add_argument("source")
    parser.add_argument("--mode", choices=("exact", "correlate"), default="exact")
    parser.add_argument("--source-offset", type=int, default=0, help="source sample of export sample 0")
    parser.add_argument("--tolerance", type=float, default=2e-6)
    parser.add_argument("--report")
    args = parser.parse_args()
    # ffmpeg trims a PCM input to the exact sample after -ss (accurate seek), so any offset works.
    source = pcm(args.source, start=("%.9f" % (args.source_offset / RATE)) if args.source_offset else None)
    exported = pcm(args.export)
    total = 0
    max_error = 0.0
    index_faults = 0
    lags = {}
    worst_block = None
    pending = np.zeros((0, 2), dtype=np.float32)
    for block in exported:
        need = len(block)
        while len(pending) < need:
            try:
                pending = np.concatenate([pending, next(source)])
            except StopIteration:
                break
        reference, pending = pending[:need], pending[need:]
        if len(reference) < need:
            block = block[:len(reference)]
        expected = (np.arange(len(block), dtype=np.int64) + total + args.source_offset) % 4096
        if args.mode == "exact":
            error = float(np.max(np.abs(block.astype(np.float64) - reference.astype(np.float64)))) if len(block) else 0.0
            faults = int(np.count_nonzero(ramp_index(block[:, 1]) != expected))
            index_faults += faults
            if error > max_error:
                max_error, worst_block = error, total // RATE
        else:
            signal = block[:, 1].astype(np.float64)
            model = reference[:, 1].astype(np.float64)
            best, best_lag = None, 0
            for lag in range(-64, 65):
                a = signal[max(0, lag):len(signal) + min(0, lag)]
                b = model[max(0, -lag):len(model) - max(0, lag)]
                if len(a) < RATE // 4:
                    continue
                residual = float(np.mean((a - b) ** 2))
                if best is None or residual < best:
                    best, best_lag = residual, lag
            lags[best_lag] = lags.get(best_lag, 0) + 1
            if best is not None and best > max_error:
                max_error, worst_block = best, total // RATE
        total += len(block)
    leftover = len(pending) + sum(len(b) for b in source)
    result = dict(export=args.export, source=args.source, mode=args.mode, samples=total,
                  source_offset=args.source_offset, source_samples_left=leftover)
    if args.mode == "exact":
        result.update(max_abs_error=max_error, tolerance=args.tolerance, worst_second=worst_block,
                      index_faults=index_faults, ok=max_error <= args.tolerance and index_faults == 0)
    else:
        result.update(lag_histogram={str(k): v for k, v in sorted(lags.items())}, max_mean_square_residual=max_error,
                      worst_second=worst_block, ok=set(lags) <= {0})
    encoded = json.dumps(result, indent=2)
    if args.report:
        with open(args.report, "w", encoding="utf-8") as handle:
            handle.write(encoded + "\n")
    print(encoded)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
