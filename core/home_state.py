"""오늘 화면 상태 판정 (#289 UX-09).

Qt·DB 없이 판정만 분리해 두면 체크리스트 유지 조건과 세션 없을 때의
대안 CTA를 단위 테스트로 고정할 수 있다.
"""
from __future__ import annotations


def setup_checklist(*, games_total: int, games_analyzed: int,
                    games_pending: int, stockfish_configured: bool,
                    dismissed: bool = False) -> dict:
    """첫 실행 체크리스트의 단계 완료 여부와 표시 여부.

    예전에는 대국 1판만 가져와도 카드가 사라져 분석·세션 안내를 잃었다.
    이제 가져온 대국의 분석이 끝날 때까지(미분석 0판) 유지한다. 분석이
    선택 사항인 사용자는 안내를 숨길 수 있다(dismissed).
    """
    total = max(0, int(games_total or 0))
    analyzed = max(0, int(games_analyzed or 0))
    pending = max(0, int(games_pending or 0))
    analysis_complete = total > 0 and analyzed > 0 and pending == 0
    return {
        "visible": not dismissed and not analysis_complete,
        "analysis_complete": analysis_complete,
        "steps": {
            "pgn": total > 0,
            # 분석이 한 번이라도 됐으면 설정 경로는 이미 통한 것이다.
            "stockfish": bool(stockfish_configured) or analyzed > 0,
            "analysis": analysis_complete,
        },
    }


def primary_action(*, session_count: int, games_total: int,
                   games_pending: int) -> tuple[str, str]:
    """오늘 화면 주 버튼의 행동과 문구.

    세션이 없을 때 비활성 버튼만 남기지 않고, 지금 할 수 있는 다음
    행동(가져오기/분석)을 같은 자리에서 제안한다.
    """
    if session_count > 0:
        return "session", "오늘 복습 시작"
    if games_total <= 0:
        return "import", "대국 가져오기"
    if games_pending > 0:
        return "analyze", "전체 분석 시작"
    return "import", "새 대국 가져오기"
