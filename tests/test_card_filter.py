"""카드 반복 필터링(재검증) 테스트."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import chess

from core import card_filter, db

CFG = {"mistakes": {"loss_threshold": 0.80, "skip_lost_positions": True}}

# 합법수가 여럿인 평범한 국면들
FEN_A = chess.STARTING_FEN
FEN_B = "rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2"
FEN_C = "rnbqkbnr/pppp1ppp/8/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R b KQkq - 1 2"
# 합법수가 하나뿐인 국면: Ra8+ 체크, 흑 킹 도망은 g7뿐, h7 폰은 Rh6에 막힘
FEN_ONLY = "R6k/7p/7R/8/8/8/8/K7 b - - 0 1"


class CardFilterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.patcher = patch('core.utils.project_root', return_value=Path(self.temp.name))
        self.patcher.start()
        db.init_db(force=True)
        self._seq = 0

    def tearDown(self):
        self.patcher.stop()
        self.temp.cleanup()

    def add(self, fen=FEN_A, **kw):
        self._seq += 1
        base = dict(
            fen=fen, my_san='a3', best_san='e4', loss=2.0,
            eval_before=0.5, eval_after=-1.5, source='human',
            source_game_id=f'g{self._seq}', ply=10,
        )
        base.update(kw)
        conn = db.connect()
        try:
            cur = conn.execute(
                "INSERT INTO mistakes (fen, my_san, best_san, loss, eval_before, "
                "eval_after, source, source_game_id, ply, mate_before, mate_after, "
                "reviewed, correct, wrong, reps, reviewed_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (base['fen'], base['my_san'], base['best_san'], base['loss'],
                 base['eval_before'], base['eval_after'], base['source'],
                 base['source_game_id'], base['ply'], base.get('mate_before'),
                 base.get('mate_after'), base.get('reviewed', 0),
                 base.get('correct', 0), base.get('wrong', 0),
                 base.get('reps', 0), base.get('reviewed_at', 0)),
            )
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()

    def row(self, card_id):
        conn = db.connect()
        try:
            return dict(conn.execute(
                "SELECT * FROM mistakes WHERE id=?", (card_id,)).fetchone())
        finally:
            conn.close()

    def test_below_threshold_and_lost_and_only_move_excluded(self):
        keep = self.add(FEN_A, loss=2.0)
        low = self.add(FEN_B, loss=0.3)
        lost = self.add(FEN_C, loss=2.0, eval_before=-5.0)
        only = self.add(FEN_ONLY, loss=2.0, my_san='Kg7')
        result = card_filter.cleanup_cards(cfg=CFG)
        self.assertEqual(result['checked'], 4)
        self.assertEqual(result['excluded'], 3)
        self.assertEqual(result['remaining'], 1)
        self.assertEqual(self.row(keep)['excluded'], 0)
        self.assertEqual(self.row(low)['filter_reason'], 'below_threshold')
        self.assertEqual(self.row(lost)['filter_reason'], 'lost_position')
        self.assertEqual(self.row(only)['filter_reason'], 'only_legal_move')
        # 삭제가 아니라 제외 표시다
        self.assertIsNotNone(self.row(low))

    def test_mate_related_card_not_excluded_by_loss(self):
        card = self.add(FEN_A, loss=0.1, mate_after=-3)
        result = card_filter.cleanup_cards(cfg=CFG)
        self.assertEqual(result['excluded'], 0)
        self.assertEqual(self.row(card)['excluded'], 0)

    def test_duplicate_keeps_one_representative(self):
        a = self.add(FEN_A, loss=1.0)
        b = self.add(FEN_A, loss=2.5)  # 손실 큰 쪽이 대표
        # 수순 카운터만 다른 같은 국면도 중복이다
        c = self.add(FEN_A.replace('0 1', '5 9'), loss=1.5)
        result = card_filter.cleanup_cards(cfg=CFG)
        self.assertEqual(result['excluded'], 2)
        self.assertEqual(result['by_reason'].get('duplicate'), 2)
        self.assertEqual(self.row(b)['excluded'], 0)
        self.assertEqual(self.row(a)['filter_reason'], 'duplicate')
        self.assertEqual(self.row(c)['filter_reason'], 'duplicate')

    def test_learning_history_protected(self):
        studied_low = self.add(FEN_B, loss=0.2, correct=3, wrong=1, reps=4,
                               reviewed_at=12345)
        dup_plain = self.add(FEN_A, loss=3.0)
        dup_studied = self.add(FEN_A, loss=1.0, wrong=2, reviewed=1)
        result = card_filter.cleanup_cards(cfg=CFG)
        # 학습 기록 카드는 임계값 미만이어도 제외하지 않는다
        self.assertEqual(self.row(studied_low)['excluded'], 0)
        self.assertGreaterEqual(result['protected'], 1)
        # 중복에서는 학습 기록 카드가 대표로 남고, 기록 없는 중복본만 제외된다
        self.assertEqual(self.row(dup_studied)['excluded'], 0)
        self.assertEqual(self.row(dup_plain)['filter_reason'], 'duplicate')
        # 기록 보존
        self.assertEqual(self.row(studied_low)['correct'], 3)
        self.assertEqual(self.row(studied_low)['reps'], 4)

    def test_repeats_until_stable_then_stops(self):
        for i in range(20):
            self.add(FEN_B, loss=0.2, my_san=f'm{i}')
        self.add(FEN_A, loss=2.0)
        result = card_filter.cleanup_cards(cfg=CFG)
        self.assertEqual(result['excluded'], 20)
        # 1패스 제외 후 확인 패스에서 0장이라 멈춘다
        self.assertEqual(result['passes'], 2)

    def test_small_removal_ratio_stops_after_one_pass(self):
        for i in range(100):
            self.add(FEN_B, loss=2.0, my_san=f'k{i}')
        self.add(FEN_A, loss=0.1)
        result = card_filter.cleanup_cards(cfg=CFG)
        self.assertEqual(result['excluded'], 1)
        # 제거 비율 1/101 < 3%라 더 돌지 않는다
        self.assertEqual(result['passes'], 1)

    def test_max_passes_cap(self):
        for i in range(20):
            self.add(FEN_B, loss=0.2, my_san=f'm{i}')
        result = card_filter.cleanup_cards(cfg=CFG, max_passes=1)
        self.assertEqual(result['passes'], 1)

    def test_restore_undoes_only_filtered(self):
        low = self.add(FEN_B, loss=0.2)
        keep = self.add(FEN_A, loss=2.0)
        # 원래부터 excluded였던 카드(사유 없음)는 되돌리지 않는다
        conn = db.connect()
        try:
            conn.execute("UPDATE mistakes SET excluded=1 WHERE id=?", (keep,))
            conn.commit()
        finally:
            conn.close()
        card_filter.cleanup_cards(cfg=CFG)
        self.assertEqual(self.row(low)['excluded'], 1)
        restored = card_filter.restore_filtered()
        self.assertEqual(restored, 1)
        self.assertEqual(self.row(low)['excluded'], 0)
        self.assertEqual(self.row(low)['filter_reason'], '')
        self.assertEqual(self.row(keep)['excluded'], 1)

    def test_cancelled_before_start_changes_nothing(self):
        low = self.add(FEN_B, loss=0.2)
        result = card_filter.cleanup_cards(cfg=CFG, is_cancelled=lambda: True)
        self.assertTrue(result['cancelled'])
        self.assertEqual(result['excluded'], 0)
        self.assertEqual(self.row(low)['excluded'], 0)


if __name__ == '__main__':
    unittest.main()
