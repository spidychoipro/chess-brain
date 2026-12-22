"""훈련 정답 판정 (#236/#237/#238/#239).

국면의 정답(엔진 최선수)과 훈련의 정답(배울 수·안전한 수)을 구분한다.
엔진은 심판이다: MultiPV 후보의 평가로 최선/좋음/안전 등급을 매기고,
안전 등급이면 최선수가 아니어도 통과시킨다. Maia가 없어도 MultiPV만으로
동작하며, Maia 확률이 있으면 찾기 쉬움 신호로만 쓴다.

기준 (2026-12-22 확정, #236/#238 코멘트):
- 어쩔수: MultiPV #1-#2 차이 1.00폰 이상, 또는 #1만 메이트 유지.
- obvious 어쩔수: 합법수 3개 이하 / 체크 국면 합법수 5개 이하의 단순
  회피 / 메이트 회피 유일수+합법수 5개 이하 / Maia 85% 이상.
- 등급: 최선=#1, 좋음=차이 0.25폰 이내, 안전=국면별 허용폭 이내
  (팽팽 0.50, 크게 이김 0.75, 지는 국면 0.35; 불릿·블리츠 +0.25, 상한 0.75).
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

import chess

FORCED_GAP = 1.00
GOOD_GAP = 0.25
OBVIOUS_MAIA = 0.85

GRADE_LABELS = {"best": "최선", "good": "좋음", "safe": "안전",
                "unsafe": "위험", "unknown": "미측정"}

# 생각 없이 모든 경우를 눌러보는 소거법을 막는 기회 수.
# 1트만 주면 못 찾은 순간 학습이 끊기고, 무제한이면 정답을
# 찾는 게 아니라 지워 나가는 게임이 된다. 그래서 첫 수와
# 왜 틀렸는지 들은 뒤의 한 번, 총 두 번까지만 채점한다.
MAX_WRONG_ATTEMPTS = 2


def register_wrong_attempt(*, tried, counted, free_unknown_used, san, grade):
    """오답 한 번이 기회를 소모하는지 판정한다.

    - 같은 수 반복은 소모하지 않는다 (마우스 실수·중복 방지).
    - 후보 밖(unknown) 첫 수는 소모하지 않는다. 엔진 상위 후보에
      없을 뿐 실제로는 안전할 수 있어, 미측정을 틀림으로 단정하면
      억울하다. 다만 그다음부터는 소모하므로, 후보 밖 수만 계속
      눌러보는 소거법도 최대 세 번에서 끊긴다.
    - 소모한 오답이 MAX_WRONG_ATTEMPTS에 닿으면 exhausted.
    """
    tried = list(tried or [])
    counted = int(counted or 0)
    result = {"tried": tried, "counted": counted,
              "free_unknown_used": bool(free_unknown_used),
              "duplicate": False, "free_unknown": False,
              "remaining": max(0, MAX_WRONG_ATTEMPTS - counted),
              "exhausted": counted >= MAX_WRONG_ATTEMPTS}
    if san in tried:
        result["duplicate"] = True
        return result
    tried.append(san)
    result["tried"] = tried
    if grade == "unknown" and not free_unknown_used:
        result["free_unknown"] = True
        result["free_unknown_used"] = True
        return result
    counted += 1
    result["counted"] = counted
    result["remaining"] = max(0, MAX_WRONG_ATTEMPTS - counted)
    result["exhausted"] = counted >= MAX_WRONG_ATTEMPTS
    return result

THREAT_OPTIONS = [
    ("", "골라주세요"),
    ("check", "체크를 당하고 있어요"),
    ("mate", "메이트 위협이 있어요"),
    ("capture", "기물이 잡힐 위협이 있어요"),
    ("none", "당장 큰 위협은 없어요"),
    ("unsure", "모르겠어요"),
]
THREAT_LABELS = dict(THREAT_OPTIONS)

CAUSE_OPTIONS = [
    ("", "골라주세요"),
    ("missed", "못 봤어요"),
    ("misjudged", "봤지만 괜찮은 줄 알았어요"),
    ("time", "시간이 부족했어요"),
    ("mouse", "마우스 실수였어요"),
]
CAUSE_LABELS = dict(CAUSE_OPTIONS)

_PIECE_VALUE = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3,
                chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 0}


def parse_candidates(raw: Any) -> List[Dict[str, Any]]:
    """저장된 후보(JSON/리스트)를 정규화한다.

    각 후보: san, eval(둔 쪽 관점 폰), mate(둔 쪽 관점, 없으면 None),
    rank, maia_prob(선택). 옛 형식(pawns_white)도 받는다.
    """
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or "[]")
        except (ValueError, TypeError):
            raw = []
    out = []
    for i, c in enumerate(raw or []):
        if not isinstance(c, dict) or not c.get("san"):
            continue
        ev = c.get("eval")
        if ev is None:
            ev = c.get("pawns_white")
        try:
            ev = float(ev) if ev is not None else None
        except (TypeError, ValueError):
            ev = None
        mate = c.get("mate")
        out.append({
            "san": str(c["san"]), "eval": ev,
            "mate": int(mate) if mate is not None else None,
            "rank": int(c.get("rank") or i + 1),
            "maia_prob": c.get("maia_prob"),
        })
    out.sort(key=lambda c: c["rank"])
    return out


def _base_seconds(time_control: Any) -> Optional[float]:
    """'180+2'/'60'/'600' 같은 시간 제어에서 기본 시간을 뽑는다."""
    if time_control is None:
        return None
    if isinstance(time_control, (int, float)):
        return float(time_control)
    m = re.match(r"\s*(\d+(?:\.\d+)?)", str(time_control))
    return float(m.group(1)) if m else None


def safe_allowance(eval_before: Optional[float], time_control: Any = "") -> float:
    """안전 등급 허용폭(폰). 국면이 팽팽할수록, 시간이 길수록 엄격하다."""
    ev = float(eval_before or 0.0)
    if ev > 2.0:
        allowance = 0.75
    elif ev < -2.0:
        allowance = 0.35
    else:
        allowance = 0.50
    base = _base_seconds(time_control)
    if base is not None and base <= 600:  # 불릿·블리츠
        allowance = min(0.75, allowance + 0.25)
    return allowance


def grade_move(candidates: List[Dict[str, Any]], san: str,
               eval_before: Optional[float] = None,
               time_control: Any = "") -> Dict[str, Any]:
    """둔 수의 훈련 등급. 후보에 없으면 unknown(통과로 치지 않는다)."""
    cands = parse_candidates(candidates)
    allowance = safe_allowance(
        eval_before if eval_before is not None
        else (cands[0]["eval"] if cands else 0.0), time_control)
    result = {"grade": "unknown", "diff": None, "allowance": allowance,
              "rank": None, "san": san}
    if not cands or not san:
        return result
    best = cands[0]
    cand = next((c for c in cands if c["san"] == san), None)
    if cand is None:
        return result
    result["rank"] = cand["rank"]
    if cand["rank"] == 1:
        result.update(grade="best", diff=0.0)
        return result
    # 메이트 유지수는 안전 이상 (#236 기준).
    if best["mate"] is not None and best["mate"] > 0:
        if cand["mate"] is not None and cand["mate"] > 0:
            result.update(grade="good", diff=0.0)
        else:
            result.update(grade="unsafe")
        return result
    if cand["mate"] is not None and cand["mate"] < 0:
        result.update(grade="unsafe")
        return result
    if best["eval"] is None or cand["eval"] is None:
        return result
    diff = round(max(0.0, best["eval"] - cand["eval"]), 3)
    result["diff"] = diff
    if diff <= GOOD_GAP:
        result["grade"] = "good"
    elif diff <= allowance:
        result["grade"] = "safe"
    else:
        result["grade"] = "unsafe"
    return result


def accepted_sans(candidates: List[Dict[str, Any]],
                  eval_before: Optional[float] = None,
                  time_control: Any = "") -> List[str]:
    """안전 등급 이상인 후보 SAN 목록 (훈련 통과 수)."""
    return [c["san"] for c in parse_candidates(candidates)
            if grade_move(candidates, c["san"], eval_before,
                          time_control)["grade"] in ("best", "good", "safe")]


def is_forced(candidates: List[Dict[str, Any]]) -> bool:
    """어쩔수인가: #1과 #2의 차이가 크거나 #1만 메이트를 유지한다."""
    cands = parse_candidates(candidates)
    if not cands:
        return False
    if len(cands) == 1:
        return True
    best, second = cands[0], cands[1]
    if best["mate"] is not None and best["mate"] > 0:
        return not (second["mate"] is not None and second["mate"] > 0)
    if second["mate"] is not None and second["mate"] < 0:
        return True
    if best["eval"] is None or second["eval"] is None:
        return False
    return best["eval"] - second["eval"] >= FORCED_GAP


def _is_sacrifice(board: chess.Board, move: chess.Move) -> bool:
    piece = board.piece_at(move.from_square)
    if piece is None:
        return False
    if board.is_capture(move) and not board.is_en_passant(move):
        victim = board.piece_at(move.to_square)
        if victim and _PIECE_VALUE[piece.piece_type] > _PIECE_VALUE[victim.piece_type] + 1:
            return True
    return False


def _mate_avoidance_moves(board: chess.Board) -> List[chess.Move]:
    """상대 메이트인원(다음 수 메이트)을 피하는 합법수 목록."""
    out = []
    for move in board.legal_moves:
        board.push(move)
        try:
            if board.is_game_over():
                out.append(move)
                continue
            opponent_mates = False
            for reply in board.legal_moves:
                if not board.gives_check(reply):
                    continue
                board.push(reply)
                opponent_mates = board.is_checkmate()
                board.pop()
                if opponent_mates:
                    break
            if not opponent_mates:
                out.append(move)
        finally:
            board.pop()
    return out


def is_obvious_forced(fen: str, candidates: List[Dict[str, Any]],
                      maia_prob: Optional[float] = None) -> bool:
    """obvious한 어쩔수인가 (#238). 훈련 문제를 만들지 않는 국면."""
    cands = parse_candidates(candidates)
    if not is_forced(cands):
        return False
    prob = maia_prob
    if prob is None and cands:
        prob = cands[0].get("maia_prob")
    if prob is not None and float(prob) >= OBVIOUS_MAIA:
        return True
    try:
        board = chess.Board(fen)
    except (ValueError, IndexError):
        return False
    legal = list(board.legal_moves)
    if len(legal) <= 3:
        return True
    if len(legal) > 5:
        return False
    best_san = cands[0]["san"] if cands else ""
    try:
        best = board.parse_san(best_san) if best_san else None
    except ValueError:
        best = None
    if board.is_check() and best is not None and not _is_sacrifice(board, best):
        # 킹 이동·체크 기물 캡처·차단은 합법수 자체가 그 셋뿐이라
        # 체크 국면의 합법수는 전부 단순 회피다. 희생수만 제외한다.
        return True
    avoid = _mate_avoidance_moves(board)
    if len(avoid) == 1 and best is not None and avoid[0] == best:
        return True
    return False


def _hanging_own(board: chess.Board, side: chess.Color) -> int:
    """방어 없이 공격받는 내 논폰 기물 수."""
    enemy = not side
    count = 0
    for sq, piece in board.piece_map().items():
        if piece.color != side or piece.piece_type in (chess.PAWN, chess.KING):
            continue
        if board.is_attacked_by(enemy, sq) and not board.is_attacked_by(side, sq):
            count += 1
    return count


def _move_traits(board: chess.Board, san: str) -> Dict[str, bool]:
    """설명 단순함 판정용 수의 성격 (#237: 한 문장으로 설명 가능한가)."""
    traits = {"simple": False, "hard": False, "fixes_threat": False,
              "capture": False, "check": False}
    try:
        move = board.parse_san(san)
    except ValueError:
        return traits
    side = board.turn
    piece = board.piece_at(move.from_square)
    traits["capture"] = board.is_capture(move)
    traits["check"] = board.gives_check(move)
    hanging_before = _hanging_own(board, side)
    board.push(move)
    try:
        hanging_after = _hanging_own(board, side)
        moved = board.piece_at(move.to_square)
        attacked = bool(moved and board.is_attacked_by(not side, move.to_square))
        defended = bool(moved and board.is_attacked_by(side, move.to_square))
    finally:
        board.pop()
    traits["fixes_threat"] = hanging_after < hanging_before
    # 희생·무방비로 내미는 수는 찾기 어렵고 설명이 복잡하다.
    if _is_sacrifice(board, move) or (attacked and not defended and piece
                                      and _PIECE_VALUE[piece.piece_type] >= 3):
        traits["hard"] = True
    traits["simple"] = bool(
        traits["capture"] or traits["check"] or traits["fixes_threat"]
        or board.is_castling(move)) and not traits["hard"]
    return traits


def choose_learn_move(fen: str, candidates: List[Dict[str, Any]],
                      eval_before: Optional[float] = None,
                      time_control: Any = "") -> Dict[str, Any]:
    """배울 수 1개 선택 (#237). 반환: san/role/reason/grade.

    우선순위: 복잡한 어쩔수 유일수 → Maia 찾기 쉬운 안전수 →
    최선수가 어려운데 단순한 안전 대안이 있으면 그 대안 →
    위협을 직접 고치는 안전수 → 엔진 최선수.
    """
    cands = parse_candidates(candidates)
    if not cands:
        return {"san": "", "role": "", "reason": "", "grade": "unknown"}
    best = cands[0]
    try:
        board = chess.Board(fen)
    except (ValueError, IndexError):
        board = chess.Board()
    graded = []
    for c in cands:
        g = grade_move(cands, c["san"], eval_before, time_control)
        graded.append({**c, "grade": g["grade"], "diff": g["diff"],
                       "traits": _move_traits(board, c["san"])})
    safe = [c for c in graded if c["grade"] in ("best", "good", "safe")]

    def pick(c, role, reason):
        return {"san": c["san"], "role": role, "reason": reason,
                "grade": c["grade"], "rank": c["rank"]}

    if is_forced(cands) and not is_obvious_forced(fen, cands):
        return pick(graded[0], "어쩔수",
                    "안 두면 크게 지는 유일수예요. 위협이 왜 이 수를 "
                    "강제하는지부터 봅니다.")
    maia_safe = [c for c in safe if c.get("maia_prob") is not None
                 and float(c["maia_prob"]) >= 0.35 and c["traits"]["simple"]]
    if maia_safe:
        chosen = max(maia_safe, key=lambda c: float(c["maia_prob"]))
        if chosen["san"] != best["san"]:
            return pick(chosen, "찾기 쉬운 수",
                        "사람이 찾기 쉬운 좋은 수예요. 최선수는 답한 뒤 "
                        "비교로만 봅니다.")
    best_traits = graded[0]["traits"]
    simple_alts = [c for c in safe[1:] if c["traits"]["simple"]]
    if best_traits["hard"] and simple_alts:
        return pick(simple_alts[0], "찾기 쉬운 수",
                    "최선수는 찾기 어려운 수예요. 평가가 가까운 단순한 "
                    "수를 먼저 배웁니다.")
    fixing = [c for c in simple_alts if c["traits"]["fixes_threat"]]
    if fixing and not best_traits["fixes_threat"]:
        return pick(fixing[0], "안전한 수",
                    "실전에서 틀린 원인인 위협을 직접 막는 수예요.")
    return pick(graded[0], "가장 좋은 수", "엔진 최선수가 배울 수예요.")


def detect_threat(fen: str, reply_san: str = "") -> str:
    """국면의 상대 위협 분류: check/mate/capture/none (피드백용)."""
    try:
        board = chess.Board(fen)
    except (ValueError, IndexError):
        return "none"
    if board.is_check():
        return "check"
    side = board.turn
    # 상대 차례로 넘기면 메이트인원이 있는가.
    probe = board.copy(stack=False)
    probe.turn = not side
    probe.ep_square = None
    for move in probe.legal_moves:
        if not probe.gives_check(move):
            continue
        probe.push(move)
        mate = probe.is_checkmate()
        probe.pop()
        if mate:
            return "mate"
    if _hanging_own(board, side) > 0:
        return "capture"
    if reply_san and ("x" in reply_san or "+" in reply_san or "#" in reply_san):
        return "capture" if "x" in reply_san else "check"
    return "none"


def threat_hint(fen: str, reply_san: str = "") -> str:
    threat = detect_threat(fen, reply_san)
    return {
        "check": "힌트 1단계(위협): 지금 체크를 당하고 있어요. 체크를 "
                 "해소하면서 기물을 지키는 수를 찾으세요.",
        "mate": "힌트 1단계(위협): 상대 메이트 위협이 있어요. 메이트를 "
                "막는 칸·기물을 먼저 보세요.",
        "capture": "힌트 1단계(위협): 방어 없이 공격받는 기물이 있어요. "
                   "그 기물을 지키거나 옮기는 수를 찾으세요.",
        "none": "힌트 1단계(위협): 당장 잡히는 기물은 없어요. 상대가 "
                "다음 수에 노릴 칸을 먼저 보세요.",
    }[threat]


def candidate_lines(fen: str, candidates: List[Dict[str, Any]],
                    learn_san: str = "", eval_before: Optional[float] = None,
                    time_control: Any = "") -> List[str]:
    """답한 뒤 펼쳐보는 후보 목록 (#239: 기본 접힘, 역할 라벨+엔진 순위)."""
    lines = []
    for c in parse_candidates(candidates):
        g = grade_move(candidates, c["san"], eval_before, time_control)
        roles = []
        if c["rank"] == 1:
            roles.append("가장 좋은 수")
        if learn_san and c["san"] == learn_san and c["rank"] != 1:
            roles.append("배울 수")
        if g["grade"] == "safe":
            roles.append("안전한 수")
        diff = "" if g["diff"] is None else f", 최선수와 차이 {g['diff']:.2f}폰"
        role = f" ({' · '.join(roles)})" if roles else ""
        lines.append(f"엔진 {c['rank']}순위 {c['san']}{role} — "
                     f"{GRADE_LABELS.get(g['grade'], g['grade'])}{diff}")
    return lines


def success_verdict(cards: List[Dict[str, Any]]) -> str:
    """성공 판정 한 줄: 훈련 정답률이 아니라 실제 대국 기회 대비 패턴
    오류율 변화로 본다. 표본이 부족하면 개선을 단정하지 않는다."""
    strong = [c for c in cards or [] if c.get("strong_sample")]
    enough = [c for c in cards or [] if c.get("enough_sample")]
    improving = [c for c in strong if c.get("direction") == "줄어드는 중"]
    if improving:
        names = ", ".join(c.get("label") or c.get("pattern") or "" for c in improving)
        return (f"성공 판정: 실제 대국에서 {names} 패턴 오류율이 기회 대비 "
                "줄어드는 중이에요 (안정 표본).")
    if enough:
        return ("성공 판정: 실제 대국 기회 대비 패턴 오류율로 보는 중이에요. "
                "아직 줄어든다고 단정할 변화는 없어요.")
    return ("성공 판정: 훈련 정답률이 아니라 실제 대국 기회 대비 패턴 "
            "오류율로 봅니다. 표본이 부족해 아직 판단하지 않아요.")
