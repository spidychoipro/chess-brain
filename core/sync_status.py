"""대국 확보 completeness 표시 (#227).

동기화 성공/실패 한 줄만으로는 전체 대국이 확보됐는지 알 수 없다.
이 모듈은 DB에 실제로 있는 분류 건수와 마지막으로 확인한 목록 수를
합쳐, 모르는 값은 모른다고 표시하는 스냅샷을 만든다.
"""
from __future__ import annotations

from typing import Any, Dict, Optional


def _int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _section(state: Dict[str, Any], name: str) -> Dict[str, Any]:
    value = state.get(name)
    return value if isinstance(value, dict) else {}


def build_snapshot(
    counts: Dict[str, Any],
    state: Optional[Dict[str, Any]] = None,
    result: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """확보 건수/예상 건수/완료 여부를 표시용으로 합친다.

    expected_*는 전체 목록을 실제로 확인했을 때만 채운다. 봇 목록이
    HTTP 401로 막혀 listed=0이면 예상 봇 수를 지어내지 않고 None으로
    남겨 UI가 "확인 못 함"이라고 말하게 한다.
    """
    state = state or {}
    result = result or {}
    previous = _section(state, "completeness")
    full = _section(state, "full")
    bot = _section(state, "bot")
    bot_sync = _section(state, "bot_sync")
    reconcile = _section(state, "reconcile")
    history = _section(state, "history_download")
    # 봇 탭 확인 상태는 이번 결과 > 다운로드 상태 파일 > 이전 스냅샷 순.
    # 옛 완료 기록에는 이 값이 없어 "not_run"으로 남는다. 그 상태로
    # 봇 0·모름이 있으면 완료로 단정하면 안 된다 (2026-12-21 실기기).
    bot_tab_status = str(
        result.get("bot_tab_status")
        or history.get("bot_tab_status")
        or previous.get("bot_tab_status")
        or "not_run")
    bot_tab_games = _int(
        result.get("bot_tab_games")
        if result.get("bot_tab_games") is not None
        else history.get("bot_tab_games")
        if history.get("bot_tab_games") is not None
        else previous.get("bot_tab_games"))
    bot_tab_error = str(
        result.get("bot_tab_error")
        or history.get("bot_tab_error")
        or previous.get("bot_tab_error")
        or "")

    total = _int(counts.get("total"))
    human = _int(counts.get("human"))
    bot_count = _int(counts.get("bot"))
    coach_count = _int(counts.get("coach"))
    unknown = _int(counts.get("unknown"))

    def expected(result_key: str, previous_key: str) -> Optional[int]:
        if result.get(previous_key) is not None:
            return _int(result.get(previous_key))
        # listed는 최근 구간만 본 값일 수 있어 전체 예상으로 쓰지 않는다.
        # 호출자가 전체 목록 확인을 증명할 때 expected_*를 명시한다.
        old = previous.get(previous_key)
        return _int(old) if old is not None else None

    expected_human = expected("human_listed", "expected_human")
    expected_bot = expected("bot_listed", "expected_bot")
    # 예상값을 확보값으로 끌어올리면 불일치가 숨는다. 목록/화면에서
    # 독립적으로 확인한 값만 그대로 보여준다 (#243).
    expected_total = None
    if result.get("expected_total") is not None:
        expected_total = _int(result.get("expected_total"))
    elif previous.get("expected_total") is not None:
        expected_total = _int(previous.get("expected_total"))
    elif expected_human is not None and expected_bot is not None:
        expected_total = expected_human + expected_bot

    last_complete_at = (
        result.get("last_complete_at")
        or full.get("completed_at")
        or previous.get("last_complete_at")
        or ""
    )
    incomplete_reason = ""
    warnings = result.get("warnings") or []
    if result.get("history_download") and not result.get("complete", True):
        incomplete_reason = str(result.get("error") or
                                "공식 전체 다운로드가 끝나지 않았습니다.")
    elif warnings:
        incomplete_reason = str(warnings[0])
    elif result.get("bot_cooldown"):
        incomplete_reason = str(bot.get("error") or bot_sync.get("error") or
                                "봇 목록 조회가 막혀 봇 대국을 확인하지 못했습니다.")
    elif full.get("status") in ("partial", "failed", "cancelled", "running"):
        incomplete_reason = str(full.get("error") or "전체 확인이 끝나지 않았습니다.")
    elif bot.get("status") == "cooldown":
        incomplete_reason = str(bot.get("error") or "봇 목록 조회가 막혔습니다.")
    elif bot_sync.get("status") in ("partial", "failed", "cancelled", "running"):
        incomplete_reason = str(bot_sync.get("error") or "봇 대국 확인이 끝나지 않았습니다.")
    elif reconcile.get("status") in ("partial", "failed", "cancelled", "running"):
        incomplete_reason = str(reconcile.get("error") or "사람 대국 확인이 끝나지 않았습니다.")

    # 이번 실행이 전체 완료를 증명했거나, 미완료 이유 없이 마지막 전체
    # 완료 기록이 있을 때만 완료로 표시한다. 최근 구간만 본 실행은
    # full_complete=False여도 그 자체로 미완료라고 단정하지 않는다.
    complete = bool(result.get("full_complete")) or (
        bool(last_complete_at) and not incomplete_reason
        and not result.get("bot_cooldown"))
    if result.get("full_complete"):
        incomplete_reason = ""
    # 공식 다운로드 완료 기록과 확보/분류가 정확히 맞으면 완료다.
    # 옛 full 부분 기록만으로 "확보 450/450인데 미완료"로 남기지 않는다.
    tab_counts = history.get("tab_counts")
    if (history.get("status") == "complete"
            and bot_tab_status == "complete"
            and isinstance(tab_counts, dict)
            and expected_total is not None
            and total == expected_total and unknown == 0):
        try:
            live = _int(tab_counts["live"])
            daily = _int(tab_counts["daily"])
            tab_bot = _int(tab_counts["bot"])
            tab_coach = _int(tab_counts["coach"])
        except KeyError:
            pass
        else:
            if (live + daily + tab_bot + tab_coach == expected_total
                    and human == live + daily
                    and bot_count == tab_bot
                    and coach_count == tab_coach):
                complete = True
                incomplete_reason = ""
    # 확보가 전체를 넘으면 중복 대국이 있다는 뜻이다. 완료로 표시하지
    # 않고 중복 정리를 안내한다 (실기기 756/450).
    duplicate_excess = 0
    if expected_total is not None and total > expected_total:
        duplicate_excess = total - expected_total
        complete = False
        incomplete_reason = (
            f"확보 {total}판이 전체 {expected_total}판보다 "
            f"{duplicate_excess}판 많아 중복 대국이 있습니다. "
            "설정의 '중복 대국 정리'를 실행하세요.")
    # 중복 정리 뒤 확보가 전체보다 적어졌는데도 옛 완료 기록만으로
    # 완료라고 표시하면 안 된다 (실기기: 정리 후 377/450).
    missing_games = 0
    if expected_total is not None and total < expected_total:
        missing_games = expected_total - total
        complete = False
        if not duplicate_excess and not incomplete_reason:
            incomplete_reason = (
                f"확보 {total}판이 전체 {expected_total}판보다 "
                f"{missing_games}판 적습니다. 공식 전체 다운로드를 "
                "다시 실행해 빠진 대국과 봇 탭 분류를 확인하세요.")
    # 봇 탭 확인을 한 번도 끝낸 적이 없는데 모름이 남아 있으면,
    # 그 안에 봇 대국이 섞여 있을 수 있어 분류 완료가 아니다.
    # 봇 탭 확인이 끝난 뒤 남은 모름은 코치/링크 없는 대국일 수
    # 있어 확보 완료 자체를 부정하지 않는다.
    bot_tab_pending = bot_tab_status != "complete" and unknown > 0
    if bot_tab_pending and not duplicate_excess and not missing_games:
        complete = False
        incomplete_reason = (
            bot_tab_error
            or f"분류 모름 {unknown}판이 남아 있고 봇 탭 확인이 "
               "끝나지 않았습니다. 공식 전체 다운로드를 실행하면 "
               "모두 탭 뒤 봇 탭까지 확인합니다.")

    history_recommended = bool(
        result.get("history_download_recommended")
        or result.get("bot_cooldown")
        or bot.get("status") == "cooldown"
        or missing_games
        or bot_tab_pending
    ) and not complete

    return {
        "total": total,
        "human": human,
        "bot": bot_count,
        "coach": coach_count,
        "unknown": unknown,
        "expected_total": expected_total,
        "expected_human": expected_human,
        "expected_bot": expected_bot,
        "complete": complete,
        "last_complete_at": str(last_complete_at or ""),
        "incomplete_reason": incomplete_reason,
        "history_download_recommended": history_recommended,
        "duplicate_excess": duplicate_excess,
        "missing_games": missing_games,
        "bot_tab_status": bot_tab_status,
        "bot_tab_games": bot_tab_games,
        "bot_tab_error": bot_tab_error,
    }


def _expected_text(acquired: int, expected: Optional[int]) -> str:
    if expected is None:
        return f"{acquired}판 확보 · 예상 확인 못 함"
    return f"{acquired}/{expected}판 확보"


def format_snapshot(snapshot: Dict[str, Any], *, compact: bool = False) -> str:
    """헤더(compact)와 설정 카드에서 쓰는 한 줄/여러 줄 상태."""
    total = _int(snapshot.get("total"))
    human = _int(snapshot.get("human"))
    bot = _int(snapshot.get("bot"))
    coach = _int(snapshot.get("coach"))
    unknown = _int(snapshot.get("unknown"))
    expected_total = snapshot.get("expected_total")
    expected_human = snapshot.get("expected_human")
    expected_bot = snapshot.get("expected_bot")

    if compact:
        expected = f"/{expected_total}" if expected_total is not None else ""
        status = "전체 확보 완료" if snapshot.get("complete") else "전체 확보 미완료"
        text = (f"{status} · 확보 {total}{expected}판 "
                f"(사람 {human} · 봇 {bot} · 코치 {coach} · 모름 {unknown})")
        if snapshot.get("history_download_recommended"):
            text += " · 공식 전체 다운로드 권장"
        return text

    lines = [
        f"확보 현황: 전체 {_expected_text(total, expected_total)}",
        f"사람 {_expected_text(human, expected_human)} · "
        f"봇 {_expected_text(bot, expected_bot)} · 코치 {coach}판 · "
        f"분류 모름 {unknown}판",
    ]
    if unknown and snapshot.get("bot_tab_status") == "complete":
        lines.append(
            f"봇 탭 확인은 끝났고({snapshot.get('bot_tab_games', 0)}판), "
            "남은 모름은 Link 등 확정 근거가 없는 대국입니다.")
    elif unknown:
        lines.append(
            "모름은 Link·봇 탭 등 확정 근거가 아직 없는 대국입니다. "
            "공식 전체 다운로드를 다시 실행하면 봇 탭 확인으로 "
            "봇 대국이 확정됩니다.")
    if snapshot.get("complete"):
        when = snapshot.get("last_complete_at") or "시각 기록 없음"
        lines.append(f"전체 확인 완료: {when}")
    else:
        reason = snapshot.get("incomplete_reason") or "아직 전체 확인이 끝나지 않았습니다."
        lines.append(f"전체 확인 미완료: {reason}")
        if snapshot.get("last_complete_at"):
            lines.append(f"마지막 전체 완료: {snapshot['last_complete_at']}")
    if snapshot.get("history_download_recommended"):
        lines.append(
            "봇 목록 조회가 막힌 상태예요. 아래 '전체 대국 공식 다운로드로 "
            "가져오기'를 누르거나, 자동 fallback을 켜면 다음 동기화에서 "
            "공식 Game History로 우회합니다.")
    return "\n".join(lines)
