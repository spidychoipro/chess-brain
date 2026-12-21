"""코치 대국 별도 분류 테스트 (2026-12-21 사용자 결정)."""
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import db, pipeline, sync_status

CFG = {'chesscom': {'username': 'Me'}, 'local': {'pgn_folder': ''}}


class CoachCategoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.root = Path(self.tmp.name)
        self.env = patch('core.utils.project_root', return_value=self.root)
        self.env.start()
        db.init_db(force=True)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_coach_link_and_tab_classify_as_coach(self):
        self.assertEqual(pipeline.classify_chesscom_link(
            {'Link': 'https://www.chess.com/game/coach/123'}), 'coach')
        stats = pipeline.ingest_pgn_text(
            '[White "Me"]\n[Black "Coach"]\n[Date "2026.12.21"]\n'
            '[Result "*"]\n\n1. e4 e5 *\n',
            'bot', CFG, opponent_type='coach',
            classification_source='chesscom-official-history-download:coach-tab',
            classification_confidence=0.99)
        self.assertEqual(stats['coach_games'], 1)
        counts = db.game_classification_counts()
        self.assertEqual(counts['coach'], 1)
        self.assertEqual(counts['bot'], 0)
        # 분석 버킷은 기존처럼 bot이라 분석 대상은 바뀌지 않는다.
        conn = db.connect()
        try:
            self.assertEqual(
                conn.execute("SELECT source FROM games").fetchone()[0], 'bot')
        finally:
            conn.close()

    def test_legacy_bot_coach_tab_migrates_to_coach(self):
        # 옛 CHECK 테이블 + 봇으로 분류된 코치 탭 출처 대국을 재현한다.
        conn = db.connect()
        try:
            conn.execute("DROP TABLE game_classification_provenance")
            conn.execute(
                "CREATE TABLE game_classification_provenance ("
                "game_id TEXT PRIMARY KEY, opponent_type TEXT NOT NULL "
                "CHECK(opponent_type IN ('bot','human','unknown')), "
                "classification_source TEXT NOT NULL DEFAULT '', "
                "opponent_name TEXT DEFAULT '', opponent_id TEXT DEFAULT '', "
                "confidence REAL DEFAULT 0.0, observed_at INTEGER NOT NULL)")
            conn.execute(
                "INSERT INTO games (game_id, source) VALUES ('g1', 'bot')")
            conn.execute(
                "INSERT INTO game_classification_provenance VALUES "
                "('g1', 'bot', "
                "'chesscom-official-history-download:coach-tab', '', '', 0.99, 0)")
            conn.commit()
        finally:
            conn.close()
        db.init_db(force=True)
        counts = db.game_classification_counts()
        self.assertEqual((counts['coach'], counts['bot']), (1, 0))
        # 새 CHECK로 coach 직접 기록도 된다.
        self.assertTrue(db.record_game_classification(
            'g1', 'coach', 'x:coach-tab', force=True))

    def test_snapshot_shows_coach_count(self):
        snap = sync_status.build_snapshot(
            {'total': 6, 'human': 3, 'bot': 2, 'coach': 1, 'unknown': 0}, {})
        self.assertEqual(snap['coach'], 1)
        self.assertIn('코치 1', sync_status.format_snapshot(snap, compact=True))
        self.assertIn('코치 1판', sync_status.format_snapshot(snap))


if __name__ == '__main__':
    unittest.main()
