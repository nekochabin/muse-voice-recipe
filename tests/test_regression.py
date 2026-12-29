"""Offline regression tests; no real voice/model assets, network or Muse VM required."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import soundfile as sf
from PIL import Image

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import make_audition
import make_recipe_card
import recipe_bundle
import screen_candidates


class BundleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        # Deliberately opaque stand-ins. These tests establish file integrity,
        # not the validity of a model-specific voice or the quality of synthesis.
        self.voice = self.root / "chosen.voice.gguf"
        self.voice.write_bytes(b"GGUF synthetic fixture, not a model")
        self.out = self.root / "new recipe"
        self.caption = '若い女性の声: "明るい"\n# 実際の設計\n最後の行。'

    def args(self, extra=()):
        return make_recipe_card.parser().parse_args([
            "--name", "テスト: A #1", "--seed", "987123", "--caption", self.caption,
            "--voice-file", str(self.voice), "--engine-version", "irodori-cpu 0.2.0",
            "--out-dir", str(self.out), "--memo", "# メモ\n喜び", "--style", "穏やかに",
            "--selection-text", "悲しい日。でも嬉しいことも。", *extra])

    def issue(self, extra=()):
        make_recipe_card.issue(self.args(extra))
        return self.out / "recipe.yaml"

    def test_bundle_preserves_exact_caption_and_fixed_data(self):
        manifest = self.issue(["--verified", "--model-revision", "revision-A"])
        recipe, fixed = recipe_bundle.verify_recipe(manifest)
        self.assertEqual(recipe["caption"], self.caption)
        self.assertEqual(recipe["selection"]["seed"], 987123)
        self.assertEqual(recipe["synthesis"], {"seed": 3, "style": "穏やかに"})
        self.assertEqual(recipe["engine"]["model_revision"], "revision-A")
        self.assertEqual(recipe["emotion_test"], "done")
        self.assertEqual(fixed.read_bytes(), self.voice.read_bytes())
        self.voice.unlink()  # source can disappear; bundle is self-contained
        moved = self.root / "moved"
        shutil.move(str(self.out), moved)
        self.assertEqual(recipe_bundle.verify_recipe(moved / "recipe.yaml")[0], recipe)
        with Image.open(moved / "recipe-card.png") as card:
            card.verify()

    def test_no_overwrite(self):
        manifest = self.issue()
        before = manifest.read_bytes()
        with self.assertRaises(FileExistsError):
            self.issue()
        self.assertEqual(manifest.read_bytes(), before)

    def test_missing_fixed_artifact(self):
        manifest = self.issue()
        (self.out / "voice.voice.gguf").unlink()
        with self.assertRaisesRegex(ValueError, "ありません"):
            recipe_bundle.verify_recipe(manifest)

    def test_modified_fixed_artifact(self):
        manifest = self.issue()
        fixed = self.out / "voice.voice.gguf"
        data = fixed.read_bytes()
        fixed.write_bytes(b"X" + data[1:])  # same byte length, different digest
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            recipe_bundle.verify_recipe(manifest)

    def test_path_traversal_rejected(self):
        manifest = self.issue()
        recipe = json.loads(manifest.read_text())
        recipe["reference"]["file"] = "../chosen.voice.gguf"
        manifest.write_text(json.dumps(recipe))
        with self.assertRaisesRegex(ValueError, "ファイル名"):
            recipe_bundle.verify_recipe(manifest)

    def test_symlink_rejected(self):
        manifest = self.issue()
        fixed = self.out / "voice.voice.gguf"
        fixed.unlink()
        fixed.symlink_to(self.voice)
        with self.assertRaises(ValueError):
            recipe_bundle.verify_recipe(manifest)

    def test_legacy_manifest_cannot_claim_fixed_voice(self):
        legacy = self.root / "old.yaml"
        legacy.write_text("name: test\nseed: 3\n")
        with self.assertRaisesRegex(ValueError, "旧形式"):
            recipe_bundle.verify_recipe(legacy)

    def test_legacy_npz_bundle_keeps_legacy_settings(self):
        self.voice = self.root / "fixed.npz"
        np.savez(self.voice, latent=np.zeros((1, 4)))
        manifest = self.issue(["--engine", "v4.1", "--style", "", "--precision", "f32", "--ref-n-avg", "12",
                               "--truncation-factor", "0.9", "--ref-normalize-db", "-18"])
        recipe, fixed = recipe_bundle.verify_recipe(manifest)
        self.assertEqual(fixed.name, "voice.npz")
        self.assertEqual(recipe["engine"]["precision"], "f32")
        self.assertEqual(recipe["engine"]["reference_encoding"], {"n_avg": 12, "normalize_db": -18.0})
        self.assertEqual(recipe["engine"]["truncation_factor"], 0.9)
        self.assertEqual(recipe["synthesis"]["seed"], 42)
        with self.assertRaisesRegex(ValueError, "v5 専用"):
            recipe_bundle.v5_command(recipe, fixed, "test", "out.wav")

    def test_engine_format_mismatch_fails_before_output(self):
        with self.assertRaisesRegex(ValueError, "npz"):
            self.issue(["--engine", "v4.1"])
        self.assertFalse(self.out.exists())

    def test_wrong_seed_and_empty_file_rejected(self):
        with self.assertRaisesRegex(ValueError, "seed"):
            self.issue(["--synthesis-seed", "-1"])
        self.assertFalse(self.out.exists())
        self.voice.write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "空のファイル"):
            self.issue()
        self.assertFalse(self.out.exists())

    def test_same_recipe_uses_same_synthesis_settings_for_different_texts(self):
        manifest = self.issue()
        with patch.object(recipe_bundle.subprocess, "check_output", return_value="irodori-cpu 0.2.0\n"), \
             patch.object(recipe_bundle.subprocess, "run") as run:
            recipe_bundle.speak(manifest, "喜び。", self.root / "happy.wav")
            recipe_bundle.speak(manifest, "悲しみ。", self.root / "sad.wav")
        a, b = [call.args[0] for call in run.call_args_list]
        self.assertEqual(a[:a.index("--text")], b[:b.index("--text")])
        self.assertEqual(a[a.index("--voice") + 1], str((self.out / "voice.voice.gguf").resolve()))
        self.assertEqual(a[a.index("--seed") + 1], "3")
        self.assertNotIn("--voice-caption", a)

    def test_runtime_version_mismatch_stops_inference(self):
        manifest = self.issue()
        with patch.object(recipe_bundle.subprocess, "check_output", return_value="irodori-cpu 0.3.0"), \
             patch.object(recipe_bundle.subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "ランタイム"):
                recipe_bundle.speak(manifest, "test", self.root / "out.wav")
        run.assert_not_called()

    def test_corrupt_artifact_stops_before_engine_invocation(self):
        manifest = self.issue()
        (self.out / "voice.voice.gguf").write_bytes(b"changed")
        with patch.object(recipe_bundle.subprocess, "check_output") as version, \
             patch.object(recipe_bundle.subprocess, "run") as run:
            with self.assertRaises(ValueError):
                recipe_bundle.speak(manifest, "test", self.root / "out.wav")
        version.assert_not_called()
        run.assert_not_called()


class AudioTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def wav(self, name, sr=24000, freq=260, seconds=0.64, noise=False):
        path = self.root / name
        t = np.arange(round(sr * seconds)) / sr
        x = (np.random.default_rng(2).normal(0, 0.15, len(t)) if noise else
             (0.2 * np.sin(2 * np.pi * freq * t) if freq else np.zeros(len(t))))
        sf.write(path, x, sr)
        return path

    def test_pitch_and_voiced_rate_at_both_sample_rates(self):
        for sr in (24000, 48000):
            for f0 in (110, 260, 300):
                with self.subTest(sr=sr, f0=f0):
                    row = screen_candidates.analyze(self.wav(f"{sr}-{f0}.wav", sr, f0))
                    self.assertAlmostEqual(row["f0"], f0, delta=3)
                    self.assertEqual(row["voiced"], 1.0)
                    self.assertGreater(row["clarity"], 0.9)

    def test_exact_one_frame_is_analyzed(self):
        row = screen_candidates.analyze(self.wav("one.wav", seconds=0.064))
        self.assertEqual(row["voiced"], 1.0)

    def test_silence_and_noise_are_not_top_candidates(self):
        tone = self.wav("tone.wav")
        noise = self.wav("noise.wav", noise=True)
        silent = self.wav("silence.wav", freq=0)
        rank = screen_candidates.rank([noise, silent, tone], 260, 5)
        self.assertEqual([v["file"] for v in rank["top"]], [str(tone)])
        self.assertEqual(len(rank["ranking"]), 3)

    def test_equal_scores_have_deterministic_order(self):
        a = self.wav("a.wav")
        b = self.wav("b.wav")
        self.assertEqual(screen_candidates.rank([a, b], 260, 5),
                         screen_candidates.rank([b, a], 260, 5))

    def test_invalid_target(self):
        for target in (0, float("nan"), float("inf"), -100):
            with self.assertRaises(ValueError):
                screen_candidates.rank([], target, 5)

    def test_mixed_sample_rates_fail_before_writing(self):
        a = self.wav("24.wav", 24000)
        b = self.wav("48.wav", 48000)
        out = self.root / "audition.wav"
        with self.assertRaisesRegex(ValueError, "サンプルレート"):
            make_audition.make_audition([a, b], out)
        self.assertFalse(out.exists())
        self.assertFalse(Path(str(out) + "-map.txt").exists())

    def test_audition_order_and_duration(self):
        a, b = self.wav("a.wav"), self.wav("b.wav", freq=110)
        out = self.root / "audition.wav"
        seconds, order = make_audition.make_audition([b, a], out)
        self.assertEqual(order, [f"1: {b}", f"2: {a}"])
        self.assertAlmostEqual(seconds, 2 * (0.64 + 1.6))
        x, sr = sf.read(out)
        self.assertEqual(sr, 24000)
        self.assertEqual(len(x), round(seconds * sr))
        with self.assertRaises(ValueError):
            make_audition.make_audition([a, b], out)

    def test_caption_is_deterministic(self):
        cmd = [sys.executable, str(SCRIPTS / "compose_caption.py"), "--voice", "young-f",
               "--pitch", "high", "--brightness", "clear", "--style", "earnest"]
        self.assertEqual(subprocess.check_output(cmd), subprocess.check_output(cmd))


if __name__ == "__main__":
    unittest.main()
