"""중복 대국 정리 (#227/#243).

같은 대국이 서로 다른 game_id로 저장된 행을 합친다. 동일성 근거는
같은 Chess.com 숫자 ID, 선수/결과/수순(UCI) 완전 일치, 또는 수순
완전 일치+한쪽 선수 일치다. 마지막 기준은 다운로드 경로마다 결과
표기나 상대 이름이 달라져 모름 중복본이 남는 실기기 사례 때문이다.
수순이 없는 행은 헤더 Link의 ID나 선수/날짜/결과 완전 일치로 본다.
대표 레코드에 분석·카드·학습 기록을 보존하고 중복본만 제거한다.
실행 전에 DB 파일을 백업하므로 되돌릴 수 있다. 자동 실행하지 않고
사용자가 버튼으로 실행한다.
"""
from __future__ import annotations

import io
import json
import shutil
import time
from typing import Any, Dict, List

import chess.pgn

from core import db


def _fingerprint(row) -> tuple:
    try:
        headers = json.loads(row["headers_json"] or "{}")
    except Exception:
        headers = {}
    game = None
    if row["pgn_text"]:
        try:
            game = chess.pgn.read_game(io.StringIO(row["pgn_text"]))
        except Exception:
            game = None
    if game is None:
        return ()
    moves = tuple(m.uci() for m in game.mainline_moves())
    if not moves:
        return ()
    white = (headers.get("White") or row["white_name"] or "").strip().lower()
    black = (headers.get("Black") or row["black_name"] or "").strip().lower()
    result = (headers.get("Result") or row["result"] or "").strip()
    return (white, black, result, moves)


def _row_keys(row) -> List[tuple]:
    try:
        headers = json.loads(row["headers_json"] or "{}")
    except Exception:
        headers = {}
    keys = []
    cc = (row["chesscom_id"] or "").strip()
    if not cc:
        link = str(headers.get("Link") or "")
        tail = link.rstrip("/").rsplit("/", 1)[-1]
        if tail.isdigit():
            cc = tail
    if cc:
        keys.append(("cc", cc))
    fp = _fingerprint(row)
    if fp:
        white, black, result, moves = fp
        keys.append(("fp", fp))
        # 결과/상대 이름 표기가 경로마다 달라도 수순이 완전히 같고
        # 한쪽 선수가 같으면 같은 대국이다 (모름 중복본 해소).
        if len(moves) >= 2:
            keys.append(("moves-white", white, moves))
            keys.append(("moves-black", black, moves))
    else:
        white = (headers.get("White") or row["white_name"] or "").strip().lower()
        black = (headers.get("Black") or row["black_name"] or "").strip().lower()
        date = (headers.get("Date") or row["played_at"] or "").strip()
        result = (headers.get("Result") or row["result"] or "").strip()
        if white and black and date and result:
            keys.append(("meta", white, black, date, result))
    return keys


def duplicate_groups(conn) -> List[List[Any]]:
    rows = conn.execute("SELECT * FROM games").fetchall()
    parent = {r["game_id"]: r["game_id"] for r in rows}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    seen: Dict[tuple, str] = {}
    for row in rows:
        for key in _row_keys(row):
            if key in seen:
                union(seen[key], row["game_id"])
            else:
                seen[key] = row["game_id"]
    groups: Dict[str, List[Any]] = {}
    for row in rows:
        groups.setdefault(find(row["game_id"]), []).append(row)
    return [g for g in groups.values() if len(g) > 1]


def _score(conn, row) -> tuple:
    gid = row["game_id"]
    learning = conn.execute(
        "SELECT COALESCE(SUM(reviewed+correct+wrong),0) FROM mistakes "
        "WHERE source_game_id=?", (gid,)).fetchone()[0]
    learning += conn.execute(
        "SELECT COALESCE(SUM(correct+wrong),0) FROM problems "
        "WHERE source_game_id=?", (gid,)).fetchone()[0]
    cards = conn.execute(
        "SELECT COUNT(*) FROM mistakes WHERE source_game_id=?",
        (gid,)).fetchone()[0]
    prov = conn.execute(
        "SELECT opponent_type FROM game_classification_provenance "
        "WHERE game_id=?", (gid,)).fetchone()
    explicit = 1 if prov and prov[0] in ("bot", "human") else 0
    return (int(learning or 0), int(cards or 0), explicit,
            int(row["analyzed"] or 0), len(row["pgn_text"] or ""))


def _merge_into(conn, rep_id: str, dup_id: str) -> None:
    # 분류: 대표가 unknown이고 중복본이 명시면 가져온다.
    rep_prov = conn.execute(
        "SELECT opponent_type FROM game_classification_provenance "
        "WHERE game_id=?", (rep_id,)).fetchone()
    dup_prov = conn.execute(
        "SELECT * FROM game_classification_provenance WHERE game_id=?",
        (dup_id,)).fetchone()
    if dup_prov and dup_prov["opponent_type"] in ("bot", "human") and (
            rep_prov is None or rep_prov[0] == "unknown"):
        conn.execute(
            "INSERT INTO game_classification_provenance VALUES (?,?,?,?,?,?,?) "
            "ON CONFLICT(game_id) DO UPDATE SET "
            "opponent_type=excluded.opponent_type, "
            "classification_source=excluded.classification_source, "
            "confidence=excluded.confidence",
            (rep_id, dup_prov["opponent_type"],
             dup_prov["classification_source"], dup_prov["opponent_name"],
             dup_prov["opponent_id"], dup_prov["confidence"],
             dup_prov["observed_at"]))
        conn.execute("UPDATE games SET source=? WHERE game_id=?",
                     (dup_prov["opponent_type"], rep_id))
    # 실수 카드: 같은 국면 카드가 대표에 있으면 학습 기록 많은 쪽을 남긴다.
    for m in conn.execute(
            "SELECT * FROM mistakes WHERE source_game_id=?",
            (dup_id,)).fetchall():
        clash = conn.execute(
            "SELECT * FROM mistakes WHERE source_game_id=? AND fen=? "
            "AND COALESCE(my_san,'')=COALESCE(?,'') "
            "AND COALESCE(ply,0)=COALESCE(?,0)",
            (rep_id, m["fen"], m["my_san"], m["ply"])).fetchone()
        if clash is None:
            conn.execute(
                "UPDATE mistakes SET source_game_id=? WHERE id=?",
                (rep_id, m["id"]))
        else:
            keep, drop = (clash, m)
            if (m["reviewed"] + m["correct"] + m["wrong"]
                    > clash["reviewed"] + clash["correct"] + clash["wrong"]):
                keep, drop = (m, clash)
            conn.execute(
                "UPDATE problems SET mistake_id=? WHERE mistake_id=?",
                (keep["id"], drop["id"]))
            conn.execute(
                "UPDATE training_attempts SET mistake_id=? WHERE mistake_id=?",
                (keep["id"], drop["id"]))
            if drop["id"] == m["id"]:
                conn.execute("DELETE FROM mistakes WHERE id=?", (m["id"],))
            else:
                conn.execute("DELETE FROM mistakes WHERE id=?", (clash["id"],))
                conn.execute(
                    "UPDATE mistakes SET source_game_id=? WHERE id=?",
                    (rep_id, m["id"]))
    # 문제: (fen,target,source) 유니크라 충돌하면 학습 기록을 옮기고 지운다.
    for pr in conn.execute(
            "SELECT * FROM problems WHERE source_game_id=?",
            (dup_id,)).fetchall():
        clash = conn.execute(
            "SELECT * FROM problems WHERE fen=? AND target_san=? AND source=? "
            "AND id != ?", (pr["fen"], pr["target_san"], pr["source"],
                            pr["id"])).fetchone()
        if clash is None:
            conn.execute(
                "UPDATE problems SET source_game_id=? WHERE id=?",
                (rep_id, pr["id"]))
        else:
            conn.execute(
                "UPDATE training_attempts SET problem_id=? WHERE problem_id=?",
                (clash["id"], pr["id"]))
            conn.execute("DELETE FROM problems WHERE id=?", (pr["id"],))
    # 결정: 대표에 없으면 옮기고, 있으면 중복본 것을 지운다.
    rep_decisions = conn.execute(
        "SELECT COUNT(*) FROM decisions WHERE game_id=?",
        (rep_id,)).fetchone()[0]
    if rep_decisions:
        conn.execute("DELETE FROM decisions WHERE game_id=?", (dup_id,))
    else:
        conn.execute("UPDATE decisions SET game_id=? WHERE game_id=?",
                     (rep_id, dup_id))
    for table in ("engine_evaluations", "explorations"):
        conn.execute(f"UPDATE {table} SET game_id=? WHERE game_id=?",
                     (rep_id, dup_id))
    conn.execute(
        "DELETE FROM analysis_audit_queue WHERE game_id=? AND ply IN "
        "(SELECT ply FROM analysis_audit_queue WHERE game_id=?)",
        (dup_id, rep_id))
    conn.execute(
        "UPDATE analysis_audit_queue SET game_id=? WHERE game_id=?",
        (rep_id, dup_id))
    conn.execute(
        "DELETE FROM game_classification_provenance WHERE game_id=?",
        (dup_id,))
    conn.execute("DELETE FROM games WHERE game_id=?", (dup_id,))


def merge_duplicate_games(on_progress=None, is_cancelled=None) -> Dict[str, Any]:
    """중복 그룹을 합치고 결과 요약을 돌려준다. 실행 전 DB 백업.

    UI 워커(PipelineWorker)가 on_progress/is_cancelled를 넘기므로
    다른 파이프라인 함수와 같은 시그니처를 받는다. 진행은 문자열
    또는 {done,total,message} dict로 흘려보낸다.
    """
    def note(msg):
        if on_progress:
            on_progress(msg)

    def cancelled():
        return bool(is_cancelled and is_cancelled())

    db.init_db()
    path = db.db_path()
    backup = ""
    if path.exists():
        note("중복 정리 전 DB 백업 중…")
        db.close_pooled()
        stamp = time.strftime("%Y%m%d-%H%M%S")
        dest = path.with_name(f"app-before-dedupe-{stamp}.db")
        shutil.copy2(path, dest)
        backup = str(dest)
    conn = db.connect()
    # 신원 없는 빈 껍데기 행도 함께 정리한다 (백업 뒤라 되돌릴 수 있다).
    empty_removed = db.purge_empty_game_shells(conn)
    conn.commit()
    if empty_removed:
        note(f"빈 대국 행 {empty_removed}개 정리")
    note("중복 대국 찾는 중…")
    groups = duplicate_groups(conn)
    removed = 0
    try:
        for i, group in enumerate(groups, 1):
            if cancelled():
                raise InterruptedError("중복 대국 정리가 중단되었습니다.")
            rep = max(group, key=lambda r: _score(conn, r))
            for row in group:
                if row["game_id"] == rep["game_id"]:
                    continue
                _merge_into(conn, rep["game_id"], row["game_id"])
                removed += 1
            if on_progress:
                on_progress({
                    "done": i, "total": len(groups),
                    "message": f"중복 그룹 합치는 중 {i}/{len(groups)}",
                })
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    counts = db.game_classification_counts()
    note(f"중복 정리 완료: 그룹 {len(groups)}개, 중복 {removed}판 제거")
    return {"groups": len(groups), "removed": removed,
            "empty_removed": empty_removed,
            "backup": backup, "counts": counts}
