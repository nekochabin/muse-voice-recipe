---
name: muse-voice-recipe
description: Design a Muse agent's original voice as a reproducible "recipe" — compose the voice caption from 3 simple questions, screen many seed candidates automatically, audition the top 5 in a single file, verify 3 emotions, then issue a private versioned recipe (PNG + YAML + fixed voice data) to reuse the chosen voice with verified settings. Uses muse-irodori-voice as the synthesis engine. Use when the user wants to create, tune, share, or reproduce an agent voice with minimal listening effort.
---

# Muse Voice Recipe — 声を「レシピ」で作る

声づくりを、運任せのシード抽選から「再現できるレシピ」に変える手順。
エンジン（モデル取得・推論・参照潜在の固定・長文の分割生成）は
`muse-irodori-voice` スキルに任せ、本スキルはその前後に
「設計の型・選抜の自動化・検証・記録」を足す。

声の同一性は数値では決められない。機械は候補を絞るところまで、
最後の決定は必ず人間の耳で行う。

## 前提

- `muse-irodori-voice` が導入済みで、推論できる状態であること。
- 新規作成は v5 PDD4（irodori-cpu）。既存の v4.1 ONNX 参照潜在（.npz）は旧経路で維持する。v5 経路は 2026-12-29 時点で実環境未検証であり、採用前に感情3点を生成して人間が試聴すること（v4.1 経路は同日に Muse VM で実音声検証済み）。
- 以下、ENGINE = ~/workspace/custom-skills/muse-irodori-voice とする。
- 本スキルの Python には `python3 -m pip install -r requirements.txt` で依存を導入する。
  v4.1 の推論用には ENGINE の .venv を使う。日本語フォント（Linux: fonts-noto-cjk）も用意する。

## ルール（エンジン側の前提を引き継ぐ）

- 特定の声優・キャラクター等の固有名詞での声の指定は受け付けない。
  希望は「特徴を表す言葉」に置き換えてから設計する。
- 出力した音声を公開する場合は、AI音声であることを明示する。
- recipe.yaml と固定済み声ファイルの組が再現の正本。口頭のメモ・カード画像だけで代用しない。
- 固定音声は私的に保存し、公開リポジトリに含めない。無断で実在人物・キャラクターの録音を参照にしない。

## 手順1: 3つの質問でキャプションを合成する

ユーザーに次の3つだけを聞く（選択肢で提示すると速い）。

1. 声の種類と高さ: 若い女性・高め／若い女性・中くらい／大人の女性・落ち着き／若い男性・高め／若い男性・中くらい／大人の男性・低め など
2. 明るさ: 澄んだ明るい／やさしい柔らかさ／元気で張りがある／落ち着いた深み
3. 話し方: 素直で健気・一生懸命／しっかり者で明快／のんびり穏やか／クールで淡々

`scripts/compose_caption.py` でキャプション文に合成する。

    python3 scripts/compose_caption.py --voice young-f --pitch high --brightness clear --style earnest

合成されたキャプションは以後固定する。途中で変えると候補の比較が壊れる。

## 手順2: 候補を多めに作り、機械が一次審査する

1. 喜哀の混ざった短い選定文・キャプションを固定して、シードを大きく離して候補を16本生成する。
   v5 では全候補を同じモデル・精度・decoder で生成する。

    `irodori-cpu say irodori-tts-v5-pdd4 --precision int8 --codec-decoder w384-48k --voice none --voice-caption "<キャプション>" --seed <seed> --text "<選定文>" -o cand_<seed>.wav`

   v4.1 旧経路の場合はエンジン側の tokenize_text.py / infer_onnx.py を使う（int8、切り捨て係数0.85）。
   エンジン・選定文・キャプション・各シード・候補ファイル名の対応を記録する。
2. 一次審査: `scripts/screen_candidates.py` が各候補の音程の中央値（F0）・
   有声率・周期性（正規化自己相関ピークの平均）をはかり、目標音程への近さで順位付けする。

    python3 scripts/screen_candidates.py cand_*.wav --target-f0 260 --top 5

   目標音程の目安: 若い女性・高め 250〜300Hz（実測の採用例は302Hz）／
   若い女性・中くらい 210〜240／大人の女性 180〜210／
   若い男性 130〜160／大人の男性 100〜130。
   一次審査は足切りであり、最終決定ではない。実測では、耳で選ばれた声が
   ランキング中位だった例がある（音程が目標より高めの声が好まれた）。
3. 上位最大5本だけを聞く。無声・周期性不足の候補は top に含めない。
   0本なら選定条件を見直し、候補を再生成する。下位も記録には残す。

## 手順3: 聞き比べは1本のファイルで

`scripts/make_audition.py` が上位5本をビープ音区切りで1本に連結し、
再生順と候補ファイルの対応表（audition.wav-map.txt）を出す。
サンプルレートの異なる候補は混ぜない（高さ・速さが変わるため）。

    python3 scripts/make_audition.py top1.wav top2.wav ... --out audition.wav

ユーザーは audition.wav を1回聞いて、番号で1本選ぶ。
選ばれた1本がそのエージェントの声になる。

## 手順4: 固定の前に感情3点テスト

選ばれた原本候補（聞き比べ用の連結ファイルではない）から声を固定する。

- v5: `irodori-cpu voice winner.wav my-voice.voice.gguf`
- v4.1: `ENGINE/.venv/bin/python ENGINE/scripts/make_ref_latents.py --clips winner.wav --n-avg 8 --normalize-db -16 --out my-voice.npz`

固定音声のファイルは一度作り、以後ずっと使い回す。再エンコードしない。
異なる本文に同じシードを使うことだけでは、声の同一性を保証できない。

その固定音声から次の3文を、同じ日常生成設定で生成して聴く。

- 喜: 「やったぁ！うまくいきましたよ！」
- 哀: 「今日は少しだけ、うまくいかない日でした。でも、明日はきっと大丈夫です。」
- ふだん: 「今日の予定は3件です。午前は資料の確認、午後は面談です。」

v5 の日常生成では `irodori-cpu say irodori-tts-v5-pdd4 --precision int8 --codec-decoder w384-48k --voice my-voice.voice.gguf --seed 3 --instructions "<Style>" --text "<本文>" -o out.wav` を使う。Style は固定後の話し方指定であり、選定用キャプションとは別。
旧経路はエンジン側の参照潜在を指定する手順を守る。
崩れる場合はまず、選定文に感情の偏りがないか、モデル・固定ファイル・設定が一致しているか確認する。

## 手順5: ボイスレシピ v2 を発行する

v5 の例（採用シードと選定文は実際の記録に換える）：

```sh
python3 scripts/make_recipe_card.py --name マルチ --seed 987123 \
  --caption "実際の固定キャプション" --selection-text "実際の選定文" \
  --voice-file my-voice.voice.gguf --engine v5 \
  --engine-version "$(irodori-cpu --version)" --precision int8 \
  --synthesis-seed 3 --style "実際の日常生成用Style" \
  --memo "高め、澄んだ明るい音色" --out-dir ./recipe-v2
```

感情3点を**人間が聴いて確認済みの場合だけ** `--verified` を指定する。
`--model-revision` には分かる場合のみ実際のモデル revision またはチェックサムを記録する（自動検証はしない）。
`--out-dir` は新しいディレクトリとし、旧カードを上書きしない。JSON形式で書かれた `recipe.yaml` は YAML 1.2 としても読み取れる。
保存するもの:

- `recipe.yaml` — 選定時のキャプション・シード・本文、モデル・精度・ランタイム版、日常生成時のシード・Style、固定音声のSHA-256/サイズ、感情確認の記録
- `voice.voice.gguf`（v5）または `voice.npz`（v4.1）— 固定音声そのもののコピー
- `recipe-card.png` — 人間が確認するカード

旧 v4.1 ユーザーは `--engine v4.1 --voice-file my-voice.npz --engine-version "実際の旧エンジン版"` を指定。`--truncation-factor` (既定0.85)、`--ref-n-avg` (既定8)、`--ref-normalize-db` (既定-16)、`--synthesis-seed` (既定42) は実際の設定を記録する。`--style` は指定しない。元の選定文が不明なら空のままにする。v4.1 のキャプションは固定後もそのまま利用する。v1カードとシードだけで声を復元したと主張しない。

## 手順6: 再利用と回帰確認

新しい環境ではレシピディレクトリを一式移動し、生成前に必ず確認する。

```sh
python3 scripts/recipe_bundle.py verify ./recipe-v2/recipe.yaml
python3 scripts/recipe_bundle.py speak ./recipe-v2/recipe.yaml --text "今日の予定を確認します。" --out today.wav
```

`speak` は v5 専用・短い1区間（目安120字）。固定ファイルの SHA-256 とサイズ、`irodori-cpu --version` の一致を確認し、記録したモデル・精度・decoder・シード・Styleで生成する。
不一致なら生成せず、元のファイルや環境を復旧する。自動的に別の声や別のモデルに切り替えない。
v4.1 では `verify` の成功後、エンジン側の `tokenize_text.py`（manifest の `caption` を指定）と `infer_onnx.py` で生成する。`infer_onnx.py` には同梱の `voice.npz` を `--ref-latents` に、manifest の `engine.precision` を `--variant`、`engine.truncation_factor` を `--truncation-factor`、`synthesis.seed` を `--seed` に明示する。実際のエンジン版の一致は利用者が確認する。

固定ファイルの照合はバイト一致の確認であり、モデル重み・ハードウェア・推論実装までの一致や音響的な同一性は保証しない。モデルを更新・変更するときは再試聴する。

### Muse VM での実音声回帰確認（人間の耳が最終判定）

1. 同じ短文を固定レシピから別々の出力名で2回生成する。毎回同じファイル・設定で生成されたことを確認する。
2. 喜・哀・ふだんの3文も同じレシピで生成する。声の高さ・音色・話し方が本人の好みと一致し、感情だけが自然に切り替わるか確認する。
3. VMを変える場合、レシピ・ランタイム・モデルを揃えて1・2を繰り返す。F0・周期性は補助指標に過ぎず、人の確認なしに合格にしない。
