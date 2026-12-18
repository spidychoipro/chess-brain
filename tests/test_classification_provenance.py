"""#225: 봇/사람 분류 provenance 박제 테스트.

특별봇 시나리오: 가져올 때 봇으로 기록되면, 나중에 봇이 사라지고
다른 폴더로 다시 가져와도 분류가 바뀌지 않아야 한다.
"""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import chess.pgn
from core import db, parser, pipeline


def pgn(white='Me', black='SpecialEventBot2024', link='https://www.chess.com/game/live/123456789'):
    return (
        f'[White "{white}"]\n[Black "{black}"]\n[Date "2024.05.01"]\n'
        f'[Result "*"]\n[Link "{link}"]\n\n1. e4 e5 2. Nf3 Nc6 *'
    )


def gid_of(text):
    return parser.game_id(chess.pgn.read_game(io.StringIO(text)))


class ProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.root = Path(self.temp.name)
        self.patch = patch('core.utils.project_root', return_value=self.root)
        self.patch.start()
        db.init_db()
        self.cfg = {'chesscom': {'username': 'Me', 'fallback_color': 'white'}}

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def test_special_bot_classification_is_immutable(self):
        text = pgn()
        gid = gid_of(text)
        pipeline.ingest_pgn_text(
            text, 'bot', self.cfg, opponent_type='bot',
            classification_source='folder:Bot', classification_confidence=0.9)
        prov = db.game_classification(gid)
        self.assertEqual(prov['opponent_type'], 'bot')
        self.assertEqual(prov['opponent_name'], 'SpecialEventBot2024')
        self.assertEqual(prov['classification_source'], 'folder:Bot')
        self.assertTrue(prov['observed_at'])

        # 봇이 사라진 뒤 사람 폴더로 다시 가져와도 분류는 그대로다.
        pipeline.ingest_pgn_text(
            text, 'human', self.cfg, opponent_type='human',
            classification_source='folder:Human', classification_confidence=0.9)
        prov = db.game_classification(gid)
        self.assertEqual(prov['opponent_type'], 'bot')
        self.assertEqual(prov['classification_source'], 'folder:Bot')

    def test_unclear_is_unknown_not_human_and_can_be_resolved(self):
        text = pgn(black='Someone', link='https://www.chess.com/game/live/222')
        gid = gid_of(text)
        pipeline.ingest_pgn_text(
            text, 'human', self.cfg, opponent_type='unknown',
            classification_source='folder:misc', classification_confidence=0.0)
        self.assertEqual(db.game_classification(gid)['opponent_type'], 'unknown')

        # 이후 명시 근거가 오면 unknown만 해소된다.
        pipeline.ingest_pgn_text(
            text, 'bot', self.cfg, opponent_type='bot',
            classification_source='folder:Bot', classification_confidence=0.9)
        self.assertEqual(db.game_classification(gid)['opponent_type'], 'bot')

    def test_legacy_game_without_provenance_is_unknown(self):
        db.upsert_game('legacy-1', 'human', pgn_text=pgn(), headers={'White': 'Me'})
        prov = db.game_classification('legacy-1')
        self.assertEqual(prov['opponent_type'], 'unknown')
        self.assertEqual(prov['classification_source'], 'legacy:no-provenance')

    def test_archive_provenance_recorded_on_resync_of_known_game(self):
        text = pgn(black='HumanOpponent', link='https://www.chess.com/game/live/333')
        gid = gid_of(text)
        # provenance 없이 먼저 들어간 기존 대국
        pipeline.ingest_pgn_text(
            text, 'human', self.cfg, opponent_type='unknown',
            classification_source='folder:misc', classification_confidence=0.0)
        self.assertEqual(db.game_classification(gid)['opponent_type'], 'unknown')
        # 아카이브 재동기화(빠른 건너뛰기 경로)에서 근거가 채워진다.
        pipeline.ingest_pgn_text(
            text, 'human', self.cfg, opponent_type='human',
            classification_source='chesscom-archive-api',
            classification_confidence=0.95)
        prov = db.game_classification(gid)
        self.assertEqual(prov['opponent_type'], 'human')
        self.assertEqual(prov['classification_source'], 'chesscom-archive-api')
        self.assertEqual(prov['opponent_name'], 'HumanOpponent')

    def test_local_folder_bot_and_unclear(self):
        folder = self.root / 'pgn'
        (folder / 'Bot').mkdir(parents=True)
        (folder / 'misc').mkdir(parents=True)
        bot_text = pgn()
        misc_text = pgn(black='Whoever', link='https://www.chess.com/game/live/444')
        (folder / 'Bot' / 'a.pgn').write_text(bot_text, encoding='utf-8')
        (folder / 'misc' / 'b.pgn').write_text(misc_text, encoding='utf-8')
        cfg = dict(self.cfg)
        cfg['local'] = {'pgn_folder': str(folder)}
        cfg['rclone'] = {'binary': '', 'config': '', 'remote': '', 'mount_point': ''}
        pipeline.sync_local_folder(cfg)
        self.assertEqual(db.game_classification(gid_of(bot_text))['opponent_type'], 'bot')
        self.assertEqual(db.game_classification(gid_of(misc_text))['opponent_type'], 'unknown')


if __name__ == '__main__':
    unittest.main()
