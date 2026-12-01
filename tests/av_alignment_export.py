#!/usr/bin/env python3
"""A/V alignment of Genesis exports, measured with AIR's av-sync on a flash/beep test project.

For 30 and 30000/1001 fps sources (av-sync generate), Genesis probes the source into a linked
V1/A1 project and exports the lossless master (.mkv: FFV1 + PCM) and H.264/AAC (.mp4); av-sync
analyze then finds every flash frame and beep onset. A second project trims both linked clips by
seven frames (source in), so every event moves seven frames earlier on the timeline while picture
and sound must stay together. Expectations (all exact, per event, from the TSV report):
  * every scheduled event found, no extra flashes or beeps;
  * untrimmed: video error 0 frames, audio error 0 samples, A/V error 0 samples;
  * trimmed: video error -7 frames; audio error -7 frames of samples; A/V error |e| < 1 sample
    (at 29.97 fps seven frames are 11211.2 samples, so whole-sample trimming leaves at most a
    sub-sample residual; at 30 fps it is exactly 0).
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

checks, failures = 0, []


def expect(condition, message):
    global checks
    checks += 1
    if not condition:
        failures.append(message)


def run(argv, env=None, ok=(0,), timeout=240):
    done = subprocess.run([str(a) for a in argv], env=env, capture_output=True, text=True, timeout=timeout)
    if done.returncode not in ok:
        raise SystemExit(f"{[str(a) for a in argv[:3]]} exited {done.returncode}\n{done.stdout[-3000:]}\n{done.stderr[-3000:]}")
    return done


def analyze(av_sync, media, schedule, report):
    done = run([av_sync, "analyze", media, "--schedule", schedule, "--report", report], ok=(0, 1))
    rows = [line.split("\t") for line in Path(report).read_text().splitlines()[1:]]
    return done, rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--worker", type=Path, required=True)
    parser.add_argument("--av-sync", type=Path, required=True)
    parser.add_argument("--keep", type=Path)
    parser.add_argument("--events", type=int, default=24)
    args = parser.parse_args()
    binary, worker, av_sync = args.binary.resolve(), args.worker.resolve(), args.av_sync.resolve()
    temporary = None if args.keep else tempfile.TemporaryDirectory(prefix="genesis-av-")
    root = args.keep.resolve() if args.keep else Path(temporary.name)
    root.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, GENESIS_GCOMPOSE=str(worker), GENESIS_SCRATCH=str(root / "scratch"))
    env.pop("GENESIS_FAKE_PROVIDER", None)
    for fps, num, den in (("30", 30, 1), ("30000/1001", 30000, 1001)):
        tag = fps.replace("/", "_")
        source_dir = root / f"source-{tag}"
        run([av_sync, "generate", source_dir, "--fps", fps, "--events", str(args.events), "--size", "320x180"])
        schedule = source_dir / "sync-schedule.txt"
        project = root / f"sync-{tag}.air"
        run([binary, "probe", source_dir / "sync-source.mkv", root / f"ui-{tag}.png", project], env)
        doc = json.loads(project.read_text(encoding="utf-8"))
        doc["sequences"][0].update(width=320, height=180, fps=num / den)
        # Linked V1 picture / A1 sound for the whole source (probe makes one short preview clip).
        frames = doc["sources"][0]["frames"]
        audio_track = next(t["id"] for t in doc["tracks"] if t["kind"] == 1 and t["name"] == "A1")
        video = dict(doc["clips"][0], source_in=0, start=0, length=frames, streams=1, group=99)
        doc["clips"] = [video, dict(video, id=doc["next_id"], track=audio_track, streams=2)]
        doc["next_id"] += 1
        for trim in (0, 7):
            edited = json.loads(json.dumps(doc))
            for clip in edited["clips"]:
                clip["source_in"] = trim
                clip["length"] = clip["length"] - trim
            project.write_text(json.dumps(edited), encoding="utf-8")
            for ext in ("mkv", "mp4"):
                output = root / f"export-{tag}-trim{trim}.{ext}"
                run([binary, "export", output, project], env)
                done, rows = analyze(av_sync, output, schedule, root / f"report-{tag}-trim{trim}-{ext}.tsv")
                summary = " | ".join(done.stdout.strip().splitlines())
                video = {r[5] for r in rows}
                audio = {r[6] for r in rows}
                av = sorted({float(r[8]) for r in rows if r[8] != "-"})
                if "-" in video or "-" in audio:
                    expect(False, f"{output.name}: events missing: {summary}")
                    print(f"{output.name}: {summary}", flush=True)
                    continue
                expect(f"matched {args.events} missing_flash 0 missing_beep 0 extra_flash 0 extra_beep 0" in done.stdout,
                       f"{output.name}: {summary}")
                shift_samples = trim * 48000 * den / num
                if trim == 0:
                    expect(video == {"0.0000"} and audio == {"0.000"} and av == [0.0],
                           f"{output.name}: video {video} audio {audio} av {av}")
                else:
                    expect(video == {f"{-trim:.4f}"}, f"{output.name}: video errors {video}")
                    expect(all(abs(float(a) + shift_samples) < 1.0 for a in audio), f"{output.name}: audio {audio} vs -{shift_samples}")
                    exact = (trim * 48000 * den) % num == 0
                    expect(av and max(abs(v) for v in av) < (1e-9 if exact else 1.0), f"{output.name}: A/V {av}")
                print(f"{output.name}: video {sorted(video)} frames, audio {sorted(audio)} samples, A/V {av} samples",
                      flush=True)
    if failures:
        for message in failures:
            print("FAIL:", message)
        print(f"A/V alignment: {len(failures)} of {checks} checks failed")
        sys.exit(1)
    print(f"A/V alignment: {checks} checks passed")
    if temporary:
        temporary.cleanup()


if __name__ == "__main__":
    main()
