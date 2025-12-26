#!/usr/bin/env bash

set -o errexit
set -o nounset
set -o pipefail

SAMPLE_INTERVAL=1

THRESH_DELTA_DEMOTE=1000
THRESH_RATIO_PERCENT=5 

usage() {
  echo "Usage: $0 \"<workload command>\""
  exit 1
}

if [ "$#" -lt 1 ]; then
  usage
fi

WORKLOAD_CMD=$1

LOG_FILE="tpp_vmstat_$(date +%Y%m%d_%H%M%S).csv"
echo "timestamp,demote_anon,demote_file,cand_demoted,delta_demote,delta_cand_demoted,status" > "$LOG_FILE"
echo "[INFO] Logging to $LOG_FILE"

read_vmstat() {
  local demote_anon demote_file cand_demoted

  demote_anon=$(awk '/^pgdemote_anon / {print $2}' /proc/vmstat)
  demote_file=$(awk '/^pgdemote_file / {print $2}' /proc/vmstat)
  cand_demoted=$(awk '/^pgpromote_candidate_demoted / {print $2}' /proc/vmstat)

  echo "$demote_anon $demote_file $cand_demoted"
}

echo "[INFO] Starting workload: $WORKLOAD_CMD"
bash -c "$WORKLOAD_CMD" &
WPID=$!
echo "[INFO] Workload PID = $WPID"

read -r prev_demote_anon prev_demote_file prev_cand_demoted < <(read_vmstat)

cleanup() {
  echo
  echo "[INFO] Stopping monitor..."
  if kill -0 "$WPID" 2>/dev/null; then
    echo "[INFO] Workload still running (PID $WPID). Not terminating it."
  fi
  exit 0
}
trap cleanup INT

while kill -0 "$WPID" 2>/dev/null; do
  sleep "$SAMPLE_INTERVAL"

  read -r demote_anon demote_file cand_demoted < <(read_vmstat)

  total_demote=$(( demote_anon + demote_file ))
  prev_total_demote=$(( prev_demote_anon + prev_demote_file ))

  delta_demote=$(( total_demote - prev_total_demote ))
  delta_cand_demoted=$(( cand_demoted - prev_cand_demoted ))

  if [ "$delta_demote" -gt 0 ] && [ "$delta_cand_demoted" -gt 0 ]; then
    ratio=$(( 100 * delta_cand_demoted / delta_demote ))
  else
    ratio=0
  fi

  if [ "$delta_demote" -ge "$THRESH_DELTA_DEMOTE" ] && \
     [ "$ratio" -ge "$THRESH_RATIO_PERCENT" ]; then
    status="PINGPONG"
  else
    status="STABLE"
  fi

  ts=$(date +"%Y-%m-%d %H:%M:%S")

  printf "%s  demoteΔ=%-8d  cand_demotedΔ=%-8d  ratio=%2d%%  [%s]\n" \
    "$ts" "$delta_demote" "$delta_cand_demoted" "$ratio" "$status"

  echo "$ts,$demote_anon,$demote_file,$cand_demoted,$delta_demote,$delta_cand_demoted,$status" >> "$LOG_FILE"

  prev_demote_anon=$demote_anon
  prev_demote_file=$demote_file
  prev_cand_demoted=$cand_demoted
done

echo "[INFO] Workload finished. Monitor exiting."

