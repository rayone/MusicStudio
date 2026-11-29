"""Focused tests for the music LoRA library."""
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from safetensors.numpy import save_file

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Resources'))
from plugins.sdk.music_lora import inspect_adapter
import music_loras


class AdapterInspectionTests(unittest.TestCase):
    def test_supported_minimax_and_incomplete_pair(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'adapter.safetensors'
            prefix = 'text_encoders.model.layers.0.self_attn.k_proj'
            a = np.ones((1, 4096), np.float32)
            b = np.ones((1024, 1), np.float32)
            save_file({prefix + '.lora_A.weight': a, prefix + '.lora_B.weight': b}, str(path))
            layout = inspect_adapter(path, 'minimax_music3')
            self.assertEqual(layout.stages, ('ar',))
            self.assertEqual(layout.projections[0].projection, 'k_proj')
            save_file({prefix + '.lora_A.weight': a}, str(path))
            with self.assertRaisesRegex(ValueError, 'Incomplete LoRA pair'):
                inspect_adapter(path, 'minimax_music3')

    def test_yue_fused_projection_slices(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'adapter.safetensors'
            prefix = 'diffusion_model.model.layers.0.self_attn.qkv_proj'
            save_file({prefix + '.lora_A.weight': np.ones((1, 2048), np.float32),
                       prefix + '.lora_B.weight': np.ones((4096, 1), np.float32)}, str(path))
            layout = inspect_adapter(path, 'yue2')
            self.assertEqual(layout.stages, ('nar',))
            self.assertEqual([(p.projection, p.start, p.end) for p in layout.projections],
                             [('q_proj', 0, 2048), ('k_proj', 2048, 3072), ('v_proj', 3072, 4096)])

    def test_library_install_remove_reinstall(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            path = home / 'source.safetensors'
            prefix = 'text_encoders.model.layers.0.self_attn.k_proj'
            save_file({prefix + '.lora_A.weight': np.ones((1, 4096), np.float32),
                       prefix + '.lora_B.weight': np.ones((1024, 1), np.float32)}, str(path))
            first = music_loras.install(home, family='minimax_music3', file=path)
            self.assertTrue(path.exists())
            self.assertTrue(next(row for row in music_loras.list_loras(home)
                                 if row['id'] == first['id'])['installed'])
            with music_loras.resolve(home, {'id': first['id']}, 'minimax_music3') as selection:
                self.assertEqual(selection['strengths'], {'ar': 1.0})
                with self.assertRaisesRegex(ValueError, 'LoRA is in use'):
                    music_loras.remove(home, first['id'])
            music_loras.remove(home, first['id'])
            with self.assertRaisesRegex(ValueError, 'LoRA is not installed'):
                with music_loras.resolve(home, {'id': first['id']}, 'minimax_music3'):
                    pass
            self.assertEqual(music_loras.install(home, family='minimax_music3', file=path)['id'], first['id'])

    def test_invalid_strengths_and_corrupt_weights_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            path = home / 'source.safetensors'
            prefix = 'text_encoders.model.layers.0.self_attn.k_proj'
            save_file({prefix + '.lora_A.weight': np.ones((1, 4096), np.float32),
                       prefix + '.lora_B.weight': np.ones((1024, 1), np.float32)}, str(path))
            entry = music_loras.install(home, family='minimax_music3', file=path)
            for strengths in ({'ar': 0}, {'ar': float('nan')}, {'ar': True}, {'nar': 1}):
                with self.subTest(strengths=strengths), self.assertRaises(ValueError):
                    with music_loras.resolve(home, {'id': entry['id'], 'strengths': strengths}, 'minimax_music3'):
                        pass
            weights = home / 'loras' / 'minimax_music3' / entry['sha256'] / 'adapter.safetensors'
            with weights.open('ab') as stream:
                stream.write(b'x')
            with self.assertRaisesRegex(ValueError, 'integrity'):
                with music_loras.resolve(home, {'id': entry['id']}, 'minimax_music3'):
                    pass


if __name__ == '__main__':
    unittest.main()
