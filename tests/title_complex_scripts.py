"""Titles in complex scripts and the R24 typography controls, rendered for real.

Every case renders a 1280x720 title through `preview` and `export` with the media
worker; the lossless master is decoded independently and the preview must equal the
nearest-fitted master (<= 2 codes), as in title_typography.py. Shaped widths are
compared with an independent renderer (Pillow + libraqm: HarfBuzz and FriBidi) and
with the same renderer without shaping as a control. Each typography control is
measured against a render without it. Out-of-range values are refused with no output.
"""

import argparse
import copy
import json
import os
from pathlib import Path
import subprocess
import tempfile

import numpy as np

from filter_order import run
from media_runtime import tool
import title_fonts

W, H = 1280, 720
BG = (80, 110, 140)
SIZE = 72


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--worker", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    binary, worker = args.binary.resolve(), args.worker.resolve()
    ffmpeg = tool(worker, "ffmpeg")
    report = {"cases": {}}
    with tempfile.TemporaryDirectory(prefix="genesis-title-scripts-") as temporary:
        root = Path(temporary)
        raw, source = root / "source.rgb", root / "source.mkv"
        raw.write_bytes(bytes(BG) * (W * H) * 11)
        run([ffmpeg, "-nostdin", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
             "-r", "30", "-i", raw, "-frames:v", "11", "-c:v", "ffv1", "-pix_fmt", "bgr0", source])
        env = dict(os.environ, GENESIS_GCOMPOSE=str(worker), GENESIS_SCRATCH=str(root / "scratch"))
        env.pop("GENESIS_FAKE_PROVIDER", None)
        project = root / "title.air"
        run([binary, "probe", source, root / "ui.png", project], env)
        base = json.loads(project.read_text(encoding="utf-8"))
        base["sequences"][0].update(width=W, height=H, fps=30)
        base["clips"][0].update(length=11)
        clip = base["clips"][0]["id"]

        def document(params, frame=0, content="AIR Title 2026", keys=()):
            doc = copy.deepcopy(base)
            doc.update(filters=[dict(id=80, clip=clip, kind="text", order=0, enabled=True)],
                       filter_params=[dict(filter=80, name=n, value=v) for n, v in
                                      dict(dict(size=SIZE, x=0, y=0), **params).items()],
                       filter_text_params=[dict(filter=80, name="content", value=content)], keys=[])
            for name, points in keys:
                if name not in doc["names"]:
                    doc["names"].append(name)
                doc["keys"] += [dict(clip=clip, owner=doc["clips"][0]["owner"], param=doc["names"].index(name) + 1,
                                     frame=f, value=v, interp=2) for f, v in points]
            doc["program"]["frame"] = frame
            return doc

        def decode(path, frame=0):
            # The 16-bit master holds exact 8-to-16-bit expansions (v * 257). Read it at 16 bits and
            # round every sample to 8 bits exactly, round(v * 255 / 65535), so the background reads BG
            # (ffmpeg's own rgb24 conversion reads 140 * 257 as 141).
            wide = run([ffmpeg, "-nostdin", "-v", "error", "-i", path, "-vf", f"select=eq(n\\,{frame})",
                        "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb48le", "pipe:1"])
            samples = np.frombuffer(wide, dtype="<u2").astype(np.uint32)
            return ((samples * 255 + 32767) // 65535).astype(np.uint8).tobytes()

        def render(name, params, frame=0, **extra):
            doc = document(params, frame, **extra)
            path = root / f"{name}.air"
            path.write_text(json.dumps(doc), encoding="utf-8")
            preview, master = root / f"{name}.png", root / f"{name}.mkv"
            run([binary, "preview", preview, path], env)
            run([binary, "export", master, path], env)
            pixels = decode(master, frame)
            assert len(pixels) == W * H * 3, name
            shown = run([ffmpeg, "-nostdin", "-v", "error", "-i", preview, "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"])
            assert len(shown) == 640 * 360 * 3, name
            fitted = bytearray(640 * 360 * 3)
            for y in range(360):
                for x in range(640):
                    start = ((y * H // 360) * W + x * W // 640) * 3
                    fitted[(y * 640 + x) * 3:(y * 640 + x) * 3 + 3] = pixels[start:start + 3]
            worst = max(abs(a - b) for a, b in zip(shown, fitted))
            assert worst <= 2, (name, "preview differs from master", worst)
            return pixels

        def stats(pixels):
            white = dark = red = partial = 0
            xs, ys = [], []
            top_rgb, bottom_rgb = [0, 0, 0, 0], [0, 0, 0, 0]
            for i in range(0, len(pixels), 3):
                r, g, b = pixels[i], pixels[i + 1], pixels[i + 2]
                y = (i // 3) // W
                if r > 225 and g > 225 and b > 225: white += 1
                if r < 40 and g < 40 and b < 40: dark += 1
                if r > 180 and g < 60 and b < 60: red += 1
                if (r, g, b) != BG and r < BG[0] and g < BG[1] and b < BG[2] and r > 40: partial += 1
                if abs(r - BG[0]) + abs(g - BG[1]) + abs(b - BG[2]) > 60:
                    xs.append((i // 3) % W)
                    ys.append(y)
            return dict(white=white, dark=dark, red=red, partial=partial,
                        left=min(xs) if xs else None, right=max(xs) if xs else None,
                        top=min(ys) if ys else None, bottom=max(ys) if ys else None)

        def band(pixels, y0, y1, channel):
            values = [pixels[(y * W + x) * 3 + channel] for y in range(y0, y1) for x in range(W)
                      if pixels[(y * W + x) * 3:(y * W + x) * 3 + 3] != bytes(BG)]
            return sum(values) / max(1, len(values))

        def case(name, condition, **values):
            report["cases"][name] = dict(passed=bool(condition), **values)
            assert condition, (name, values)

        cap = SIZE * H / 856.0
        px = max(4, round(cap / 0.729))
        # Complex scripts: ink width against HarfBuzz/FriBidi (raqm) and an unshaped control.
        for name, text in (("arabic", "مرحبا بالعالم"), ("hebrew-points", "בְּרֵאשִׁית בָּרָא"),
                           ("devanagari", "हिन्दी क्षत्रिय"), ("mixed-bidi", "Title مرحبا 2026")):
            s = stats(render(name, dict(shadow=0), content=text))
            ink = s["right"] - s["left"] + 1
            oracle = title_fonts.widths(text, px)
            if oracle is None:
                case(name, ink > 40, ink=ink, oracle="Pillow with libraqm not installed: width oracle not run")
                continue
            shaped, unshaped, face = oracle
            # Where shaping changes the width (joining, conjuncts) the unshaped control must be farther away.
            discriminates = abs(shaped - unshaped) > 10
            case(name, abs(ink - shaped) <= max(6, 0.03 * shaped) and
                 (not discriminates or abs(ink - unshaped) > abs(ink - shaped)),
                 ink=ink, raqm=shaped, basic=unshaped, face=face)
        # Kerning and ligatures switch.
        kerned = stats(render("kerning-on", dict(shadow=0), content="AVATAR To"))
        unkerned = stats(render("kerning-off", dict(shadow=0, kerning=0), content="AVATAR To"))
        case("kerning", (unkerned["right"] - unkerned["left"]) > (kerned["right"] - kerned["left"]) + 3,
             on=kerned["right"] - kerned["left"], off=unkerned["right"] - unkerned["left"])
        # Tracking: 10 px at 856 rows, nine gaps between ten clusters.
        plain = stats(render("tracking-0", dict(shadow=0), content="TRACKING10"))
        tracked = stats(render("tracking-10", dict(shadow=0, tracking=10), content="TRACKING10"))
        grow = (tracked["right"] - tracked["left"]) - (plain["right"] - plain["left"])
        case("tracking", abs(grow - 9 * 10 * H / 856.0) <= 3, grow=grow, expected=9 * 10 * H / 856.0)
        # Line spacing doubles the distance between two rows.
        rows1 = stats(render("leading-1", dict(shadow=0), content="ONE\nTWO"))
        rows2 = stats(render("leading-2", dict(shadow=0, leading=2), content="ONE\nTWO"))
        pitch = 1.3 * cap
        case("line-spacing", abs((rows2["bottom"] - rows1["bottom"]) - pitch) <= 3,
             extra=rows2["bottom"] - rows1["bottom"], expected=pitch)
        # Start/end alignment follows the paragraph direction; direction can be forced.
        start_rtl = stats(render("start-hebrew", dict(shadow=0, align=3), content="שלום עולם"))
        end_rtl = stats(render("end-hebrew", dict(shadow=0, align=4), content="שלום עולם"))
        start_ltr = stats(render("start-latin", dict(shadow=0, align=3), content="Hello"))
        forced = stats(render("forced-rtl", dict(shadow=0, align=3, direction=2), content="Hello"))
        case("align-start-rtl", abs(start_rtl["right"] - W / 2) <= 8, right=start_rtl["right"])
        case("align-end-rtl", abs(end_rtl["left"] - W / 2) <= 8, left=end_rtl["left"])
        case("align-start-ltr", abs(start_ltr["left"] - W / 2) <= 8, left=start_ltr["left"])
        case("direction-rtl", abs(forced["right"] - W / 2) <= 8 and forced["left"] < W / 2 - 50, **forced)
        # Wrap width: a long title becomes several rows within the width.
        long_text = "The quick brown fox jumps over the lazy dog"
        one_row = stats(render("wrap-off", dict(shadow=0), content=long_text))
        wrapped = stats(render("wrap-03", dict(shadow=0, wrap=0.3), content=long_text))
        case("wrap", wrapped["bottom"] - wrapped["top"] > 2.5 * (one_row["bottom"] - one_row["top"]) and
             wrapped["right"] - wrapped["left"] <= 0.3 * W + 4, rows_height=wrapped["bottom"] - wrapped["top"],
             width=wrapped["right"] - wrapped["left"])
        # Outline colour, shadow softness/distance/opacity, gradient.
        red_ring = stats(render("outline-red", dict(shadow=0, outline=4, outline_r=1, outline_g=0, outline_b=0)))
        black_ring = stats(render("outline-black", dict(shadow=0, outline=4)))
        case("outline-colour", red_ring["red"] > 2000 and black_ring["red"] == 0, red=red_ring["red"])
        hard = stats(render("shadow-hard", dict(shadow=1, shadow_distance=6)))
        soft = stats(render("shadow-soft", dict(shadow=1, shadow_distance=6, shadow_softness=8)))
        case("shadow-softness", soft["partial"] > 3 * max(1, hard["partial"]), soft=soft["partial"], hard=hard["partial"])
        half = render("shadow-half", dict(shadow=1, shadow_distance=6, shadow_opacity=0.5))
        darkest = min(half[i] for i in range(0, len(half), 3))
        case("shadow-opacity", abs(darkest - round(BG[0] * 0.5)) <= 3, darkest=darkest, expected=round(BG[0] * 0.5))
        graded = render("gradient", dict(shadow=0, gradient=1, color_r=1, color_g=0, color_b=0, color2_r=0,
                                          color2_g=0, color2_b=1), content="HHHH")
        g = stats(graded)
        third = (g["bottom"] - g["top"]) // 3
        case("gradient", band(graded, g["top"], g["top"] + third, 0) > band(graded, g["bottom"] - third, g["bottom"], 0) + 60
             and band(graded, g["bottom"] - third, g["bottom"], 2) > band(graded, g["top"], g["top"] + third, 2) + 60)
        # Keyed tracking animates.
        keys = (("text.tracking", ((0, 0.0), (10, 20.0))),)
        k0 = stats(render("keyed-tracking-0", dict(shadow=0), frame=0, keys=keys, content="KEYED"))
        k10 = stats(render("keyed-tracking-10", dict(shadow=0), frame=10, keys=keys, content="KEYED"))
        case("keyed-tracking", (k10["right"] - k10["left"]) - (k0["right"] - k0["left"]) > 50,
             first=k0["right"] - k0["left"], last=k10["right"] - k10["left"])
        # Refusals.
        for name, params, message in (("bad-tracking", dict(tracking=200), "text tracking is out of range"),
                                      ("bad-leading", dict(leading=5), "text line spacing is out of range"),
                                      ("bad-direction", dict(direction=3), "text direction is out of range"),
                                      ("bad-align", dict(align=5), "text alignment is out of range"),
                                      ("bad-wrap", dict(wrap=2), "text wrap width is out of range"),
                                      ("bad-kerning", dict(kerning=0.5), "text kerning must be 0 or 1"),
                                      ("bad-gradient", dict(gradient=2), "text gradient must be 0 or 1"),
                                      ("bad-outline-colour", dict(outline_r=2), "text outline colour channels must be between 0 and 1"),
                                      ("bad-softness", dict(shadow_softness=50), "text shadow softness is out of range"),
                                      ("bad-missing", dict(), "no installed font has a glyph for U+10FFFD")):
            path = root / f"{name}.air"
            content = "A􏿽" if name == "bad-missing" else "AIR Title 2026"
            path.write_text(json.dumps(document(params, content=content)), encoding="utf-8")
            done = subprocess.run([str(binary), "export", str(root / f"{name}.mkv"), str(path)], env=env,
                                  capture_output=True, text=True, timeout=90,
                                  creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            case(name, done.returncode != 0 and message in done.stdout + done.stderr and
                 not (root / f"{name}.mkv").exists(), exit=done.returncode)
    report["passed"] = all(c["passed"] for c in report["cases"].values())
    if args.report:
        args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Title complex scripts: {len(report['cases'])} cases passed")


if __name__ == "__main__":
    main()
