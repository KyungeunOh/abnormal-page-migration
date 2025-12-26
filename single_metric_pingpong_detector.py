#!/usr/bin/env python3
import argparse
import pandas as pd
import re
import subprocess
from typing import Any


‘’‘ 
def parse_args(), 
def load_kernel(kernel_path: str), 
def load_damon(damon_path: str, window_size: int, debug: bool = False)
위 3개 함수는 핑퐁 탐지 알고리즘 구현 코드 함수와 동일
‘’‘

def classify_thr_row(row: pd.Series, th_mbps: float) -> str:
    sys_mbps: float = row["system_MBps"]
    if sys_mbps <= th_mbps:
        return "stable"
    return "ping-pong"

def classify_mig_row(
    row: pd.Series,
    th_promote: float,
    th_demote: float,
) -> str:
    promote: float = row["pgpromote_delta"]
    demote: float = row["pgdemote_delta"]

    if (promote <= th_promote) or (demote <= th_demote):
        return "stable"
    return "ping-pong"


def classify_ws_row(
    row: pd.Series,
    th_amax: float,
    th_churn: float,
) -> str:
    a_max: Any = row["A_max"]
    churn: Any = row["churn"]

    if pd.isna(a_max) or pd.isna(churn):
        return "unknown"

    if (a_max >= th_amax) and (churn >= th_churn):
        return "ping-pong"
    return "stable"


def main() -> None:
    args = parse_args()
    debug = args.debug

    ws_prefix = args.ws

    kernel_csv = f"{ws_prefix}_kernel.csv"
    damon_csv = f"{ws_prefix}_damon_analyze.csv"

    thr_out = f"{ws_prefix}_thr.csv"
    mig_out = f"{ws_prefix}_mig.csv"
    ws_out = f"{ws_prefix}_ws.csv"

    kernel = load_kernel(kernel_csv)
    damon_agg = load_damon(
        damon_csv,
        window_size=args.window_size,
        debug=debug,
    )
    merged = pd.merge(kernel, damon_agg, on="ts", how="left")

    thr_df = kernel[["ts", "system_MBps"]].copy()
    thr_df["classification"] = thr_df.apply(
        lambda r: classify_thr_row(r, args.th_mbps),
        axis=1,
    )
    thr_df.to_csv(thr_out, index=False)
    print(f"[INFO] 저장 완료: {thr_out}")

    mig_df = kernel[["ts", "pgpromote_delta", "pgdemote_delta"]].copy()
    mig_df["classification"] = mig_df.apply(
        lambda r: classify_mig_row(r, args.th_promote, args.th_demote),
        axis=1,
    )
    mig_df.to_csv(mig_out, index=False)
    print(f"[INFO] 저장 완료: {mig_out}")

    ws_df = merged[["ts", "A_max", "churn"]].copy()
    ws_df["classification"] = ws_df.apply(
        lambda r: classify_ws_row(r, args.th_amax, args.th_churn),
        axis=1,
    )
    ws_df.to_csv(ws_out, index=False)
    print(f"[INFO] 저장 완료: {ws_out}")

    for path in (thr_out, mig_out, ws_out):
        print(f"[INFO] ./ratio.sh {path} 실행 중...")
        try:
            subprocess.run(["./ratio.sh", path], check=True)
        except FileNotFoundError:
            print(f"[WARN] ratio.sh 를 찾을 수 없습니다. ({path})")
        except subprocess.CalledProcessError as e:
            print(f"[WARN] ratio.sh 실행 실패 (exit code={e.returncode}) for {path}")

    if debug:
        print("[DEBUG] thr_df head:")
        print(thr_df.head())
        print("[DEBUG] mig_df head:")
        print(mig_df.head())
        print("[DEBUG] ws_df head:")
        print(ws_df.head())


if __name__ == "__main__":
    main()

