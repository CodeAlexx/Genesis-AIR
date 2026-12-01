"""Independent width oracle for title tests: the face Genesis' default chain would pick and the
advance width of a text in it with Pillow + libraqm (HarfBuzz, FriBidi), and without shaping."""
import os
import struct

# Same order as src/typeface.ai defaults() (the Windows paths are simply absent on Linux).
CHAIN = ["C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/seguisym.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/TTF/DejaVuSans.ttf",
         "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
         "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
         "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
         "/System/Library/Fonts/Supplemental/Arial Unicode.ttf", "C:/Windows/Fonts/Nirmala.ttf",
         "C:/Windows/Fonts/seguiemj.ttf"] + [
         "/usr/share/fonts/truetype/noto/NotoSans%s-Regular.ttf" % s for s in
         ("Arabic", "Hebrew", "Devanagari", "Bengali", "Gurmukhi", "Gujarati", "Oriya", "Tamil", "Telugu",
          "Kannada", "Malayalam", "Thai", "Armenian", "Georgian", "Ethiopic")]


def cmap(path):
    data = open(path, "rb").read()
    tables = struct.unpack(">H", data[4:6])[0]
    off = None
    for i in range(tables):
        tag, _, offset, _ = struct.unpack(">4sIII", data[12 + 16 * i:28 + 16 * i])
        if tag == b"cmap":
            off = offset
    covered = set()
    count = struct.unpack(">H", data[off + 2:off + 4])[0]
    for i in range(count):
        platform, encoding, sub = struct.unpack(">HHI", data[off + 4 + 8 * i:off + 12 + 8 * i])
        sub += off
        fmt = struct.unpack(">H", data[sub:sub + 2])[0]
        if fmt == 12 and (platform == 3 and encoding == 10 or platform == 0):
            groups = struct.unpack(">I", data[sub + 12:sub + 16])[0]
            for g in range(groups):
                start, end, _ = struct.unpack(">III", data[sub + 16 + 12 * g:sub + 28 + 12 * g])
                covered.update(range(start, end + 1))
        elif fmt == 4 and (platform == 3 and encoding == 1 or platform == 0):
            segs = struct.unpack(">H", data[sub + 6:sub + 8])[0] // 2
            ends = struct.unpack(">%dH" % segs, data[sub + 14:sub + 14 + 2 * segs])
            starts = struct.unpack(">%dH" % segs, data[sub + 16 + 2 * segs:sub + 16 + 4 * segs])
            for s, e in zip(starts, ends):
                if s != 0xFFFF:
                    covered.update(range(s, e + 1))
    return covered


def face_for(text):
    needed = {ord(c) for c in text if not c.isspace() and not (0x200B <= ord(c) <= 0x200F)}
    for path in CHAIN:
        if os.path.exists(path) and needed <= cmap(path):
            return path
    raise AssertionError("no single face covers %r" % text)


def widths(text, px):
    """(shaped, unshaped, face) advance widths, or None when Pillow with libraqm is unavailable."""
    try:
        from PIL import ImageFont, features
    except ImportError:
        return None
    if not features.check("raqm"):
        return None
    path = face_for(text)
    shaped = ImageFont.truetype(path, px, layout_engine=ImageFont.Layout.RAQM).getlength(text)
    basic = ImageFont.truetype(path, px, layout_engine=ImageFont.Layout.BASIC).getlength(text)
    return shaped, basic, os.path.basename(path)
