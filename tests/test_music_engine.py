from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
SDK_DIR = ROOT / "Resources" / "plugins" / "sdk"
if str(SDK_DIR) not in sys.path:
    sys.path.insert(0, str(SDK_DIR))

from music_engine import MusicEngine, RenderContext, RenderResult  # noqa: E402
import plugin_rpc as rpc  # noqa: E402


def _load_engine_plugin(name: str, rel_path: str):
    path = ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


yue2_mod = _load_engine_plugin("yue2_engine_plugin", "Resources/engines/yue2/src/plugin.py")
minimax_mod = _load_engine_plugin("minimax_engine_plugin", "Resources/engines/minimax-music3/src/plugin.py")


class DummyEngine(MusicEngine):
    require_caption = True

    def synthesize(self, ctx: RenderContext, job: rpc.Job | None) -> RenderResult:
        self.commit_wav(ctx.output_path, lambda partial: partial.write_bytes(b"RIFF"))
        return RenderResult(duration_sec=12.3456, sample_rate=44100, stages={"tokens": 1.234})


class TestSharedMusicEngine(unittest.TestCase):
    def test_both_yue2_and_minimax_inherit_shared_music_engine(self) -> None:
        self.assertIsInstance(yue2_mod.ENGINE_INSTANCE, MusicEngine)
        self.assertIsInstance(minimax_mod.ENGINE_INSTANCE, MusicEngine)
        self.assertEqual(yue2_mod.ENGINE_INSTANCE.family, "yue2")
        self.assertEqual(minimax_mod.ENGINE_INSTANCE.family, "minimax_music3")

    def test_shared_preset_and_control_validation(self) -> None:
        yue2_settings = yue2_mod.ENGINE_INSTANCE.resolve_settings({"preset": "quality", "options": {"cot": "melody"}})
        self.assertEqual(yue2_settings["steps"], 64)
        self.assertEqual(yue2_settings["cot"], "melody")

        mm_settings = minimax_mod.ENGINE_INSTANCE.resolve_settings({"preset": "draft", "options": {"guidance": 2.0}})
        self.assertEqual(mm_settings["steps"], 2)
        self.assertEqual(mm_settings["guidance"], 2.0)

        with self.assertRaises(rpc.PluginError) as bad_choice:
            yue2_mod.ENGINE_INSTANCE.resolve_settings({"options": {"cot": "invalid"}})
        self.assertEqual(bad_choice.exception.code, rpc.INVALID_PARAMS)

        with self.assertRaises(rpc.PluginError) as bad_range:
            minimax_mod.ENGINE_INSTANCE.resolve_settings({"options": {"steps": 999}})
        self.assertEqual(bad_range.exception.code, rpc.INVALID_PARAMS)

    def test_template_method_atomic_wav_and_envelope(self) -> None:
        dummy = DummyEngine(ROOT / "Resources/engines/minimax-music3/plugin.json")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "song.wav"
            res = dummy.generate(
                {
                    "caption": "Warm synth pad",
                    "lyrics": "",
                    "seed": 77,
                    "max_duration_sec": 30,
                    "model_dir": str(root),
                    "output_path": str(out),
                },
                None,
            )
            self.assertTrue(out.is_file())
            self.assertEqual(res["schema"], "music.generate/1")
            self.assertEqual(res["duration_sec"], 12.346)
            self.assertEqual(res["sample_rate"], 44100)
            self.assertTrue(res["instrumental"])
            self.assertEqual(res["stages"], {"tokens": 1.23})


if __name__ == "__main__":
    unittest.main()
