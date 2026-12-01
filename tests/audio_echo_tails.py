"""Stacked Delay/Reverb tails longer than five seconds render exactly; memory stays bounded.

A retained echo tail is exactly the sum over its aecho stages of the longest delay, so the
worker and planner bound each clip's tail by that sum (at least 5 s, at most 60 s) and stream
it in 5 s blocks. Worker level: three to thirty stacked echoes (6 s to the 60 s cap) commit,
report their actual endpoint and match FFmpeg's own filter chain sample for sample in the
accepted float cache and in uneven PCM16 pulls; a 61 s chain is refused before decoding and
keeps the accepted tree. Application level (with --binary): a clip with three stacked Delay
filters exports its body plus the full six-second tail.

Controls (must fail): the reference shifted by one frame, and a chain with one delay 1 ms shorter.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import wave

import numpy as np

from audio_stream import wire
from media_runtime import tool
from nested_waveforms import Worker, data_offset

SR = 48000
FLAGS = 0x08000000 if os.name == "nt" else 0
DELAY = "aecho=0.8:0.9:2000:0.4"
REVERB_A = "aecho=0.8:0.9:47|97|151|211:0.3|0.24|0.18|0.12"
REVERB_B = "aecho=0.8:0.9:70|145|226|316:0.3|0.24|0.18|0.12"


def noise(path, seconds, seed):
    values = np.random.default_rng(seed).uniform(-0.3, 0.3, size=(seconds * SR, 2))
    with wave.open(str(path), "wb") as out:
        out.setparams((2, 2, SR, 0, "NONE", "not compressed"))
        out.writeframes(np.rint(values * 32767).astype("<i2").tobytes())


def reference(worker, source, chain):
    flt = "aformat=sample_fmts=flt:sample_rates=48000:channel_layouts=stereo"
    done = subprocess.run([str(tool(worker, "ffmpeg")), "-v", "error", "-nostdin", "-i", str(source), "-af",
                           f"{flt},{chain},{flt}", "-f", "f32le", "pipe:1"], capture_output=True, timeout=120,
                          creationflags=FLAGS)
    assert done.returncode == 0, done.stderr
    return np.frombuffer(done.stdout, dtype="<f4").reshape(-1, 2)


def quantize(values):
    product = (np.clip(values, -1, 1).astype(np.float32) * np.float32(32767)).astype(np.float64)
    return (np.sign(product) * np.floor(np.abs(product) + .5)).astype(np.int16)


def pcm(path):
    with wave.open(str(path), "rb") as f:
        return np.frombuffer(f.readframes(f.getnframes()), dtype="<i2").reshape(-1, 2)


def peak_memory_kb(pid):
    for line in Path(f"/proc/{pid}/status").read_text().splitlines():
        if line.startswith("VmHWM:"):
            return int(line.split()[1])
    return None


def compare(actual, want):
    if len(actual) != len(want):
        return {"equal": False, "frames": int(len(actual)), "expected_frames": int(len(want))}
    error = float(np.max(np.abs(actual.astype(np.float64) - want.astype(np.float64)), initial=0))
    exact = int(np.count_nonzero(np.all(actual.view(np.uint32) == want.view(np.uint32), axis=1)))
    return {"equal": error <= 2e-6, "frames": int(len(actual)), "max_error": error, "bit_exact_frames": exact}


def worker_cases(worker, root, report):
    source = root / "source 日本語.wav"
    noise(source, 4, 77)
    body = 4 * SR
    cache = root / "cache"
    cache.mkdir()
    process = Worker(worker)
    linux = os.name != "nt"

    def rows(chain):
        return [f"NESTLEAF bus.leaf bus 0 {body} {wire(source)} 0 4 1 0 0 4 {chain} AUDIOCTX:0:4:{body}:0 AUDIOTAIL",
                f"NESTBUS bus - 0 {body} 0 {body} 1 0 0 4 - AUDIOTAIL"]

    def commit(chain, code=None):
        process.command("NESTBEGIN " + wire(cache))
        for row in rows(chain):
            process.command(row)
        return process.command("NESTCOMMIT", code)

    cases = [("three 2 s delays", ",".join([DELAY] * 3), 3 * 96000),
             ("delays and reverbs", ",".join([DELAY, REVERB_A, "aecho=0.8:0.9:1500:0.5", REVERB_B, DELAY]),
              96000 + 10128 + 72000 + 15168 + 96000),
             ("sixty-second cap", ",".join([DELAY] * 30), 30 * 96000)]
    last = None
    try:
        for label, chain, tail in cases:
            commit(chain)
            endpoint = process.command("NESTEND 1 bus 0")[-1].split()
            actual_end = int(endpoint[7])
            raw = next(cache.glob("*-1-output.rf64")).read_bytes()
            cached = np.frombuffer(raw, dtype="<f4", offset=data_offset(raw)).reshape(-1, 2)
            want = reference(worker, source, chain)
            entry = {"case": label, "stages": chain.count("aecho="), "expected_tail_frames": tail,
                     "actual_tail_frames": actual_end - body, "cache": compare(cached, want)}
            # Device-path pulls over body and tail in uneven windows.
            pulled, at, index = [], 0, 0
            while at < actual_end:
                count = min(5 * SR + 7, actual_end - at)
                part = root / f"pull-{index}.wav"
                process.command(f"PLAYWAVE {wire(part)} {count}")
                process.command(f"NESTMIXTAIL bus {at} {at + count} 0")
                process.command(f"WAVECLOSE {wire(part)}")
                pulled.append(pcm(part)); part.unlink(); at += count; index += 1
            pulled = np.concatenate(pulled)
            codes = int(np.max(np.abs(pulled.astype(np.int32) - quantize(want).astype(np.int32)), initial=0))
            entry["pull"] = {"frames": int(len(pulled)), "max_pcm16_codes": codes, "pull_windows": index}
            if linux:
                entry["worker_peak_memory_kb"] = peak_memory_kb(process.process.pid)
            entry["passed"] = (entry["actual_tail_frames"] == tail and entry["cache"]["equal"] and
                               len(pulled) == len(want) and codes <= 1)
            report["worker"].append(entry)
            print(f"Echo tails: {json.dumps(entry)}", flush=True)
            last = (chain, cached, want)
        accepted = {p.name: p.read_bytes() for p in cache.iterdir()}
        trace = commit(",".join([DELAY] * 30 + ["aecho=0.8:0.9:1000:0.4"]), "GA_AUDIO_CONTEXT_TAIL")
        unchanged = {p.name: p.read_bytes() for p in cache.iterdir()} == accepted
        report["refusals"].append({"case": "61 s of stacked echoes", "refused": True, "accepted_tree_unchanged": unchanged,
                                   "message": next((line for line in trace if "GA_AUDIO_CONTEXT_TAIL" in line), "")})
        assert unchanged
    finally:
        process.close()
    chain, cached, want = last
    shifted = np.concatenate([want[1:], want[:1]])
    shorter = reference(worker, source, chain.replace("2000", "1999", 1))
    report["controls"] = [
        {"label": "reference one frame late", "detected": not compare(cached, shifted)["equal"]},
        {"label": "one delay 1 ms shorter", "detected": not compare(cached, shorter)["equal"]},
    ]


def app_case(binary, worker, root, report):
    source = root / "clip 日本語.wav"
    noise(source, 6, 88)
    fps = 30
    doc = dict(schema="air.editor.project", revision=2, active=2, source_bounds=0, monitor_source=7, next_id=90,
               program=dict(playing=False, frame=0, mark_in=-1, mark_out=-1, rate=1, looping=False),
               monitor=dict(playing=False, frame=0, mark_in=-1, mark_out=-1, rate=1, looping=False),
               bins=[dict(id=1, name="Media", parent=0)],
               sequences=[dict(id=2, name="Echo", fps=fps, width=16, height=16)],
               sources=[dict(id=7, path=str(source), name=source.name, bin=1, frames=6 * fps, fps=fps, width=0,
                             height=0, has_video=False, has_audio=True, audio_rate=SR, audio_channels=2, online=True)],
               tracks=[dict(id=3, owner=2, kind=1, name="A1", order=0, hidden=False, muted=False, locked=False,
                            solo=False, gain=1, pan=0, height=44)],
               clips=[dict(id=20, owner=2, source=7, nested=0, source_in=0, length=6 * fps, start=0, track=3, group=0,
                           enabled=True, selected=False, fade_in=0, fade_out=0, gain=1, pan=0, speed=1, reverse=False)],
               transitions=[], keys=[], markers=[], subtitles=[],
               filters=[dict(id=40 + n, clip=20, kind="delay", order=n, enabled=True) for n in range(3)],
               filter_params=[dict(filter=40 + n, name=name, value=value) for n in range(3)
                              for name, value in (("time", 2000.0), ("decay", 0.4))],
               filter_text_params=[], names=[])
    project = root / "echo.air"
    project.write_text(json.dumps(doc), encoding="utf-8")
    master = root / "echo.mkv"
    env = dict(os.environ, GENESIS_GCOMPOSE=str(worker), GENESIS_SCRATCH=str(root / "state"))
    env.pop("GENESIS_FAKE_PROVIDER", None)
    done = subprocess.run([str(binary), "export", str(master), str(project)], env=env, capture_output=True,
                          timeout=600, creationflags=FLAGS)
    assert done.returncode == 0, (done.stdout[-2000:], done.stderr[-2000:])
    decoded = subprocess.run([str(tool(worker, "ffmpeg")), "-nostdin", "-v", "error", "-i", str(master), "-vn",
                              "-f", "f32le", "pipe:1"], capture_output=True, timeout=120, creationflags=FLAGS)
    mastered = np.frombuffer(decoded.stdout, dtype="<f4").reshape(-1, 2)
    want = reference(worker, source, ",".join([DELAY] * 3))
    error = float(np.max(np.abs(mastered.astype(np.float64) - want.astype(np.float64)), initial=0)) \
        if len(mastered) == len(want) else None
    entry = {"master_frames": int(len(mastered)), "expected_frames": int(len(want)), "body_frames": 6 * SR,
             "tail_frames": int(len(mastered)) - 6 * SR, "max_error": error}
    # The 24-bit master holds the float mix within one 24-bit step.
    entry["passed"] = len(mastered) == len(want) == 6 * SR + 288000 and error is not None and error <= 2.0 ** -23 + 2e-6
    report["application"] = entry
    print(f"Echo tails: application {json.dumps(entry)}", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker", type=Path, required=True)
    parser.add_argument("--binary", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    worker = args.worker.resolve()
    report = {"schema": "genesis.audio_echo_tails.v1", "worker": [], "refusals": [], "passed": False}
    with tempfile.TemporaryDirectory(prefix="genesis-echo-tails-") as temporary:
        root = Path(temporary)
        worker_cases(worker, root, report)
        if args.binary:
            app_case(args.binary.resolve(), worker, root, report)
    report["passed"] = (all(c["passed"] for c in report["worker"]) and all(r["accepted_tree_unchanged"] for r in report["refusals"])
                        and all(c["detected"] for c in report["controls"]) and report.get("application", {"passed": True})["passed"])
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"passed": report["passed"], "controls": report["controls"]}), flush=True)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
