#!/usr/bin/env python3
"""Decode the make_source.sh frame-number barcode from every frame of a video, streamed.

ffmpeg crops the barcode strip (optionally inside a placed rectangle), area-averages it to
24x2 gray cells and pipes 48 bytes per frame. A frame decodes only when all four guards
hold and every bit cell is the complement of its inverted twin, so a damaged or absent
strip reads as None, never as a wrong number.
Dev/oracle tool: run through ~/h3-air/bin/capped.sh.
"""
import argparse
import json
import subprocess
import sys


def decode_cells(cells, margin=40):
    top, bottom = cells[:24], cells[24:]
    if not (top[0] > 128 + margin and top[21] < 128 - margin and top[22] > 128 + margin and top[23] < 128 - margin):
        return None
    if not (bottom[0] < 128 - margin and bottom[21] > 128 + margin and bottom[22] < 128 - margin and bottom[23] > 128 + margin):
        return None
    value = 0
    for bit in range(20):
        a, b = top[1 + bit], bottom[1 + bit]
        if abs((a - 128) + (b - 128)) > 2 * margin or abs(a - 128) < margin:
            return None
        if a > 128:
            value |= 1 << bit
    return value


def frames(path, rect=None, strip_fraction=None, ffmpeg="ffmpeg", start=None, duration=None):
    """Yield decoded frame numbers (or None) for every decoded frame of `path`.

    rect = (x, y, w, h): the placed picture whose top strip carries the code; the strip is
    h // 22 // 2 * 2 tall, as make_source.sh draws it for that picture height.
    """
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=width,height", "-of", "json", path], capture_output=True, text=True, check=True)
    stream = json.loads(probe.stdout)["streams"][0]
    x, y, w, h = rect if rect else (0, 0, stream["width"], stream["height"])
    strip = h // 22 // 2 * 2 if strip_fraction is None else max(2, int(round(h * strip_fraction)))
    command = [ffmpeg, "-nostdin", "-v", "error"]
    if start is not None:
        command += ["-ss", str(start)]
    command += ["-i", path]
    if duration is not None:
        command += ["-t", str(duration)]
    # Shrink each cell to its inner half before averaging so edge ringing cannot reach it.
    command += ["-map", "0:v:0", "-fps_mode", "passthrough", "-vf", f"crop={w}:{strip}:{x}:{y},scale=96:8:flags=area,crop=96:8:0:0,format=gray",
                "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    process = subprocess.Popen(command, stdout=subprocess.PIPE)
    size = 96 * 8
    try:
        while True:
            block = process.stdout.read(size)
            if len(block) < size:
                break
            cells = []
            for row in (2, 6):  # centre lines of the two code rows (rows 0-3 and 4-7)
                line = block[row * 96:(row + 1) * 96]
                cells += [sum(line[c * 4 + 1:c * 4 + 3]) / 2 for c in range(24)]
            yield decode_cells(cells)
    finally:
        process.stdout.close()
        process.wait()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("video")
    parser.add_argument("--rect", help="x,y,w,h of the placed picture")
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    rect = tuple(int(v) for v in args.rect.split(",")) if args.rect else None
    count = 0
    for number in frames(args.video, rect):
        print(count, number)
        count += 1
        if args.limit and count >= args.limit:
            break
    return 0


if __name__ == "__main__":
    sys.exit(main())
