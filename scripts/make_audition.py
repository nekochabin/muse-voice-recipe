#!/usr/bin/env python3
"""上位候補を同じサンプルレートの聞き比べファイルに連結する。"""
import argparse
from pathlib import Path
import numpy as np
import soundfile as sf


def make_audition(files, out):
    sr_out = None
    parts, lines = [], []
    out = Path(out)
    map_path = Path(str(out) + "-map.txt")
    if out.exists() or map_path.exists():
        raise ValueError("聞き比べファイルまたは対応表が既にあります。新しい出力先を指定してください")
    for idx, f in enumerate(files, 1):
        x, sr = sf.read(f, dtype="float64")
        if x.ndim > 1:
            x = x[:, 0]
        if not len(x) or not np.isfinite(x).all():
            raise ValueError(f"空または不正な音声です: {f}")
        if sr_out is None:
            sr_out = sr
        if sr != sr_out:
            raise ValueError(f"サンプルレートが異なります: {f} ({sr} Hz、期待値 {sr_out} Hz)。同条件で生成し直してください")
        beep_t = np.arange(int(sr * 0.3)) / sr
        beep = 0.25 * np.sin(2 * np.pi * 880 * beep_t)
        gap = np.zeros(int(sr * 0.5))
        lead = np.zeros(int(sr * 0.3))
        parts += [lead, beep, gap, x, gap]
        # basename だけだと異なるディレクトリに同名候補がある場合に誤選択する。
        lines.append(f"{idx}: {f}")
    joined = np.concatenate(parts)
    sf.write(out, joined, sr_out)
    map_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(joined) / sr_out, lines


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("files", nargs="+")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    try:
        seconds, lines = make_audition(a.files, a.out)
    except (OSError, ValueError, RuntimeError) as exc:
        ap.exit(1, f"Error: {exc}\n")
    print(f"wrote {a.out} ({seconds:.1f}s) and {a.out}-map.txt")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
