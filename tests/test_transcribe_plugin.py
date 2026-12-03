"""Unit tests for the SongTranscribe sample-to-cover plugin and YuE2 engine enhancements."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SDK_DIR = ROOT / "Resources" / "plugins" / "sdk"
TRANSCRIBE_SRC = ROOT / "Resources" / "plugins" / "transcribe" / "src"
for p in (str(SDK_DIR), str(TRANSCRIBE_SRC)):
    if p not in sys.path:
        sys.path.insert(0, p)

import artifact as tr_artifact  # noqa: E402
import transcriber as tr_mod  # noqa: E402

YUE2_SOURCE = ROOT / "Resources" / "engines" / "yue2" / "src" / "plugin.py"
YUE2_SPEC = importlib.util.spec_from_file_location("yue2_plugin_ext", YUE2_SOURCE)
yue2 = importlib.util.module_from_spec(YUE2_SPEC)
assert YUE2_SPEC and YUE2_SPEC.loader
YUE2_SPEC.loader.exec_module(yue2)


class StopLyra(Exception):
    pass


class SongTranscribeTests(unittest.TestCase):
    def test_manifest_and_artifact_digests_align(self) -> None:
        manifest = json.loads((ROOT / "Resources/plugins/transcribe/plugin.json").read_text("utf-8"))
        self.assertEqual(manifest["id"], "transcribe")
        self.assertEqual(manifest["capabilities"], ["music.transcribe"])
        by_repo = {m["repo"]: (m["revision"], m["bytes"]) for m in manifest["models"]}
        summed: dict[str, int] = {}
        revs: dict[str, str] = {}
        for _, repo, rev, _, size, _ in tr_artifact.FILES:
            summed[repo] = summed.get(repo, 0) + size
            revs[repo] = rev
        for repo, (rev, declared_bytes) in by_repo.items():
            self.assertEqual(rev, revs[repo])
            self.assertEqual(declared_bytes, summed[repo])

    def test_parse_bpm_and_key_from_labs(self) -> None:
        beat_lab = "0.0\t1\t4\t4\n0.5\t2\t4\t4\n1.0\t3\t4\t4\n1.5\t4\t4\t4\n"
        self.assertEqual(tr_mod.parse_bpm_from_beats(beat_lab), 120.0)

        key_lab = "0.0\t4.0\tC:maj\n4.0\t24.0\tA:min\n"
        self.assertEqual(tr_mod.parse_dominant_key(key_lab), ("A", "minor"))

    def test_structured_lyrics_aligns_sections_and_filters_hallucinations(self) -> None:
        structure = [
            (0.0, 4.0, "intro"),
            (4.0, 14.0, "verse"),
            (14.0, 24.0, "chorus"),
            (24.0, 32.0, "solo"),
            (32.0, 42.0, "outro"),
        ]
        segments = [
            {"start": 0.5, "end": 2.0, "text": "Thank you.", "no_speech_prob": 0.75},
            {"start": 4.5, "end": 8.5, "text": "♪ Walking down the neon street ♪", "no_speech_prob": 0.05},
            {"start": 9.0, "end": 13.0, "text": "Shadows underneath my feet", "no_speech_prob": 0.04},
            {"start": 15.0, "end": 21.0, "text": "Turn the frequency up tonight!", "no_speech_prob": 0.02},
            {"start": 33.0, "end": 39.0, "text": "Fading into the dawn", "no_speech_prob": 0.10},
        ]
        lyrics, instrumental = tr_mod.format_structured_lyrics(segments, structure)
        self.assertFalse(instrumental)
        self.assertIn("[Verse]\nWalking down the neon street\nShadows underneath my feet", lyrics)
        self.assertIn("[Chorus]\nTurn the frequency up tonight!", lyrics)
        self.assertIn("[Solo]", lyrics)
        self.assertIn("[Outro]\nFading into the dawn", lyrics)
        self.assertNotIn("Thank you", lyrics)

    def test_instrumental_detected_when_no_singing_segments_remain(self) -> None:
        segments = [
            {"start": 0.0, "end": 3.0, "text": "[Music]", "no_speech_prob": 0.1},
            {"start": 5.0, "end": 7.0, "text": "Thank you.", "no_speech_prob": 0.85},
        ]
        lyrics, instrumental = tr_mod.format_structured_lyrics(segments, [(0.0, 10.0, "instrumental")])
        self.assertTrue(instrumental)
        self.assertEqual(lyrics, "[Instrumental]")

    def test_plugin_rpc_initialize_and_status(self) -> None:
        plugin_py = ROOT / "Resources/plugins/transcribe/src/plugin.py"
        with tempfile.TemporaryDirectory() as tmp:
            env_input = (
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                            "params": {"protocol": 1, "host": {"name": "test", "version": "1"}}}) + "\n" +
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "status", "params": {}}) + "\n" +
                json.dumps({"jsonrpc": "2.0", "id": 3, "method": "shutdown", "params": {}}) + "\n"
            )
            proc = subprocess.run(
                [sys.executable, str(plugin_py), "serve"],
                input=env_input,
                capture_output=True,
                text=True,
                env={"PATH": "/usr/bin:/bin", "PLUGIN_DATA": tmp},
                timeout=10,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            lines = [json.loads(ln) for ln in proc.stdout.splitlines() if ln.strip()]
            self.assertEqual(lines[0]["result"]["id"], "transcribe")
            self.assertEqual(lines[0]["result"]["capabilities"], ["music.transcribe"])
            self.assertFalse(lines[1]["result"]["ready"])


class YuE2EnhancementTests(unittest.TestCase):
    def _fixture_dirs(self, root: Path) -> tuple[Path, Path]:
        model = root / "model"
        model.mkdir()
        (model / "conversion.json").write_text('{"precisions": {}, "files": {}}', encoding="utf-8")
        (model / "ar-bf16.safetensors").touch()
        vae = root / "m-a-p/YuE2-Vae"
        vae.mkdir(parents=True)
        (vae / "config.json").touch()
        (vae / "model.safetensors").touch()
        return model, root

    def test_planner_caps_preview_limit_euler_and_abc_cot_promotion(self) -> None:
        captured: dict = {}

        def fake_popen(cmd, **kwargs):
            req_idx = cmd.index("--request") + 1
            captured["cmd"] = cmd
            captured["request"] = json.loads(Path(cmd[req_idx]).read_text("utf-8"))
            raise StopLyra

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model, models_dir = self._fixture_dirs(root)
            # 1. Full CoT + Euler + 60s preview cap (no custom ABC -> planner capped at 1200)
            params = {
                "caption": "Cyber metal, 140 BPM",
                "lyrics": "[Verse]\nTest line",
                "seed": 42,
                "model_dir": str(model),
                "models_dir": str(models_dir),
                "output_path": str(root / "song.wav"),
                "options": {"cot": "full", "ode_method": "euler", "preview_limit": "60s"},
            }
            with patch.object(yue2.subprocess, "Popen", side_effect=fake_popen):
                with self.assertRaises(StopLyra):
                    yue2.generate(params, None)
            self.assertEqual(captured["request"]["generation_config"]["ode_method"], "euler")
            self.assertEqual(captured["request"]["abc_sampling"], {"max_tokens": 1200})
            self.assertEqual(captured["request"]["semantic_sampling"], {"max_tokens": 1500})

            # 2. Custom ABC supplied while cot='off' -> auto-promoted to 'melody' & abc_sampling omitted
            params_abc = {
                **params,
                "options": {"cot": "off", "abc": "X: 1\nM: 4/4\nK: C\nCDEF|"},
            }
            with patch.object(yue2.subprocess, "Popen", side_effect=fake_popen):
                with self.assertRaises(StopLyra):
                    yue2.generate(params_abc, None)
            cmd = captured["cmd"]
            self.assertEqual(cmd[cmd.index("--mode") + 1], "melody")
            self.assertIn("--abc", cmd)
            self.assertNotIn("abc_sampling", captured["request"])

    def test_plan_score_capability_writes_music_plan_schema(self) -> None:
        class FakeProc:
            returncode = 0

            def __init__(self, cmd):
                out_dir = Path(cmd[cmd.index("--output") + 1])
                out_dir.mkdir(parents=True, exist_ok=True)
                (out_dir / "score.abc").write_text("X: 1\nM: 4/4\nK: Am\nABCD|\n", encoding="utf-8")
                (out_dir / "plan.json").write_text(
                    json.dumps({"truncated": False, "timing": {"seconds": 3.45}}),
                    encoding="utf-8",
                )
                self.stdout = iter(["[YuE2] Running Planning score: 42 tokens\n"])

            def wait(self, timeout=None):
                return 0

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model, models_dir = self._fixture_dirs(root)
            params = {
                "caption": "Synthwave, 118 BPM",
                "lyrics": "[Verse]\nNeon skyline",
                "seed": 99,
                "model_dir": str(model),
                "models_dir": str(models_dir),
                "options": {"cot": "off"},  # auto-promoted to melody for score-only
            }
            with patch.object(yue2.subprocess, "Popen", side_effect=lambda cmd, **kw: FakeProc(cmd)):
                res = yue2.plan_score(params, None)
            self.assertEqual(res["schema"], "music.plan/1")
            self.assertEqual(res["cot"], "melody")
            self.assertEqual(res["seed"], 99)
            self.assertIn("K: Am", res["abc"])
            self.assertEqual(res["stages"]["plan"], 3.45)


if __name__ == "__main__":
    unittest.main()
