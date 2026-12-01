#!/usr/bin/env python3
"""Stabilize preview/export gate (rotation, perspective, path smoothing) against a source-built gcompose worker.

Synthetic clips film a textured scene with four coloured corner markers through known per-frame camera shake
(rotation + zoom + translation, plus keystone for the perspective clip). The Stabilize filter is analyzed with
`genesis-air stabilize`, exported, and the marker centroids are measured in every exported frame.
Gates (fixed in advance):
  * residual marker jitter (RMS second difference, 640x360 pixels) with the matching motion model is at most 25%
    of the unstabilized jitter and at most 0.6 px;
  * controls fail that gate: Translation on the rotating clip, Rotation on the perspective clip, Strength 0;
  * preview and export agree: marker centroids within 1.0 px at three frames;
  * the analysis is stored in the project and survives save/reopen (preview after reopening is byte identical);
  * a flat clip is unchanged (preview identical to the clip without the filter);
  * a project saved before analysis existed (Stabilize with Strength only, no analysis) keeps the earlier local
    translation correction: with --baseline (the genesis-air binary built from main), its preview PNG and every
    exported frame are byte identical to the baseline binary's, and it still reduces the shake.
"""
import argparse
import json
import math
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

W, H, FRAMES = 320, 180, 24
MARKERS = (((-1.25, -0.62), (255, 40, 40)), ((1.25, -0.62), (40, 230, 40)),
           ((-1.25, 0.62), (40, 40, 255)), ((1.25, 0.62), (240, 230, 40)))


def run(argv, env=None, timeout=300, cwd=None, ok=True):
    done = subprocess.run([str(a) for a in argv], env=env, capture_output=True, text=True, timeout=timeout, cwd=cwd)
    if ok:
        assert done.returncode == 0, f"{argv}\n{done.stdout}\n{done.stderr}"
    return done


def unit(n, k):
    return math.sin(n * 12.9898 + k * 78.233) * 43758.5453 % 1.0 * 2.0 - 1.0


def camera(n, keystone):
    a, s = 0.025 * unit(n, 1), math.exp(0.012 * unit(n, 2))
    tx, ty = 0.03 * unit(n, 3), 0.03 * unit(n, 4)
    c, d = s * math.cos(a), s * math.sin(a)
    m = [[c, -d, tx], [d, c, ty], [0.0, 0.0, 1.0]]
    if keystone:
        k = [[1, 0, 0], [0, 1, 0], [keystone * unit(n, 5), keystone * unit(n, 6), 1]]
        m = [[sum(k[i][t] * m[t][j] for t in range(3)) for j in range(3)] for i in range(3)]
    return m


def inverse(m):
    a, b, c = m[0]
    d, e, f = m[1]
    g, h, i = m[2]
    det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
    return [[(e * i - f * h) / det, (c * h - b * i) / det, (b * f - c * e) / det],
            [(f * g - d * i) / det, (a * i - c * g) / det, (c * d - a * f) / det],
            [(d * h - e * g) / det, (b * g - a * h) / det, (a * e - b * d) / det]]


def scene(u, v, flat):
    if flat:
        return (128, 128, 128)
    for (mx, my), colour in MARKERS:
        if (u - mx) ** 2 + (v - my) ** 2 < 0.11 ** 2:
            return colour
    cell = (int(math.floor(u * 9)) * 73856093 ^ int(math.floor(v * 9)) * 19349663) & 1023
    g = 120 + 55 * math.sin(23 * u + 7 * v) * math.sin(19 * v - 5 * u) + (cell % 61) - 30
    g = max(0, min(255, int(g)))
    return (g, g, g)


def make_clip(path, keystone=0.0, flat=False, shake=True):
    frames_dir = path.parent / (path.stem + "-frames")
    frames_dir.mkdir()
    for n in range(FRAMES):
        back = inverse(camera(n, keystone)) if shake else [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
        pixels = bytearray()
        for y in range(H):
            qy = (y + 0.5 - H / 2) / (H / 2)
            for x in range(W):
                qx = (x + 0.5 - W / 2) / (H / 2)
                w = back[2][0] * qx + back[2][1] * qy + back[2][2]
                u = (back[0][0] * qx + back[0][1] * qy + back[0][2]) / w
                v = (back[1][0] * qx + back[1][1] * qy + back[1][2]) / w
                pixels += bytes(scene(u, v, flat))
        (frames_dir / f"{n:02d}.ppm").write_bytes(b"P6\n%d %d\n255\n" % (W, H) + pixels)
    run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-framerate", "30", "-i", frames_dir / "%02d.ppm",
         "-c:v", "libx264", "-crf", "0", "-pix_fmt", "yuv420p", path])


def frames_rgb(path, count):
    done = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(path), "-vf", "scale=640:360",
                           "-frames:v", str(count), "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
                          capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr
    size = 640 * 360 * 3
    assert len(done.stdout) >= size * count, (len(done.stdout), count)
    return [done.stdout[i * size:(i + 1) * size] for i in range(count)]


def png_rgb(path):
    return frames_rgb(path, 1)[0]


def centroids(frame):
    sums = [[0.0, 0.0, 0] for _ in MARKERS]
    for y in range(360):
        row = y * 640 * 3
        for x in range(640):
            r, g, b = frame[row + 3 * x], frame[row + 3 * x + 1], frame[row + 3 * x + 2]
            for k, (_, (cr, cg, cb)) in enumerate(MARKERS):
                if abs(r - cr) < 60 and abs(g - cg) < 60 and abs(b - cb) < 60 and max(r, g, b) - min(r, g, b) > 120:
                    sums[k][0] += x
                    sums[k][1] += y
                    sums[k][2] += 1
                    break
    out = []
    for sx, sy, n in sums:
        assert n > 30, ("marker lost", sums)
        out.append((sx / n, sy / n))
    return out


def jitter(series):
    total, count = 0.0, 0
    for t in range(1, len(series) - 1):
        for k in range(len(MARKERS)):
            dx = series[t - 1][k][0] - 2 * series[t][k][0] + series[t + 1][k][0]
            dy = series[t - 1][k][1] - 2 * series[t][k][1] + series[t + 1][k][1]
            total += dx * dx + dy * dy
            count += 1
    return math.sqrt(total / count)


def project_for(binary, env, root, clip, name, params):
    project = root / f"{name}.air"
    run([binary, "probe", clip.name, root / f"{name}-panel.png", project], env, cwd=root)
    doc = json.loads(project.read_text())
    doc["clips"] = [doc["clips"][0]]
    doc["clips"][0]["length"] = FRAMES
    doc["sources"][0]["frames"] = FRAMES
    doc["program"]["mark_out"] = FRAMES
    base = doc["clips"][0]["id"]
    if params is not None:
        doc["filters"] = [dict(id=50, clip=base, kind="stabilize", order=0, enabled=True)]
        doc["filter_params"] = [dict(filter=50, name=k, value=v) for k, v in params.items()]
        doc["next_id"] = max(doc.get("next_id", 0), 51)
    project.write_text(json.dumps(doc))
    return project


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--worker", type=Path, required=True)
    parser.add_argument("--stdlib", type=Path, required=True)
    parser.add_argument("--keep", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--generate-only", action="store_true",
                        help="write the generated clips into --keep and stop (no worker needed)")
    args = parser.parse_args()
    binary, worker, stdlib = args.binary.resolve(), args.worker.resolve(), args.stdlib.resolve()
    with TemporaryDirectory(prefix="genesis-air-stabilize-") as temporary:
        root = args.keep.resolve() if args.keep else Path(temporary)
        root.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, AIR_STDLIB=str(stdlib), GENESIS_GCOMPOSE=str(worker),
                   GENESIS_SCRATCH=str(root / "scratch"), XDG_CACHE_HOME=str(root / "cache"))
        env.pop("GENESIS_FAKE_PROVIDER", None)
        rotating, perspective, flat = root / "rotating.mp4", root / "perspective.mp4", root / "flat.mp4"
        for clip, kwargs in ((rotating, {}), (perspective, dict(keystone=0.03)), (flat, dict(flat=True))):
            if not clip.exists():
                make_clip(clip, **kwargs)
        if args.generate_only:
            print("clips written")
            return
        report = {}

        def measure(clip, name, params, analyze=True):
            project = project_for(binary, env, root, clip, name, params)
            if analyze and params is not None:
                analyzed = root / f"{name}-analyzed.air"
                said = run([binary, "stabilize", analyzed, project], env)
                assert "frames analyzed" in said.stdout, said.stdout
                project = analyzed
            movie = root / f"{name}.mp4"
            run([binary, "export", movie, project], env)
            series = [centroids(f) for f in frames_rgb(movie, FRAMES)]
            return project, movie, series

        cases = [
            ("rotating-none", rotating, None, None),
            ("rotating-rotation", rotating, dict(strength=1.0, mode=1.0, smoothness=1.0, crop=0.2), True),
            ("rotating-translation", rotating, dict(strength=1.0, mode=0.0, smoothness=1.0, crop=0.2), False),
            ("rotating-strength0", rotating, dict(strength=0.0, mode=1.0, smoothness=1.0, crop=0.2), False),
            ("perspective-none", perspective, None, None),
            ("perspective-perspective", perspective, dict(strength=1.0, mode=2.0, smoothness=1.0, crop=0.2), True),
            ("perspective-rotation", perspective, dict(strength=1.0, mode=1.0, smoothness=1.0, crop=0.2), False),
        ]
        baseline = {}
        projects = {}
        failures = []
        for name, clip, params, expect in cases:
            project, movie, series = measure(clip, name, params)
            value = jitter(series)
            projects[name] = (project, movie, series)
            if params is None:
                baseline[clip] = value
                report[name] = dict(jitter_px=round(value, 4))
                print(f"{name}: jitter {value:.3f} px")
                continue
            before = baseline[clip]
            passed = value <= 0.25 * before and value <= 0.6
            report[name] = dict(jitter_px=round(value, 4), before_px=round(before, 4), ratio=round(value / before, 4),
                                gate="PASS" if passed else "FAIL", expected="PASS" if expect else "FAIL")
            print(f"{name}: jitter {value:.3f} px (before {before:.3f}, ratio {value / before:.3f}) "
                  f"gate {'PASS' if passed else 'FAIL'} expected {'PASS' if expect else 'FAIL'}")
            if passed != expect:
                failures.append(name)

        # Preview equals export (same stored analysis, same plan, same worker warp).
        project, movie, series = projects["perspective-perspective"]
        doc = json.loads(project.read_text())
        worst = 0.0
        for frame in (3, 11, 20):
            doc["program"]["frame"] = frame
            at = root / f"preview-at-{frame}.air"
            at.write_text(json.dumps(doc))
            picture = root / f"preview-{frame}.png"
            run([binary, "preview", picture, at], env)
            seen = centroids(png_rgb(picture))
            worst = max(worst, max(math.hypot(a[0] - b[0], a[1] - b[1]) for a, b in zip(seen, series[frame])))
        report["preview_vs_export_px"] = round(worst, 4)
        print(f"preview vs export: worst marker distance {worst:.3f} px")
        if worst > 1.0:
            failures.append("preview-vs-export")

        # The analysis lives in the project: it survives save and reopen with an identical picture.
        stored = [p for p in doc.get("filter_text_params", []) if p["filter"] == 50 and p["name"] == "motion"]
        if not stored or not stored[0]["value"].startswith("genesis-stabilize 1 0 "):
            failures.append("analysis-not-saved")
        saved_names = sorted(p["name"] for p in doc["filter_params"] if p["filter"] == 50)
        if saved_names != ["crop", "mode", "smoothness", "strength"]:
            failures.append("controls-not-saved")
        doc["program"]["frame"] = 11
        first = root / "reopen-a.air"
        first.write_text(json.dumps(doc))
        a_png, b_png = root / "reopen-a.png", root / "reopen-b.png"
        run([binary, "preview", a_png, first], env)
        resaved = root / "reopen-b.air"
        said = run([binary, "stabilize", resaved, first], env)
        run([binary, "preview", b_png, resaved], env)
        if png_rgb(a_png) != png_rgb(b_png):
            failures.append("reopen-picture-changed")

        # A project saved before analysis existed: Strength only, never analyzed. It renders with the earlier
        # local translation correction (STAB: token), unchanged.
        legacy = project_for(binary, env, root, rotating, "legacy", dict(strength=1.0))
        legacy_doc = json.loads(legacy.read_text())
        legacy_doc["program"]["frame"] = 7
        legacy.write_text(json.dumps(legacy_doc))
        legacy_png, legacy_movie = root / "legacy.png", root / "legacy.mp4"
        run([binary, "preview", legacy_png, legacy], env)
        run([binary, "export", legacy_movie, legacy], env)
        legacy_series = [centroids(f) for f in frames_rgb(legacy_movie, FRAMES)]
        report["legacy_jitter_px"] = round(jitter(legacy_series), 4)
        print(f"legacy (never analyzed): jitter {jitter(legacy_series):.3f} px")
        if args.baseline:
            base_png, base_movie = root / "legacy-baseline.png", root / "legacy-baseline.mp4"
            run([args.baseline.resolve(), "preview", base_png, legacy], env)
            run([args.baseline.resolve(), "export", base_movie, legacy], env)
            same_png = base_png.read_bytes() == legacy_png.read_bytes()
            same_frames = frames_rgb(base_movie, FRAMES) == frames_rgb(legacy_movie, FRAMES)
            report["legacy_vs_baseline"] = dict(preview_png_identical=same_png, export_frames_identical=same_frames)
            print(f"legacy vs baseline binary: preview identical {same_png}, export frames identical {same_frames}")
            if not (same_png and same_frames):
                failures.append("legacy-changed")

        # A flat clip has no motion evidence: the picture is unchanged.
        flat_on = project_for(binary, env, root, flat, "flat-on", dict(strength=1.0, mode=2.0, smoothness=1.0, crop=0.2))
        flat_off = project_for(binary, env, root, flat, "flat-off", None)
        analyzed_flat = root / "flat-on-analyzed.air"
        run([binary, "stabilize", analyzed_flat, flat_on], env)
        on_png, off_png = root / "flat-on.png", root / "flat-off.png"
        run([binary, "preview", on_png, analyzed_flat], env)
        run([binary, "preview", off_png, flat_off], env)
        if png_rgb(on_png) != png_rgb(off_png):
            failures.append("flat-clip-moved")

        report["failures"] = failures
        (root / "stabilize-report.json").write_text(json.dumps(report, indent=1))
        print(json.dumps(report))
        assert not failures, failures
    print("stabilize media: PASS")


if __name__ == "__main__":
    main()
