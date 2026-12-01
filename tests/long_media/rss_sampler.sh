#!/bin/sh
# usage: rss_sampler.sh OUT.tsv PATTERN INTERVAL
# Every INTERVAL s: elapsed seconds, VmRSS (kB) of the newest process whose cmdline matches
# PATTERN, and the summed VmRSS of its direct children (the media worker). Ends when told.
out=$1 pattern=$2 interval=${3:-5}
echo "t app_kb worker_kb app_pid load1" > $out
start=$(date +%s.%N)
while true; do
  pid=$(pgrep -n -f "$pattern")
  if [ -n "$pid" ]; then
    app=$(awk '/^VmRSS:/{print $2}' /proc/$pid/status 2>/dev/null)
    kids=0
    for c in $(pgrep -P $pid); do k=$(awk '/^VmRSS:/{print $2}' /proc/$c/status 2>/dev/null); kids=$((kids + ${k:-0})); done
    now=$(date +%s.%N)
    echo "$(echo "$now - $start" | bc) ${app:-0} $kids $pid $(cut -d" " -f1 /proc/loadavg)" >> $out
  fi
  sleep $interval
done
