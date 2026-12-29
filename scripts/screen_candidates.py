#!/usr/bin/env python3
"""候補の音程と周期性による一次審査（声の同一性の測定ではない）。"""
import argparse
import json
import math
import numpy as np
import soundfile as sf


def analyze(path):
    x, sr = sf.read(path, dtype="float64")
    if x.ndim > 1:
        x = x[:, 0]
    if sr < 8000:
        raise ValueError(f"対応していないサンプルレートです: {sr} Hz")
    if not np.isfinite(x).all():
        raise ValueError(f"非有限の音声サンプルです: {path}")
    # 固定サンプル数ではなく時間で窓を設定。24kHz/48kHz で同じ条件にする。
    win, hop = round(sr * 0.064), round(sr * 0.032)
    lo, hi = math.ceil(sr / 400), math.floor(sr / 60)
    starts = range(0, len(x) - win + 1, hop)
    f0s, clarity = [], []
    for start in starts:
        seg = x[start:start + win]
        seg = seg - seg.mean()
        if np.sqrt(np.mean(seg ** 2)) < 0.03:
            continue
        # 重なる区間のエネルギーで正規化し、長い周期の不利を抑える。
        ac = np.correlate(seg, seg, mode="full")[win - 1:win + hi + 1]
        energy = np.concatenate(([0.0], np.cumsum(seg ** 2)))
        lag = np.arange(hi + 2)
        denom = np.sqrt(energy[win - lag] * (energy[win] - energy[lag]))
        corr = np.divide(ac, denom, out=np.zeros_like(ac), where=denom > 0)
        # 局所ピークを探し、同等のピークなら最初の周期を採る（倍周期誤認を減らす）。
        peaks = np.arange(lo, hi + 1)
        peaks = peaks[(corr[peaks] >= corr[peaks - 1]) & (corr[peaks] >= corr[peaks + 1])]
        if not len(peaks):
            continue
        best = float(np.max(corr[peaks]))
        if best < 0.6:
            continue
        peak = int(peaks[corr[peaks] >= max(0.6, best - 0.05)][0])
        clarity.append(float(np.clip(corr[peak], 0, 1)))
        f0s.append(sr / peak)
    return {"file": str(path), "f0": float(np.median(f0s)) if f0s else None,
            "voiced": len(f0s) / max(1, len(starts)),
            "clarity": float(np.mean(clarity)) if clarity else 0.0}


def rank(files, target_f0, top):
    if not math.isfinite(target_f0) or not 60 <= target_f0 <= 400:
        raise ValueError("target-f0 は 60〜400 Hz の有限の値を指定してください")
    if type(top) is not int or top < 1:
        raise ValueError("top は正の整数を指定してください")
    rows = [analyze(f) for f in files]
    for row in rows:
        row["score"] = (abs(math.log2(row["f0"] / target_f0)) - 0.15 * row["clarity"]
                        if row["f0"] is not None else 99.0)
    rows.sort(key=lambda row: (row["score"], row["file"]))
    return {"target_f0": target_f0, "ranking": rows,
            "top": [row for row in rows if row["f0"] is not None][:top]}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("files", nargs="+")
    ap.add_argument("--target-f0", type=float, required=True)
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    try:
        result = rank(a.files, a.target_f0, a.top)
        output = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
        if a.out:
            with open(a.out, "w", encoding="utf-8") as fp:
                fp.write(output + "\n")
        print(output)
    except (OSError, ValueError, RuntimeError) as exc:
        ap.exit(1, f"Error: {exc}\n")


if __name__ == "__main__":
    main()
