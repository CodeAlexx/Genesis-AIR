#!/usr/bin/env python3
"""Interactive pass: the real window, real controls, real program monitor.

Runs Genesis AIR on a private X display, adds each picture filter through the
Filters tab library, moves its first parameter with the actual stepper buttons,
saves with Ctrl+S, and measures the program monitor in screenshots. Control
rectangles come from the same chrome builders the window paints with
(tests/effect_wire.ai controls). Expected monitor colours come from the
independent reference (effect_reference) applied to a four-colour fixture; the
saved project must also contain exactly the clicked parameter values.

Screenshots are kept for review. No audio device is used.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import effect_reference as ref  # noqa: E402

W, H = 320, 180
QUADS = [(200, 60, 50), (40, 180, 90), (50, 70, 200), (128, 128, 128)]
# kind -> (parameter, clicks on the + stepper (negative = - stepper))
STEPS = [("brightness", "level", 4), ("contrast", "level", 6), ("saturation", "level", -8),
         ("gamma", "level", 8), ("hue", "shift", 6), ("white_balance", "temperature", 10),
         ("levels", "black", 5), ("lift_gamma_gain", "lift", 5), ("sepia", "amount", -6),
         ("mono", "amount", -10), ("invert", "amount", -5), ("opacity", "level", -10),
         ("crop", "left", 20), ("flip", "vertical", 1), ("rotate", "angle", 30),
         ("vignette", "amount", 6), ("mask", "invert", 1)]


def run(argv, env=None, timeout=120, check=True):
    done = subprocess.run([str(a) for a in argv], env=env, capture_output=True, timeout=timeout)
    if check:
        assert done.returncode == 0, (argv, done.stdout[-2000:], done.stderr[-2000:])
    return done


class Display:
    def __init__(self, display, tools, shots):
        self.display, self.shots = display, shots
        self.env = dict(os.environ, DISPLAY=display, GDK_BACKEND="x11",
                        DBUS_SESSION_BUS_ADDRESS="unix:path=/nonexistent/genesis-private-bus")
        # Only the private X display: never the desktop's Wayland socket or session bus.
        for name in ("WAYLAND_DISPLAY", "WAYLAND_SOCKET", "XDG_SESSION_TYPE"):
            self.env.pop(name, None)
        lib = tools / ".." / "lib" / "x86_64-linux-gnu"
        self.env["LD_LIBRARY_PATH"] = str(lib.resolve())
        self.xdotool = tools / "xdotool"
        self.count = 0

    def xdo(self, *args):
        check = args[0] != "search"
        return run([self.xdotool, *args], self.env, timeout=30, check=check).stdout.decode().strip()

    def shot(self, label):
        self.count += 1
        path = self.shots / ("%03d-%s.png" % (self.count, label))
        run(["ffmpeg", "-nostdin", "-v", "error", "-f", "x11grab", "-video_size", "1920x1080", "-i",
             self.display, "-frames:v", "1", "-y", path], self.env)
        raw = run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-f", "rawvideo", "-pix_fmt", "rgb24",
                   "pipe:1"]).stdout
        return path, np.frombuffer(raw, np.uint8).reshape(1080, 1920, 3).astype(np.int64)


def controls(client, scratch, size, project, clip, tab, selected=0):
    out = run([client, "controls", scratch, size[0], size[1], project, clip, tab, selected]).stdout.decode()
    found, monitor = [], None
    for line in out.splitlines():
        cells = line.split("\t")
        if cells[0] == "MONITOR":
            monitor = tuple(float(v) for v in cells[1:5])
        elif cells[0] == "CONTROL":
            found.append(dict(action=int(cells[1]), label=cells[2], kind=cells[3], name=cells[4],
                              area=tuple(float(v) for v in cells[5:9]), enabled=cells[9] == "enabled",
                              value=float(cells[10])))
    return found, monitor


def centre(control, origin):
    left, top, right, bottom = control["area"]
    return int(origin[0] + (left + right) / 2), int(origin[1] + (top + bottom) / 2)


def fixture():
    img = np.zeros((H, W, 3), np.uint8)
    img[:H // 2, :W // 2] = QUADS[0]
    img[:H // 2, W // 2:] = QUADS[1]
    img[H // 2:, :W // 2] = QUADS[2]
    img[H // 2:, W // 2:] = QUADS[3]
    return img


def picture_box(screen, monitor, origin):
    """Bounding box of the drawn program picture inside the monitor area (non-black)."""
    # paint_monitor draws the picture inside (left+6, top+30)-(right-6, bottom-72).
    left, top, right, bottom = (int(monitor[0] + 6 + origin[0]), int(monitor[1] + 30 + origin[1]),
                                int(monitor[2] - 6 + origin[0]), int(monitor[3] - 72 + origin[1]))
    region = screen[top:bottom, left:right]
    target = np.array(QUADS[3])
    grey = np.abs(region - target).max(-1) <= 2
    ys, xs = np.nonzero(grey)
    assert len(xs), "program monitor shows no fixture picture"
    # Grey is the bottom-right quadrant; the picture spans twice its extent.
    x1, y1 = xs.max() + 1, ys.max() + 1
    gx0, gy0 = xs.min(), ys.min()
    x0, y0 = gx0 - (x1 - gx0), gy0 - (y1 - gy0)
    return left + x0, top + y0, left + x1, top + y1


def sample(screen, box, u, v):
    x0, y0, x1, y1 = box
    x = int(x0 + (x1 - x0) * u)
    y = int(y0 + (y1 - y0) * v)
    return screen[y - 2:y + 3, x - 2:x + 3].reshape(-1, 3).mean(0)


# Sample points, every one inside a quadrant of the plain fixture (none on a quadrant edge).
POINTS = [(0.3, 0.2), (0.7, 0.2), (0.3, 0.8), (0.7, 0.8), (0.1, 0.3), (0.9, 0.7), (0.52, 0.2),
          (0.04, 0.04), (0.96, 0.96), (0.12, 0.62)]
# A point is compared only where the reference varies by at most 8 codes within +-4 source
# pixels (mean slope <= 1 code/px), so a one-pixel registration error between the scaled
# monitor and the source-resolution reference costs at most about one code of the
# 3-code tolerance. Edges and steep ramps (rotated quadrant borders, vignette/mask ramps)
# are left to the master/preview harness, which compares whole pictures.
FLAT_CODES = 8.0


def expected_points(kind, params, with_flat=False):
    base = np.concatenate([fixture() / 255.0, np.ones((H, W, 1))], -1)
    expect = ref.run_pass(base, ref.base_operations(kind, params))
    values, flat = [], []
    for u, v in POINTS:
        x, y = int(W * u), int(H * v)
        values.append((expect.value[y - 1:y + 2, x - 1:x + 2, :3].reshape(-1, 3).mean(0) * 255))
        patch = expect.value[max(0, y - 4):y + 5, max(0, x - 4):x + 5, :3] * 255
        flat.append(float((patch.max((0, 1)) - patch.min((0, 1))).max()) <= FLAT_CODES)
    return (values, flat) if with_flat else values


def seam_pass(args, display, work, env):
    """Bottom seam whose sides carry rotated Size & Position, opened in a second window."""
    import base_side_transitions as bst
    from upper_transition_media import document, source_rgb
    ffmpeg = "ffmpeg"
    paths = []
    for which in range(3):
        raw = work / f"seam-{which}.rgb"
        media = work / f"seam-{which}.mkv"
        raw.write_bytes(source_rgb(which).tobytes() * 36)
        run([ffmpeg, "-nostdin", "-v", "error", "-f", "rawvideo", "-pixel_format", "rgb24", "-video_size", "64x64",
             "-framerate", "30", "-i", raw, "-frames:v", "36", "-c:v", "ffv1", "-pix_fmt", "bgr0", media])
        paths.append(media)
    doc = document(paths)
    doc["clips"] = [c for c in doc["clips"] if c["id"] != 82]
    doc["names"] = ["crossfade"]
    bst.rotated_graph(doc)
    doc["program"]["frame"] = 12
    project = work / "seam.air"
    project.write_text(json.dumps(doc), encoding="utf-8")
    log = (work / "seam-app.log").open("wb")
    app = subprocess.Popen([str(args.binary.resolve()), "open", str(project)], env=env, stdout=log, stderr=log)
    result = dict(case="bottom seam, rotated PiP sides, crossfade frame 12", passed=False)
    try:
        window = None
        for _ in range(100):
            found = display.xdo("search", "--onlyvisible", "--name", "Genesis AIR") if app.poll() is None else ""
            if found:
                window = found.splitlines()[-1]
                break
            time.sleep(0.2)
        assert window, "seam window did not appear"
        time.sleep(4.0)
        path, screen = display.shot("seam-crossfade-frame12")
        result["screenshot"] = path.name
        _, monitor = controls(args.client, work / "scratch", (1600, 980), project, 80, 0)
        # paint_monitor: the provider picture is drawn inside (left+6, top+30)-(right-6, bottom-72)
        # over an (8, 9, 11) fill; the picture's own letterbox bars and transparent areas are pure
        # black, so the black extent is the provider surface (the panel colour may reach the box edge).
        bx0, by0, bx1, by1 = int(monitor[0] + 6), int(monitor[1] + 30), int(monitor[2] - 6), int(monitor[3] - 72)
        region = screen[by0:by1, bx0:bx1]
        drawn = np.argwhere(region.max(-1) <= 2)
        sy0, sx0 = drawn.min(0)
        sy1, sx1 = drawn.max(0) + 1
        sw, sh = sx1 - sx0, sy1 - sy0
        # The fitted Program picture (k_pack_monitor) of the 64x64 canvas inside that surface.
        fit = min(sw / 64, sh / 64)
        fw = fh = int(np.floor(64 * fit + 0.5))
        px0, py0 = bx0 + sx0 + (sw - fw) // 2, by0 + sy0 + (sh - fh) // 2
        result.update(surface=[int(bx0 + sx0), int(by0 + sy0), int(sw), int(sh)], picture=[int(px0), int(py0), fw, fh])
        want, ambiguous = bst.rotated_reference(0, 12)
        want = want[..., :3]  # premultiplied RGB over black; the fourth channel is the opaque 255
        errors = []
        for py in range(4, 64, 6):
            for px in range(4, 64, 6):
                block = want[max(0, py - 1):py + 2, max(0, px - 1):px + 2].reshape(-1, 3)
                # Edges are resampled by the window painter; measure flat neighbourhoods only.
                if ambiguous[max(0, py - 1):py + 2, max(0, px - 1):px + 2].any() or \
                        int((block.max(0) - block.min(0)).max()) > 3:
                    continue
                seen = screen[py0 + int((py + 0.5) * fh / 64), px0 + int((px + 0.5) * fw / 64)]
                errors.append(int(np.abs(seen - want[py, px]).max()))
        lit = sum(1 for py in range(4, 64, 6) for px in range(4, 64, 6) if want[py, px].max() > 20)
        result.update(points=len(errors), lit_points=lit, worst=max(errors, default=None),
                      passed=bool(errors) and max(errors) <= 3 and lit > 10)
    finally:
        if app.poll() is None:
            app.terminate()
            try:
                app.wait(timeout=10)
            except subprocess.TimeoutExpired:
                app.kill()
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--worker", type=Path, required=True)
    parser.add_argument("--client", type=Path, required=True)
    parser.add_argument("--tools", type=Path, required=True, help="directory holding xdotool")
    parser.add_argument("--display", default=":94")
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--template", type=Path, required=True, help="probe-written project template")
    parser.add_argument("--seam", action="store_true",
                        help="also open a bottom seam with rotated PiP sides and measure its monitor picture")
    parser.add_argument("--controls-only", action="store_true",
                        help="fake media provider: check control/save/undo mechanics only (no monitor pixels)")
    args = parser.parse_args()
    work = args.work.resolve()
    if work.exists():
        shutil.rmtree(work)
    shots = work / "screens"
    shots.mkdir(parents=True)
    scratch = work / "scratch"
    media = work / "quads.mkv"
    raw = work / "quads.rgb48"
    raw.write_bytes((fixture().astype("<u2") * 257).tobytes() * 30)
    run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb48le", "-s", f"{W}x{H}",
         "-r", "30", "-i", raw, "-c:v", "ffv1", "-level", "3", "-pix_fmt", "gbrp16le", media])
    raw.unlink()
    doc = json.loads(args.template.read_text(encoding="utf-8"))
    doc["sequences"][0].update(width=W, height=H, fps=30)
    source = doc["sources"][0]
    source.update(path=str(media), frames=30, name="quads")
    video = sorted([t for t in doc["tracks"] if t["kind"] == 0], key=lambda t: t["order"])[0]["id"]
    clip = dict(doc["clips"][0], id=900, source=source["id"], source_in=0, length=30, start=0, track=video,
                selected=True, fade_in=0, fade_out=0, speed=1, reverse=False)
    doc.update(clips=[clip], filters=[], filter_params=[], filter_text_params=[], keys=[], transitions=[])
    doc["program"]["frame"] = 5
    doc["next_id"] = max(doc["next_id"], 1000)
    project = work / "interactive.air"
    project.write_text(json.dumps(doc), encoding="utf-8")

    display = Display(args.display, args.tools.resolve(), shots)
    env = dict(display.env, GENESIS_GCOMPOSE=str(args.worker.resolve()), GENESIS_SCRATCH=str(scratch))
    env.pop("GENESIS_FAKE_PROVIDER", None)
    if args.controls_only:
        env["GENESIS_FAKE_PROVIDER"] = "1"
    log = (work / "app.log").open("wb")
    app = subprocess.Popen([str(args.binary.resolve()), "open", str(project)], env=env, stdout=log, stderr=log)
    report = dict(schema="genesis.effect_interactive.v1", display=args.display, pid=app.pid, steps=[],
                  failures=[], passed=False)
    try:
        window = None
        for _ in range(100):
            found = display.xdo("search", "--onlyvisible", "--name", "Genesis AIR") if app.poll() is None else ""
            if found:
                window = found.splitlines()[0]
                break
            time.sleep(0.2)
        assert window, "Genesis AIR window did not appear"
        geometry = display.xdo("getwindowgeometry", "--shell", window)
        geo = dict(line.split("=") for line in geometry.splitlines())
        origin = (int(geo["X"]), int(geo["Y"]))
        size = (int(geo["WIDTH"]), int(geo["HEIGHT"]))
        report.update(window=window, origin=origin, size=size)
        display.xdo("windowfocus", "--sync", window)
        time.sleep(3.0)

        def press_tab(controls_now, label):
            tab = next(c for c in controls_now if c["action"] == 40 and c["label"] == label)
            display.xdo("mousemove", *map(str, centre(tab, origin)), "click", "1")
            time.sleep(0.5)
        _, before = display.shot("opened")
        panel, monitor = controls(args.client, scratch, size, project, 900, 1)
        report["monitor"] = monitor
        if not args.controls_only:
            box = picture_box(before, monitor, origin)
            report["picture_box"] = [int(v) for v in box]
            plain = [sample(before, box, u, v) for u, v in POINTS]
            plain_want, plain_flat = expected_points("brightness", {"level": 1.0}, True)
            assert all(plain_flat), "a sample point lies on a fixture edge"
            report["plain_error"] = float(max(np.abs(a - b).max() for a, b in zip(plain, plain_want)))
            assert report["plain_error"] <= 3, ("plain monitor colours", plain, plain_want)
        for kind, name, clicks in STEPS:
            entry = dict(kind=kind, name=name, clicks=clicks)
            report["steps"].append(entry)
            # Filters tab -> library button for this kind.
            tabs, _ = controls(args.client, scratch, size, project, 900, 1)
            press_tab(tabs, "Filters")
            button = next(c for c in tabs if c["action"] == 70 and c["kind"] == kind and c["enabled"])
            display.xdo("mousemove", *map(str, centre(button, origin)), "click", "1")
            time.sleep(0.6)
            display.shot(f"{kind}-added")
            display.xdo("key", "ctrl+s")
            time.sleep(0.6)
            saved = json.loads(project.read_text(encoding="utf-8"))
            filters = [f for f in saved["filters"] if f["clip"] == 900 and f["kind"] == kind]
            assert filters, ("filter was not added through the library button", kind)
            fid = filters[-1]["id"]
            # The Filters tab shows the selected filter's parameter rows under its stack;
            # the same rows are also reachable from Properties for clip grade/PiP/opacity.
            action = 81 if clicks > 0 else 80
            stepper = []
            for tab_index, tab_label in ((1, "Filters"), (0, "Properties")):
                panel_now, _ = controls(args.client, scratch, size, project, 900, tab_index, fid)
                stepper = [c for c in panel_now if c["action"] == action and c["kind"] == kind and c["name"] == name
                           and c["enabled"]]
                if stepper:
                    press_tab(panel_now, tab_label)
                    entry["panel"] = tab_label
                    break
            assert stepper, ("no enabled stepper", kind, name, action)
            point = centre(stepper[0], origin)
            for _ in range(abs(clicks)):
                display.xdo("mousemove", *map(str, point), "click", "1")
                time.sleep(0.12)
            time.sleep(0.8)
            display.xdo("key", "ctrl+s")
            time.sleep(0.8)
            saved = json.loads(project.read_text(encoding="utf-8"))
            params = {p["name"]: p["value"] for p in saved["filter_params"] if p["filter"] == fid}
            schema = run([args.client, "schema"]).stdout.decode()
            specs = [line.split("\t") for line in schema.splitlines() if line.startswith("PARAM\t" + kind + "\t")]
            full = {cells[2]: float(cells[7]) for cells in specs}
            full.update(params)
            step = next(float(cells[6]) for cells in specs if cells[2] == name)
            low = next(float(cells[4]) for cells in specs if cells[2] == name)
            high = next(float(cells[5]) for cells in specs if cells[2] == name)
            start = next(float(cells[7]) for cells in specs if cells[2] == name)
            wanted = min(high, max(low, start + step * clicks))
            entry.update(saved_value=params.get(name), expected_value=wanted)
            if params.get(name) is None or abs(params[name] - wanted) > 1e-9:
                entry["failure"] = "saved value differs from clicked stepper value"
            time.sleep(1.0)
            path, screen = display.shot(f"{kind}-{name}")
            entry["screenshot"] = path.name
            if args.controls_only:
                if "failure" in entry:
                    report["failures"].append(entry)
                for _ in range(abs(clicks) + 4):
                    display.xdo("key", "ctrl+z")
                    time.sleep(0.1)
                display.xdo("key", "ctrl+s")
                time.sleep(0.5)
                saved = json.loads(project.read_text(encoding="utf-8"))
                entry["undone"] = not [f for f in saved["filters"] if f["clip"] == 900]
                continue
            seen = [sample(screen, box, u, v) for u, v in POINTS]
            want, flat = expected_points(kind, full, True)
            errors = [float(np.abs(a - b).max()) for a, b, f in zip(seen, want, flat) if f]
            entry.update(monitor_rgb=[[round(float(c), 1) for c in s] for s in seen],
                         expected_rgb=[[round(float(c), 1) for c in s] for s in want],
                         compared=[bool(f) for f in flat], worst=max(errors) if errors else None)
            changed = max((float(np.abs(a - b).max()) for a, b, f in zip(seen, plain, flat) if f), default=0.0)
            entry["changed_from_plain"] = changed
            if not errors or max(errors) > 3 or changed < 4:
                entry.setdefault("failure", "monitor differs from the reference or did not change")
            if "failure" in entry:
                report["failures"].append(entry)
            # Undo back to the plain clip so each step stands alone (one Undo per edit).
            for _ in range(abs(clicks) + 4):
                display.xdo("key", "ctrl+z")
                time.sleep(0.15)
            display.xdo("key", "ctrl+s")
            time.sleep(0.6)
            saved = json.loads(project.read_text(encoding="utf-8"))
            entry["undone"] = not [f for f in saved["filters"] if f["clip"] == 900]
            if not entry["undone"]:
                entry["failure"] = entry.get("failure", "") + " undo did not restore the plain clip"
                if entry not in report["failures"]:
                    report["failures"].append(entry)
                break
        if args.seam and not args.controls_only:
            if app.poll() is None:
                app.terminate()
                app.wait(timeout=10)
            report["seam"] = seam_pass(args, display, work, env)
            if not report["seam"]["passed"]:
                report["failures"].append(report["seam"])
        report["passed"] = not report["failures"]
    finally:
        if app.poll() is None:
            app.terminate()
            try:
                app.wait(timeout=10)
            except subprocess.TimeoutExpired:
                app.kill()
        report["app_exit"] = app.returncode
        args.report.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps(dict(passed=report["passed"], steps=len(report["steps"]), failures=len(report["failures"]))))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
