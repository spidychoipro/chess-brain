"""실수 카드 반복 필터링(재검증).

분석은 미분석 대국만 처리하므로, 예전 기준으로 만들어진 카드 중 지금
기준으로는 넣으면 안 되는 카드가 그대로 남는다. 이 모듈은 기존 카드를
현재 기준으로 다시 평가하는 패스를 반복해 탈락 카드를 제외한다.

기준은 확정된 판정만 쓴다(#236/#238, 2026-12-22).

- 손실 임계값: ``mistakes.loss_threshold`` (기본 0.80폰) 미만이면 제외.
  메이트 관련 국면(mate_before/mate_after)은 손실 수치만으로 판단하지 않는다.
- 이미 진 국면: ``curriculum.is_lost_position`` (평가 -4.0 이하 또는
  메이트를 당하는 중).
- 중복 국면: 같은 국면(말 배치·차례·캐슬링·앙파상)에서 같은 내 수를 둔
  카드가 여럿이면 대표 1장만 남긴다. 중복 대국이 다른 game_id로 들어온
  경우 같은 국면 카드가 중복 생성될 수 있기 때문이다.
- 합법수가 하나뿐인 국면: 둘 수 있는 수가 하나면 실수랄 게 없다.
- obvious한 어쩔수(#238): 후보가 저장된 카드에서 어쩔수인데 합법수가
  적거나 단순 회피인 경우 ``obvious_forced``로 제외한다.

안전 규칙:

- 삭제하지 않는다. ``excluded=1`` 로 표시하고 사유(``filter_reason``)와
  패스 번호·시각을 기록해 되돌릴 수 있다(``restore_filtered``).
- 학습 기록(복습 횟수·정답/오답·복습 일정)이 있는 카드는 제외하지 않는다.
  기록이 있는 중복 카드는 대표로 우선한다.
- 사용자가 버튼을 눌러야만 실행된다. 자동 실행 경로는 없다.

반복과 중단 조건:

- 패스를 반복하되 고정 횟수가 아니라 중단 조건으로 끝낸다. 사람마다
  카드 수가 다르므로 횟수를 고정하면 어떤 사람은 덜 걸러지고 어떤
  사람은 헛돈다.
- 한 패스에서 제외된 비율이 ``MIN_REMOVAL_RATIO``(3%) 미만이거나
  제외가 0장이면 중단한다. 3%는 "남은 카드 대비 변화가 학습량을
  바꿀 만큼 크지 않다"는 선으로, 실제 카드 수로 조정할 수 있게
  상수로 분리했다.
- ``MAX_PASSES``(10회) 상한으로 무한 루프를 막는다. 현재 기준은
  결정적이라 보통 2패스(제외 → 확인 패스에서 0장)에서 끝난다.

Stockfish 재평가는 하지 않는다. 저장된 loss/eval_before/mate 값으로
판정하므로 카드 수천 장도 수 초 안에 끝난다.
"""
from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import chess

from core import config as cfg_mod
from core import curriculum, db, learning

MAX_PASSES = 10
MIN_REMOVAL_RATIO = 0.03

REASON_BELOW_THRESHOLD = "below_threshold"
REASON_LOST_POSITION = "lost_position"
REASON_DUPLICATE = "duplicate"
REASON_ONLY_MOVE = "only_legal_move"
REASON_OBVIOUS_FORCED = "obvious_forced"

REASON_LABELS = {
    REASON_BELOW_THRESHOLD: "손실이 임계값 미만",
    REASON_LOST_POSITION: "이미 진 국면",
    REASON_DUPLICATE: "같은 국면 중복",
    REASON_ONLY_MOVE: "합법수가 하나뿐인 국면",
    REASON_OBVIOUS_FORCED: "obvious한 어쩔수",
}


def _has_learning_history(card: Dict[str, Any]) -> bool:
    return bool(
        int(card.get("reviewed") or 0)
        or int(card.get("correct") or 0)
        or int(card.get("wrong") or 0)
        or int(card.get("reps") or 0)
        or int(card.get("reviewed_at") or 0)
    )


def _position_key(fen: str) -> str:
    """수순 카운터를 뺀 국면 키. 같은 국면이면 카운터가 달라도 같다."""
    parts = (fen or "").split()
    return " ".join(parts[:4]) if len(parts) >= 4 else (fen or "")


def _only_legal_move(fen: str) -> bool:
    try:
        board = chess.Board(fen)
    except (ValueError, IndexError):
        return False
    moves = iter(board.legal_moves)
    if next(moves, None) is None:
        return False
    return next(moves, None) is None


def _judge(card: Dict[str, Any], threshold: float) -> Optional[str]:
    """중복을 뺀 단독 기준으로 탈락 사유를 돌려준다. 통과면 None."""
    if curriculum.is_lost_position(card):
        return REASON_LOST_POSITION
    mate_related = card.get("mate_before") is not None or card.get("mate_after") is not None
    loss = card.get("loss")
    if not mate_related and loss is not None:
        try:
            if float(loss) < threshold:
                return REASON_BELOW_THRESHOLD
        except (TypeError, ValueError):
            pass
    if _only_legal_move(card.get("fen") or ""):
        return REASON_ONLY_MOVE
    # #238: 후보가 저장된 카드만 obvious 어쩔수 판정을 한다.
    # 옛 카드는 후보가 없어 판정하지 않고 그대로 둔다.
    candidates = learning.parse_candidates(card.get("candidates_json"))
    if candidates and learning.is_obvious_forced(card.get("fen") or "", candidates):
        return REASON_OBVIOUS_FORCED
    return None


def _duplicate_losers(cards: List[Dict[str, Any]]) -> Dict[int, str]:
    """같은 국면+같은 내 수 그룹에서 대표를 뺀 나머지의 사유를 돌려준다.

    대표는 학습 기록이 있는 카드, 그다음 손실이 큰 카드, 그다음 먼저
    만들어진 카드 순이다. 학습 기록이 있는 카드는 대표 여부와 상관없이
    제외 대상에서 뺀다(안전 규칙).
    """
    groups: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for card in cards:
        key = (_position_key(card.get("fen") or ""), card.get("my_san") or "")
        groups.setdefault(key, []).append(card)
    losers: Dict[int, str] = {}
    for group in groups.values():
        if len(group) < 2:
            continue
        ranked = sorted(
            group,
            key=lambda c: (
                0 if _has_learning_history(c) else 1,
                -float(c.get("loss") or 0.0),
                int(c.get("id") or 0),
            ),
        )
        for card in ranked[1:]:
            if not _has_learning_history(card):
                losers[int(card["id"])] = REASON_DUPLICATE
    return losers


def _load_active_cards(conn) -> List[Dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM mistakes WHERE excluded=0 ORDER BY id"
    ).fetchall()
    return [dict(r) for r in rows]


def cleanup_cards(
    cfg: Optional[Dict[str, Any]] = None,
    on_progress: Optional[Callable[[Any], None]] = None,
    is_cancelled: Optional[Callable[[], bool]] = None,
    max_passes: int = MAX_PASSES,
    min_removal_ratio: float = MIN_REMOVAL_RATIO,
) -> Dict[str, Any]:
    """카드 재검증 패스를 중단 조건까지 반복한다.

    반환: checked(검사한 카드 수), excluded(제외한 카드 수), passes(반복
    횟수), by_reason(사유별 제외 수), protected(학습 기록이 있어 제외를
    건너뛴 수), remaining(남은 카드 수), cancelled.
    """
    if cfg is None:
        cfg = cfg_mod.load_config()
    threshold = float(cfg_mod.get(cfg, "mistakes.loss_threshold", 0.80) or 0.80)
    skip_lost = bool(cfg_mod.get(cfg, "mistakes.skip_lost_positions", True))

    def cancelled() -> bool:
        return bool(is_cancelled and is_cancelled())

    def report(done: int, total: int, message: str) -> None:
        if on_progress:
            on_progress({"done": done, "total": total, "message": message})

    conn = db.connect()
    try:
        initial = _load_active_cards(conn)
        checked = len(initial)
        by_reason: Dict[str, int] = {}
        protected_ids = set()
        total_excluded = 0
        passes = 0
        was_cancelled = False

        for pass_no in range(1, max(1, int(max_passes)) + 1):
            if cancelled():
                was_cancelled = True
                break
            passes = pass_no
            cards = _load_active_cards(conn)
            if not cards:
                break
            report(0, len(cards), f"카드 정리 {pass_no}회차 — {len(cards)}장 검사 중…")

            verdicts: Dict[int, str] = {}
            for idx, card in enumerate(cards):
                if idx % 200 == 0:
                    if cancelled():
                        was_cancelled = True
                        break
                    report(idx, len(cards),
                           f"카드 정리 {pass_no}회차 — {idx}/{len(cards)}장 검사 중…")
                reason = _judge(card, threshold)
                if reason == REASON_LOST_POSITION and not skip_lost:
                    reason = None
                if reason:
                    verdicts[int(card["id"])] = reason
            if was_cancelled:
                break

            # 중복 판정은 단독 기준을 통과한 카드들끼리만 한다. 이미 탈락한
            # 카드가 대표로 뽑혀 멀쩡한 카드를 밀어내면 안 된다.
            survivors = [c for c in cards if int(c["id"]) not in verdicts]
            verdicts.update(_duplicate_losers(survivors))

            now = int(time.time())
            removed = 0
            for card in cards:
                reason = verdicts.get(int(card["id"]))
                if not reason:
                    continue
                if _has_learning_history(card):
                    protected_ids.add(int(card["id"]))
                    continue
                conn.execute(
                    "UPDATE mistakes SET excluded=1, filter_reason=?, "
                    "filter_pass=?, filtered_at=? WHERE id=? AND excluded=0",
                    (reason, pass_no, now, int(card["id"])),
                )
                by_reason[reason] = by_reason.get(reason, 0) + 1
                removed += 1
            conn.commit()
            total_excluded += removed
            report(len(cards), len(cards),
                   f"카드 정리 {pass_no}회차 완료 — {removed}장 제외")

            if removed == 0:
                break
            if removed / max(1, len(cards)) < min_removal_ratio:
                break

        remaining = conn.execute(
            "SELECT COUNT(*) c FROM mistakes WHERE excluded=0"
        ).fetchone()["c"]
        return {
            "checked": checked,
            "excluded": total_excluded,
            "passes": passes,
            "by_reason": by_reason,
            "protected": len(protected_ids),
            "remaining": int(remaining),
            "cancelled": was_cancelled,
        }
    finally:
        conn.close()


def restore_filtered() -> int:
    """카드 정리로 제외한 카드를 전부 되돌린다. 되돌린 수를 돌려준다.

    원래부터 excluded였던 카드(예: 이미 진 국면 백필)는 filter_reason이
    비어 있어 건드리지 않는다.
    """
    conn = db.connect()
    try:
        cur = conn.execute(
            "UPDATE mistakes SET excluded=0, filter_reason='', filter_pass=0, "
            "filtered_at=0 WHERE excluded=1 AND COALESCE(filter_reason,'')<>''"
        )
        conn.commit()
        return int(cur.rowcount or 0)
    finally:
        conn.close()
