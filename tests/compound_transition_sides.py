"""Direct compound clips as both sides of bottom and upper seams, all eleven kinds.

Each side is a nested sequence holding one authored lossless picture. Expected
pixels come from the authored pictures, the transition kind weights and the
per-side straight-alpha composition (upper_transition_protocol.expected); no
Genesis render is a reference. A one-frame-shifted progress must fail the same
frame (discrimination control).
"""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import traceback

import numpy as np

from media_runtime import tool
from upper_transition_media import KINDS, run
from upper_transition_protocol import expected, over

W, H = 64, 48


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def pattern(which):
    y, x = np.mgrid[:H, :W]
    if which == 0:
        rgb = np.stack(((x * 4 + 20) % 256, (y * 5 + 30) % 256, ((x + y) * 3) % 256), -1)
    elif which == 1:
        rgb = np.stack(((x * 3 + y) % 200 + 40, np.full_like(x, 70), (y * 4) % 200 + 30), -1)
    else:
        rgb = np.stack((np.full_like(x, 30), (x * 2 + y * 3) % 220 + 20, (x * 5) % 230 + 10), -1)
    return rgb.astype(np.uint8)


def track(ident, owner, order):
    return dict(id=ident, owner=owner, kind=0, name=f"V{ident}", order=order, hidden=False, muted=False,
                locked=False, solo=False, gain=1, pan=0, height=54)


def clip(ident, owner, lane, source=0, nested=0, start=0, length=12, source_in=0):
    return dict(id=ident, owner=owner, source=source, nested=nested, source_in=source_in, length=length,
                start=start, track=lane, group=0, enabled=True, selected=False, fade_in=0, fade_out=0, gain=1,
                pan=0, speed=1, reverse=False, streams=1)


def document(paths, kind, upper):
    sources = [dict(id=70 + i, path=str(p), name=p.name, bin=1, frames=36, fps=30, width=W, height=H,
                    has_video=True, has_audio=False, audio_rate=0, audio_channels=0, online=True)
               for i, p in enumerate(paths)]
    lane = 4 if upper else 3
    clips = [clip(40, 10, 11, source=70, length=36), clip(41, 20, 21, source=71, length=36),
             clip(30, 2, lane, nested=10, start=0, length=12), clip(31, 2, lane, nested=20, start=12, length=12,
                                                                    source_in=12)]
    if upper:
        clips.append(clip(32, 2, 3, source=72, length=24))
    return dict(schema="air.editor.project", revision=2, active=2, source_bounds=0, monitor_source=70, next_id=100,
                program=dict(playing=False, frame=11, mark_in=-1, mark_out=-1, rate=1, looping=False),
                monitor=dict(playing=False, frame=0, mark_in=-1, mark_out=-1, rate=1, looping=False),
                bins=[dict(id=1, name="Media", parent=0)],
                sequences=[dict(id=2, name="Parent", fps=30, width=W, height=H),
                           dict(id=10, name="Outgoing", fps=30, width=W, height=H),
                           dict(id=20, name="Incoming", fps=30, width=W, height=H)],
                sources=sources, tracks=[track(3, 2, 0), track(4, 2, 1), track(11, 10, 0), track(21, 20, 0)],
                clips=clips, transitions=[dict(id=50, owner=2, track=lane, center=12, duration=6, kind=1)],
                keys=[], markers=[], subtitles=[], filters=[], filter_params=[], filter_text_params=[],
                names=[kind])


def ties(code, frame):
    """Pixels exactly on a hard mask threshold (iris radius, clock angle, barn-door edge):
    the compositor's float32/relaxed-math comparison may resolve them either way."""
    if code not in (8, 9, 10) or not 9 <= frame < 15:
        return np.zeros((H, W), bool)
    t = (frame - 9) / 6
    y, x = np.mgrid[:H, :W]
    nx, ny = x / W - 0.5, y / H - 0.5
    if code == 8:
        metric, limit = np.hypot(nx, ny), t * 0.72
    elif code == 9:
        metric, limit = (np.arctan2(nx, -ny) + np.pi) / (2 * np.pi), t
    else:
        metric, limit = np.abs(nx), t * 0.5
    return np.abs(metric - limit) < 1e-6


def reference(code, frame, upper, shift=0.0):
    a = np.concatenate((pattern(0) / 255.0, np.ones((H, W, 1))), -1)
    b = np.concatenate((pattern(1) / 255.0, np.ones((H, W, 1))), -1)
    lower = np.concatenate((pattern(2) / 255.0, np.ones((H, W, 1))), -1) if upper else np.zeros((H, W, 4))
    if frame < 9:
        want = over(lower, a, 0)
    elif frame >= 15:
        want = over(lower, b, 0)
    else:
        t = min(1.0, max(0.0, (frame - 9) / 6 + shift))
        if code == 7:
            q = np.clip((t * 1.25 - (a[..., :3] * [.299, .587, .114]).sum(-1)) * 4, 0, 1)[..., None]
            o, z = over(lower, a, 0), over(lower, b, 0)
            oa, za = o[..., 3:4] * (1 - q), z[..., 3:4] * q
            want = np.concatenate(((o[..., :3] * oa + z[..., :3] * za) / np.maximum(oa + za, 1e-30), oa + za), -1)
        else:
            want = expected(lower, a, b, code, t, 0, 0)
    want = want.copy()
    want[..., :3] *= want[..., 3:4]
    return np.floor(np.clip(want[..., :3], 0, 1) * 255 + .5).astype(np.int16)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--binary', required=True)
    p.add_argument('--worker', required=True)
    p.add_argument('--report', required=True)
    args = p.parse_args()
    report_path = Path(args.report).resolve()
    assert not report_path.exists(), report_path
    out = report_path.with_suffix('')
    out.mkdir(parents=True, exist_ok=False)
    app, worker = Path(args.binary).resolve(), Path(args.worker).resolve()
    env = dict(os.environ, GENESIS_GCOMPOSE=str(worker), GENESIS_SCRATCH=str(out / 'scratch'))
    env.pop('GENESIS_FAKE_PROVIDER', None)
    ffmpeg = tool(worker, 'ffmpeg')
    report = dict(schema='genesis.compound_transition_sides.v1', passed=False, binary_sha256=sha(app),
                  worker_sha256=sha(worker), cases=[], frames=0, threshold_rgb8=3, maximum_error=0,
                  minimum_shift_control=None, failures=[])
    try:
        paths = []
        for which in range(3):
            raw = out / f'side-{which}.rgb48'
            media = out / f'side-{which}.mkv'
            raw.write_bytes((pattern(which).astype('<u2') * 257).tobytes() * 36)
            run([ffmpeg, '-nostdin', '-v', 'error', '-f', 'rawvideo', '-pixel_format', 'rgb48le', '-video_size',
                 f'{W}x{H}', '-framerate', '30', '-i', raw, '-c:v', 'ffv1', '-level', '3', '-pix_fmt', 'gbrp16le',
                 media])
            raw.unlink()
            paths.append(media)
        controls = []
        for upper in (False, True):
            for code, kind in enumerate(KINDS):
                project = out / f"{'upper' if upper else 'bottom'}-{kind}.air"
                project.write_text(json.dumps(document(paths, kind, upper)), encoding='utf-8')
                movie = project.with_suffix('.mkv')
                run([app, 'export', movie, project], env)
                raw = run([ffmpeg, '-nostdin', '-v', 'error', '-i', movie, '-an', '-f', 'rawvideo', '-pix_fmt',
                           'rgb24', 'pipe:1'])
                actual = np.frombuffer(raw, np.uint8).reshape(24, H, W, 3).astype(np.int16)
                worst, control = 0, None
                for frame in range(24):
                    tie = ties(code, frame)
                    per_pixel = np.abs(actual[frame] - reference(code, frame, upper)).max(-1)
                    if tie.any():
                        # Either whole side is accepted on an exact threshold tie.
                        a = np.abs(actual[frame] - reference(code, 8, upper)).max(-1)
                        b = np.abs(actual[frame] - reference(code, 15, upper)).max(-1)
                        per_pixel = np.where(tie, np.minimum(np.minimum(a, b), per_pixel), per_pixel)
                        report['tie_pixels'] = report.get('tie_pixels', 0) + int(tie.sum())
                    error = int(per_pixel.max())
                    assert error <= 3, (upper, kind, frame, error)
                    worst = max(worst, error)
                    report['frames'] += 1
                    if 9 < frame < 14:
                        shifted = int(np.abs(actual[frame] - reference(code, frame, upper, 1 / 6)).max())
                        control = shifted if control is None else min(control, shifted)
                assert control is not None and control > 3, (upper, kind, control)
                controls.append(control)
                report['maximum_error'] = max(report['maximum_error'], worst)
                report['cases'].append(dict(seam='upper' if upper else 'bottom', kind=kind, maximum_error=worst,
                                            shifted_progress_control=control, movie_sha256=sha(movie)))
        report['minimum_shift_control'] = min(controls)
        report['passed'] = True
    except Exception:
        report['failures'].append(traceback.format_exc())
        raise
    finally:
        with report_path.open('x', encoding='utf-8') as f:
            f.write(json.dumps(report, indent=2) + '\n')
    print(json.dumps(dict(passed=report['passed'], cases=len(report['cases']), frames=report['frames'],
                          maximum_error=report['maximum_error'], minimum_shift_control=report['minimum_shift_control'])))


if __name__ == '__main__':
    main()
