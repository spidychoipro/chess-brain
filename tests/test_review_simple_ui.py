"""복습 화면: 한 번에 한 가지만 묻는다.

원인·자신감·이전 기보는 처음부터 펼쳐 두지 않고, 지금 할 일만 크게 보인다.
PySide6 없이 소스로 단언한다(실기기 확인은 PR 본문에 명시).
"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


class ReviewSimpleUiTest(unittest.TestCase):
    def test_one_question_at_a_time(self):
        src = read("ui/widgets.py")
        # 단계 표시와 짧은 질문
        self.assertIn("1단계 / 3 · 상대가 노리는 것 고르기", src)
        self.assertIn("2단계 / 3 · 안전한 수 두기", src)
        self.assertIn("3단계 / 3 · 왜 틀렸는지 고르기", src)
        self.assertIn('self.lbl_prompt.setText("상대가 뭘 노릴까요?")', src)
        self.assertIn('self.lbl_prompt.setText("이제 안전한 수를 두세요")', src)
        # 원인은 답한 뒤에만 보인다
        self.assertIn("self.cause.setVisible(False)", src)
        # 자신감·이전 기보는 접힌 토글 뒤에 있다
        self.assertIn('QPushButton("자신감 기록 (선택)")', src)
        self.assertIn('QPushButton("이전 기보 보기")', src)
        self.assertIn("self.lbl_context.hide()", src)
        # 긴 안내문 제거
        self.assertNotIn("최선수가 아니어도 안전하면 통과해요", src)
        self.assertNotIn("포기하고 실패로 기록", src)

    def test_threat_answer_feedback_immediate(self):
        src = read("ui/widgets.py")
        # 위협을 고른 즉시 정답 여부와 실제 위협을 보여준다
        self.assertIn("learning.detect_threat(item[\"fen\"]", src)
        self.assertIn("✓ 맞아요!", src)
        self.assertIn("✗ 아쉬워요. 실제 위협은", src)
        self.assertIn("고르면 맞았는지 바로 알려드려요", src)
        # 정답을 본 뒤 답을 바꾸지 못하게 잠근다
        self.assertIn("self.threat.setEnabled(False)", src)

    def test_plain_option_labels(self):
        src = read("core/learning.py")
        self.assertIn('("", "골라주세요")', src)
        self.assertIn('("missed", "못 봤어요")', src)
        self.assertNotIn("1단계 · 상대 위협을 먼저 고르세요", src)
        self.assertNotIn("3단계 · 실전에서 왜 틀렸나요?", src)


if __name__ == "__main__":
    unittest.main()
