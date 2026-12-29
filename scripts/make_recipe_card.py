#!/usr/bin/env python3
"""Issue a versioned voice recipe directory with PNG, YAML and fixed voice data."""
import argparse
from datetime import date
import json
from pathlib import Path
import shutil
from PIL import Image, ImageDraw, ImageFont
from recipe_bundle import ROUTES, build_recipe, verify_recipe

FONT_PATHS = (
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/System/Library/Fonts/ヒラギノ角ゴシック W3.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
)


def find_font(custom):
    for path in (custom,) if custom else FONT_PATHS:
        if Path(path).is_file():
            return path
    raise ValueError("日本語フォントが見つかりません。--font でフォントを指定してください")


def wrap(draw, text, font, maxw):
    lines = []
    for paragraph in text.split("\n"):
        cur = ""
        for ch in paragraph:
            if cur and draw.textlength(cur + ch, font=font) > maxw:
                lines.append(cur)
                cur = ch
            else:
                cur += ch
        lines.append(cur)
    return lines


def render(recipe, out, font_path):
    engine = recipe["engine"]
    fields = [
        ("ボイスレシピカード v2", 42, True),
        (f"エージェント: {recipe['name']}", 44, False),
        (f"発行日: {recipe['issued']}", 30, False),
        ("キャプション（声の設計）", 34, True),
        (recipe["caption"], 34, False),
        (f"採用シード: {recipe['selection']['seed']} / 生成シード: {recipe['synthesis']['seed']}", 32, False),
        (f"エンジン: {engine['model']} / {engine['precision']}", 30, False),
        (f"ランタイム: {engine['runtime_version']}", 30, False),
        (f"固定音声: {recipe['reference']['file']}", 32, True),
        (f"SHA-256: {recipe['reference']['sha256']}", 25, False),
        (f"特徴メモ: {recipe['feature_memo']}", 30, False),
        ("感情3点テスト: " + ("実施済み（人による確認）" if recipe['emotion_test'] == 'done' else "未実施"), 30, False),
        ("再利用には recipe.yaml と固定音声ファイルが必要です。", 28, True),
    ]
    measure = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    wrapped = []
    for text, size, accent in fields:
        font = ImageFont.truetype(font_path, size)
        lines = wrap(measure, text, font, 1080)
        wrapped.append((lines, font, size + 18, accent))
    height = 160 + sum(len(lines) * step + 18 for lines, _, step, _ in wrapped)
    img = Image.new("RGB", (1240, height), (18, 52, 74))
    d = ImageDraw.Draw(img)
    y = 80
    for lines, font, step, accent in wrapped:
        for line in lines:
            d.text((80, y), line, font=font, fill=(255, 205, 150) if accent else (255, 255, 255))
            y += step
        y += 18
    d.rounded_rectangle([36, 36, 1204, height - 36], radius=30, outline=(255, 190, 110), width=4)
    img.save(out)


def parser():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--name", required=True)
    ap.add_argument("--seed", required=True, type=int, help="採用候補のシード")
    ap.add_argument("--caption", required=True)
    ap.add_argument("--memo", default="")
    ap.add_argument("--out-dir", required=True, help="未作成のディレクトリ（旧版を上書きしない）")
    ap.add_argument("--verified", action="store_true", help="人間が感情3点テストを確認済みの場合のみ")
    ap.add_argument("--engine", choices=ROUTES, default="v5")
    ap.add_argument("--voice-file", required=True, help="作成済み .voice.gguf (v5) または .npz (v4.1)")
    ap.add_argument("--engine-version", required=True, help="v5 は irodori-cpu --version の出力。v4.1 は実際のエンジン版")
    ap.add_argument("--model-revision", help="取得したモデルの revision / チェックサム。分からなければ省略")
    ap.add_argument("--selection-text", default="", help="選定に使った文（旧カードからの移行で不明なら空）")
    ap.add_argument("--precision", choices=("int8", "f32"))
    ap.add_argument("--synthesis-seed", type=int, help="固定後のシード (v5: 3 / v4.1: 42)")
    ap.add_argument("--style", default="", help="v5 固定後の Style 指示（選定用キャプションとは別）")
    ap.add_argument("--truncation-factor", type=float, help="v4.1 のみ（既定 0.85）")
    ap.add_argument("--ref-n-avg", type=int, default=8, help="v4.1 参照潜在の実際の平均回数")
    ap.add_argument("--ref-normalize-db", type=float, default=-16.0, help="v4.1 参照潜在の実際の正規化値")
    ap.add_argument("--font", help="日本語フォントファイル")
    return ap


def issue(a):
    source = Path(a.voice_file)
    filename = ROUTES[a.engine]["artifact"]
    extension = ".voice.gguf" if a.engine == "v5" else ".npz"
    if not source.name.endswith(extension) or not source.is_file():
        raise ValueError(f"{a.engine} の固定音声ファイル ({extension}) を指定してください")
    font = find_font(a.font)
    recipe = build_recipe(a, date.today().isoformat(), source)
    out = Path(a.out_dir)
    # Existing directories are never overwritten, including previous recipes.
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    try:
        shutil.copyfile(source, out / filename)
        render(recipe, out / "recipe-card.png", font)
        manifest = out / "recipe.yaml"
        manifest.write_text(json.dumps(recipe, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        verify_recipe(manifest)
    except Exception:
        shutil.rmtree(out)
        raise
    return out


def main():
    ap = parser()
    try:
        out = issue(ap.parse_args())
    except (ValueError, OSError) as exc:
        ap.exit(1, f"Error: {exc}\n")
    print(f"wrote {out}/recipe.yaml, recipe-card.png and fixed voice file")


if __name__ == "__main__":
    main()
