#!/bin/sh
# Synthetic long-project source: testsrc2 picture with a machine-readable frame-number
# barcode (top strip: two rows of 24 cells; row 1 = guard 1, bits 0..19 of the frame
# number, guards 0 1 0; row 2 = row 1 inverted) and a burned-in frame number/time,
# plus a sample-indexed stereo tone: L = 0.25 sin(2 pi 1000 n / 48000),
# R = 0.5 (n mod 4096 - 2048) / 4096 (sample index ramp, exactly decodable in PCM).
# usage: make_source.sh OUT WIDTH HEIGHT RATE SECONDS [x264-preset] [crf] [audio: pcm|aac]
set -eu
out=$1 width=$2 height=$3 rate=$4 seconds=$5 preset=${6:-veryfast} crf=${7:-18} audio=${8:-pcm}
strip=$(( height / 22 / 2 * 2 ))
font=/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf
bits="if(eq(X,0),255,if(lt(X,21),255*mod(floor(N/pow(2,X-1)),2),if(eq(X,22),255,0)))"
code="if(eq(Y,0),$bits,255-($bits))"
case "$audio" in
  pcm) acodec="-c:a pcm_s16le" ;;
  aac) acodec="-c:a aac -b:a 256k" ;;
esac
# Two passes: one command with both lavfi audio and slow 4K video plus -shortest buffered
# decoded 4K frames without bound (8+ GB in 40 s, measured 11-30); video alone stays flat.
work="${out%.*}.parts"
# Exact frame timestamps: a millisecond container (Matroska) would round 1001/60000 s frames
# to 16/17 ms and make avg_frame_rate != r_frame_rate (measured 11-30: 59.940089 for 60000/1001).
timescale=${rate%%/*}
mkdir -p "$work"
nice -n 10 ffmpeg -nostdin -hide_banner -loglevel error -y \
  -f lavfi -i "testsrc2=size=${width}x${height}:rate=${rate}:duration=${seconds}" \
  -f lavfi -i "color=gray:size=24x2:rate=${rate}:duration=${seconds},format=gray,geq=lum='${code}'" \
  -filter_complex "[1:v]scale=${width}:${strip}:flags=neighbor,format=yuv420p[bar];[0:v]format=yuv420p[base];[base][bar]overlay=0:0:format=auto,drawtext=fontfile=${font}:text='F %{frame_num}  %{pts\\:hms}':fontsize=$(( height / 14 )):fontcolor=white:box=1:boxcolor=black@0.7:x=(w-tw)/2:y=${strip}+$(( height / 30 ))[v]" \
  -map "[v]" -c:v libx264 -preset "$preset" -crf "$crf" -g 60 -pix_fmt yuv420p -threads 4 -video_track_timescale "$timescale" "$work/video.mov"
nice -n 10 ffmpeg -nostdin -hide_banner -loglevel error -y \
  -f lavfi -i "aevalsrc=0.25*sin(2*PI*1000*n/48000)|0.5*(mod(n\\,4096)-2048)/4096:s=48000:c=stereo:d=${seconds}" \
  -c:a pcm_s16le "$work/audio.wav"
nice -n 10 ffmpeg -nostdin -hide_banner -loglevel error -y -i "$work/video.mov" -i "$work/audio.wav" \
  -map 0:v -map 1:a -c:v copy -video_track_timescale "$timescale" $acodec "$out"
rm -rf "$work"
