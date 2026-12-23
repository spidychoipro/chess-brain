"""복습 소거법 방지: 기회는 두 번 + 힌트 뒤 한 번, 같은 수 반복은 무효.

무제한 재시도면 생각 없이 모든 경우를 눌러 지워 나가는 게임이
되고, 1트만 주면 못 찾은 순간 학습이 끊긴다. 첫 수와, 왜
틀렸는지 들은 뒤의 한 번까지만 채점한다.
"""
import unittest
from pathlib import Path

from core import learning

ROOT = Path(__file__).resolve().parent.parent


def register(state, san, grade="unsafe"):
    outcome = learning.register_wrong_attempt(
        tried=state["tried"], counted=state["counted"],
        free_unknown_used=state["free_unknown_used"], san=san, grade=grade)
    state.update(tried=outcome["tried"], counted=outcome["counted"],
                 free_unknown_used=outcome["free_unknown_used"])
    return outcome


def fresh():
    return {"tried": [], "counted": 0, "free_unknown_used": False}


class WrongAttemptLimitTest(unittest.TestCase):
    def test_two_counted_wrongs_exhaust(self):
        state = fresh()
        first = register(state, "Qh5")
        self.assertEqual(first["remaining"], 1)
        self.assertFalse(first["exhausted"])
        second = register(state, "Nf3")
        self.assertEqual(second["remaining"], 0)
        self.assertTrue(second["exhausted"])

    def test_duplicate_move_is_free(self):
        state = fresh()
        register(state, "Qh5")
        dup = register(state, "Qh5")
        self.assertTrue(dup["duplicate"])
        self.assertEqual(dup["counted"], 1)
        self.assertFalse(dup["exhausted"])

    def test_first_unknown_is_free_but_probing_is_capped(self):
        # 후보 밖 첫 수는 미측정이라 봐주되, 계속 눌러보는
        # 소거법도 세 번째에서 끊긴다.
        state = fresh()
        free = register(state, "a3", grade="unknown")
        self.assertTrue(free["free_unknown"])
        self.assertEqual(free["counted"], 0)
        register(state, "h3", grade="unknown")
        third = register(state, "b3", grade="unknown")
        self.assertTrue(third["exhausted"])


class ReviewAttemptLimitUiTest(unittest.TestCase):
    def test_rule_shown_before_first_move_and_hint_round_before_reveal(self):
        src = (ROOT / "ui" / "widgets.py").read_text(encoding="utf-8")
        self.assertIn("기회는 두 번, 그다음엔 힌트 보고 한 번 더예요", src)
        self.assertIn("기회가 한 번 남았어요", src)
        self.assertIn("이미 둔 수예요", src)
        self.assertIn("이건 기회로 세지 않을게요", src)
        # 두 번 틀리면 바로 답을 주지 않고 힌트(출발 기물) 뒤
        # 마지막 한 번을 더 준다. 도착 칸은 그때까지 숨긴다.
        self.assertIn("self._enter_hint_round(item, why)", src)
        self.assertIn("두 번 틀렸어요. 힌트 보고 마지막 한 번 더 해보세요", src)
        self.assertIn("그래도 못 찾으면 그때 정답을 공개할게요", src)
        # 힌트 뒤에도 틀리면 그때는 공개한다. 모른 채 반복하면
        # 뭘 배워야 할지 알 수 없어 발전이 없다.
        self.assertIn("self._finalize_reveal(item, why=why, after_hint=True)", src)
        self.assertIn("힌트 뒤에도 못 찾아서 정답을 공개해요", src)
        self.assertNotIn("_finalize_exhausted", src)
        # 나중에 풀기(포기)는 여전히 숨긴 채 다음으로 넘긴다.
        self.assertIn("정답은 공개하지 않았습니다. 다음에 다시 만나요", src)
        self.assertIn("hide_answer=True", src)
        self.assertIn("revealed=True", src)
        # 정답을 본 뒤 연습은 기회를 세지 않는다
        self.assertIn("연습 중이에요. 배울 수를 다시 두어보세요", src)

    def test_move_path_shown_on_card(self):
        # SAN만으로는 어디서 어디로 갔는지 모른다. 배울 수·실전 수·
        # 상대 응수·재생 수순에 출발→도착 칸을 붙인다.
        src = (ROOT / "ui" / "widgets.py").read_text(encoding="utf-8")
        self.assertIn("def _move_path(fen: str, san: str) -> str:", src)
        self.assertIn('f"{uci[:2]}→{uci[2:4]}"', src)
        self.assertIn("배울 수: {_san_with_path(item['fen'], learn_san)}", src)
        self.assertIn("실전에서는 {_san_with_path(item['fen'], my_san)}를 뒀어요", src)
        self.assertIn("상대 응수는 {_san_with_path(after_my.fen(), reply)}였어요", src)
        self.assertIn("chess.square_name(move.from_square)}→{chess.square_name(move.to_square)", src)


if __name__ == "__main__":
    unittest.main()
