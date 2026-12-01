#!/usr/bin/env python3
"""Drive the real Genesis window on a private Xvfb display and measure a playing run.

Starts `genesis-air open PROJECT` on DISPLAY (never the owner's desktop), presses Space to
play, and every --interval seconds grabs the screen through x11grab, finds the program
monitor's frame-number barcode and records which source frame is on screen together with
monotonic time and the resident memory of the app and its worker children. Afterwards it
pauses, closes the app (exact PID) and writes a JSON summary:
  - shown frame vs elapsed time: drift of the displayed picture against the wall clock
    (with the null audio stub the device clock is CLOCK_MONOTONIC);
  - resident memory of the app and the worker over time (first/last minute, maximum, slope);
  - every screenshot decode (undecodable samples are kept, not dropped).
Scope: X11 (Xvfb) + null clock; not Windows, Direct2D or speaker evidence.
Dev harness: run through ~/h3-air/bin/capped.sh (and gpu-run.sh, since the worker uses OpenCL).
"""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import barcode  # noqa: E402

XVFB_BIN = Path.home() / ".local/opt/xvfb/usr/bin"
XVFB_LIB = Path.home() / ".local/opt/xvfb/usr/lib/x86_64-linux-gnu"


def grab(display, width, height):
    """One gray screenshot as bytes (width*height)."""
    done = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "x11grab", "-video_size", f"{width}x{height}",
                           "-i", display, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                          capture_output=True, timeout=30)
    if done.returncode != 0 or len(done.stdout) != width * height:
        return None
    return done.stdout


def cells_at(image, width, x0, y0, w, h):
    strip = h // 22 // 2 * 2
    if strip < 4:
        return None
    cells = []
    for row in (y0 + strip // 4, y0 + strip * 3 // 4):
        for c in range(24):
            x = x0 + (2 * c + 1) * w // 48
            values = [image[(row + dy) * width + x + dx] for dy in (-1, 0, 1) for dx in (-1, 0, 1)]
            cells.append(sum(values) / 9)
    return cells


def find_monitor(image, width, height):
    """Search the screenshot for a 16:9 picture whose top strip decodes as a barcode.
    Uses the right-hand guards (black, white, black over white, black, white)."""
    best = None
    for y in range(0, height - 8):
        line = image[y * width:(y + 1) * width]
        x = 0
        runs = []
        while x < width:
            bright = line[x] > 128
            start = x
            while x < width and (line[x] > 128) == bright:
                x += 1
            runs.append((start, x, bright))
        for k in range(1, len(runs) - 1):
            s22, e22, b22 = runs[k]
            s23, e23, b23 = runs[k + 1]
            cell = e22 - s22
            if not b22 or b23 or cell < 8 or abs((e23 - s23) - cell) > 2 or runs[k - 1][2]:
                continue
            w = cell * 24
            x0 = e23 - w
            if x0 < 0:
                continue
            h = w * 9 // 16
            if y + h > height:
                continue
            cells = cells_at(image, width, x0, y, w, h)
            if cells and barcode.decode_cells(cells) is not None:
                best = (x0, y, w, h)
                return best
    return best


def rss_kb(pid):
    try:
        with open(f"/proc/{pid}/status", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1])
    except OSError:
        return None
    return None


def children(pid):
    found = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/stat", encoding="utf-8") as handle:
                fields = handle.read().rsplit(")", 1)[1].split()
            if int(fields[1]) == pid:
                found.append(int(entry))
        except (OSError, IndexError, ValueError):
            continue
    return found


def xdotool(display, *args):
    env = dict(os.environ, DISPLAY=display, LD_LIBRARY_PATH=str(XVFB_LIB))
    return subprocess.run([str(XVFB_BIN / "xdotool"), *args], env=env, capture_output=True, text=True, timeout=30)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--display", default=":92")
    parser.add_argument("--size", default="1920x1080")
    parser.add_argument("--seconds", type=float, required=True)
    parser.add_argument("--interval", type=float, default=10.0)
    parser.add_argument("--fps", type=float, required=True, help="sequence rate")
    parser.add_argument("--offset", type=int, default=0, help="source frame at timeline 0")
    parser.add_argument("--start-frame", type=int, default=0, help="timeline frame where play starts")
    parser.add_argument("--env", action="append", default=[], help="NAME=VALUE for the app")
    parser.add_argument("--report", required=True)
    args = parser.parse_args()
    width, height = (int(v) for v in args.size.split("x"))
    env = dict(os.environ)
    env.pop("WAYLAND_DISPLAY", None)
    env["DISPLAY"] = args.display
    for item in args.env:
        name, value = item.split("=", 1)
        env[name] = value
    app = subprocess.Popen([args.binary, "open", args.project], env=env, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, start_new_session=True)
    samples = []
    result = dict(scope="Genesis window on Xvfb (X11 presenter) + null audio clock; not Windows/Direct2D/speaker evidence",
                  project=args.project, binary=args.binary, app_pid=app.pid, interval=args.interval)
    try:
        window = None
        for _ in range(120):
            found = xdotool(args.display, "search", "--onlyvisible", "--pid", str(app.pid))
            if found.returncode != 0 or not found.stdout.strip():
                found = xdotool(args.display, "search", "--onlyvisible", "--name", "Genesis")
            if found.returncode == 0 and found.stdout.strip():
                window = found.stdout.split()[0]
                break
            time.sleep(0.5)
        if window is None:
            raise RuntimeError("the Genesis window did not appear")
        xdotool(args.display, "windowsize", window, str(width), str(height))
        xdotool(args.display, "windowmove", window, "0", "0")
        time.sleep(6)  # first program picture and strips
        monitor = None
        for _ in range(20):
            image = grab(args.display, width, height)
            if image is not None:
                monitor = find_monitor(image, width, height)
                if monitor:
                    break
            time.sleep(1)
        if monitor is None:
            raise RuntimeError("no program monitor barcode found on screen")
        result["monitor_rect"] = monitor
        xdotool(args.display, "windowactivate", "--sync", window)
        xdotool(args.display, "key", "--window", window, "space")
        began = time.monotonic()
        result["play_pressed_monotonic"] = began
        while time.monotonic() - began < args.seconds:
            target = began + len(samples) * args.interval
            delay = target - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            stamp = time.monotonic()
            image = grab(args.display, width, height)
            after = time.monotonic()
            decoded = None
            if image is not None:
                cells = cells_at(image, width, *monitor)
                decoded = barcode.decode_cells(cells) if cells else None
            workers = children(app.pid)
            samples.append(dict(t=round((stamp + after) / 2 - began, 4), grab_ms=round((after - stamp) * 1000, 1),
                                frame=decoded, app_rss_kb=rss_kb(app.pid),
                                worker_rss_kb={str(pid): rss_kb(pid) for pid in workers}))
            if app.poll() is not None:
                break
        xdotool(args.display, "key", "--window", window, "space")
    except Exception as error:  # keep what was measured
        result["error"] = str(error)
    finally:
        if app.poll() is None:
            os.killpg(app.pid, signal.SIGTERM)
            try:
                app.wait(timeout=20)
            except subprocess.TimeoutExpired:
                os.killpg(app.pid, signal.SIGKILL)
                app.wait()
        result["app_exit"] = app.returncode
        result["app_output_tail"] = app.stdout.read().decode("utf-8", "replace")[-4000:] if app.stdout else ""
    decoded = [s for s in samples if s["frame"] is not None]
    result["samples"] = samples
    result["sample_count"] = len(samples)
    result["undecodable_samples"] = len(samples) - len(decoded)
    if len(decoded) >= 2:
        # Expected picture: start frame + elapsed * fps (source frame = timeline + offset).
        drift = [(s["frame"] - args.offset - args.start_frame) / args.fps - s["t"] for s in decoded]
        first = drift[0]
        result["picture_minus_wall_seconds"] = dict(first=first, last=drift[-1], minimum=min(drift), maximum=max(drift),
                                                    change_first_to_last=drift[-1] - first)
    apps = [(s["t"], s["app_rss_kb"]) for s in samples if s["app_rss_kb"]]
    if apps:
        minute = [kb for t, kb in apps if t <= 60] or [apps[0][1]]
        late = [kb for t, kb in apps if t >= apps[-1][0] - 60] or [apps[-1][1]]
        result["app_rss_kb"] = dict(first_minute_max=max(minute), last_minute_max=max(late), maximum=max(kb for _, kb in apps))
    totals = []
    for s in samples:
        values = [v for v in s["worker_rss_kb"].values() if v]
        if values:
            totals.append((s["t"], sum(values)))
    if totals:
        minute = [kb for t, kb in totals if t <= 60] or [totals[0][1]]
        late = [kb for t, kb in totals if t >= totals[-1][0] - 60] or [totals[-1][1]]
        result["worker_rss_kb"] = dict(first_minute_max=max(minute), last_minute_max=max(late), maximum=max(kb for _, kb in totals))
    Path(args.report).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "samples"}, indent=2))
    return 0 if "error" not in result else 1


if __name__ == "__main__":
    sys.exit(main())
