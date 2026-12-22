"""중복 정리와 봇 탭 분류 테스트."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import db, dedupe, pipeline, sync_status

CFG = {'chesscom': {'username': 'Me', 'auto_fetch': True}}


def pgn(event, black, moves='1. e4 e5 2. Nf3 Nc6 *', date='2026.12.19'):
    return (f'[Event "{event}"]\n[Site "Chess.com"]\n[White "Me"]\n'
            f'[Black "{black}"]\n[Date "{date}"]\n[Result "*"]\n\n{moves}\n')


class DedupeBotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(
            dir=Path(__file__).resolve().parent)
        self.root = Path(self.temp.name)
        self.patch = patch('core.utils.project_root', return_value=self.root)
        self.patch.start()
        db.init_db()

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def test_live_chess_event_is_not_human_evidence(self):
        self.assertEqual(pipeline.classify_chesscom_link(
            {'Event': 'Live Chess', 'Site': 'Chess.com'}), 'unknown')
        self.assertEqual(pipeline.classify_chesscom_link(
            {'Event': 'Vs. Computer', 'Site': 'Chess.com'}), 'bot')

    def test_bot_tab_ingest_overrides_event_human_and_merges(self):
        # 전체 다운로드에서 Live Chess로 들어온 봇 대국(모름).
        pipeline.ingest_pgn_text(
            pgn('Live Chess', 'Botty'), 'unknown', CFG,
            opponent_type='auto_link',
            classification_source='chesscom-official-history-download:link')
        counts = db.game_classification_counts()
        self.assertEqual((counts['total'], counts['bot']), (1, 0))
        # 봇 탭에서 같은 대국을 받으면 중복 없이 봇으로 확정.
        pipeline.ingest_pgn_text(
            pgn('Live Chess', 'Botty'), 'bot', CFG,
            opponent_type='bot',
            classification_source='chesscom-official-history-download:bot-tab')
        counts = db.game_classification_counts()
        self.assertEqual((counts['total'], counts['bot']), (1, 1))

    def test_merge_duplicates_preserves_learning(self):
        # 같은 수순, 날짜만 달라 해시 ID가 다른 중복 2행.
        pipeline.ingest_pgn_text(pgn('Live Chess', 'HumanA'), 'human', CFG,
                                 opponent_type='human')
        # 예전 버전이 만든 중복 행을 직접 재현한다.
        conn = db.connect()
        row = conn.execute("SELECT * FROM games LIMIT 1").fetchone()
        cols = [d[0] for d in conn.execute(
            "SELECT * FROM games LIMIT 0").description]
        values = [row[c] for c in cols]
        values[cols.index('game_id')] = row['game_id'] + '-dup'
        conn.execute(
            f"INSERT INTO games ({','.join(cols)}) "
            f"VALUES ({','.join('?' * len(cols))})", values)
        conn.commit()
        self.assertEqual(db.game_classification_counts()['total'], 2)
        gid = conn.execute(
            "SELECT game_id FROM games LIMIT 1").fetchone()[0]
        conn.execute(
            "INSERT INTO mistakes (fen, my_san, best_san, source_game_id,"
            " source, ply, reviewed, correct) VALUES"
            " ('fen1','e4','d4',?,'human',1,3,2)", (gid,))
        conn.commit()
        result = dedupe.merge_duplicate_games()
        self.assertEqual(result['removed'], 1)
        self.assertTrue(result['backup'])
        counts = db.game_classification_counts()
        self.assertEqual(counts['total'], 1)
        self.assertEqual(counts['human'] + counts['bot']
                         + counts['unknown'], counts['total'])
        kept = db.connect().execute(
            "SELECT reviewed, correct FROM mistakes").fetchall()
        self.assertEqual(len(kept), 1)
        self.assertEqual((kept[0][0], kept[0][1]), (3, 2))

    def test_merge_accepts_worker_kwargs(self):
        # UI 워커(PipelineWorker)는 on_progress/is_cancelled를 넘긴다.
        # 시그니처가 이를 받지 않아 실기기에서 실패했던 회귀 테스트.
        pipeline.ingest_pgn_text(pgn('Live Chess', 'HumanB'), 'human', CFG,
                                 opponent_type='human')
        conn = db.connect()
        row = conn.execute("SELECT * FROM games LIMIT 1").fetchone()
        cols = [d[0] for d in conn.execute(
            "SELECT * FROM games LIMIT 0").description]
        values = [row[c] for c in cols]
        values[cols.index('game_id')] = row['game_id'] + '-dup'
        conn.execute(
            f"INSERT INTO games ({','.join(cols)}) "
            f"VALUES ({','.join('?' * len(cols))})", values)
        conn.commit()
        seen = []
        result = dedupe.merge_duplicate_games(
            on_progress=seen.append, is_cancelled=lambda: False)
        self.assertEqual(result['removed'], 1)
        self.assertTrue(seen)
        progress = [s for s in seen if isinstance(s, dict)]
        self.assertTrue(progress)
        self.assertEqual(progress[-1]['done'], progress[-1]['total'])

    def test_snapshot_flags_duplicate_excess(self):
        snap = sync_status.build_snapshot(
            {'total': 756, 'human': 623, 'bot': 0, 'unknown': 133},
            {}, {'expected_total': 450, 'full_complete': True})
        self.assertFalse(snap['complete'])
        self.assertEqual(snap['duplicate_excess'], 306)
        self.assertIn('자동 동기화에서 정리', snap['incomplete_reason'])
        text = sync_status.format_snapshot(snap)
        self.assertIn('모름은', text)


if __name__ == '__main__':
    unittest.main()


class CoachEmptyDedupeTests(DedupeBotTests):
    def test_unknown_duplicate_with_different_result_merges(self):
        # 분류된 본과 결과/상대 표기가 다른 모름 중복본: 수순+한쪽 선수 일치로 합쳐진다.
        pipeline.ingest_pgn_text(pgn('Live Chess', 'Botty'), 'bot', CFG,
                                 opponent_type='bot',
                                 classification_source='x:bot-tab')
        conn = db.connect()
        row = conn.execute("SELECT * FROM games LIMIT 1").fetchone()
        cols = [d[0] for d in conn.execute(
            "SELECT * FROM games LIMIT 0").description]
        values = [row[c] for c in cols]
        values[cols.index('game_id')] = row['game_id'] + '-unknown'
        values[cols.index('black_name')] = '다른표기'
        values[cols.index('result')] = '1-0'
        values[cols.index('headers_json')] = (
            '{"White":"Me","Black":"다른표기","Result":"1-0"}')
        values[cols.index('chesscom_id')] = ''
        conn.execute(
            f"INSERT INTO games ({','.join(cols)}) "
            f"VALUES ({','.join('?' * len(cols))})", values)
        conn.execute(
            "INSERT INTO game_classification_provenance VALUES "
            "(?,?,?,?,?,?,?)",
            (values[cols.index('game_id')], 'unknown', 'link', '', '', 0.0, 0))
        conn.commit()
        self.assertEqual(db.game_classification_counts()['total'], 2)
        result = dedupe.merge_duplicate_games()
        self.assertEqual(result['removed'], 1)
        counts = db.game_classification_counts()
        self.assertEqual(counts, {'total': 1, 'human': 0, 'bot': 1,
                                  'coach': 0, 'unknown': 0})
