"""복습 화면: 한 번에 한 가지만 묻는다.

자신감·이전 기보는 처음부터 펼쳐 두지 않고, 지금 할 일만 크게 보인다.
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
        self.assertIn('"1/2단계"', src)
        self.assertIn('"2/2단계"', src)
        self.assertNotIn("3/3단계", src)
        self.assertIn('self.lbl_prompt.setText("상대가 뭘 노릴까요?")', src)
        self.assertIn('self.lbl_prompt.setText("안전한 수를 두세요")', src)
        # 원인 고르기는 없다: 저장만 되고 어디에도 안 쓰이는데,
        # 며칠 뒤 카드에서는 왜 그랬는지 본인도 알 수 없다
        panel = src.split("class ReviewPanel", 1)[1]
        self.assertNotIn("self.cause", panel)
        self.assertNotIn("실전에서는 왜 틀렸을까요", src)
        # 자신감·이전 기보는 접힌 토글 뒤에 있다
        self.assertIn('QPushButton("자신감 기록")', src)
        self.assertIn('QPushButton("이전 기보")', src)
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

    def test_no_ai_slop_hierarchy_wording_spacing(self):
        src = read("ui/widgets.py")
        theme = read("ui/theme.py")
        board = read("ui/board.py")
        # 버튼 위계: 주 행동 primary, 힌트 보조, 나머지는 quiet
        self.assertIn('variant="quiet"', theme)
        self.assertIn('self.btn_reveal.setProperty("variant", "quiet")', src)
        self.assertIn('self.btn_give_up.setProperty("variant", "quiet")', src)
        self.assertIn('self.btn_retry.setProperty("variant", "ghost")', src)
        self.assertIn('self.btn_hint.setProperty("variant", "primary")', src)
        self.assertIn('self.btn_next.setProperty("variant", "primary")', src)
        # 가운데점·번역투 문구 제거
        for bad in ("모르겠어요 · 정답 보기", "안전 등급에 못 미쳐요",
                    "내 기물을 움직이세요", "후보 펼쳐보기",
                    "기물을 공짜로", "이제 안전한 수를 두세요",
                    "2단계/3 안전한 수 두기"):
            self.assertNotIn(bad, src)
        # 범례는 실제 표시만, 툴팁 중복 없음
        self.assertIn("def _legend_text(self)", board)
        self.assertNotIn("self.setToolTip(LEGEND)", board)
        # 빈 라벨이 간격을 만들지 않는다
        self.assertIn("self.lbl_feedback.setVisible(bool(text))", src)
        self.assertIn("side_layout.setSpacing(8)", src)

    def test_claude_layout_one_primary_text_links(self):
        src = read("ui/widgets.py")
        board = read("ui/board.py")
        # 제목은 창 제목에만, 본문에 h1 중복 없음
        self.assertNotIn('theme.label(title, role="h1")', src)
        # 메타 한 줄: 대국 정보 왼쪽, 단계 오른쪽
        self.assertIn("meta.addWidget(self.lbl_section)", src)
        self.assertIn("meta.addWidget(self.lbl_step)", src)
        # 보조 행동은 글자 링크 한 줄
        self.assertIn("links.addWidget(widget, index // 2, index % 2", src)
        self.assertIn('QPushButton("나중에 풀기")', src)
        # 다른 수 둬보기는 답한 뒤에만 보인다
        self.assertIn("self.btn_explore.setVisible(exposed)", src)
        self.assertIn("self.btn_explore.show()", src)
        # 위협을 고르면 콤보가 사라지고 판정만 남는다
        self.assertIn("self.threat.hide()", src)
        # 실제 대국 맥락: 상대가 방금 둔 수
        self.assertIn("상대는 방금 {last_san}를 뒀어요", src)
        self.assertIn("def _last_context_san", src)
        # 범례는 헷갈리는 표시만 (×, !, 마지막 수)
        self.assertNotIn("점선 지금 칸", board.split("def _legend_text")[1].split("def _draw_legend")[0])
        self.assertNotIn("점 갈 수 있는 칸", board.split("def _legend_text")[1].split("def _draw_legend")[0])

    def test_stage2_says_move_on_board_to_advance(self):
        src = read("ui/widgets.py")
        # 2단계는 버튼이 아니라 보드에서 두면 바로 피드백으로 넘어간다
        self.assertIn("보드에서 기물을 눌러 두세요. 못 찾으면 아래 버튼을 누르세요", src)
        # 수를 못 찾아도 정답으로 가는 버튼이 대놓고 있다
        self.assertIn('QPushButton("못 찾겠어요")', src)
        self.assertIn("self.btn_skip_move.clicked.connect(self._reveal)", src)
        self.assertIn("self.btn_skip_move.show()", src)
        # 자신감은 1·2단계에서 숨긴다 (골라도 안 넘어가는 막다른 길)
        self.assertIn("self.btn_confidence.setVisible(not exposed and not threat_gate)", src)
        self.assertIn("self.board.setFocus()", src)
        # 후보 밖 수는 위험으로 단정하지 않고 빠져나갈 길을 말한다
        self.assertIn('graded.get("grade") == "unknown"', src)
        self.assertIn("후보에 없는 수예요", src)
        self.assertIn("정답 보기를 눌러도 돼요", src)

    def test_transient_feedback_and_why_explanations(self):
        src = read("ui/widgets.py")
        board = read("ui/board.py")
        rules = read("core/rules_explain.py")
        # 1단계 정답 판정은 잠깐 보여준 뒤 넘긴다 (2단계 내내 유지 금지)
        self.assertIn("self._verdict_timer.start(3500)", src)
        self.assertIn("def _expire_threat_verdict", src)
        # 빨간 오답 화살표는 생긴 뒤 스스로 사라진다
        self.assertIn("self._wrong_timer.start(1600)", board)
        self.assertIn("def _clear_wrong", board)
        # 오답인 이유를 상대 응수로 설명한다
        self.assertIn("def _why_move_is_problem", src)
        self.assertIn("그대로 잡혀요", src)
        self.assertIn("바로 메이트할 수 있어요", src)
        # 규칙 설명도 왜 문제인지까지 말한다
        self.assertIn("상대가 다음 수에 킹을 잡을 수 있는 자리", rules)

    def test_time_control_shown_from_start(self):
        # 1분 대국인지 10분 대국인지 처음부터 보인다 (며칠 뒤 카드 맥락)
        src = read("ui/widgets.py")
        self.assertIn("def _time_control_label", src)
        self.assertIn('_time_control_label(item.get("time_control"))', src)
        namespace = {"re": __import__("re")}
        start = src.index("def _time_control_label")
        end = src.index("class FlowLayout")
        exec(src[start:end], namespace)
        label = namespace["_time_control_label"]
        self.assertEqual(label("60"), "1분")
        self.assertEqual(label("180+2"), "3분+2초")
        self.assertEqual(label("600"), "10분")
        self.assertEqual(label("30"), "30초")
        self.assertEqual(label("1/86400"), "1일")
        self.assertEqual(label(""), "")
        self.assertEqual(label("-"), "")

    def test_plain_option_labels(self):
        src = read("core/learning.py")
        self.assertIn('("", "골라주세요")', src)
        self.assertIn('("missed", "못 봤어요")', src)
        self.assertNotIn("1단계 · 상대 위협을 먼저 고르세요", src)
        self.assertNotIn("3단계 · 실전에서 왜 틀렸나요?", src)



class ReviewMarkerAndFitTest(unittest.TestCase):
    def test_no_x_marker_on_pieces(self):
        src = read("ui/widgets.py")
        board = read("ui/board.py")
        self.assertNotIn('self._draw_badge(p, sq, "×"', board)
        self.assertNotIn("빨간 ×", board)
        self.assertNotIn("lbl_marker_help", src)

    def test_side_panel_fits_without_horizontal_truncation(self):
        src = read("ui/widgets.py")
        self.assertIn("links = QGridLayout()", src)
        self.assertIn("scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)", src)
        self.assertIn("_fit_dialog(self, 980, 640)", src)


if __name__ == "__main__":
    unittest.main()
