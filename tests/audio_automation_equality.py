"""Track/clip automation: playback PCM equals export PCM and scrub PCM equals playback PCM.

Projects with keyed track gain, keyed track pan and keyed clip gain (revision 5, authored here)
are played the way the window plays them (tests/automation_pulls.ai: audio actor, prepare_doc,
whole-program pulls in uneven device windows, twenty 75 ms scrub pulls) and exported with the
real `export` command (24-bit PCM master). Sources are deterministic noise, so a one-frame
offset or a curve difference cannot hide.

- Scrub windows must equal the same samples of the playback pulls exactly (PCM16).
- Playback and export quantize one shared float mix differently (device PCM16:
  round(clamp(x) * 32767); master PCM24 from FFmpeg's float conversion, within 2^-23 of x).
  Every playback sample p and master sample m must satisfy |p - 32767 m| <= 0.5 + 32767 * 2^-22,
  the bound both quantizers allow for the same x. Lengths must be equal: the master holds the
  accepted program EOF, the pulls cover exactly that endpoint.
- Controls, each of which must fail: the master shifted by one frame, a project whose one key
  value differs by 1%, and a scrub window read one frame late.
"""
import argparse
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import wave

import numpy as np

from media_runtime import tool

SR = 48000
FLAGS = 0x08000000 if os.name == "nt" else 0
LINEAR, HOLD = 2, 4
BOUND = 0.5 + 32767 * 2.0 ** -22


def run(argv, env=None, timeout=300):
    done = subprocess.run(list(map(str, argv)), env=env, capture_output=True, timeout=timeout, creationflags=FLAGS)
    assert done.returncode == 0, (argv[:2], done.returncode, done.stdout[-2000:], done.stderr[-2000:])
    return done


def noise(path, seed, seconds=4):
    values = np.random.default_rng(seed).uniform(-0.3, 0.3, size=(seconds * SR, 2))
    with wave.open(str(path), "wb") as out:
        out.setparams((2, 2, SR, 0, "NONE", "not compressed"))
        out.writeframes(np.rint(values * 32767).astype("<i2").tobytes())


def project(sources, tracks, clips, track_keys, clip_keys=None, fps=30):
    """tracks: [(id, gain, pan)], clips: [(id, source, track, start, length, source_in)],
    track_keys: {(track, 'gain'|'pan'): [(frame, value, mode)]}, clip_keys: {clip: [...]} (gain)."""
    clip_keys = clip_keys or {}
    names = [f"track.{t}.{p}" for (t, p) in track_keys] + (["gain"] if clip_keys else [])
    doc = dict(schema="air.editor.project", revision=5, active=2, source_bounds=0, monitor_source=7, next_id=90,
               program=dict(playing=False, frame=0, mark_in=-1, mark_out=-1, rate=1, looping=False),
               monitor=dict(playing=False, frame=0, mark_in=-1, mark_out=-1, rate=1, looping=False),
               bins=[dict(id=1, name="Media", parent=0)],
               sequences=[dict(id=2, name="Automation", fps=fps, width=16, height=16)],
               sources=[], tracks=[], clips=[], transitions=[], keys=[], markers=[], subtitles=[],
               filters=[], filter_params=[], filter_text_params=[], names=names)
    for n, path in enumerate(sources):
        doc["sources"].append(dict(id=7 + n, path=str(path), name=Path(path).name, bin=1, frames=math.floor(4 * fps),
                                   fps=fps, width=0, height=0, has_video=False, has_audio=True, audio_rate=SR,
                                   audio_channels=2, online=True))
    for order, (ident, gain, pan) in enumerate(tracks):
        doc["tracks"].append(dict(id=ident, owner=2, kind=1, name=f"A{order + 1}", order=order, hidden=False,
                                  muted=False, locked=False, solo=False, gain=gain, pan=pan, height=44))
    for ident, source, track, begin, length, source_in in clips:
        doc["clips"].append(dict(id=ident, owner=2, source=7 + source, nested=0, source_in=source_in, length=length,
                                 start=begin, track=track, group=0, enabled=True, selected=False, fade_in=0,
                                 fade_out=0, gain=1, pan=0, speed=1, reverse=False))
    for (track, param), points in track_keys.items():
        for frame, value, mode in points:
            doc["keys"].append(dict(clip=0, owner=2, param=names.index(f"track.{track}.{param}") + 1,
                                    frame=frame, value=value, interp=mode))
    for clip, points in clip_keys.items():
        for frame, value, mode in points:
            doc["keys"].append(dict(clip=clip, owner=2, param=names.index("gain") + 1, frame=frame, value=value,
                                    interp=mode))
    return doc


def pcm16(path):
    with wave.open(str(path), "rb") as f:
        assert (f.getnchannels(), f.getsampwidth(), f.getframerate()) == (2, 2, SR), path
        return np.frombuffer(f.readframes(f.getnframes()), dtype="<i2").reshape(-1, 2)


def master(worker, path):
    done = run([tool(worker, "ffmpeg"), "-nostdin", "-v", "error", "-i", path, "-vn", "-f", "f32le", "pipe:1"])
    values = np.frombuffer(done.stdout, dtype="<f4").reshape(-1, 2)
    assert len(values) and np.all(np.isfinite(values)), "empty or nonfinite master"
    return values


def playback(client, worker, path, root):
    root.mkdir()
    run([client, worker, path, root])
    rows = [line.split() for line in (root / "pulls.txt").read_text().splitlines()]
    actual = int(rows[0][1])
    pulls = [pcm16(root / r[1]) for r in rows if r[0] == "pull"]
    for r, piece in zip([r for r in rows if r[0] == "pull"], pulls):
        assert len(piece) == int(r[3]), ("pull length", r, len(piece))
    whole = np.concatenate(pulls)
    scrubs = [(int(r[2]), pcm16(root / r[1])) for r in rows if r[0] == "scrub"]
    return actual, whole, scrubs


def compare(whole, scrubs, mastered, shift_scrub=0):
    result = {"frames": int(len(whole)), "master_frames": int(len(mastered))}
    result["lengths_equal"] = len(whole) == len(mastered)
    scrub_mismatch = 0
    for start, piece in scrubs:
        want = whole[start + shift_scrub:start + shift_scrub + len(piece)]
        scrub_mismatch += int(np.count_nonzero(np.any(piece != want, axis=1))) if len(want) == len(piece) else len(piece)
    result["scrub_windows"] = len(scrubs)
    result["scrub_mismatched_frames"] = scrub_mismatch
    n = min(len(whole), len(mastered))
    deviation = np.abs(whole[:n].astype(np.float64) - mastered[:n].astype(np.float64) * 32767.0)
    result["max_quantizer_deviation_lsb"] = float(deviation.max())
    result["frames_over_bound"] = int(np.count_nonzero(np.any(deviation > BOUND, axis=1)))
    result["audible"] = bool(np.max(np.abs(whole)) > 1000)
    result["equal"] = (result["lengths_equal"] and scrub_mismatch == 0 and result["frames_over_bound"] == 0
                       and result["audible"])
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--client", type=Path, required=True)
    parser.add_argument("--worker", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    binary, client, worker = args.binary.resolve(), args.client.resolve(), args.worker.resolve()
    report = dict(schema="genesis.audio_automation_equality.v1", passed=False, bound_lsb=BOUND, cases=[], controls=[])
    with tempfile.TemporaryDirectory(prefix="genesis-automation-equality-") as temporary:
        root = Path(temporary)
        sources = [root / f"noise {n} 日本語.wav" for n in range(3)]
        for n, path in enumerate(sources):
            noise(path, 1000 + n)
        env = dict(os.environ, GENESIS_GCOMPOSE=str(worker), GENESIS_SCRATCH=str(root / "state"))
        env.pop("GENESIS_FAKE_PROVIDER", None)
        ramp = [(0, .2, LINEAR), (23, 1.0, LINEAR), (47, .45, HOLD), (61, .9, LINEAR), (100, .3, LINEAR)]
        sweep = [(0, -.8, LINEAR), (37, .7, LINEAR), (58, .7, HOLD), (71, -.2, LINEAR), (110, .5, LINEAR)]
        clip_ramp = [(0, 1.0, LINEAR), (19, .25, LINEAR), (44, .8, HOLD), (60, .5, LINEAR)]
        two = [(3, .5, 0.), (4, .8, .25)]
        overlap = [(20, 0, 3, 0, 90, 0), (21, 1, 3, 30, 80, 7), (22, 2, 4, 5, 100, 3)]
        cases = [
            ("track-gain", project(sources, two, overlap, {(3, "gain"): ramp})),
            ("track-pan", project(sources, two, overlap, {(3, "pan"): sweep})),
            ("gain-pan-clip", project(sources, two, overlap, {(3, "gain"): ramp, (3, "pan"): sweep, (4, "gain"): ramp},
                                      {21: clip_ramp})),
            ("fractional-rate", project(sources, two, overlap, {(3, "gain"): ramp, (4, "pan"): sweep},
                                        fps=60000 / 1001)),
        ]
        last = None
        for name, doc in cases:
            path = root / f"{name}.air"
            path.write_text(json.dumps(doc), encoding="utf-8")
            actual, whole, scrubs = playback(client, worker, path, root / f"{name}-play")
            out = root / f"{name}.mkv"
            run([binary, "export", out, path], env, 600)
            mastered = master(worker, out)
            entry = compare(whole, scrubs, mastered)
            entry.update(name=name, accepted_endpoint_frames=actual)
            assert actual == len(whole), (name, "pulls do not cover the accepted endpoint", actual, len(whole))
            report["cases"].append(entry)
            print(f"Automation equality: {name} {json.dumps(entry)}", flush=True)
            last = (name, doc, whole, scrubs, mastered)
        # Controls on the last case: each must be reported as a difference.
        name, doc, whole, scrubs, mastered = last
        shifted = np.concatenate([mastered[1:], np.zeros((1, 2), dtype=mastered.dtype)])
        report["controls"].append(dict(label="master shifted by one frame", **compare(whole, scrubs, shifted)))
        changed = copy.deepcopy(doc)
        key = next(k for k in changed["keys"] if k["clip"] == 0 and k["frame"] == 23)
        key["value"] = key["value"] * 0.99
        path = root / f"{name}-changed.air"
        path.write_text(json.dumps(changed), encoding="utf-8")
        out = root / f"{name}-changed.mkv"
        run([binary, "export", out, path], env, 600)
        report["controls"].append(dict(label="one key value 1% lower in the exported project",
                                       **compare(whole, scrubs, master(worker, out))))
        report["controls"].append(dict(label="scrub window read one frame late", **compare(whole, scrubs, mastered, 1)))
    for control in report["controls"]:
        control["detected"] = not control["equal"]
    report["passed"] = all(c["equal"] for c in report["cases"]) and all(c["detected"] for c in report["controls"])
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("passed", "bound_lsb")} |
                     {"controls": [(c["label"], c["detected"]) for c in report["controls"]]}), flush=True)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
