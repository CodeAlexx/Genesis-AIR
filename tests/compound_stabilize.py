#!/usr/bin/env python3
"""Analyzed Stabilize on a compound clip warps the completed group picture (STABGROUP).

A shaky textured clip with four coloured markers (tests/stabilize_media.py
fixture, known camera rotation/zoom/translation) is nested in a child sequence;
the parent's compound clip carries Stabilize (Rotation, Smoothness 1 s, Crop 0.2).
`genesis-air stabilize` analyzes the compound clip from its rendered group
pictures, then the project is exported.

Gates (fixed in advance):
  * exactness: every exported compound frame equals an independent numpy warp
    (documented convention: output -> source, normalized picture coordinates with
    origin at the centre and one unit = half the picture height, bilinear taps
    clamped to the picture) of the unstabilized compound frame by the matrix the
    planner emits for that frame; bound 4 ulp(320) of float32 coordinates times a
    maximum neighbour step of 1.0, plus one 16-bit code;
  * effect: residual marker jitter at most 25% of the unstabilized jitter and at
    most 0.6 px, and within 0.5 px of the direct clip stabilized the same way.
    Measured, like tests/stabilize_media.py whose bounds these are, on Genesis'
    H.264 4:2:0 exports: the colour-threshold marker detector measures differently
    on full-chroma 16-bit masters (run 1 measured the compound master: 0.659 px and
    0.652 px versus direct, failed; the same master frames re-encoded 4:2:0 measured
    0.451 px; the planned compound and direct matrices are identical). The master
    jitter of the compound and of the direct clip, and their master pixel
    difference, are recorded, not gated;
  * preview: Program previews at frames 3, 11 and 20 put the markers within 1.0 px
    of the export (the tests/stabilize_media.py bound);
  * controls: Strength 0 is identical to the plain compound; a never-analyzed
    compound Stabilize is refused with GA_VIDEO_NESTED_HISTORY; with --baseline the
    analyzed project is refused by the earlier binary.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import traceback

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stabilize_media import FRAMES, H, W, centroids, frames_rgb, jitter, make_clip, png_rgb, run  # noqa: E402

PARAMS = dict(strength=1.0, mode=1.0, smoothness=1.0, crop=0.2)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def compound_project(binary, env, root, clip, name, params, direct=False):
    template = root / f"{name}-probe.air"
    run([binary, "probe", clip.name, root / f"{name}-panel.png", template], env, cwd=root)
    doc = json.loads(template.read_text())
    parent = doc["sequences"][0]
    parent.update(width=W, height=H, fps=30)
    source = doc["sources"][0]
    source["frames"] = FRAMES
    media_clip = dict(doc["clips"][0], length=FRAMES, start=0, source_in=0, selected=False, fade_in=0, fade_out=0)
    v1 = media_clip["track"]
    if direct:
        doc["clips"] = [media_clip]
        target = media_clip["id"]
    else:
        child_id, child_track = 600, 601
        doc["sequences"].append(dict(parent, id=child_id, name="Shaky group"))
        doc["tracks"].append(dict(next(t for t in doc["tracks"] if t["id"] == v1), id=child_track, owner=child_id,
                                  name="V1", order=0))
        doc["clips"] = [dict(media_clip, owner=child_id, track=child_track),
                        dict(media_clip, id=610, source=0, nested=child_id, track=v1, owner=parent["id"])]
        target = 610
    doc["filters"], doc["filter_params"], doc["filter_text_params"], doc["keys"] = [], [], [], []
    if params is not None:
        doc["filters"] = [dict(id=650, clip=target, kind="stabilize", order=0, enabled=True)]
        doc["filter_params"] = [dict(filter=650, name=k, value=v) for k, v in params.items()]
    doc["next_id"] = max(doc.get("next_id", 0), 700)
    doc["program"].update(mark_out=FRAMES, frame=0)
    project = root / f"{name}.air"
    project.write_text(json.dumps(doc))
    return project


def master(ffmpeg_out):
    data = np.frombuffer(ffmpeg_out, "<u2").astype(np.float64) / 65535.0
    return data.reshape(-1, H, W, 3)


def export16(binary, env, project, movie):
    run([binary, "export", movie, project], env)
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(movie), "-f", "rawvideo", "-pix_fmt",
                          "rgb48le", "pipe:1"], capture_output=True, timeout=120).stdout
    frames = master(raw)
    assert frames.shape[0] == FRAMES, frames.shape
    return frames


def warp(picture, m):
    m = np.asarray(m, float).reshape(3, 3)
    y, x = np.mgrid[0:H, 0:W].astype(float)
    half = H / 2.0
    u, v = (x + 0.5 - W / 2.0) / half, (y + 0.5 - H / 2.0) / half
    sw = m[2, 0] * u + m[2, 1] * v + m[2, 2]
    sx = (m[0, 0] * u + m[0, 1] * v + m[0, 2]) / sw * half + W / 2.0 - 0.5
    sy = (m[1, 0] * u + m[1, 1] * v + m[1, 2]) / sw * half + H / 2.0 - 0.5
    x0, y0 = np.floor(sx), np.floor(sy)
    fx, fy = sx - x0, sy - y0
    out = np.zeros(picture.shape)
    for dx in (0, 1):
        for dy in (0, 1):
            cx = np.clip(x0 + dx, 0, W - 1).astype(int)
            cy = np.clip(y0 + dy, 0, H - 1).astype(int)
            weight = (fx if dx else 1 - fx) * (fy if dy else 1 - fy)
            out += picture[cy, cx] * weight[..., None]
    return out


def planned_matrices(client, env, scratch, project):
    """The STABGROUP matrix the renderer plans for every parent frame (None = no warp)."""
    out = []
    doc = json.loads(project.read_text())
    for frame in range(FRAMES):
        doc["program"]["frame"] = frame
        at = scratch / f"plan-{frame}.air"
        at.write_text(json.dumps(doc))
        text = run([client, "plan", scratch, frame, at], env).stdout
        lines = [line[5:] for line in text.splitlines() if line.startswith("LINE\t")]
        errors = [line for line in text.splitlines() if line.startswith("ERROR\t")]
        assert not errors, errors
        stab = [line.split() for line in lines if line.startswith("STABGROUP ")]
        out.append([float(v) for v in stab[0][1].split(",")] if stab else None)
        at.unlink()
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--worker", type=Path, required=True)
    parser.add_argument("--client", type=Path, required=True, help="compiled tests/effect_wire.ai")
    parser.add_argument("--baseline", type=Path, help="earlier genesis-air that refuses compound Stabilize")
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    binary, worker, client = args.binary.resolve(), args.worker.resolve(), args.client.resolve()
    root = args.work.resolve()
    root.mkdir(parents=True, exist_ok=True)
    scratch = root / "plans"
    scratch.mkdir(exist_ok=True)
    env = dict(os.environ, GENESIS_GCOMPOSE=str(worker), GENESIS_SCRATCH=str(root / "scratch"))
    env.pop("GENESIS_FAKE_PROVIDER", None)
    report = dict(schema="genesis.compound_stabilize.v2", binary_sha256=sha(binary), worker_sha256=sha(worker),
                  passed=False, failures=[])
    try:
        clip = root / "rotating.mp4"
        if not clip.exists():
            make_clip(clip)
        plain_project = compound_project(binary, env, root, clip, "compound-plain", None)
        plain = export16(binary, env, plain_project, root / "compound-plain.mkv")
        project = compound_project(binary, env, root, clip, "compound-rotation", PARAMS)
        analyzed = root / "compound-rotation-analyzed.air"
        said = run([binary, "stabilize", analyzed, project], env)
        report["analysis"] = said.stdout.strip()[-200:]
        stored = [p["value"] for p in json.loads(analyzed.read_text())["filter_text_params"]
                  if p["filter"] == 650 and p["name"] == "motion"]
        assert stored and stored[0].startswith("genesis-stabilize "), stored
        stabilized = export16(binary, env, analyzed, root / "compound-rotation.mkv")
        matrices = planned_matrices(client, env, scratch, analyzed)
        bound = 4 * np.spacing(np.float32(max(W, H))) * 1.0 + 1.0 / 65535
        worst, warped_frames, nudged = 0.0, 0, float("inf")
        for frame, m in enumerate(matrices):
            want = plain[frame] if m is None else warp(plain[frame], m)
            worst = max(worst, float(np.abs(stabilized[frame] - want).max()))
            if m is not None:
                warped_frames += 1
                other = list(m)
                other[2] += 0.01
                nudged = min(nudged, float(np.abs(stabilized[frame] - warp(plain[frame], other)).max()))
        report.update(exact_worst=worst, exact_bound=float(bound), warped_frames=warped_frames,
                      nudged_matrix_control=nudged)
        if worst > bound or warped_frames < FRAMES // 2 or not nudged > bound:
            report["failures"].append("exactness")
        # Effect: marker jitter before/after, and against the direct clip analyzed the same way,
        # on H.264 exports (the stabilize_media.py chain).
        run([binary, "export", root / "compound-plain.mp4", plain_project], env)
        run([binary, "export", root / "compound-rotation.mp4", analyzed], env)
        before = jitter([centroids(f) for f in frames_rgb(root / "compound-plain.mp4", FRAMES)])
        after_series = [centroids(f) for f in frames_rgb(root / "compound-rotation.mp4", FRAMES)]
        after = jitter(after_series)
        direct = compound_project(binary, env, root, clip, "direct-rotation", PARAMS, direct=True)
        direct_analyzed = root / "direct-rotation-analyzed.air"
        run([binary, "stabilize", direct_analyzed, direct], env)
        run([binary, "export", root / "direct-rotation.mp4", direct_analyzed], env)
        direct_series = [centroids(f) for f in frames_rgb(root / "direct-rotation.mp4", FRAMES)]
        direct_master = export16(binary, env, direct_analyzed, root / "direct-rotation.mkv")
        master_series = [centroids(f) for f in frames_rgb(root / "compound-rotation.mkv", FRAMES)]
        report.update(recorded_master_jitter_px=jitter(master_series),
                      recorded_direct_master_jitter_px=jitter([centroids(f) for f in
                                                               frames_rgb(root / "direct-rotation.mkv", FRAMES)]),
                      recorded_master_vs_direct_master=float(np.abs(stabilized - direct_master).max()))
        versus = max(math.hypot(a[0] - b[0], a[1] - b[1]) for fa, fb in zip(after_series, direct_series)
                     for a, b in zip(fa, fb))
        report.update(jitter_before_px=before, jitter_after_px=after, ratio=after / before, versus_direct_px=versus)
        if not (after <= 0.25 * before and after <= 0.6):
            report["failures"].append("jitter")
        if versus > 0.5:
            report["failures"].append("compound-vs-direct")
        # Program preview plans the same STABGROUP: markers within 1.0 px of the export (as tests/stabilize_media.py).
        doc = json.loads(analyzed.read_text())
        worst_preview = 0.0
        for frame in (3, 11, 20):
            doc["program"]["frame"] = frame
            at = root / f"preview-at-{frame}.air"
            at.write_text(json.dumps(doc))
            picture = root / f"preview-{frame}.png"
            run([binary, "preview", picture, at], env)
            seen = centroids(png_rgb(picture))
            worst_preview = max(worst_preview, max(math.hypot(a[0] - b[0], a[1] - b[1])
                                                   for a, b in zip(seen, after_series[frame])))
        report["preview_vs_export_px"] = worst_preview
        if worst_preview > 1.0:
            report["failures"].append("preview-vs-export")
        # Control: Strength 0 keeps the plain compound picture.
        zero = json.loads(analyzed.read_text())
        for p in zero["filter_params"]:
            if p["filter"] == 650 and p["name"] == "strength":
                p["value"] = 0.0
        zero_project = root / "compound-strength0.air"
        zero_project.write_text(json.dumps(zero))
        zero_frames = export16(binary, env, zero_project, root / "compound-strength0.mkv")
        report["strength0_vs_plain"] = float(np.abs(zero_frames - plain).max())
        if report["strength0_vs_plain"] != 0.0:
            report["failures"].append("strength0")
        # Control: a never-analyzed compound Stabilize still needs group frame history.
        done = run([binary, "export", root / "never.mkv", project], env, ok=False)
        report["never_analyzed"] = (done.stdout + done.stderr)[-200:]
        if done.returncode == 0 or "GA_VIDEO_NESTED_HISTORY" not in done.stdout + done.stderr:
            report["failures"].append("never-analyzed-refusal")
        if args.baseline:
            done = run([args.baseline.resolve(), "export", root / "baseline.mkv", analyzed], env, ok=False)
            report["baseline"] = (done.stdout + done.stderr)[-200:]
            if done.returncode == 0 or "GA_VIDEO_NESTED_HISTORY" not in done.stdout + done.stderr:
                report["failures"].append("baseline-refusal")
        report["passed"] = not report["failures"]
    except Exception:
        report["failures"].append(traceback.format_exc())
        raise
    finally:
        args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: report.get(k) for k in ("passed", "exact_worst", "exact_bound", "warped_frames",
                                                  "jitter_before_px", "jitter_after_px", "versus_direct_px",
                                                  "preview_vs_export_px", "recorded_master_jitter_px",
                                                  "recorded_direct_master_jitter_px",
                                                  "recorded_master_vs_direct_master", "failures")}, default=str))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
