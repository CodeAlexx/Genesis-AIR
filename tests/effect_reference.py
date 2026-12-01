"""Independent CPU reference for Genesis picture effects, keys and curves.

Nothing here calls Genesis or the compositor. Each authored filter parameter is
mapped to the documented compositor operation (gcompose `fpx_gpu.c` kernel
contracts and `compose_trans` order) and evaluated in numpy float64 on straight
RGBA [0,1] pictures. Pixels whose result depends on a sampling or threshold
decision closer than float32 rounding are returned as an explicit [low, high]
range so a comparison cannot hide a wrong mapping elsewhere.

`wire_spec(kind, params)` is the independent model of the editor-to-renderer
parameter mapping; `render(...)` evaluates a single-pass frame from it.
"""
import math

import numpy as np

EPS_COORD = 1e-3


def clamp01(value):
    return np.clip(value, 0.0, 1.0)


class Expect:
    """Expected picture as per-sample inclusive [low, high] bounds."""

    def __init__(self, value, low=None, high=None):
        self.value = value
        self.low = value.copy() if low is None else low
        self.high = value.copy() if high is None else high

    def widen(self, mask, alternative):
        """Accept `alternative` where `mask` marks an ambiguous decision."""
        mask4 = np.broadcast_to(mask[..., None], self.low.shape) if mask.ndim == 2 else mask
        self.low = np.where(mask4, np.minimum(self.low, alternative), self.low)
        self.high = np.where(mask4, np.maximum(self.high, alternative), self.high)
        return self


def plain(value):
    return Expect(value.astype(np.float64))


def apply_pointwise(expect, function):
    """Apply a monotone-per-sample independent operation to bounds and value."""
    a, b = function(expect.low), function(expect.high)
    return Expect(function(expect.value), np.minimum(a, b), np.maximum(a, b))


# ---------------------------------------------------------------------------
# Operations (straight alpha, non-compound single-pass frames).

def luma(rgb):
    return rgb[..., 0] * 0.299 + rgb[..., 1] * 0.587 + rgb[..., 2] * 0.114


def op_grade(img, bright, contrast, sat):
    if abs(bright) < 0.001 and abs(contrast - 1) < 0.001 and abs(sat - 1) < 0.001:
        return img
    out = img.copy()
    out[..., :3] = clamp01(img[..., :3] + bright)
    out[..., :3] = clamp01((out[..., :3] - 0.5) * contrast + 0.5)
    if sat < 0.999 or sat > 1.001:
        y = luma(out)[..., None]
        out[..., :3] = clamp01(y + (out[..., :3] - y) * sat)
    return out


def op_lgg(img, lift, gamma, gain):
    if all(abs(v) < 0.001 for v in lift) and all(abs(v - 1) < 0.001 for v in gamma) and \
            all(abs(v - 1) < 0.001 for v in gain):
        return img
    out = img.copy()
    for c in range(3):
        g = max(gamma[c], 1e-3)
        out[..., c] = clamp01(np.power(clamp01(img[..., c] * gain[c] + lift[c]), 1.0 / g))
    return out


def gaussian_pass(img, sigma, axis):
    radius = min(32, max(1, int(math.ceil(2 * sigma))))
    weights = [math.exp(-(k * k) / (2 * sigma * sigma)) for k in range(-radius, radius + 1)]
    total = sum(weights)
    size = img.shape[1 - axis] if axis == 0 else img.shape[0]
    out = np.zeros_like(img)
    count = img.shape[1] if axis == 0 else img.shape[0]
    for offset, weight in zip(range(-radius, radius + 1), weights):
        index = np.clip(np.arange(count) + offset, 0, count - 1)
        if axis == 0:
            out[..., :3] += img[:, index, :3] * weight
        else:
            out[..., :3] += img[index, :, :3] * weight
    out[..., :3] /= total
    out[..., 3] = img[..., 3]
    del size
    return out


def op_blur(img, sigma):
    if sigma <= 0:
        return img
    return gaussian_pass(gaussian_pass(img, sigma, 0), sigma, 1)


def op_simplefx(img, kind, amount):
    if kind == 0 or amount <= 0:
        return img
    rgb = clamp01(img[..., :3])
    if kind == 1:
        fx = 1.0 - rgb
    elif kind == 2:
        r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
        fx = np.stack([clamp01(r * .393 + g * .769 + b * .189), clamp01(r * .349 + g * .686 + b * .168),
                       clamp01(r * .272 + g * .534 + b * .131)], -1)
    elif kind == 3:
        fx = np.repeat(luma(rgb)[..., None], 3, -1)
    else:
        raise ValueError(kind)
    out = img.copy()
    out[..., :3] = rgb + (fx - rgb) * amount
    return out


def smoothstep(e0, e1, v):
    d = e1 - e0
    if d <= 0:
        return np.where(v < e0, 0.0, 1.0)
    t = np.clip((v - e0) / d, 0, 1)
    return t * t * (3 - 2 * t)


def op_vignette(img, amount, softness):
    if amount <= 0:
        return plain(img)
    h, w = img.shape[:2]
    cx, cy = w * 0.5, h * 0.5
    y, x = np.mgrid[0:h, 0:w].astype(np.float64)
    dist = np.hypot(x + 0.5 - cx, y + 0.5 - cy) / max(math.hypot(cx, cy), 1e-4)
    edge, width = 0.725, 0.45 * softness
    if softness <= 0:
        fall = np.where(dist >= edge, 1.0, 0.0)
        ambiguous = np.abs(dist - edge) < 1e-5
    else:
        fall = smoothstep(edge - width, edge + width, dist)
        ambiguous = np.zeros(dist.shape, bool)
    factor = np.maximum(0.0, 1.0 - amount * fall)[..., None]
    out = img.copy()
    out[..., :3] = clamp01(img[..., :3] * factor)
    expect = Expect(out)
    alt = img.copy()
    alt[..., :3] = clamp01(img[..., :3] * max(0.0, 1.0 - amount * (1.0 - 0.0)))
    other = img.copy()
    expect.widen(ambiguous, alt)
    expect.widen(ambiguous, other)
    return expect


def op_sharpen(img, amount):
    if amount <= 0:
        return img
    h, w = img.shape[:2]
    xs, ys = np.arange(w), np.arange(h)
    left = img[:, np.clip(xs - 1, 0, w - 1)]
    right = img[:, np.clip(xs + 1, 0, w - 1)]
    up = img[np.clip(ys - 1, 0, h - 1)]
    down = img[np.clip(ys + 1, 0, h - 1)]
    out = img.copy()
    nb = left[..., :3] + right[..., :3] + up[..., :3] + down[..., :3]
    out[..., :3] = clamp01(img[..., :3] * (1 + 4 * amount) - nb * amount)
    return out


def op_flip(img, mode):
    if mode == 0:
        return img
    if mode == 1:
        return img[:, ::-1].copy()
    if mode == 2:
        return img[::-1].copy()
    return img[::-1, ::-1].copy()


def op_mirror(img, on):
    if not on:
        return img
    w = img.shape[1]
    xs = np.arange(w)
    source = np.where(xs < w // 2, xs, w - 1 - xs)
    return img[:, source].copy()


def op_hsl(img, hue_deg, sat, light):
    if abs(hue_deg) < 0.001 and abs(sat - 1) < 0.001 and abs(light) < 0.001:
        return img
    rgb = clamp01(img[..., :3])
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    maxc, minc = rgb.max(-1), rgb.min(-1)
    chroma = maxc - minc
    lightness = (maxc + minc) * 0.5
    safe = np.where(chroma > 1e-6, chroma, 1.0)
    hue = np.where(maxc == r, np.fmod((g - b) / safe, 6.0),
                   np.where(maxc == g, (b - r) / safe + 2.0, (r - g) / safe + 4.0)) * 60.0
    hue = np.where(chroma > 1e-6, np.where(hue < 0, hue + 360.0, hue), 0.0)
    denom = 1.0 - np.abs(2.0 * lightness - 1.0)
    saturation = np.where(denom > 1e-6, chroma / np.where(denom > 1e-6, denom, 1.0), 0.0)
    hue = np.fmod(hue + hue_deg, 360.0)
    hue = np.where(hue < 0, hue + 360.0, hue)
    saturation = np.clip(saturation * sat, 0, 1)
    lightness = np.clip(lightness + light, 0, 1)
    c2 = (1.0 - np.abs(2.0 * lightness - 1.0)) * saturation
    hp = hue / 60.0
    xc = c2 * (1.0 - np.abs(np.fmod(hp, 2.0) - 1.0))
    m = lightness - c2 * 0.5
    z = np.zeros_like(c2)
    sector = np.minimum(np.floor(hp), 5).astype(int)
    choices_r = [c2, xc, z, z, xc, c2]
    choices_g = [xc, c2, c2, xc, z, z]
    choices_b = [z, z, xc, c2, c2, xc]
    out = img.copy()
    out[..., 0] = clamp01(np.choose(sector, choices_r) + m)
    out[..., 1] = clamp01(np.choose(sector, choices_g) + m)
    out[..., 2] = clamp01(np.choose(sector, choices_b) + m)
    return out


def op_levels(img, black, white, gamma):
    if abs(black) < 0.001 and abs(white - 1) < 0.001 and abs(gamma - 1) < 0.001:
        return img
    span = max(white - black, 1e-3)
    inverse = 1.0 / max(gamma, 1e-3)
    out = img.copy()
    out[..., :3] = clamp01(np.power(clamp01((img[..., :3] - black) / span), inverse))
    return out


def op_denoise(img, strength):
    if strength <= 0:
        return img
    h, w = img.shape[:2]
    xs, ys = np.arange(w), np.arange(h)
    centre = img[..., :3]
    acc = np.zeros_like(centre)
    total = np.zeros(img.shape[:2])
    for ky in range(-2, 3):
        for kx in range(-2, 3):
            n = img[np.clip(ys + ky, 0, h - 1)][:, np.clip(xs + kx, 0, w - 1), :3]
            spatial = math.exp(-(kx * kx + ky * ky) / (2 * 1.6 * 1.6))
            difference = n - centre
            weight = spatial * np.exp(-(difference ** 2).sum(-1) / (2 * 0.12 * 0.12))
            acc += n * weight[..., None]
            total += weight
    filtered = acc / np.where(total > 1e-6, total, 1.0)[..., None]
    s = min(max(strength, 0.0), 1.0)
    out = img.copy()
    out[..., :3] = clamp01(centre + (filtered - centre) * s)
    return out


def op_glow(img, amount, threshold):
    if amount <= 0:
        return plain(img)
    rgb = clamp01(img[..., :3])
    lum = luma(rgb)
    bright = np.zeros_like(img)
    bright[..., :3] = np.where((lum > threshold)[..., None], rgb, 0.0)
    bright[..., 3] = 1.0
    blurred = gaussian_pass(gaussian_pass(bright, 8.0, 0), 8.0, 1)
    out = img.copy()
    out[..., :3] = clamp01(img[..., :3] + amount * blurred[..., :3])
    ties = int(((np.abs(lum - threshold) < 1e-5) & ~((lum == 0) & (threshold == 0))).sum())
    if ties:
        raise AssertionError(f"glow fixture has {ties} luma ties at threshold {threshold}")
    return plain(out)


def hash01(x, y, kx, ky):
    h = ((x + kx).astype(np.uint32) * np.uint32(73856093)) ^ ((y + ky).astype(np.uint32) * np.uint32(19349663))
    h = h ^ (h >> np.uint32(13))
    h = h * np.uint32(2654435761)
    return (h >> np.uint32(8)).astype(np.float64) * (1.0 / 16777216.0)


def op_grain(img, amount):
    if amount <= 0:
        return img
    h, w = img.shape[:2]
    y, x = np.mgrid[0:h, 0:w]
    with np.errstate(over="ignore"):
        noise = (hash01(x, y, 0, 0) * 2.0 - 1.0) * amount
    out = img.copy()
    out[..., :3] = clamp01(img[..., :3] + noise[..., None])
    return out


def op_crop(img, left, top, right, bottom):
    if left <= 0 and top <= 0 and right <= 0 and bottom <= 0:
        return plain(img)
    h, w = img.shape[:2]
    f32 = np.float32
    mx0, mx1 = f32(left) * f32(w), (f32(1) - f32(right)) * f32(w)
    my0, my1 = f32(top) * f32(h), (f32(1) - f32(bottom)) * f32(h)
    y, x = np.mgrid[0:h, 0:w].astype(np.float64)
    outside = (x < mx0) | (x >= mx1) | (y < my0) | (y >= my1)
    out = img.copy()
    out[outside, :3] = 0.0
    near = (np.abs(x - mx0) < EPS_COORD) | (np.abs(x - mx1) < EPS_COORD) | \
        (np.abs(y - my0) < EPS_COORD) | (np.abs(y - my1) < EPS_COORD)
    black = img.copy()
    black[..., :3] = 0.0
    return Expect(out).widen(near, img).widen(near, black)


def op_mask(img, cx, cy, rw, rh, feather, invert):
    h, w = img.shape[:2]
    y, x = np.mgrid[0:h, 0:w].astype(np.float64)
    dx = ((x + 0.5) / w - cx) / max(rw, 1e-4)
    dy = ((y + 0.5) / h - cy) / max(rh, 1e-4)
    dist = np.maximum(np.abs(dx), np.abs(dy))
    fw = max(feather, 1e-4)
    m = np.where(dist <= 1 - fw, 1.0, np.where(dist >= 1, 0.0, (1 - dist) / fw))
    if invert:
        m = 1 - m
    out = img.copy()
    out[..., :3] = img[..., :3] * m[..., None]
    near = (np.abs(dist - (1 - fw)) < 1e-5) | (np.abs(dist - 1) < 1e-5)
    black = img.copy()
    black[..., :3] = 0.0
    return Expect(out).widen(near, img).widen(near, black)


def op_temp(img, t):
    if t == 0:
        return img
    out = img.copy()
    out[..., 0] = np.clip(img[..., 0] + t * 0.30, 0, 1)
    out[..., 2] = np.clip(img[..., 2] - t * 0.30, 0, 1)
    return out


def op_fade(img, f):
    if f >= 1:
        return img
    out = img.copy()
    out[..., :3] = img[..., :3] * max(f, 0.0)
    return out


def op_lut(img, lut, n, amount):
    rgb = clamp01(img[..., :3]) * (n - 1)
    i0 = np.floor(rgb).astype(int)
    i1 = np.minimum(i0 + 1, n - 1)
    d = rgb - i0
    out = img.copy()
    total = np.zeros(img.shape[:2] + (3,))
    for br in (0, 1):
        for bg in (0, 1):
            for bb in (0, 1):
                ir = i1[..., 0] if br else i0[..., 0]
                ig = i1[..., 1] if bg else i0[..., 1]
                ib = i1[..., 2] if bb else i0[..., 2]
                weight = (d[..., 0] if br else 1 - d[..., 0]) * (d[..., 1] if bg else 1 - d[..., 1]) * \
                    (d[..., 2] if bb else 1 - d[..., 2])
                total += lut[ib, ig, ir] * weight[..., None]
    out[..., :3] = clamp01(img[..., :3] + (total - img[..., :3]) * amount)
    return out


def op_transform(img, degrees):
    """Base Rotate: bilinear inverse map about the picture centre; outside is clear."""
    if abs(degrees) < 0.001:
        return plain(img)
    h, w = img.shape[:2]
    cx, cy = w * 0.5, h * 0.5
    rad = -degrees * 0.01745329252
    cs, sn = math.cos(rad), math.sin(rad)
    y, x = np.mgrid[0:h, 0:w].astype(np.float64)
    dx, dy = x + 0.5 - cx, y + 0.5 - cy
    sx = dx * cs - dy * sn + cx - 0.5
    sy = dx * sn + dy * cs + cy - 0.5
    x0, y0 = np.floor(sx).astype(int), np.floor(sy).astype(int)
    fx, fy = sx - x0, sy - y0
    outside = (x0 + 1 < 0) | (y0 + 1 < 0) | (x0 > w - 1) | (y0 > h - 1)
    cx0, cx1 = np.clip(x0, 0, w - 1), np.clip(x0 + 1, 0, w - 1)
    cy0, cy1 = np.clip(y0, 0, h - 1), np.clip(y0 + 1, 0, h - 1)
    out = (img[cy0, cx0] * ((1 - fx) * (1 - fy))[..., None] + img[cy0, cx1] * (fx * (1 - fy))[..., None] +
           img[cy1, cx0] * ((1 - fx) * fy)[..., None] + img[cy1, cx1] * (fx * fy)[..., None])
    out[outside] = 0.0
    # The clear/inside decision flips at sx = -1 and sx = w (likewise y).
    border = (np.abs(sx + 1) < EPS_COORD) | (np.abs(sy + 1) < EPS_COORD) | \
        (np.abs(sx - w) < EPS_COORD) | (np.abs(sy - h) < EPS_COORD)
    inside = (img[cy0, cx0] * ((1 - fx) * (1 - fy))[..., None] + img[cy0, cx1] * (fx * (1 - fy))[..., None] +
              img[cy1, cx0] * ((1 - fx) * fy)[..., None] + img[cy1, cx1] * (fx * fy)[..., None])
    return Expect(out).widen(border, inside).widen(border, np.zeros_like(out))


def chroma_rgb(degrees):
    hue = 0.0 if degrees == 360.0 else degrees
    sector = int(math.floor(hue / 60.0))
    part = hue / 60.0 - sector
    middle = 1.0 - part
    red = 1.0 if sector in (0, 5) else middle if sector == 1 else part if sector == 4 else 0.0
    green = 1.0 if sector in (1, 2) else part if sector == 0 else middle if sector == 3 else 0.0
    blue = 1.0 if sector in (3, 4) else part if sector == 2 else middle if sector == 5 else 0.0
    return red, green, blue


def op_chroma(over, key, similarity, smooth):
    rgb = over[..., :3]
    kr, kg, kb = key
    pl = luma(rgb)
    kl = kr * 0.299 + kg * 0.587 + kb * 0.114
    d = np.stack([(rgb[..., 0] - pl) - (kr - kl), (rgb[..., 1] - pl) - (kg - kl),
                  (rgb[..., 2] - pl) - (kb - kl)], -1)
    dist = np.sqrt((d ** 2).sum(-1))
    factor = smoothstep(similarity, similarity + smooth, dist)
    out = over.copy()
    out[..., 3] = over[..., 3] * factor
    return out


def blend(b, o, mode):
    if mode == 1:
        return b * o
    if mode == 2:
        return 1 - (1 - b) * (1 - o)
    if mode == 3:
        return np.where(b < 0.5, 2 * b * o, 1 - 2 * (1 - b) * (1 - o))
    if mode == 4:
        return np.minimum(b + o, 1.0)
    if mode == 5:
        return np.minimum(b, o)
    if mode == 6:
        return np.maximum(b, o)
    if mode == 7:
        return np.abs(b - o)
    if mode == 8:
        return np.maximum(0.0, b - o)
    if mode == 9:
        return np.where(o < 0.5, 2 * b * o, 1 - 2 * (1 - b) * (1 - o))
    if mode == 10:
        d = np.where(b <= 0.25, ((16 * b - 12) * b + 4) * b, np.sqrt(b))
        return np.where(o <= 0.5, b - (1 - 2 * o) * b * (1 - b), b + (2 * o - 1) * (d - b))
    if mode == 11:
        return np.where(o >= 1, 1.0, np.minimum(1.0, b / np.where(o >= 1, 1.0, 1 - o)))
    return o


def op_pip(base, over, op, mode, px, py, pw, ph, rot):
    """Upper composite (k_pip, non-compound): nearest placement, alpha from base."""
    h, w = base.shape[:2]
    y, x = np.mgrid[0:h, 0:w].astype(np.float64)
    fx, fy = x / w, y / h
    if rot != 0:
        cx, cy = (px + pw * 0.5) * w, (py + ph * 0.5) * h
        rad = -rot * 0.01745329252
        cs, sn = math.cos(rad), math.sin(rad)
        dx, dy = x - cx, y - cy
        fx, fy = (cx + dx * cs - dy * sn) / w, (cy + dx * sn + dy * cs) / h
    inside = (pw > 0) & (ph > 0) & (fx >= px) & (fx < px + pw) & (fy >= py) & (fy < py + ph)
    ux = (fx - px) / pw * w if pw > 0 else np.zeros_like(fx)
    uy = (fy - py) / ph * h if ph > 0 else np.zeros_like(fy)

    def place(sx, sy, inside_mask):
        sx = np.clip(np.floor(sx).astype(int), 0, w - 1)
        sy = np.clip(np.floor(sy).astype(int), 0, h - 1)
        o = over[sy, sx]
        a = (o[..., 3] * op)[..., None]
        mixed = blend(base[..., :3], o[..., :3], mode)
        out = base.copy()
        out[..., :3] = np.where(inside_mask[..., None], mixed * a + base[..., :3] * (1 - a), base[..., :3])
        return out

    value = place(ux, uy, inside)
    expect = Expect(value)
    # Nearest-sample and edge decisions that float32 placement can flip, on either
    # axis or both at once.
    near_x = np.abs(ux - np.round(ux)) < 1e-3
    near_y = np.abs(uy - np.round(uy)) < 1e-3
    xs = [(near_x, np.round(ux) - 1), (near_x, np.round(ux)), (np.ones_like(near_x), ux)]
    ys = [(near_y, np.round(uy) - 1), (near_y, np.round(uy)), (np.ones_like(near_y), uy)]
    for mask_x, cx_ in xs:
        for mask_y, cy_ in ys:
            mask = mask_x & mask_y
            if mask.any():
                expect.widen(mask, place(cx_, cy_, inside))
    edge = (np.abs(fx - px) < 1e-5) | (np.abs(fx - px - pw) < 1e-5) | \
        (np.abs(fy - py) < 1e-5) | (np.abs(fy - py - ph) < 1e-5)
    expect.widen(edge, base).widen(edge, place(ux, uy, np.ones_like(inside)))
    return expect


# ---------------------------------------------------------------------------
# Independent editor parameter model.

SIMPLE_FX = {"invert": 1, "sepia": 2, "mono": 3}
# Inspector order -> compositor ids (the worker's historical 1/3/4 are Multiply/Overlay/Add).
BLEND_WIRE = {0: 0, 1: 4, 2: 2, 3: 1, 4: 3, 5: 5, 6: 6, 7: 7, 8: 8, 9: 9, 10: 10, 11: 11}
OVERLAY_ONLY = ("size_position", "chroma_key", "blend")


def base_operations(kind, p):
    """Ordered list of (operation, args) that a single base clip filter means."""
    if kind == "brightness":
        return [("grade", (p["level"] - 1.0, 1.0, 1.0))]
    if kind == "contrast":
        return [("grade", (0.0, p["level"], 1.0))]
    if kind == "saturation":
        return [("grade", (0.0, 1.0, p["level"]))]
    if kind == "gamma":
        return [("levels", (0.0, 1.0, p["level"]))]
    if kind == "hue":
        return [("hsl", (p["shift"], 1.0, 0.0))]
    if kind == "white_balance":
        bias = p["tint"] / 100.0
        gains = (1 - 0.2 * bias, 1 + 0.4 * bias, 1 - 0.2 * bias)
        return [("lgg", ((0, 0, 0), (1, 1, 1), gains)), ("temp", (p["temperature"] / 100.0,))]
    if kind == "sharpen":
        return [("sharpen", (p["amount"],))]
    if kind == "blur":
        return [("blur", (p["radius"],))]
    if kind == "glow":
        return [("glow", (p["amount"], p["threshold"]))]
    if kind == "vignette":
        return [("vignette", (p["amount"], p["softness"]))]
    if kind == "grain":
        return [("grain", (p["amount"],))]
    if kind in SIMPLE_FX:
        return [("simplefx", (SIMPLE_FX[kind], p["amount"]))]
    if kind == "levels":
        return [("levels", (p["black"], p["white"], p["gamma"]))]
    if kind == "lift_gamma_gain":
        return [("lgg", ((p["lift"],) * 3, (p["gamma"],) * 3, (p["gain"],) * 3))]
    if kind == "crop":
        return [("crop", (p["left"], p["top"], p["right"], p["bottom"]))]
    if kind == "rotate":
        return [("transform", (p["angle"],))]
    if kind == "flip":
        # Flip mirrors the picture; the Vertical switch selects the axis.
        return [("flip", (2 if p["vertical"] >= 0.5 else 1,))]
    if kind == "mirror":
        return [("mirror", (p["horizontal"] >= 0.5,))]
    if kind == "mask":
        return [("mask", (0.5, 0.5, 0.5, 0.5, p["feather"], p["invert"] >= 0.5))]
    if kind == "opacity":
        return [("fade", (p["level"],))]
    if kind == "denoise":
        return [("denoise", (p["amount"],))]
    raise KeyError(kind)


# Compositor execution order of one pass (compose_trans).
PASS_ORDER = ["transform", "grade", "lgg", "blur", "simplefx", "vignette", "sharpen", "flip",
              "hsl", "levels", "denoise", "glow", "grain", "crop", "mask", "mirror", "temp", "fade", "lut"]


def run_pass(img, operations, lut=None):
    """Evaluate one compositor pass on a base picture (array or Expect). Returns an Expect."""
    by_name = dict(operations)
    expect = img if isinstance(img, Expect) else plain(img)
    for name in PASS_ORDER:
        if name not in by_name:
            continue
        args = by_name[name]
        expect = apply(expect, name, args, lut)
    return expect


def apply(expect, name, args, lut=None):
    if name in ("vignette", "crop", "mask", "transform", "glow"):
        function = {"vignette": op_vignette, "crop": op_crop, "mask": op_mask_args,
                    "transform": op_transform, "glow": op_glow}[name]
        result = function(expect.value, *args)
        # Bounds from earlier ambiguous stages propagate by evaluating both ends.
        low = function(expect.low, *args)
        high = function(expect.high, *args)
        out = Expect(result.value, np.minimum(result.low, np.minimum(low.low, high.low)),
                     np.maximum(result.high, np.maximum(low.high, high.high)))
        return out
    function = {
        "grade": lambda img: op_grade(img, *args),
        "lgg": lambda img: op_lgg(img, *args),
        "blur": lambda img: op_blur(img, *args),
        "simplefx": lambda img: op_simplefx(img, *args),
        "sharpen": lambda img: op_sharpen(img, *args),
        "flip": lambda img: op_flip(img, *args),
        "hsl": lambda img: op_hsl(img, *args),
        "levels": lambda img: op_levels(img, *args),
        "denoise": lambda img: op_denoise(img, *args),
        "grain": lambda img: op_grain(img, *args),
        "mirror": lambda img: op_mirror(img, *args),
        "temp": lambda img: op_temp(img, *args),
        "fade": lambda img: op_fade(img, *args),
        "lut": lambda img: op_lut(img, lut[0], lut[1], args[0]),
    }[name]
    return apply_pointwise(expect, function)


def op_mask_args(img, cx, cy, rw, rh, feather, invert):
    return op_mask(img, cx, cy, rw, rh, feather, invert)


def wire_spec(kind, p):
    """Expected evaluated compositor fields for one enabled filter (single pass)."""
    if kind == "brightness":
        return {21: p["level"] - 1.0}
    if kind == "contrast":
        return {22: p["level"]}
    if kind == "saturation":
        return {23: p["level"]}
    if kind == "gamma":
        return {56: p["level"]}
    if kind == "hue":
        return {51: p["shift"]}
    if kind == "white_balance":
        bias = p["tint"] / 100.0
        return {100: p["temperature"] / 100.0, 30: 1 - 0.2 * bias, 31: 1 + 0.4 * bias, 32: 1 - 0.2 * bias}
    if kind == "sharpen":
        return {48: p["amount"]}
    if kind == "blur":
        return {35: p["radius"]}
    if kind == "glow":
        return {66: p["amount"], 67: p["threshold"]}
    if kind == "vignette":
        return {47: p["amount"], 106: p["softness"]}
    if kind == "grain":
        return {72: p["amount"]}
    if kind in SIMPLE_FX:
        return {50: SIMPLE_FX[kind], 105: p["amount"]} if p["amount"] != 0 else {}
    if kind == "levels":
        return {54: p["black"], 55: p["white"], 56: p["gamma"]}
    if kind == "lift_gamma_gain":
        return {24: p["lift"], 25: p["lift"], 26: p["lift"], 27: p["gamma"], 28: p["gamma"],
                29: p["gamma"], 30: p["gain"], 31: p["gain"], 32: p["gain"]}
    if kind == "crop":
        return {79: p["left"], 102: p["top"], 103: p["right"], 104: p["bottom"]}
    if kind == "rotate":
        return {33: p["angle"]}
    if kind == "flip":
        return {49: 2 if p["vertical"] >= 0.5 else 1}
    if kind == "mirror":
        return {93: 1 if p["horizontal"] >= 0.5 else 0}
    if kind == "mask":
        return {85: 1, 86: 0.5, 87: 0.5, 88: 0.5, 89: 0.5, 90: p["feather"], 91: 1 if p["invert"] >= 0.5 else 0}
    if kind == "opacity":
        return {101: p["level"]}
    if kind == "denoise":
        return {65: p["amount"]}
    if kind == "lut3d":
        return {13: 2, 14: p["amount"]}
    if kind == "size_position":
        return {6: p["x"], 7: p["y"], 8: p["w"], 9: p["h"], 108: p["rotation"], 4: p["opacity"]}
    if kind == "chroma_key":
        r, g, b = chroma_rgb(p["hue"])
        return {36: 1, 37: r, 38: g, 39: b, 40: p["tolerance"], 41: p["softness"]}
    if kind == "blend":
        return {5: BLEND_WIRE[int(p["mode"])]}
    raise KeyError(kind)


def overlay(base, over, kind, p):
    """Two visible lanes: the upper clip carries one overlay-only filter."""
    if kind == "size_position":
        return op_pip(base, over, p["opacity"], 0, p["x"], p["y"], p["w"], p["h"], p["rotation"])
    if kind == "chroma_key":
        keyed = op_chroma(over, chroma_rgb(p["hue"]), p["tolerance"], p["softness"])
        return op_pip(base, keyed, 1.0, 0, 0.0, 0.0, 1.0, 1.0, 0.0)
    if kind == "blend":
        return op_pip(base, over, 1.0, BLEND_WIRE[int(p["mode"])], 0.0, 0.0, 1.0, 1.0, 0.0)
    if kind == "opacity":
        return op_pip(base, over, p["level"], 0, 0.0, 0.0, 1.0, 1.0, 0.0)
    raise KeyError(kind)


# ---------------------------------------------------------------------------
# Keyframe curves (MLT/Penner easing definitions), evaluated per frame.

HOLD, LINEAR, SMOOTH = 0 + 4, 2, 3
NATURAL, LOOSE, TIGHT = 5, 6, 7


def _bounce_out(t):
    # MLT keyframe easing uses the AHEasing (Warren Moore) bounce polynomials.
    if t < 4 / 11:
        return 121 * t * t / 16
    if t < 8 / 11:
        return 363 / 40 * t * t - 99 / 10 * t + 17 / 5
    if t < 9 / 10:
        return 4356 / 361 * t * t - 35442 / 1805 * t + 16061 / 1805
    return 54 / 5 * t * t - 513 / 25 * t + 268 / 25


def ease(kind, t):
    """Closed-form easing factor for interpolation ids 8..37, or None."""
    if not 8 <= kind <= 37:
        return None
    family, direction = divmod(kind - 8, 3)
    name = ["sine", "quad", "cubic", "quart", "quint", "expo", "circ", "back", "elastic", "bounce"][family]
    if name == "sine":
        return [1 - math.cos(t * math.pi / 2), math.sin(t * math.pi / 2), -(math.cos(math.pi * t) - 1) / 2][direction]
    if name in ("quad", "cubic", "quart", "quint"):
        order = {"quad": 2, "cubic": 3, "quart": 4, "quint": 5}[name]
        if direction == 0:
            return t ** order
        if direction == 1:
            return 1 - (1 - t) ** order
        return 2 ** (order - 1) * t ** order if t < 0.5 else 1 - (-2 * t + 2) ** order / 2
    if name == "expo":
        if t in (0.0, 1.0):
            return t
        if direction == 0:
            return 2 ** (10 * t - 10)
        if direction == 1:
            return 1 - 2 ** (-10 * t)
        return 2 ** (20 * t - 10) / 2 if t < 0.5 else (2 - 2 ** (-20 * t + 10)) / 2
    if name == "circ":
        if direction == 0:
            return 1 - math.sqrt(1 - t * t)
        if direction == 1:
            return math.sqrt(1 - (t - 1) ** 2)
        return (1 - math.sqrt(1 - (2 * t) ** 2)) / 2 if t < 0.5 else (math.sqrt(1 - (-2 * t + 2) ** 2) + 1) / 2
    if name == "back":
        # MLT's "back" is the sine-overshoot form t^3 - t*sin(pi t).
        def back_in(u):
            return u ** 3 - u * math.sin(u * math.pi)
        if direction == 0:
            return back_in(t)
        if direction == 1:
            return 1 - back_in(1 - t)
        return 0.5 * back_in(2 * t) if t < 0.5 else 0.5 * (1 - back_in(1 - (2 * t - 1))) + 0.5
    if name == "elastic":
        c = 13 * math.pi / 2
        if direction == 0:
            return math.sin(c * t) * 2 ** (10 * (t - 1))
        if direction == 1:
            return math.sin(-c * (t + 1)) * 2 ** (-10 * t) + 1
        if t < 0.5:
            return 0.5 * math.sin(c * 2 * t) * 2 ** (10 * (2 * t - 1))
        return 0.5 * (math.sin(-c * ((2 * t - 1) + 1)) * 2 ** (-10 * (2 * t - 1)) + 2)
    if name == "bounce":
        if direction == 0:
            return 1 - _bounce_out(1 - t)
        if direction == 1:
            return _bounce_out(t)
        return (1 - _bounce_out(1 - 2 * t)) / 2 if t < 0.5 else (1 + _bounce_out(2 * t - 1)) / 2
    return None


def _catmull(x0, y0, x1, y1, x2, y2, x3, y3, t, alpha, tension):
    if x0 == x1:
        x0 -= 10000.0
    if x3 == x2:
        x3 += 10000.0

    def distance(xa, ya, xb, yb):
        d = math.hypot(xb - xa, yb - ya)
        return 1.0 if alpha == 0 else d if alpha == 1 else math.sqrt(d)
    m1 = m2 = 0.0
    t12 = distance(x1, y1, x2, y2)
    if tension > 0 or (y0 > y1 > y2) or (y0 < y1 < y2):
        t01 = distance(x0, y0, x1, y1)
        m1 = abs(tension) * (y2 - y1 + t12 * ((y1 - y0) / t01 - (y2 - y0) / (t01 + t12)))
    if tension > 0 or (y1 > y2 > y3) or (y1 < y2 < y3):
        t23 = distance(x2, y2, x3, y3)
        m2 = abs(tension) * (y2 - y1 + t12 * ((y3 - y2) / t23 - (y3 - y1) / (t12 + t23)))
    a = 2 * (y1 - y2) + m1 + m2
    b = -3 * (y1 - y2) - 2 * m1 - m2
    return a * t ** 3 + b * t * t + m1 * t + y1


def curve_value(keys, frame, fallback):
    """keys: sorted [(frame, value, interp)]. Lower key's interpolation owns a segment."""
    if not keys:
        return fallback
    if frame <= keys[0][0]:
        return keys[0][1]
    if frame >= keys[-1][0]:
        return keys[-1][1]
    for index in range(len(keys) - 1):
        fa, va, kind = keys[index]
        fb, vb, _ = keys[index + 1]
        if fa <= frame < fb:
            t = (frame - fa) / (fb - fa)
            if kind == HOLD:
                return va
            if kind == SMOOTH:
                return va + t * t * (3 - 2 * t) * (vb - va)
            if kind in (NATURAL, LOOSE, TIGHT):
                previous = keys[index - 1] if index > 0 else keys[index]
                after = keys[index + 2] if index + 2 < len(keys) else keys[index + 1]
                alpha = 0.0 if kind == LOOSE else 0.5
                tension = -1.0 if kind == NATURAL else 1.0 if kind == LOOSE else 0.0
                return _catmull(previous[0], previous[1], fa, va, fb, vb, after[0], after[1], t, alpha, tension)
            factor = ease(kind, t)
            if factor is None:
                return va + t * (vb - va)
            return va + factor * (vb - va)
    return keys[-1][1]
