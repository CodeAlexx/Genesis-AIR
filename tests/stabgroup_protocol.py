"""STABGROUP: planned 3x3 warp of a completed compound group picture.

The worker is driven directly (serve mode). Inputs are authored straight-RGBA
FP32 pictures; the expected output is an independent numpy evaluation of the
documented matrix convention (output -> source, normalized picture coordinates
with origin at the centre and one unit = half the picture height; pixel centres;
bilinear taps clamped to the picture). Both the FP32-file form and the
GPU-snapshot form produced by picture-memory lowering are checked, plus coded
refusals. A worker without STABGROUP fails every positive case (--expect-missing).
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import queue
import subprocess
import threading

import numpy as np

W, H = 96, 64


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def neutral():
    source = (Path(__file__).resolve().parent.parent / "src/timeline_media.ai").read_text(encoding="utf-8")
    body = source.split("fn neutral()", 1)[1].split("\nfn source_path", 1)[0]
    import re
    fields = ["0"] * 109
    for index, value in re.findall(r'put\(values, (\d+), "([^"]+)"\)', body):
        fields[int(index)] = value
    for index in range(27, 33):
        fields[index] = "1"
    return fields


def picture():
    y, x = np.mgrid[0:H, 0:W].astype(float)
    rgba = np.stack([(x * 3 + y) % 97 / 96.0, (np.sin(x / 7) * np.cos(y / 5) + 1) / 2,
                     ((x // 8 + y // 8) % 2) * 0.8 + 0.1, np.clip(0.3 + x / W, 0, 1)], -1)
    return rgba.astype(np.float32)


def warp(src, m):
    """Independent bilinear evaluation of the documented convention (float64)."""
    m = np.asarray(m, float).reshape(3, 3)
    y, x = np.mgrid[0:H, 0:W].astype(float)
    half = H / 2.0
    u, v = (x + 0.5 - W / 2.0) / half, (y + 0.5 - H / 2.0) / half
    su = m[0, 0] * u + m[0, 1] * v + m[0, 2]
    sv = m[1, 0] * u + m[1, 1] * v + m[1, 2]
    sw = m[2, 0] * u + m[2, 1] * v + m[2, 2]
    sx, sy = (su / sw) * half + W / 2.0 - 0.5, (sv / sw) * half + H / 2.0 - 0.5
    x0, y0 = np.floor(sx), np.floor(sy)
    fx, fy = sx - x0, sy - y0
    out = np.zeros(src.shape)
    for dx in (0, 1):
        for dy in (0, 1):
            cx = np.clip(x0 + dx, 0, W - 1).astype(int)
            cy = np.clip(y0 + dy, 0, H - 1).astype(int)
            weight = (fx if dx else 1 - fx) * (fy if dy else 1 - fy)
            out += src[cy, cx] * weight[..., None]
    return out


def rotation(degrees, tx=0.0, ty=0.0, scale=1.0):
    r = math.radians(degrees)
    return [math.cos(r) / scale, -math.sin(r) / scale, tx, math.sin(r) / scale, math.cos(r) / scale, ty, 0, 0, 1]


CASES = {
    "identity": [1, 0, 0, 0, 1, 0, 0, 0, 1],
    "translate": [1, 0, 0.11, 0, 1, -0.07, 0, 0, 1],
    "rotate": rotation(9.0),
    "rotate-scale-shift": rotation(-14.0, 0.05, 0.02, 1.08),
    "perspective": [1.02, 0.03, 0.01, -0.02, 0.98, 0.03, 0.04, -0.03, 1.0],
}


class Worker:
    def __init__(self, binary, log):
        self.child = subprocess.Popen([str(binary), "--serve", "--size", str(W), str(H)], stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=log, text=True)
        self.replies = queue.Queue()
        threading.Thread(target=lambda: [self.replies.put(v.strip()) for v in self.child.stdout] and None,
                         daemon=True).start()

    def send(self, line):
        self.child.stdin.write(line + "\n")
        self.child.stdin.flush()
        return self.replies.get(timeout=60)

    def close(self):
        self.child.stdin.close()
        return self.child.wait(timeout=30)


def matrix_text(m):
    return ",".join(repr(float(v)) for v in m)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker", required=True)
    parser.add_argument("--report", required=True)
    parser.add_argument("--expect-missing", action="store_true",
                        help="record that a worker without STABGROUP refuses every positive case")
    args = parser.parse_args()
    report_path = Path(args.report).resolve()
    assert not report_path.exists(), report_path
    out = report_path.with_suffix("")
    out.mkdir(parents=True, exist_ok=False)
    worker_path = Path(args.worker).resolve()
    log = (out / "worker.stderr").open("w")
    worker = Worker(worker_path, log)
    # The warp evaluates source coordinates in float32 (|x| < 128: ulp 7.6e-6, a few roundings per
    # coordinate) and the sample is a bilinear blend of neighbours differing by at most 1.0, so the
    # output error bound is 4 ulp(128) * 1.0 ~= 3.1e-5. The nudged-matrix control must exceed it.
    report = dict(schema="genesis.stabgroup_protocol.v1", worker_sha256=sha(worker_path), cases=[], refusals=[],
                  threshold=4e-5, threshold_reason="float32 coordinate rounding: 4 ulp(128) x max neighbour step 1.0",
                  maximum_error=0.0, passed=False)
    try:
        src = picture()
        source = out / "group.f32"
        src.astype("<f4").tofile(source)
        token = "FLOATDIM:%d:%d:%s" % (W, H, source)
        assert worker.send("CANVAS %d %d 1" % (W, H)).startswith("DONE")
        epoch = 7
        for name, m in CASES.items():
            want = warp(src.astype(float), m)
            target = out / (name + ".f32")
            reply = worker.send("STABGROUP %s %s %s" % (matrix_text(m), token, target))
            if args.expect_missing:
                assert not reply.startswith("DONE"), (name, reply)
                report["cases"].append(dict(case=name, refused=True, reply=reply))
                continue
            assert reply.startswith("DONE"), (name, reply)
            got = np.fromfile(target, "<f4").astype(float).reshape(H, W, 4)
            error = float(np.abs(got - want).max())
            exact = name == "identity" and np.array_equal(got.astype(np.float32), src)
            # Discrimination: a slightly different matrix must not be accepted.
            nudged = list(m)
            nudged[2] += 0.02
            control = float(np.abs(got - warp(src.astype(float), nudged)).max())
            # Snapshot form exactly as picture_memory lowers a compound plan.
            assert worker.send("PICBEGIN %d" % epoch).startswith("DONE")
            fields = neutral()
            fields[0] = token
            assert worker.send("FLOAT " + " ".join(fields) + " GPU:%d:1" % epoch).startswith("DONE")
            assert worker.send("STABGROUP %s GPUDIM:%d:1 GPU:%d:2" % (matrix_text(m), epoch, epoch)).startswith("DONE")
            fields[0] = "GPUDIM:%d:2" % epoch
            lowered = out / (name + "-snapshot.f32")
            assert worker.send("FLOAT " + " ".join(fields) + " " + str(lowered)).startswith("DONE")
            snap = np.fromfile(lowered, "<f4").astype(float).reshape(H, W, 4)
            snap_error = float(np.abs(snap - want).max())
            epoch += 1
            ok = error <= report["threshold"] and snap_error <= report["threshold"] and control > 1e-3 and \
                (name != "identity" or exact)
            report["maximum_error"] = max(report["maximum_error"], error, snap_error)
            report["cases"].append(dict(case=name, matrix=m, file_error=error, snapshot_error=snap_error,
                                        identity_bit_exact=exact if name == "identity" else None,
                                        nudged_control=control, passed=ok))
            assert ok, report["cases"][-1]
        if not args.expect_missing:
            bad = [("short-matrix", "STABGROUP 1,0,0,0,1,0,0,0 %s %s" % (token, out / "x.f32")),
                   ("non-finite", "STABGROUP 1,0,0,0,1,0,0,0,nan %s %s" % (token, out / "x.f32")),
                   ("size-mismatch", "STABGROUP %s FLOATDIM:32:32:%s %s" % (matrix_text(CASES["identity"]), source,
                                                                            out / "x.f32")),
                   ("missing-output", "STABGROUP %s %s -" % (matrix_text(CASES["identity"]), token)),
                   ("extra-field", "STABGROUP %s %s %s extra" % (matrix_text(CASES["identity"]), token,
                                                                 out / "x.f32"))]
            for name, line in bad:
                reply = worker.send(line)
                assert not reply.startswith("DONE"), (name, reply)
                report["refusals"].append(dict(case=name, reply=reply))
            # A flat (non-compound) canvas never runs STABGROUP.
            assert worker.send("CANVAS %d %d 0" % (W, H)).startswith("DONE")
            reply = worker.send("STABGROUP %s %s %s" % (matrix_text(CASES["identity"]), token, out / "x.f32"))
            assert not reply.startswith("DONE"), reply
            report["refusals"].append(dict(case="flat-canvas", reply=reply))
            # Recovery: the same worker still serves a valid request.
            assert worker.send("CANVAS %d %d 1" % (W, H)).startswith("DONE")
            assert worker.send("STABGROUP %s %s %s" % (matrix_text(CASES["translate"]), token,
                                                      out / "recovered.f32")).startswith("DONE")
            report["recovered_after_refusals"] = True
        report["passed"] = True
    finally:
        report["worker_exit"] = worker.close()
        log.close()
        report["stderr_codes"] = sorted({line.split("]")[0] + "]" for line in (out / "worker.stderr").read_text().splitlines()
                                         if line.startswith("[GA_")})
        with report_path.open("x", encoding="utf-8") as f:
            f.write(json.dumps(report, indent=2) + "\n")
    print(json.dumps(dict(passed=report["passed"], cases=len(report["cases"]), refusals=len(report["refusals"]),
                          maximum_error=report["maximum_error"])))


if __name__ == "__main__":
    main()
