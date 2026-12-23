"""Glue: Drive/local PGN -> problems, and Stockfish -> mistakes.

Kept separate from the UI so the whole pipeline can be exercised from a
plain script (handy for testing without launching Qt).
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional

import chess

from core import config as cfg_mod
from core import curriculum, db, drive, engine as engine_mod, jobs, limits, parser

Progress = Optional[Callable[[str], None]]


def _note(on_progress: Progress, msg: str) -> None:
    if on_progress:
        on_progress(msg)


def _count(on_progress: Progress, done: int, total: int, msg: str) -> None:
    """숫자 진행률이 필요한 단계에서 쓴다. worker가 이 dict를 시그널로 바꾼다."""
    if on_progress:
        on_progress({"done": done, "total": total, "message": msg})


def _check_cancelled(is_cancelled) -> None:
    if is_cancelled and is_cancelled():
        raise InterruptedError("작업이 중단되었습니다.")


def _user_settings(cfg: Dict[str, Any]):
    username = cfg_mod.get(cfg, "chesscom.username", "") or ""
    fallback = cfg_mod.get(cfg, "chesscom.fallback_color", "white") or "white"
    return username, fallback


def order_analysis_queue(pending, recent_full_games=500, old_sample_games=500):
    """대규모 백로그 분석 순서 (#214).

    depth를 낮추면 같은 약점 통계 안에 서로 다른 측정 기준이 섞인다.
    그래서 오래된 대국도 설정 depth 그대로 분석하되, 최근 대국 전수
    다음에는 오래된 대국을 소스별로 비례 배분하고 각 소스 안에서
    시간순으로 고르게 뽑은 층화 표본을 먼저 둔다. 나머지는 그 뒤에
    최근순으로 남아 다음 실행에서 이어서 분석된다. 표본에 들지 못한
    대국은 분석 완료로 표시되지 않는다.
    """
    pending = list(pending or [])
    recent_n = max(0, int(recent_full_games or 0))
    sample_n = max(0, int(old_sample_games or 0))
    if len(pending) <= recent_n + sample_n or sample_n == 0:
        return [{**g, "_analysis_tier": "recent" if i < recent_n else "rest"}
                for i, g in enumerate(pending)]
    recent, rest = pending[:recent_n], pending[recent_n:]
    by_source = {}
    for g in rest:
        by_source.setdefault(g.get("source") or "", []).append(g)
    # 소스별 비례 배분(최대 나머지법), 각 소스 안에서는 시간순 균등 간격.
    quotas = {}
    remainders = []
    for source, games in by_source.items():
        exact = sample_n * len(games) / len(rest)
        quotas[source] = int(exact)
        remainders.append((exact - int(exact), source))
    for _, source in sorted(remainders, reverse=True)[:sample_n - sum(quotas.values())]:
        quotas[source] += 1
    sampled_ids = set()
    sampled = []
    for source, games in by_source.items():
        k = min(quotas.get(source, 0), len(games))
        if not k:
            continue
        idx = sorted({(i * len(games)) // k for i in range(k)})
        # 중복 제거로 모자라면 빈 자리부터 채운다.
        j = 0
        while len(idx) < k and j < len(games):
            if j not in idx:
                idx.append(j)
            j += 1
        for i in sorted(idx)[:k]:
            sampled.append(games[i])
            sampled_ids.add(games[i]["game_id"])
    sampled.sort(key=lambda g: (str(g.get("played_at") or ""), str(g.get("game_id") or "")),
                 reverse=True)
    tail = [g for g in rest if g["game_id"] not in sampled_ids]
    return ([{**g, "_analysis_tier": "recent"} for g in recent]
            + [{**g, "_analysis_tier": "old_sample"} for g in sampled]
            + [{**g, "_analysis_tier": "rest"} for g in tail])


def _fill_missing_replies_with(sf, on_progress: Progress = None, limit: int = 500) -> int:
    """옛 실수의 '상대 응수'를 채운다(재분석 없이 엔진만 다시 돌림).

    국면이 이미 끝난 경우는 응수가 없으니 '-' 로 표시해 두 번 일하지 않게 한다.
    """
    rows = db.mistakes_missing_reply(limit=limit)
    if not rows:
        return 0
    _note(on_progress, f"상대 응수 채우는 중: {len(rows)}개")
    filled = 0
    for i, r in enumerate(rows, 1):
        _count(on_progress, i, len(rows), f"상대 응수 채우는 중 {i}/{len(rows)}")
        try:
            b = chess.Board(r["fen"])
            b.push(b.parse_san(r["my_san"]))
        except Exception:  # noqa: BLE001
            db.set_mistake_reply(r["id"], "-")
            continue
        if b.is_game_over():
            db.set_mistake_reply(r["id"], "-")
            continue
        try:
            rep = sf.best_move(b).get("best_san") or "-"
        except Exception:  # noqa: BLE001
            rep = "-"
        db.set_mistake_reply(r["id"], rep)
        filled += 1
    _note(on_progress, f"상대 응수 {filled}개 채움")
    return filled


def fill_missing_replies(cfg: Dict[str, Any], on_progress: Progress = None) -> int:
    """새로 분석할 게임이 없어도 '실수 분석' 버튼이 응수를 채우게 한다."""
    sf_path = engine_mod.resolve_engine_path(cfg_mod.get(cfg, "stockfish.path", ""))
    if not engine_mod.engine_available(sf_path):
        return 0
    depth = max(4, min(16, int(cfg_mod.get(cfg, "stockfish.depth", 12) or 12)))
    threads = int(cfg_mod.get(cfg, "stockfish.threads", 0) or 0)
    hash_mb = int(cfg_mod.get(cfg, "stockfish.hash_mb", 256) or 256)
    with engine_mod.Stockfish(
        sf_path, depth, threads=threads or None, hash_mb=hash_mb
    ) as sf:
        return _fill_missing_replies_with(sf, on_progress)


def _is_chesscom_game(headers) -> bool:
    values = {str(k).lower(): str(v or "") for k, v in dict(headers).items()}
    return bool(values.get("link")) or "/game/" in values.get("site", "").lower()


def classify_chesscom_link(headers) -> str:
    """공식 전체 다운로드 PGN을 Link 근거로 분류한다 (#227).

    ``game/computer``는 봇, ``game/live``·``game/daily``는 사람이다.
    그 밖의 링크/링크 없음은 추측하지 않고 unknown으로 둔다 (#225).
    """
    values = {str(k).lower(): str(v or "") for k, v in dict(headers).items()}
    link = (values.get("link") or values.get("site") or "").lower()
    if "/game/coach/" in link:
        return "coach"
    if "/game/computer/" in link or "/game/bot/" in link:
        return "bot"
    if "/game/live/" in link or "/game/daily/" in link:
        return "human"
    # 공식 아카이브 PGN에는 Link가 없는 경우가 있다. Event
    # "Vs. Computer"는 봇 근거로 쓰지만, "Live Chess"는 사람 근거로
    # 쓰지 않는다: 2026-12-21 실기기에서 전체 다운로드 후 사람만
    # 374->623으로 늘고 봇은 0으로 남아, 아카이브 Event가 봇/사람을
    # 구분하지 못함이 확인됐다. 사람/봇 확정은 Link나 봇 탭처럼
    # 출처가 명시된 경로로만 한다.
    event = (values.get("event") or "").strip().lower()
    if "computer" in event or event in ("vs bot", "bot chess"):
        return "bot"
    return "unknown"


def _remember_excluded(game, reason: str = "", gid: str = "", legacy: str = "") -> None:
    """Chess.com 링크가 있는 변종은 헤더가 바뀌어도 다시 들이지 않는다."""
    try:
        if _is_chesscom_game(game.headers):
            db.mark_excluded_game(gid or parser.game_id(game), reason)
            db.mark_excluded_game(legacy or parser.legacy_game_id(game), reason)
    except Exception:
        pass


def purge_existing_variant_games(on_progress: Progress = None) -> int:
    """원본 파일이 사라진 기존 변종도 DB에서 일괄 정리한다 (#188)."""
    db.init_db()
    purged = 0
    for row in db.list_games_for_variant_audit():
        headers = {}
        try:
            headers = json.loads(row.get("headers_json") or "{}")
        except Exception:
            headers = {}
        variant = not parser.is_standard_headers(headers) if headers else False
        game = None
        pgn_text = row.get("pgn_text") or ""
        # 헤더가 표준으로 확정되면 PGN을 다시 파싱해도 판정이 바뀌지 않는다.
        # 헤더가 없거나 변종일 때만 파싱한다 (#203, #188 동작 유지).
        if pgn_text and (variant or not headers):
            try:
                game = next(parser.iter_games(pgn_text), None)
            except Exception:
                game = None
            if game is not None and not parser.is_standard_game(game):
                variant = True
        if not variant:
            continue
        reason = ""
        if game is not None:
            reason = parser.variant_name(game)
            _remember_excluded(game, reason)
        elif _is_chesscom_game(headers):
            db.mark_excluded_game(row["game_id"], reason)
        if db.delete_game_cascade(row["game_id"]):
            purged += 1
    if purged:
        _note(on_progress, f"기존 변종 대국 {purged}개 정리")
    return purged


def _headers_match_user(headers, username: str) -> bool:
    """빠른 건너뛰기에서도 아이디 검증을 유지한다 (#209)."""
    if not username:
        return True
    name = username.strip().lower()
    return name in {
        (headers.get("White") or "").strip().lower(),
        (headers.get("Black") or "").strip().lower(),
    }


def _opponent_name(headers, username: str) -> str:
    white = (headers.get("White") or "").strip()
    black = (headers.get("Black") or "").strip()
    name = (username or "").strip().lower()
    if name and white.lower() == name:
        return black
    if name and black.lower() == name:
        return white
    return ""


def _is_empty_game_chunk(game) -> bool:
    """수순도 신원 헤더도 없는 빈 PGN 덩어리인지 판정한다.

    선수/날짜/링크가 있는 0수 대국(중단 대국 등)은 실제 대국이므로
    False다. python-chess 기본값('?', '????.??.??', '*')과 명시적
    빈 문자열은 신원이 없는 것으로 본다.
    """
    try:
        if next(iter(game.mainline_moves()), None) is not None:
            return False
    except Exception:
        return False
    headers = game.headers

    def blank(key, *defaults):
        return (headers.get(key) or "").strip() in ("",) + defaults

    return (
        blank("White", "?")
        and blank("Black", "?")
        and blank("Result", "*")
        and blank("Date", "????.??.??")
        and blank("UTCDate", "????.??.??")
        and not (headers.get("Link") or "").strip()
        and "/game/" not in (headers.get("Site") or "").lower()
    )


def ingest_pgn_text(
    pgn_text: str,
    source: str,
    cfg: Dict[str, Any],
    file_id: Optional[str] = None,
    modified_time: Optional[str] = None,
    on_progress: Progress = None,
    is_cancelled=None,
    purge_variants: bool = True,
    known_canonical=None,
    known_excluded=None,
    opponent_type: Optional[str] = None,
    classification_source: str = "",
    classification_confidence: Optional[float] = None,
    trusted_official: bool = False,
) -> Dict[str, int]:
    """Parse one PGN blob and store its user lines as line problems.

    ``purge_variants=False``는 동기화 단위 호출자가 이미 한 번 정리한
    경우다. 파일마다 전체 DB를 다시 훑지 않는다 (#203).

    ``trusted_official=True``는 공식 다운로드/API처럼 출처가 확인된
    경로만 쓴다. 가져온 파일(로컬/드라이브/수동 가져오기)은 Link를
    위조해 기존 대국을 변종으로 몰아 삭제하거나 제외 기록으로
    오염시킬 수 있으므로, 변종 판정 시 건너뛰기만 하고 기존 대국
    삭제·제외 기록은 하지 않는다.
    """
    limits.check_pgn_text_size(pgn_text)
    db.init_db()
    username, fallback = _user_settings(cfg)
    # 게임마다 SQLite 연결을 새로 열지 않도록 ID 집합을 한 번만 읽는다 (#209).
    if known_canonical is None:
        try:
            known_canonical = db.canonical_game_ids()
        except Exception:
            known_canonical = set()
    if known_excluded is None:
        try:
            known_excluded = db.excluded_game_ids()
        except Exception:
            known_excluded = set()
    # #225: 분류는 가져오는 시점 근거로 박제한다. 불명확하면 unknown이며
    # human으로 기본값을 넣지 않는다 (분석 버킷 source는 기존 동작 유지).
    # opponent_type="auto_link": 공식 전체 다운로드처럼 한 파일에 봇/사람이
    # 섞인 경우 게임마다 Link로 분류한다 (#227).
    auto_link = opponent_type == "auto_link"
    if not auto_link and opponent_type not in ("bot", "human", "coach", "unknown"):
        opponent_type = source if source in ("bot", "human") else "unknown"
    if not classification_source:
        classification_source = "ingest:source-arg"
    if classification_confidence is None:
        classification_confidence = 0.0 if opponent_type == "unknown" else 0.8
    try:
        known_classifications = db.game_classifications()
    except Exception:
        known_classifications = {}
    try:
        known_chesscom = db.game_ids_by_chesscom_id()
    except Exception:
        known_chesscom = {}
    # Link 없는 공식 다운로드 PGN은 해시 ID가 API로 받은 같은 대국과
    # 달라 중복 행이 생겼다 (확보 730 > 전체 450). auto_link에서는
    # 선수/결과가 같은 기존 대국과 수순(UCI)이 완전히 같으면 같은
    # 대국으로 합쳐 분류만 해소한다.
    fingerprint_candidates = {}
    if auto_link or opponent_type in ("bot", "human", "coach"):
        try:
            for row in db.game_identity_candidates():
                try:
                    h = json.loads(row.get("headers_json") or "{}")
                except Exception:
                    h = {}
                key = ((h.get("White") or "").strip().lower(),
                       (h.get("Black") or "").strip().lower(),
                       (h.get("Result") or "").strip())
                fingerprint_candidates.setdefault(key, []).append(row)
        except Exception:
            fingerprint_candidates = {}

    def _fingerprint_match(game):
        if not fingerprint_candidates:
            return ""
        h = game.headers
        key = ((h.get("White") or "").strip().lower(),
               (h.get("Black") or "").strip().lower(),
               (h.get("Result") or "").strip())
        moves = [m.uci() for m in game.mainline_moves()]
        if not moves:
            return ""
        for row in fingerprint_candidates.get(key, []):
            try:
                existing = chess.pgn.read_game(
                    io.StringIO(row.get("pgn_text") or ""))
            except Exception:
                existing = None
            if existing is None:
                continue
            if [m.uci() for m in existing.mainline_moves()] == moves:
                return row["game_id"]
        return ""

    def _effective(headers):
        if auto_link:
            kind = classify_chesscom_link(headers)
            # games.source CHECK는 bot/human뿐이라 unknown을 그대로 넣으면
            # 저장 실패로 전체 다운로드가 완료되지 못한다. 분석 버킷은
            # human으로 두되 provenance는 unknown으로 박제한다 (#225).
            # 코치는 분류만 분리하고 분석 버킷은 기존처럼 bot이다.
            bucket = {"bot": "bot", "coach": "bot",
                      "human": "human"}.get(kind, "human")
            return kind, bucket
        return opponent_type, source

    def _record_classification(gid, headers):
        kind, _src = _effective(headers)
        existing = known_classifications.get(gid)
        # 봇 탭처럼 출처 자체가 분류 근거인 경로는 Event 기반 오분류를
        # 바로잡을 수 있다. 그 외 명시 분류는 불변이다 (#225).
        # 코치 탭은 사람/봇 어느 쪽도 아니라는 명시 근거라, 예전
        # 오분류가 있어도 unknown으로 바로잡는다.
        force = (":tab" in classification_source
                 and kind in ("bot", "human", "coach"))
        if existing in ("bot", "human", "coach") and not force:
            return
        if existing == "unknown" and kind == "unknown" and not force:
            return
        try:
            if db.record_game_classification(
                gid, kind, classification_source,
                opponent_name=_opponent_name(headers, username),
                # opponent_id: PGN 헤더에는 상대 계정 ID가 없어 비워 둔다.
                confidence=(classification_confidence if force else
                            0.0 if kind == "unknown"
                            else classification_confidence),
                force=force,
            ):
                known_classifications[gid] = kind
        except Exception:
            pass

    stats = {"games": 0, "new_games": 0, "lines": 0, "problems": 0,
             "skipped": 0, "skipped_variant": 0, "purged_variant": 0, "errors": 0,
             "bot_games": 0, "human_games": 0, "coach_games": 0, "unknown_games": 0}
    if purge_variants:
        stats["purged_variant"] = purge_existing_variant_games(on_progress)

    # 한 게임이 깨졌다고 파일 전체(그리고 뒤의 모든 파일)가 멈추면 안 된다.
    # 게임마다 에러를 격리해서 건너뛰고 나머지는 계속 읽는다.
    stream = io.StringIO(pgn_text)
    seen_games = 0
    while True:
        _check_cancelled(is_cancelled)
        if seen_games >= limits.MAX_GAMES_PER_INGEST:
            stats["errors"] += 1
            _note(on_progress,
                  f"대국 수가 상한({limits.MAX_GAMES_PER_INGEST}판)을 "
                  "넘어 나머지를 건너뜁니다.")
            break
        # 빠른 건너뛰기 (#209): 헤더만 먼저 읽어, Chess.com Link로 ID가
        # 확정되고 이미 처리 완료된 표준 대국이면 본문(SAN) 파싱 없이 넘긴다.
        # 전체 확인에서 집계 PGN이 다시 쓰이면 대부분이 이 경우다.
        pos = stream.tell()
        try:
            headers_only = chess.pgn.read_game(stream, Visitor=chess.pgn.HeadersBuilder)
        except Exception:
            headers_only = None
            stream.seek(pos)
        if headers_only is not None:
            fast_gid = parser.game_id_from_headers(headers_only)
            _cc = parser.chesscom_id_from_headers(headers_only)
            if _cc and _cc in known_chesscom:
                fast_gid = known_chesscom[_cc]
            if (
                fast_gid
                and fast_gid in known_canonical
                and fast_gid not in known_excluded
                and parser.is_standard_headers(headers_only)
                and _headers_match_user(headers_only, username)
            ):
                seen_games += 1
                stats["games"] += 1
                stats[_effective(headers_only)[0] + "_games"] += 1
                _record_classification(fast_gid, headers_only)
                continue
            stream.seek(pos)
        try:
            game = chess.pgn.read_game(stream)
        except Exception as exc:
            stats["errors"] += 1
            _note(on_progress, f"PGN 읽기 오류: {exc}")
            break
        if game is None:
            break
        seen_games += 1
        if not limits.header_shape_ok(game.headers):
            stats["errors"] += 1
            _note(on_progress, "헤더가 너무 커서 대국을 건너뜁니다.")
            continue
        # 게임 ID는 게임당 한 번만 계산해 재사용한다 (#203).
        gid = parser.game_id(game)
        legacy = parser.legacy_game_id(game)
        _cc_id = parser.chesscom_id_from_headers(game.headers)
        if _cc_id and _cc_id in known_chesscom:
            # 같은 Chess.com 대국이라도 날짜 등 헤더 표기가 달라
            # 해시 ID가 바뀌면 중복 행이 생겼다. 숫자 ID로 합친다.
            gid = known_chesscom[_cc_id]
        elif gid not in known_canonical:
            matched = _fingerprint_match(game)
            if matched:
                gid = matched
        excluded = gid in known_excluded or (
            legacy != gid and legacy in known_excluded
        )
        if excluded or not parser.is_standard_game(game):
            stats["games"] += 1
            stats["skipped_variant"] += 1
            if trusted_official:
                _remember_excluded(game, parser.variant_name(game), gid, legacy)
                # DB에 실제로 기록되는 Chess.com 게임만 제외 집합에 넣는다.
                # Link 없는 게임은 legacy ID가 서로 겹칠 수 있다 (#209).
                if _is_chesscom_game(game.headers):
                    known_excluded.add(gid)
                    known_excluded.add(legacy)
                known_canonical.discard(gid)
                known_canonical.discard(legacy)
                # 예전에 들어간 변종이면 파생 데이터까지 정리한다.
                # 공식 출처일 때만: 가져온 파일의 위조 Link로는
                # 기존 대국을 지울 수 없다.
                try:
                    if db.delete_game_cascade(gid):
                        stats["purged_variant"] += 1
                    if legacy != gid and db.delete_game_cascade(legacy):
                        stats["purged_variant"] += 1
                except Exception:
                    pass
            _note(on_progress, f"변종 대국 건너뜀: {parser.variant_name(game) or '비표준 배치'}")
            continue
        if game.errors:
            stats["errors"] += 1
            _note(on_progress, f"잘못된 PGN 건너뜀: {game.errors[0]}")
            continue
        if _is_empty_game_chunk(game):
            # 수순도 신원 헤더도 없는 빈 덩어리(파일 끝 쓰레기, 빈
            # 헤더만 있는 항목)는 대국이 아니다. 저장하면 선수/결과가
            # 빈 껍데기 행이 되어 확보 수를 부풀린다 (실기기 모름 8행).
            stats["skipped"] += 1
            _note(on_progress, "빈 PGN 항목 건너뜀")
            continue
        stats["games"] += 1
        _kind, eff_source = _effective(game.headers)
        stats[_kind + "_games"] += 1
        try:
            # Validate ownership before marking a game processed.
            color = parser.user_color(game, username, fallback)
            if gid in known_canonical:
                _record_classification(gid, game.headers)
                continue  # 이미 처리된 게임: 추출/DB 쓰기 전에 건너뜀 (#171)
            if sum(1 for _ in game.mainline_moves()) > limits.MAX_PLIES_PER_GAME:
                stats["errors"] += 1
                _note(on_progress, "수순이 너무 길어 대국을 건너뜁니다.")
                continue
            # 추출은 한 번만 하고 마이그레이션/결정/문제에 재사용한다 (#203).
            decision_lines = parser.extract_user_lines(
                game,
                source=eff_source,
                username=username,
                fallback_color=fallback,
                min_ply=1,
                game_id_value=gid,
            )
            if gid != legacy:
                db.migrate_game_identity(
                    legacy, gid,
                    {(ln.fen_before, ln.san, ln.ply) for ln in decision_lines},
                )
            headers = dict(game.headers)
            try:
                pgn_one = str(game)
            except Exception:  # noqa: BLE001
                pgn_one = ""
            db.upsert_game(
                gid,
                eff_source,
                file_id,
                modified_time,
                pgn_text=pgn_one,
                headers=headers,
            )
            _record_classification(gid, headers)
            if _cc_id:
                known_chesscom[_cc_id] = gid
            known_canonical.add(gid)
            lines = [ln for ln in decision_lines if ln.ply >= 2]
            side_map = {chess.WHITE: "white", chess.BLACK: "black"}
            # 타임스탬프는 게임 단위 값이라 한 번만 계산한다 (#203).
            created_at = db.parse_game_timestamp(headers)
            if created_at is None:
                from core.utils import now_ts as _now_ts
                created_at = _now_ts()
            decisions = [
                {
                    "ply": ln.ply,
                    "side": side_map.get(color, "white"),
                    "move_san": ln.san,
                    "fen_before": ln.fen_before,
                    "source": ln.source,
                    "created_at": created_at,
                    "clock_seconds": ln.clock_seconds,
                    "phase": ln.phase,
                }
                for ln in decision_lines
            ]
            db.replace_decisions(gid, decisions)
            from core import opportunities
            opportunities.backfill_decision_labels(gid)
            if db.is_game_processed(gid):
                continue
            stats["new_games"] += 1
            made = len(lines)
            stats["lines"] += made
            # 문제는 연결/커밋 1번으로 배치 저장한다 (#203).
            stats["problems"] += db.add_problems_batch([
                {
                    "fen": ln.fen_before,
                    "context_sans": ln.context_sans,
                    "target_san": ln.san,
                    "source_game_id": gid,
                    "source": eff_source,
                    "ply": ln.ply,
                    "origin": "line",
                }
                for ln in lines
            ])
            if made == 0:
                stats["skipped"] += 1
                _note(on_progress, f"내 수가 없어 보류: {gid} (아이디/색 확인 필요)")
            else:
                db.mark_game_processed(gid)
                known_canonical.add(gid)
        except InterruptedError:
            raise
        except Exception as exc:
            stats["errors"] += 1
            _note(on_progress, f"게임 건너뜀: {exc}")
            continue
    return stats


def import_local_file(
    path: str,
    source: str,
    cfg: Dict[str, Any],
    on_progress: Progress = None,
    is_cancelled=None,
) -> Dict[str, int]:
    _check_cancelled(is_cancelled)
    _note(on_progress, f"읽는 중: {os.path.basename(path)}")
    text = limits.read_file_text_capped(path, label="PGN 파일")
    # 로컬 파일은 파일 경로 자체를 식별자로 쓴다.
    explicit = drive.classify_source(path.replace("\\", "/").split("/"))
    return ingest_pgn_text(
        text,
        source,
        cfg,
        file_id="local:" + os.path.abspath(path),
        modified_time=str(int(os.path.getmtime(path))),
        on_progress=on_progress,
        is_cancelled=is_cancelled,
        opponent_type=explicit or "unknown",
        classification_source="folder:" + os.path.dirname(os.path.abspath(path)),
        classification_confidence=0.9 if explicit else 0.0,
    )


def _sync_local_folder_impl(
    cfg: Dict[str, Any],
    on_progress: Progress = None,
    is_cancelled=None,
) -> Dict[str, int]:
    """Scan a local folder and ingest every .pgn under it.

    This is the *no-Google, no-cost* path: the user keeps PGNs in a local
    folder with Bot/Human subfolders, and source is derived from those
    folder names (same classifier the Drive path uses).
    """
    db.init_db()
    root = cfg_mod.get(cfg, "local.pgn_folder", "") or ""
    if not root or not os.path.isdir(root):
        raise ValueError(
            "로컬 PGN 폴더를 찾을 수 없습니다: "
            f"{root or '(비어 있음)'}\n"
            "설정에서 실제 폴더를 고르세요. 드라이브 문자(예: X:)를 쓴다면 "
            "WinFsp 설치 후 '드라이브 마운트'가 붙어 있어야 그 드라이브가 보인다."
        )

    _note(on_progress, f"스캔 중: {root}")
    pgn_files = []
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            if name.lower().endswith(".pgn"):
                pgn_files.append(os.path.join(dirpath, name))
    pgn_files.sort()

    empty = {"files": 0, "games": 0, "new_games": 0, "lines": 0, "problems": 0,
             "skipped": 0, "skipped_variant": 0, "purged_variant": 0,
             "skipped_files": 0, "errors": 0}
    if not pgn_files:
        empty["purged_variant"] = purge_existing_variant_games(on_progress)
        _note(on_progress, "찾은 .pgn 파일이 없습니다.")
        return empty

    _note(on_progress, f".pgn {len(pgn_files)}개 발견")
    total = dict(empty)
    # 파일/게임마다 DB 연결을 열지 않도록 한 번만 읽는다 (#209).
    try:
        signatures = db.import_file_signatures()
    except Exception:
        signatures = {}
    try:
        known_canonical = db.canonical_game_ids()
    except Exception:
        known_canonical = set()
    try:
        known_excluded = db.excluded_game_ids()
    except Exception:
        known_excluded = set()
    pending_marks: Dict[str, str] = {}
    # 변종 정리는 동기화당 한 번만, 그것도 바뀐 파일이 있을 때만 한다 (#203).
    purged_once = False
    started = time.monotonic()
    username, fallback = _user_settings(cfg)
    for i, path in enumerate(pgn_files, 1):
        _check_cancelled(is_cancelled)
        # 파일마다 UI 콜백을 보내면 전체 확인에서 그 자체가 병목이 된다 (#209).
        if i == 1 or i == len(pgn_files) or i % 25 == 0:
            _count(on_progress, i, len(pgn_files), f"PGN 읽는 중 {i}/{len(pgn_files)}")
        rel = os.path.relpath(path, root)
        parts = rel.split(os.sep)
        explicit_src = (
            drive.classify_source(parts[:-1])
            or drive.classify_source(parts)
        )
        src = explicit_src or "human"  # 분석 버킷 기본값; provenance는 unknown (#225)
        file_id = "local:" + os.path.abspath(path)
        try:
            st = os.stat(path)
            signature = f"{st.st_mtime_ns}:{st.st_size}:{src}:{username}:{fallback}"
            if signatures.get(file_id) == signature:
                total["skipped_files"] += 1
                continue
            text = limits.read_file_text_capped(path, label="PGN 파일")
            if not purged_once:
                total["purged_variant"] += purge_existing_variant_games(on_progress)
                purged_once = True
            stats = ingest_pgn_text(
                text, src, cfg, file_id=file_id,
                modified_time=str(int(st.st_mtime)),
                on_progress=on_progress, is_cancelled=is_cancelled,
                purge_variants=False,
                known_canonical=known_canonical,
                known_excluded=known_excluded,
                opponent_type=explicit_src or "unknown",
                classification_source="folder:" + "/".join(parts[:-1]),
                classification_confidence=0.9 if explicit_src else 0.0,
            )
            # 오류가 있으면 다음에 다시 시도할 수 있게 지문을 남기지 않는다.
            # 지문 기록은 끝에 한 번에 커밋한다. 중간에 취소돼도 지문이
            # 안 남아 다음에 다시 읽으므로 안전하다 (#209).
            if not stats.get("errors"):
                pending_marks[file_id] = signature
                signatures[file_id] = signature
        except InterruptedError:
            raise
        except Exception as exc:
            total["errors"] += 1
            _note(on_progress, f"파일 건너뜀 {os.path.basename(path)}: {exc}")
            continue
        for k in total:
            total[k] += stats.get(k, 0)
        total["files"] += 1
    try:
        db.mark_import_files(pending_marks)
    except Exception:
        pass
    elapsed = time.monotonic() - started
    _note(on_progress, f"동기화 완료 ({elapsed:.1f}초, 변경 없는 파일 {total['skipped_files']}개 건너뜀): {total}")
    return total



def sync_local_folder(cfg, on_progress=None, is_cancelled=None):
    """동기화 잠금 하에 로컬 스캔 (자동 동기화와 중복 실행 방지, #211)."""
    with jobs.named_job("sync", "로컬 동기화"):
        return _sync_local_folder_impl(cfg, on_progress, is_cancelled=is_cancelled)


def sync_drive(cfg: Dict[str, Any], on_progress: Progress = None, is_cancelled=None) -> Dict[str, int]:
    """Read the configured parent folder and ingest every .pgn found."""
    db.init_db()
    parent = cfg_mod.get(cfg, "google_drive.parent_folder_id", "")
    if not parent:
        raise ValueError("설정에서 구글드라이브 부모 폴더를 먼저 지정하세요.")
    service = drive.build_service()
    parent_id = drive.resolve_folder_id(service, parent)

    _note(on_progress, "드라이브에서 .pgn 찾는 중...")
    files = drive.list_pgn_files(service, parent_id)
    _note(on_progress, f"{len(files)}개 PGN 발견")

    total = {"files": len(files), "games": 0, "new_games": 0, "lines": 0, "problems": 0,
             "skipped": 0, "skipped_variant": 0, "purged_variant": 0, "errors": 0}
    total["purged_variant"] = purge_existing_variant_games(on_progress)
    for i, f in enumerate(files, 1):
        _check_cancelled(is_cancelled)
        source = f.source or "human"
        if f.source is None:
            _note(on_progress, f"[분류불명→unknown 기록] {'/'.join(f.path_parts)}/{f.name}")
        _note(on_progress, f"({i}/{len(files)}) {f.name} [{source}]")
        text = drive.read_text(service, f.file_id)
        s = ingest_pgn_text(
            text,
            source,
            cfg,
            file_id=f.file_id,
            modified_time=f.modified_time,
            on_progress=on_progress, is_cancelled=is_cancelled,
            purge_variants=False,
            opponent_type=f.source or "unknown",
            classification_source="drive-folder:" + "/".join(f.path_parts),
            classification_confidence=0.9 if f.source else 0.0,
        )
        for k in ("games", "new_games", "lines", "problems", "skipped", "skipped_variant", "purged_variant", "errors"):
            total[k] += s.get(k, 0)
    _note(on_progress, f"완료: 새 게임 {total['new_games']} / 문제 {total['problems']}")
    return total


def pull_drive_to_local(cfg: Dict[str, Any], on_progress: Progress = None, is_cancelled=None) -> Dict[str, int]:
    """드라이브 부모 폴더의 .pgn 을 로컬 PGN 폴더로 내려받고, 이어서 로컬 동기화한다.

    "드라이브 링크를 넣으면 그걸 로컬로 가져와서 쓴다" 는 경로. 로컬 폴더에
    하위 구조(Bot / Human)를 그대로 만들어 저장하므로 이후에는 로컬 동기화만
    돌려도 된다. 접근은 API 키(링크 공유 폴더) 또는 구글 인증(OAuth) 아무거나.
    """
    db.init_db()
    root = cfg_mod.get(cfg, "local.pgn_folder", "") or ""
    if not root:
        raise ValueError(
            "먼저 '로컬 PGN 폴더'를 지정하세요. 내려받은 PGN 을 여기에 저장합니다."
        )
    os.makedirs(root, exist_ok=True)

    parent = cfg_mod.get(cfg, "google_drive.parent_folder_id", "")
    if not parent:
        raise ValueError("설정에서 구글드라이브 부모 폴더를 먼저 지정하세요.")

    service = drive.build_service()
    if service is None:
        raise ValueError(
            "드라이브 접근 자격이 없습니다. 'API 키' 를 넣거나 '구글 인증' 을 하세요."
        )
    parent_id = drive.resolve_folder_id(service, parent)

    _note(on_progress, "드라이브에서 .pgn 찾는 중...")
    files = drive.list_pgn_files(service, parent_id)
    _note(on_progress, f"{len(files)}개 PGN → 로컬로 내려받기")

    root_abs = os.path.abspath(root)
    downloaded = 0
    for i, f in enumerate(files, 1):
        _check_cancelled(is_cancelled)
        parts = [p for p in f.path_parts if p not in ("", ".", "..", "/", "\\")]
        dest = os.path.join(root, *parts, f.name)
        if not os.path.abspath(dest).startswith(root_abs):
            _note(on_progress, f"건너뜀(경로 이상): {f.name}")
            continue
        drive.download_to(service, f.file_id, dest)
        downloaded += 1
        _note(on_progress, f"({i}/{len(files)}) 저장: {'/'.join(parts + [f.name])}")

    _note(on_progress, f"{downloaded}개 저장 완료 → 로컬 동기화 시작")
    stats = sync_local_folder(cfg, on_progress, is_cancelled=is_cancelled)
    stats["downloaded"] = downloaded
    return stats


def pull_rclone_to_local(cfg: Dict[str, Any], on_progress: Progress = None, is_cancelled=None) -> Dict[str, int]:
    """rclone copy 로 드라이브 폴더를 로컬로 가져온 뒤, 이어서 로컬 동기화한다.

    rclone 이 구글 인증을 들고 있으니 앱은 API 키/OAuth 가 필요 없다. 사용자는
    rclone remote(예: ``gdrive:chess-brian``)만 지정하면 된다.
    """
    from core import rclone as rclone_mod

    db.init_db()
    root = cfg_mod.get(cfg, "local.pgn_folder", "") or ""
    if not root:
        raise ValueError("먼저 '로컬 PGN 폴더'를 지정하세요. rclone 이 여기로 받아옵니다.")
    remote = rclone_mod.get_remote(cfg)
    if not remote:
        raise ValueError("설정에서 rclone 원격 경로를 지정하세요. (예: gdrive:chess-brian)")
    exe = rclone_mod.find_binary(cfg)
    if not exe:
        raise ValueError(
            "rclone 을 찾을 수 없습니다. 'rclone.exe 경로'를 지정하거나 PATH 에 넣으세요. "
            "(rclone 은 설치 없이 exe 하나만 있으면 됨)"
        )

    os.makedirs(root, exist_ok=True)
    _note(on_progress, f"rclone copy {remote} → {root}")
    code = rclone_mod.run_copy(
        exe, remote, root, config=rclone_mod.get_config(cfg),
        on_line=lambda m: _note(on_progress, m), is_cancelled=is_cancelled,
    )
    if code != 0:
        raise RuntimeError(f"rclone 실패 (code {code}). remote/경로를 확인하세요.")

    _note(on_progress, "rclone 완료 → 로컬 동기화 시작")
    return sync_local_folder(cfg, on_progress, is_cancelled=is_cancelled)


def _drive_and_local(cfg, result, on_progress, is_cancelled):
    """rclone/마운트 확인 후 로컬 폴더 스캔. 폴더 없으면 False."""
    from core import rclone as rclone_mod
    root = (cfg_mod.get(cfg, "local.pgn_folder", "") or "").strip()
    exe = rclone_mod.find_binary(cfg)
    remote = rclone_mod.get_remote(cfg)
    mount_point = rclone_mod.normalize_mount_point(rclone_mod.get_mount_point(cfg))
    is_mount_path = bool(mount_point) and (
        os.path.normcase(os.path.abspath(root))
        == os.path.normcase(os.path.abspath(mount_point)))
    if remote and exe and is_mount_path and not os.path.isdir(root):
        try:
            mount_drive(cfg, on_progress)
            result["mounted"] = True
        except Exception as exc:
            result["warnings"].append(f"드라이브 다시 붙이기 실패: {exc}")
    if not os.path.isdir(root):
        result["warnings"].append(f"로컬 PGN 폴더를 찾을 수 없어요: {root}")
        return False
    if remote and exe and not is_mount_path:
        try:
            _note(on_progress, f"드라이브에서 새 대국 확인: {remote}")
            _t1 = time.monotonic()
            code = rclone_mod.run_copy(
                exe, remote, root, config=rclone_mod.get_config(cfg),
                on_line=lambda m: _note(on_progress, m), is_cancelled=is_cancelled)
            _note(on_progress, f"드라이브 확인 {time.monotonic()-_t1:.1f}초")
            if code == 0:
                result["pulled"] = True
            else:
                result["warnings"].append(
                    f"드라이브에서 받기 실패(code {code}). 로컬 파일로 계속합니다.")
        except InterruptedError:
            raise
        except Exception as exc:
            result["warnings"].append(f"드라이브 확인 실패: {exc}. 로컬 파일로 계속합니다.")
    _check_cancelled(is_cancelled)
    try:
        stats = sync_local_folder(cfg, on_progress, is_cancelled=is_cancelled)
    except InterruptedError:
        raise
    except Exception as exc:
        result["warnings"].append(f"로컬 동기화 실패: {exc}")
        return True
    for key in ("files", "games", "problems", "skipped", "skipped_variant",
                "purged_variant", "skipped_files", "errors"):
        result[key] = result.get(key, 0) + stats.get(key, 0)
    result["new_games"] = result.get("new_games", 0) + stats.get("new_games", 0)
    if stats.get("errors"):
        result["warnings"].append(
            f"읽지 못한 게임 {stats['errors']}개가 있어요. 로그에서 이유를 확인하세요.")
    return True


def _attach_completeness(result: Dict[str, Any]) -> Dict[str, Any]:
    """동기화 결과에 확보 현황을 붙이고 다음 실행용으로 저장한다 (#227)."""
    from core import chesscom as chesscom_mod, sync_status
    try:
        counts = db.game_classification_counts()
    except Exception:
        counts = {"total": 0, "human": 0, "bot": 0, "unknown": 0}
    state = chesscom_mod.load_sync_state()
    try:
        from core import history_download
        state["history_download"] = history_download.load_state()
    except Exception:
        pass
    snapshot = sync_status.build_snapshot(counts, state, result)
    result["completeness"] = snapshot
    result["sync_status_text"] = sync_status.format_snapshot(
        snapshot, compact=True)
    result["history_download_recommended"] = bool(
        snapshot.get("history_download_recommended"))
    try:
        chesscom_mod.update_sync_state("completeness", **snapshot)
    except Exception:
        pass
    return result


def completeness_snapshot() -> Dict[str, Any]:
    """설정 화면용 현재 확보 현황 (#227)."""
    from core import chesscom as chesscom_mod, sync_status
    db.init_db()
    state = chesscom_mod.load_sync_state()
    try:
        from core import history_download
        state["history_download"] = history_download.load_state()
    except Exception:
        pass
    return sync_status.build_snapshot(
        db.game_classification_counts(), state, {})


def _tabbed_history_complete(state: Dict[str, Any]) -> bool:
    """실시간/일일/봇/코치 탭 확인이 모두 끝난 완료 기록인지."""
    tabs = state.get("tab_statuses")
    if not isinstance(tabs, dict):
        return False
    return all(
        isinstance(tabs.get(key), dict)
        and tabs[key].get("status") == "complete"
        for key in ("live", "daily", "bot", "coach"))


def _recent_history_skip(state: Dict[str, Any],
                         counts: Dict[str, Any]) -> bool:
    """자동 동기화 최근 모드에서 브라우저를 열지 않아도 되는지.

    옛 완료 기록(봇 탭/탭별 확인 없음), 확보 부족, 봇 0인데 모름이
    남은 상태에서는 건너뛰지 않는다. 한 번 탭별 확인이 끝나면
    남은 모름(코치 등)만으로 매번 브라우저를 열지는 않는다.
    """
    if state.get("status") != "complete":
        return False
    if not _tabbed_history_complete(state):
        return False
    if state.get("bot_tab_status") != "complete":
        return False
    expected = state.get("expected_total")
    total = int(counts.get("total") or 0)
    if expected is not None and total < int(expected):
        return False
    if int(counts.get("bot") or 0) == 0 and int(counts.get("unknown") or 0):
        return False
    return True


def _history_counts_exact(state: Dict[str, Any],
                          counts: Dict[str, Any]) -> bool:
    """완료 기록의 탭별 수와 DB 확보/분류가 정확히 같은지.

    같으면 가져올 대국이 없다는 뜻이라, 완료 기록이 아무리 오래됐어도
    자동 동기화가 브라우저를 열 이유가 없다. 새 사람 대국은 공개
    아카이브 대조가 먼저 DB에 넣어 개수가 어긋나므로 그때만 브라우저로
    봇/코치까지 확인한다. 봇 대국만 새로 둔 경우는 수동 공식
    다운로드로 확인한다(브라우저를 띄우지 않고는 알 수 없다).
    """
    if state.get("status") != "complete":
        return False
    if not _tabbed_history_complete(state):
        return False
    if state.get("bot_tab_status") != "complete":
        return False
    tab_counts = state.get("tab_counts")
    if not isinstance(tab_counts, dict):
        return False
    try:
        live = int(tab_counts["live"])
        daily = int(tab_counts["daily"])
        bot = int(tab_counts["bot"])
        coach = int(tab_counts["coach"])
        expected = int(state["expected_total"])
        total = int(counts["total"])
        human = int(counts["human"])
        db_bot = int(counts["bot"])
        db_coach = int(counts["coach"])
        unknown = int(counts["unknown"])
    except (KeyError, TypeError, ValueError):
        return False
    return (live + daily + bot + coach == expected
            and total == expected
            and human == live + daily
            and db_bot == bot
            and db_coach == coach
            and unknown == 0)


def _auto_catch_up_impl(
    cfg: Dict[str, Any], on_progress: Progress = None, fetch_all: bool = False,
    is_cancelled=None,
) -> Dict[str, Any]:
    """자동 따라잡기 (#211/#227). 외부 도구/브라우저 없이 앱이 직접 받는다.

    사람 대국은 공개 아카이브 ID 대조로 가져온다. 봇 대국은 로그인된
    앱 전용 브라우저의 공식 Game History 전체 다운로드가 주 경로다.
    세션 없는 비공식 봇 RPC는 401로 거절될 수 있어, 공식 경로를 끈
    경우에만 보조로 쓰고 차단되면 쿨다운으로 넘긴다(#227/#243). 로컬 PGN
    폴더는 선택 사항이라, 새 설치에서도 username+자동 동기화만으로 동작한다.
    """
    from core import bot_sync, chesscom as chesscom_mod

    db.init_db()
    root = (cfg_mod.get(cfg, "local.pgn_folder", "") or "").strip()
    result: Dict[str, Any] = {
        "files": 0, "games": 0, "new_games": 0, "problems": 0, "skipped": 0,
        "errors": 0, "pulled": False, "mounted": False, "warnings": [],
        "fetched": 0, "fetch_ok": True, "skipped_variant": 0, "purged_variant": 0,
        "skipped_files": 0, "reconciled_missing": 0, "months_done": 0,
        "months_total": 0, "full": bool(fetch_all), "bot_new_games": 0,
        "bot_cooldown": False, "full_complete": False,
        "human_listed": 0, "human_known": 0, "human_missing": 0,
        "human_failed": 0, "bot_listed": 0, "bot_known": 0,
        "bot_failed": 0, "history_download_recommended": False,
    }
    _check_cancelled(is_cancelled)
    auto = bool(cfg_mod.get(cfg, "chesscom.auto_fetch", False)
                and (cfg_mod.get(cfg, "chesscom.username", "") or "").strip())
    if not root and not auto:
        result["warnings"].append(
            "로컬 PGN 폴더도 chess.com 자동 동기화도 설정되지 않아 건너뛰었어요.")
        return _attach_completeness(result)

    def _reconcile():
        def _ingest_month(pgn_text, month_url):
            return ingest_pgn_text(
                pgn_text, "human", cfg,
                file_id="chesscom-archive:" + month_url,
                on_progress=on_progress, is_cancelled=is_cancelled,
                purge_variants=False,
                opponent_type="human",
                classification_source="chesscom-archive-api",
                classification_confidence=0.95,
                trusted_official=True)
        rec = chesscom_mod.reconcile_archives(
            cfg, db.chesscom_link_ids(), _ingest_month,
            on_progress=on_progress, is_cancelled=is_cancelled,
            force_full=fetch_all)
        result["reconciled_missing"] = int(rec.get("missing") or 0)
        result["months_done"] = int(rec.get("months_done") or 0)
        result["months_total"] = int(rec.get("months_total") or 0)
        result["new_games"] += int(rec.get("new_games") or 0)
        result["problems"] += int(rec.get("problems") or 0)
        result["human_listed"] = int(rec.get("games_listed") or 0)
        result["human_known"] = int(rec.get("games_known") or 0)
        result["human_missing"] = int(rec.get("games_missing") or rec.get("missing") or 0)
        result["human_failed"] = int(rec.get("failed") or 0)
        if rec.get("ok") and int(rec.get("months_total") or 0) == int(rec.get("months_all") or -1):
            result["expected_human"] = result["human_listed"]
        if rec.get("error"):
            result["warnings"].append(rec["error"])
        return rec

    def _history_fallback(reason, full=False):
        """공식 전체 다운로드를 봇 대국 주 경로로 실행한다 (#227/#243).

        브라우저를 여는 동작이라 설정에서 허용한 경우에만 자동 실행한다.
        수동 버튼은 설정과 무관하게 언제든 쓸 수 있다.
        """
        if not cfg_mod.get(cfg, "chesscom.history_download_fallback", True):
            result["history_download_recommended"] = True
            guidance = ("공식 전체 다운로드가 꺼져 있어 봇 대국 전체 확보를 "
                        "확인할 수 없어요. 상단의 '공식 전체 다운로드' 버튼을 "
                        "누르거나 설정에서 공식 다운로드를 켜세요.")
            if guidance not in result["warnings"]:
                result["warnings"].append(guidance)
            return None
        from core import history_download
        # 전체 다운로드를 자동 동기화마다 반복하지 않는다. 자동 동기화는
        # 10분마다 돌고, 전체 확인이 미완료로 남으면 should_full_fetch가
        # 계속 True라 full 모드로 들어온다. 예전에는 full 모드가 아래
        # 쿨다운을 전부 우회해, 완료/로그인 대기/실패 상태에서도 10분마다
        # 브라우저를 다시 열었다. 자동 실행 게이트는 full 여부와 무관하게
        # 적용한다. 수동 버튼(download_all_history)은 이 게이트를 거치지
        # 않으므로 언제든 다시 시도할 수 있다.
        state = history_download.load_state()
        try:
            from datetime import datetime as _dt
            age = (_dt.now() - _dt.fromisoformat(
                str(state.get("updated_at") or ""))).total_seconds()
        except ValueError:
            age = None
        if age is not None and age < 0:
            age = None
        if state.get("status") == "complete":
            try:
                exact_counts = db.game_classification_counts()
            except Exception:
                exact_counts = {}
            if _history_counts_exact(state, exact_counts):
                # 전부 가져와 분류까지 끝난 상태다. 완료 기록이
                # 오래됐다는 이유만으로 브라우저를 다시 띄우지 않는다
                # (2026-12-22 실기기: 확보 450/450·미분석 0인데도
                # 6시간 게이트가 지나 브라우저가 다시 열렸다).
                if state.get("expected_total") is not None:
                    result["expected_total"] = int(state["expected_total"])
                result["history_download"] = True
                result["complete"] = True
                result["bot_tab_status"] = state.get("bot_tab_status")
                result["bot_tab_games"] = int(
                    state.get("bot_tab_games") or 0)
                result["tab_counts"] = state.get("tab_counts") or {}
                result["tab_statuses"] = state.get("tab_statuses") or {}
                return {"ok": True, "complete": True,
                        "bot_cooldown": False,
                        "history_download": True,
                        "recently_verified": True, "error": ""}
        if age is not None and state.get("status") == "complete" \
                and age < 6 * 3600:
            try:
                counts = db.game_classification_counts()
            except Exception:
                counts = {}
            if _recent_history_skip(state, counts):
                if state.get("expected_total") is not None:
                    result["expected_total"] = int(state["expected_total"])
                result["history_download"] = True
                result["complete"] = True
                result["bot_tab_status"] = state.get("bot_tab_status")
                result["bot_tab_games"] = int(
                    state.get("bot_tab_games") or 0)
                result["tab_counts"] = state.get("tab_counts") or {}
                result["tab_statuses"] = state.get("tab_statuses") or {}
                return {"ok": True, "complete": True,
                        "bot_cooldown": False,
                        "history_download": True,
                        "recently_verified": True, "error": ""}
            if age < 3600 and _tabbed_history_complete(state):
                # 탭 확인까지 끝난 완료 기록인데 확보/분류가 어긋난 상태다. 방금
                # 확인한 브라우저를 10분 뒤 또 열어 같은 결과를 반복하지
                # 않는다. 한 시간 뒤 자동 재확인하거나 수동 실행한다.
                result["history_download"] = True
                result["complete"] = False
                result["error"] = (
                    "공식 다운로드 완료 기록과 확보 수가 어긋나 "
                    "자동 재확인을 한 시간 뒤로 미뤘습니다.")
                result["history_download_recommended"] = True
                return {"ok": False, "complete": False,
                        "bot_cooldown": False, "history_download": True,
                        "error": result["error"]}
            # 옛 완료 기록이거나 확보/분류가 어긋난 상태다.
            # 브라우저를 한 번 열어 탭별 확인까지 끝낸다.
            _note(on_progress,
                  "이전 완료 기록에 탭별 분류 확인이 없어 "
                  "공식 다운로드를 다시 확인합니다.")
        if age is not None and age < 3600 and state.get("status") in (
                "needs_login", "partial", "failed", "running",
                "cancelled"):
            # 로그인 대기 브라우저는 이미 열려 있거나(15분 자동 종료)
            # 실패 원인이 그대로인 상태다. 10분 주기마다 다시 열어
            # 방해하지 않는다. 수동 실행은 언제든 다시 시도할 수 있다.
            result["history_download"] = True
            result["complete"] = False
            result["error"] = state.get("bot_tab_error") or state.get(
                "error", "")
            if state.get("bot_tab_status"):
                result["bot_tab_status"] = state["bot_tab_status"]
            if result["error"]:
                result["bot_tab_error"] = result["error"]
            result["history_download_recommended"] = True
            return {"ok": False, "complete": False,
                    "bot_cooldown": False, "history_download": True,
                    "error": result["error"]}
        _note(on_progress,
              f"공식 전체 다운로드로 봇 대국을 확인합니다: {reason}")
        try:
            db_counts = db.game_classification_counts()
        except Exception:
            db_counts = None
        # 자동 동기화 전용 개수 먼저 확인: 이전 완료 기록·DB 확보/분류·
        # 지금 총판수가 같으면 탭 패스를 생략하고, 새 대국만 늘었으면
        # 경계 페이지까지만 받는다. 수동 버튼(pipeline.download_all_history)은
        # count_first를 켜지 않아 언제나 강제 재실행이다.
        hist = history_download.download_all_history(
            cfg, on_progress=on_progress, is_cancelled=is_cancelled,
            force_bot_tab=True, count_first=True, db_counts=db_counts,
            preimported_new_games=int(result.get("new_games") or 0))
        result["new_games"] += int(hist.get("new_games") or 0)
        result["bot_new_games"] += int(
            hist.get("bot_tab_new_games")
            if hist.get("bot_tab_new_games") is not None
            else hist.get("bot_games") or 0)
        for field in ("bot_tab_status", "bot_tab_games", "bot_tab_error",
                      "tab_counts", "tab_statuses", "live_tab_games",
                      "daily_tab_games", "coach_tab_games",
                      "tabbed_download", "count_first_skipped",
                      "incremental"):
            if hist.get(field) is not None:
                result[field] = hist[field]
        result["problems"] += int(hist.get("problems") or 0)
        result["errors"] += int(hist.get("errors") or 0)
        result["bot_failed"] = int(hist.get("errors") or 0)
        if hist.get("complete"):
            # DB 확보 건수를 예상값으로 복사하면 순환 검증이다. 화면에서
            # 읽은 총판수만 독립 예상값으로 남긴다 (#243).
            if hist.get("expected_total") is not None:
                result["expected_total"] = int(hist["expected_total"])
            result["bot_cooldown"] = False
            result["history_download"] = True
            result["complete"] = True
            chesscom_mod.update_sync_state("bot", status="ok", error="", until="")
            return {"ok": True, "complete": True, "errors": hist.get("errors", 0),
                    "bot_cooldown": False, "history_download": True}
        if hist.get("error"):
            result["warnings"].append(hist["error"])
        result["history_download_recommended"] = True
        result["history_download"] = True
        result["complete"] = False
        result["error"] = hist.get("error", "")
        return {"ok": False, "complete": False, "bot_cooldown": False,
                "history_download": True, "error": hist.get("error", "")}

    def _bot(full):
        # 공식 다운로드가 켜져 있으면 RPC를 먼저 찔러 401을 만들지 않는다.
        # 최근 모드에서는 _history_fallback이 6시간 완료 기록으로
        # 브라우저 재실행을 막고, 전체 모드에서는 항상 다시 확인한다.
        if cfg_mod.get(cfg, "chesscom.history_download_fallback", True):
            return _history_fallback("봇 대국 주 경로", full=full)
        until = chesscom_mod.bot_cooldown_until()
        if until is not None:
            fallback = _history_fallback(f"쿨다운 중 ({until:%H:%M}까지)", full=full)
            if fallback is not None:
                return fallback
            result["bot_cooldown"] = True
            _note(on_progress,
                  f"봇 대국 조회 보류 중 ({until:%H:%M} 이후 재시도) · 사람 대국만 확인합니다")
            return {"ok": False, "bot_cooldown": True, "complete": False}
        def _ingest_bot(pgn_text, game_id):
            return ingest_pgn_text(
                pgn_text, "bot", cfg,
                file_id="chesscom-computer:" + game_id,
                on_progress=on_progress, is_cancelled=is_cancelled,
                purge_variants=False,
                # 가져오는 시점 근거 박제 (#225): 특별 봇이 사라져도 유지.
                opponent_type="bot",
                classification_source="chesscom-bot-archive-rpc+callback",
                classification_confidence=0.99,
                trusted_official=True)
        _t0 = time.monotonic()
        bot = bot_sync.sync_bot_games(
            cfg, db.chesscom_link_ids(), _ingest_bot, full=full,
            on_progress=lambda m: _note(on_progress, m),
            is_cancelled=is_cancelled,
            load_state=lambda: chesscom_mod.load_sync_state().get("bot_sync") or {},
            update_state=chesscom_mod.update_sync_state)
        _note(on_progress, f"봇 대국 확인 {time.monotonic()-_t0:.1f}초")
        result["bot_new_games"] += int(bot.get("new_games") or 0)
        result["new_games"] += int(bot.get("new_games") or 0)
        result["fetched"] += int(bot.get("new_games") or 0)
        result["errors"] += int(bot.get("errors") or 0)
        result["bot_cooldown"] = bool(bot.get("bot_cooldown"))
        result["bot_listed"] = int(bot.get("listed") or bot.get("games_seen") or 0)
        result["bot_known"] = int(bot.get("known_games") or 0)
        result["bot_failed"] = int(bot.get("failed") or bot.get("errors") or 0)
        if bot.get("bot_cooldown"):
            chesscom_mod._record_bot_cooldown(bot.get("error") or "봇 조회 차단")
            fallback = _history_fallback(bot.get("error") or "봇 조회 차단", full=full)
            if fallback is not None:
                return fallback
        elif bot.get("complete"):
            if full:
                result["expected_bot"] = result["bot_listed"]
            chesscom_mod.update_sync_state("bot", status="ok", error="", until="")
        if bot.get("error"):
            result["warnings"].append(bot["error"])
        return bot

    if auto:
        # 사람 먼저(빠름), 봇은 막혀 있어도 사람 반영을 붙잡지 않는다.
        rec = _reconcile()
        bot = _bot(fetch_all)
    else:
        rec, bot = {}, {}
    if root:
        _drive_and_local(cfg, result, on_progress, is_cancelled)
    if fetch_all and auto:
        result["full_complete"] = bool(
            rec.get("ok") and bot.get("complete") and not bot.get("errors")
            and not bot.get("bot_cooldown"))
        _note(on_progress,
              f"전체 확인 {'완료' if result['full_complete'] else '미완료'} · "
              f"사람 목록 {result['human_listed']}판/이미 있음 {result['human_known']}판/"
              f"누락 {result['human_missing']}판/실패 {result['human_failed']}판 · "
              f"봇 목록 {result['bot_listed']}판/이미 있음 {result['bot_known']}판/"
              f"새 대국 {result['bot_new_games']}판/실패 {result['bot_failed']}판")
        if result["full_complete"]:
            chesscom_mod.mark_full_fetch()
        else:
            chesscom_mod.update_sync_state(
                "full", status="partial",
                error="봇/사람 전체 확인이 끝나지 않아 다음에 이어서 합니다")
    return _attach_completeness(result)


def mount_drive(cfg: Dict[str, Any], on_progress: Progress = None) -> Dict[str, Any]:
    """rclone mount 로 드라이브를 로컬 드라이브 문자에 붙인다 (복사 없이 실시간).

    붙고 나면 그 드라이브 문자를 '로컬 PGN 폴더'로 쓰면 된다. Windows 는 WinFsp 필요.
    """
    from core import rclone as rclone_mod

    exe = rclone_mod.find_binary(cfg)
    if not exe:
        raise ValueError(
            "rclone 을 찾을 수 없습니다. 'rclone.exe 경로'를 지정하거나 PATH 에 넣으세요."
        )
    remote = rclone_mod.get_remote(cfg)
    if not remote:
        raise ValueError("설정에서 rclone 원격 경로를 지정하세요. (예: gdrive:chess분석)")
    mount_point = rclone_mod.get_mount_point(cfg)
    if not mount_point:
        raise ValueError("붙일 드라이브 문자를 입력하세요. (예: X:)")
    if rclone_mod.find_winfsp() is None:
        raise ValueError(
            "WinFsp 가 필요합니다(mount 기능). winfsp.dev 에서 설치 후 다시 시도하세요. "
            "설치 없이 쓰려면 'rclone 으로 받기'(copy)를 쓰면 됩니다."
        )

    _note(on_progress, f"rclone mount {remote} → {mount_point}")
    rclone_mod.start_mount(exe, remote, mount_point, config=rclone_mod.get_config(cfg))
    if not rclone_mod.wait_for_mount(mount_point):
        rclone_mod.stop_mount()
        raise RuntimeError(
            "마운트 실패. data\\rclone-mount.log 를 확인하세요 "
            "(remote/드라이브 문자/WinFsp 문제일 수 있음)."
        )
    _note(on_progress, f"마운트됨: {mount_point} — 이제 '로컬 PGN 폴더'로 쓰면 됩니다.")
    return {"mounted": True, "mount_point": mount_point}


def unmount_drive(cfg: Dict[str, Any] = None, on_progress: Progress = None) -> Dict[str, Any]:
    """붙어 있는 rclone mount 를 해제한다."""
    from core import rclone as rclone_mod

    stopped = rclone_mod.stop_mount()
    if stopped:
        _note(on_progress, "마운트 해제됨.")
    else:
        _note(on_progress, "붙어 있는 드라이브가 없습니다.")
    return {"mounted": False, "stopped": stopped}


_ENGINE_CACHE_MEMORY: Dict[str, Any] = {}
_ENGINE_CACHE_LOCK = threading.Lock()


def _normalize_fen(fen: str) -> str:
    """캐시 키용 FEN: 반수/수 카운터는 국면이 같으면 무시한다 (#231)."""
    parts = str(fen or "").split()
    return " ".join(parts[:4]) if len(parts) >= 4 else str(fen or "")


def _memory_cache_get(key: str):
    with _ENGINE_CACHE_LOCK:
        return _ENGINE_CACHE_MEMORY.get(key)


def _memory_cache_put(key: str, value) -> None:
    with _ENGINE_CACHE_LOCK:
        if len(_ENGINE_CACHE_MEMORY) > 20000:
            _ENGINE_CACHE_MEMORY.clear()
        _ENGINE_CACHE_MEMORY[key] = value


def format_eta(elapsed: float, done: int, total: int) -> str:
    """진행 메시지용 경과/예상 남은 시간 (#231)."""
    def fmt(sec: float) -> str:
        sec = max(0, int(round(sec)))
        if sec < 60:
            return f"{sec}초"
        if sec < 3600:
            return f"{sec // 60}분 {sec % 60:02d}초"
        return f"{sec // 3600}시간 {(sec % 3600) // 60}분"
    if done <= 0 or total <= done:
        return f"경과 {fmt(elapsed)}"
    eta = elapsed / done * (total - done)
    return f"경과 {fmt(elapsed)} · 예상 남은 시간 {fmt(eta)}"


def _find_mistake_cached(sf, sf_path, fen, played_uci, *, threshold, depth, skip_lost, on_evaluation=None):
    """Stockfish 결과를 engine_cache에 연결한다 (#174). (result, cache_hit)"""
    res, hit, _prov = _find_mistake_cached_provenance(
        sf, sf_path, fen, played_uci, threshold=threshold, depth=depth,
        skip_lost=skip_lost, on_evaluation=on_evaluation)
    return res, hit


def _find_mistake_cached_provenance(sf, sf_path, fen, played_uci, *, threshold, depth, skip_lost, on_evaluation=None, engine_factory=None):
    """(result, cache_hit, provenance) — 후보/MultiPV/옵션/손실까지 (#189).

    옛 캐시에 손실이나 후보가 없으면(패배 국면 건너뜀·메이트 수용 시절)
    측정값이 없는 것으로 보고 다시 측정해 provenance를 채운다.
    """
    from dataclasses import asdict
    engine_name = getattr(sf, "engine_name", "") or os.path.basename(sf_path)
    engine_version = getattr(sf, "engine_version", "") or ""
    # threads/hash는 측정 기준이 아니라 실행 설정이라 캐시 키에서 뺀다 (#231).
    # 설정을 바꿔도 같은 depth 결과는 재사용된다.
    options = {"threshold": threshold, "skip_lost": bool(skip_lost), "played_uci": played_uci}
    options_hash = hashlib.sha256(json.dumps(options, sort_keys=True).encode()).hexdigest()
    key_src = {"fen": _normalize_fen(fen), "engine_name": engine_name, "engine_version": engine_version,
               "depth": depth, "multipv": 3, "options_hash": options_hash}
    cache_key = hashlib.sha256(json.dumps(key_src, sort_keys=True).encode()).hexdigest()
    prov = {"multipv": 3, "options_hash": options_hash, "candidates": [],
            "loss": None, "best_san": "", "eval_before": None, "eval_after": None}
    mem_key = f"{db.db_path()}|{cache_key}"
    cached = _memory_cache_get(mem_key)
    if cached is None:
        cached = db.get_engine_cache(cache_key)
        if cached is not None:
            _memory_cache_put(mem_key, cached)
    if cached is not None and cached.get("loss") is not None and "candidates" in cached:
        if on_evaluation is not None:
            on_evaluation(float(cached["loss"]))
        raw = cached.get("result")
        res = engine_mod.MistakeResult(**raw) if raw else None
        prov.update(candidates=cached.get("candidates") or [], loss=float(cached["loss"]),
                    best_san=(res.best_san if res else (cached["candidates"][0].get("san", "") if cached["candidates"] else "")),
                    eval_before=(res.eval_before if res else cached.get("eval_before")),
                    eval_after=(res.eval_after if res else cached.get("eval_after")))
        return res, True, prov
    recorded = {}
    def _record(loss):
        recorded["loss"] = float(loss)
        if on_evaluation is not None:
            on_evaluation(loss)
    def _candidates(cands):
        recorded["candidates"] = cands
    # 캐시 미스일 때만 워커 엔진을 띄운다 (#231). 히트면 엔진 자체가 필요 없다.
    compute_sf = engine_factory() if engine_factory is not None else sf
    try:
        res = engine_mod.find_mistake(sf_path, fen, played_uci, threshold=threshold, depth=depth,
                                      engine=compute_sf, skip_lost=skip_lost, on_evaluation=_record,
                                      on_candidates=_candidates)
    except TypeError:
        # on_candidates를 모르는 옛/가짜 엔진 경로 호환
        res = engine_mod.find_mistake(sf_path, fen, played_uci, threshold=threshold, depth=depth,
                                      engine=compute_sf, skip_lost=skip_lost, on_evaluation=_record)
    candidates = recorded.get("candidates") or []
    sign = 1.0
    try:
        sign = 1.0 if chess.Board(fen).turn == chess.WHITE else -1.0
    except Exception:
        pass
    eval_before = res.eval_before if res else (
        round(candidates[0]["pawns_white"] * sign, 3) if candidates else None)
    loss = recorded.get("loss", res.loss if res else None)
    eval_after = res.eval_after if res else (
        round(eval_before - loss, 3) if eval_before is not None and loss is not None else None)
    prov.update(candidates=candidates, loss=loss,
                best_san=(res.best_san if res else (candidates[0].get("san", "") if candidates else "")),
                eval_before=eval_before, eval_after=eval_after)
    payload = {"result": asdict(res) if res else None, "loss": loss,
               "candidates": candidates, "eval_before": eval_before,
               "eval_after": eval_after}
    _memory_cache_put(mem_key, payload)
    db.put_engine_cache(cache_key, fen=_normalize_fen(fen), engine_name=engine_name, engine_version=engine_version,
                        depth=depth, multipv=3, options_hash=options_hash,
                        payload=payload)
    return res, False, prov


def _screen_cached(sf, fen, played_uci, *, screen_depth, screen_nodes, engine_factory=None):
    """스크리닝 결과 캐시 (#231). 오프닝 반복 국면은 여기서 대부분 걸린다."""
    engine_name = getattr(sf, "engine_name", "") or "stockfish"
    engine_version = getattr(sf, "engine_version", "") or ""
    options = {"stage": "screening", "played_uci": played_uci, "nodes": screen_nodes}
    options_hash = hashlib.sha256(json.dumps(options, sort_keys=True).encode()).hexdigest()
    key_src = {"fen": _normalize_fen(fen), "engine_name": engine_name,
               "engine_version": engine_version, "depth": screen_depth,
               "multipv": 1, "options_hash": options_hash}
    cache_key = hashlib.sha256(json.dumps(key_src, sort_keys=True).encode()).hexdigest()
    mem_key = f"{db.db_path()}|{cache_key}"
    cached = _memory_cache_get(mem_key)
    if cached is None:
        cached = db.get_engine_cache(cache_key)
        if cached is not None:
            _memory_cache_put(mem_key, cached)
    if cached is not None and cached.get("screen") is not None:
        return cached["screen"], True, options_hash
    board = chess.Board(fen)
    move = chess.Move.from_uci(played_uci)
    eng = engine_factory() if engine_factory is not None else sf
    screen = eng.screen_loss(board, move, depth=screen_depth, nodes=screen_nodes)
    payload = {"screen": screen, "loss": screen["loss"]}
    _memory_cache_put(mem_key, payload)
    db.put_engine_cache(cache_key, fen=_normalize_fen(fen), engine_name=engine_name,
                        engine_version=engine_version, depth=screen_depth, multipv=1,
                        options_hash=options_hash, payload=payload)
    return screen, False, options_hash


def _is_screen_candidate(screen, candidate_loss: float) -> bool:
    if screen.get("loss", 0.0) >= candidate_loss:
        return True
    mb, ma = screen.get("mate_before"), screen.get("mate_after")
    # 메이트를 놓치거나 메이트당하게 되는 수는 손실 숫자와 무관하게 확정한다.
    if mb is not None and mb > 0 and (ma is None or ma <= 0):
        return True
    if ma is not None and ma < 0 and (mb is None or mb >= 0):
        return True
    return False


class _EnginePool:
    """1스레드 엔진 여러 개를 병렬로 쓰는 풀 (#231).

    엔진 하나에 Threads를 몰아주는 대신 워커마다 엔진을 따로 띄운다.
    짧은 depth 탐색에서는 이쪽이 코어를 실제로 나눠 쓴다. DB 저장은
    호출 쪽에서 순차로 하므로 여기서는 계산만 한다.
    """

    def __init__(self, sf, sf_path, depth, hash_mb, workers, *,
                 screening=True, screen_depth=8, screen_nodes=15000,
                 screen_candidate_loss=0.25):
        self.sf = sf
        self.sf_path = sf_path
        self.depth = depth
        self.workers = engine_mod.clamp_workers(workers)
        self.hash_mb = max(16, int(hash_mb or 256) // self.workers)
        # 2단계 분석 (#231): 스크리닝 후보만 depth 12로 확정한다.
        self.screening = bool(screening) and depth > screen_depth
        self.screen_depth = max(4, int(screen_depth or 8))
        self.screen_nodes = max(1000, int(screen_nodes or 20000))
        self.screen_candidate_loss = max(0.05, float(screen_candidate_loss or 0.35))
        self.screened = 0
        self.confirmed = 0
        self._local = threading.local()
        self._engines = []
        self._lock = threading.Lock()
        self._start_lock = threading.Lock()

    def _engine(self):
        eng = getattr(self._local, "engine", None)
        if eng is None:
            # 엔진 프로세스를 한꺼번에 띄우면 시작 순간 리소스 요구가
            # 몰린다. 하나씩 순서대로 시작한다.
            with self._start_lock:
                eng = getattr(self._local, "engine", None)
                if eng is not None:
                    return eng
                eng = engine_mod.Stockfish(
                    self.sf_path, self.depth, threads=1, hash_mb=self.hash_mb)
                eng.__enter__()
                # 캐시 키의 엔진 이름/버전을 본 엔진과 맞춘다.
                eng.engine_name = getattr(self.sf, "engine_name", eng.engine_name)
                eng.engine_version = getattr(self.sf, "engine_version", eng.engine_version)
                self._local.engine = eng
                with self._lock:
                    self._engines.append(eng)
        return eng

    def compute(self, tasks, *, threshold, skip_lost):
        """tasks: [(fen, played_uci)] → [(res, cache_hit, prov)] 같은 순서.

        같은 국면+같은 수는 한 번만 계산한다.
        """
        unique = {}
        order = []
        for fen, uci in tasks:
            key = (_normalize_fen(fen), uci)
            if key not in unique:
                unique[key] = (fen, uci)
                order.append(key)

        factory = self._engine if self.workers > 1 else None

        def confirm(key, screen=None):
            fen, uci = unique[key]
            res, hit, prov = _find_mistake_cached_provenance(
                self.sf, self.sf_path, fen, uci, threshold=threshold,
                depth=self.depth, skip_lost=skip_lost, engine_factory=factory)
            prov = {**prov, "stage": "confirmed", "depth": self.depth}
            if screen is not None:
                prov["screen_loss"] = screen.get("loss")
            return key, (res, hit, prov)

        def run(key):
            fen, uci = unique[key]
            if not self.screening or not hasattr(self.sf, "screen_loss"):
                return confirm(key)
            screen, hit, options_hash = _screen_cached(
                self.sf, fen, uci, screen_depth=self.screen_depth,
                screen_nodes=self.screen_nodes, engine_factory=factory)
            with self._lock:
                self.screened += 1
            if _is_screen_candidate(screen, self.screen_candidate_loss):
                with self._lock:
                    self.confirmed += 1
                return confirm(key, screen)
            # 후보 아님: 실수 카드는 만들지 않고, 스크리닝 손실만
            # stage=screening으로 구분해 남긴다(확정 측정과 섞지 않음).
            prov = {"stage": "screening", "depth": self.screen_depth, "multipv": 1,
                    "options_hash": options_hash, "loss": screen["loss"],
                    "best_san": screen.get("best_san", ""),
                    "eval_before": screen.get("eval_before"),
                    "eval_after": screen.get("eval_after"),
                    "candidates": ([{"san": screen["best_san"], "pawns_white": None,
                                     "mate": screen.get("mate_before")}]
                                   if screen.get("best_san") else [])}
            return key, (None, hit, prov)

        results = {}
        # 실제 Stockfish가 아니면(테스트 가짜 엔진) 순차로 돈다.
        if (self.workers > 1 and type(self.sf).__name__ == "Stockfish"
                and type(self.sf).__module__ == "core.engine" and len(order) > 1):
            with ThreadPoolExecutor(max_workers=self.workers) as ex:
                for key, value in ex.map(run, order):
                    results[key] = value
        else:
            for key in order:
                k, value = run(key)
                results[k] = value
        return [results[(_normalize_fen(fen), uci)] for fen, uci in tasks]

    def close(self):
        for eng in self._engines:
            try:
                eng.__exit__(None, None, None)
            except Exception:
                pass
        self._engines = []


def _audit_screening_queue(cfg, on_progress=None, is_cancelled=None, *, max_seconds=None):
    """놓친 실수 감사 (#231): 스크리닝 비후보를 확정 분석한다.

    첫 분석 결과를 막지 않도록 호출 쪽에서 시간 예산을 주고, 남은
    큐는 DB에 남아 다음 실행에 재개된다. 늦게 찾은 실수는
    analysis_stage='audit_confirmed'로 구분해 카드로 추가한다.
    """
    if not bool(cfg_mod.get(cfg, "analysis.audit_enabled", True)):
        return {**db.analysis_audit_stats(), "audited": 0, "missed": 0}
    if max_seconds is None:
        max_seconds = int(cfg_mod.get(cfg, "analysis.audit_seconds_per_run", 120) or 0)
    if max_seconds <= 0 or not db.pending_analysis_audit(1):
        return {**db.analysis_audit_stats(), "audited": 0, "missed": 0}
    sf_path = engine_mod.resolve_engine_path(cfg_mod.get(cfg, "stockfish.path", ""))
    if not engine_mod.engine_available(sf_path):
        return {**db.analysis_audit_stats(), "audited": 0, "missed": 0}
    depth = max(4, min(16, int(cfg_mod.get(cfg, "stockfish.depth", 12) or 12)))
    threshold = float(cfg_mod.get(cfg, "mistakes.loss_threshold", 0.80) or 0.80)
    skip_lost = bool(cfg_mod.get(cfg, "mistakes.skip_lost_positions", True))
    hash_mb = int(cfg_mod.get(cfg, "stockfish.hash_mb", 256) or 256)
    workers_cfg = int(cfg_mod.get(cfg, "analysis.workers", 0) or 0)
    workers = engine_mod.clamp_workers(workers_cfg)
    started = time.monotonic(); audited = 0; missed = 0
    _note(on_progress, "놓친 실수 감사 중 (뒤에서 천천히 확정 분석)...")
    # 본 엔진은 풀 가동 중 놀므로 Hash를 작게 잡아 중복 상주를 줄인다.
    main_hash = 16 if workers > 1 else hash_mb
    with engine_mod.Stockfish(sf_path, depth, threads=1, hash_mb=main_hash) as sf:
        pool = _EnginePool(sf, sf_path, depth, hash_mb, workers, screening=False)
        try:
            while time.monotonic() - started < max_seconds:
                if is_cancelled and is_cancelled():
                    raise InterruptedError("작업이 중단되었습니다.")
                batch = db.pending_analysis_audit(50)
                if not batch:
                    break
                computed = pool.compute(
                    [(b["fen"], b["played_uci"]) for b in batch],
                    threshold=threshold, skip_lost=skip_lost)
                for item, (res, cache_hit, prov) in zip(batch, computed):
                    loss = res.loss if res else prov.get("loss")
                    is_missed = res is not None
                    if res is not None:
                        raw = {"fen": item["fen"], "ply": item["ply"],
                               "my_san": res.my_san, "best_san": res.best_san,
                               "reply_san": res.reply_san, "loss": res.loss,
                               "mate_before": res.mate_before, "mate_after": res.mate_after,
                               "best_line": res.best_line, "reply_line": res.reply_line,
                               "eval_before": res.eval_before}
                        theme = curriculum.classify(raw)
                        mid = db.add_mistake(
                            fen=item["fen"], context_sans=item.get("context_sans") or "",
                            my_san=res.my_san, best_san=res.best_san,
                            eval_before=res.eval_before, eval_after=res.eval_after,
                            loss=res.loss, source_game_id=item["game_id"],
                            source=item["source"], ply=item["ply"],
                            reply_san=res.reply_san, accepted_sans=res.accepted_sans,
                            best_line=res.best_line, reply_line=res.reply_line,
                            mate_before=res.mate_before, mate_after=res.mate_after,
                            theme=theme, explanation=curriculum.explain(raw, theme),
                            analysis_stage="audit_confirmed",
                            candidates=res.candidates, learn_san=res.learn_san,
                            forced=res.forced)
                        if mid and res.best_san:
                            db.add_problem(
                                fen=item["fen"], context_sans=item.get("context_sans") or "",
                                target_san=res.learn_san or res.best_san, source_game_id=item["game_id"],
                                source=item["source"], ply=item["ply"],
                                origin="mistake", mistake_id=mid)
                    # 확정 손실로 의사결정 통계를 교체한다(스크리닝 값과 섞지 않음).
                    if loss is not None:
                        dec = db.get_decisions_map(item["game_id"]).get(item["ply"])
                        db.save_analysis_batch(item["game_id"], [(item["ply"], float(loss))], [{
                            "decision_id": dec["id"] if dec else None,
                            "fen": item["fen"], "played_uci": item["played_uci"],
                            "best_san": res.best_san if res else prov.get("best_san", ""),
                            "loss": loss,
                            "eval_before": res.eval_before if res else prov.get("eval_before"),
                            "eval_after": res.eval_after if res else prov.get("eval_after"),
                            "engine_name": getattr(sf, "engine_name", "") or "stockfish",
                            "engine_version": getattr(sf, "engine_version", "") or "",
                            "depth": depth, "cache_hit": cache_hit, "multipv": 3,
                            "options_hash": prov.get("options_hash", ""),
                            "candidates": prov.get("candidates") or []}])
                    db.complete_analysis_audit(item["id"], loss, is_missed)
                    audited += 1; missed += 1 if is_missed else 0
        finally:
            pool.close()
    stats = db.analysis_audit_stats()
    _note(on_progress,
          f"감사 {audited}수 완료 · 놓친 실수 {missed}개 추가 · "
          f"감사 대기 {stats['pending']}수")
    return {**stats, "audited": audited, "missed": missed}



def _analyze_mistakes_impl(
    cfg: Dict[str, Any],
    source: Optional[str] = "human",
    on_progress: Progress = None,
    auto_sync: bool = False,
    is_cancelled=None,
) -> Dict[str, int]:
    """Run Stockfish over not-yet-analyzed games to collect my mistakes.

    ``auto_sync`` 를 켜면 분석할 게임이 하나도 없을 때 로컬 PGN 폴더를 먼저
    읽는다. 사용자가 동기화를 깜빡하고 분석 버튼을 먼저 눌러도 '실수 0개'로
    끝나지 않고 버튼 한 번에 결과까지 가게 하려는 것.
    """
    db.init_db()
    # 분석 잠금(named_job) 안이라 지금 도는 분석은 없다. running에
    # 갇힌 대국은 이전 실행의 잔해이므로 큐로 되돌리고 시작한다.
    recovered = db.reset_stale_running_analysis()
    if recovered:
        _note(on_progress,
              f"중단됐던 분석 {recovered}판을 재분석 대기로 되돌렸어요.")
    purge_existing_variant_games(on_progress)
    sf_path = engine_mod.resolve_engine_path(cfg_mod.get(cfg, "stockfish.path", ""))
    raw_depth = int(cfg_mod.get(cfg, "stockfish.depth", 12) or 12)
    # depth 27 같은 값이 들어오면 분석이 사실상 안 끝난다. 안전하게 자른다.
    depth = max(4, min(16, raw_depth))
    if depth != raw_depth:
        _note(on_progress, f"depth {raw_depth} → {depth} 로 조정(너무 깊으면 안 끝남).")
    threshold = float(cfg_mod.get(cfg, "mistakes.loss_threshold", 0.80) or 0.80)
    skip_lost = bool(cfg_mod.get(cfg, "mistakes.skip_lost_positions", True))
    threads = int(cfg_mod.get(cfg, "stockfish.threads", 0) or 0)
    hash_mb = int(cfg_mod.get(cfg, "stockfish.hash_mb", 256) or 256)

    if not engine_mod.engine_available(sf_path):
        raise ValueError("설정에서 stockfish.exe 경로를 지정하세요.")

    username, fallback = _user_settings(cfg)
    recent_full = max(0, int(cfg_mod.get(cfg, "analysis.recent_full_games", 500) or 0))
    old_sample = max(0, int(cfg_mod.get(cfg, "analysis.old_sample_games", 500) or 0))
    max_minutes = max(0, int(cfg_mod.get(cfg, "analysis.max_minutes_per_run", 60) or 0))
    workers_cfg = int(cfg_mod.get(cfg, "analysis.workers", 0) or 0)
    workers = engine_mod.clamp_workers(workers_cfg)
    screening = bool(cfg_mod.get(cfg, "analysis.screening", True))
    screen_depth = max(4, min(depth - 1, int(cfg_mod.get(cfg, "analysis.screen_depth", 8) or 8))) if depth > 4 else depth
    screen_nodes = max(1000, int(cfg_mod.get(cfg, "analysis.screen_nodes", 15000) or 20000))
    screen_candidate_loss = float(cfg_mod.get(cfg, "analysis.screen_candidate_loss", 0.25) or 0.35)
    pending = order_analysis_queue(db.games_needing_analysis(source), recent_full, old_sample)

    if not pending and auto_sync:
        root = cfg_mod.get(cfg, "local.pgn_folder", "") or ""
        if root and os.path.isdir(root):
            _note(on_progress, "분석할 게임이 없어 로컬 PGN 폴더를 먼저 읽는다...")
            try:
                sync_local_folder(cfg, on_progress, is_cancelled=is_cancelled)
            except InterruptedError:
                raise
            except Exception as exc:  # 동기화 실패는 분석 결과를 막지 않는다
                _note(on_progress, f"로컬 동기화 실패: {exc}")
            pending = order_analysis_queue(
                db.games_needing_analysis(source), recent_full, old_sample)

    if not pending:
        counts = db.game_counts(source)
        root = cfg_mod.get(cfg, "local.pgn_folder", "") or ""
        folder_ok = bool(root) and os.path.isdir(root)
        # 게임이 아예 없어서 0인지, 다 분석해서 0인지 나눠서 알려준다.
        reason = "no_games" if counts["total"] == 0 else "all_analyzed"
        filled = 0
        if reason == "all_analyzed":
            _note(on_progress, "새로 분석할 게임이 없습니다. (이미 다 분석됨)")
            # 게임은 다 분석돼도 옛 실수의 상대 응수는 아직 비어 있을 수 있다.
            filled = fill_missing_replies(cfg, on_progress)
            audit = _audit_screening_queue(cfg, on_progress, is_cancelled)
        elif not folder_ok:
            _note(on_progress, f"분석할 게임이 없고 로컬 PGN 폴더도 못 찾음: {root or '(비어 있음)'}")
        else:
            _note(on_progress, "분석할 게임이 없습니다. 먼저 PGN 을 동기화하세요.")
        return {
            "audit": audit if reason == "all_analyzed" else db.analysis_audit_stats(),
            "games": 0,
            "mistakes": 0,
            "problems": 0,
            "filled": filled,
            "games_total": counts["total"],
            "pending_before": 0,
            "reason": reason,
            "folder_ok": folder_ok,
            "folder": root,
        }

    # canonical pgn_text가 있으면 그걸로 분석한다 (#189): 파일 이동/삭제와
    # 무관하고 file_id 없는 게임도 된다. pgn_text 없는 옛 게임만 파일을
    # 다시 읽으며, 같은 파일을 두 번 내려받지 않도록 file_id로 묶는다.
    groups: List[Dict[str, Any]] = []
    legacy_by_file: Dict[str, List[Dict[str, Any]]] = {}
    for g in pending:
        if g.get("has_pgn") or (g.get("pgn_text") or "").strip():
            # 본문은 차례가 올 때 하나씩 읽는다 (#213).
            groups.append({"file_id": g.get("file_id") or "", "games": [g],
                           "text": (g.get("pgn_text") or None), "lazy_pgn": True})
        elif g.get("file_id"):
            legacy_by_file.setdefault(g["file_id"], []).append(g)
        else:
            _note(on_progress, f"PGN 원본이 없어 분석 건너뜀: {g['game_id']}")
            try:
                db.set_game_analysis_status(g["game_id"], "failed", error="canonical PGN 없음",
                                            finished_at=__import__("time").time_ns() // 1_000_000_000)
            except Exception:
                pass
    for fid, games in legacy_by_file.items():
        groups.append({"file_id": fid, "games": games, "text": None})
    _order = {g["game_id"]: i for i, g in enumerate(pending)}
    groups.sort(key=lambda gr: min(_order.get(g["game_id"], 0) for g in gr["games"]))

    stats = {"games": 0, "mistakes": 0, "problems": 0, "filled": 0,
             "screened": 0, "confirmed": 0}
    total_games = len(pending)
    processed_ids = set()
    budget_exhausted = False
    run_started = time.monotonic()
    if total_games > recent_full + old_sample:
        _note(on_progress,
              f"대규모 백로그 정책: 최근 {recent_full}판 전수 후 오래된 대국 "
              f"층화 표본 {old_sample}판 우선 · depth {depth} 유지"
              + (f" · 이번 실행 최대 {max_minutes}분, 나머지는 다음 실행에 재개"
                 if max_minutes else ""))
    service = None
    if any(gr["text"] is None and not gr.get("lazy_pgn") and not gr["file_id"].startswith("local:") for gr in groups):
        service = drive.build_service()
    try:
        main_hash = 16 if workers > 1 else hash_mb
        with engine_mod.Stockfish(
            sf_path, depth, threads=threads or None, hash_mb=main_hash
        ) as sf:
            pool = _EnginePool(sf, sf_path, depth, hash_mb, workers,
                               screening=screening, screen_depth=screen_depth,
                               screen_nodes=screen_nodes,
                               screen_candidate_loss=screen_candidate_loss)
            _note(on_progress,
                  f"분석 시작 (최근 대국부터 · 스크리닝 depth {screen_depth} → "
                  f"후보만 depth {depth} 확정, 워커 {workers}개 · {total_games}판 · "
                  "끝난 판부터 바로 복습 가능)")
            for group in groups:
                if budget_exhausted:
                    break
                file_id, games = group["file_id"], group["games"]
                if is_cancelled and is_cancelled():
                    raise InterruptedError("작업이 중단되었습니다.")
                if group.get("lazy_pgn"):
                    text = group["text"] or db.get_game_pgn(games[0]["game_id"])
                elif group["text"] is not None:
                    text = group["text"]
                else:
                    # 옛 게임: PGN 을 옮기거나 드라이브 접근이 끊겨도 나머지는 계속된다.
                    try:
                        if file_id.startswith("local:"):
                            text = limits.read_file_text_capped(
                                file_id[len("local:"):], label="PGN 파일")
                        else:
                            text = drive.read_text(service, file_id)
                    except Exception as exc:
                        _note(on_progress, f"PGN 읽기 실패, 건너뜀: {os.path.basename(file_id)} ({exc})")
                        for g in games:
                            try:
                                db.set_game_analysis_status(g["game_id"], "failed", error=str(exc)[:500],
                                                            finished_at=__import__("time").time_ns() // 1_000_000_000)
                            except Exception:
                                pass
                        continue

                wanted = {g["game_id"] for g in games}
                for game in parser.iter_games(text):
                    if is_cancelled and is_cancelled():
                        raise InterruptedError("작업이 중단되었습니다.")
                    if (max_minutes and processed_ids
                            and time.monotonic() - run_started >= max_minutes * 60):
                        budget_exhausted = True
                        break
                    gid = parser.game_id(game)
                    if gid not in wanted:
                        if (group["text"] is not None or group.get("lazy_pgn")) and len(games) == 1:
                            gid = games[0]["game_id"]
                        else:
                            continue
                    if db.is_excluded_game(gid) or not parser.is_standard_game(game):
                        # 다시 읽은 파일 내용만으로 기존 대국을 지우거나
                        # 제외 기록을 남기지 않는다. 분석에서 빼기만 한다.
                        _note(on_progress, "변종 대국 분석 제외")
                        continue
                    gsource = next(g["source"] for g in games if g["game_id"] == gid)
                    try:
                        db.set_game_analysis_status(gid, "running", started_at=__import__("time").time_ns() // 1_000_000_000)
                    except Exception:
                        pass
                    cache_hits = 0
                    cache_misses = 0
                    last_options_hash = ""
                    try:
                        lines = parser.extract_user_lines(
                            game, source=gsource, username=username, fallback_color=fallback
                        )
                        stats["games"] += 1
                        _count(
                            on_progress,
                            stats["games"],
                            total_games,
                            f"분석 중 {stats['games']}/{total_games} · "
                            f"{game.headers.get('White', '?')} vs {game.headers.get('Black', '?')} · "
                            + format_eta(time.monotonic() - run_started,
                                         stats["games"] - 1, total_games),
                        )
                        prepared = []
                        for ln in lines:
                            board = chess.Board(ln.fen_before)
                            try:
                                move = board.parse_san(ln.san)
                            except ValueError:
                                continue
                            prepared.append((ln, move))
                        if is_cancelled and is_cancelled():
                            raise InterruptedError("작업이 중단되었습니다.")
                        # 계산은 병렬, DB 저장은 아래에서 순차+배치 (#231).
                        computed = pool.compute(
                            [(ln.fen_before, move.uci()) for ln, move in prepared],
                            threshold=threshold, skip_lost=skip_lost)
                        decisions = {}
                        try:
                            decisions = db.get_decisions_map(gid)
                        except Exception:
                            decisions = {}
                        batch_losses = []
                        batch_evals = []
                        audit_items = []
                        for (ln, move), (res, cache_hit, prov) in zip(prepared, computed):
                            last_options_hash = prov.get("options_hash", "")
                            if cache_hit:
                                cache_hits += 1
                            else:
                                cache_misses += 1
                            loss_value = res.loss if res else prov.get("loss")
                            if loss_value is not None:
                                batch_losses.append((ln.ply, float(loss_value)))
                            dec = decisions.get(ln.ply)
                            batch_evals.append({
                                "decision_id": dec["id"] if dec else None,
                                "fen": ln.fen_before, "played_uci": move.uci(),
                                "best_san": res.best_san if res else prov.get("best_san", ""),
                                "loss": loss_value,
                                "eval_before": res.eval_before if res else prov.get("eval_before"),
                                "eval_after": res.eval_after if res else prov.get("eval_after"),
                                "engine_name": getattr(sf, "engine_name", "") or os.path.basename(sf.path),
                                "engine_version": getattr(sf, "engine_version", "") or "",
                                "depth": prov.get("depth", depth), "cache_hit": cache_hit,
                                "multipv": prov.get("multipv", 3),
                                "options_hash": prov.get("options_hash", ""),
                                "candidates": prov.get("candidates") or []})
                            if prov.get("stage") == "screening":
                                audit_items.append({
                                    "game_id": gid, "ply": ln.ply, "fen": ln.fen_before,
                                    "played_uci": move.uci(),
                                    "context_sans": ln.context_sans, "source": gsource,
                                    "screen_loss": prov.get("loss")})
                            if res is None:
                                continue
                            item = {
                                "fen": ln.fen_before, "ply": ln.ply,
                                "best_san": res.best_san, "my_san": res.my_san,
                                "reply_san": res.reply_san, "loss": res.loss,
                                "mate_before": res.mate_before, "mate_after": res.mate_after,
                                "best_line": res.best_line, "reply_line": res.reply_line,
                            }
                            theme = curriculum.classify(item)
                            mid = db.add_mistake(
                                fen=ln.fen_before,
                                context_sans=ln.context_sans,
                                my_san=res.my_san,
                                best_san=res.best_san,
                                eval_before=res.eval_before,
                                eval_after=res.eval_after,
                                loss=res.loss,
                                source_game_id=gid,
                                source=gsource,
                                ply=ln.ply,
                                reply_san=res.reply_san,
                                accepted_sans=res.accepted_sans,
                                best_line=res.best_line,
                                reply_line=res.reply_line,
                                mate_before=res.mate_before,
                                mate_after=res.mate_after,
                                theme=theme,
                                explanation=curriculum.explain(item, theme),
                                candidates=res.candidates, learn_san=res.learn_san,
                                forced=res.forced,
                            )
                            stats["mistakes"] += 0 if mid == 0 else 1
                            if mid and res.best_san:
                                pid = db.add_problem(
                                    fen=ln.fen_before,
                                    context_sans=ln.context_sans,
                                    target_san=res.learn_san or res.best_san,
                                    source_game_id=gid,
                                    source=gsource,
                                    ply=ln.ply,
                                    origin="mistake",
                                    mistake_id=mid,
                                )
                                if pid:
                                    stats["problems"] += 1
                        try:
                            db.enqueue_analysis_audit(audit_items)
                        except Exception:
                            pass
                        try:
                            db.save_analysis_batch(gid, batch_losses, batch_evals)
                        except Exception:
                            pass
                        try:
                            db.set_game_analysis_provenance(
                                gid,
                                engine_name=getattr(sf, "engine_name", "") or (os.path.basename(sf.path) if getattr(sf, "path", None) else "stockfish"),
                                depth=depth,
                                cache_hits=cache_hits,
                                cache_misses=cache_misses,
                                engine_version=getattr(sf, "engine_version", "") or "",
                                multipv=3, options_hash=last_options_hash,
                            )
                        except Exception:
                            pass
                        db.mark_game_analyzed(gid)
                        processed_ids.add(gid)
                        # 증분 결과: 전체가 끝나기 전에도 끝난 판의 카드는
                        # 이미 저장돼 있어 바로 복습할 수 있다 (#231).
                        _count(on_progress, len(processed_ids), total_games,
                               f"분석 중 {len(processed_ids)}/{total_games} · "
                               f"실수 {stats['mistakes']}개 · 복습문제 {stats['problems']}개 "
                               f"(지금부터 복습 가능) · "
                               + format_eta(time.monotonic() - run_started,
                                            len(processed_ids), total_games))
                    except InterruptedError:
                        raise
                    except engine_mod.EngineStartError as exc:
                        # 리소스 고갈로 엔진이 안 뜨면 다음 게임에서
                        # 또 시도하지 않는다. 풀을 닫고 즉시 중단한다.
                        try:
                            db.set_game_analysis_status(gid, "failed", error=str(exc)[:500], finished_at=__import__("time").time_ns() // 1_000_000_000)
                        except Exception:
                            pass
                        pool.close()
                        raise
                    except Exception as exc:
                        try:
                            db.set_game_analysis_status(gid, "failed", error=str(exc)[:500], finished_at=__import__("time").time_ns() // 1_000_000_000)
                        except Exception:
                            pass
                        processed_ids.add(gid)
                        _note(on_progress, f"게임 분석 실패, 건너뜀: {gid} ({exc})")
                        continue
            try:
                stats["filled"] = (0 if budget_exhausted
                                   else _fill_missing_replies_with(sf, on_progress))
            except Exception as exc:
                _note(on_progress, f"상대 응수 채우기 실패: {exc}")
            finally:
                stats["screened"] = pool.screened
                stats["confirmed"] = pool.confirmed
                pool.close()
    except InterruptedError:
        try:
            db.mark_analysis_cancelled([g["game_id"] for g in pending])
        except Exception:
            pass
        _note(on_progress, "분석이 중단되었습니다. 남은 게임은 다시 실행할 수 있습니다.")
        raise
    except engine_mod.EngineStartError as exc:
        _note(on_progress, str(exc))
        raise
    pending_remaining = max(0, len(pending) - len(processed_ids))
    if budget_exhausted and pending_remaining:
        _note(on_progress,
              f"이번 실행 시간 예산({max_minutes}분) 도달: {pending_remaining}판 남음. "
              "다시 분석을 누르면 이어서 합니다.")
    audit = {"audited": 0, "missed": 0}
    if not budget_exhausted:
        try:
            audit = _audit_screening_queue(cfg, on_progress, is_cancelled)
            stats["mistakes"] += audit.get("missed", 0)
        except (InterruptedError, engine_mod.EngineStartError):
            raise
        except Exception as exc:
            _note(on_progress, f"놓친 실수 감사 실패: {exc}")
    _note(on_progress, f"완료: 실수 {stats['mistakes']} / 복습문제 {stats['problems']}")
    return {
        **stats,
        "audit": audit,
        "games_total": db.game_counts(source)["total"],
        "pending_before": len(pending),
        "pending_remaining": pending_remaining,
        "budget_exhausted": budget_exhausted,
        "workers": workers,
        "elapsed_seconds": round(time.monotonic() - run_started, 1),
        "recent_full_games": recent_full,
        "old_sample_games": old_sample,
        "reason": "budget" if budget_exhausted and pending_remaining else "",
    }


_auto_dedupe_checked = False


def _auto_dedupe(result, on_progress=None, is_cancelled=None):
    """가져오기 뒤 중복을 자동 정리한다.

    앱 시작 뒤 첫 자동 동기화에서는 기존 중복도 확인하고, 이후에는
    새 대국이 들어왔을 때만 확인해 매번 전체를 훑지 않는다.
    정리 실패가 가져오기 성공을 뒤집지 않게 경고로만 남긴다.
    """
    global _auto_dedupe_checked
    first = not _auto_dedupe_checked
    _auto_dedupe_checked = True
    if not first and not int(result.get("new_games", 0) or 0):
        return result
    try:
        from core import dedupe
        cleaned = dedupe.auto_merge_if_needed(
            on_progress=on_progress, is_cancelled=is_cancelled)
        if cleaned.get("removed"):
            result["dedupe_removed"] = cleaned["removed"]
            _note(on_progress,
                  f"중복 대국 {cleaned['removed']}판 자동 정리 완료")
    except InterruptedError:
        raise
    except Exception as exc:  # noqa: BLE001
        result.setdefault("warnings", []).append(
            f"중복 자동 정리 실패: {exc}")
    return result


def auto_catch_up(cfg=None, on_progress=None, is_cancelled=None, **kwargs):
    # 동기화 잠금만 잡는다: 백그라운드 전체 확인 중에도 분석 가능 (#211).
    with jobs.named_job("sync", "가져오기"):
        result = _auto_catch_up_impl(
            cfg, on_progress=on_progress, is_cancelled=is_cancelled, **kwargs)
        return _auto_dedupe(result, on_progress, is_cancelled)


def download_all_history(cfg, on_progress=None, is_cancelled=None):
    """공식 Game History 전체 다운로드 (#227). 동기화 잠금을 공유한다."""
    from core import history_download
    db.init_db()
    purge_existing_variant_games(on_progress)
    with jobs.named_job("sync", "가져오기"):
        # 수동 실행은 완료 기록이 있어도 탭별 다운로드와 봇 탭
        # 확인까지 반드시 다시 돈다.
        result = history_download.download_all_history(
            cfg, on_progress=on_progress, is_cancelled=is_cancelled,
            force_bot_tab=True)
        result = _auto_dedupe(result, on_progress, is_cancelled)
    from core import chesscom as chesscom_mod
    if result.get("complete"):
        if result.get("expected_total") is not None:
            result["expected_total"] = int(result["expected_total"])
        result["full_complete"] = True
        chesscom_mod.update_sync_state("bot", status="ok", error="", until="")
        chesscom_mod.mark_full_fetch()
    else:
        result["history_download_recommended"] = True
        if result.get("error"):
            result.setdefault("warnings", []).append(result["error"])
    return _attach_completeness(result)

def analyze_mistakes(*args, **kwargs):
    with jobs.named_job("analysis", "분석"):
        return _analyze_mistakes_impl(*args, **kwargs)
