#!/usr/bin/env python3
"""HDR finishing gate: decoded PQ/HLG sources, linear-light compositing, mastering metadata.

Synthetic sources are generated on disk with FFmpeg (FFV1 10-bit 4:4:4, BT.2020, narrow range,
PQ or HLG tags) and every expectation comes from hdr_reference.py, an independent f64
implementation of ITU-R BT.2100-2:

1. Decode: every nominal 10-bit PQ code 64..940 reaches the 16-bit PQ/BT.2020 master as
   round(E' * 65535); control: the SDR export of the same ramp is tone mapped (not PQ).
2. HLG: eight HLG grey patches reach the PQ master as PQ(HLG EOTF(E', 1000 cd/m2)).
3. Linear light: a six-frame crossfade from a 1004 cd/m2 PQ clip to a 0.99 cd/m2 PQ clip, and
   a 50 % opacity overlay, follow PQ^-1(w PQ(a) + (1 - w) PQ(b)) with --linear; without it
   they follow the encoded mix w a + (1 - w) b (the control: the two differ by up to ~40 %
   of the code range at w = 0.5). SDR sources with --linear follow BT.1886 gamma 2.4.
4. Metadata: ST 2086 mastering display and CTA-861.3 content light level are written to the
   FFV1/Matroska and HEVC/MP4 masters (and the HEVC SEI) exactly as given; absent without
   flags; a malformed value is refused before rendering. The measured MaxCLL/MaxFALL report
   equals the reference computed from the decoded master.
"""
import argparse
from fractions import Fraction
import json
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hdr_reference as ref  # noqa: E402
from media_runtime import tool  # noqa: E402

checks, failures = 0, []


def expect(condition, message):
    global checks
    checks += 1
    if not condition:
        failures.append(message)
    return condition


def run(argv, env=None, ok=(0,), timeout=300):
    done = subprocess.run([str(a) for a in argv], env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)
    if done.returncode not in ok:
        raise SystemExit(f"{[str(a) for a in argv[:4]]} exited {done.returncode}\n{done.stdout[-3000:]}\n{done.stderr[-3000:]}")
    return done


def write_source(ffmpeg, path, width, height, frames, luma, transfer, rate=30):
    raw = Path(str(path) + ".yuv")
    y = b"".join(struct.pack("<H", luma(x, row)) for row in range(height) for x in range(width))
    neutral = struct.pack("<H", 512) * (width * height)
    raw.write_bytes((y + neutral + neutral) * frames)
    tags = f"color_primaries=bt2020:color_trc={transfer}:colorspace=bt2020nc:range=tv"
    run([ffmpeg, "-nostdin", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "yuv444p10le",
         "-s", f"{width}x{height}", "-r", str(rate), "-i", raw, "-vf", f"setparams={tags}",
         "-c:v", "ffv1", "-level", "3", "-color_primaries", "bt2020", "-color_trc", transfer,
         "-colorspace", "bt2020nc", "-color_range", "tv", path])
    raw.unlink()


def write_sdr(ffmpeg, path, rgb):
    raw = Path(str(path) + ".rgb")
    raw.write_bytes(bytes(rgb) * (320 * 180 * 30))
    run([ffmpeg, "-nostdin", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "320x180",
         "-r", "30", "-i", raw, "-c:v", "ffv1", "-pix_fmt", "gbrp", path])
    raw.unlink()


def decode16(ffmpeg, path):
    done = subprocess.run([str(ffmpeg), "-nostdin", "-v", "error", "-i", str(path), "-an", "-f", "rawvideo",
                           "-pix_fmt", "rgb48le", "pipe:1"], capture_output=True, timeout=300)
    assert done.returncode == 0, done.stderr
    return done.stdout


def pixel(data, width, height, frame, x, y):
    at = ((frame * height + y) * width + x) * 6
    return struct.unpack("<HHH", data[at:at + 6])


def project_for(binary, env, source, root, name, width, height):
    project = root / f"{name}.air"
    run([binary, "probe", source, root / f"{name}.png", project], env)
    doc = json.loads(project.read_text(encoding="utf-8"))
    doc["sequences"][0].update(width=width, height=height, fps=30)
    return project, doc


def export(binary, env, doc, project, output, flags, ok=(0,)):
    project.write_text(json.dumps(doc), encoding="utf-8")
    return run([binary, "export", output, project, *flags], env, ok=ok)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--worker", type=Path, required=True)
    parser.add_argument("--keep", type=Path, help="keep fixtures and masters here")
    args = parser.parse_args()
    binary, worker = args.binary.resolve(), args.worker.resolve()
    ffmpeg, ffprobe = tool(worker, "ffmpeg"), tool(worker, "ffprobe")
    temporary = None if args.keep else tempfile.TemporaryDirectory(prefix="genesis-hdr-")
    root = args.keep.resolve() if args.keep else Path(temporary.name)
    root.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, GENESIS_GCOMPOSE=str(worker), GENESIS_SCRATCH=str(root / "scratch"))
    env.pop("GENESIS_FAKE_PROVIDER", None)

    # ---- 1. PQ decode round trip, every nominal code -------------------------------------
    ramp = root / "pq-ramp.mkv"
    # The worker composes at least 16 x 16; column 877 repeats code 940.
    write_source(ffmpeg, ramp, 878, 16, 2, lambda x, y: min(x + 64, 940), "smpte2084")
    project, doc = project_for(binary, env, ramp, root, "ramp", 878, 16)
    doc["clips"][0].update(length=1)
    master = root / "ramp-hdr.mkv"
    export(binary, env, doc, project, master, ["--hdr"])
    data = decode16(ffmpeg, master)
    worst = 0
    for x in range(877):
        want = round(ref.narrow_value(x + 64) * 65535)
        got = pixel(data, 878, 16, 0, x, 8)
        worst = max(worst, max(abs(v - want) for v in got))
    expect(worst <= 1, f"PQ ramp: worst 16-bit difference {worst}")
    print(f"1. PQ decode: 877 nominal 10-bit codes reach the PQ master within {worst} of 65535", flush=True)
    sdr = root / "ramp-sdr.mkv"
    export(binary, env, doc, project, sdr, [])
    sdr_data = decode16(ffmpeg, sdr)
    differs = sum(abs(pixel(sdr_data, 878, 16, 0, x, 8)[1] - round(ref.narrow_value(x + 64) * 65535)) > 1000
                  for x in range(877))
    expect(differs > 400, f"control: SDR export should tone map the PQ ramp ({differs} codes differ)")

    # ---- 2. HLG source into the PQ master ---------------------------------------------------
    codes = [64, 200, 350, 500, 600, 700, 800, 940]
    hlg = root / "hlg.mkv"
    write_source(ffmpeg, hlg, 320, 16, 2, lambda x, y: codes[x // 40], "arib-std-b67")
    project, doc = project_for(binary, env, hlg, root, "hlg", 320, 16)
    doc["clips"][0].update(length=1)
    master = root / "hlg-hdr.mkv"
    export(binary, env, doc, project, master, ["--hdr"])
    data = decode16(ffmpeg, master)
    hlg_rows = []
    for k, code in enumerate(codes):
        nits = ref.hlg_eotf_gray(ref.narrow_value(code), 1000.0)
        want = ref.pq_inverse(nits) * 65535
        got = pixel(data, 320, 16, 0, k * 40 + 20, 8)[1]
        hlg_rows.append((code, round(nits, 3), round(want), got))
        expect(abs(got - want) <= 24, f"HLG code {code}: {got} vs {want:.1f} ({nits:.3f} cd/m2)")
    print("2. HLG -> PQ master (code, cd/m2, expected, got): " + "; ".join(map(str, hlg_rows)), flush=True)

    # ---- 3. Linear-light crossfade and opacity ----------------------------------------------
    white_code, dim_code = ref.narrow_code(ref.pq_inverse(1000.0)), ref.narrow_code(ref.pq_inverse(1.0))
    a_sig, b_sig = ref.narrow_value(white_code), ref.narrow_value(dim_code)
    bright, dim = root / "pq-bright.mkv", root / "pq-dim.mkv"
    write_source(ffmpeg, bright, 320, 180, 30, lambda x, y: white_code, "smpte2084")
    write_source(ffmpeg, dim, 320, 180, 30, lambda x, y: dim_code, "smpte2084")
    project, base = project_for(binary, env, bright, root, "fade", 320, 180)
    first = base["clips"][0]
    doc = json.loads(json.dumps(base))
    doc["sources"].append(dict(base["sources"][0], id=90, path=str(dim)))
    doc["clips"] = [dict(first, length=12), dict(first, id=92, source=90, start=12, length=12)]
    doc["names"].append("crossfade")
    doc["transitions"] = [dict(id=93, owner=first["owner"], track=first["track"], center=12, duration=6,
                               kind=len(doc["names"]))]
    doc["next_id"] = 100

    def linear_mix(w, a, b):
        return ref.pq_inverse(w * ref.pq_eotf(a) + (1 - w) * ref.pq_eotf(b))

    results = {}
    for mode, flags in (("encoded", ["--hdr"]), ("linear", ["--hdr", "--linear"])):
        master = root / f"fade-{mode}.mkv"
        export(binary, env, doc, project, master, flags)
        data = decode16(ffmpeg, master)
        rows = []
        # Compositing is checked against the decoded endpoints (frames 9 and 15), which test 1's
        # decode check ties to the source codes.
        a_got = pixel(data, 320, 180, 9, 160, 90)[1] / 65535
        b_got = pixel(data, 320, 180, 15, 160, 90)[1] / 65535
        expect(abs(a_got - a_sig) * 65535 <= 1 and abs(b_got - b_sig) * 65535 <= 1,
               f"{mode} crossfade endpoints {a_got * 65535:.1f} {b_got * 65535:.1f} vs {a_sig * 65535:.1f} {b_sig * 65535:.1f}")
        for frame in range(9, 16):
            w = (frame - 9) / 6
            got = pixel(data, 320, 180, frame, 160, 90)[1] / 65535
            enc = w * b_got + (1 - w) * a_got
            lin = linear_mix(1 - w, a_got, b_got)
            want = lin if mode == "linear" else enc
            other = enc if mode == "linear" else lin
            expect(abs(got - want) * 65535 <= 1, f"{mode} crossfade frame {frame} w={w:.3f}: {got:.6f} vs {want:.6f}")
            if 0 < w < 1:
                expect(abs(got - other) * 65535 > 1000, f"control {mode} frame {frame}: differs from the other model")
            rows.append((frame, round(w, 3), round(got * 65535), round(want * 65535, 2)))
        results[mode] = rows
    print("3. crossfade 1004 -> 0.99 cd/m2 (frame, incoming weight, got, expected) encoded: "
          f"{results['encoded']}; linear: {results['linear']}", flush=True)

    # 50 % opacity overlay of the bright clip over the dim one.
    doc = json.loads(json.dumps(base))
    doc["sources"].append(dict(base["sources"][0], id=90, path=str(dim)))
    doc["clips"] = [dict(first, source=90, length=6)]
    track = next(t for t in doc["tracks"] if t["kind"] == 0 and t["id"] != first["track"])
    doc["clips"].append(dict(first, id=94, track=track["id"], length=6))
    doc["filters"] = [dict(id=95, clip=94, kind="opacity", order=0, enabled=True)]
    doc["filter_params"] = [dict(filter=95, name="level", value=0.5)]
    doc["next_id"] = 100
    for mode, flags in (("encoded", ["--hdr"]), ("linear", ["--hdr", "--linear"])):
        master = root / f"opacity-{mode}.mkv"
        export(binary, env, doc, project, master, flags)
        got = pixel(decode16(ffmpeg, master), 320, 180, 2, 160, 90)[1] / 65535
        want = linear_mix(0.5, a_got, b_got) if mode == "linear" else 0.5 * (a_got + b_got)
        expect(abs(got - want) * 65535 <= 1, f"{mode} 50% opacity: {got:.6f} vs {want:.6f}")
        print(f"3. opacity 0.5 {mode}: got {round(got * 65535)} expected {round(want * 65535)}", flush=True)

    # SDR working space with --linear: BT.1886 gamma 2.4.
    red, blue = (231, 31, 47), (21, 61, 219)
    sa, sb = root / "sdr-a.mkv", root / "sdr-b.mkv"
    write_sdr(ffmpeg, sa, red)
    write_sdr(ffmpeg, sb, blue)
    project, sbase = project_for(binary, env, sa, root, "sdr", 320, 180)
    sfirst = sbase["clips"][0]
    doc = json.loads(json.dumps(sbase))
    doc["sources"].append(dict(sbase["sources"][0], id=90, path=str(sb)))
    doc["clips"] = [dict(sfirst, length=12), dict(sfirst, id=92, source=90, start=12, length=12)]
    doc["names"].append("crossfade")
    doc["transitions"] = [dict(id=93, owner=sfirst["owner"], track=sfirst["track"], center=12, duration=6,
                               kind=len(doc["names"]))]
    doc["next_id"] = 100
    master = root / "sdr-linear.mkv"
    export(binary, env, doc, project, master, ["--linear"])
    data = decode16(ffmpeg, master)
    worst = 0
    first, last = pixel(data, 320, 180, 9, 160, 90), pixel(data, 320, 180, 15, 160, 90)
    expect(list(first) == [v * 257 for v in red] and list(last) == [v * 257 for v in blue],
           f"SDR endpoints {first} {last} are the 8-bit sources times 257")
    for frame in range(9, 16):
        w = (frame - 9) / 6
        got = pixel(data, 320, 180, frame, 160, 90)
        want = [((1 - w) * (a / 65535) ** 2.4 + w * (b / 65535) ** 2.4) ** (1 / 2.4) * 65535 for a, b in zip(first, last)]
        worst = max(worst, max(abs(g - v) for g, v in zip(got, want)))
    expect(worst <= 1, f"SDR linear crossfade worst difference {worst:.2f}")
    print(f"3. SDR --linear crossfade: worst 16-bit difference {worst:.2f} from BT.1886 gamma-2.4 mixing", flush=True)

    # ---- 4. Mastering metadata and measured content light ----------------------------------
    project, doc = project_for(binary, env, bright, root, "meta", 320, 180)
    doc["clips"][0].update(length=4)
    md = "G(13250,34500)B(7500,3000)R(34000,16000)WP(15635,16450)L(10000000,1)"
    report = root / "light.txt"
    for output in (root / "meta.mkv", root / "meta.mp4"):
        export(binary, env, doc, project, output, ["--hdr", "--master-display", md, "--max-cll", "1000,400",
                                                  "--light-report", report])
        stream = json.loads(run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_streams", "-of", "json",
                                 output]).stdout)["streams"][0]
        side = {s["side_data_type"]: s for s in stream.get("side_data_list", [])}
        mdm = side.get("Mastering display metadata", {})
        cll = side.get("Content light level metadata", {})
        want_md = {"red_x": "34000/50000", "red_y": "16000/50000", "green_x": "13250/50000", "green_y": "34500/50000",
                   "blue_x": "7500/50000", "blue_y": "3000/50000", "white_point_x": "15635/50000",
                   "white_point_y": "16450/50000", "min_luminance": "1/10000", "max_luminance": "10000000/10000"}
        if output.suffix == ".mkv":
            expect(all(k in mdm and Fraction(mdm[k]) == Fraction(v) for k, v in want_md.items()),
                   f"{output.name} mastering display {mdm}")
            expect(cll.get("max_content") == 1000 and cll.get("max_average") == 400, f"{output.name} content light {cll}")
        else:
            frames = json.loads(run([ffprobe, "-v", "error", "-select_streams", "v:0", "-read_intervals", "%+#1",
                                     "-show_frames", "-of", "json", output]).stdout)["frames"]
            sei = {d.get("side_data_type"): d for d in frames[0].get("side_data_list", [])} if frames else {}
            fmdm = sei.get("Mastering display metadata", {})
            fcll = sei.get("Content light level metadata", {})
            expect(all(k in fmdm and Fraction(fmdm[k]) == Fraction(v) for k, v in want_md.items()),
                   f"{output.name} HEVC SEI mastering display {fmdm}")
            expect(fcll.get("max_content") == 1000 and fcll.get("max_average") == 400, f"{output.name} HEVC SEI content light {fcll}")
            mdm, cll = mdm or fmdm, cll or fcll
        expect(stream.get("color_transfer") == "smpte2084" and stream.get("color_primaries") == "bt2020",
               f"{output.name} tags {stream.get('color_transfer')} {stream.get('color_primaries')}")
        print(f"4. {output.name}: {stream['codec_name']} {stream['pix_fmt']} mastering {mdm.get('max_luminance')} "
              f"min {mdm.get('min_luminance')}, MaxCLL {cll.get('max_content')} MaxFALL {cll.get('max_average')}", flush=True)
        measured = report.read_text().split()
        # The worker measures the RGB master before the encoder: the decoded lossless master.
        nits = ref.pq_eotf(pixel(decode16(ffmpeg, root / "meta.mkv"), 320, 180, 0, 160, 90)[1] / 65535)
        expect(abs(float(measured[0]) - nits) < 0.01 and abs(float(measured[1]) - nits) < 0.01 and measured[2] == "4",
               f"measured content light {measured} vs {nits:.4f}")
        print(f"4. measured content light {measured} (reference {nits:.4f} cd/m2)", flush=True)
        report.unlink()
    plain = root / "plain.mkv"
    export(binary, env, doc, project, plain, ["--hdr"])
    stream = json.loads(run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_streams", "-of", "json",
                             plain]).stdout)["streams"][0]
    expect(not stream.get("side_data_list"), f"control: no metadata without flags {stream.get('side_data_list')}")
    refused = export(binary, env, doc, project, root / "bad.mkv", ["--hdr", "--max-cll", "1000"], ok=(2,))
    expect("GA_HDR_METADATA" in refused.stdout + refused.stderr and not (root / "bad.mkv").exists(),
           "a malformed --max-cll is refused before rendering")

    # ---- 5. HLG masters (--hdr --hlg, BT.2100 HLG for a 1000 cd/m2 display) -------------------
    project, doc = project_for(binary, env, hlg, root, "hlg-out", 320, 16)
    doc["clips"][0].update(length=1)
    master = root / "hlg-hlg.mkv"
    export(binary, env, doc, project, master, ["--hdr", "--hlg"])
    stream = json.loads(run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_streams", "-of", "json",
                             master]).stdout)["streams"][0]
    expect(stream.get("color_transfer") == "arib-std-b67" and stream.get("color_primaries") == "bt2020"
           and not stream.get("side_data_list"), f"HLG master tags {stream.get('color_transfer')} {stream.get('side_data_list')}")
    data = decode16(ffmpeg, master)
    worst = max(abs(pixel(data, 320, 16, 0, k * 40 + 20, 8)[1] - round(ref.narrow_value(code) * 65535))
                for k, code in enumerate(codes))
    expect(worst <= 1, f"HLG source into an HLG master: worst {worst}")
    print(f"5. HLG -> HLG master: eight patches within {worst} of round(E' * 65535); transfer arib-std-b67", flush=True)
    # PQ greys up to 1000 cd/m2 into HLG: E' = OETF((L / 1000)^(1 / 1.2)) for an achromatic pixel.
    project, doc = project_for(binary, env, ramp, root, "ramp-hlg", 878, 16)
    doc["clips"][0].update(length=1)
    master = root / "ramp-hlg.mkv"
    export(binary, env, doc, project, master, ["--hdr", "--hlg"])
    data = decode16(ffmpeg, master)
    rows = []
    worst = 0
    for code in range(64, 724, 4):
        nits = ref.pq_eotf(ref.narrow_value(code))
        want = ref.hlg_oetf((nits / 1000) ** (1 / 1.2)) * 65535
        got = pixel(data, 878, 16, 0, code - 64, 8)[1]
        worst = max(worst, abs(got - want))
        if code in (64, 196, 400, 600, 720):
            rows.append((code, round(nits, 3), round(want), got))
    expect(worst <= 16, f"PQ into HLG: worst {worst:.1f}")
    print(f"5. PQ codes 64..720 (<= 1000 cd/m2) into HLG: worst {worst:.1f} of 65535; samples {rows}", flush=True)
    # SDR white (100 cd/m2) in an HLG master.
    white = root / "sdr-white.mkv"
    write_sdr(ffmpeg, white, (255, 255, 255))
    project, doc = project_for(binary, env, white, root, "white-hlg", 320, 180)
    doc["clips"][0].update(length=1)
    master = root / "white-hlg.mkv"
    export(binary, env, doc, project, master, ["--hdr", "--hlg"])
    got = pixel(decode16(ffmpeg, master), 320, 180, 0, 160, 90)
    want = ref.hlg_oetf(0.1 ** (1 / 1.2)) * 65535
    expect(max(abs(g - want) for g in got) <= 16, f"SDR white in HLG: {got} vs {want:.1f}")
    print(f"5. SDR white (100 cd/m2) in HLG: {got} expected {want:.1f}", flush=True)
    # Linear-light (scene light) crossfade between two HLG greys.
    hlg_a, hlg_b = root / "hlg-a.mkv", root / "hlg-b.mkv"
    write_source(ffmpeg, hlg_a, 320, 180, 30, lambda x, y: 800, "arib-std-b67")
    write_source(ffmpeg, hlg_b, 320, 180, 30, lambda x, y: 200, "arib-std-b67")
    project, hbase = project_for(binary, env, hlg_a, root, "hlg-fade", 320, 180)
    hfirst = hbase["clips"][0]
    doc = json.loads(json.dumps(hbase))
    doc["sources"].append(dict(hbase["sources"][0], id=90, path=str(hlg_b)))
    doc["clips"] = [dict(hfirst, length=12), dict(hfirst, id=92, source=90, start=12, length=12)]
    doc["names"].append("crossfade")
    doc["transitions"] = [dict(id=93, owner=hfirst["owner"], track=hfirst["track"], center=12, duration=6,
                               kind=len(doc["names"]))]
    doc["next_id"] = 100
    master = root / "hlg-fade.mkv"
    export(binary, env, doc, project, master, ["--hdr", "--hlg", "--linear"])
    data = decode16(ffmpeg, master)
    ea, eb = pixel(data, 320, 180, 9, 160, 90)[1] / 65535, pixel(data, 320, 180, 15, 160, 90)[1] / 65535
    worst = 0
    for frame in range(9, 16):
        w = (frame - 9) / 6
        want = ref.hlg_oetf((1 - w) * ref.hlg_inverse_oetf(ea) + w * ref.hlg_inverse_oetf(eb))
        got = pixel(data, 320, 180, frame, 160, 90)[1] / 65535
        worst = max(worst, abs(got - want) * 65535)
    expect(worst <= 2, f"HLG linear crossfade worst {worst:.2f}")
    print(f"5. HLG --linear crossfade (scene light): worst {worst:.2f} of 65535 from the BT.2100 reference", flush=True)

    if failures:
        for message in failures[:40]:
            print("FAIL:", message)
        print(f"HDR finishing: {len(failures)} of {checks} checks failed")
        sys.exit(1)
    print(f"HDR finishing: {checks} checks passed")
    if temporary:
        temporary.cleanup()


if __name__ == "__main__":
    main()
