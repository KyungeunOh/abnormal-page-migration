#!/usr/bin/env python3
import argparse
import pandas as pd
import re

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Classify memory pattern as stable / ping-pong / working-set change"
    )

    parser.add_argument(
        "ws",
        type=str,
        help="워크로드 크기 접두어",
    )

    parser.add_argument(
        "--window-size",
        type=int,
        default=1,
        help="DAMON A_max/churn 에 적용할 ts 기준 rolling window 크기 (초 단위, 기본 1)",
    )

    parser.add_argument(
        "--debug",
        action="store_true",
        help="각 ts 에 대한 결정 과정을 stdout 으로 출력",
    )

    parser.add_argument(
        "--th-mbps",
        type=float,
        default=16500,
        help="system_MBps 임계값",
    )
    parser.add_argument(
        "--th-promote",
        type=float,
        default=10000,
        help="pgpromote_delta 임계값",
    )
    parser.add_argument(
        "--th-demote",
        type=float,
        default=10000,
        help="pgdemote_delta 임계값",
    )
    parser.add_argument(
        "--th-amax",
        type=float,
        default=4,
        help="A_max 임계값",
    )
    parser.add_argument(
        "--th-churn",
        type=float,
        default=0.6,
        help="churn 임계값",
    )

    return parser.parse_args()


def load_kernel(kernel_path: str) -> pd.DataFrame:
    kernel = pd.read_csv(
        kernel_path,
        header=None,
        names=[
            "ts",
            "node0_MBps",
            "node1_MBps",
            "system_MBps",
            "pgpromote_delta",
            "pgdemote_delta",
            "migrate_delta",
            "numa_pages_migrated_delta",
            "numa_hint_faults_delta",
        ],
    )

    kernel["ts"] = kernel["ts"].astype(int)
    return kernel


def load_damon(damon_path: str, window_size: int, debug: bool = False) -> pd.DataFrame:
    rows = []
    float_pattern = re.compile(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?")

    with open(damon_path, "r") as f:
        for line in f:
            nums = float_pattern.findall(line)

            if len(nums) >= 5:
                ts = float(nums[0])
                a_max = float(nums[1])
                n_hot_raw = float(nums[2])
                churn = float(nums[3])
                used = float(nums[4])

                rows.append([ts, a_max, n_hot_raw, churn, used])

    if not rows:
        raise ValueError(f"[load_damon] 유효한 DAMON 데이터가 없습니다: {damon_path}")

    damon = pd.DataFrame(rows, columns=["ts", "A_max", "n_hot_raw", "churn", "used"])

    damon["t_sec"] = damon["ts"].astype(int)

    damon_agg = (
        damon.groupby("t_sec")
        .agg(
            A_max=("A_max", "mean"),
            churn=("churn", "mean"),
        )
        .reset_index()
        .rename(columns={"t_sec": "ts"})
    )

    damon_agg = damon_agg.sort_values("ts").reset_index(drop=True)

    if window_size > 1:
        damon_agg["A_max"] = damon_agg["A_max"].rolling(
            window=window_size, min_periods=1
        ).mean()
        damon_agg["churn"] = damon_agg["churn"].rolling(
            window=window_size, min_periods=1
        ).mean()

    if debug:
        print("[DEBUG] DAMON agg head:")
        print(damon_agg.head(10))

    return damon_agg


def classify_row(
    row: pd.Series,
    th_mbps: float,
    th_promote: float,
    th_demote: float,
    th_amax: float,
    th_churn: float,
    debug: bool = False,
) -> str:
    ts = row["ts"]
    sys_mbps = row["system_MBps"]
    promote = row["pgpromote_delta"]
    demote = row["pgdemote_delta"]
    a_max = row["A_max"]
    churn = row["churn"]

    if sys_mbps <= th_mbps:
        label = "stable"
        if debug:
            print(
                f"[ts={ts}] Step1: system_MBps={sys_mbps:.2f} <= {th_mbps} → stable (Step2/3 생략)"
            )
        return label

    if (promote <= th_promote) or (demote <= th_demote):
        label = "stable"
        if debug:
            print(
                f"[ts={ts}] Step1: system_MBps={sys_mbps:.2f} > {th_mbps} → Step2 진입\n"
                f"        Step2: pgpromote_delta={promote:.2f} (th={th_promote}), "
                f"pgdemote_delta={demote:.2f} (th={th_demote}) → 둘 중 하나라도 이하 → stable"
            )
        return label

    if pd.isna(a_max) or pd.isna(churn):
        label = "unknown"
        if debug:
            print(
                f"[ts={ts}] Step1/2 통과, DAMON 데이터 없음 "
                f"(A_max={a_max}, churn={churn}) → unknown"
            )
        return label

    cond_amax = a_max >= th_amax
    cond_churn = churn >= th_churn

    if cond_amax and cond_churn:
        label = "ping-pong"
    else:
        label = "working-set change"

    if debug:
        print(
            f"[ts={ts}] Step1: system_MBps={sys_mbps:.2f} > {th_mbps} → Step2 진입\n"
            f"        Step2: pgpromote_delta={promote:.2f} > {th_promote} "
            f"AND pgdemote_delta={demote:.2f} > {th_demote} → Step3 진입\n"
            f"        Step3: A_max={a_max:.3f} (th={th_amax}, pass={cond_amax}), "
            f"churn={churn:.3f} (th={th_churn}, pass={cond_churn}) → 최종 {label}"
        )

    return label


def main() -> None:
    args = parse_args()

    ws_prefix = args.ws

    # File names derived from ws_prefix
    kernel_csv = f"{ws_prefix}_kernel.csv"
    damon_csv = f"{ws_prefix}_damon_analyze.csv"
    out_name = f"{ws_prefix}_summary.csv"

    kernel = load_kernel(kernel_csv)
    damon_agg = load_damon(damon_csv, args.window_size, debug=args.debug)

    merged = pd.merge(kernel, damon_agg, on="ts", how="left")

    merged["classification"] = merged.apply(
        classify_row,
        axis=1,
        th_mbps=args.th_mbps,
        th_promote=args.th_promote,
        th_demote=args.th_demote,
        th_amax=args.th_amax,
        th_churn=args.th_churn,
        debug=args.debug,
    )

    summary = merged[
        [
            "ts",
            "system_MBps",
            "pgpromote_delta",
            "pgdemote_delta",
            "A_max",
            "churn",
            "classification",
        ]
    ].copy()

    summary.to_csv(out_name, index=False)

if __name__ == "__main__":
    main()

