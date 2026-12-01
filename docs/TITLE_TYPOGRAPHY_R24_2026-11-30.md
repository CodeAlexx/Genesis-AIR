# R24: complex scripts, right-to-left layout and richer title typography (2026-11-30)

Lane E of the 2026-11-30 Genesis push. Built and measured on Linux against lane A's current-AIR
toolchain (work/gen-A) with lane E's AIR text stack overlaid (AIR branch work/gen-E); the final
build follows the SDK landing. Windows checks still to run are listed at the end.

## What changed

Titles, the timer and captions no longer draw one glyph per character after an app-local bidi
pass (`src/bidi.ai`, removed). They go through AIR's text stack, which every AIR app can use:

| AIR module | Job |
|---|---|
| `std.text.ucd` | Unicode 17 character properties |
| `std.text.bidi` | Unicode Bidirectional Algorithm (UAX #9), full: explicit embeddings, isolates, brackets |
| `std.text.linebreak` | Unicode line breaking (UAX #14) |
| `std.font.shape` (+ `otl`, `indic`) | OpenType shaping: GSUB/GPOS kerning, ligatures, Arabic joining, Hebrew, Indic reordering for nine scripts, mark positioning |
| `std.font.layout` | Paragraphs: bidi runs, script and font-fallback itemisation, wrapping, alignment, tracking, line spacing, carets |
| `std.font.style` | Fill or gradient, outline (distance field), soft drop shadow, panel |

Default placement rules from R23 are kept: the title anchors at X by its alignment, the capitals
of the first row start at Y, rows are 1.3 cap heights apart, and the panel spans a third of a cap
above the capitals to under the descenders. Rendering is not byte-identical to R23: kerning and
shaping move glyphs, and the 2 px drop shadow now scales with the canvas like the outline.

## Text controls

| Control | Values | Default | Keyed |
|---|---|---|---|
| Align | 0 centre, 1 left edge at X, 2 right edge at X, 3 start (left for left-to-right text, right for right-to-left), 4 end | 0 | no |
| Direction | 0 Auto (first strong letter), 1 Left to right, 2 Right to left | 0 | no |
| Wrap width | 0 (off) .. 1 of the frame width; breaks at Unicode line-break opportunities | 0 | no |
| Kerning, Ligatures | 0/1 | 1 | no |
| Tracking | -20 .. 100 px at 856 rows, after every character cluster (not inside joining scripts) | 0 | yes |
| Line spacing | 0.5 .. 3 times the row pitch | 1 | yes |
| Gradient | 0/1, top colour Red/Green/Blue to Bottom red/green/blue | 0 | colours yes |
| Outline red/green/blue | 0 .. 1 | 0 (black) | yes |
| Shadow distance | 0 .. 40 px at 856 rows | 2 | yes |
| Shadow softness | 0 .. 40 px at 856 rows | 0 | yes |
| Shadow opacity | 0 .. 1 | 1 | yes |

Font, Bold, Italic, Red/Green/Blue, Outline, Shadow, Box opacity, Size, X, Y are unchanged.
On Linux the families use the metric-compatible Liberation faces for Arial and Times New Roman,
Liberation Sans Narrow Bold for Impact and DejaVu otherwise, with Noto Sans/Serif styles after
DejaVu so Italic works where DejaVu's oblique is not installed (Windows files are unchanged).
Out-of-range values are refused with a message naming the control, before any output is written.
A character no installed face covers is still refused with its code point. Default faces gain
Nirmala UI and Segoe UI Emoji on Windows and the Noto script faces on Linux.

The inspector's Current row and the title prompt lay out text that needs shaping or reordering
the same way, with carets from `std.font.layout`.

## Evidence

AIR (work/gen-E):

| Gate | Result |
|---|---|
| `stdlib_text_bidi` | BidiCharacterTest 17.0 91,707/91,707; BidiTest 17.0 770,241/770,241 (outside CTest); without rule N0 14,551 fail |
| `stdlib_text_linebreak` | LineBreakTest 17.0 19,338/19,338; without LB30a 6 fail |
| `stdlib_font_shape` | 386/386 glyph id, cluster, advance and offset exact against HarfBuzz 12.3.2 (Latin, Cyrillic, Greek, Arabic, Hebrew, nine Indic scripts, emoji); without GPOS pair kerning 85 fail |
| `stdlib_font_layout` | 35 checks: positions equal HarfBuzz advances, visual order equals FriBidi, wrapping, alignment, leading, tracking, carets, outline/shadow/gradient/panel pixels against renders without them |

Genesis (work/E, Linux, gen-A toolchain + gen-E overlay, shared media worker):

| Check | Result |
|---|---|
| `tests/title_layout.ai` (stage 1) | 20 cases, 22 checks pass: visual order of Hebrew, mixed, numbers, brackets (mirrored glyph), lam-alef, points, Devanagari i-matra; kerning, tracking, line spacing, right/start alignment for RTL and LTR, forced direction, wrap, outline colour, shadow softness, gradient, refusal of an uncovered character — each against a render without the control |
| `tests/title_complex_scripts.py` (preview + lossless export, preview equals fitted master within 2 codes in every case) | 27/27: ink width vs Pillow+libraqm (HarfBuzz/FriBidi) — Arabic 426 px vs 437.9 (unshaped 617), Devanagari 354 vs 352.0 (unshaped 461), mixed Latin/Arabic 628 vs 633.8 (unshaped 691), Hebrew with points 448 vs 458.9; kerning 421 vs 459 px off; tracking +75 px (expected 75.7); line spacing +79 px (expected 78.7); start/end alignment of Hebrew at X ±7 px; forced right-to-left; wrap to rows within 0.3 of the width; red outline 8,616 px vs 0; soft shadow 23,101 partial pixels vs 1,149; shadow opacity 0.5 darkest 40 = half of the background; gradient red→blue; keyed tracking 260→327 px; ten coded refusals with no output file |
| Inspector, headless, controls, keyframe controls | 266 inspector checks (multi-row title placement now through the new path), 158 headless facts, 789 control clicks across 4 tabs with no overlaps, 469 keyframe checks: pass |

## Not included

Per-character styling within a row, choosing an arbitrary font file from the inspector, animated
text presets, hyphenation and justification, vertical text, and the Thai/Khmer/Myanmar/USE shapers
(those scripts render through the default shaper).
