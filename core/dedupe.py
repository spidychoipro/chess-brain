"""중복 대국 정리 (#227/#243).

같은 대국이 서로 다른 game_id로 저장된 행을 합친다. 동일성 근거는
같은 Chess.com 숫자 ID, 선수/결과/수순(UCI) 완전 일치, 또는 수순
완전 일치+한쪽 선수 일치다. 마지막 기준은 다운로드 경로마다 결과
표기나 상대 이름이 달라져 모름 중복본이 남는 실기기 사례 때문이다.
수순이 없는 행은 헤더 Link의 ID나 선수/날짜/결과 완전 일치로 본다.
대표 레코드에 분석·카드·학습 기록을 보존하고 중복본만 제거한다.
실행 전에 DB 파일을 백업하므로 되돌릴 수 있다. 가져오기 뒤와
앱 시작 자동 동기화에서 중복이 있을 때만 자동으로 실행하고,
설정 버튼으로도 직접 실행할 수 있다.

같은 실행에서 다운로드 폴더(data/chesscom-downloads와 imported/)의
중복 PGN/ZIP 파일도 정리한다. 크기와 SHA-256 해시가 완전히 같은
파일만 중복으로 보고 대표 파일 하나는 반드시 남기므로, 실제 대국
데이터가 사라지지 않는다.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import chess.pgn

from core import db, utils

DOWNLOAD_FILE_SUFFIXES = {".pgn", ".zip"}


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


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def cleanup_duplicate_download_files(
        downloads_dir: Optional[Path] = None,
        on_progress=None, is_cancelled=None) -> Dict[str, Any]:
    """다운로드 폴더의 해시 동일 PGN/ZIP 중복본을 지운다.

    대표 파일 하나는 남긴다(imported/ 안의 파일을 우선하고, 그다음
    오래된 파일). 심볼릭 링크는 따라가지 않고, 삭제 직전에 크기와
    해시를 다시 확인해 스캔 뒤 바뀐 파일은 건드리지 않는다.
    """
    def note(msg):
        if on_progress:
            on_progress(msg)

    def cancelled():
        return bool(is_cancelled and is_cancelled())

    root = (Path(downloads_dir) if downloads_dir is not None
            else utils.data_dir() / "chesscom-downloads")
    result: Dict[str, Any] = {
        "scanned": 0, "groups": 0, "removed": 0,
        "bytes_removed": 0, "failed": 0, "cancelled": False,
    }
    if not root.is_dir() or root.is_symlink():
        return result

    note("중복 다운로드 파일 찾는 중…")
    by_hash: Dict[tuple, List[dict]] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        # 심볼릭 링크 폴더는 따라가지 않는다.
        dirnames[:] = [d for d in dirnames
                       if not (Path(dirpath) / d).is_symlink()]
        for name in filenames:
            path = Path(dirpath) / name
            if path.suffix.lower() not in DOWNLOAD_FILE_SUFFIXES:
                continue
            if path.is_symlink() or not path.is_file():
                continue
            try:
                stat = path.stat()
                digest = _sha256(path)
            except OSError:
                result["failed"] += 1
                continue
            result["scanned"] += 1
            by_hash.setdefault((stat.st_size, digest), []).append({
                "path": path, "size": stat.st_size,
                "mtime_ns": stat.st_mtime_ns, "digest": digest,
            })

    for (size, digest), entries in by_hash.items():
        if len(entries) < 2:
            continue
        result["groups"] += 1

        def rep_key(entry):
            try:
                rel = entry["path"].relative_to(root)
            except ValueError:
                rel = entry["path"]
            in_imported = 0 if rel.parts[:1] == ("imported",) else 1
            return (in_imported, entry["mtime_ns"], str(entry["path"]))

        entries.sort(key=rep_key)
        representative = entries[0]
        for entry in entries[1:]:
            if cancelled():
                result["cancelled"] = True
                note("중복 다운로드 파일 정리가 중단됐습니다.")
                return result
            path = entry["path"]
            try:
                # 스캔 뒤 파일이 바뀌었거나 대표 파일이 사라졌으면
                # 지우지 않는다.
                rep_path = representative["path"]
                if (path.is_symlink() or rep_path.is_symlink()
                        or not rep_path.is_file()
                        or _sha256(rep_path) != digest):
                    result["failed"] += 1
                    continue
                stat = path.stat()
                if (stat.st_size != size
                        or stat.st_mtime_ns != entry["mtime_ns"]
                        or _sha256(path) != digest):
                    result["failed"] += 1
                    continue
                path.unlink()
            except OSError:
                result["failed"] += 1
                continue
            result["removed"] += 1
            result["bytes_removed"] += size
    if result["removed"]:
        note(f"중복 다운로드 파일 {result['removed']}개 정리")
    return result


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
    # DB 병합이 성공한 뒤에만 다운로드 파일 중복본을 지운다.
    # 파일 정리가 실패해도 이미 끝난 DB 병합을 실패로 만들지 않는다.
    try:
        file_result = cleanup_duplicate_download_files(
            on_progress=on_progress, is_cancelled=is_cancelled)
    except Exception as exc:  # noqa: BLE001
        file_result = {"scanned": 0, "groups": 0, "removed": 0,
                       "bytes_removed": 0, "failed": 1,
                       "cancelled": False, "error": str(exc)}
        note(f"중복 다운로드 파일 정리 실패: {exc}")
    counts = db.game_classification_counts()
    note(f"중복 정리 완료: 그룹 {len(groups)}개, 중복 {removed}판 제거, "
         f"중복 파일 {file_result['removed']}개 제거")
    return {"groups": len(groups), "removed": removed,
            "empty_removed": empty_removed,
            "duplicate_files": file_result,
            "duplicate_files_removed": file_result["removed"],
            "duplicate_files_bytes": file_result["bytes_removed"],
            "backup": backup, "counts": counts}


def auto_merge_if_needed(on_progress=None, is_cancelled=None) -> Dict[str, Any]:
    """중복이 있을 때만 백업 후 자동 정리한다.

    중복이 없으면 백업도 만들지 않고 조용히 끝낸다. 자동 동기화마다
    DB 백업이 쌓이는 것을 막기 위해서다.
    """
    db.init_db()
    conn = db.connect()
    groups = duplicate_groups(conn)
    if not groups:
        return {"groups": 0, "removed": 0, "skipped": True}
    if on_progress:
        on_progress(f"중복 대국 {sum(len(g) - 1 for g in groups)}판 자동 정리 중…")
    result = merge_duplicate_games(
        on_progress=on_progress, is_cancelled=is_cancelled)
    result["skipped"] = False
    return result
