"""복습 소거법 방지: 기회는 두 번, 같은 수 반복은 무효.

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
    def test_rule_shown_before_first_move_and_exhaustion_ends_card(self):
        src = (ROOT / "ui" / "widgets.py").read_text(encoding="utf-8")
        self.assertIn("기회는 두 번이에요", src)
        self.assertIn("기회가 한 번 남았어요", src)
        self.assertIn("이미 둔 수예요", src)
        self.assertIn("이건 기회로 세지 않을게요", src)
        # 두 번 틀려도 정답을 바로 알려주지 않는다. 실패로 기록하고
        # 숨긴 채 곧 다시 만나게 하며, 후보·탐색·재생으로도 새지 않는다.
        self.assertIn("self._finalize_exhausted(item, why)", src)
        self.assertNotIn("_finalize_reveal(item, exhausted=True)", src)
        self.assertNotIn("기회를 다 썼어요. 배울 수는", src)
        self.assertIn("정답은 공개하지 않았습니다. 다음에 다시 만나요", src)
        self.assertIn("hide_answer=True", src)
        # 정답 공개는 정답 보기를 직접 눌렀을 때만
        self.assertIn("revealed=True", src)
        # 정답을 본 뒤 연습은 기회를 세지 않는다
        self.assertIn("연습 중이에요. 배울 수를 다시 두어보세요", src)


if __name__ == "__main__":
    unittest.main()
