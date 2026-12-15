"""Exact (double precision) reference for the PQ -> SDR preview chain.

The qualified native HDR shader and the CPU zscale/tonemap fallback both
approximate this chain in single precision. At a few pixels the chain is
ill-conditioned: BT.2020 -> BT.709 and the over-2 desaturation cancel large
linear values to nearly black, and the 1/2.4 display gamma is very steep there,
so a 1e-5 relative difference in a linear value becomes tens of u16 codes.
Accelerated samples are therefore checked against this exact chain: five codes
everywhere, plus the chain's own computed sensitivity to single-precision input
error (never a guessed allowance). Chroma is upsampled bilinearly without
rounding (left-sited, vertically centred), as the shader does; the CPU zscale
path rounds the upsampled chroma to whole codes and uses approximate PQ, which
is why the CPU output is not the reference for the accelerated path.
"""
import math
import subprocess

KR, KB = 0.2627, 0.0593
KG = 1.0-KR-KB
RV, BU = 2*(1-KR), 2*(1-KB)
GU, GV = 2*KB*(1-KB)/KG, 2*KR*(1-KR)/KG
PRIMARIES = ((1.6604910021, -0.5876411388, -0.0728498633),
             (-0.1245504745, 1.1328998971, -0.0083494226),
             (-0.0181507634, -0.1005788980, 1.1187296614))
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
    p = max(value, 0.0)**(1/78.84375)
    return 100.0*(max(p-0.8359375, 0.0)/max(18.8515625-18.6875*p, 1e-6))**(1/0.1593017578125)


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
    return [min(max(v*gain, 0.0)**(1/2.4), 1.0)*65535 for v in (r, g, b)]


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
    def bilinear(plane):
        top = at(plane, px, py)*(1-tx)+at(plane, px+1, py)*tx
        bottom = at(plane, px, py+1)*(1-tx)+at(plane, px+1, py+1)*tx
        return top*(1-ty)+bottom*ty
    Y = (luma[y*width+x]-64.0)/876.0
    U = (bilinear(u)-512.0)/896.0; V = (bilinear(v)-512.0)/896.0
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
