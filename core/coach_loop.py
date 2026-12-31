"""가장 작은 코치 루프: 진단 한 문장 → 오늘 훈련 하나 → 실전 재검증.

개발자 본인이 앱을 안 쓰는 문제(2026-12-31)에서 출발한다. 홈 첫 화면이
통계 카드와 버튼 목록이면 "그래서 뭘 해야 하지"에서 멈춘다. 학원 선생님처럼
(1) 못 하는 부분을 한 문장으로 진단하고, (2) 오늘 할 훈련 하나만 주고,
(3) 최근 실전에서 같은 실수가 줄었는지 다시 재는 것만 첫 화면에 둔다.

판정은 순수 함수로 분리해 DB·Qt 없이 테스트한다. 데이터가 부족하면
약점을 지어내지 않고 모른다고 말한다.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

# 진단이라고 말하려면 최소 이만큼의 실수가 있어야 한다.
MIN_MISTAKES_FOR_DIAGNOSIS = 5
# 재검증에서 방향을 말하려면 기간마다 이만큼 측정돼야 한다 (#187 기준과 동일).
MIN_MEASURED_FOR_TREND = 10

# 테마 → 실전 재검증에 쓸 기회 패턴 (curriculum.OPPORTUNITY_TO_THEME 역방향).
THEME_TO_PATTERN = {
    "hanging": "hanging_piece",
    "fork": "fork",
    "missed_capture": "capture",
    "back_rank": "back_rank",
    "missed_mate": "mate_in_one",
    "pin": "pin",
}

# 초보도 이해할 수 있게 테마를 쉬운 말로 풀어준다.
PLAIN_MEANINGS = {
    "hanging": "(내 기물이 공짜로 잡히는 실수)",
    "allowed_mate": "(상대 메이트를 막지 못한 실수)",
    "missed_mate": "(메이트 기회를 놓친 실수)",
    "back_rank": "(킹 뒷줄이 뚫린 실수)",
    "fork": "(두 기물을 동시에 공격당한 실수)",
    "pin": "(묶인 기물을 움직인 실수)",
    "missed_capture": "(잡을 수 있는 기물을 놓친 실수)",
    "endgame": "(말이 적어진 뒤 판단 실수)",
    "opening": "(초반 전개 판단 실수)",
    "positional": "(자리 잡기 판단 실수)",
    "tactic": "(체크·캡처·위협을 놓친 실수)",
}

# 오늘 훈련 이름. 체크리스트는 coach.CHECKLISTS를 그대로 쓴다.
TRAINING_NAMES = {
    "hanging": "위협 확인 훈련",
    "allowed_mate": "메이트 위협 막기 훈련",
    "missed_mate": "메이트 찾기 훈련",
    "back_rank": "백 랭크 지키기 훈련",
    "fork": "포크 확인 훈련",
    "pin": "핀 확인 훈련",
    "missed_capture": "잡을 수 찾기 훈련",
    "endgame": "엔드게임 훈련",
    "opening": "오프닝 판단 훈련",
    "positional": "위치 판단 훈련",
    "tactic": "체크·캡처·위협 훈련",
}


def diagnose(theme_rows: List[Dict[str, Any]], *, games_total: int = 0,
             games_pending: int = 0) -> Dict[str, Any]:
    """테마별 실수 집계에서 진단 한 문장을 만든다.

    theme_rows: curriculum.theme_stats() 형식 (theme/label/total).
    가장 많은 테마가 진단이다. 실수가 적으면 진단하지 않는다.
    """
    rows = [r for r in (theme_rows or []) if int(r.get("total") or 0) > 0]
    total = sum(int(r["total"]) for r in rows)
    if not rows or total < MIN_MISTAKES_FOR_DIAGNOSIS:
        if games_total <= 0 and total == 0:
            sentence = "아직 가져온 대국이 없어서 진단할 수 없어요."
        elif games_pending > 0:
            sentence = (f"아직 분석하지 않은 대국이 {games_pending}판 있어요. "
                        "분석하면 가장 많이 반복되는 약점을 진단해드려요.")
        else:
            sentence = (f"분석된 실수가 {total}개뿐이라 아직 약점을 진단하기엔 "
                        "데이터가 부족해요. 대국을 더 두면 진단이 정확해져요.")
        return {"theme": None, "label": "", "count": 0, "total": total,
                "share": None, "sentence": sentence, "enough": False}
    top = max(rows, key=lambda r: int(r["total"]))
    count = int(top["total"])
    share = count / total
    label = top.get("label") or top.get("theme") or "전술"
    plain = PLAIN_MEANINGS.get(top.get("theme") or "", "")
    sentence = (f"가장 많이 반복되는 약점은 '{label}'{plain}이에요. "
                f"실수 {total}개 중 {count}개({share:.0%})가 이 유형이에요.")
    return {"theme": top.get("theme"), "label": label, "count": count,
            "total": total, "share": share, "sentence": sentence,
            "enough": True}


def training_title(theme: Optional[str], count: int, minutes: float) -> str:
    """오늘 할 훈련 하나를 한 줄로 말한다."""
    name = TRAINING_NAMES.get(theme or "", "오늘 복습")
    return f"오늘은 {name} {count}문제, 약 {minutes:g}분이면 돼요."


def reverification(pattern_metrics: Optional[Dict[str, Any]],
                   theme: Optional[str]) -> Dict[str, Any]:
    """최근 4주 vs 직전 4주, 같은 유형 큰 손실 비율 변화.

    pattern_metrics: coach.pattern_period_metrics() 형식.
    표본이 부족하면 방향을 말하지 않고 모른다고 한다.
    """
    unknown = {"known": False, "direction": "모름",
               "line": "실전 재검증: 아직 데이터가 부족해서 나아졌는지 모릅니다. "
                       "대국을 더 두면 여기서 확인해드려요."}
    if not theme or not pattern_metrics:
        return unknown
    pattern_key = THEME_TO_PATTERN.get(theme)
    if not pattern_key:
        return {"known": False, "direction": "모름",
                "line": "실전 재검증: 이 유형은 실전 기회로 다시 재는 방법이 "
                        "아직 없어서 나아졌는지 모릅니다."}
    card = next((p for p in pattern_metrics.get("patterns", [])
                 if p.get("pattern") == pattern_key), None)
    if not card:
        return unknown
    recent, prior = card.get("recent") or {}, card.get("prior") or {}
    r_n = int(recent.get("measured") or 0)
    p_n = int(prior.get("measured") or 0)
    if r_n < MIN_MEASURED_FOR_TREND or p_n < MIN_MEASURED_FOR_TREND:
        return {"known": False, "direction": "모름",
                "line": (f"실전 재검증: 최근 기회 {r_n}회, 직전 {p_n}회 측정돼서 "
                         "아직 나아졌는지 판단하기엔 부족해요.")}
    r_rate = recent.get("error_rate")
    p_rate = prior.get("error_rate")
    if r_rate is None or p_rate is None:
        return unknown
    delta = r_rate - p_rate
    direction = "줄어드는 중" if delta < -0.03 else \
        "늘어나는 중" if delta > 0.03 else "비슷함"
    line = (f"실전 재검증: 같은 유형 큰 손실이 직전 {p_rate:.0%} → "
            f"최근 {r_rate:.0%}로 {direction}이에요 "
            f"(측정 최근 {r_n}회, 직전 {p_n}회).")
    return {"known": True, "direction": direction, "delta": delta,
            "recent_rate": r_rate, "prior_rate": p_rate, "line": line}
