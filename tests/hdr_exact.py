"""Exact (double precision) reference for the native PQ -> SDR preview chain.

The native path (windows/native-hdr.hlsl) defines its result as the CPU zscale
chain: zimg's per-pass rounded 10-bit chroma reconstruction (left-sited,
vertically centred), zimg's AVX512 ST.2084 EOTF and Rec.1886 inverse-EOTF
approximations (constants read from the shader, provenance in
windows/native-hdr-zimg-provenance.json), BT.2020 -> BT.709, the over-2
desaturation and Hable with a peak of 10. This module evaluates that defined
chain without single-precision error.

At a few pixels the chain is ill-conditioned: the primaries matrix and the
desaturation cancel large linear values to nearly black, where the display
gamma is very steep, so a 1e-5 relative difference becomes tens of u16 codes.
Accelerated samples pass at five codes, or within five codes plus the chain's
own computed change under single-precision input error (never a guessed
allowance), on at most MAX_SENSITIVE_FRACTION of the channels.
"""
import math
from pathlib import Path
import re
import struct
import subprocess

KR, KB = 0.2627, 0.0593
KG = 1.0-KR-KB
RV, BU = 2*(1-KR), 2*(1-KB)
GU, GV = 2*KB*(1-KB)/KG, 2*KR*(1-KR)/KG
PRIMARIES = ((1.6604910021, -0.5876411388, -0.0728498633),
             (-0.1245504745, 1.1328998971, -0.0083494226),
             (-0.0181507634, -0.1005788980, 1.1187296614))
def _tables():
    text = (Path(__file__).resolve().parent.parent/"windows"/"native-hdr.hlsl").read_text(encoding="utf-8")
    tables = {}
    for name, body in re.findall(r"static const float (\w+)\[\d+\] = \{([^}]*)\}", text):
        # The shader stores single-precision constants: use those exact values.
        tables[name] = [struct.unpack("<f", struct.pack("<f", float(v.strip().rstrip("f"))))[0]
                        for v in body.split(",") if v.strip()]
    assert len(tables["Rec1886InverseEOTF_horner"]) == 6 and len(tables["Rec1886InverseEOTF_table"]) == 32
    assert all(len(tables[f"ST2084EOTF_horner{i}"]) == 32 for i in range(5))
    return tables


TABLES = _tables()
PQ_HORNER = [TABLES[f"ST2084EOTF_horner{i}"] for i in range(5)]
GAMMA_HORNER = TABLES["Rec1886InverseEOTF_horner"]
GAMMA_TABLE = TABLES["Rec1886InverseEOTF_table"]
FLT_MIN = 1.17549435e-38
BELOW_ONE = 0.999999940
BELOW_TWO = 1.99999988


# Relative single-precision linear-light error the sensitivity is computed for:
# the B70 shader's PQ differs from the exact EOTF by 9.4e-6 at most where it was
# measured (pixel 291,83 frame 0); 3e-5 keeps a 3x margin.
LINEAR_RELATIVE = 3e-5
MAX_SENSITIVE_FRACTION = 1e-3


def read_yuv(ffmpeg, source, frame, width, height, flags=0):
    data = subprocess.run([str(ffmpeg), "-nostdin", "-v", "error", "-i", str(source), "-vf",
                           f"select=eq(n\\,{frame})", "-frames:v", "1", "-f", "rawvideo",
                           "-pix_fmt", "yuv420p10le", "pipe:1"], capture_output=True, check=True,
                          timeout=120, creationflags=flags).stdout
    from array import array
    values = array("H"); values.frombytes(data)
    cw, ch = (width+1)//2, (height+1)//2
    assert len(values) == width*height+2*cw*ch, (source, frame, len(values))
    return values[:width*height], values[width*height:width*height+cw*ch], values[width*height+cw*ch:], cw, ch


def _pq(value):
    """zimg ST.2084 EOTF approximation (32 segments, degree-4 Horner), times 100 for npl=100."""
    x = max(value, FLT_MIN)
    segment = int(min(x, BELOW_ONE)*32.0)
    q = PQ_HORNER[0][segment]
    for table in PQ_HORNER[1:]:
        q = q*x+table[segment]
    return max(q, 0.0)*100.0


def _gamma(value):
    """zimg Rec.1886 inverse EOTF approximation: mantissa polynomial times a per-exponent table."""
    base = min(max(value, 0.0), BELOW_TWO)
    if base < FLT_MIN:
        return 0.0
    mantissa, exponent = math.frexp(base)      # base = mantissa * 2**exponent, mantissa in [0.5, 1)
    field = exponent-1+127
    if field < 96:
        return 0.0                              # table entry 0 is zero
    q = GAMMA_HORNER[0]
    for coefficient in GAMMA_HORNER[1:]:
        q = q*(mantissa*2.0)+coefficient
    return q*GAMMA_TABLE[field & 31]


def _hable(x):
    return (x*(x*0.15+0.05)+0.004)/(x*(x*0.15+0.50)+0.06)-0.02/0.30


HABLE_PEAK = _hable(10.0)


def _display(linear):
    r = sum(PRIMARIES[0][i]*linear[i] for i in range(3))
    g = sum(PRIMARIES[1][i]*linear[i] for i in range(3))
    b = sum(PRIMARIES[2][i]*linear[i] for i in range(3))
    luma = r+g+b
    over = max(luma-2.0, 1e-6)/max(luma, 1e-6)
    r, g, b = r+(luma-r)*over, g+(luma-g)*over, b+(luma-b)*over
    signal = max(r, g, b, 1e-6)
    gain = _hable(signal)/(HABLE_PEAK*signal)
    return [min(max(_gamma(v*gain), 0.0), 1.0)*65535 for v in (r, g, b)]


def linear_at(planes, width, height, x, y):
    return [_pq(value) for value in _encoded(planes, width, height, x, y)]


def exact_pixel(planes, width, height, x, y):
    return _display(linear_at(planes, width, height, x, y))


ENCODED_ABSOLUTE = 2.0**-21  # four single-precision ulps of an encoded value near 1


def _encoded(planes, width, height, x, y):
    luma, u, v, cw, ch = planes
    def at(plane, px, py):
        return plane[min(max(py, 0), ch-1)*cw+min(max(px, 0), cw-1)]
    fx, fy = x*0.5, (y-0.5)*0.5
    px, py = math.floor(fx), math.floor(fy); tx, ty = fx-px, fy-py
    def reconstruct(plane):
        # zimg quantizes each separable pass to whole 10-bit codes; ties round up.
        top = math.floor(at(plane, px, py)+(at(plane, px+1, py)-at(plane, px, py))*tx+0.5)
        bottom = math.floor(at(plane, px, py+1)+(at(plane, px+1, py+1)-at(plane, px, py+1))*tx+0.5)
        return math.floor(top+(bottom-top)*ty+0.5)
    Y = (luma[y*width+x]-64.0)/876.0
    U = (reconstruct(u)-512.0)/896.0; V = (reconstruct(v)-512.0)/896.0
    return [Y+RV*V, Y-GU*U-GV*V, Y+BU*U]


def _signs():
    return [(a, b, c) for a in (-1, 0, 1) for b in (-1, 0, 1) for c in (-1, 0, 1)]


def allowance(planes, width, height, x, y):
    """Five codes plus the exact chain's own change under single-precision input error:
    ENCODED_ABSOLUTE on the encoded RGB (before PQ) and LINEAR_RELATIVE on linear light."""
    encoded = _encoded(planes, width, height, x, y)
    linear = [_pq(value) for value in encoded]
    centre = _display(linear)
    from_encoded = [0.0, 0.0, 0.0]; from_linear = [0.0, 0.0, 0.0]
    for signs in _signs():
        moved = _display([_pq(e+s*ENCODED_ABSOLUTE) for e, s in zip(encoded, signs)])
        from_encoded = [max(w, abs(m-c)) for w, m, c in zip(from_encoded, moved, centre)]
        moved = _display([l*(1+s*LINEAR_RELATIVE) for l, s in zip(linear, signs)])
        from_linear = [max(w, abs(m-c)) for w, m, c in zip(from_linear, moved, centre)]
    return centre, [5.0+a+b for a, b in zip(from_encoded, from_linear)]


def check(planes, width, height, samples):
    """samples: flat straight RGBA float32 for one frame. Returns (checks, worst excess codes,
    sensitive channel count, largest allowance used)."""
    checks = sensitive = 0; worst = 0.0; widest = 5.0
    for y in range(height):
        for x in range(width):
            base = (y*width+x)*4
            got = [samples[base+c]*65535 for c in range(3)]
            want = exact_pixel(planes, width, height, x, y)
            checks += 3
            worst = max(worst, max(abs(a-b) for a, b in zip(got, want)))
            if any(abs(a-b) > 5 for a, b in zip(got, want)):
                centre, limit = allowance(planes, width, height, x, y)
                for a, b, lim in zip(got, centre, limit):
                    if abs(a-b) > 5:
                        sensitive += 1; widest = max(widest, lim)
                        assert abs(a-b) <= lim, ("exact HDR chain", x, y, a, b, lim)
    assert sensitive <= MAX_SENSITIVE_FRACTION*checks, ("too many ill-conditioned channels", sensitive, checks)
    return checks, worst, sensitive, widest
