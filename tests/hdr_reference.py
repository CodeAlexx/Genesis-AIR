"""Independent f64 BT.2100 reference for the HDR finishing gate, written from ITU-R BT.2100-2
Tables 4, 5 and 9 (PQ, HLG, narrow-range coding). It shares no code with the worker or AIR."""
import math
M1, M2 = 2610 / 16384, 2523 / 4096 * 128
C1, C2, C3 = 3424 / 4096, 2413 / 4096 * 32, 2392 / 4096 * 32
HA = 0.17883277
HB = 1 - 4 * HA
HC = 0.5 - HA * math.log(4 * HA)


def pq_eotf(e):
    p = max(0.0, min(1.0, e)) ** (1 / M2)
    return 10000 * (max(p - C1, 0) / (C2 - C3 * p)) ** (1 / M1)


def pq_inverse(nits):
    y = max(0.0, min(1.0, nits / 10000)) ** M1
    return ((C1 + C2 * y) / (1 + C3 * y)) ** M2


def hlg_oetf(e):
    e = max(e, 0.0)
    return math.sqrt(3 * e) if e <= 1 / 12 else HA * math.log(12 * e - HB) + HC


def hlg_inverse_oetf(v):
    v = max(v, 0.0)
    return v * v / 3 if v <= 0.5 else (math.exp((v - HC) / HA) + HB) / 12


def hlg_eotf_gray(v, peak=1000.0):
    """Display luminance of an achromatic HLG signal (R'=G'=B'=v), BT.2100-2, black level 0."""
    gamma = 1.2 + 0.42 * math.log10(peak / 1000)
    e = hlg_inverse_oetf(v)
    return peak * e ** gamma if e > 0 else 0.0


def narrow_value(code, bits=10):
    return (code / 2 ** (bits - 8) - 16) / 219


def narrow_code(e, bits=10):
    x = (219 * e + 16) * 2 ** (bits - 8)
    return int(min(max(math.floor(x + 0.5), 2 ** (bits - 8)), 2 ** bits - 2 ** (bits - 8) - 1))
