"""앱 내장 봇 동기화 테스트 (#227). 라이브 네트워크 없음."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
import urllib.error

import chess

from core import bot_sync

CFG = {'chesscom': {'username': 'Me', 'auto_fetch': True}}


def encode_tcn(uci_moves, fen=None):
    board = chess.Board(fen) if fen else chess.Board()
    out = []
    for uci in uci_moves:
        move = chess.Move.from_uci(uci)
        out.append(bot_sync.TCN_ALPHABET[move.from_square])
        if move.promotion:
            promo = 'qnrb'.index(chess.piece_symbol(move.promotion))
            delta = chess.square_file(move.to_square) - chess.square_file(move.from_square)
            out.append(bot_sync.TCN_ALPHABET[64 + promo * 3 + delta + 1])
        else:
            out.append(bot_sync.TCN_ALPHABET[move.to_square])
        board.push(move)
    return ''.join(out)


def payload(uci_moves, fen=None, result='1-0'):
    headers = {'Event': 'vs Computer', 'Site': 'Chess.com', 'Date': '2026.12.19',
               'White': 'Me', 'Black': 'Botty', 'Result': result}
    if fen:
        headers.update({'SetUp': '1', 'FEN': fen})
    return {'game': {'isVsComputer': True, 'isVsCoach': False,
                     'moveList': encode_tcn(uci_moves, fen),
                     'plyCount': len(uci_moves), 'pgnHeaders': headers},
            'players': []}


class FakeClient:
    def __init__(self, pages, games, blocked=False):
        self.pages, self.games, self.blocked = pages, games, blocked
        self.callback_ids, self.page_calls = [], []
        self.last_payload = None

    def request(self, method, url, payload=None, stage=''):
        return b'<div data-user-uuid="uuid-1"></div>'

    def post_json(self, url, payload, stage=''):
        self.last_payload = payload
        if self.blocked:
            raise bot_sync.BotSyncBlocked('봇 대국 조회 HTTP 403', status=403)
        page = payload['criteria']['page']
        self.page_calls.append(page)
        assert payload['criteria']['isVsComputer'] is True
        assert payload['criteria']['isVsCoach'] is False
        return {'hydratedGames': [{'game': {'legacyId': gid}}
                                  for gid in self.pages.get(page, [])]}

    def get_json(self, url, stage=''):
        gid = url.rsplit('/', 1)[-1]
        self.callback_ids.append(gid)
        return self.games[gid]


class TcnTests(unittest.TestCase):
    def test_castling_and_en_passant(self):
        moves = ['e2e4', 'e7e5', 'g1f3', 'b8c6', 'f1c4', 'f8c5',
                 'e1g1', 'g8f6', 'd2d4', 'e5d4', 'c2c3', 'd4c3']
        decoded = bot_sync.decode_tcn(encode_tcn(moves))
        self.assertEqual([m.uci() for m in decoded], moves)
        pgn = bot_sync.callback_to_pgn(payload(moves), '123')
        self.assertIn('O-O', pgn)
        ep = ['e2e4', 'a7a6', 'e4e5', 'd7d5', 'e5d6']
        self.assertEqual(
            [m.uci() for m in bot_sync.decode_tcn(encode_tcn(ep))], ep)
        self.assertIn('[Link "https://www.chess.com/game/computer/123"]', pgn)

    def test_all_promotions_and_capture_promotion(self):
        fen = '1r2k3/P7/8/8/8/8/8/4K3 w - - 0 1'
        for piece in 'qrbn':
            moves = [f'a7b8{piece}']
            decoded = bot_sync.decode_tcn(encode_tcn(moves, fen), fen)
            self.assertEqual(decoded[0].uci(), moves[0])
        pgn = bot_sync.callback_to_pgn(payload(['a7b8n'], fen), '9')
        self.assertIn('axb8=N', pgn)
        self.assertIn('[FEN "', pgn)

    def test_fen_start_black_to_move_numbering(self):
        fen = '4k3/8/8/8/8/8/8/4K3 b - - 0 7'
        pgn = bot_sync.callback_to_pgn(payload(['e8e7', 'e1e2'], fen), '9')
        self.assertIn('7... Ke7 8. Ke2', pgn)

    def test_illegal_and_ply_mismatch_fail(self):
        with self.assertRaises(ValueError):
            bot_sync.decode_tcn(encode_tcn(['e2e5']))
        bad = payload(['e2e4'])
        bad['game']['plyCount'] = 2
        with self.assertRaises(ValueError):
            bot_sync.callback_to_pgn(bad, '1')
        with self.assertRaises(ValueError):
            bot_sync.decode_tcn('e')


class SyncTests(unittest.TestCase):
    def _ingest(self, seen):
        def ingest(pgn, gid):
            seen.append((gid, pgn))
            return {'new_games': 1, 'errors': 0}
        return ingest

    def test_only_new_ids_get_callback_and_recent_stops_at_known_page(self):
        games = {gid: payload(['e2e4', 'e7e5']) for gid in ('3', '4')}
        client = FakeClient({1: ['3', '2'], 2: ['4', '1'], 3: ['2', '1']}, games)
        seen = []
        result = bot_sync.sync_bot_games(
            CFG, {'2', '1'}, self._ingest(seen), client=client, page_size=2)
        self.assertEqual(client.callback_ids, ['3', '4'])
        self.assertEqual(result['new_games'], 2)
        self.assertTrue(result['complete'])
        # 재실행: 전부 아는 ID면 callback 없음.
        client2 = FakeClient({1: ['3', '2']}, games)
        bot_sync.sync_bot_games(CFG, {'3', '2'}, self._ingest([]),
                                client=client2, page_size=2)
        self.assertEqual(client2.callback_ids, [])

    def test_full_pagination_checkpoint_resume(self):
        games = {gid: payload(['e2e4']) for gid in ('5', '4', '3')}
        state = {}
        def update(section, **fields):
            state.update(fields)
        client = FakeClient({2: ['3']}, games)
        result = bot_sync.sync_bot_games(
            CFG, {'5', '4'}, self._ingest([]), full=True, client=client,
            page_size=2, load_state=lambda: {
                'username': 'Me', 'status': 'partial', 'next_page': 2},
            update_state=update)
        self.assertEqual(client.page_calls, [2])
        self.assertTrue(result['complete'])
        self.assertEqual(state['status'], 'complete')
        self.assertEqual(state['next_page'], 1)

    def test_blocked_stops_for_cooldown(self):
        client = FakeClient({}, {}, blocked=True)
        result = bot_sync.sync_bot_games(
            CFG, set(), self._ingest([]), client=client)
        self.assertTrue(result['bot_cooldown'])
        self.assertIn('403', result['error'])

    def test_one_bad_game_does_not_stop_others(self):
        bad = payload(['e2e4']); bad['game']['plyCount'] = 9
        games = {'2': bad, '1': payload(['d2d4'])}
        client = FakeClient({1: ['2', '1']}, games)
        seen = []
        result = bot_sync.sync_bot_games(
            CFG, set(), self._ingest(seen), client=client, page_size=2)
        self.assertEqual([gid for gid, _ in seen], ['1'])
        self.assertEqual(result['errors'], 1)



class Http401Tests(unittest.TestCase):
    def _client_raising(self, code, captured):
        def opener(req, timeout=20):
            captured.update(req.headers)
            raise urllib.error.HTTPError(req.full_url, code, 'x', {}, None)
        return bot_sync.HttpClient(opener=opener, sleep=lambda *_: None)

    def test_401_is_blocked_with_stage_and_honest_ua(self):
        for stage in ('프로필 조회', '봇 목록 조회', '봇 대국 정보 조회'):
            headers = {}
            client = self._client_raising(401, headers)
            with self.assertRaises(bot_sync.BotSyncBlocked) as ctx:
                client.request('GET', 'https://www.chess.com/x', stage=stage)
            self.assertEqual(ctx.exception.status, 401)
            self.assertIn(stage, str(ctx.exception))
            self.assertIn('401', str(ctx.exception))
            self.assertTrue(headers['User-agent'].startswith('Mozilla/5.0 (compatible; chess-brain;'))

    def test_criteria_has_no_username_field(self):
        client = FakeClient({1: ['1']}, {'1': payload(['e2e4'])})
        bot_sync.sync_bot_games(CFG, set(), lambda pgn, gid: {'new_games': 1}, client=client)
        self.assertNotIn('username', client.last_payload['criteria'])
        self.assertEqual(set(client.last_payload['criteria']),
                         {'playerId', 'isVsComputer', 'isVsCoach', 'page', 'pageSize'})


if __name__ == '__main__':
    unittest.main()
