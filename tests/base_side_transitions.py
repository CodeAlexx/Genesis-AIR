"""Bottom-lane seams whose sides carry Blend, Size & Position (including rotation),
Chroma key or animated opacity.

Each side is composed against a transparent lower picture, weighted by the
transition kind and flattened onto black, exactly as an upper seam over a
transparent gap. The reference is the authored side geometry/colour math from
upper_transition_media/upper_transition_protocol plus an independent rotated
placement; no Genesis render is used as a reference. Before lane D's change the
renderer refused these seams; --expect-refusal records that baseline explicitly.
"""
import argparse
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import traceback

import numpy as np

from media_runtime import tool
from upper_transition_media import KINDS, document, prepared, reference, run, side_graph, source_rgb, parameter
from upper_transition_protocol import expected, over


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


ROTATION = {1: (0.125, 0.25, 0.625, 0.5, -20.0), 2: (0.375, 0.125, 0.5, 0.75, 30.0)}


def rotated_side(which):
    """Compound-mode placement (k_pip): inverse-rotated nearest sample, alpha 0 outside.

    Returns (rgba, ambiguous) where ambiguous marks pixels whose placement decision
    or nearest texel lies within float rounding of a boundary."""
    x0, y0, w, h, degrees = ROTATION[which]
    rgb = source_rgb(which).astype(float) / 255
    alpha = np.full((64, 64, 1), 1.0)
    pic = np.concatenate((rgb, alpha), axis=-1)
    y, x = np.mgrid[:64, :64].astype(float)
    cx, cy = (x0 + w * .5) * 64, (y0 + h * .5) * 64
    rad = -degrees * 0.01745329252
    cs, sn = math.cos(rad), math.sin(rad)
    fx = (cx + (x - cx) * cs - (y - cy) * sn) / 64
    fy = (cy + (x - cx) * sn + (y - cy) * cs) / 64
    inside = (fx >= x0) & (fx < x0 + w) & (fy >= y0) & (fy < y0 + h)
    ux, uy = (fx - x0) / w * 64, (fy - y0) / h * 64
    sx, sy = np.clip(np.floor(ux).astype(int), 0, 63), np.clip(np.floor(uy).astype(int), 0, 63)
    out = pic[sy, sx]
    out[~inside] = 0
    ambiguous = (np.abs(fx - x0) < 1e-4) | (np.abs(fx - x0 - w) < 1e-4) | (np.abs(fy - y0) < 1e-4) | \
        (np.abs(fy - y0 - h) < 1e-4) | (np.abs(ux - np.round(ux)) < 1e-3) | (np.abs(uy - np.round(uy)) < 1e-3)
    return out, ambiguous


def rotated_reference(code, frame):
    b = np.zeros((64, 64, 4))
    o, oa = rotated_side(1)
    i, ia = rotated_side(2)
    if frame < 9:
        want, amb = over(b, o, 0), oa
    elif frame >= 15:
        want, amb = over(b, i, 0), ia
    elif code == 7:
        # Dissolve threshold uses the outgoing side luma with the editor's parameter 4.
        q = np.clip(((frame - 9) / 6 * 1.25 - (o[..., :3] * [.299, .587, .114]).sum(-1)) * 4, 0, 1)[..., None]
        a, z = over(b, o, 0), over(b, i, 0)
        aa, za = a[..., 3:4] * (1 - q), z[..., 3:4] * q
        coverage = aa + za
        want = np.concatenate(((a[..., :3] * aa + z[..., :3] * za) / np.maximum(coverage, 1e-30), coverage), -1)
        amb = oa | ia
    else:
        want = expected(b, o, i, code, (frame - 9) / 6, 0, 0)
        amb = oa | ia
        if code in (5, 6):
            amb = oa | ia | shifted_ambiguity(code, (frame - 9) / 6, ia)
    want = want.copy()
    want[..., :3] *= want[..., 3:4]
    want[..., 3] = 1
    return np.floor(np.clip(want, 0, 1) * 255 + .5).astype(np.int16), amb


def shifted_ambiguity(code, t, ia):
    y, x = np.mgrid[:64, :64]
    if code == 5:
        sx = np.trunc(x - (1 - t) * 64 + .5).astype(int)
        sy = y
    else:
        scale = .25 + .75 * t
        sx = np.trunc(32 + (x - 32) / scale + .5).astype(int)
        sy = np.trunc(32 + (y - 32) / scale + .5).astype(int)
    return ia[np.clip(sy, 0, 63), np.clip(sx, 0, 63)]


def rotated_graph(doc):
    for clip, which in ((80, 1), (81, 2)):
        x0, y0, w, h, degrees = ROTATION[which]
        parameter(doc, clip, 'size_position', dict(x=x0, y=y0, w=w, h=h, rotation=degrees))


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--binary', required=True)
    p.add_argument('--worker', required=True)
    p.add_argument('--report', required=True)
    p.add_argument('--previews', action='store_true',
                   help='also compare fitted Program previews with the master at frames 9, 12 and 14')
    p.add_argument('--expect-refusal', action='store_true',
                   help='record that a baseline binary refuses every bottom seam case')
    args = p.parse_args()
    report_path = Path(args.report).resolve()
    assert not report_path.exists(), report_path
    out = report_path.with_suffix('')
    out.mkdir(parents=True, exist_ok=False)
    app, worker = Path(args.binary).resolve(), Path(args.worker).resolve()
    env = dict(os.environ, GENESIS_GCOMPOSE=str(worker), GENESIS_SCRATCH=str(out / 'scratch'))
    env.pop('GENESIS_FAKE_PROVIDER', None)
    ffmpeg = tool(worker, 'ffmpeg')
    report = dict(schema='genesis.base_side_transitions.v1', passed=False, binary_sha256=sha(app),
                  worker_sha256=sha(worker), cases=[], frames=0, values=0, threshold_rgb8=3,
                  maximum_error=0, ambiguous_pixels=0, refused=[], failures=[],
                  independent_reference='Authored side geometry/colour/chroma/opacity-key math composed over a '
                  'transparent lower, kind weights and black flattening; rotated placement inverse-mapped '
                  'independently. No Genesis reference renders.')
    try:
        paths = []
        for which in range(3):
            raw = out / f'authored-{which}.rgb'
            media = out / f'authored-{which}.mkv'
            raw.write_bytes(source_rgb(which).tobytes() * 36)
            run([ffmpeg, '-nostdin', '-v', 'error', '-f', 'rawvideo', '-pixel_format', 'rgb24', '-video_size',
                 '64x64', '-framerate', '30', '-i', raw, '-frames:v', '36', '-c:v', 'ffv1', '-pix_fmt', 'bgr0',
                 media])
            paths.append(media)
        base = document(paths)
        # No lower picture at all: the authored seam is the bottom visible lane.
        base['clips'] = [c for c in base['clips'] if c['id'] != 82]
        cases = [(mode, kind, code) for mode in ('operators', 'ordered-keys', 'rotated')
                 for code, kind in enumerate(KINDS)]
        for mode, kind, code in cases:
            doc = copy.deepcopy(base)
            doc['names'] = [kind]
            if mode == 'rotated':
                rotated_graph(doc)
            else:
                side_graph(doc, mode)
            project = out / f'{mode}-{kind}.air'
            project.write_text(json.dumps(doc, ensure_ascii=False), encoding='utf-8')
            movie = project.with_suffix('.mkv')
            done = subprocess.run([str(app), 'export', str(movie), str(project)], env=env, capture_output=True,
                                  timeout=120)
            if args.expect_refusal:
                assert done.returncode != 0 and not movie.exists(), (mode, kind, done.returncode)
                report['refused'].append(dict(mode=mode, kind=kind, exit=done.returncode,
                                              stdout=done.stdout.decode(errors='replace')[-300:]))
                continue
            assert done.returncode == 0, (mode, kind, done.stdout[-2000:], done.stderr[-2000:])
            raw = run([ffmpeg, '-nostdin', '-v', 'error', '-i', movie, '-an', '-f', 'rawvideo', '-pix_fmt', 'rgba',
                       'pipe:1'])
            actual = np.frombuffer(raw, np.uint8).reshape(24, 64, 64, 4)
            worst = 0
            ambiguous_total = 0
            for frame in range(24):
                if mode == 'rotated':
                    want, amb = rotated_reference(code, frame)
                else:
                    want, amb = reference(mode, 'none', code, frame), np.zeros((64, 64), bool)
                error = np.abs(actual[frame].astype(np.int16) - want).max(axis=-1)
                error[amb] = 0
                ambiguous_total += int(amb.sum())
                frame_worst = int(error.max())
                assert frame_worst <= 3, (mode, kind, frame, frame_worst,
                                          np.unravel_index(int(error.argmax()), error.shape))
                worst = max(worst, frame_worst)
                report['frames'] += 1
                report['values'] += actual[frame].size
            if args.previews and kind in ('crossfade', 'zoom', 'dissolve'):
                from PIL import Image
                from preview_fit import fitted
                for frame in (9, 12, 14):
                    doc['program']['frame'] = frame
                    project.write_text(json.dumps(doc, ensure_ascii=False), encoding='utf-8')
                    png = out / f'{mode}-{kind}-{frame}.png'
                    run([app, 'preview', png, project], env)
                    with Image.open(png) as pic:
                        assert pic.size == (640, 360)
                        shown = pic.convert('RGBA').tobytes()
                    fit = fitted(actual[frame].tobytes(), 64, 64, 640, 360)
                    preview_error = max(abs(a - b) for a, b in zip(shown, fit))
                    assert preview_error <= 2, (mode, kind, frame, preview_error)
                    report['previews'] = report.get('previews', 0) + 1
            report['maximum_error'] = max(report['maximum_error'], worst)
            report['ambiguous_pixels'] += ambiguous_total
            report['cases'].append(dict(mode=mode, kind=kind, maximum_error=worst, ambiguous_pixels=ambiguous_total,
                                        project_sha256=sha(project), movie_sha256=sha(movie)))
        if args.expect_refusal:
            assert len(report['refused']) == len(cases)
        report.update(passed=True, authored_media=[dict(path=q.name, sha256=sha(q)) for q in paths])
    except Exception:
        report['failures'].append(traceback.format_exc())
        raise
    finally:
        with report_path.open('x', encoding='utf-8') as f:
            f.write(json.dumps(report, indent=2) + '\n')
    print(json.dumps({k: report[k] for k in ('passed', 'frames', 'maximum_error', 'ambiguous_pixels')} |
                     dict(cases=len(report['cases']), refused=len(report['refused']))))


if __name__ == '__main__':
    main()
