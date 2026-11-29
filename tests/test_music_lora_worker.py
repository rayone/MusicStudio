"""Generation provenance and migration tests with isolated database and WAV."""
import json
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import wave

import numpy as np
from safetensors.numpy import save_file

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'Resources'))
import music_loras
import studio


class ProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        db = self.home / 'studio.db'
        shutil.copyfile(ROOT / 'Resources/seed_studio.db', db)
        self.con = studio.connect(db)
        studio.apply_migrations(self.con)
        path = self.home / 'adapter.safetensors'
        prefix = 'text_encoders.model.layers.0.self_attn.k_proj'
        save_file({prefix + '.lora_A.weight': np.ones((1, 4096), np.float32),
                   prefix + '.lora_B.weight': np.ones((1024, 1), np.float32)}, str(path))
        self.entry = music_loras.install(self.home, family='minimax_music3', file=path)
        self.selection = {'id': self.entry['id'], 'strengths': {'ar': 0.65}}
        save_file({prefix + '.lora_A.weight': np.full((1, 4096), 2, np.float32),
                   prefix + '.lora_B.weight': np.ones((1024, 1), np.float32)}, str(path))
        self.particle_entry = music_loras.install(self.home, family='minimax_music3', file=path)
        self.particle = {'id': self.particle_entry['id'], 'strengths': {'ar': 0.4}}

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def render(self, echo=True, *, particle=None, echo_particle=True):
        def engine(**kwargs):
            params = kwargs['params']
            with wave.open(params['output_path'], 'wb') as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(8000)
                output.writeframes(b'\0\0' * 800)
            used = {key: value for key, value in params['lora'].items() if key != 'path'}
            used = {'lora': used} if echo else {}
            if particle and echo_particle:
                used['particle'] = {key: value for key, value in params['particle'].items() if key != 'path'}
            self.assertEqual(params['caption'], 'test')
            return {'used': used, 'sidecar_files': []}
        with patch.object(studio, 'DEFAULT_HOME', self.home), patch.object(studio, 'OUTPUT_DIR', self.home / 'out'), \
             patch.object(studio, 'run_engine', side_effect=engine), patch.object(studio, 'analyze_audio', return_value={}), \
             patch.object(music_loras, 'catalog', return_value=[self.particle_entry | {'pack': 'particle'}]), \
             patch.object(studio, 'normalize_audio_lufs', side_effect=ValueError('not needed')):
            return studio.generate_one(self.con, model_path='fixture', model_id='minimax_music3:MiniMax-Music3-mxfp8',
                                       family='minimax_music3', caption='test', lyrics='test', duration=1,
                                       steps=2, guidance=1.0, seed=123, target_format='wav',
                                       lora=self.selection, particle=particle)

    def test_matching_engine_provenance_persisted_and_tagged(self):
        item = self.render()
        row = self.con.execute('SELECT lora FROM generations WHERE id=?', (item['id'],)).fetchone()
        use = json.loads(row['lora'])
        self.assertEqual(use, item['lora'])
        self.assertEqual(use['strengths'], {'ar': 0.65})
        tags = studio.read_audio_tags(item['output_file'])
        self.assertEqual(json.loads(tags['gen']['lora']), use)
        self.assertEqual(json.loads(tags['gen']['generation_params'])['lora'], use)

    def test_both_adapters_are_tagged_and_saved_separately(self):
        item = self.render(particle=self.particle)
        row = self.con.execute('SELECT lora, particle FROM generations WHERE id=?', (item['id'],)).fetchone()
        tagged = json.loads(studio.read_audio_tags(item['output_file'])['gen']['generation_params'])
        for key, selection in (('lora', self.selection), ('particle', self.particle)):
            use = json.loads(row[key])
            self.assertEqual(use, tagged[key])
            self.assertEqual(use, item[key])
            self.assertEqual(use['id'], selection['id'])
            self.assertEqual(use['strengths'], selection['strengths'])

    def test_particle_not_echoed_cannot_masquerade_as_lora_only_take(self):
        with self.assertRaisesRegex(ValueError, 'Engine did not apply the requested Particle Effect'):
            self.render(particle=self.particle, echo_particle=False)
        self.assertEqual(list((self.home / 'out').glob('*.wav')), [])

    def test_missing_engine_echo_never_persists_or_leaves_wav(self):
        before = self.con.execute('SELECT COUNT(*) FROM generations').fetchone()[0]
        with self.assertRaisesRegex(ValueError, 'Engine did not apply the requested LoRA'):
            self.render(echo=False)
        self.assertEqual(self.con.execute('SELECT COUNT(*) FROM generations').fetchone()[0], before)
        self.assertEqual(list((self.home / 'out').glob('*.wav')), [])

    def test_missing_adapter_is_not_base_only(self):
        music_loras.remove(self.home, self.entry['id'])
        with self.assertRaisesRegex(ValueError, 'LoRA is not installed'):
            self.render()


    def test_queued_removed_adapter_fails_without_render(self):
        self.con.execute(
            "INSERT INTO jobs (batch_id, model_id, caption, lyrics, seed, params, status, position, progress, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 'queued', 1, 0, 1)",
            ('batch', 'minimax_music3:MiniMax-Music3-mxfp8', 'test', 'test', 123,
             json.dumps({'lora': self.selection, 'format': 'wav'})))
        self.con.commit()
        music_loras.remove(self.home, self.entry['id'])
        with patch.object(studio, 'DEFAULT_HOME', self.home), patch.object(studio, 'OUTPUT_DIR', self.home / 'out'), \
             patch.object(studio, 'seed_models'), patch.object(studio, 'retry_songwriter_reports'), \
             patch.object(studio, 'resolve_model', return_value=('fixture', 'minimax_music3:MiniMax-Music3-mxfp8', 'minimax_music3')), \
             patch.object(studio, 'run_engine') as engine:
            studio.cmd_worker(SimpleNamespace(db=self.home / 'studio.db', output_dir=self.home / 'out', post_process=False))
            engine.assert_not_called()
        row = self.con.execute("SELECT status, error FROM jobs WHERE batch_id='batch'").fetchone()
        self.assertEqual(row['status'], 'error')
        self.assertIn('LoRA is not installed', row['error'])
    def test_v16_rows_are_retained(self):
        db = sqlite3.connect(':memory:')
        db.execute('CREATE TABLE generations (id INTEGER PRIMARY KEY)')
        db.execute('INSERT INTO generations VALUES (42)')
        db.execute('PRAGMA user_version = 16')
        db.commit()
        studio.apply_migrations(db)
        self.assertEqual(db.execute('SELECT id, lora, particle FROM generations').fetchall(), [(42, None, None)])
        db.close()


if __name__ == '__main__':
    unittest.main()
