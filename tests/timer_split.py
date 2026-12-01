#!/usr/bin/env python3
"""A Timer keeps counting across a Split: every exported frame is unchanged.

A 24-frame clip with a Timer is exported, split through the real command at
frame 9 (tests/timer_split.ai), saved and exported again. The two lossless
masters must be identical frame for frame; the right half's Timer origin must be
the cut offset. Control: the split project with its origin removed (the earlier
restart) must differ from the original after the cut, so the comparison sees a
restarted count.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import numpy as np

from media_runtime import tool

W, H, FRAMES, CUT = 320, 180, 24, 9


def run(argv, env=None, ok=True):
    done = subprocess.run([str(a) for a in argv], env=env, capture_output=True, text=True, timeout=240)
    if ok:
        assert done.returncode == 0, (argv, done.stdout[-2000:], done.stderr[-2000:])
    return done


FFMPEG = "ffmpeg"


def export(binary, env, project, movie):
    run([binary, "export", movie, project], env)
    return frames(movie)


def frames(movie):
    raw = subprocess.run([str(FFMPEG), "-nostdin", "-v", "error", "-i", str(movie), "-f", "rawvideo", "-pix_fmt",
                          "rgb48le", "pipe:1"], capture_output=True, timeout=120).stdout
    data = np.frombuffer(raw, "<u2").reshape(-1, H, W, 3)
    assert data.shape[0] == FRAMES, data.shape
    return data


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--worker", type=Path, required=True)
    parser.add_argument("--client", type=Path, required=True, help="compiled tests/timer_split.ai")
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    root = args.work.resolve()
    root.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, GENESIS_GCOMPOSE=str(args.worker.resolve()), GENESIS_SCRATCH=str(root / "scratch"))
    env.pop("GENESIS_FAKE_PROVIDER", None)
    binary = args.binary.resolve()
    global FFMPEG
    FFMPEG = tool(args.worker.resolve(), "ffmpeg")
    report = dict(schema="genesis.timer_split.v1", passed=False,
                  binary_sha256=hashlib.sha256(binary.read_bytes()).hexdigest())
    media = root / "grey.mkv"
    raw = root / "grey.rgb48"
    raw.write_bytes((np.full((H, W, 3), 60 * 257, "<u2")).tobytes() * FRAMES)
    run([FFMPEG, "-nostdin", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb48le", "-s", f"{W}x{H}", "-r",
         "30", "-i", raw, "-c:v", "ffv1", "-level", "3", "-pix_fmt", "gbrp16le", media])
    raw.unlink()
    template = root / "probe.air"
    run([binary, "probe", media, root / "probe.png", template], env)
    doc = json.loads(template.read_text())
    doc["sequences"][0].update(width=W, height=H, fps=30)
    doc["sources"][0]["frames"] = FRAMES
    clip = dict(doc["clips"][0], length=FRAMES, start=0, source_in=0, fade_in=0, fade_out=0)
    doc["clips"] = [clip]
    doc["filters"] = [dict(id=900, clip=clip["id"], kind="timer", order=0, enabled=True)]
    doc["filter_params"] = [dict(filter=900, name="size", value=48.0)]
    doc["next_id"] = max(doc["next_id"], 1000)
    original = root / "original.air"
    original.write_text(json.dumps(doc))
    split = root / "split.air"
    said = run([args.client.resolve(), root / "client-scratch", original, split, clip["id"], CUT], env)
    report["split_message"] = said.stdout.strip()
    cut = json.loads(split.read_text())
    right = [c for c in cut["clips"] if c["start"] == CUT]
    assert len(right) == 1 and len(cut["clips"]) == 2, cut["clips"]
    right_filter = [f for f in cut["filters"] if f["clip"] == right[0]["id"] and f["kind"] == "timer"][0]
    origin = [p["value"] for p in cut["filter_params"] if p["filter"] == right_filter["id"] and p["name"] == "origin"]
    report["right_origin"] = origin
    a = export(binary, env, original, root / "original.mkv")
    b = export(binary, env, split, root / "split.mkv")
    report["frames_identical"] = bool(np.array_equal(a, b))
    report["max_difference"] = int(np.abs(a.astype(np.int64) - b.astype(np.int64)).max())
    # Control: the earlier restart (origin removed) is visible after the cut.
    restarted = json.loads(split.read_text())
    restarted["filter_params"] = [p for p in restarted["filter_params"] if p["name"] != "origin"]
    control_project = root / "restart.air"
    control_project.write_text(json.dumps(restarted))
    c = export(binary, env, control_project, root / "restart.mkv")
    changed = [f for f in range(FRAMES) if not np.array_equal(a[f], c[f])]
    report["restart_changed_frames"] = changed
    ok = bool(origin == [float(CUT)] and report["frames_identical"] and changed and
              min(changed) >= CUT and np.array_equal(a[:CUT], c[:CUT]))
    report["passed"] = ok
    args.report.write_text(json.dumps(report, indent=2))
    print(json.dumps(report))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
