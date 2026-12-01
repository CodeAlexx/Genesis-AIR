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

Genesis (work/E): see the R24 rows of the evidence section below.

## Not included

Per-character styling within a row, choosing an arbitrary font file from the inspector, animated
text presets, hyphenation and justification, vertical text, and the Thai/Khmer/Myanmar/USE shapers
(those scripts render through the default shaper).
