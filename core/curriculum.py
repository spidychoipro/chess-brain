"""훈련 커리큘럼: 실수에 테마를 붙이고, 왜 틀렸는지 설명하고, 다음 문제를 고른다.

엔진이 준 원자료(최선수·PV·평가)를 코칭 자료로 가공하는 단계다. 여기서 만든
``theme`` 과 ``explanation`` 은 실수 테이블에 저장되고, 커리큘럼 탭과 복습
다이얼로그가 그대로 쓴다.

분석은 순수 보드 연산만 쓴다. 엔진을 다시 돌리지 않아서 옛 실수 4천 개도
몇 초 안에 테마가 붙는다.
"""
from __future__ import annotations

import json
import sqlite3
import time
from typing import Any, Dict, List, Optional, Tuple

import chess

from core import db
from core.utils import now_ts

# 테마 키 → 화면에 보여줄 말. 순서는 약한 테마부터 정렬할 때도 쓴다.
THEMES: Dict[str, str] = {
    "missed_mate": "메이트 놓침",
    "allowed_mate": "메이트 당함",
    "back_rank": "백 랭크",
    "hanging": "기물 걸림",
    "missed_capture": "잡을 수 놓침",
    "fork": "포크·더블어택",
    "pin": "핀·묶임",
    "tactic": "전술 미스",
    "opening": "오프닝 판단",
    "endgame": "엔드게임",
    "positional": "위치 판단",
}

PIECE_KO = {
    chess.PAWN: "폰",
    chess.KNIGHT: "나이트",
    chess.BISHOP: "비숍",
    chess.ROOK: "룩",
    chess.QUEEN: "퀸",
    chess.KING: "킹",
}

PIECE_VALUE = {
    chess.PAWN: 1,
    chess.KNIGHT: 3,
    chess.BISHOP: 3,
    chess.ROOK: 5,
    chess.QUEEN: 9,
    chess.KING: 0,
}

# 이미 이만큼 지고 있으면 "어떻게 두나 똑같다"는 수를 실수로 부르지 않는다.
LOST_POSITION_EVAL = -4.0

# 기회 대비 약점 집계에서 '큰 손실'로 세는 기준.
BIG_LOSS_THRESHOLD = 2.0

# decision_labels의 opportunity 라벨 키를 화면에 보여줄 말로 바꾼다.
OPPORTUNITY_LABELS = {
    "hanging_piece": "기물 걸림 기회",
    "fork": "포크 기회",
    "capture": "잡을 수 있던 기물",
    "missed_capture": "잡을 수 놓침",
    "back_rank": "백 랭크 위험",
    "mate_in_one": "한 수 메이트 기회",
    "in_check": "체크 대응",
    "pin": "핀 기회",
}


def _lines(item: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    def parse(raw: Any) -> List[str]:
        if isinstance(raw, list):
            return [str(x) for x in raw]
        try:
            value = json.loads(raw or "[]")
            return [str(x) for x in value] if isinstance(value, list) else []
        except (ValueError, TypeError):
            return []

    return parse(item.get("best_line")), parse(item.get("reply_line"))


def _move(board: chess.Board, uci: str) -> Optional[chess.Board]:
    if not uci:
        return None
    try:
        move = chess.Move.from_uci(uci)
    except ValueError:
        return None
    if move not in board.legal_moves:
        return None
    nxt = board.copy()
    nxt.push(move)
    return nxt


def is_lost_position(item: Dict[str, Any]) -> bool:
    """이미 기물/평가에서 밀려서 카드로 만들 의미가 없는 국면인지."""
    before = item.get("eval_before")
    mate_before = item.get("mate_before")
    if mate_before is not None and mate_before < 0:
        return True
    if before is None:
        return False
    try:
        return float(before) <= LOST_POSITION_EVAL
    except (TypeError, ValueError):
        return False


def _back_rank_risk(board: chess.Board, side: chess.Color) -> bool:
    """왕이 끝 랭크에 있고 앞 폰 방어가 없는데 상대 중기물이 있는지."""
    ksq = board.king(side)
    if ksq is None or chess.square_rank(ksq) not in (0, 7):
        return False
    rank = chess.square_rank(ksq)
    enemy = not side
    if not (board.pieces(chess.ROOK, enemy) or board.pieces(chess.QUEEN, enemy)):
        return False
    f = chess.square_file(ksq)
    step = 1 if rank == 0 else -1
    for ff in (f - 1, f, f + 1):
        if 0 <= ff < 8:
            piece = board.piece_at(chess.square(ff, rank + step))
            if piece and piece.color == side and piece.piece_type == chess.PAWN:
                return False
    return True


def _pin_set(board: chess.Board, side: chess.Color) -> frozenset:
    return frozenset(
        sq
        for piece_type in (chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN)
        for sq in board.pieces(piece_type, side)
        if board.is_pinned(side, sq)
    )


def _hanging_squares(board: chess.Board, side: chess.Color) -> frozenset:
    """지금 상대가 공격하고 있는 내 논폰 기물 위치."""
    enemy = not side
    return frozenset(
        sq
        for sq, piece in board.piece_map().items()
        if piece.color == side
        and piece.piece_type != chess.PAWN
        and board.is_attacked_by(enemy, sq)
    )


def _fork_squares(board: chess.Board, side: chess.Color) -> frozenset:
    """상대 기물 하나가 side의 가치 있는 기물 두 개를 동시에 노리는 위치."""
    enemy = not side
    out = set()
    for sq, piece in board.piece_map().items():
        if piece.color != enemy:
            continue
        targets = [
            target
            for target in (board.piece_at(s) for s in board.attacks(sq))
            if target
            and target.color == side
            and target.piece_type != chess.KING
            and PIECE_VALUE[target.piece_type] >= 3
        ]
        if len(targets) >= 2:
            out.add(sq)
    return frozenset(out)


def classify(item: Dict[str, Any]) -> str:
    """실수 하나에 테마를 붙인다. 착수 전후를 비교해 '이번 수로 새로 생긴' 것만 고른다."""
    try:
        board = chess.Board(item["fen"])
    except Exception:
        return "tactic"
    best, reply = _lines(item)
    ply = int(item.get("ply") or 0)
    loss = float(item.get("loss") or 0)
    best_san = item.get("best_san") or ""
    reply_san = item.get("reply_san") or ""
    mate_before = item.get("mate_before")
    mate_after = item.get("mate_after")

    # 메이트는 다른 모든 분류보다 우선한다. 놓친 메이트와 당한 메이트를 구분한다.
    if (mate_after is not None and mate_after < 0) or "#" in reply_san:
        return "allowed_mate"
    if (mate_before is not None and mate_before > 0) or "#" in best_san:
        return "missed_mate"

    my_uci = reply[0] if reply else ""
    after = _move(board, my_uci)
    my_side = board.turn
    after_reply = _move(after, reply[1]) if after is not None and len(reply) >= 2 else None

    # 백 랭크: 원래부터 열려 있던 왕은 이번 수 탓이 아니다.
    if (
        after is not None
        and _back_rank_risk(after, my_side)
        and not _back_rank_risk(board, my_side)
    ):
        return "back_rank"

    # 걸림: 착수 전에는 안전했던 기물을 이번 수로 노출했을 때만.
    if after is not None and len(reply) >= 2 and _legal(board, my_uci, reply[1]):
        reply_move = chess.Move.from_uci(reply[1])
        if after.is_capture(reply_move):
            victim_sq = reply_move.to_square
            if victim_sq not in _hanging_squares(board, my_side):
                victim = after.piece_at(victim_sq)
                if victim and victim.piece_type != chess.PAWN:
                    return "hanging"

    # 포크·핀도 착수 전에 없던 것이 새로 생겨야 테마를 붙인다.
    if after_reply is not None:
        if _fork_squares(after_reply, my_side) - _fork_squares(board, my_side):
            return "fork"
        if _pin_set(after_reply, my_side) - _pin_set(board, my_side):
            return "pin"

    # 내가 상대 기물을 잡을 수 있었는데 안 잡았다.
    if best:
        best_board = _move(board, best[0])
        if best_board is not None and board.is_capture(chess.Move.from_uci(best[0])):
            victim = board.piece_at(chess.Move.from_uci(best[0]).to_square)
            if victim and victim.piece_type != chess.PAWN:
                return "missed_capture"

    material = 0
    for piece_type in (chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN):
        material += PIECE_VALUE[piece_type] * (
            len(board.pieces(piece_type, chess.WHITE)) + len(board.pieces(piece_type, chess.BLACK))
        )
    if material <= 13:
        return "endgame"
    if ply <= 20:
        return "opening"
    return "tactic" if loss >= 2.0 else "positional"


def _legal(board: chess.Board, my_uci: str, reply_uci: str) -> bool:
    try:
        move = chess.Move.from_uci(my_uci)
        if move not in board.legal_moves:
            return False
        nxt = board.copy()
        nxt.push(move)
        return chess.Move.from_uci(reply_uci) in nxt.legal_moves
    except ValueError:
        return False


def _captured_piece(item: Dict[str, Any]) -> str:
    try:
        board = chess.Board(item["fen"])
        _, reply = _lines(item)
        if len(reply) < 2:
            return ""
        after = _move(board, reply[0])
        if after is None:
            return ""
        move = chess.Move.from_uci(reply[1])
        if move not in after.legal_moves or not after.is_capture(move):
            return ""
        piece = after.piece_at(move.to_square)
        return PIECE_KO.get(piece.piece_type, "기물") if piece else ""
    except Exception:
        return ""


def explain(item: Dict[str, Any], theme: Optional[str] = None) -> str:
    """Separate stored engine output, board facts and coaching suggestions."""
    theme = theme or item.get("theme") or classify(item)
    lines = []
    best = item.get("best_san")
    if best:
        lines.append(f"[엔진] 저장된 분석의 추천 수: {best}. 분석 깊이에 따라 평가는 달라질 수 있습니다.")
    captured = _captured_piece(item)
    if captured:
        lines.append(f"[규칙] 저장된 합법 응수 수순에서 상대가 {captured}을(를) 잡을 수 있습니다.")
    suggestions = {
        "allowed_mate": "상대의 체크와 메이트 위협을 먼저 확인해보세요.",
        "missed_mate": "추천 변형에서 강제 체크와 메이트 연결을 확인해보세요.",
        "back_rank": "킹의 탈출 칸과 마지막 랭크의 방어를 비교해보세요.",
        "hanging": "기물을 움직이기 전 공격받는 기물과 방어 기물을 확인해보세요.",
        "missed_capture": "잡을 수 있는 기물과 상대의 되잡기를 비교해보세요.",
        "fork": "한 기물이 동시에 공격하는 두 목표가 있는지 확인해보세요.",
        "pin": "기물 뒤의 킹이나 중요한 기물이 공격선에 있는지 확인해보세요.",
        "opening": "추천 수와 내 수의 전개·중앙 통제 차이를 비교해보세요.",
        "endgame": "남은 기물의 활동성과 킹의 위치를 비교해보세요.",
        "positional": "추천 변형의 기물 배치와 내 변형을 비교해보세요.",
    }
    if best or captured:
        suggestion = suggestions.get(theme, "추천 변형과 내 수 이후의 상대 응수를 비교해보세요.")
        lines.append(f"[해석] {suggestion} 테마는 보드 특징에 따른 분류이며 원인을 확정한 것은 아닙니다.")
    else:
        lines.append("[해석] 구체적인 이유를 확인할 분석 근거가 부족합니다.")
    return "\n".join(lines)


def backfill() -> int:
    """옛 실수에 테마·해설·생성시각을 붙인다. 이미 붙은 건 건드리지 않는다."""
    conn = db.connect()
    try:
        rows = conn.execute(
            "SELECT * FROM mistakes WHERE COALESCE(theme,'')='' OR created_at=0"
        ).fetchall()
        now = now_ts()
        changed = 0
        for row in rows:
            item = dict(row)
            theme = classify(item)
            explanation = explain(item, theme)
            excluded = 1 if is_lost_position(item) else 0
            conn.execute(
                "UPDATE mistakes SET theme=?, explanation=?, "
                "created_at=CASE WHEN created_at>0 THEN created_at ELSE ? END, excluded=? "
                "WHERE id=?",
                (theme, explanation, now, excluded, item["id"]),
            )
            changed += 1
        conn.commit()
        return changed
    finally:
        conn.close()


def theme_stats(source: Optional[str] = None) -> List[Dict[str, Any]]:
    """테마별 실수 수·복습 예정·정답률. 약한 테마가 위로 오게 정렬한다."""
    now = now_ts()
    recent_from = now - 42 * 86400
    where = ["COALESCE(theme,'')<>''", "excluded=0"]
    params: List[Any] = [now, recent_from]
    if source in ("bot", "human"):
        where.append("source=?")
        params.append(source)
    clause = " AND ".join(where)
    conn = db.connect()
    try:
        rows = conn.execute(
            f"""
            SELECT theme,
                   COUNT(*) total,
                   SUM(CASE WHEN due_at>0 AND due_at<=? THEN 1 ELSE 0 END) due,
                   COALESCE(SUM(correct),0) c,
                   COALESCE(SUM(wrong),0) w,
                   ROUND(AVG(loss),2) avg_loss,
                    SUM(CASE WHEN created_at>=? THEN 1 ELSE 0 END) recent
            FROM mistakes WHERE {clause}
            GROUP BY theme
            """,
            (*params,),
        ).fetchall()
    finally:
        conn.close()
    out = []
    for r in rows:
        d = dict(r)
        seen = d["c"] + d["w"]
        d["label"] = THEMES.get(d["theme"], d["theme"])
        d["mastery"] = round(d["c"] / seen, 2) if seen else None
        d["seen"] = seen
        d["recent"] = int(d.pop("recent") or 0)
        d["recurring"] = d["recent"] >= 3
        out.append(d)
    # 한 번도 안 틀린 테마도 약한 쪽으로 본다(아직 실력이 안 검증됐으니까).
    out.sort(key=lambda x: ((x["mastery"] if x["mastery"] is not None else 0.3), -x["total"]))
    return out


def recommend(limit: int = 10, source: Optional[str] = None,
              focus: Optional[str] = None) -> List[Dict[str, Any]]:
    """다음 세션 문제를 고른다. 정답률 낮은 테마에서 주로 뽑되 섞어서 준다."""
    now = now_ts()
    if focus:
        where = ["theme=?", "excluded=0", "(due_at=0 OR due_at<=?)"]
        params: List[Any] = [focus, now]
        if source in ("bot", "human"):
            where.append("source=?")
            params.append(source)
        params.append(limit)
        conn = db.connect()
        try:
            rows = conn.execute(
                f"SELECT * FROM mistakes WHERE {' AND '.join(where)} "
                "ORDER BY weight DESC, loss DESC, last_wrong DESC LIMIT ?",
                params,
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    stats = [s for s in theme_stats(source) if s["total"] >= 2]
    stats.sort(key=lambda s: not s["recurring"])
    if not stats:
        return db.mistakes_due(limit=limit, source=source)
    themes = [s["theme"] for s in stats[:3]]
    picked: List[Dict[str, Any]] = []
    for theme in themes:
        selected = db.mistakes_due(limit=max(2, limit // len(themes)), source=source, theme=theme)
        picked.extend(selected)
        if len(picked) >= limit:
            break
    if len(picked) < limit:
        seen_ids = {p["id"] for p in picked}
        for row in db.mistakes_due(limit=limit * 3, source=source):
            if row["id"] not in seen_ids and row.get("theme") in themes:
                picked.append(row)
                if len(picked) >= limit:
                    break
    return picked[:limit]


def recurrence(weeks: int = 6, source: Optional[str] = None) -> Dict[str, Dict[str, int]]:
    """테마별로 최근 N주 / 그 직전 N주에 새로 생긴 실수 수를 돌려준다."""
    now = now_ts()
    span = weeks * 7 * 86400
    recent_from, prior_from = now - span, now - 2 * span
    where = ["excluded=0", "COALESCE(theme,'')<>''"]
    params: List[Any] = []
    if source in ("bot", "human"):
        where.append("source=?")
        params.append(source)
    clause = " AND ".join(where)
    conn = db.connect()
    try:
        rows = conn.execute(
            f"""
            SELECT theme,
                   SUM(CASE WHEN created_at>=? THEN 1 ELSE 0 END) recent,
                   SUM(CASE WHEN created_at>=? AND created_at<? THEN 1 ELSE 0 END) prior
            FROM mistakes WHERE {clause}
            GROUP BY theme
            """,
            (recent_from, prior_from, recent_from, *params),
        ).fetchall()
    finally:
        conn.close()
    return {
        r["theme"]: {
            "label": THEMES.get(r["theme"], r["theme"]),
            "recent": int(r["recent"] or 0),
            "prior": int(r["prior"] or 0),
        }
        for r in rows
    }


def sample_band(count: int) -> str:
    """관찰 수에 따른 표본 신뢰도 문구."""
    if count < 10:
        return "관찰 중"
    if count < 30:
        return "패턴 후보"
    return "안정"


def weakness_vs_opportunity(
    records: List[Dict[str, Any]], weeks: int = 4, now: Optional[int] = None
) -> Dict[str, Any]:
    """패턴별 기회 수·큰 손실·오류율·평균 손실을 최근/직전 구간으로 집계한다.

    ``records``는 ``pattern``(라벨 키), ``loss``(없으면 None), ``created_at``을
    가진 관찰 목록이다. 기회 한 건당 큰 손실이 있었는지를 오류율로 나누고,
    표본 수에 따라 신뢰도 문구를 붙인다. 약점과 강점 패턴을 함께 돌려준다.
    """
    now = now_ts() if now is None else now
    span = weeks * 7 * 86400
    groups: Dict[str, Dict[str, Any]] = {}
    for rec in records:
        pattern = rec.get("pattern") or rec.get("label_key") or ""
        if not pattern:
            continue
        g = groups.setdefault(pattern, {
            "pattern": pattern,
            "opportunities": 0,
            "big_losses": 0,
            "loss_sum": 0.0,
            "loss_n": 0,
            "recent": 0,
            "prior": 0,
            "recent_measured": 0, "prior_measured": 0,
            "recent_big_losses": 0, "prior_big_losses": 0,
        })
        g["opportunities"] += 1
        raw_loss = rec.get("loss")
        if raw_loss is not None:
            loss = float(raw_loss)
            g["loss_sum"] += loss
            g["loss_n"] += 1
            if loss >= BIG_LOSS_THRESHOLD:
                g["big_losses"] += 1
        ts = int(rec.get("created_at") or 0)
        if ts >= now - span:
            g["recent"] += 1
            if raw_loss is not None:
                g["recent_measured"] += 1
                g["recent_big_losses"] += int(float(raw_loss) >= BIG_LOSS_THRESHOLD)
        elif ts >= now - 2 * span:
            g["prior"] += 1
            if raw_loss is not None:
                g["prior_measured"] += 1
                g["prior_big_losses"] += int(float(raw_loss) >= BIG_LOSS_THRESHOLD)

    return _finalize_weakness(groups)


def _finalize_weakness(groups: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    patterns: List[Dict[str, Any]] = []
    for g in groups.values():
        n = g["opportunities"]
        g["label"] = OPPORTUNITY_LABELS.get(g["pattern"], g["pattern"])
        g["measured"] = g["loss_n"]
        g["unmeasured"] = n - g["loss_n"]
        g["error_rate"] = round(g["big_losses"] / g["loss_n"], 2) if g["loss_n"] else None
        g["avg_loss"] = round(g["loss_sum"] / g["loss_n"], 2) if g["loss_n"] else None
        g["sample"] = sample_band(g["loss_n"])
        for period in ("recent", "prior"):
            count = g[f"{period}_measured"]
            g[f"{period}_error_rate"] = g[f"{period}_big_losses"] / count if count else None
        g.pop("loss_sum")
        g.pop("loss_n")
        patterns.append(g)

    patterns.sort(key=lambda x: (-(x["error_rate"] if x["error_rate"] is not None else -1), -x["opportunities"]))
    strong = sorted(patterns, key=lambda x: (x["error_rate"] if x["error_rate"] is not None else 2, -x["opportunities"]))
    trusted = lambda p: p["sample"] != "관찰 중" and not p["unmeasured"]
    return {
        "patterns": patterns,
        "weak": [p for p in patterns if trusted(p)][:3],
        "strong": [p for p in strong if trusted(p)][:3],
    }


def opportunity_weakness_stats(
    weeks: int = 4, source: Optional[str] = None, now: Optional[int] = None
) -> Dict[str, Any]:
    """decision_labels의 기회와 같은 의사결정의 손실을 묶어 집계한다.

    #213: 관찰 행 전체를 파이썬으로 가져오지 않고 SQL로 패턴별 집계만
    받는다. 수백만 행에서도 반환값은 패턴 수만큼이다.
    """
    now = now_ts() if now is None else now
    span = weeks * 7 * 86400
    where = ["dl.label_type='opportunity'", "dl.label_key<>'missed_capture'"]
    params: List[Any] = [BIG_LOSS_THRESHOLD, now - span, BIG_LOSS_THRESHOLD,
                         now - 2 * span, now - span, BIG_LOSS_THRESHOLD]
    if source in ("bot", "human"):
        where.append("d.source=?")
        params.append(source)
    conn = db.connect()
    try:
        rows = conn.execute(
            f"""
            SELECT dl.label_key AS pattern, COUNT(*) AS opportunities,
                   SUM(CASE WHEN COALESCE(d.engine_loss, m.loss) IS NOT NULL
                            THEN 1 ELSE 0 END) AS loss_n,
                   COALESCE(SUM(COALESCE(d.engine_loss, m.loss)), 0) AS loss_sum,
                   SUM(CASE WHEN COALESCE(d.engine_loss, m.loss) >= ?
                            THEN 1 ELSE 0 END) AS big_losses,
                   SUM(CASE WHEN COALESCE(d.created_at, dl.created_at, 0) >= ?
                            THEN 1 ELSE 0 END) AS recent,
                   SUM(CASE WHEN COALESCE(d.created_at, dl.created_at, 0) >= ?
                             AND COALESCE(d.engine_loss, m.loss) IS NOT NULL
                            THEN 1 ELSE 0 END) AS recent_measured,
                   SUM(CASE WHEN COALESCE(d.created_at, dl.created_at, 0) >= ?
                             AND COALESCE(d.engine_loss, m.loss) >= ?
                            THEN 1 ELSE 0 END) AS recent_big_losses,
                   SUM(CASE WHEN COALESCE(d.created_at, dl.created_at, 0) >= ?
                             AND COALESCE(d.created_at, dl.created_at, 0) < ?
                            THEN 1 ELSE 0 END) AS prior,
                   SUM(CASE WHEN COALESCE(d.created_at, dl.created_at, 0) >= ?
                             AND COALESCE(d.created_at, dl.created_at, 0) < ?
                             AND COALESCE(d.engine_loss, m.loss) IS NOT NULL
                            THEN 1 ELSE 0 END) AS prior_measured,
                   SUM(CASE WHEN COALESCE(d.created_at, dl.created_at, 0) >= ?
                             AND COALESCE(d.created_at, dl.created_at, 0) < ?
                             AND COALESCE(d.engine_loss, m.loss) >= ?
                            THEN 1 ELSE 0 END) AS prior_big_losses
            FROM decision_labels dl
            JOIN decisions d ON d.id = dl.decision_id
            LEFT JOIN mistakes m
                   ON m.source_game_id = d.game_id AND m.ply = d.ply AND m.excluded = 0
            WHERE {' AND '.join(where)}
            GROUP BY dl.label_key
            """,
            # placeholder order follows the SELECT list above
            (BIG_LOSS_THRESHOLD,
             now - span, now - span, now - span, BIG_LOSS_THRESHOLD,
             now - 2 * span, now - span,
             now - 2 * span, now - span,
             now - 2 * span, now - span, BIG_LOSS_THRESHOLD,
             *params[6:]),
        ).fetchall()
    finally:
        conn.close()
    groups = {}
    for r in rows:
        g = dict(r)
        for k in ("opportunities", "loss_n", "big_losses", "recent",
                  "recent_measured", "recent_big_losses", "prior",
                  "prior_measured", "prior_big_losses"):
            g[k] = int(g.get(k) or 0)
        g["loss_sum"] = float(g.get("loss_sum") or 0)
        groups[g["pattern"]] = g
    return _finalize_weakness(groups)


# 기회 라벨 키를 기존 실수 테마 키로 되돌려 '선택 훈련'에 쓴다.
OPPORTUNITY_TO_THEME = {
    "hanging_piece": "hanging",
    "fork": "fork",
    "capture": "missed_capture",
    "missed_capture": "missed_capture",
    "back_rank": "back_rank",
    "mate_in_one": "missed_mate",
    "in_check": "tactic",
    "pin": "pin",
}


def opportunity_rows(result: Dict[str, Any]) -> List[List[str]]:
    """기회 대비 통계 화면의 표 한 줄들. 표본이 적으면 오류율을 단정하지 않는다."""
    rows: List[List[str]] = []
    for p in result.get("patterns", []):
        rate = f"{round(p['error_rate'] * 100)}%" if p["error_rate"] is not None else "미측정"
        if p["sample"] == "관찰 중" or p["sample"] == "패턴 후보" or p.get("unmeasured"):
            rate = "판단 보류"
        rows.append([
            p["label"],
            str(p["opportunities"]),
            rate,
            f"{p['avg_loss']:.1f}" if p["avg_loss"] is not None else "미측정",
            p["sample"] + (f" · 미측정 {p['unmeasured']}회" if p.get("unmeasured") else ""),
        ])
    return rows


def opportunity_summary_line(result: Dict[str, Any]) -> str:
    """화면 상단 요약 문구. 표본이 안정적일 때만 약점으로 단정한다."""
    patterns = result.get("patterns", [])
    if not patterns:
        return "아직 기회 기록이 쌓이지 않았습니다. 실수를 분석하면 패턴별 기회가 표시됩니다."
    weak = result.get("weak", [])
    top = weak[0] if weak else patterns[0]
    if top["sample"] != "안정" or top.get("unmeasured"):
        return (
            f"{top['label']} 관찰 중 · 기회 {top['opportunities']}회, "
            f"큰 손실 {top['big_losses']}회 · 아직 판단하기 이릅니다."
            + (f" 손실 미측정 {top['unmeasured']}회." if top.get("unmeasured") else "")
        )
    if top["error_rate"] == 0:
        return f"측정된 기회 {top['opportunities']}회 중 큰 손실 0회 · 유지할 패턴입니다."
    return (
        f"기회 대비 가장 취약한 패턴: {top['label']} · "
        f"기회 {top['opportunities']}회 중 큰 손실 {top['big_losses']}회"
        f"({round(top['error_rate'] * 100)}%) · 평균 손실 {top['avg_loss']:.1f}"
    )


def opportunity_strength_line(result: Dict[str, Any]) -> str:
    candidates = [p for p in result.get("strong", [])
                  if p["sample"] == "안정" and p["error_rate"] <= 0.1]
    if not candidates:
        return "강점 후보는 측정된 기회가 충분히 쌓인 뒤 표시합니다."
    return "강점 후보: " + " · ".join(
        f"{p['label']} {p['opportunities']}회 중 큰 손실 {p['big_losses']}회" for p in candidates)


def opportunity_period_line(pattern: Dict[str, Any]) -> str:
    parts = []
    for key, title in (("prior", "직전 4주"), ("recent", "최근 4주")):
        n = pattern[f"{key}_measured"]
        rate = pattern[f"{key}_error_rate"]
        text = f"{title} 미측정" if rate is None else f"{title} {pattern[f'{key}_big_losses']}/{n}회 ({rate:.0%})"
        if n < 10:
            text += " · 표본 부족"
        parts.append(text)
    return f"{pattern['label']}: " + " → ".join(parts)
