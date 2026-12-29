#!/usr/bin/env python3
"""Versioned voice recipe: preserve the actual fixed voice and verify its integrity.

recipe.yaml is emitted as JSON (a YAML 1.2 subset) to preserve Unicode, line
breaks and punctuation without depending on a third-party YAML parser.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys

ROUTES = {
    "v5": {"model": "irodori-tts-v5-pdd4", "precision": "int8",
           "decoder": "w384-48k", "artifact": "voice.voice.gguf", "seed": 3},
    "v4.1": {"model": "Irodori-TTS-v4.1-Small-MF", "precision": "int8",
             "artifact": "voice.npz", "seed": 42},
}
SCHEMA_VERSION = 2


def digest(path):
    h = hashlib.sha256()
    size = 0
    with Path(path).open("rb") as fp:
        for chunk in iter(lambda: fp.read(1024 * 1024), b""):
            h.update(chunk)
            size += len(chunk)
    if size == 0:
        raise ValueError(f"空のファイルです: {path}")
    return {"sha256": h.hexdigest(), "size_bytes": size}


def check_seed(seed):
    if type(seed) is not int or not 0 <= seed <= 2**31 - 1:
        raise ValueError("seed は 0〜2147483647 の整数を指定してください")
    return seed


def build_recipe(args, issued, artifact_path):
    route = ROUTES[args.engine]
    precision = args.precision or route["precision"]
    engine = {"route": args.engine, "model": route["model"],
              "precision": precision, "runtime_version": args.engine_version.strip(),
              "model_revision": args.model_revision}
    if args.engine == "v5":
        if args.truncation_factor is not None:
            raise ValueError("v5 に --truncation-factor は指定できません")
        engine["decoder"] = route["decoder"]
    else:
        if args.style:
            raise ValueError("--style は v5 専用です。v4.1 では固定キャプションを使います")
        engine["truncation_factor"] = 0.85 if args.truncation_factor is None else args.truncation_factor
        engine["reference_encoding"] = {"n_avg": args.ref_n_avg, "normalize_db": args.ref_normalize_db}
    artifact = {"file": route["artifact"], **digest(artifact_path)}
    recipe = {"schema_version": SCHEMA_VERSION, "name": args.name,
              "issued": issued, "caption": args.caption,
              "selection": {"seed": args.seed, "text": args.selection_text},
              "engine": engine, "reference": artifact,
              "synthesis": {"seed": route["seed"] if args.synthesis_seed is None else args.synthesis_seed,
                            "style": args.style},
              "feature_memo": args.memo,
              "emotion_test": "done" if args.verified else "not yet"}
    validate_recipe(recipe)
    return recipe


def validate_recipe(r):
    if not isinstance(r, dict) or r.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("旧形式または未知のレシピです。元の固定済み声ファイルから再発行してください")
    try:
        for key in ("name", "issued", "caption"):
            if not isinstance(r[key], str) or not r[key].strip():
                raise ValueError(f"必須項目が空です: {key}")
        check_seed(r["selection"]["seed"])
        check_seed(r["synthesis"]["seed"])
        for field in (r["selection"]["text"], r["synthesis"]["style"], r["feature_memo"]):
            if not isinstance(field, str):
                raise ValueError("選定文・Style・メモは文字列で指定してください")
        if r["emotion_test"] not in ("done", "not yet"):
            raise ValueError("不明な感情テスト状態です")
        e = r["engine"]
        route = ROUTES[e["route"]]
        if e["model"] != route["model"] or e["precision"] not in ("int8", "f32"):
            raise ValueError("モデルまたは精度が対応していません")
        if not isinstance(e["runtime_version"], str) or not e["runtime_version"].strip():
            raise ValueError("エンジンのバージョンを記録してください")
        if e["model_revision"] is not None and (not isinstance(e["model_revision"], str) or not e["model_revision"].strip()):
            raise ValueError("model_revision は空でない文字列または null にしてください")
        if e["route"] == "v5":
            if e["decoder"] != route["decoder"]:
                raise ValueError("対応していない decoder です")
        else:
            if r["synthesis"]["style"]:
                raise ValueError("Style は v5 専用です")
            f = e["truncation_factor"]
            if type(f) not in (float, int) or not math.isfinite(f) or not 0 < f <= 1:
                raise ValueError("truncation_factor は 0 より大きく 1 以下にしてください")
            enc = e["reference_encoding"]
            if type(enc["n_avg"]) is not int or enc["n_avg"] < 1:
                raise ValueError("参照の平均回数は正の整数にしてください")
            db = enc["normalize_db"]
            if type(db) not in (float, int) or not math.isfinite(db):
                raise ValueError("参照の正規化値は有限の数値にしてください")
        ref = r["reference"]
        # A fixed basename prevents path traversal and accidental references outside the bundle.
        if ref["file"] != route["artifact"]:
            raise ValueError("固定音声ファイル名がエンジンと一致しません")
        if not isinstance(ref["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", ref["sha256"]):
            raise ValueError("SHA-256 の形式が正しくありません")
        if type(ref["size_bytes"]) is not int or ref["size_bytes"] <= 0:
            raise ValueError("不正な固定音声ファイルサイズです")
    except (KeyError, TypeError) as exc:
        raise ValueError(f"レシピの必須項目または形式が不正です: {exc}") from exc
    return r


def verify_recipe(path):
    path = Path(path)
    try:
        recipe = validate_recipe(json.loads(path.read_text(encoding="utf-8")))
    except json.JSONDecodeError as exc:
        raise ValueError("旧形式または壊れた recipe.yaml です。固定済み声ファイルから再発行してください") from exc
    ref = recipe["reference"]
    artifact = path.parent / ref["file"]
    if artifact.is_symlink() or not artifact.is_file():
        raise ValueError(f"固定済み声ファイルがありません: {artifact}")
    if digest(artifact) != {k: ref[k] for k in ("sha256", "size_bytes")}:
        raise ValueError("固定音声ファイルの SHA-256 またはサイズが一致しません。生成を中止します")
    return recipe, artifact.resolve()


def v5_command(recipe, artifact, text, out, executable="irodori-cpu"):
    e = recipe["engine"]
    if e["route"] != "v5":
        raise ValueError("speak は v5 専用です。v4.1 は SKILL.md の旧経路で確認してください")
    args = [executable, "say", e["model"], "--precision", e["precision"],
            "--codec-decoder", e["decoder"], "--voice", str(artifact),
            "--seed", str(recipe["synthesis"]["seed"])]
    if recipe["synthesis"]["style"]:
        args += ["--instructions", recipe["synthesis"]["style"]]
    return args + ["--text", text, "-o", str(out)]


def speak(path, text, out, executable="irodori-cpu"):
    recipe, artifact = verify_recipe(path)
    out = Path(out).resolve()
    if out.exists() or out == artifact:
        raise ValueError("出力先は既存ファイルと異なる新しいパスを指定してください")
    command = v5_command(recipe, artifact, text, out, executable)
    version = subprocess.check_output([executable, "--version"], text=True).strip()
    if version != recipe["engine"]["runtime_version"]:
        raise ValueError(f"ランタイムが一致しません (記録: {recipe['engine']['runtime_version']}, 現在: {version})")
    subprocess.run(command, check=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="command", required=True)
    verify = sub.add_parser("verify", help="固定音声ファイルの整合性確認")
    verify.add_argument("recipe")
    say = sub.add_parser("speak", help="v5の固定音声で1区間生成（既存出力は上書きしない）")
    say.add_argument("recipe")
    say.add_argument("--text", required=True)
    say.add_argument("--out", required=True)
    say.add_argument("--irodori-cpu", default="irodori-cpu")
    a = ap.parse_args()
    try:
        if a.command == "verify":
            recipe, artifact = verify_recipe(a.recipe)
            print(f"OK: {artifact.name} / SHA-256 {recipe['reference']['sha256']}")
        else:
            speak(a.recipe, a.text, a.out, a.irodori_cpu)
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        ap.exit(1, f"Error: {exc}\n")


if __name__ == "__main__":
    main()
