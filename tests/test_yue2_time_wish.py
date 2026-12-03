"""Verify the prompt sent to Lyra without loading model weights."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


SOURCE = Path(__file__).resolve().parents[1] / "Resources/engines/yue2/src/plugin.py"
SPEC = importlib.util.spec_from_file_location("yue2_plugin", SOURCE)
yue2 = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(yue2)


class LyraLaunch(Exception):
    pass


class TimeWishTests(unittest.TestCase):
    def launch_args(self, lyrics, wish=None, *, instrumental=False):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            model = root / "model"
            model.mkdir()
            (model / "conversion.json").write_text('{"precisions": {}, "files": {}}')
            (model / "ar-bf16.safetensors").touch()
            (root / "m-a-p/YuE2-Vae").mkdir(parents=True)
            (root / "m-a-p/YuE2-Vae/config.json").touch()
            (root / "m-a-p/YuE2-Vae/model.safetensors").touch()
            params = {"caption": "Genre: ambient\nMood: calm", "lyrics": lyrics,
                      "instrumental": instrumental, "model_dir": str(model),
                      "models_dir": str(root), "output_path": str(root / "song.wav"),
                      "options": {} if wish is None else {"time_wish_sec": wish}}
            with patch.object(yue2.subprocess, "Popen", side_effect=LyraLaunch) as launch:
                with self.assertRaises(LyraLaunch):
                    yue2.generate(params, None)
            args = launch.call_args.args[0]
            return args[args.index("--style") + 1], args[args.index("--lyrics") + 1]

    def test_instrumental_target_reaches_the_model_prompt(self):
        self.assertEqual(self.launch_args("should not be sung", 95, instrumental=True),
                         ("ambient, calm, about 95 seconds long", "[Instrumental]"))
        self.assertEqual(self.launch_args("[instrumental]", 42),
                         ("ambient, calm, about 42 seconds long", "[Instrumental]"))

    def test_auto_and_vocal_prompts_are_unchanged(self):
        self.assertEqual(self.launch_args(" "), ("ambient, calm", "[Instrumental]"))
        self.assertEqual(self.launch_args("[Verse]\nSing along", 95),
                         ("ambient, calm", "[Verse]\nSing along"))
