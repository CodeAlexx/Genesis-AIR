"""A marked export prepares only its range and still writes the complete-commit samples.

With Mark In/Out inside the authored program (and no effect tail able to reach the range),
the export commits only that sample window: each clip is still processed from its own start
(decoder, resampler and compressor history intact) but stores just the range and stops
decoding at Mark Out. The marked master's PCM must equal, sample for sample, the same range
of the unmarked master, whose audio comes from the complete commit. A Delay clip whose tail
reaches the range keeps the complete commit and must match too.

Controls (must fail): the marked master compared one frame late, and with one sample changed.
"""
import argparse
import copy
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import wave

import numpy as np

from media_runtime import tool

SR = 48000
FPS = 30
FLAGS = 0x08000000 if os.name == "nt" else 0


def run(argv, env=None, timeout=600):
    done = subprocess.run(list(map(str, argv)), env=env, capture_output=True, timeout=timeout, creationflags=FLAGS)
    assert done.returncode == 0, (argv[:2], done.returncode, done.stdout[-2000:], done.stderr[-2000:])
    return done


def noise(path, seed, seconds):
    values = np.random.default_rng(seed).uniform(-0.4, 0.4, size=(seconds * SR, 2))
    with wave.open(str(path), "wb") as out:
        out.setparams((2, 2, SR, 0, "NONE", "not compressed"))
        out.writeframes(np.rint(values * 32767).astype("<i2").tobytes())


def project(sources, clips, filters, marks):
    doc = dict(schema="air.editor.project", revision=2, active=2, source_bounds=0, monitor_source=7, next_id=90,
               program=dict(playing=False, frame=0, mark_in=marks[0], mark_out=marks[1], rate=1, looping=False),
               monitor=dict(playing=False, frame=0, mark_in=-1, mark_out=-1, rate=1, looping=False),
               bins=[dict(id=1, name="Media", parent=0)],
               sequences=[dict(id=2, name="Range", fps=FPS, width=16, height=16)],
               sources=[], tracks=[], clips=[], transitions=[], keys=[], markers=[], subtitles=[],
               filters=[], filter_params=[], filter_text_params=[], names=[])
    for n, (path, seconds) in enumerate(sources):
        doc["sources"].append(dict(id=7 + n, path=str(path), name=Path(path).name, bin=1, frames=seconds * FPS, fps=FPS,
                                   width=0, height=0, has_video=False, has_audio=True, audio_rate=SR,
                                   audio_channels=2, online=True))
    for order in range(3):
        doc["tracks"].append(dict(id=3 + order, owner=2, kind=1, name=f"A{order + 1}", order=order, hidden=False,
                                  muted=False, locked=False, solo=False, gain=1, pan=0, height=44))
    for ident, source, track, start, length, source_in in clips:
        doc["clips"].append(dict(id=ident, owner=2, source=7 + source, nested=0, source_in=source_in, length=length,
                                 start=start, track=track, group=0, enabled=True, selected=False, fade_in=0,
                                 fade_out=0, gain=.5, pan=0, speed=1, reverse=False))
    for ident, clip, kind, params in filters:
        doc["filters"].append(dict(id=ident, clip=clip, kind=kind, order=0, enabled=True))
        doc["filter_params"] += [dict(filter=ident, name=name, value=value) for name, value in params]
    return doc


def master(worker, path):
    done = run([tool(worker, "ffmpeg"), "-nostdin", "-v", "error", "-i", path, "-vn", "-f", "s32le", "pipe:1"])
    values = np.frombuffer(done.stdout, dtype="<i4").reshape(-1, 2)
    assert len(values), "empty master"
    return values


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--worker", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    binary, worker = args.binary.resolve(), args.worker.resolve()
    report = dict(schema="genesis.audio_range_export.v1", passed=False, cases=[], controls=[])
    with tempfile.TemporaryDirectory(prefix="genesis-range-export-") as temporary:
        root = Path(temporary)
        sources = [(root / f"noise {n} 日本語.wav", 60) for n in range(3)]
        for n, (path, seconds) in enumerate(sources):
            noise(path, 2000 + n, seconds)
        env = dict(os.environ, GENESIS_GCOMPOSE=str(worker), GENESIS_SCRATCH=str(root / "state"))
        env.pop("GENESIS_FAKE_PROVIDER", None)
        compressor = ("compressor", [("threshold", -30.0), ("ratio", 6.0), ("attack", 5.0), ("release", 200.0)])
        delay = ("delay", [("time", 400.0), ("decay", .5)])
        clips = [(20, 0, 3, 0, 600, 0), (21, 1, 4, 450, 900, 30), (22, 2, 5, 1500, 300, 0)]
        cases = [
            # Range inside a compressor clip: history from its start, decoding stops at Mark Out.
            ("compressor-history", clips, [(40, 21, *compressor)], (750, 1050)),
            # Range crossing one clip's end and another's start; the last clip lies outside.
            ("crossing-clips", clips, [(40, 21, *compressor)], (540, 660)),
            # A Delay tail reaching the range keeps the complete commit.
            ("tail-reaches-range", clips, [(41, 20, *delay)], (590, 700)),
        ]
        whole_masters = {}
        for name, case_clips, filters, (mark_in, mark_out) in cases:
            key = json.dumps([case_clips, filters])
            if key not in whole_masters:
                full = root / f"{name}-whole.air"
                full.write_text(json.dumps(project(sources, case_clips, filters, (-1, -1))), encoding="utf-8")
                out = root / f"{name}-whole.mkv"
                run([binary, "export", out, full], env)
                whole_masters[key] = master(worker, out)
            whole = whole_masters[key]
            marked = root / f"{name}.air"
            marked.write_text(json.dumps(project(sources, case_clips, filters, (mark_in, mark_out))), encoding="utf-8")
            out = root / f"{name}.mkv"
            run([binary, "export", out, marked], env)
            ranged = master(worker, out)
            first = math.floor(mark_in * SR / FPS + .5)
            last = math.floor(mark_out * SR / FPS + .5)
            want = whole[first:last]
            entry = dict(name=name, frames=int(len(ranged)), expected_frames=int(len(want)),
                         equal=len(want) == len(ranged) and bool(np.array_equal(want, ranged)),
                         audible=bool(np.max(np.abs(ranged)) > 1 << 24))
            entry["passed"] = entry["equal"] and entry["audible"]
            report["cases"].append(entry)
            print(f"Range export: {json.dumps(entry)}", flush=True)
            last_case = (want, ranged)
        want, ranged = last_case
        shifted = np.concatenate([ranged[1:], ranged[:1]])
        bumped = ranged.copy(); bumped[len(bumped) // 2, 0] += 256
        report["controls"] = [dict(label="one frame late", detected=not np.array_equal(want, shifted)),
                              dict(label="one sample changed by one 24-bit step", detected=not np.array_equal(want, bumped))]
    report["passed"] = all(c["passed"] for c in report["cases"]) and all(c["detected"] for c in report["controls"])
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"passed": report["passed"], "controls": report["controls"]}), flush=True)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
