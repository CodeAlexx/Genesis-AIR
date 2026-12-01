#!/usr/bin/env python3
"""Every exposed picture parameter, stack order and key curve against an independent model.

Phases (each writes its own JSON report):

  wire    No media worker. Walks the filter library and parameter schema exactly as
          src/chrome.ai builds them (tests/effect_wire.ai schema), authors projects for
          every video parameter at low/fallback/high/interior values, an unset value,
          and keyed curves in every interpolation mode, and checks the renderer's
          evaluated frame plan against the independent mapping in effect_reference.
  pixels  Needs the compositor (GPU; run under gpu-run.sh). One lossless master per
          parameter: one single-frame clip per authored value, decoded independently and
          compared with the numpy reference. Every case also proves discrimination: the
          reference for the neighbouring tested value must fail the same comparison.
  order   Needs the compositor. Noncommutative pairs in both stack orders against the
          sequential reference, plus the measured difference between the orders.
  curves  Needs the compositor. Keyed brightness in every interpolation mode across a
          13-frame master, against the independent MLT/AHEasing curve model.

Nothing in the reference calls Genesis or the compositor.
"""
import argparse
import copy
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import effect_reference as ref  # noqa: E402

W, H = 128, 96
TOL_MASTER = 3 / 65535
TOL_PREVIEW = 1.1 / 255
NEUTRAL_FIELDS = 109


def run(argv, env=None, timeout=180, check=True):
    done = subprocess.run([str(a) for a in argv], env=env, capture_output=True, timeout=timeout)
    if check:
        assert done.returncode == 0, (argv, done.stdout[-3000:], done.stderr[-3000:])
    return done


# ---------------------------------------------------------------------------
# Fixtures

def base_pattern():
    """Gradient, saturated patches, texture and highlights; avoids glow luma ties."""
    img = np.zeros((H, W, 3), np.uint8)
    for x in range(W):
        v = 2 * x + (1 if 2 * x in (102, 204) else 0)  # no exact glow-threshold luma ties
        img[0:24, x] = (v, v, v)
        img[24:32, x] = (2 * x, 255 - 2 * x, (x * 5) % 256)
    patches = [(220, 30, 40), (30, 200, 60), (40, 60, 220), (230, 210, 40), (40, 210, 220),
               (210, 50, 200), (128, 128, 128), (225, 170, 140)]
    for i, colour in enumerate(patches):
        img[32:64, i * 16:(i + 1) * 16] = colour
        img[48:64, i * 16:(i + 1) * 16] = [c * 3 // 5 for c in colour]
    for y in range(64, 96):
        for x in range(W):
            checker = ((x // 4) + (y // 4)) % 2
            img[y, x] = (200, 190, 180) if checker else (40, 50, 60)
    img[72:76, 20:24] = (250, 250, 245)
    img[84:88, 90:96] = (255, 250, 240)
    return img


def over_pattern():
    """Green screen with a magenta-ish subject and a hue ramp for keying/blending."""
    img = np.zeros((H, W, 3), np.uint8)
    img[:, :] = (20, 220, 40)
    for y in range(24, 72):
        for x in range(40, 88):
            img[y, x] = (200, 60 + (x - 40) * 2, 120 + (y - 24))
    for x in range(W):
        img[80:96, x] = (x * 2, 128, 255 - x * 2)
        # Green toward grey and toward cyan/yellow: every key hue, tolerance and
        # softness value cuts somewhere through these ramps.
        img[72:76, x] = (20 + x, 220 - x * 3 // 4, 40 + x)
        img[76:80, x] = (20 + (x * 3) % 200, 220, 40 + (x * 7) % 200)
    img[0:12, :] = (90, 140, 200)
    return img


def guard_glow_ties(img):
    # Exact zero luma never exceeds a zero threshold on either side; only near
    # misses can flip with float32 rounding.
    lum = ref.luma(img.astype(np.float64) / 255.0)
    for step in range(0, 21):
        threshold = step * 0.05
        gap = np.abs(lum - threshold)
        assert not ((gap < 1e-5) & ~((lum == 0) & (threshold == 0))).any(), ("fixture luma tie", threshold)


def write_media(ffmpeg, frames, path, fps="30"):
    """Lossless 16-bit planar RGB (v8 * 257): the media path decodes it exactly."""
    raw = path.with_suffix(".rgb48")
    payload = b"".join((np.ascontiguousarray(f).astype("<u2") * 257).tobytes() for f in frames)
    raw.write_bytes(payload)
    run([ffmpeg, "-nostdin", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb48le", "-s", f"{W}x{H}",
         "-r", fps, "-i", raw, "-c:v", "ffv1", "-level", "3", "-pix_fmt", "gbrp16le", path])
    raw.unlink()
    decoded = run([ffmpeg, "-nostdin", "-v", "error", "-i", path, "-f", "rawvideo", "-pix_fmt", "rgb48le",
                   "pipe:1"]).stdout
    assert decoded == payload, "independent decode must preserve every authored 16-bit code"


def write_cube(path, n=5):
    """A non-separable LUT: channels rotate and the middle is lifted."""
    lut = np.zeros((n, n, n, 3))
    lines = ["LUT_3D_SIZE %d" % n]
    for b in range(n):
        for g in range(n):
            for r in range(n):
                rr, gg, bb = r / (n - 1), g / (n - 1), b / (n - 1)
                out = (min(1, 0.1 + 0.8 * gg), min(1, 0.85 * bb + 0.15 * rr), min(1, rr ** 0.7))
                lut[b, g, r] = out
                lines.append("%.6f %.6f %.6f" % out)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return np.round(lut, 6)


# ---------------------------------------------------------------------------
# Schema and authored projects

def load_schema(client, env):
    out = run([client, "schema"], env).stdout.decode()
    kinds, params = {}, {}
    for line in out.splitlines():
        cells = line.split("\t")
        if cells[0] == "KIND":
            kinds[cells[1]] = cells[2]
            params[cells[1]] = []
        elif cells[0] == "PARAM":
            params[cells[1]].append(dict(name=cells[2], label=cells[3], low=float(cells[4]),
                                         high=float(cells[5]), step=float(cells[6]),
                                         fallback=float(cells[7]), keyable=cells[8] == "keyable"))
    return kinds, params


class Projects:
    def __init__(self, template, base_source, over_source):
        self.template = template
        self.base_source = base_source
        self.over_source = over_source

    def document(self, cases, overlay=False, keys=(), frame=0, text_params=None):
        """cases: list of (kind, params dict or None for unset, extra filters)."""
        doc = copy.deepcopy(self.template)
        seq = doc["sequences"][0]
        seq.update(width=W, height=H, fps=30)
        video = [t for t in doc["tracks"] if t["owner"] == seq["id"] and t["kind"] == 0]
        video.sort(key=lambda t: t["order"])
        assert len(video) >= 2, "template needs two video lanes"
        v1, v2 = video[0]["id"], video[1]["id"]
        clip0 = doc["clips"][0]
        doc["clips"] = []
        doc["filters"], doc["filter_params"], doc["keys"] = [], [], []
        doc["filter_text_params"] = []
        doc["transitions"] = []
        next_id = 1000
        for index, case in enumerate(cases):
            stack = case if isinstance(case, list) else [case]
            base_id = next_id
            next_id += 1
            base = dict(clip0, id=base_id, source=self.base_source, source_in=0, length=1, start=index,
                        track=v1, fade_in=0, fade_out=0, speed=1, reverse=False, selected=False, group=0)
            doc["clips"].append(base)
            target = base_id
            if overlay:
                upper_id = next_id
                next_id += 1
                doc["clips"].append(dict(base, id=upper_id, source=self.over_source, track=v2))
                target = upper_id
            for order, (kind, params) in enumerate(stack):
                fid = next_id
                next_id += 1
                doc["filters"].append(dict(id=fid, clip=target, kind=kind, order=order, enabled=True))
                for name, value in (params or {}).items():
                    if isinstance(value, str):
                        doc["filter_text_params"].append(dict(filter=fid, name=name, value=value))
                    else:
                        doc["filter_params"].append(dict(filter=fid, name=name, value=value))
                for name, points in keys:
                    qualified = "filter.%d.%s.%s" % (fid, kind, name)
                    if qualified not in doc["names"]:
                        doc["names"].append(qualified)
                    for key_frame, value, interp in points:
                        doc["keys"].append(dict(clip=target, owner=seq["id"],
                                                param=doc["names"].index(qualified) + 1,
                                                frame=key_frame, value=value, interp=interp))
        doc["next_id"] = next_id + 1
        doc["program"]["frame"] = frame
        return doc


def parse_plan(text):
    plans, current = [], None
    for line in text.splitlines():
        head, _, rest = line.partition("\t")
        if head == "PROJECT":
            current = dict(project=rest, lines=[], error=None)
            plans.append(current)
        elif head == "LINE":
            current["lines"].append(rest)
        elif head == "ERROR":
            current["error"] = rest
        elif head == "CANVAS":
            current["canvas"] = tuple(int(v) for v in rest.split("\t"))
    return plans


def fields(line):
    parts = line.split()
    assert parts[0] in ("FLOAT", "PREVIEW", "ENC"), parts[0]
    return parts[1:1 + NEUTRAL_FIELDS]


NEUTRAL = None


def neutral_fields():
    values = ["0"] * NEUTRAL_FIELDS
    for at, value in {0: "-", 1: "-", 4: "1", 8: "1", 9: "1", 11: "1", 12: "1", 15: "-", 16: "-1", 18: "4",
                      19: "-", 22: "1", 23: "1", 34: "1", 38: "1", 40: "0.4", 41: "0.1", 43: "0.25",
                      44: "0.5", 45: "0.75", 46: "1", 52: "1", 55: "1", 56: "1", 62: "1", 63: "1",
                      64: "1", 84: "90", 86: "0.5", 87: "0.5", 88: "1", 89: "1", 98: "1", 101: "1",
                      105: "1", 106: "0.5"}.items():
        values[at] = value
    for at in range(27, 33):
        values[at] = "1"
    return values


def evaluated(line, skip=(0, 1, 2, 3, 15, 19)):
    """Numeric fields that differ from neutral, as {index: float}."""
    out = {}
    for at, (value, neutral) in enumerate(zip(fields(line), neutral_fields())):
        if at in skip or value == neutral:
            continue
        try:
            number = float(value)
        except ValueError:
            out[at] = value
            continue
        if not math.isclose(number, float(neutral), rel_tol=0, abs_tol=1e-12):
            out[at] = number
    return out


def expected_fields(kind, params):
    spec = ref.wire_spec(kind, params)
    neutral = neutral_fields()
    return {k: float(v) for k, v in spec.items() if not math.isclose(float(v), float(neutral[k]), abs_tol=1e-12)}


def values_for(spec):
    low, high, fallback, step = spec["low"], spec["high"], spec["fallback"], spec["step"]
    interior = low + (high - low) * 0.37
    if step >= 1:
        interior = round(interior)
    picked = []
    for value in (low, fallback, interior, high):
        if not any(math.isclose(value, other, abs_tol=1e-12) for other in picked):
            picked.append(value)
    return picked


# A parameter that only acts while another is active is tested with that one on.
COMPANIONS = {("glow", "threshold"): {"amount": 0.6}, ("vignette", "softness"): {"amount": 0.8}}


def complete(kind, schema_params, override):
    p = {spec["name"]: spec["fallback"] for spec in schema_params}
    for name in override:
        p.update(COMPANIONS.get((kind, name), {}))
    p.update(override)
    return p


# ---------------------------------------------------------------------------
# Phase: wire

SPECIAL = ("text", "timer", "stabilize", "speed")


def documented_refusal(kind, p):
    """Authored values the renderer refuses explicitly instead of rendering."""
    if kind == "levels" and p["black"] >= p["white"]:
        return "Levels Black at or above White"
    return None


def plan_many(client, env, scratch, frame, docs, work):
    paths = []
    for index, doc in enumerate(docs):
        path = work / ("plan-%04d.air" % index)
        path.write_text(json.dumps(doc), encoding="utf-8")
        paths.append(path)
    out = run([client, "plan", scratch, frame, *paths], env, timeout=600).stdout.decode()
    plans = parse_plan(out)
    assert len(plans) == len(docs), (len(plans), len(docs), out[-2000:])
    for path in paths:
        path.unlink()
    return plans


def wire_phase(args, client, env, schema, projects, work, cube):
    kinds, params = schema
    report = dict(kinds=len(kinds), video=[k for k, v in kinds.items() if v == "video"],
                  audio=[k for k, v in kinds.items() if v == "audio"], params=[], failures=[], checks=0)
    scratch = work / "wire-scratch"
    scratch.mkdir(exist_ok=True)

    def fail(entry, why):
        entry["passed"] = False
        entry.setdefault("why", []).append(why)
        report["failures"].append(dict(kind=entry["kind"], name=entry["name"], why=why))

    for kind, specs in params.items():
        if kinds[kind] != "video" or kind in SPECIAL:
            continue
        overlay = kind in ref.OVERLAY_ONLY
        for spec in specs:
            name = spec["name"]
            entry = dict(kind=kind, name=name, label=spec["label"], range=[spec["low"], spec["high"]],
                         fallback=spec["fallback"], keyable=spec["keyable"], passed=True, cases=[])
            values = values_for(spec)
            docs, meta = [], []
            for value in values:
                p = complete(kind, specs, {name: value})
                if kind == "lut3d":
                    p["path"] = str(cube)
                docs.append(projects.document([(kind, p)], overlay=overlay))
                meta.append(("static", value, p))
            # The inspector shows the schema fallback for an unset parameter; the
            # renderer must evaluate the same value.
            others = {s["name"]: s["fallback"] for s in specs if s["name"] != name}
            if kind == "lut3d":
                others["path"] = str(cube)
            docs.append(projects.document([(kind, others)], overlay=overlay))
            meta.append(("unset", spec["fallback"], complete(kind, specs, {})))
            plans = plan_many(client, env, scratch, 0, docs, work)
            static_lines = {}
            for (mode, value, p), plan in zip(meta, plans):
                case = dict(mode=mode, value=value)
                entry["cases"].append(case)
                if plan["error"]:
                    case["error"] = plan["error"]
                    reason = documented_refusal(kind, p)
                    if reason:
                        case["documented_refusal"] = reason
                        report.setdefault("documented_refusals", []).append(
                            dict(kind=kind, name=name, value=value, reason=reason, error=plan["error"]))
                    else:
                        fail(entry, "%s value %s refused: %s" % (mode, value, plan["error"]))
                    continue
                if documented_refusal(kind, p):
                    fail(entry, "%s value %s expected refusal but rendered" % (mode, value))
                final = plan["lines"][-1]
                got = evaluated(final, skip=(0, 1, 2, 3, 15, 19) if not overlay else (0, 1, 2, 3, 15, 19))
                want = expected_fields(kind, p)
                case.update(evaluated={str(k): v for k, v in got.items()}, expected={str(k): v for k, v in want.items()})
                report["checks"] += 1
                if set(got) != set(want) or any(not math.isclose(float(got[k]), want[k], abs_tol=1e-9) for k in want):
                    fail(entry, "%s value %s evaluates %s, model %s" % (mode, value, got, want))
                static_lines[(mode, value)] = final
            # A parameter that never changes the evaluated frame is a dead control.
            distinct = {line for (mode, _), line in static_lines.items() if mode == "static"}
            if len(values) > 1 and len(distinct) < 2:
                fail(entry, "every tested value evaluates the same frame")
            entry["distinct_evaluations"] = len(distinct)
            # Keyed linear ramp, low -> high over 12 frames, evaluated at every frame.
            if spec["keyable"]:
                low, high = spec["low"], spec["high"]
                if kind == "levels" and name == "black":
                    high = 0.9
                if kind == "levels" and name == "white":
                    low = 0.1
                p = complete(kind, specs, {name: spec["fallback"]})
                if kind == "lut3d":
                    p["path"] = str(cube)
                # Discrete switches/modes are keyed with Hold, as the inspector writes them.
                interp = ref.HOLD if spec["step"] >= 1 else ref.LINEAR
                entry["keyed_interp"] = "hold" if interp == ref.HOLD else "linear"
                doc = projects.document([(kind, p)], overlay=overlay,
                                        keys=[(name, [(0, low, interp), (12, high, interp)])])
                doc["clips"] = [dict(c, length=13) for c in doc["clips"]]
                docs = []
                for frame in range(13):
                    frame_doc = copy.deepcopy(doc)
                    frame_doc["program"]["frame"] = frame
                    docs.append(frame_doc)
                frame_plans = []
                for frame, frame_doc in enumerate(docs):
                    frame_plans += plan_many(client, env, scratch, frame, [frame_doc], work)
                worst = 0.0
                for frame, plan in enumerate(frame_plans):
                    value = low + (high - low) * frame / 12 if interp == ref.LINEAR else (low if frame < 12 else high)
                    keyed_params = complete(kind, specs, {name: value})
                    if kind == "lut3d":
                        keyed_params["path"] = str(cube)
                    want = expected_fields(kind, keyed_params)
                    if plan["error"]:
                        fail(entry, "keyed frame %d refused: %s" % (frame, plan["error"]))
                        continue
                    got = evaluated(plan["lines"][-1])
                    report["checks"] += 1
                    for k in set(got) | set(want):
                        a, b = got.get(k), want.get(k, float(neutral_fields()[k]))
                        if a is None:
                            a = float(neutral_fields()[k])
                        if isinstance(a, str) or isinstance(b, str):
                            if a != b:
                                fail(entry, "keyed frame %d field %d %r != %r" % (frame, k, a, b))
                            continue
                        worst = max(worst, abs(a - b))
                if worst > 1e-9:
                    fail(entry, "keyed linear ramp worst evaluated error %.3g" % worst)
                entry["keyed_linear_worst"] = worst
            report["params"].append(entry)

    # Speed and Stabilize act on the source read, not on the pass fields.
    report["source_reads"] = source_read_wire(client, env, scratch, projects, work, report, params)
    # Every interpolation mode through the renderer's evaluated parameter.
    report["curves"] = curve_wire(client, env, scratch, projects, work, report)
    report["passed"] = not report["failures"]
    return report


def source_read_wire(client, env, scratch, projects, work, report, params):
    """Speed Rate selects the source frame floor(local * rate); Stabilize Strength rides
    the source token STAB:<strength>:<path> (0 reads the source unchanged)."""
    results = []
    speed = next(s for s in params["speed"] if s["name"] == "rate")
    for rate in values_for(speed) + [1.37]:
        doc = projects.document([("speed", {"rate": rate})])
        doc["clips"] = [dict(c, length=6) for c in doc["clips"]]
        worst = 0
        for frame in range(6):
            frame_doc = copy.deepcopy(doc)
            frame_doc["program"]["frame"] = frame
            plan = plan_many(client, env, scratch, frame, [frame_doc], work)[0]
            if plan["error"]:
                report["failures"].append(dict(kind="speed", name="rate", why="rate %s refused: %s" % (rate, plan["error"])))
                break
            got = int(fields(plan["lines"][-1])[2])
            want = min(math.floor(frame * rate), 23)
            worst = max(worst, abs(got - want))
            report["checks"] += 1
        if worst:
            report["failures"].append(dict(kind="speed", name="rate", why="rate %s source frame off by %d" % (rate, worst)))
        results.append(dict(kind="speed", rate=rate, worst=worst))
    strength_spec = next(s for s in params["stabilize"] if s["name"] == "strength")
    for strength in values_for(strength_spec):
        doc = projects.document([("stabilize", {"strength": strength})])
        plan = plan_many(client, env, scratch, 0, [doc], work)[0]
        token = fields(plan["lines"][-1])[0] if not plan["error"] else plan["error"]
        want_prefix = "STAB:%s:" % strength if strength else ""
        ok = (token.startswith("STAB:") and float(token.split(":")[1]) == strength) if strength else \
            not token.startswith("STAB:")
        report["checks"] += 1
        if not ok:
            report["failures"].append(dict(kind="stabilize", name="strength", why="strength %s token %s" % (strength, token[:80])))
        results.append(dict(kind="stabilize", strength=strength, token_prefix=token[:24], expected_prefix=want_prefix,
                            passed=ok))
    return results


CURVE_KEYS = [(0, 0.4), (5, 1.6), (9, 0.9), (16, 1.3)]


def curve_points(mode):
    return [(f, v, mode) for f, v in CURVE_KEYS]


def curve_wire(client, env, scratch, projects, work, report):
    results = []
    for mode in range(0, 38):
        points = curve_points(mode)
        doc = projects.document([("brightness", {"level": 1.0})], keys=[("level", points)])
        doc["clips"] = [dict(c, length=17) for c in doc["clips"]]
        worst, checks = 0.0, 0
        for frame in range(17):
            frame_doc = copy.deepcopy(doc)
            frame_doc["program"]["frame"] = frame
            plan = plan_many(client, env, scratch, frame, [frame_doc], work)[0]
            if plan["error"]:
                report["failures"].append(dict(kind="curve", name=str(mode), why=plan["error"]))
                break
            got = float(fields(plan["lines"][-1])[21]) + 1.0
            want = ref.curve_value([(f, v, k) for f, v, k in points], frame, 1.0)
            worst = max(worst, abs(got - want))
            checks += 1
        report["checks"] += checks
        if worst > 1e-9:
            report["failures"].append(dict(kind="curve", name=str(mode), why="worst %.3g" % worst))
        results.append(dict(mode=mode, frames=checks, worst=worst))
    return results


# ---------------------------------------------------------------------------
# Phase: pixels (compositor)

def decode_master(ffmpeg, path, frames):
    raw = run([ffmpeg, "-nostdin", "-v", "error", "-i", path, "-f", "rawvideo", "-pix_fmt", "rgb48le",
               "pipe:1"]).stdout
    data = np.frombuffer(raw, "<u2").astype(np.float64) / 65535.0
    assert data.size == frames * W * H * 3, (path, data.size, frames)
    return data.reshape(frames, H, W, 3)


def decode_png(ffmpeg, path, width=640, height=360):
    raw = run([ffmpeg, "-nostdin", "-v", "error", "-i", path, "-f", "rawvideo", "-pix_fmt", "rgb24",
               "pipe:1"]).stdout
    return np.frombuffer(raw, np.uint8).astype(np.float64).reshape(height, width, 3) / 255.0


def compare(actual, expect, tolerance):
    """Worst violation of the [low, high] bounds (0 when inside), and its location."""
    low = expect.low[..., :3] - tolerance
    high = expect.high[..., :3] + tolerance
    over = np.maximum(actual - high, 0) + np.maximum(low - actual, 0)
    worst = float(over.max())
    where = tuple(int(v) for v in np.unravel_index(int(over.argmax()), over.shape))
    return worst, where


def reference_for(kind, p, base, over, lut):
    if kind in ref.OVERLAY_ONLY or kind == "opacity_over":
        return ref.overlay(base, over, "opacity" if kind == "opacity_over" else kind, p)
    if kind == "lut3d":
        return ref.run_pass(base, [("lut", (p["amount"],))], lut=lut)
    return ref.run_pass(base, ref.base_operations(kind, p))


def pixel_phase(args, binary, env, schema, projects, work, ffmpeg, base_img, over_img, cube, lut, kinds_filter):
    kinds, params = schema
    base = np.concatenate([base_img.astype(np.float64) / 255.0, np.ones((H, W, 1))], -1)
    over = np.concatenate([over_img.astype(np.float64) / 255.0, np.ones((H, W, 1))], -1)
    report = dict(cases=[], failures=[], checks=0, insensitive=[])
    started = time.monotonic()
    for kind, specs in params.items():
        if kinds[kind] != "video" or kind in ("text", "timer", "stabilize", "speed"):
            continue
        if kinds_filter and kind not in kinds_filter:
            continue
        overlay = kind in ref.OVERLAY_ONLY
        for spec in specs:
            name = spec["name"]
            values = values_for(spec)
            if kind == "blend":
                values = list(range(12))
            authored = []
            kept = []
            for value in values:
                p = complete(kind, specs, {name: value})
                if kind == "lut3d":
                    p["path"] = str(cube)
                if documented_refusal(kind, p):
                    continue
                authored.append(p)
                kept.append(value)
            values = kept
            doc = projects.document([(kind, p) for p in authored], overlay=overlay)
            label = "%s-%s" % (kind, name)
            project = work / (label + ".air")
            project.write_text(json.dumps(doc), encoding="utf-8")
            master = work / (label + ".mkv")
            if master.exists():
                master.unlink()
            run([binary, "export", master, project], env, timeout=300)
            frames = decode_master(ffmpeg, master, len(values))
            expects = [reference_for(kind, p, base, over, lut) for p in authored]
            for index, (value, expect) in enumerate(zip(values, expects)):
                worst, where = compare(frames[index], expect, TOL_MASTER)
                entry = dict(kind=kind, name=name, value=value, master_worst=worst, at=where,
                             passed=worst == 0.0)
                # Discrimination control: the neighbouring authored value's reference must
                # fail this frame, unless both references are identical (then recorded).
                neighbour = index + 1 if index + 1 < len(values) else index - 1
                if neighbour >= 0 and neighbour != index:
                    other = expects[neighbour]
                    control, _ = compare(frames[index], other, TOL_MASTER)
                    same = float(np.abs(other.value[..., :3] - expect.value[..., :3]).max())
                    entry.update(control_value=values[neighbour], control_worst=control,
                                 reference_separation=same)
                    if same > 4 * TOL_MASTER and control == 0.0:
                        entry["passed"] = False
                        entry["why"] = "neighbour reference also accepted"
                    if same <= 4 * TOL_MASTER:
                        report["insensitive"].append(dict(kind=kind, name=name, value=value,
                                                          neighbour=values[neighbour]))
                report["checks"] += 1
                report["cases"].append(entry)
                if not entry["passed"]:
                    report["failures"].append(entry)
            master.unlink()
            project.unlink()
            # The program monitor shows the same evaluated picture (nearest fit).
            frame = len(values) - 1
            doc["program"]["frame"] = frame
            project.write_text(json.dumps(doc), encoding="utf-8")
            preview = work / (label + ".png")
            run([binary, "preview", preview, project], env, timeout=300)
            shown = decode_png(ffmpeg, preview)
            fitted = fit_nearest(expects[frame], 640, 360)
            worst, where = compare(shown, fitted, TOL_PREVIEW)
            report["cases"].append(dict(kind=kind, name=name, value=values[frame], preview_worst=worst,
                                        at=where, passed=worst == 0.0))
            report["checks"] += 1
            if worst != 0.0:
                report["failures"].append(report["cases"][-1])
            preview.unlink()
            project.unlink()
    report["seconds"] = time.monotonic() - started
    report["passed"] = not report["failures"]
    return report


ORDER_PAIRS = [
    (("invert", {"amount": 1.0}), ("levels", {"black": 0.2, "white": 0.9, "gamma": 1.4})),
    (("blur", {"radius": 4.0}), ("crop", {"left": 0.3, "top": 0.0, "right": 0.0, "bottom": 0.2})),
    (("hue", {"shift": 90.0}), ("saturation", {"level": 0.3})),
    (("vignette", {"amount": 0.9, "softness": 0.3}), ("invert", {"amount": 1.0})),
    (("contrast", {"level": 1.6}), ("brightness", {"level": 1.25})),
    (("sharpen", {"amount": 1.2}), ("mono", {"amount": 1.0})),
    (("rotate", {"angle": 33.0}), ("crop", {"left": 0.1, "top": 0.25, "right": 0.2, "bottom": 0.0})),
    (("mirror", {"horizontal": 1.0}), ("rotate", {"angle": 90.0})),
    (("lift_gamma_gain", {"lift": 0.15, "gamma": 0.8, "gain": 1.2}), ("sepia", {"amount": 0.8})),
    (("grain", {"amount": 0.3}), ("blur", {"radius": 2.0})),
    (("glow", {"amount": 0.7, "threshold": 0.5}), ("levels", {"black": 0.1, "white": 0.7, "gamma": 1.0})),
    (("mask", {"feather": 0.4, "invert": 0.0}), ("brightness", {"level": 1.4})),
]


def order_phase(args, binary, env, schema, projects, work, ffmpeg, base_img):
    kinds, params = schema
    base = np.concatenate([base_img.astype(np.float64) / 255.0, np.ones((H, W, 1))], -1)
    report = dict(cases=[], failures=[], checks=0)
    for (ka, pa), (kb, pb) in ORDER_PAIRS:
        pa = complete(ka, params[ka], pa)
        pb = complete(kb, params[kb], pb)
        doc = projects.document([[(ka, pa), (kb, pb)], [(kb, pb), (ka, pa)]])
        label = "order-%s-%s" % (ka, kb)
        project = work / (label + ".air")
        project.write_text(json.dumps(doc), encoding="utf-8")
        master = work / (label + ".mkv")
        if master.exists():
            master.unlink()
        run([binary, "export", master, project], env, timeout=300)
        frames = decode_master(ffmpeg, master, 2)
        ab = ref.run_pass(ref.run_pass(base, ref.base_operations(ka, pa)), ref.base_operations(kb, pb))
        ba = ref.run_pass(ref.run_pass(base, ref.base_operations(kb, pb)), ref.base_operations(ka, pa))
        worst_ab, at_ab = compare(frames[0], ab, TOL_MASTER)
        worst_ba, at_ba = compare(frames[1], ba, TOL_MASTER)
        # Each order must also fail the other order's reference (order is observable).
        cross_ab, _ = compare(frames[0], ba, TOL_MASTER)
        cross_ba, _ = compare(frames[1], ab, TOL_MASTER)
        separation = float(np.abs(ab.value[..., :3] - ba.value[..., :3]).max())
        entry = dict(first=ka, second=kb, ab_worst=worst_ab, ba_worst=worst_ba, ab_at=at_ab, ba_at=at_ba,
                     cross_ab=cross_ab, cross_ba=cross_ba, order_separation=separation,
                     passed=worst_ab == 0.0 and worst_ba == 0.0 and cross_ab > 0 and cross_ba > 0)
        report["cases"].append(entry)
        report["checks"] += 4
        if not entry["passed"]:
            report["failures"].append(entry)
        master.unlink()
        project.unlink()
    report["passed"] = not report["failures"]
    return report


def curve_phase(args, binary, env, projects, work, ffmpeg, base_img):
    base = np.concatenate([base_img.astype(np.float64) / 255.0, np.ones((H, W, 1))], -1)
    report = dict(cases=[], failures=[], checks=0)
    for mode in range(0, 38):
        points = curve_points(mode)
        doc = projects.document([("brightness", {"level": 1.0})], keys=[("level", points)])
        doc["clips"] = [dict(c, length=17) for c in doc["clips"]]
        project = work / ("curve-%02d.air" % mode)
        project.write_text(json.dumps(doc), encoding="utf-8")
        master = work / ("curve-%02d.mkv" % mode)
        if master.exists():
            master.unlink()
        run([binary, "export", master, project], env, timeout=300)
        frames = decode_master(ffmpeg, master, 17)
        worst, control = 0.0, float("inf")
        for frame in range(17):
            level = ref.curve_value(points, frame, 1.0)
            expect = ref.run_pass(base, ref.base_operations("brightness", {"level": level}))
            value, _ = compare(frames[frame], expect, TOL_MASTER)
            worst = max(worst, value)
            linear = ref.curve_value([(f, v, ref.LINEAR) for f, v, _ in points], frame, 1.0)
            if abs(linear - level) > 1e-3:
                # Discrimination: a linear segment must not be accepted for this mode.
                other = ref.run_pass(base, ref.base_operations("brightness", {"level": linear}))
                control = min(control, compare(frames[frame], other, TOL_MASTER)[0])
            report["checks"] += 1
        entry = dict(mode=mode, frames=17, worst=worst, linear_control=None if control == float("inf") else control,
                     passed=worst == 0.0 and (control == float("inf") or control > 0))
        report["cases"].append(entry)
        if not entry["passed"]:
            report["failures"].append(entry)
        master.unlink()
        project.unlink()
    report["passed"] = not report["failures"]
    return report


def fit_nearest(expect, width, height):
    scale = min(width / W, height / H)
    fw, fh = int(round(W * scale)), int(round(H * scale))
    left, top = (width - fw) // 2, (height - fh) // 2
    ys = (np.arange(height) - top) * H // fh
    xs = (np.arange(width) - left) * W // fw
    inside = ((np.arange(height) >= top) & (np.arange(height) < top + fh))[:, None] & \
        ((np.arange(width) >= left) & (np.arange(width) < left + fw))[None, :]
    ys, xs = np.clip(ys, 0, H - 1), np.clip(xs, 0, W - 1)

    def fit(a):
        out = a[ys][:, xs].copy()
        out[~inside] = 0.0
        return out
    return ref.Expect(fit(expect.value), fit(expect.low), fit(expect.high))


# ---------------------------------------------------------------------------

def prepare(args, binary, env, ffmpeg, work):
    base_img, over_img = base_pattern(), over_pattern()
    guard_glow_ties(base_img)
    base_media, over_media = work / "base.mkv", work / "over.mkv"
    if not base_media.exists():
        write_media(ffmpeg, [base_img] * 24, base_media)
    if not over_media.exists():
        write_media(ffmpeg, [over_img] * 24, over_media)
    template = work / "template.air"
    if not template.exists():
        run([binary, "probe", base_media, work / "probe.png", template], env)
    doc = json.loads(template.read_text(encoding="utf-8"))
    source = doc["sources"][0]
    source.update(frames=24, path=str(base_media), fps=30, has_audio=False)
    over_source = dict(source, id=max(s["id"] for s in doc["sources"]) + 500, path=str(over_media), name="over")
    doc["sources"].append(over_source)
    video = [t for t in doc["tracks"] if t["kind"] == 0]
    if len(video) < 2:
        upper = dict(video[0], id=max(t["id"] for t in doc["tracks"]) + 600, name="V2",
                     order=max(t["order"] for t in doc["tracks"]) + 1)
        doc["tracks"].append(upper)
    for clip in doc["clips"]:
        clip.setdefault("streams", 1)
    doc["clips"] = [c for c in doc["clips"] if c["track"] in {t["id"] for t in doc["tracks"] if t["kind"] == 0}][:1]
    cube = work / "rotate.cube"
    lut = write_cube(cube)
    return base_img, over_img, Projects(doc, source["id"], over_source["id"]), cube, (lut, 5)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--client", type=Path, required=True, help="compiled tests/effect_wire.ai")
    parser.add_argument("--worker", type=Path)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--phase", choices=("prepare", "wire", "pixels", "order", "curves"), required=True)
    parser.add_argument("--kinds", default="")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, GENESIS_SCRATCH=str(work / "scratch"))
    env.pop("GENESIS_FAKE_PROVIDER", None)
    if args.worker:
        env["GENESIS_GCOMPOSE"] = str(args.worker.resolve())
    ffmpeg = shutil.which("ffmpeg") if not args.worker else None
    if args.worker:
        from media_runtime import tool
        ffmpeg = tool(args.worker, "ffmpeg")
    binary, client = args.binary.resolve(), args.client.resolve()
    schema = load_schema(client, env)
    base_img, over_img, projects, cube, lut = prepare(args, binary, env, ffmpeg, work)
    if args.phase == "prepare":
        report = dict(prepared=True, kinds=len(schema[0]))
    elif args.phase == "wire":
        report = wire_phase(args, client, env, schema, projects, work, cube)
    elif args.phase == "order":
        report = order_phase(args, binary, env, schema, projects, work, ffmpeg, base_img)
    elif args.phase == "curves":
        report = curve_phase(args, binary, env, projects, work, ffmpeg, base_img)
    else:
        kinds = {k for k in args.kinds.split(",") if k}
        report = pixel_phase(args, binary, env, schema, projects, work, ffmpeg, base_img, over_img, cube, lut, kinds)
    report["binary_sha256"] = __import__("hashlib").sha256(binary.read_bytes()).hexdigest()
    args.report.write_text(json.dumps(report, indent=1), encoding="utf-8")
    failures = report.get("failures", [])
    print(json.dumps(dict(phase=args.phase, checks=report.get("checks"), failures=len(failures),
                          passed=not failures)))
    for failure in failures[:40]:
        print("FAIL", json.dumps(failure)[:400])
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
