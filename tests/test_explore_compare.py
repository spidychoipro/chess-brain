"""탐색 비교(원래 수/최선수/대안 수) 순수 로직 테스트."""
import unittest

import chess

from core.explore_compare import compare_moves


class FakeEngine:
    """결정적 후보를 돌려주는 가짜 엔진.

    mapping: fen -> list of (uci, pawns_white)
    replies: fen_after_move -> (reply_uci, pawns_white_after_reply)  (optional)
    """

    def __init__(self, mapping, replies=None):
        self.mapping = mapping
        self.replies = replies or {}

    def best_move(self, board):
        fen = board.fen()
        if fen in self.replies:
            uci, pawns_white = self.replies[fen]
        elif fen in self.mapping:
            uci, pawns_white = self.mapping[fen][0]
        else:
            # fallback: first legal move
            move = list(board.legal_moves)[0]
            return {"best": move, "best_san": board.san(move), "pawns_white": 0.0,
                    "info": {"pv": [move], "score": None}}
        move = chess.Move.from_uci(uci)
        return {"best": move, "best_san": board.san(move), "pawns_white": pawns_white,
                "info": {"pv": [move], "score": None}}

    def candidates(self, board):
        fen = board.fen()
        out = []
        for uci, pawns_white in self.mapping.get(fen, []):
            move = chess.Move.from_uci(uci)
            out.append({"best_san": board.san(move), "pawns_white": pawns_white,
                        "info": {"pv": [move], "score": None}})
        return out


class CompareMovesTests(unittest.TestCase):
    def test_compare_original_best_and_alternative(self):
        # 포크/캡처 국면: 흑 퀸이 d5, 백 나이트(f4)와 비숍(c4) 둘 다 잡을 수 있음.
        # Nxd5는 기사가 중앙화+재료 이득 유지, Bxd5도 이득이지만 이후 흑이 되잡을 수 있는
        # 라인을 replies로 만들어 점수 차이를 준다.
        fen = '4k3/8/8/3q4/2B2N2/8/8/4K3 w - - 0 1'
        board = chess.Board(fen)
        nxd5 = 'f4d5'
        bxd5 = 'c4d5'
        after_n = board.copy(); after_n.push_uci(nxd5)
        after_b = board.copy(); after_b.push_uci(bxd5)
        mapping = {
            fen: [(nxd5, 0.2), (bxd5, 0.2)],  # engine prefers Nxd5
        }
        # replies after each move (black to move), score is pawns_white after reply
        replies = {
            after_n.fen(): ('e8f8', 5.0),   # after ...Kf8 white still up a queen
            after_b.fen(): ('e8f8', 5.0),
        }
        # to differentiate: make Bxd5 slightly worse by giving black a better reply score for black
        # (pawns_white lower = worse for white). For Nxd5 keep +5, for Bxd5 make +4.5
        replies[after_b.fen()] = ('e8f8', 4.5)
        eng = FakeEngine(mapping, replies)
        res = compare_moves(eng, fen, original_uci=bxd5, alternative_ucis=[nxd5])

        self.assertEqual(res['best']['uci'], nxd5)
        self.assertEqual(res['original']['uci'], bxd5)
        self.assertEqual(res['alternatives'][0]['uci'], nxd5)
        # both show reply
        self.assertEqual(res['original']['reply_san'], 'Kf8')
        self.assertEqual(res['best']['reply_san'], 'Kf8')
        # material delta: both capture queen (+9) minus own piece (3) = +6
        self.assertEqual(res['best']['material_delta'], 6)
        self.assertEqual(res['original']['material_delta'], 6)
        # eval: Nxd5 better than Bxd5 in this setup
        self.assertGreater(res['alternatives'][0]['eval'], res['original']['eval'])

    def test_illegal_alternative_is_ignored(self):
        fen = chess.STARTING_FEN
        board = chess.Board(fen)
        after_e4 = board.copy(); after_e4.push_uci('e2e4')
        after_e5 = after_e4.copy(); after_e5.push_uci('e7e5')
        mapping = {fen: [('e2e4', 0.2)]}
        replies = {after_e4.fen(): ('e7e5', 0.1), after_e5.fen(): ('g1f3', 0.2)}
        eng = FakeEngine(mapping, replies)
        res = compare_moves(eng, fen, alternative_ucis=['e2e5'])
        self.assertEqual(res['alternatives'], [])


if __name__ == '__main__':
    unittest.main()
