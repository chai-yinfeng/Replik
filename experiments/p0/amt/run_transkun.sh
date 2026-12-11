#!/bin/sh
# 用 Transkun V2(随包权重)转录 data/audio/<K>.wav -> data/amt/transkun/<K>.mid,打印耗时。
# 用法(在仓库根):sh experiments/p0/amt/run_transkun.sh <sample>... ;设备默认 cpu,可用 DEVICE=mps 覆盖
set -e
[ $# -gt 0 ] || { echo "用法:sh experiments/p0/amt/run_transkun.sh <sample>..." >&2; exit 1; }
BIN=data/envs/transkun/bin/transkun
mkdir -p data/amt/transkun
for k in "$@"; do
  t0=$(date +%s)
  "$BIN" --device "${DEVICE:-cpu}" "data/audio/$k.wav" "data/amt/transkun/$k.mid"
  echo "TIME transkun $k $(( $(date +%s) - t0 ))s"
done
