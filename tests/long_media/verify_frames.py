#!/usr/bin/env python3
"""Whole-file frame identity: decode every frame's barcode and compare with the expected
source frame of each output frame (default: output frame i shows source frame i + offset).
Reports first faults, skipped/repeated/undecodable counts; streams, so any length works.
Dev/oracle tool: run through ~/h3-air/bin/capped.sh."""
import argparse
import json
import sys

sys.path.insert(0, __import__("os").path.dirname(__file__))
import barcode  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("video")
    parser.add_argument("--offset", type=int, default=0, help="source frame shown by output frame 0")
    parser.add_argument("--rect", help="x,y,w,h of the placed picture carrying the code")
    parser.add_argument("--expect-frames", type=int)
    parser.add_argument("--report")
    args = parser.parse_args()
    rect = tuple(int(v) for v in args.rect.split(",")) if args.rect else None
    total = undecodable = wrong = repeats = skips = 0
    faults = []
    previous = None
    for index, number in enumerate(barcode.frames(args.video, rect)):
        total += 1
        expected = index + args.offset
        if number is None:
            undecodable += 1
            if len(faults) < 20:
                faults.append(dict(frame=index, expected=expected, decoded=None))
        elif number != expected:
            wrong += 1
            if len(faults) < 20:
                faults.append(dict(frame=index, expected=expected, decoded=number))
        if number is not None and previous is not None:
            if number == previous:
                repeats += 1
            elif number > previous + 1:
                skips += number - previous - 1
        if number is not None:
            previous = number
    ok = undecodable == 0 and wrong == 0 and (args.expect_frames is None or total == args.expect_frames)
    result = dict(video=args.video, frames=total, expected_frames=args.expect_frames, offset=args.offset,
                  rect=rect, undecodable=undecodable, wrong=wrong, repeated=repeats, skipped=skips,
                  first_faults=faults, ok=ok)
    encoded = json.dumps(result, indent=2)
    if args.report:
        with open(args.report, "w", encoding="utf-8") as handle:
            handle.write(encoded + "\n")
    print(encoded)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
