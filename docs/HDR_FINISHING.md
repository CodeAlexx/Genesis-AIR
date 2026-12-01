# HDR finishing and linear light

## Where pictures are composited, and in what space

All picture composition happens in the gcompose worker's OpenCL FP32 kernels
(`windows/gcompose-windows.patch` over the pinned worker). Sources are decoded into one working
space per worker:

| Worker | Working space | Source conversion |
|---|---|---|
| preview / SDR export | BT.709 primaries, BT.709-encoded signal | HDR (PQ/HLG) sources: zscale to linear (1.0 = 100 cd/m2), BT.2020 -> BT.709, `tonemap=hable:desat=2`, BT.709 encoding |
| `--hdr` export | BT.2020 primaries, PQ-encoded signal | PQ/BT.2020 sources unchanged; HLG and SDR sources through linear light (SDR white = 100 cd/m2) to PQ |
| `--hdr --hlg` export | BT.2020 primaries, HLG-encoded signal (1000 cd/m2 nominal display, system gamma 1.2) | HLG/BT.2020 sources unchanged; PQ and SDR sources through display light to HLG |

Until lane G, every blend, opacity, transition, transform, blur and fade worked on those encoded
values. `--linear` (worker flag; `genesis-air export ... --linear`, `genesis-air preview OUT
PROJECT --linear`) switches the compositing operations to linear light: the kernels are built
with `GL_MODE` 1 (SDR: BT.1886 display EOTF, gamma 2.4, zero black), 2 (PQ: ST 2084 EOTF,
1.0 = 10000 cd/m2) or 3 (HLG: inverse OETF, scene light), decode each input, combine, and
re-encode. Covered: alpha-over composite,
picture-in-picture with all twelve blend modes, the eleven transitions (soft wipes, dissolve,
crossfade; hard-edged ones select whole pixels and are unchanged), bilinear transform sampling,
Gaussian blur and fade to black. Tonal and stylize effects (brightness, contrast, curves, levels,
lift/gamma/gain, HSL, LUTs, looks, glow, sharpen, ...) keep acting on the encoded signal, which
is the space their controls are defined in. A weight of 0 or 1 passes the encoded pixel through
unchanged. Without `--linear` the kernels' preprocessed source is identical to before.

## HDR export

`--hdr` writes BT.2020/PQ: `.mkv` = FFV1 16-bit RGB, `.mp4` = HEVC 10-bit 4:2:0 (libx265);
`--hdr --hlg` writes the same containers tagged ARIB STD-B67 (HLG). The HDR10 metadata below is
PQ-only and is not sent for HLG.
`--master-display "G(x,y)B(x,y)R(x,y)WP(x,y)L(max,min)"` (SMPTE ST 2086, chromaticity in
0.00002, luminance in 0.0001 cd/m2; presets in `src/finishing.ai`: P3-D65 1000 cd/m2 and
BT.2020 4000 cd/m2) and `--max-cll "MaxCLL,MaxFALL"` (CTA-861.3) are written as Matroska stream
metadata and as HEVC SEI (repeated with every keyframe header); the MP4 muxer carries the SEI.
Nothing is written unless given. `--light-report FILE` receives the export's measured
"MaxCLL MaxFALL frames" (largest max(R,G,B) and largest frame mean of max(R,G,B), cd/m2, from
the 16-bit RGB master before encoding), so a second export can carry measured values.

Export decode is exact: frames whose transfer stays unchanged now go through zscale too, and
SDR sources entering an HDR master get the same exact matrix/range step before their transfer
conversion (zimg's
exact matrix/range conversion) instead of swscale, which mapped 10-bit limited white (940) to
65283 instead of 65535 and 8-bit RGB v to about v*256 (a 0.39 % gain loss in every 16-bit master,
2.6 % in cd/m2 at 1000 cd/m2 PQ). Since the integration of 2026-12-01 previews use the same
conversion, and that one zscale call also resizes to the picture size (bicubic b = 0, c = 0.6, the
same filter for chroma upsampling), so preview and export agree; see CONTROL_COVERAGE.md
"One picture conversion for preview and export".

## SDR preview tone mapping (measured, unchanged)

PQ greys through the preview chain on Linux FFmpeg 8.0.1 (16-bit output of the reference
chain): 0.1 cd/m2 -> 0.0384, 1 -> 0.0992, 10 -> 0.2594, 50 -> 0.4862, 100 -> 0.7170,
203 -> 0.9062, and 500 cd/m2 and above all clip to 1.0. Below 100 cd/m2 this equals Hable with
peak 10 (1000 cd/m2) and BT.1886 inverse encoding to within one 16-bit step; above it FFmpeg's
`desat=2` path brightens neutral greys (with `desat=0` the curve rolls off up to 1000 cd/m2).
The fixed 1000 cd/m2 peak ignores mastering metadata. `std.media.color.bt2390_eetf` implements
the ITU-R BT.2390 EETF for a metadata-driven preview; switching the preview is an owner decision.

## Proof

Linux, 2026-11-30, candidate worker (logs in lane G's `logs/hdr_finishing_run3.log`): 55 checks
pass. PQ decode: all 877 nominal codes within 1/65535 (before the zscale change: 252/65535, 940 ->
65283). HLG into PQ: eight patches within 2/65535 of PQ(HLG EOTF). Crossfade 1004 -> 0.99 cd/m2:
encoded and linear modes within 1/65535 of their formulas at every frame (w = 0.5: 29551 encoded,
44376 linear; the two models differ by 14825); 50 % opacity likewise; SDR linear crossfade within
0.46/65535 of gamma-2.4 mixing. Metadata exact in MKV (stream) and MP4 (HEVC SEI; before the CRF
fix the MP4 had none). Measured content light 1004.2097 cd/m2 = the decoded master's value. HLG
masters: HLG sources exact, PQ greys <= 1000 cd/m2 within 6.1/65535 of OETF((L/1000)^(1/1.2)),
SDR white = 41262 (expected 41262.2), HLG linear crossfade within 0.42/65535. Existing gates with
the candidate worker: transition_clips (51 preview/master/formula comparisons), precision_media
and pro_media pass; real_media stops at its 2x speed export frame count (see the lane report for
the control run with the unchanged worker).

`tests/hdr_finishing.py --binary build/genesis-air --worker <gcompose>` (needs an OpenCL device):
PQ decode of every nominal 10-bit code, HLG grey patches into the PQ master, crossfade and 50 %
opacity in encoded and linear modes against an independent f64 BT.2100 reference
(`tests/hdr_reference.py`) with each mode as the other's control, SDR linear crossfade,
ST 2086 / CTA-861.3 metadata in FFV1/MKV and HEVC/MP4, refusal of a malformed value, and the
measured content light. AIR's `std.media.color` (stdlib_media_color) holds the transfer
functions, matrices, coding, EETF and metadata formatting with 79,728 checked values.

Windows: the same kernels and encoder code are in the Windows patch; run the gate there on the
native build, plus a reference HDR monitor check (PQ greys at 100/203/1000 cd/m2 measured with a
meter, and the HEVC master's metadata read by the TV/monitor's info panel).
