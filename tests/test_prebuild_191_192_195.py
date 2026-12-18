import json, os, tempfile, unittest
from pathlib import Path
from unittest import mock
from core import backup, config, db, jobs
class T(unittest.TestCase):
 def test_auto_fetch_default_off(self): self.assertFalse(config.DEFAULTS['chesscom']['auto_fetch'])
 def test_global_job_blocks(self):
  with jobs.global_job('a'):
   with self.assertRaises(RuntimeError):
    with jobs.global_job('b'): pass
 def test_corrupt_unique_and_warning(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'config.json'; p.write_text('{bad')
   with mock.patch.object(config,'config_path',return_value=p):
    config.load_config(); first=config.LAST_LOAD_WARNING; p.write_text('{bad2'); config.load_config()
   self.assertTrue(first); self.assertEqual(len(list(Path(d).glob('config.corrupt-*.json'))),2)
 def test_redact_and_restore_preserves_secret_snapshot(self):
  self.assertEqual(backup.redact_secrets({'x':{'client_secret':'s','ok':1}})['x']['client_secret'],'')
  with tempfile.TemporaryDirectory() as d:
   cfg=Path(d)/'config'; data=Path(d)/'data'; cfg.mkdir(); data.mkdir()
   (cfg/'config.json').write_text(json.dumps({'google_drive':{'api_key':'keep'}}))
   src=Path(d)/'config-old.json'; src.write_text(json.dumps({'google_drive':{'api_key':''}}))
   with mock.patch.object(backup.utils,'config_dir',return_value=cfg), mock.patch.object(backup.utils,'data_dir',return_value=data):
    backup.restore_backup(src)
   self.assertEqual(json.loads((cfg/'config.json').read_text())['google_drive']['api_key'],'keep')
   self.assertTrue(list((data/'backups').glob('pre-restore-*.json')))
 def test_init_once(self):
  old=(db._INIT_DONE,db._INIT_PATH)
  db._INIT_DONE=True; db._INIT_PATH=str(db.db_path())
  try:
   with mock.patch.object(db,'connect',side_effect=AssertionError): db.init_db()
  finally:
   db._INIT_DONE,db._INIT_PATH=old
 def test_scripts_and_ui_wiring(self):
  root=Path(__file__).parents[1]
  self.assertIn('.verified-',(root/'fetch-stockfish.ps1').read_text())
  self.assertIn('THIRD_PARTY_NOTICES',(root/'build.ps1').read_text())
  self.assertIn('LAST_LOAD_WARNING',(root/'ui/main.py').read_text())
  self.assertIn('_restore_backup',(root/'ui/tabs/settings.py').read_text())
if __name__=='__main__': unittest.main()
