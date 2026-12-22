"""SQLite layer.

Two ideas drive the schema:

* ``mistakes`` is the main data. A mistake is a position where I lost real
  evaluation. Reviewing mistakes is the point of the whole app.
* ``problems`` is the sub feature. A problem is "show this line, type the
  next move". Problems derived from a mistake (``origin='mistake'``) get
  pushed harder than plain line problems.

Both tables carry their own SM-2 lite fields so spacing never mixes.
"""
from __future__ import annotations

import sqlite3
import threading
import json
import hashlib
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from core import sr as sr_mod
from core.sr import SRState
from core.utils import data_dir, ensure_dirs, now_ts

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER PRIMARY KEY,
    applied_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS games (
    game_id TEXT PRIMARY KEY,
    source TEXT NOT NULL CHECK(source IN ('bot','human')),
    file_id TEXT,
    modified_time TEXT,
    processed INTEGER DEFAULT 0,
    analyzed INTEGER DEFAULT 0,
    analysis_status TEXT DEFAULT 'none',
    analysis_error TEXT DEFAULT '',
    analysis_started_at INTEGER,
    analysis_finished_at INTEGER,
    pgn_text TEXT DEFAULT '',
    headers_json TEXT DEFAULT '',
    white_name TEXT DEFAULT '',
    black_name TEXT DEFAULT '',
    result TEXT DEFAULT '',
    played_at TEXT DEFAULT '',
    time_control TEXT DEFAULT '',
    white_elo INTEGER,
    black_elo INTEGER,
    opening TEXT DEFAULT '',
    eco TEXT DEFAULT '',
    import_source TEXT DEFAULT '',
    content_hash TEXT DEFAULT '',
    chesscom_id TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS game_classification_provenance (
    game_id TEXT PRIMARY KEY,
    opponent_type TEXT NOT NULL CHECK(opponent_type IN ('bot','human','coach','unknown')),
    classification_source TEXT NOT NULL DEFAULT '',
    opponent_name TEXT DEFAULT '',
    opponent_id TEXT DEFAULT '',
    confidence REAL DEFAULT 0.0,
    observed_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS excluded_games (
    game_id TEXT PRIMARY KEY,
    reason TEXT DEFAULT '',
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS import_files (
    file_id TEXT PRIMARY KEY,
    signature TEXT NOT NULL,
    processed_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    game_id TEXT NOT NULL,
    ply INTEGER NOT NULL,
    side TEXT NOT NULL,
    move_san TEXT NOT NULL,
    fen_before TEXT NOT NULL,
    source TEXT NOT NULL CHECK(source IN ('bot','human')),
    created_at INTEGER NOT NULL,
    clock_seconds REAL,
    phase TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS mistakes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fen TEXT NOT NULL,
    context_sans TEXT,
    my_san TEXT,
    best_san TEXT,
    reply_san TEXT DEFAULT '',
    eval_before REAL,
    eval_after REAL,
    loss REAL,
    source_game_id TEXT,
    source TEXT NOT NULL CHECK(source IN ('bot','human')),
    ply INTEGER,
    reviewed INTEGER DEFAULT 0,
    correct INTEGER DEFAULT 0,
    wrong INTEGER DEFAULT 0,
    last_seen INTEGER DEFAULT 0,
    last_wrong INTEGER DEFAULT 0,
    streak INTEGER DEFAULT 0,
    weight REAL DEFAULT 1.0,
    analyzed INTEGER DEFAULT 0,
    ease REAL DEFAULT 2.5,
    interval REAL DEFAULT 0.0,
    reps INTEGER DEFAULT 0,
    lapses INTEGER DEFAULT 0,
    due_at INTEGER DEFAULT 0,
    reviewed_at INTEGER DEFAULT 0,
    theme TEXT DEFAULT '',
    explanation TEXT DEFAULT '',
    created_at INTEGER DEFAULT 0,
    excluded INTEGER DEFAULT 0,
    filter_reason TEXT DEFAULT '',
    filter_pass INTEGER DEFAULT 0,
    filtered_at INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS problems (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fen TEXT NOT NULL,
    context_sans TEXT,
    target_san TEXT NOT NULL,
    source_game_id TEXT,
    source TEXT NOT NULL CHECK(source IN ('bot','human')),
    ply INTEGER,
    origin TEXT NOT NULL CHECK(origin IN ('mistake','line')),
    mistake_id INTEGER,
    correct INTEGER DEFAULT 0,
    wrong INTEGER DEFAULT 0,
    last_seen INTEGER DEFAULT 0,
    last_wrong INTEGER DEFAULT 0,
    streak INTEGER DEFAULT 0,
    weight REAL DEFAULT 1.0,
    enabled INTEGER DEFAULT 1,
    ease REAL DEFAULT 2.5,
    interval REAL DEFAULT 0.0,
    reps INTEGER DEFAULT 0,
    lapses INTEGER DEFAULT 0,
    due_at INTEGER DEFAULT 0,
    reviewed_at INTEGER DEFAULT 0,
    FOREIGN KEY(mistake_id) REFERENCES mistakes(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS review_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_type TEXT NOT NULL,
    item_id INTEGER NOT NULL,
    source TEXT NOT NULL,
    grade INTEGER NOT NULL,
    first_try INTEGER NOT NULL,
    reviewed_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_review_events_time ON review_events(reviewed_at);

CREATE TABLE IF NOT EXISTS engine_cache (
    cache_key TEXT PRIMARY KEY,
    fen TEXT NOT NULL,
    engine_name TEXT NOT NULL,
    engine_version TEXT NOT NULL,
    depth INTEGER NOT NULL,
    multipv INTEGER NOT NULL DEFAULT 1,
    options_hash TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_engine_cache_fen ON engine_cache(fen);

CREATE INDEX IF NOT EXISTS idx_games_source ON games(source);
CREATE INDEX IF NOT EXISTS idx_games_processed ON games(processed);
CREATE INDEX IF NOT EXISTS idx_games_analyzed ON games(analyzed);
CREATE INDEX IF NOT EXISTS idx_games_analysis_queue ON games(analysis_status, analyzed, played_at DESC);
CREATE INDEX IF NOT EXISTS idx_decisions_created ON decisions(created_at);
CREATE INDEX IF NOT EXISTS idx_decisions_game_id ON decisions(game_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_decisions_game_ply ON decisions(game_id, ply);

CREATE TABLE IF NOT EXISTS engine_evaluations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    game_id TEXT,
    decision_id INTEGER,
    fen TEXT NOT NULL,
    played_uci TEXT DEFAULT '',
    best_san TEXT DEFAULT '',
    loss REAL,
    eval_before REAL,
    eval_after REAL,
    engine_name TEXT DEFAULT '',
    engine_version TEXT DEFAULT '',
    depth INTEGER,
    cache_hit INTEGER DEFAULT 0,
    multipv INTEGER DEFAULT 1,
    options_hash TEXT DEFAULT '',
    candidates_json TEXT DEFAULT '[]',
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_engine_evaluations_game ON engine_evaluations(game_id, decision_id);

CREATE TABLE IF NOT EXISTS training_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_type TEXT NOT NULL DEFAULT 'problem',
    item_id INTEGER,
    problem_id INTEGER,
    mistake_id INTEGER,
    attempts INTEGER NOT NULL DEFAULT 1,
    hint_used INTEGER DEFAULT 0,
    hint_level INTEGER DEFAULT 0,
    revealed INTEGER DEFAULT 0,
    time_ms INTEGER,
    confidence REAL,
    candidate_san TEXT DEFAULT '',
    candidate_count INTEGER DEFAULT 0,
    candidates_json TEXT DEFAULT '[]',
    grade TEXT DEFAULT '',
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_training_attempts_item ON training_attempts(item_type, item_id, created_at);

CREATE TABLE IF NOT EXISTS decision_labels (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_id INTEGER NOT NULL,
    label_type TEXT NOT NULL,
    label_key TEXT NOT NULL,
    confidence REAL DEFAULT 0.0,
    source TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_decision_labels_decision ON decision_labels(decision_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_decision_labels_key
    ON decision_labels(decision_id, label_type, label_key);

CREATE TABLE IF NOT EXISTS explorations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    game_id TEXT,
    decision_id INTEGER,
    start_fen TEXT NOT NULL,
    moves_json TEXT DEFAULT '[]',
    prediction TEXT DEFAULT '',
    question TEXT DEFAULT '',
    result_summary TEXT DEFAULT '',
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_explorations_game ON explorations(game_id);
CREATE INDEX IF NOT EXISTS idx_explorations_decision ON explorations(decision_id);

CREATE INDEX IF NOT EXISTS idx_mistakes_source ON mistakes(source);
CREATE INDEX IF NOT EXISTS idx_mistakes_due_at ON mistakes(due_at);
CREATE INDEX IF NOT EXISTS idx_mistakes_analyzed ON mistakes(analyzed);
CREATE INDEX IF NOT EXISTS idx_problems_source ON problems(source);
CREATE INDEX IF NOT EXISTS idx_problems_origin ON problems(origin);
CREATE INDEX IF NOT EXISTS idx_problems_due_at ON problems(due_at);
CREATE INDEX IF NOT EXISTS idx_problems_enabled ON problems(enabled);
CREATE UNIQUE INDEX IF NOT EXISTS uq_mistakes_sig
    ON mistakes(fen, COALESCE(source_game_id,''), COALESCE(my_san,''), COALESCE(ply,0));
CREATE UNIQUE INDEX IF NOT EXISTS uq_problems_sig
    ON problems(fen, target_san, source);

CREATE TABLE IF NOT EXISTS analysis_audit_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    game_id TEXT NOT NULL,
    ply INTEGER NOT NULL,
    fen TEXT NOT NULL,
    played_uci TEXT NOT NULL,
    context_sans_json TEXT DEFAULT '[]',
    source TEXT NOT NULL CHECK(source IN ('bot','human')),
    screen_loss REAL,
    status TEXT NOT NULL DEFAULT 'pending',
    confirmed_loss REAL,
    missed INTEGER DEFAULT 0,
    created_at INTEGER NOT NULL,
    audited_at INTEGER,
    UNIQUE(game_id, ply)
);
CREATE INDEX IF NOT EXISTS idx_analysis_audit_pending
    ON analysis_audit_queue(status, screen_loss DESC);
"""


def db_path() -> Path:
    ensure_dirs()
    return data_dir() / "app.db"


class _PooledConnection:
    """스레드별 연결 재사용 (#213).

    게임마다 연결을 열고 닫으면 마지막 연결이 닫힐 때마다 WAL 체크포인트가
    돌아 가져오기가 게임당 수백 ms씩 느려진다. close()는 미커밋 트랜잭션만
    되돌리고 연결은 다음 호출을 위해 남긴다. DB 파일 교체(복구) 전에는
    close_pooled()로 실제로 닫는다.
    """

    def __init__(self, conn):
        object.__setattr__(self, "_conn", conn)

    def __getattr__(self, name):
        return getattr(object.__getattribute__(self, "_conn"), name)

    def __setattr__(self, name, value):
        setattr(object.__getattribute__(self, "_conn"), name, value)

    def close(self):
        conn = object.__getattribute__(self, "_conn")
        if conn.in_transaction:
            conn.rollback()

    def real_close(self):
        object.__getattribute__(self, "_conn").close()


_local = threading.local()


def close_pooled() -> None:
    pooled = getattr(_local, "pooled", None)
    if pooled is not None:
        try:
            pooled[1].real_close()
        except sqlite3.Error:
            pass
        _local.pooled = None


def connect() -> sqlite3.Connection:
    # 백그라운드 동기화와 분석이 동시에 돌 수 있게 WAL + busy timeout (#211).
    path = str(db_path())
    pooled = getattr(_local, "pooled", None)
    if pooled is not None and pooled[0] == path:
        return pooled[1]
    close_pooled()
    conn = sqlite3.connect(path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    # WAL + NORMAL: 게임마다 커밋해도 fsync 폭풍이 되지 않는다 (#213).
    conn.execute("PRAGMA synchronous = NORMAL")
    try:
        conn.execute("PRAGMA journal_mode = WAL")
    except sqlite3.Error:
        pass
    wrapped = _PooledConnection(conn)
    _local.pooled = (path, wrapped)
    return wrapped


_INIT_DONE=False
_INIT_PATH=None
LAST_INIT_MS=None
def init_db(force=False) -> None:
    global _INIT_DONE, _INIT_PATH, LAST_INIT_MS
    # 같은 DB 파일에 대해서만 초기화를 건너뛴다. 데이터 폴더가 바뀌면
    # 새 DB에도 스키마가 필요하므로 경로가 다르면 다시 초기화한다.
    path = str(db_path())
    if _INIT_DONE and _INIT_PATH == path and not force: return
    import time as _time; _t0=_time.monotonic()
    from core import backup as backup_mod

    backup_mod.rotate()  # 스키마를 건드리기 전에 현재 상태부터 보관한다.
    conn = connect()
    try:
        conn.executescript(SCHEMA)
        _migrate(conn)
        # 신원 없는 빈 껍데기 행은 시작할 때 정리한다 (백업은 위에서 완료).
        purge_empty_game_shells(conn)
        # 이전 실행이 분석 중에 죽으면 running에 갇혀 큐에도 안 들어가고
        # '미분석'으로만 남는다. 시작 시점에 running은 전부 stale이다.
        reset_stale_running_analysis(conn)
        conn.commit()
    finally:
        conn.close()
    # 옛 실수에도 테마/해설을 붙인다. 엔진을 다시 돌리지 않아서 금방 끝난다.
    from core import curriculum

    curriculum.backfill()
    from core import opportunities
    opportunities.backfill_decision_labels(limit=2000)
    _INIT_DONE=True; _INIT_PATH=path; LAST_INIT_MS=round((_time.monotonic()-_t0)*1000,1)


def _migrate(conn: sqlite3.Connection) -> None:
    """이미 만들어진 DB 에 새 컬럼을 붙인다(재분석 없이 쓰게)."""
    ver_row = conn.execute("SELECT MAX(version) v FROM schema_version").fetchone()
    ver = int(ver_row["v"] or 0) if ver_row else 0

    gcols = {r["name"] for r in conn.execute("PRAGMA table_info(games)").fetchall()}
    for name, definition in {
        "analysis_status": "TEXT DEFAULT 'none'",
        "analysis_error": "TEXT DEFAULT ''",
        "analysis_started_at": "INTEGER",
        "analysis_finished_at": "INTEGER",
        "pgn_text": "TEXT DEFAULT ''",
        "headers_json": "TEXT DEFAULT ''",
        "white_name": "TEXT DEFAULT ''",
        "black_name": "TEXT DEFAULT ''",
        "result": "TEXT DEFAULT ''",
        "played_at": "TEXT DEFAULT ''",
        "time_control": "TEXT DEFAULT ''",
    }.items():
        if name not in gcols:
            conn.execute(f"ALTER TABLE games ADD COLUMN {name} {definition}")

    cols = {r["name"] for r in conn.execute("PRAGMA table_info(mistakes)").fetchall()}
    for name, definition in {
        "reply_san": "TEXT DEFAULT ''", "accepted_sans": "TEXT DEFAULT '[]'",
        "best_line": "TEXT DEFAULT '[]'", "reply_line": "TEXT DEFAULT '[]'",
        "mate_before": "INTEGER", "mate_after": "INTEGER",
        "theme": "TEXT DEFAULT ''", "explanation": "TEXT DEFAULT ''",
        "created_at": "INTEGER DEFAULT 0", "excluded": "INTEGER DEFAULT 0",
        "filter_reason": "TEXT DEFAULT ''", "filter_pass": "INTEGER DEFAULT 0",
        "filtered_at": "INTEGER DEFAULT 0",
    }.items():
        if name not in cols:
            conn.execute(f"ALTER TABLE mistakes ADD COLUMN {name} {definition}")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_mistakes_theme ON mistakes(theme)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS excluded_games "
        "(game_id TEXT PRIMARY KEY, reason TEXT DEFAULT '', created_at INTEGER NOT NULL)"
    )

    # decisions table (for existing DBs)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS decisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            game_id TEXT NOT NULL,
            ply INTEGER NOT NULL,
            side TEXT NOT NULL,
            move_san TEXT NOT NULL,
            fen_before TEXT NOT NULL,
            source TEXT NOT NULL CHECK(source IN ('bot','human')),
            created_at INTEGER NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_decisions_game_id ON decisions(game_id)")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_decisions_game_ply ON decisions(game_id, ply)")
    dcols = {r["name"] for r in conn.execute("PRAGMA table_info(decisions)")}
    for name, definition in {"opportunity_scanned": "INTEGER DEFAULT 0", "engine_loss": "REAL"}.items():
        if name not in dcols:
            conn.execute(f"ALTER TABLE decisions ADD COLUMN {name} {definition}")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS decision_labels (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            decision_id INTEGER NOT NULL,
            label_type TEXT NOT NULL,
            label_key TEXT NOT NULL,
            confidence REAL DEFAULT 0.0,
            source TEXT NOT NULL DEFAULT '',
            created_at INTEGER NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_decision_labels_decision ON decision_labels(decision_id)")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_decision_labels_key "
        "ON decision_labels(decision_id, label_type, label_key)"
    )

    # explorations table (what-if branches)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS explorations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            game_id TEXT,
            decision_id INTEGER,
            start_fen TEXT NOT NULL,
            moves_json TEXT DEFAULT '[]',
            prediction TEXT DEFAULT '',
            result_summary TEXT DEFAULT '',
            created_at INTEGER NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_explorations_game ON explorations(game_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_explorations_decision ON explorations(decision_id)")

    pcols = {r["name"] for r in conn.execute("PRAGMA table_info(problems)")}
    if "exploration_id" not in pcols:
        conn.execute("ALTER TABLE problems ADD COLUMN exploration_id INTEGER REFERENCES explorations(id)")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS engine_cache (
            cache_key TEXT PRIMARY KEY,
            fen TEXT NOT NULL,
            engine_name TEXT NOT NULL,
            engine_version TEXT NOT NULL,
            depth INTEGER NOT NULL,
            multipv INTEGER NOT NULL DEFAULT 1,
            options_hash TEXT NOT NULL DEFAULT '',
            payload_json TEXT NOT NULL,
            created_at INTEGER NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_engine_cache_fen ON engine_cache(fen)")

    gcols2 = {r["name"] for r in conn.execute("PRAGMA table_info(games)").fetchall()}
    for name, definition in {
        "last_analysis_engine": "TEXT DEFAULT ''",
        "last_analysis_depth": "INTEGER",
        "last_analysis_cache_hits": "INTEGER DEFAULT 0",
        "last_analysis_cache_misses": "INTEGER DEFAULT 0",
    }.items():
        if name not in gcols2:
            conn.execute(f"ALTER TABLE games ADD COLUMN {name} {definition}")

    # canonical context (#176) + training attempts (#120)
    gcols3 = {r["name"] for r in conn.execute("PRAGMA table_info(games)")}
    for name, definition in {
        "white_elo": "INTEGER", "black_elo": "INTEGER",
        "opening": "TEXT DEFAULT ''", "eco": "TEXT DEFAULT ''",
        "import_source": "TEXT DEFAULT ''", "content_hash": "TEXT DEFAULT ''",
        "last_analysis_engine_version": "TEXT DEFAULT ''",
    }.items():
        if name not in gcols3:
            conn.execute(f"ALTER TABLE games ADD COLUMN {name} {definition}")
    dcols2 = {r["name"] for r in conn.execute("PRAGMA table_info(decisions)")}
    for name, definition in {"clock_seconds": "REAL", "phase": "TEXT DEFAULT ''"}.items():
        if name not in dcols2:
            conn.execute(f"ALTER TABLE decisions ADD COLUMN {name} {definition}")
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS engine_evaluations (
            id INTEGER PRIMARY KEY AUTOINCREMENT, game_id TEXT, decision_id INTEGER,
            fen TEXT NOT NULL, played_uci TEXT DEFAULT '', best_san TEXT DEFAULT '',
            loss REAL, eval_before REAL, eval_after REAL, engine_name TEXT DEFAULT '',
            engine_version TEXT DEFAULT '', depth INTEGER, cache_hit INTEGER DEFAULT 0,
            created_at INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS idx_engine_evaluations_game ON engine_evaluations(game_id, decision_id);
        CREATE TABLE IF NOT EXISTS training_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT, item_type TEXT NOT NULL DEFAULT 'problem',
            item_id INTEGER, problem_id INTEGER, mistake_id INTEGER,
            attempts INTEGER NOT NULL DEFAULT 1, hint_used INTEGER DEFAULT 0,
            revealed INTEGER DEFAULT 0, time_ms INTEGER, confidence REAL,
            candidate_san TEXT DEFAULT '', grade TEXT DEFAULT '', created_at INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS idx_training_attempts_item ON training_attempts(item_type, item_id, created_at);
    """)
    if "chesscom_id" not in {r["name"] for r in conn.execute("PRAGMA table_info(games)")}:
        conn.execute("ALTER TABLE games ADD COLUMN chesscom_id TEXT DEFAULT ''")
    # backfill context + decision dates from headers/played_at.
    # #213: 전체 게임 스캔+행별 UPDATE는 마이그레이션 때 한 번만 한다.
    # 매 시작마다 하면 10만 판에서 시작이 수십 초씩 늦어진다.
    _backfill_rows = conn.execute(
        "SELECT game_id, headers_json, played_at, pgn_text FROM games").fetchall() if ver < 3 else []
    for row in _backfill_rows:
        try:
            h = json.loads(row["headers_json"] or "{}")
        except Exception:
            h = {}
        ts = parse_game_timestamp(h) or parse_game_timestamp({"Date": row["played_at"] or ""})
        conn.execute(
            "UPDATE games SET white_elo=COALESCE(white_elo,?), black_elo=COALESCE(black_elo,?), "
            "opening=CASE WHEN COALESCE(opening,'')='' THEN ? ELSE opening END, "
            "eco=CASE WHEN COALESCE(eco,'')='' THEN ? ELSE eco END, "
            "content_hash=CASE WHEN COALESCE(content_hash,'')='' THEN ? ELSE content_hash END WHERE game_id=?",
            (_int_or_none(h.get("WhiteElo")), _int_or_none(h.get("BlackElo")),
             h.get("Opening", "") or "", h.get("ECO", "") or "",
             hashlib.sha256((row["pgn_text"] or "").encode()).hexdigest() if row["pgn_text"] else "",
             row["game_id"]))
        _m = re.search(r"chess\.com/game/[a-z]+/(\d+)",
                       str(h.get("Link") or h.get("Site") or ""))
        if _m:
            conn.execute("UPDATE games SET chesscom_id=? WHERE game_id=?",
                         (_m.group(1), row["game_id"]))
        if ts:
            conn.execute("UPDATE decisions SET created_at=? WHERE game_id=?", (ts, row["game_id"]))
    # provenance (#189): 후보/MultiPV/옵션을 남기고 재분석 행이 쌓이지 않게 한다.
    ecols = {r["name"] for r in conn.execute("PRAGMA table_info(engine_evaluations)")}
    for name, definition in {
        "multipv": "INTEGER DEFAULT 1", "options_hash": "TEXT DEFAULT ''",
        "candidates_json": "TEXT DEFAULT '[]'",
    }.items():
        if name not in ecols:
            conn.execute(f"ALTER TABLE engine_evaluations ADD COLUMN {name} {definition}")
    if ver < 3:
        conn.execute(
        "DELETE FROM engine_evaluations WHERE game_id IS NOT NULL AND decision_id IS NOT NULL "
        "AND id NOT IN (SELECT MAX(id) FROM engine_evaluations "
        "WHERE game_id IS NOT NULL AND decision_id IS NOT NULL GROUP BY game_id, decision_id)")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_engine_evaluations_decision "
        "ON engine_evaluations(game_id, decision_id) "
        "WHERE game_id IS NOT NULL AND decision_id IS NOT NULL")
    if "chesscom_id" not in {r["name"] for r in conn.execute("PRAGMA table_info(games)")}:
        conn.execute("ALTER TABLE games ADD COLUMN chesscom_id TEXT DEFAULT ''")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_games_chesscom_id ON games(chesscom_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_games_analysis_queue ON games(analysis_status, analyzed, played_at DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_decisions_created ON decisions(created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_decisions_unscanned ON decisions(opportunity_scanned, created_at DESC)")
    # #231 missed-mistake audit queue (existing DBs)
    conn.execute("""CREATE TABLE IF NOT EXISTS analysis_audit_queue (
        id INTEGER PRIMARY KEY AUTOINCREMENT, game_id TEXT NOT NULL, ply INTEGER NOT NULL,
        fen TEXT NOT NULL, played_uci TEXT NOT NULL, context_sans_json TEXT DEFAULT '[]',
        source TEXT NOT NULL CHECK(source IN ('bot','human')), screen_loss REAL,
        status TEXT NOT NULL DEFAULT 'pending', confirmed_loss REAL, missed INTEGER DEFAULT 0,
        created_at INTEGER NOT NULL, audited_at INTEGER, UNIQUE(game_id, ply))""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_analysis_audit_pending ON analysis_audit_queue(status, screen_loss DESC)")
    _ensure_columns(conn, "mistakes", {"analysis_stage": "TEXT DEFAULT 'confirmed'"})
    # #236: MultiPV 후보·배울 수·어쩔수 여부. 옛 카드는 비어 있고
    # accepted_sans만으로 등급을 매긴다(재분석 없이 동작).
    _ensure_columns(conn, "mistakes", {
        "candidates_json": "TEXT DEFAULT '[]'", "learn_san": "TEXT DEFAULT ''",
        "forced": "INTEGER DEFAULT 0"})
    _ensure_columns(conn, "training_attempts", {
        "move_grade": "TEXT DEFAULT ''", "threat_choice": "TEXT DEFAULT ''",
        "cause": "TEXT DEFAULT ''", "learn_san": "TEXT DEFAULT ''"})
    conn.execute("CREATE INDEX IF NOT EXISTS idx_decision_labels_type_key ON decision_labels(label_type, label_key, decision_id)")
    gcols4 = {r["name"] for r in conn.execute("PRAGMA table_info(games)")}
    for name, definition in {
        "last_analysis_multipv": "INTEGER",
        "last_analysis_options_hash": "TEXT DEFAULT ''",
    }.items():
        if name not in gcols4:
            conn.execute(f"ALTER TABLE games ADD COLUMN {name} {definition}")
    # #184 hint level / candidate list, #185 exploration question
    for table, columns in {
        "training_attempts": {"hint_level": "INTEGER DEFAULT 0",
                              "candidate_count": "INTEGER DEFAULT 0",
                              "candidates_json": "TEXT DEFAULT '[]'"},
        "explorations": {"question": "TEXT DEFAULT ''"},
    }.items():
        existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        for name, definition in columns.items():
            if existing and name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
    # #225: 봇/사람 분류 provenance. 기간 한정 봇이 사라져도 가져오기
    # 시점 분류가 남도록 additive 테이블로 둔다 (기존 CHECK 재구축 없음).
    _ensure_provenance(conn)
    if ver < 3:
        conn.execute("INSERT OR IGNORE INTO schema_version(version, applied_at) VALUES (3, ?)", (now_ts(),))
    if ver < 2:
        conn.execute("INSERT OR IGNORE INTO schema_version(version, applied_at) VALUES (2, ?)", (now_ts(),))
    if ver < 1:
        conn.execute("INSERT OR IGNORE INTO schema_version(version, applied_at) VALUES (1, ?)", (now_ts(),))


def _row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    return {k: row[k] for k in row.keys()}


def row_to_sr(row: Dict[str, Any]) -> SRState:
    return SRState(
        ease=row.get("ease") or 2.5,
        interval=row.get("interval") or 0.0,
        reps=row.get("reps") or 0,
        lapses=row.get("lapses") or 0,
        due_at=row.get("due_at") or 0,
        reviewed_at=row.get("reviewed_at") or 0,
        streak=row.get("streak") or 0,
        correct=row.get("correct") or 0,
        wrong=row.get("wrong") or 0,
        last_wrong=row.get("last_wrong") or 0,
    )


def _clamp_weight(v: float) -> float:
    if v < 0.10:
        return 0.10
    if v > 5.0:
        return 5.0
    return round(v, 3)


def mistake_weight(state: SRState) -> float:
    """약점 가중치. 틀린 횟수가 지배적이고, 최근/미복습이면 보정."""
    now = now_ts()
    base = (state.wrong or 0) * 2.0 - (state.correct or 0) * 0.8
    lw = state.last_wrong or 0
    if lw:
        age = now - lw
        if age < 86400:
            base += 1.2
        elif age < 3 * 86400:
            base += 0.8
        elif age < 7 * 86400:
            base += 0.4
    if state.reviewed_at:
        age = now - state.reviewed_at
        if age >= 14 * 86400:
            base += 1.0
        elif age >= 7 * 86400:
            base += 0.6
    streak = state.streak or 0
    if streak >= 6:
        base -= 0.8
    elif streak >= 3:
        base -= 0.5 * (streak / 3.0)
    return _clamp_weight(max(0.15, base))


def problem_weight(state: SRState, origin: str) -> float:
    """서브 기능 문제 가중치. 실수에서 파생된 문제에 보너스."""
    now = now_ts()
    base = (state.wrong or 0) * 2.0 - (state.correct or 0) * 0.8
    if origin == "mistake":
        base += 0.8
    lw = state.last_wrong or 0
    if lw:
        age = now - lw
        if age < 86400:
            base += 1.0
        elif age < 3 * 86400:
            base += 0.6
    if state.reviewed_at:
        age = now - state.reviewed_at
        if age >= 14 * 86400:
            base += 0.8
        elif age >= 7 * 86400:
            base += 0.5
    streak = state.streak or 0
    if streak >= 5:
        base -= 0.6
    elif streak >= 3:
        base -= 0.4 * (streak / 3.0)
    return _clamp_weight(max(0.10, base))


# --------------------------------------------------------------------------
# games
# --------------------------------------------------------------------------

def _int_or_none(v):
    try:
        return int(float(str(v).strip()))
    except Exception:
        return None


def parse_game_timestamp(headers) -> Optional[int]:
    """PGN UTCDate/UTCTime 또는 Date를 epoch로. 없으면 None (#176)."""
    headers = headers or {}
    date = str(headers.get("UTCDate") or headers.get("Date") or "").strip()
    time = str(headers.get("UTCTime") or headers.get("Time") or "00:00:00").strip()
    m = re.match(r"(\d{4})\.(\d{2})\.(\d{2})", date)
    if not m or "?" in date:
        return None
    tm = re.match(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", time)
    hh, mm, ss = (int(tm.group(1)), int(tm.group(2)), int(tm.group(3) or 0)) if tm else (0, 0, 0)
    try:
        return int(datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), hh, mm, ss, tzinfo=timezone.utc).timestamp())
    except ValueError:
        return None


def _chesscom_id_from_headers(headers) -> str:
    m = re.search(r"chess\.com/game/[a-z]+/(\d+)",
                  str((headers or {}).get("Link") or (headers or {}).get("Site") or ""))
    return m.group(1) if m else ""


def upsert_game(
    game_id: str,
    source: str,
    file_id: Optional[str] = None,
    modified_time: Optional[str] = None,
    pgn_text: str = "",
    headers: Optional[Dict[str, Any]] = None,
) -> None:
    headers = headers or {}
    conn = connect()
    try:
        conn.execute(
            """
            INSERT INTO games (game_id, source, file_id, modified_time, processed, analysis_status,
                              pgn_text, headers_json, white_name, black_name, result, played_at, time_control,
                              white_elo, black_elo, opening, eco, import_source, content_hash, chesscom_id)
            VALUES (?, ?, ?, ?, 0, COALESCE(NULLIF(?, ''), 'none'), ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(game_id) DO UPDATE SET
                source=CASE WHEN EXISTS (
                    SELECT 1 FROM game_classification_provenance p
                    WHERE p.game_id=games.game_id
                      AND p.opponent_type IN ('bot','human'))
                  THEN games.source ELSE excluded.source END,
                file_id=COALESCE(excluded.file_id, games.file_id),
                modified_time=COALESCE(excluded.modified_time, games.modified_time),
                pgn_text=COALESCE(NULLIF(excluded.pgn_text,''), games.pgn_text),
                headers_json=COALESCE(NULLIF(excluded.headers_json,''), games.headers_json),
                white_name=COALESCE(NULLIF(excluded.white_name,''), games.white_name),
                black_name=COALESCE(NULLIF(excluded.black_name,''), games.black_name),
                result=COALESCE(NULLIF(excluded.result,''), games.result),
                played_at=COALESCE(NULLIF(excluded.played_at,''), games.played_at),
                time_control=COALESCE(NULLIF(excluded.time_control,''), games.time_control),
                white_elo=COALESCE(excluded.white_elo, games.white_elo),
                black_elo=COALESCE(excluded.black_elo, games.black_elo),
                opening=COALESCE(NULLIF(excluded.opening,''), games.opening),
                eco=COALESCE(NULLIF(excluded.eco,''), games.eco),
                import_source=COALESCE(NULLIF(excluded.import_source,''), games.import_source),
                content_hash=COALESCE(NULLIF(excluded.content_hash,''), games.content_hash),
                chesscom_id=COALESCE(NULLIF(excluded.chesscom_id,''), games.chesscom_id)
            """,
            (
                game_id,
                source,
                file_id,
                modified_time,
                "",
                pgn_text or "",
                json.dumps(headers, ensure_ascii=False),
                headers.get("White", "") or "",
                headers.get("Black", "") or "",
                headers.get("Result", "") or "",
                headers.get("Date", "") or headers.get("UTCDate", "") or "",
                headers.get("TimeControl", "") or "",
                _int_or_none(headers.get("WhiteElo")),
                _int_or_none(headers.get("BlackElo")),
                headers.get("Opening", "") or "",
                headers.get("ECO", "") or "",
                "chesscom" if (headers.get("Link") or "chess.com" in str(headers.get("Site", ""))) else "local",
                hashlib.sha256((pgn_text or "").encode()).hexdigest() if pgn_text else "",
                _chesscom_id_from_headers(headers),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def _headers_from_pgn_text(pgn_text: str) -> Dict[str, str]:
    """PGN 헤더 태그만 정규식으로 뽑는다 (빈 행 신원 복구용)."""
    headers: Dict[str, str] = {}
    for key, value in re.findall(r'\[(\w+)\s+"([^"]*)"\]', pgn_text or ""):
        headers.setdefault(key, value)
    return headers


def purge_empty_game_shells(conn=None) -> int:
    """신원이 전혀 없는 빈 games 행(껍데기)만 지우고 개수를 돌려준다.

    실기기 2026-12-21: 모름 8행이 전부 white/black/result/played_at/
    chesscom_id 빈 문자열에 provenance도 없었다. 헤더 컬럼
    (pgn_text/headers_json/white_name 등)이 나중에 ALTER TABLE로
    붙으면서 옛 행은 기본값 ''를 받았고, 같은 game_id로 다시
    upsert되지 않은 행이 껍데기로 남았다. 확보 수가 전체를 넘어
    (458/450) 완료 판정을 막았다.

    실제 대국은 절대 지우지 않는다. 지우는 조건은 전부 만족할 때만:
    선수/결과/날짜/chesscom_id가 비고, pgn_text와 headers_json에도
    신원이 없고, 명시 분류(bot/human/coach)가 없고, 실수/문제/결정
    기록이 하나도 연결돼 있지 않을 때. pgn_text에 헤더가 있으면
    지우는 대신 신원을 복구한다.
    """
    own = conn is None
    conn = conn or connect()
    try:
        _ensure_provenance(conn)
        tables = {r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        rows = conn.execute(
            "SELECT game_id, pgn_text, headers_json, white_name, "
            "black_name, result, played_at, chesscom_id FROM games "
            "WHERE COALESCE(white_name,'')='' "
            "AND COALESCE(black_name,'')='' "
            "AND COALESCE(result,'')='' "
            "AND COALESCE(played_at,'')='' "
            "AND COALESCE(chesscom_id,'')=''").fetchall()
        removed = 0
        for row in rows:
            gid = row["game_id"]
            headers: Dict[str, Any] = {}
            try:
                parsed = json.loads(row["headers_json"] or "{}")
                if isinstance(parsed, dict):
                    headers = parsed
            except Exception:
                headers = {}
            if not headers:
                headers = _headers_from_pgn_text(row["pgn_text"] or "")
            white = str(headers.get("White") or "").strip()
            black = str(headers.get("Black") or "").strip()
            result = str(headers.get("Result") or "").strip()
            played = str(headers.get("Date")
                         or headers.get("UTCDate") or "").strip()
            chesscom_id = _chesscom_id_from_headers(headers)
            if white or black or result or played or chesscom_id:
                # 신원이 복구되는 실제 대국이다. 지우지 않고 채운다.
                conn.execute(
                    "UPDATE games SET white_name=?, black_name=?, "
                    "result=?, played_at=?, chesscom_id=? WHERE game_id=?",
                    (white, black, result, played, chesscom_id, gid))
                continue
            if (row["pgn_text"] or "").strip():
                continue  # 수순이 있으면 실제 대국일 수 있어 남긴다.
            prov = conn.execute(
                "SELECT opponent_type FROM game_classification_provenance "
                "WHERE game_id=?", (gid,)).fetchone()
            if prov and prov[0] in ("bot", "human", "coach"):
                continue
            has_refs = False
            # problems는 fen/target_san을 자체 보유해 대국 행 없이도
            # 훈련할 수 있다. 껍데기에만 연결된 문제는 기록을 보존한 채
            # 연결만 끊고 껍데기를 지운다(실기기: 문제 2~9개 연결된
            # 빈 행 4개가 모름으로 남아 완료 판정을 막았다).
            for table, column in (("mistakes", "source_game_id"),
                                  ("decisions", "game_id")):
                if table in tables and conn.execute(
                        f"SELECT 1 FROM {table} WHERE {column}=? LIMIT 1",
                        (gid,)).fetchone():
                    has_refs = True
                    break
            if has_refs:
                continue
            if "problems" in tables:
                conn.execute(
                    "UPDATE problems SET source_game_id='' "
                    "WHERE source_game_id=?", (gid,))
            conn.execute(
                "DELETE FROM game_classification_provenance "
                "WHERE game_id=?", (gid,))
            conn.execute("DELETE FROM games WHERE game_id=?", (gid,))
            removed += 1
        if own:
            conn.commit()
        return removed
    finally:
        if own:
            conn.close()


def get_engine_cache(
    cache_key: str,
) -> Optional[Dict[str, Any]]:
    conn = connect()
    try:
        row = conn.execute(
            "SELECT payload_json FROM engine_cache WHERE cache_key=?",
            (cache_key,),
        ).fetchone()
        if not row:
            return None
        try:
            return json.loads(row["payload_json"])
        except Exception:
            return None
    finally:
        conn.close()


def put_engine_cache(
    cache_key: str,
    *,
    fen: str,
    engine_name: str,
    engine_version: str,
    depth: int,
    multipv: int,
    options_hash: str,
    payload: Dict[str, Any],
) -> None:
    conn = connect()
    try:
        conn.execute(
            """
            INSERT INTO engine_cache(cache_key, fen, engine_name, engine_version, depth, multipv, options_hash, payload_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                fen=excluded.fen,
                engine_name=excluded.engine_name,
                engine_version=excluded.engine_version,
                depth=excluded.depth,
                multipv=excluded.multipv,
                options_hash=excluded.options_hash,
                payload_json=excluded.payload_json,
                created_at=excluded.created_at
            """,
            (
                cache_key,
                fen,
                engine_name,
                engine_version,
                int(depth),
                int(multipv),
                options_hash or "",
                json.dumps(payload, ensure_ascii=False),
                now_ts(),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def replace_decisions(game_id: str, decisions: List[Dict[str, Any]]) -> None:
    conn = connect()
    try:
        existing = {r["ply"]: dict(r) for r in conn.execute("SELECT * FROM decisions WHERE game_id=?", (game_id,))}
        keep = {int(d.get("ply") or 0) for d in decisions}
        for ply, old in existing.items():
            if ply not in keep:
                conn.execute("DELETE FROM decision_labels WHERE decision_id=?", (old["id"],))
                conn.execute("DELETE FROM decisions WHERE id=?", (old["id"],))
        for d in decisions:
            old = existing.get(int(d.get("ply") or 0))
            if old and any(old[key] != (d.get(key) or "") for key in ("fen_before", "move_san", "source")):
                conn.execute("DELETE FROM decision_labels WHERE decision_id=? AND source='board'", (old["id"],))
                conn.execute("UPDATE decisions SET opportunity_scanned=0, engine_loss=NULL WHERE id=?", (old["id"],))
            conn.execute(
                """
                INSERT INTO decisions(game_id, ply, side, move_san, fen_before, source, created_at, clock_seconds, phase)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(game_id, ply) DO UPDATE SET
                    side=excluded.side, move_san=excluded.move_san,
                    fen_before=excluded.fen_before, source=excluded.source,
                    created_at=excluded.created_at,
                    clock_seconds=COALESCE(excluded.clock_seconds, decisions.clock_seconds),
                    phase=CASE WHEN excluded.phase<>'' THEN excluded.phase ELSE decisions.phase END
                """,
                (
                    game_id,
                    int(d.get("ply") or 0),
                    d.get("side") or "",
                    d.get("move_san") or "",
                    d.get("fen_before") or "",
                    d.get("source") or "human",
                    int(d.get("created_at") or now_ts()),
                    d.get("clock_seconds"),
                    d.get("phase") or "",
                ),
            )
        conn.commit()
    finally:
        conn.close()


def save_decision_loss(game_id: str, ply: int, loss: float) -> None:
    conn = connect()
    try:
        conn.execute("UPDATE decisions SET engine_loss=? WHERE game_id=? AND ply=?",
                     (max(0.0, float(loss)), game_id, int(ply)))
        conn.commit()
    finally:
        conn.close()


def get_decision(game_id: str, ply: int) -> Optional[Dict[str, Any]]:
    """게임+ply로 단일 의사결정을 찾는다(없으면 None)."""
    conn = connect()
    try:
        row = conn.execute(
            "SELECT * FROM decisions WHERE game_id=? AND ply=?",
            (game_id, int(ply)),
        ).fetchone()
        return _row_to_dict(row) if row else None
    finally:
        conn.close()


def add_decision_label(
    decision_id: int,
    label_type: str,
    label_key: str,
    confidence: float = 0.0,
    source: str = "",
) -> bool:
    """한 의사결정에 라벨을 추가한다. 같은 (decision, type, key)는 중복 저장되지 않는다.

    Returns True when a new label was inserted, False when it was a duplicate.
    """
    conn = connect()
    try:
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO decision_labels(decision_id, label_type, label_key, confidence, source, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (int(decision_id), label_type, label_key, float(confidence or 0.0), source or "", now_ts()),
        )
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def replace_decision_labels(decision_id: int, labels: List[Dict[str, Any]]) -> None:
    """그 의사결정의 라벨을 주어진 목록으로 교체한다(중복 키는 무시)."""
    conn = connect()
    try:
        conn.execute("DELETE FROM decision_labels WHERE decision_id=?", (int(decision_id),))
        for lab in labels:
            conn.execute(
                """
                INSERT OR IGNORE INTO decision_labels(decision_id, label_type, label_key, confidence, source, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    int(decision_id),
                    lab.get("label_type") or "",
                    lab.get("label_key") or "",
                    float(lab.get("confidence") or 0.0),
                    lab.get("source") or "",
                    int(lab.get("created_at") or now_ts()),
                ),
            )
        conn.commit()
    finally:
        conn.close()


def list_decision_labels(decision_id: int) -> List[Dict[str, Any]]:
    conn = connect()
    try:
        rows = conn.execute(
            "SELECT * FROM decision_labels WHERE decision_id=? ORDER BY id",
            (int(decision_id),),
        ).fetchall()
        return [_row_to_dict(r) for r in rows]
    finally:
        conn.close()


def import_file_unchanged(file_id: str, signature: str) -> bool:
    conn = connect()
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS import_files "
            "(file_id TEXT PRIMARY KEY, signature TEXT NOT NULL, processed_at INTEGER NOT NULL)"
        )
        row = conn.execute(
            "SELECT signature FROM import_files WHERE file_id=?", (file_id,)
        ).fetchone()
        return bool(row and row["signature"] == signature)
    finally:
        conn.close()


def mark_import_file(file_id: str, signature: str) -> None:
    conn = connect()
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS import_files "
            "(file_id TEXT PRIMARY KEY, signature TEXT NOT NULL, processed_at INTEGER NOT NULL)"
        )
        conn.execute(
            "INSERT INTO import_files(file_id, signature, processed_at) VALUES(?,?,?) "
            "ON CONFLICT(file_id) DO UPDATE SET signature=excluded.signature, "
            "processed_at=excluded.processed_at",
            (file_id, signature, now_ts()),
        )
        conn.commit()
    finally:
        conn.close()


def import_file_signatures() -> Dict[str, str]:
    """모든 import 지문을 한 번의 연결로 읽는다 (#209 전체 확인 속도)."""
    conn = connect()
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS import_files "
            "(file_id TEXT PRIMARY KEY, signature TEXT NOT NULL, processed_at INTEGER NOT NULL)"
        )
        return {r["file_id"]: r["signature"] for r in conn.execute(
            "SELECT file_id, signature FROM import_files")}
    finally:
        conn.close()


def mark_import_files(marks: Dict[str, str]) -> None:
    """import 지문을 한 번의 연결/커밋으로 기록한다 (#209)."""
    if not marks:
        return
    conn = connect()
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS import_files "
            "(file_id TEXT PRIMARY KEY, signature TEXT NOT NULL, processed_at INTEGER NOT NULL)"
        )
        ts = now_ts()
        conn.executemany(
            "INSERT INTO import_files(file_id, signature, processed_at) VALUES(?,?,?) "
            "ON CONFLICT(file_id) DO UPDATE SET signature=excluded.signature, "
            "processed_at=excluded.processed_at",
            [(fid, sig, ts) for fid, sig in marks.items()],
        )
        conn.commit()
    finally:
        conn.close()


def game_ids_by_chesscom_id() -> dict:
    """Chess.com 숫자 ID -> game_id (헤더 표기가 달라도 중복 방지)."""
    init_db()
    conn = connect()
    try:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(games)")}
        if "chesscom_id" not in cols:
            return {}
        return {r["chesscom_id"]: r["game_id"] for r in conn.execute(
            "SELECT chesscom_id, game_id FROM games "
            "WHERE COALESCE(chesscom_id,'') != ''")}
    finally:
        conn.close()


def canonical_game_ids() -> set:
    """처리 완료+원본 보유 게임 ID 전체를 한 번에 읽는다 (#209)."""
    conn = connect()
    try:
        return {r["game_id"] for r in conn.execute(
            "SELECT game_id FROM games WHERE processed AND pgn_text != '' "
            "AND headers_json != ''")}
    finally:
        conn.close()


_PROVENANCE_DDL = (
    "CREATE TABLE IF NOT EXISTS game_classification_provenance ("
    "game_id TEXT PRIMARY KEY, "
    "opponent_type TEXT NOT NULL CHECK(opponent_type IN ('bot','human','coach','unknown')), "
    "classification_source TEXT NOT NULL DEFAULT '', "
    "opponent_name TEXT DEFAULT '', opponent_id TEXT DEFAULT '', "
    "confidence REAL DEFAULT 0.0, observed_at INTEGER NOT NULL)")



def _ensure_provenance(conn) -> None:
    """provenance 테이블을 보장하고 코치 분류 마이그레이션을 적용한다.

    코치 대국은 봇과 별도 분류(coach)다 (2026-12-21 사용자 결정).
    옛 CHECK(bot/human/unknown) 테이블은 재구축하고, 코치 탭 출처로
    봇에 분류됐던 기존 대국은 coach로 옮긴다. 분석 버킷
    (games.source)은 기존대로 bot이라 분석 대상은 바뀌지 않는다.
    """
    conn.execute(_PROVENANCE_DDL)
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' "
        "AND name='game_classification_provenance'").fetchone()
    sql = (row[0] if row else "") or ""
    if "'coach'" not in sql:
        conn.execute(
            "CREATE TABLE game_classification_provenance_new ("
            "game_id TEXT PRIMARY KEY, "
            "opponent_type TEXT NOT NULL CHECK(opponent_type IN "
            "('bot','human','coach','unknown')), "
            "classification_source TEXT NOT NULL DEFAULT '', "
            "opponent_name TEXT DEFAULT '', opponent_id TEXT DEFAULT '', "
            "confidence REAL DEFAULT 0.0, observed_at INTEGER NOT NULL)")
        conn.execute(
            "INSERT INTO game_classification_provenance_new "
            "SELECT * FROM game_classification_provenance")
        conn.execute("DROP TABLE game_classification_provenance")
        conn.execute(
            "ALTER TABLE game_classification_provenance_new "
            "RENAME TO game_classification_provenance")
    conn.execute(
        "UPDATE game_classification_provenance SET opponent_type='coach' "
        "WHERE opponent_type='bot' "
        "AND classification_source LIKE '%:coach-tab'")

def record_game_classification(game_id, opponent_type, classification_source="",
                               opponent_name="", opponent_id="",
                               confidence=None, observed_at=None,
                               force=False) -> bool:
    """가져오기 시점 봇/사람 분류를 박제한다 (#225).

    명시 분류(bot/human)는 불변이다. 나중에 봇이 사라지거나 폴더가
    바뀌어도, 현재 봇 목록/이름/레이팅으로 다시 판정해 덮지 않는다.
    unknown만 이후의 명시 근거로 해소할 수 있다. 실제로 썼으면 True.
    """
    otype = str(opponent_type or "unknown").strip().lower()
    if otype not in ("bot", "human", "coach", "unknown"):
        otype = "unknown"
    if confidence is None:
        confidence = 0.0 if otype == "unknown" else 0.8
    conn = connect()
    try:
        _ensure_provenance(conn)
        row = conn.execute(
            "SELECT opponent_type FROM game_classification_provenance WHERE game_id=?",
            (game_id,)).fetchone()
        if row is not None and not (
                (row["opponent_type"] == "unknown" and otype != "unknown")
                or force):
            return False
        conn.execute(
            "INSERT INTO game_classification_provenance "
            "(game_id, opponent_type, classification_source, opponent_name, "
            " opponent_id, confidence, observed_at) VALUES (?,?,?,?,?,?,?) "
            "ON CONFLICT(game_id) DO UPDATE SET opponent_type=excluded.opponent_type, "
            "classification_source=excluded.classification_source, "
            "opponent_name=excluded.opponent_name, opponent_id=excluded.opponent_id, "
            "confidence=excluded.confidence, observed_at=excluded.observed_at",
            (game_id, otype, str(classification_source or ""),
             str(opponent_name or ""), str(opponent_id or ""),
             float(confidence), int(observed_at or now_ts())))
        if otype in ("bot", "human", "coach"):
            # 분석 버킷(games.source)은 bot/human뿐이다. 코치 대국은
            # 기존처럼 bot 버킷에서 분석하고 분류 표시만 coach로 분리한다.
            bucket = "bot" if otype == "coach" else otype
            conn.execute("UPDATE games SET source=? WHERE game_id=?",
                         (bucket, game_id))
        conn.commit()
        return True
    finally:
        conn.close()


def game_classification(game_id) -> Dict[str, Any]:
    """분류 provenance 조회. 기록이 없는 기존 대국은 unknown이다 (#225).

    provenance가 없다고 human으로 간주하지 않는다.
    """
    conn = connect()
    try:
        _ensure_provenance(conn)
        row = conn.execute(
            "SELECT * FROM game_classification_provenance WHERE game_id=?",
            (game_id,)).fetchone()
        if row is None:
            return {"game_id": game_id, "opponent_type": "unknown",
                    "classification_source": "legacy:no-provenance",
                    "opponent_name": "", "opponent_id": "",
                    "confidence": 0.0, "observed_at": None}
        return _row_to_dict(row)
    finally:
        conn.close()


def game_classifications() -> Dict[str, str]:
    """game_id -> opponent_type 전체 맵 (동기화 중 게임마다 조회 금지, #209)."""
    conn = connect()
    try:
        _ensure_provenance(conn)
        return {r["game_id"]: r["opponent_type"] for r in conn.execute(
            "SELECT game_id, opponent_type FROM game_classification_provenance")}
    finally:
        conn.close()


def game_identity_candidates() -> List[Dict[str, Any]]:
    """Link 없는 다운로드 PGN과 기존 대국을 수순으로 대조할 후보."""
    conn = connect()
    try:
        return [_row_to_dict(r) for r in conn.execute(
            "SELECT game_id, headers_json, pgn_text FROM games "
            "WHERE pgn_text != ''")]
    finally:
        conn.close()


def game_classification_counts() -> Dict[str, int]:
    """확보한 대국을 가져오기 시점 분류로 센다 (#227).

    provenance가 없는 기존 대국은 human으로 추정하지 않고 unknown이다.
    """
    conn = connect()
    try:
        _ensure_provenance(conn)
        rows = conn.execute(
            "SELECT COALESCE(p.opponent_type, 'unknown') AS opponent_type, "
            "COUNT(*) AS c FROM games g "
            "LEFT JOIN game_classification_provenance p ON p.game_id=g.game_id "
            "GROUP BY COALESCE(p.opponent_type, 'unknown')").fetchall()
        counts = {"total": 0, "human": 0, "bot": 0, "coach": 0, "unknown": 0}
        for row in rows:
            kind = row["opponent_type"] if row["opponent_type"] in counts else "unknown"
            counts[kind] += int(row["c"] or 0)
            counts["total"] += int(row["c"] or 0)
        return counts
    finally:
        conn.close()


def chesscom_link_ids() -> set:
    """DB에 있는 chess.com 숫자 게임 ID 집합 (아카이브 대조용, #211).

    #213: headers_json 전체를 파싱하지 않고 chesscom_id 컬럼만 읽는다.
    컬럼이 비어 있는 옛 행만 헤더에서 뽑아 채운다.
    """
    ids = set()
    conn = connect()
    try:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(games)")}
        if "chesscom_id" in cols:
            ids = {r["chesscom_id"] for r in conn.execute(
                "SELECT chesscom_id FROM games WHERE chesscom_id != ''")}
            rows = conn.execute(
                "SELECT game_id, headers_json FROM games "
                "WHERE COALESCE(chesscom_id,'')='' AND headers_json != ''").fetchall()
        else:
            rows = conn.execute(
                "SELECT game_id, headers_json FROM games WHERE headers_json != ''").fetchall()
        for row in rows:
            try:
                headers = json.loads(row["headers_json"] or "{}")
            except Exception:
                continue
            cid = _chesscom_id_from_headers(headers)
            if cid:
                ids.add(cid)
                if "chesscom_id" in cols:
                    conn.execute("UPDATE games SET chesscom_id=? WHERE game_id=?",
                                 (cid, row["game_id"]))
        conn.commit()
    finally:
        conn.close()
    return ids


def excluded_game_ids() -> set:
    """변종 제외 게임 ID 전체를 한 번에 읽는다 (#209)."""
    conn = connect()
    try:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='excluded_games'"
        ).fetchone()
        if not exists:
            return set()
        return {r["game_id"] for r in conn.execute("SELECT game_id FROM excluded_games")}
    finally:
        conn.close()


def game_is_canonical(game_id: str) -> bool:
    """처리 완료 + 원본 PGN/헤더가 있으면 재추출 없이 건너뛸 수 있다."""
    conn = connect()
    try:
        row = conn.execute(
            "SELECT processed, pgn_text, headers_json FROM games WHERE game_id=?",
            (game_id,),
        ).fetchone()
        return bool(row and row["processed"] and row["pgn_text"] and row["headers_json"])
    finally:
        conn.close()


def mark_excluded_game(game_id: str, reason: str = "") -> None:
    """변종으로 확정된 Chess.com 게임을 다시 들이지 않게 기록한다 (#188)."""
    if not game_id:
        return
    conn = connect()
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS excluded_games "
            "(game_id TEXT PRIMARY KEY, reason TEXT DEFAULT '', created_at INTEGER NOT NULL)"
        )
        conn.execute(
            "INSERT INTO excluded_games(game_id, reason, created_at) VALUES(?,?,?) "
            "ON CONFLICT(game_id) DO UPDATE SET reason=excluded.reason",
            (game_id, reason or "", now_ts()),
        )
        conn.commit()
    finally:
        conn.close()


def is_excluded_game(game_id: str) -> bool:
    if not game_id:
        return False
    conn = connect()
    try:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='excluded_games'"
        ).fetchone()
        if not exists:
            return False
        return conn.execute(
            "SELECT 1 FROM excluded_games WHERE game_id=?", (game_id,)
        ).fetchone() is not None
    finally:
        conn.close()


def list_games_for_variant_audit() -> List[Dict[str, Any]]:
    """변종 흔적이 있는 기존 게임만 골라 일괄 정리 대상으로 돌려준다.

    모든 Chess.com 게임에 있는 Event 헤더 자체로는 고르지 않는다. 알려진
    변종 이름이나 Variant/Rules/GameType/FEN/SetUp 흔적이 있을 때만 본다.
    """
    tokens = (
        "variant", "rules", "gametype", "fen", "setup", "chess960", "atomic",
        "bughouse", "crazyhouse", "king of the hill", "kingofthehill",
        "three-check", "three check", "threecheck", "horde", "duck",
        "trap door", "trapdoor", "no castling", "racing kings", "spell chess",
        "fischer random", "antichess", "giveaway", "fog of war",
    )
    clauses = []
    params: List[str] = []
    for token in tokens:
        clauses.append("lower(COALESCE(headers_json,'')) LIKE ?")
        params.append(f"%{token}%")
        clauses.append("lower(COALESCE(pgn_text,'')) LIKE ?")
        params.append(f"%{token}%")
    conn = connect()
    try:
        rows = conn.execute(
            "SELECT game_id, headers_json, pgn_text FROM games WHERE "
            + " OR ".join(clauses),
            params,
        ).fetchall()
        return [_row_to_dict(r) for r in rows]
    finally:
        conn.close()


def _delete_ids(conn: sqlite3.Connection, sql: str, ids: List[int]) -> None:
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        marks = ",".join("?" for _ in chunk)
        conn.execute(sql.format(marks=marks), chunk)


def delete_game_cascade(game_id: str) -> bool:
    """변종 게임을 결정/문제/실수와 그 파생 기록까지 지운다 (#188).

    decision_labels, review_events, training_attempts, engine_evaluations,
    explorations처럼 간접 ID로만 연결된 행도 고아로 남기지 않는다.
    게임 행이 실제로 있었으면 True.
    """
    conn = connect()
    try:
        tables = {r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}

        def ids(table: str, column: str) -> List[int]:
            if table not in tables:
                return []
            cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
            if column not in cols or "id" not in cols:
                return []
            return [int(r["id"]) for r in conn.execute(
                f"SELECT id FROM {table} WHERE {column}=?", (game_id,)).fetchall()]

        decision_ids = ids("decisions", "game_id")
        problem_ids = ids("problems", "source_game_id")
        mistake_ids = ids("mistakes", "source_game_id")
        # 실수에서 파생된 문제는 source_game_id가 비어 있어도 함께 지운다.
        if mistake_ids and "problems" in tables:
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(problems)")}
            if "mistake_id" in cols:
                for i in range(0, len(mistake_ids), 500):
                    chunk = mistake_ids[i:i + 500]
                    marks = ",".join("?" for _ in chunk)
                    problem_ids += [int(r["id"]) for r in conn.execute(
                        f"SELECT id FROM problems WHERE mistake_id IN ({marks})", chunk
                    ).fetchall()]
        problem_ids = sorted(set(problem_ids))
        mistake_ids = sorted(set(mistake_ids))

        if decision_ids and "decision_labels" in tables:
            _delete_ids(conn, "DELETE FROM decision_labels WHERE decision_id IN ({marks})", decision_ids)
        if "engine_evaluations" in tables:
            conn.execute("DELETE FROM engine_evaluations WHERE game_id=?", (game_id,))
            if decision_ids:
                _delete_ids(conn, "DELETE FROM engine_evaluations WHERE decision_id IN ({marks})", decision_ids)
        exploration_ids: List[int] = []
        if "explorations" in tables:
            exploration_ids = ids("explorations", "game_id")
            if decision_ids:
                for i in range(0, len(decision_ids), 500):
                    chunk = decision_ids[i:i + 500]
                    marks = ",".join("?" for _ in chunk)
                    exploration_ids += [int(r["id"]) for r in conn.execute(
                        f"SELECT id FROM explorations WHERE decision_id IN ({marks})", chunk
                    ).fetchall()]
            exploration_ids = sorted(set(exploration_ids))
            if exploration_ids and "problems" in tables:
                cols = {r["name"] for r in conn.execute("PRAGMA table_info(problems)")}
                if "exploration_id" in cols:
                    # 다른 게임에서 만든 탐색 문제는 남기되 끊긴 참조만 지운다.
                    _delete_ids(
                        conn,
                        "UPDATE problems SET exploration_id=NULL WHERE exploration_id IN ({marks})",
                        exploration_ids,
                    )
            conn.execute("DELETE FROM explorations WHERE game_id=?", (game_id,))
            if decision_ids:
                _delete_ids(conn, "DELETE FROM explorations WHERE decision_id IN ({marks})", decision_ids)
        if "review_events" in tables:
            if problem_ids:
                _delete_ids(
                    conn,
                    "DELETE FROM review_events WHERE item_type='problem' AND item_id IN ({marks})",
                    problem_ids,
                )
            if mistake_ids:
                _delete_ids(
                    conn,
                    "DELETE FROM review_events WHERE item_type='mistake' AND item_id IN ({marks})",
                    mistake_ids,
                )
        if "training_attempts" in tables:
            if problem_ids:
                _delete_ids(conn, "DELETE FROM training_attempts WHERE problem_id IN ({marks})", problem_ids)
                _delete_ids(
                    conn,
                    "DELETE FROM training_attempts WHERE item_type='problem' AND item_id IN ({marks})",
                    problem_ids,
                )
            if mistake_ids:
                _delete_ids(conn, "DELETE FROM training_attempts WHERE mistake_id IN ({marks})", mistake_ids)
                _delete_ids(
                    conn,
                    "DELETE FROM training_attempts WHERE item_type='mistake' AND item_id IN ({marks})",
                    mistake_ids,
                )
        if problem_ids:
            _delete_ids(conn, "DELETE FROM problems WHERE id IN ({marks})", problem_ids)
        if mistake_ids:
            _delete_ids(conn, "DELETE FROM mistakes WHERE id IN ({marks})", mistake_ids)
        # game_id 컬럼을 가진 나머지 테이블도 빠짐없이 정리한다.
        for table in tables:
            if table in {"games", "decisions", "engine_evaluations", "explorations", "excluded_games"}:
                continue
            cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
            if "game_id" in cols:
                conn.execute(f"DELETE FROM {table} WHERE game_id=?", (game_id,))
        conn.execute("DELETE FROM decisions WHERE game_id=?", (game_id,))
        cur = conn.execute("DELETE FROM games WHERE game_id=?", (game_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def is_game_processed(game_id: str) -> bool:
    conn = connect()
    try:
        row = conn.execute(
            "SELECT processed FROM games WHERE game_id=?", (game_id,)
        ).fetchone()
        return bool(row and row["processed"])
    finally:
        conn.close()


def mark_game_processed(game_id: str) -> None:
    conn = connect()
    try:
        conn.execute("UPDATE games SET processed=1 WHERE game_id=?", (game_id,))
        conn.commit()
    finally:
        conn.close()


def is_game_analyzed(game_id: str) -> bool:
    conn = connect()
    try:
        row = conn.execute(
            "SELECT analyzed FROM games WHERE game_id=?", (game_id,)
        ).fetchone()
        return bool(row and row["analyzed"])
    finally:
        conn.close()


def mark_game_analyzed(game_id: str) -> None:
    conn = connect()
    try:
        conn.execute(
            "UPDATE games SET analyzed=1, analysis_status='done', analysis_error='', "
            "analysis_finished_at=? WHERE game_id=?",
            (now_ts(), game_id),
        )
        conn.commit()
    finally:
        conn.close()


def set_game_analysis_provenance(
    game_id: str,
    engine_name: str = "",
    depth: Optional[int] = None,
    cache_hits: int = 0,
    cache_misses: int = 0,
    engine_version: str = "",
    multipv: Optional[int] = None,
    options_hash: str = "",
) -> None:
    conn = connect()
    try:
        conn.execute(
            "UPDATE games SET last_analysis_engine=?, last_analysis_depth=?, "
            "last_analysis_cache_hits=?, last_analysis_cache_misses=?, "
            "last_analysis_engine_version=?, last_analysis_multipv=?, "
            "last_analysis_options_hash=? WHERE game_id=?",
            (engine_name or "", depth, int(cache_hits), int(cache_misses), engine_version or "",
             multipv, options_hash or "", game_id),
        )
        conn.commit()
    finally:
        conn.close()


def set_game_analysis_status(
    game_id: str,
    status: str,
    error: str = "",
    started_at: Optional[int] = None,
    finished_at: Optional[int] = None,
) -> None:
    if status not in {"none", "pending", "running", "done", "failed", "cancelled"}:
        raise ValueError(f"invalid analysis status: {status}")
    conn = connect()
    try:
        conn.execute(
            """
            UPDATE games
            SET analysis_status=?, analysis_error=?, analysis_started_at=COALESCE(?, analysis_started_at),
                analysis_finished_at=?
            WHERE game_id=?
            """,
            (status, error or "", started_at, finished_at, game_id),
        )
        conn.commit()
    finally:
        conn.close()


def get_game_analysis_status(game_id: str) -> Dict[str, Any]:
    conn = connect()
    try:
        row = conn.execute(
            "SELECT analysis_status, analysis_error, analysis_started_at, analysis_finished_at, analyzed "
            "FROM games WHERE game_id=?",
            (game_id,),
        ).fetchone()
        if not row:
            return {}
        d = _row_to_dict(row)
        return d
    finally:
        conn.close()


# 분석 큐 기준. game_counts의 pending도 이 기준을 그대로 써야
# '미분석 N판' 표시와 실제 분석 대상이 어긋나지 않는다.
_ANALYSIS_QUEUE_WHERE = (
    "COALESCE(analysis_status,'none') NOT IN ('done','running') "
    "AND (analyzed=0 OR COALESCE(analysis_status,'none') IN ('failed','cancelled')) "
    "AND NOT EXISTS (SELECT 1 FROM excluded_games e WHERE e.game_id=games.game_id)"
)


def reset_stale_running_analysis(conn=None) -> int:
    """running에 갇힌 대국을 재분석 큐로 되돌린다.

    분석 중 앱이 죽거나 취소 마킹이 닿지 않으면 analysis_status가
    running으로 남아 큐(games_needing_analysis)에서 영원히 빠진다.
    앱 시작(init_db)과 분석 시작 시점에는 이 프로세스에서 도는 분석이
    없으므로(분석은 named_job으로 직렬화) running은 전부 stale이다.
    이미 analyzed=1이면 done으로, 아니면 cancelled로 되돌려 큐에
    다시 들어가게 한다. 되돌린 개수를 반환한다.
    """
    own = conn is None
    if own:
        conn = connect()
    try:
        done = conn.execute(
            "UPDATE games SET analysis_status='done', analysis_error='', "
            "analysis_finished_at=? "
            "WHERE COALESCE(analysis_status,'none')='running' AND analyzed=1",
            (now_ts(),)).rowcount
        cancelled = conn.execute(
            "UPDATE games SET analysis_status='cancelled', "
            "analysis_error='이전 분석이 중단되어 재분석 대기', "
            "analysis_finished_at=? "
            "WHERE COALESCE(analysis_status,'none')='running' AND analyzed=0",
            (now_ts(),)).rowcount
        if own:
            conn.commit()
        return int(done or 0) + int(cancelled or 0)
    finally:
        if own:
            conn.close()


def games_needing_analysis(source: Optional[str] = None, limit: Optional[int] = None,
                           include_pgn: bool = False) -> List[Dict[str, Any]]:
    """분석이 필요한 게임, 최근 대국 먼저 (#189, #213).

    기본값은 PGN 본문을 싣지 않는다(has_pgn만 표시). 10만 판 큐를
    통째로 메모리에 올리지 않고, 본문은 게임 차례에 get_game_pgn으로
    하나씩 읽는다. 최근 대국부터 분석해야 첫날부터 코칭이 쓸 만하다.
    failed/cancelled는 재시도 대상으로 남는다.
    """
    where = "WHERE " + _ANALYSIS_QUEUE_WHERE
    params: List[Any] = []
    if source in ("bot", "human"):
        where += " AND source=?"
        params.append(source)
    pgn_col = "pgn_text" if include_pgn else "'' AS pgn_text"
    sql = (f"SELECT game_id, source, file_id, {pgn_col}, "
           f"(COALESCE(pgn_text,'') != '') AS has_pgn, played_at, time_control "
           f"FROM games {where} ORDER BY played_at DESC, game_id")
    if limit:
        sql += " LIMIT ?"
        params.append(int(limit))
    conn = connect()
    try:
        return [_row_to_dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def get_game_pgn(game_id: str) -> str:
    conn = connect()
    try:
        row = conn.execute("SELECT pgn_text FROM games WHERE game_id=?",
                           (game_id,)).fetchone()
        return (row["pgn_text"] or "") if row else ""
    finally:
        conn.close()


def mark_analysis_cancelled(game_ids) -> int:
    """취소 시 남은 큐를 한 번에 cancelled로 (#213: 행별 조회 금지)."""
    ids = [str(g) for g in game_ids]
    if not ids:
        return 0
    conn = connect()
    try:
        total = 0
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            marks = ",".join("?" * len(chunk))
            cur = conn.execute(
                f"UPDATE games SET analysis_status='cancelled', "
                f"analysis_finished_at=? WHERE game_id IN ({marks}) "
                f"AND COALESCE(analysis_status,'none') != 'done' AND analyzed=0",
                [now_ts(), *chunk])
            total += cur.rowcount
        conn.commit()
        return total
    finally:
        conn.close()


def _grade_clause(grade: Optional[str], column: str = "loss") -> Optional[str]:
    """등급 필터 SQL 조건 (#287 UX-04). 목록·복습·카운트가 같은 기준을 쓴다."""
    if grade == "blunder":
        return f"{column}>=2.0"
    if grade == "mistake":
        return f"{column}>=1.0"
    if grade == "inaccuracy":
        return f"{column}<1.0"
    return None


def _mistake_source_clause(source: Optional[str]):
    """실수 조회용 상대 조건 (#287 UX-11).

    코치 대국은 분석 버킷(games.source)이 bot이라 실수 행 source도 bot이다.
    분류 provenance가 coach면 코치로 분리하고, 봇/사람 필터에서는 뺀다.
    provenance가 없는 옛 행은 기존처럼 source 값으로만 판단한다.
    호출 쪽 쿼리는 mistakes를 m, provenance를 p로 LEFT JOIN 해야 한다.
    """
    if source == "coach":
        return ("(p.opponent_type='coach' OR m.source='coach')", [])
    if source in ("bot", "human"):
        return ("m.source=? AND COALESCE(p.opponent_type,'')!='coach'",
                [source])
    return (None, [])


_MISTAKE_JOIN = (
    "FROM mistakes m "
    "LEFT JOIN game_classification_provenance p "
    "ON p.game_id=m.source_game_id "
    "LEFT JOIN games g ON g.game_id=m.source_game_id"
)

# 실수 특정용 식별 정보 (#290 UX-12): 상대 이름·대국 날짜.
# 상대 이름은 가져오기 때 박제한 provenance를 우선하고, 없으면 실수
# 국면의 차례(=내 차례)의 반대쪽 선수 이름에서 도출한다. 내 이름 쪽을
# 상대라고 표시하지 않으려고, 반대쪽 이름이 비면 빈 문자열로 둔다.
_MISTAKE_IDENTITY = (
    "COALESCE(NULLIF(NULLIF(p.opponent_name,''),'?'), "
    "CASE WHEN m.fen LIKE '% w %' "
    "THEN NULLIF(NULLIF(g.black_name,''),'?') "
    "WHEN m.fen LIKE '% b %' "
    "THEN NULLIF(NULLIF(g.white_name,''),'?') END, '') AS opponent_name, "
    "COALESCE(g.played_at,'') AS played_at"
)


def game_counts(source: Optional[str] = None) -> Dict[str, int]:
    """게임 수 요약. 분석 버튼이 '게임이 없어서 0'인지 '다 분석해서 0'인지
    구분해서 말할 수 있게 하려고 둔다.

    bot/human은 분석 버킷 기준이라 코치 대국은 bot에 포함된다.
    coach를 넘기면 분류 provenance 기준 코치 대국만 센다 (#287 UX-11).
    """
    where = ""
    params: List[Any] = []
    if source == "coach":
        where = ("WHERE game_id IN (SELECT game_id FROM "
                 "game_classification_provenance WHERE opponent_type='coach')")
    elif source in ("bot", "human"):
        where = "WHERE source=?"
        params.append(source)
    and_ = "AND" if where else "WHERE"
    conn = connect()
    try:
        total = conn.execute(
            f"SELECT COUNT(*) c FROM games {where}", params
        ).fetchone()["c"]
        analyzed = conn.execute(
            f"SELECT COUNT(*) c FROM games {where} {and_} analyzed=1", params
        ).fetchone()["c"]
        # pending은 분석 큐 기준과 같아야 한다. 예전 기준(analyzed=0 +
        # file_id 있음)은 running에 갇힌 대국을 세면서 큐는 빼서,
        # '미분석 1판'인데 분석을 눌러도 아무것도 안 되는 상태였다.
        pending = conn.execute(
            f"SELECT COUNT(*) c FROM games {where} {and_} "
            f"({_ANALYSIS_QUEUE_WHERE})",
            params,
        ).fetchone()["c"]
        return {"total": total, "analyzed": analyzed, "pending": pending}
    finally:
        conn.close()


# --------------------------------------------------------------------------
# mistakes
# --------------------------------------------------------------------------

def add_mistake(
    *,
    fen: str,
    context_sans: str,
    my_san: str,
    best_san: str,
    eval_before: float,
    eval_after: float,
    loss: float,
    source_game_id: str,
    source: str,
    ply: int,
    reply_san: str = "",
    accepted_sans: Optional[List[str]] = None,
    best_line: Optional[List[str]] = None,
    reply_line: Optional[List[str]] = None,
    mate_before: Optional[int] = None,
    mate_after: Optional[int] = None,
    theme: str = "",
    explanation: str = "",
    analysis_stage: str = "confirmed",
    candidates=None,
    learn_san: str = "",
    forced: bool = False,
) -> int:
    """Insert a mistake, or return the id of the existing identical one."""
    # 최선수를 그대로 둔 수는 실수가 아니다(가짜 실수 방지).
    if my_san and my_san == best_san:
        return 0
    # 분류를 안 넘겨도 여기서 채운다. 옛 코드/스크립트가 add_mistake를 직접
    # 불러도 커리큘럼에서 빠지는 실수가 없게 하려는 것.
    from core import curriculum

    raw = {
        "fen": fen, "ply": ply, "my_san": my_san, "best_san": best_san,
        "reply_san": reply_san, "loss": loss, "mate_before": mate_before,
        "mate_after": mate_after, "best_line": best_line or [],
        "reply_line": reply_line or [], "eval_before": eval_before,
    }
    theme = theme or curriculum.classify(raw)
    explanation = explanation or curriculum.explain(raw, theme)
    excluded = 1 if curriculum.is_lost_position(raw) else 0
    conn = connect()
    try:
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO mistakes (
                fen, context_sans, my_san, best_san, reply_san, eval_before,
                eval_after, loss, source_game_id, source, ply,
                ease, interval, reps, lapses, due_at, reviewed_at,
                theme, explanation, created_at, excluded, analysis_stage
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 2.5, 0.0, 0, 0, 0, 0, ?, ?, ?, ?, ?)
            """,
            (
                fen,
                (context_sans or "")[:800],
                my_san or "",
                best_san or "",
                reply_san or "",
                float(eval_before),
                float(eval_after),
                float(loss),
                source_game_id or "",
                source,
                int(ply),
                theme or "",
                explanation or "",
                now_ts(),
                excluded,
                analysis_stage or "confirmed",
            ),
        )
        mid = cur.lastrowid
        if not mid or cur.rowcount == 0:
            row = conn.execute(
                """
                SELECT id FROM mistakes
                WHERE fen=? AND COALESCE(source_game_id,'')=?
                  AND COALESCE(my_san,'')=? AND COALESCE(ply,0)=?
                """,
                (fen, source_game_id or "", my_san or "", int(ply)),
            ).fetchone()
            mid = row["id"] if row else 0
        if mid:
            _ensure_columns(conn, "mistakes", {
                "candidates_json": "TEXT DEFAULT '[]'",
                "learn_san": "TEXT DEFAULT ''", "forced": "INTEGER DEFAULT 0"})
            conn.execute("UPDATE mistakes SET accepted_sans=?, best_line=?, reply_line=?, "
                         "mate_before=?, mate_after=?, candidates_json=?, learn_san=?, forced=?, "
                         "theme=CASE WHEN COALESCE(theme,'')='' THEN ? ELSE theme END, "
                         "explanation=CASE WHEN COALESCE(explanation,'')='' THEN ? ELSE explanation END, "
                         "excluded=? WHERE id=?",
                         (json.dumps(accepted_sans or []), json.dumps(best_line or []),
                          json.dumps(reply_line or []), mate_before, mate_after,
                          json.dumps(candidates or [], ensure_ascii=False),
                          learn_san or "", 1 if forced else 0,
                          theme or "", explanation or "", excluded, mid))
        conn.commit()
        return int(mid)
    finally:
        conn.close()


def get_mistake(mistake_id: int) -> Optional[Dict[str, Any]]:
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM mistakes WHERE id=?", (mistake_id,)).fetchone()
        return _row_to_dict(row) if row else None
    finally:
        conn.close()


def update_mistake_sr(mistake_id: int, state: SRState, first_try: Optional[bool] = None) -> None:
    conn = connect()
    try:
        conn.execute(
            """
            UPDATE mistakes SET
                ease=?, interval=?, reps=?, lapses=?, due_at=?, reviewed_at=?,
                correct=?, wrong=?, last_seen=?, last_wrong=?, streak=?,
                weight=?, reviewed=1
            WHERE id=?
            """,
            (
                round(state.ease, 3),
                round(state.interval, 3),
                state.reps,
                state.lapses,
                state.due_at,
                state.reviewed_at,
                state.correct,
                state.wrong,
                state.reviewed_at,
                state.last_wrong,
                state.streak,
                mistake_weight(state),
                mistake_id,
            ),
        )
        _record_review(conn, "mistake", "mistakes", mistake_id, state, first_try)
        conn.commit()
    finally:
        conn.close()


def mistakes_due(
    limit: int = 100,
    source: Optional[str] = None,
    only_wrong: bool = False,
    grade: Optional[str] = None,
    theme: Optional[str] = None,
    include_excluded: bool = False,
) -> List[Dict[str, Any]]:
    now = now_ts()
    where = ["(m.due_at=0 OR m.due_at<=?)"]
    params: List[Any] = [now]
    if not include_excluded:
        where.append("m.excluded=0")
    grade_sql = _grade_clause(grade, "m.loss")
    if grade_sql:
        where.append(grade_sql)
    source_sql, source_params = _mistake_source_clause(source)
    if source_sql:
        where.append(source_sql)
        params.extend(source_params)
    if theme:
        where.append("m.theme=?")
        params.append(theme)
    if only_wrong:
        where.append("m.wrong >= 1")
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    sql = f"""
        SELECT m.*, p.opponent_type AS opponent_type, g.time_control AS time_control,
               {_MISTAKE_IDENTITY} {_MISTAKE_JOIN}
        {clause}
        ORDER BY
            CASE WHEN m.due_at>0 AND m.due_at<=? THEN 0
                 WHEN m.reps=0 AND m.wrong>=1 THEN 1
                 ELSE 2 END,
            m.last_wrong DESC,
            m.loss DESC,
            m.weight DESC
        LIMIT ?
    """
    conn = connect()
    try:
        rows = conn.execute(sql, (*params, now, limit)).fetchall()
        return [_row_to_dict(r) for r in rows]
    finally:
        conn.close()


def list_mistakes(
    limit: int = 500,
    source: Optional[str] = None,
    only_wrong: bool = False,
    include_excluded: bool = False,
    grade: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """실수 목록. 등급 조건은 LIMIT 전에 DB 조회 단계에서 적용한다
    (#287 UX-04 — 예전에는 100개 제한 뒤 화면에서 걸러 '없어요'로 오인됐다)."""
    where = []
    params: List[Any] = []
    if not include_excluded:
        where.append("m.excluded=0")
    grade_sql = _grade_clause(grade, "m.loss")
    if grade_sql:
        where.append(grade_sql)
    source_sql, source_params = _mistake_source_clause(source)
    if source_sql:
        where.append(source_sql)
        params.extend(source_params)
    if only_wrong:
        where.append("m.wrong >= 1")
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    conn = connect()
    try:
        rows = conn.execute(
            f"""
            SELECT m.*, p.opponent_type AS opponent_type, g.time_control AS time_control,
                   {_MISTAKE_IDENTITY}
            {_MISTAKE_JOIN} {clause}
            ORDER BY m.loss DESC, m.last_wrong DESC, m.id DESC
            LIMIT ?
            """,
            (*params, limit),
        ).fetchall()
        return [_row_to_dict(r) for r in rows]
    finally:
        conn.close()


def recent_mistake_positions(limit: int = 5) -> List[Dict[str, Any]]:
    """탐색 페이지용 최근 실수 국면 (#286 UX-03). 제외된 카드는 빼고,
    가장 최근에 찾은 실수부터 돌려준다. 추천 수는 호출 쪽에서 숨긴다."""
    conn = connect()
    try:
        rows = conn.execute(
            "SELECT * FROM mistakes WHERE excluded=0 ORDER BY id DESC LIMIT ?",
            (max(1, int(limit or 5)),),
        ).fetchall()
        return [_row_to_dict(r) for r in rows]
    finally:
        conn.close()


def mistakes_missing_reply(limit: int = 500) -> List[Dict[str, Any]]:
    """상대 응수가 아직 없는 실수(옛 데이터)를 모은다."""
    conn = connect()
    try:
        rows = conn.execute(
            "SELECT id, fen, my_san FROM mistakes "
            "WHERE COALESCE(reply_san,'')='' LIMIT ?",
            (limit,),
        ).fetchall()
        return [_row_to_dict(r) for r in rows]
    finally:
        conn.close()


def set_mistake_reply(mistake_id: int, reply_san: str) -> None:
    conn = connect()
    try:
        conn.execute(
            "UPDATE mistakes SET reply_san=? WHERE id=?",
            (reply_san or "", mistake_id),
        )
        conn.commit()
    finally:
        conn.close()


def mistake_counts(
    source: Optional[str] = None,
    grade: Optional[str] = None,
) -> Dict[str, int]:
    """실수 카운트. 등급을 넘기면 목록과 같은 조건으로 센다 (#287 UX-04)."""
    now = now_ts()
    where_parts: List[str] = ["m.excluded=0"]
    params: List[Any] = []
    grade_sql = _grade_clause(grade, "m.loss")
    if grade_sql:
        where_parts.append(grade_sql)
    source_sql, source_params = _mistake_source_clause(source)
    if source_sql:
        where_parts.append(source_sql)
        params.extend(source_params)
    where = "WHERE " + " AND ".join(where_parts)
    conn = connect()
    try:
        total = conn.execute(
            f"SELECT COUNT(*) c {_MISTAKE_JOIN} {where}", params
        ).fetchone()["c"]
        due = conn.execute(
            f"SELECT COUNT(*) c {_MISTAKE_JOIN} {where} "
            "AND m.due_at>0 AND m.due_at<=?",
            (*params, now),
        ).fetchone()["c"]
        unreviewed = conn.execute(
            f"SELECT COUNT(*) c {_MISTAKE_JOIN} {where} "
            "AND (m.reviewed_at=0 AND m.reviewed=0)",
            params,
        ).fetchone()["c"]
        return {"total": total, "due": due, "unreviewed": unreviewed}
    finally:
        conn.close()


# --------------------------------------------------------------------------
# problems
# --------------------------------------------------------------------------

def add_problem(
    *,
    fen: str,
    context_sans: str,
    target_san: str,
    source_game_id: str,
    source: str,
    ply: int,
    origin: str,
    mistake_id: Optional[int] = None,
    exploration_id: Optional[int] = None,
) -> int:
    conn = connect()
    try:
        # excluded 실수에서 파생된 문제는 훈련에 넣지 않는다 (#190).
        if mistake_id is not None:
            row = conn.execute("SELECT excluded FROM mistakes WHERE id=?", (mistake_id,)).fetchone()
            if row and row["excluded"]:
                return 0
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO problems (
                fen, context_sans, target_san, source_game_id, source, ply,
                origin, mistake_id,
                ease, interval, reps, lapses, due_at, reviewed_at, weight, enabled
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 2.5, 0.0, 0, 0, 0, 0, 1.0, 1)
            """,
            (
                fen,
                (context_sans or "")[:800],
                target_san,
                source_game_id or "",
                source,
                int(ply),
                origin,
                mistake_id,
            ),
        )
        pid = cur.lastrowid
        if not pid or cur.rowcount == 0:
            row = conn.execute(
                "SELECT id FROM problems WHERE fen=? AND target_san=? AND source=?",
                (fen, target_san, source),
            ).fetchone()
            pid = row["id"] if row else 0
        if exploration_id is not None:
            conn.execute(
                "UPDATE problems SET exploration_id=COALESCE(exploration_id, ?) WHERE id=?",
                (exploration_id, pid),
            )
        conn.commit()
        return int(pid)
    finally:
        conn.close()


def add_problems_batch(rows: List[Dict[str, Any]]) -> int:
    """line 문제들을 연결 1개·커밋 1번으로 저장한다 (#203).

    행마다 add_problem()을 부르면 연결/커밋이 문제 수만큼 반복된다.
    반환값은 저장 후 존재하는 행 수다. 중복(UNIQUE 충돌)도 기존 행이
    있으므로 세며, 이는 기존 add_problem()의 pid 반환 의미와 같다.
    """
    if not rows:
        return 0
    conn = connect()
    try:
        conn.executemany(
            """
            INSERT OR IGNORE INTO problems (
                fen, context_sans, target_san, source_game_id, source, ply,
                origin, mistake_id,
                ease, interval, reps, lapses, due_at, reviewed_at, weight, enabled
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 2.5, 0.0, 0, 0, 0, 0, 1.0, 1)
            """,
            [
                (
                    r["fen"],
                    (r.get("context_sans") or "")[:800],
                    r["target_san"],
                    r.get("source_game_id") or "",
                    r["source"],
                    int(r["ply"]),
                    r.get("origin") or "line",
                    r.get("mistake_id"),
                )
                for r in rows
            ],
        )
        conn.commit()
        return len(rows)
    finally:
        conn.close()


def get_problem(problem_id: int) -> Optional[Dict[str, Any]]:
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM problems WHERE id=?", (problem_id,)).fetchone()
        return _row_to_dict(row) if row else None
    finally:
        conn.close()


def update_problem_sr(problem_id: int, state: SRState, first_try: Optional[bool] = None) -> None:
    origin = "line"
    conn = connect()
    try:
        row = conn.execute(
            "SELECT origin FROM problems WHERE id=?", (problem_id,)
        ).fetchone()
        if row:
            origin = row["origin"]
        conn.execute(
            """
            UPDATE problems SET
                ease=?, interval=?, reps=?, lapses=?, due_at=?, reviewed_at=?,
                correct=?, wrong=?, last_seen=?, last_wrong=?, streak=?, weight=?
            WHERE id=?
            """,
            (
                round(state.ease, 3),
                round(state.interval, 3),
                state.reps,
                state.lapses,
                state.due_at,
                state.reviewed_at,
                state.correct,
                state.wrong,
                state.reviewed_at,
                state.last_wrong,
                state.streak,
                problem_weight(state, origin),
                problem_id,
            ),
        )
        _record_review(conn, "problem", "problems", problem_id, state, first_try)
        conn.commit()
    finally:
        conn.close()


def problems_due(
    limit: int = 100,
    source: Optional[str] = None,
    only_wrong: bool = False,
    soft: bool = False,
    origin: Optional[str] = None,
    exploration_only: Optional[bool] = None,
) -> List[Dict[str, Any]]:
    """`soft=True` keeps next-move recall flowing (due + origin only).

    excluded 실수에서 파생된 문제는 훈련에서 제외한다 (#190).
    """
    now = now_ts()
    where = ["p.enabled=1", "(m.id IS NULL OR COALESCE(m.excluded,0)=0)"]
    params: List[Any] = []
    if exploration_only is not None:
        where.append("p.exploration_id IS NOT NULL" if exploration_only else "p.exploration_id IS NULL")
    if origin in ("line", "mistake"):
        where.append("p.origin=?")
        params.append(origin)
    if source in ("bot", "human"):
        where.append("p.source=?")
        params.append(source)
    if only_wrong:
        where.append("p.wrong >= 1")
    where.append("(p.due_at=0 OR p.due_at<=?)")
    params.append(now)
    clause = "WHERE " + " AND ".join(where)
    if soft:
        order = """
            CASE WHEN p.due_at>0 AND p.due_at<=? THEN 0 ELSE 1 END,
            CASE WHEN p.origin='mistake' THEN 0 ELSE 1 END,
            p.last_wrong DESC,
            p.weight DESC
        """
    else:
        order = """
            CASE WHEN p.due_at>0 AND p.due_at<=? THEN 0 ELSE 1 END,
            CASE WHEN p.origin='mistake' AND p.wrong>=1 THEN 0 ELSE 1 END,
            p.lapses DESC,
            p.weight DESC,
            p.last_wrong DESC
        """
    conn = connect()
    try:
        rows = conn.execute(
            "SELECT p.*, m.best_san AS best_san, m.my_san AS my_san, "
            "m.reply_san AS reply_san, m.eval_before AS eval_before, "
            "m.loss AS loss, m.theme AS theme, "
            "m.candidates_json AS candidates_json, m.learn_san AS learn_san, "
            "m.forced AS forced, g.time_control AS time_control "
            "FROM problems p LEFT JOIN mistakes m ON m.id=p.mistake_id "
            f"LEFT JOIN games g ON g.game_id=p.source_game_id {clause} "
            f"ORDER BY {order} LIMIT ?",
            (*params, now, limit),
        ).fetchall()
        return [_row_to_dict(r) for r in rows]
    finally:
        conn.close()


def problem_counts(source: Optional[str] = None) -> Dict[str, int]:
    now = now_ts()
    where = ["p.enabled=1", "(m.id IS NULL OR COALESCE(m.excluded,0)=0)"]
    params: List[Any] = []
    if source in ("bot", "human"):
        where.append("p.source=?")
        params.append(source)
    clause = "WHERE " + " AND ".join(where)
    join = "FROM problems p LEFT JOIN mistakes m ON m.id=p.mistake_id"
    conn = connect()
    try:
        total = conn.execute(f"SELECT COUNT(*) c {join} {clause}", params).fetchone()["c"]
        due = conn.execute(
            f"SELECT COUNT(*) c {join} {clause} AND p.due_at>0 AND p.due_at<=?",
            (*params, now),
        ).fetchone()["c"]
        return {"total": total, "due": due}
    finally:
        conn.close()


def training_counts(
    mode: str,
    source: Optional[str] = None,
    only_wrong: bool = False,
) -> Dict[str, int]:
    """훈련 모드별 문제 수 (#287 UX-05).

    예전에는 모드와 무관하게 전체 문제 수를 보여줘서, 모드를 바꿔도
    숫자가 그대로였다. 시작 버튼이 실제로 가져오는 집합과 같은 조건으로
    센다: recall=기보 문제(origin line, 탐색 제외),
    exploration=탐색에서 만든 문제, drill=실수 카드.
    due는 시작 시 가져올 수 있는 수(새 문제 due_at=0 포함)다.
    notation(기보 읽기)은 문제 집합이 없어 0을 돌려준다.
    """
    now = now_ts()
    if mode == "drill":
        where = ["m.excluded=0"]
        params: List[Any] = []
        source_sql, source_params = _mistake_source_clause(source)
        if source_sql:
            where.append(source_sql)
            params.extend(source_params)
        if only_wrong:
            where.append("m.wrong >= 1")
        clause = "WHERE " + " AND ".join(where)
        conn = connect()
        try:
            total = conn.execute(
                f"SELECT COUNT(*) c {_MISTAKE_JOIN} {clause}", params
            ).fetchone()["c"]
            due = conn.execute(
                f"SELECT COUNT(*) c {_MISTAKE_JOIN} {clause} "
                "AND (m.due_at=0 OR m.due_at<=?)",
                (*params, now),
            ).fetchone()["c"]
            return {"total": total, "due": due}
        finally:
            conn.close()
    if mode not in ("recall", "exploration"):
        return {"total": 0, "due": 0}
    where = ["p.enabled=1", "(m.id IS NULL OR COALESCE(m.excluded,0)=0)"]
    params = []
    if mode == "exploration":
        where.append("p.exploration_id IS NOT NULL")
    else:
        where.append("p.exploration_id IS NULL")
        where.append("p.origin='line'")
    if source in ("bot", "human"):
        where.append("p.source=?")
        params.append(source)
    if only_wrong:
        where.append("p.wrong >= 1")
    clause = "WHERE " + " AND ".join(where)
    join = "FROM problems p LEFT JOIN mistakes m ON m.id=p.mistake_id"
    conn = connect()
    try:
        total = conn.execute(
            f"SELECT COUNT(*) c {join} {clause}", params).fetchone()["c"]
        due = conn.execute(
            f"SELECT COUNT(*) c {join} {clause} "
            "AND (p.due_at=0 OR p.due_at<=?)",
            (*params, now),
        ).fetchone()["c"]
        return {"total": total, "due": due}
    finally:
        conn.close()


# --------------------------------------------------------------------------
# stats
# --------------------------------------------------------------------------

def today_review_counts() -> Dict[str, int]:
    # 오늘 실제 복습 활동량(기록)이라 제외 여부와 무관하게 집계 의도
    from core.utils import day_start_ts

    start = day_start_ts(0)
    conn = connect()
    try:
        m = conn.execute(
            "SELECT COUNT(*) c FROM mistakes WHERE reviewed_at>=?", (start,)
        ).fetchone()["c"]
        p = conn.execute(
            "SELECT COUNT(*) c FROM problems WHERE reviewed_at>=?", (start,)
        ).fetchone()["c"]
        return {"mistakes": m, "problems": p, "total": m + p}
    finally:
        conn.close()


def hardest_mistakes(limit: int = 5, source: Optional[str] = None) -> List[Dict[str, Any]]:
    where_parts = ["wrong>=1", "excluded=0"]
    params: List[Any] = []
    if source in ("bot", "human"):
        where_parts.append("source=?")
        params.append(source)
    where = "WHERE " + " AND ".join(where_parts)
    conn = connect()
    try:
        rows = conn.execute(
            f"""
            SELECT * FROM mistakes {where}
            ORDER BY wrong DESC, loss DESC LIMIT ?
            """,
            (*params, limit),
        ).fetchall()
        return [_row_to_dict(r) for r in rows]
    finally:
        conn.close()


def source_accuracy(source: Optional[str] = None) -> Dict[str, Any]:
    where_parts = ["excluded=0"]
    params: List[Any] = []
    if source in ("bot", "human"):
        where_parts.append("source=?")
        params.append(source)
    where = "WHERE " + " AND ".join(where_parts)
    conn = connect()
    try:
        row = conn.execute(
            f"SELECT COALESCE(SUM(correct),0) c, COALESCE(SUM(wrong),0) w FROM mistakes {where}",
            params,
        ).fetchone()
        correct, wrong = row["c"], row["w"]
        total = correct + wrong
        acc = (correct / total * 100.0) if total else 0.0
        return {"correct": correct, "wrong": wrong, "accuracy": round(acc, 1)}
    finally:
        conn.close()


def _record_review(conn, kind, table, item_id, state, first_try):
    if first_try is None:
        return
    row = conn.execute(f"SELECT source FROM {table} WHERE id=?", (item_id,)).fetchone()
    if row:
        conn.execute("INSERT INTO review_events(item_type,item_id,source,grade,first_try,reviewed_at) "
                     "VALUES(?,?,?,?,?,?)", (kind, item_id, row["source"],
                     1 if state.streak == 0 else 2, int(first_try), state.reviewed_at))


def _ensure_columns(conn, table, columns) -> None:
    existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
    for name, definition in columns.items():
        if existing and name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")


def save_exploration(
    *,
    game_id: Optional[str] = None,
    decision_id: Optional[int] = None,
    start_fen: str,
    moves: Optional[List[str]] = None,
    prediction: str = "",
    question: str = "",
    result_summary: str = "",
    created_at: Optional[int] = None,
) -> int:
    """what-if 탐색 분기를 저장한다. game/decision 연결은 선택(nullable)이다."""
    conn = connect()
    try:
        _ensure_columns(conn, "explorations", {"question": "TEXT DEFAULT ''"})
        cur = conn.execute(
            """
            INSERT INTO explorations(game_id, decision_id, start_fen, moves_json, prediction, question, result_summary, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                game_id,
                int(decision_id) if decision_id is not None else None,
                start_fen,
                json.dumps(moves or [], ensure_ascii=False),
                prediction or "",
                question or "",
                result_summary or "",
                int(created_at or now_ts()),
            ),
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def get_exploration(exploration_id: int) -> Optional[Dict[str, Any]]:
    conn = connect()
    try:
        row = conn.execute(
            "SELECT * FROM explorations WHERE id=?",
            (int(exploration_id),),
        ).fetchone()
        if not row:
            return None
        d = _row_to_dict(row)
        try:
            d["moves"] = json.loads(d.get("moves_json") or "[]")
        except Exception:
            d["moves"] = []
        return d
    finally:
        conn.close()


def list_explorations(
    *,
    game_id: Optional[str] = None,
    decision_id: Optional[int] = None,
    limit: int = 200,
) -> List[Dict[str, Any]]:
    where = []
    params: List[Any] = []
    if game_id is not None:
        where.append("game_id=?")
        params.append(game_id)
    if decision_id is not None:
        where.append("decision_id=?")
        params.append(int(decision_id))
    clause = " WHERE " + " AND ".join(where) if where else ""
    params.append(int(limit))
    conn = connect()
    try:
        rows = conn.execute(
            f"SELECT * FROM explorations{clause} ORDER BY created_at DESC, id DESC LIMIT ?",
            (*params,),
        ).fetchall()
        out = []
        for row in rows:
            d = _row_to_dict(row)
            try:
                d["moves"] = json.loads(d.get("moves_json") or "[]")
            except Exception:
                d["moves"] = []
            out.append(d)
        return out
    finally:
        conn.close()


def recent_review_stats(source=None, days=30):
    where = "WHERE item_type='mistake' AND reviewed_at>=?"
    params = [now_ts() - days * 86400]
    if source in ("bot", "human"):
        where += " AND source=?"
        params.append(source)
    conn = connect()
    try:
        row = conn.execute("SELECT COUNT(*) total, COALESCE(SUM(first_try),0) first_try, "
                           "COALESCE(SUM(CASE WHEN grade=1 THEN 1 ELSE 0 END),0) reveals "
                           "FROM review_events " + where, params).fetchone()
        return dict(row)
    finally:
        conn.close()


def migrate_game_identity(old_id, new_id, signatures):
    """Rekey a legacy game only when its saved line positions match this PGN."""
    if old_id == new_id:
        return
    conn = connect()
    try:
        if conn.execute("SELECT 1 FROM games WHERE game_id=?", (new_id,)).fetchone():
            return
        rows = conn.execute("SELECT fen,target_san,ply FROM problems "
                            "WHERE source_game_id=? AND origin='line'", (old_id,)).fetchall()
        if not rows or not all((r["fen"], r["target_san"], r["ply"]) in signatures for r in rows):
            return
        conn.execute("UPDATE games SET game_id=? WHERE game_id=?", (new_id, old_id))
        conn.execute("UPDATE problems SET source_game_id=? WHERE source_game_id=?", (new_id, old_id))
        conn.execute("UPDATE mistakes SET source_game_id=? WHERE source_game_id=?", (new_id, old_id))
        _ensure_provenance(conn)
        conn.execute("UPDATE OR IGNORE game_classification_provenance SET game_id=? WHERE game_id=?", (new_id, old_id))
        conn.commit()
    finally:
        conn.close()


def save_engine_evaluation(game_id=None, decision_id=None, *, fen, played_uci="", best_san="",
                           loss=None, eval_before=None, eval_after=None, engine_name="",
                           engine_version="", depth=None, cache_hit=False, multipv=1,
                           options_hash="", candidates=None) -> int:
    """측정 결과+provenance 저장 (#189). 같은 결정 재분석은 행을 쌓지 않고 갱신한다."""
    candidates_json = candidates if isinstance(candidates, str) else json.dumps(candidates or [], ensure_ascii=False)
    conn = connect()
    try:
        cur = conn.execute(
            """INSERT INTO engine_evaluations(game_id,decision_id,fen,played_uci,best_san,loss,eval_before,eval_after,engine_name,engine_version,depth,cache_hit,multipv,options_hash,candidates_json,created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(game_id,decision_id) WHERE game_id IS NOT NULL AND decision_id IS NOT NULL
               DO UPDATE SET fen=excluded.fen, played_uci=excluded.played_uci, best_san=excluded.best_san,
                 loss=excluded.loss, eval_before=excluded.eval_before, eval_after=excluded.eval_after,
                 engine_name=excluded.engine_name, engine_version=excluded.engine_version,
                 depth=excluded.depth, cache_hit=excluded.cache_hit, multipv=excluded.multipv,
                 options_hash=excluded.options_hash, candidates_json=excluded.candidates_json,
                 created_at=excluded.created_at""",
            (game_id, decision_id, fen, played_uci, best_san, loss, eval_before, eval_after,
             engine_name, engine_version, depth, 1 if cache_hit else 0, int(multipv or 1),
             options_hash or "", candidates_json, now_ts()))
        conn.commit()
        if cur.lastrowid:
            return int(cur.lastrowid)
        row = conn.execute(
            "SELECT id FROM engine_evaluations WHERE game_id=? AND decision_id=?",
            (game_id, decision_id)).fetchone()
        return int(row["id"]) if row else 0
    finally:
        conn.close()


def get_decisions_map(game_id: str) -> Dict[int, Dict[str, Any]]:
    """게임의 의사결정을 ply→행으로 한 번에 읽는다 (#231 배치)."""
    conn = connect()
    try:
        return {int(r["ply"]): _row_to_dict(r) for r in conn.execute(
            "SELECT * FROM decisions WHERE game_id=?", (game_id,))}
    finally:
        conn.close()


def save_analysis_batch(game_id: str, losses, evaluations) -> None:
    """한 게임의 손실+엔진 평가를 한 연결·한 커밋으로 저장한다 (#231).

    losses: [(ply, loss)], evaluations: save_engine_evaluation과 같은
    키워드를 담은 dict 목록(game_id 제외).
    """
    if not losses and not evaluations:
        return
    conn = connect()
    try:
        conn.executemany(
            "UPDATE decisions SET engine_loss=? WHERE game_id=? AND ply=?",
            [(max(0.0, float(loss)), game_id, int(ply)) for ply, loss in losses])
        rows = []
        for ev in evaluations:
            candidates = ev.get("candidates")
            rows.append((
                game_id, ev.get("decision_id"), ev.get("fen", ""), ev.get("played_uci", ""),
                ev.get("best_san", ""), ev.get("loss"), ev.get("eval_before"),
                ev.get("eval_after"), ev.get("engine_name", ""), ev.get("engine_version", ""),
                ev.get("depth"), 1 if ev.get("cache_hit") else 0,
                int(ev.get("multipv") or 1), ev.get("options_hash") or "",
                candidates if isinstance(candidates, str)
                else json.dumps(candidates or [], ensure_ascii=False), now_ts()))
        conn.executemany(
            """INSERT INTO engine_evaluations(game_id,decision_id,fen,played_uci,best_san,loss,eval_before,eval_after,engine_name,engine_version,depth,cache_hit,multipv,options_hash,candidates_json,created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(game_id,decision_id) WHERE game_id IS NOT NULL AND decision_id IS NOT NULL
               DO UPDATE SET fen=excluded.fen, played_uci=excluded.played_uci, best_san=excluded.best_san,
                 loss=excluded.loss, eval_before=excluded.eval_before, eval_after=excluded.eval_after,
                 engine_name=excluded.engine_name, engine_version=excluded.engine_version,
                 depth=excluded.depth, cache_hit=excluded.cache_hit, multipv=excluded.multipv,
                 options_hash=excluded.options_hash, candidates_json=excluded.candidates_json,
                 created_at=excluded.created_at""", rows)
        conn.commit()
    finally:
        conn.close()


def enqueue_analysis_audit(items) -> int:
    """스크리닝 비후보를 감사 큐에 넣는다 (#231). 중복은 무시."""
    if not items:
        return 0
    conn = connect()
    try:
        cur = conn.executemany(
            """INSERT OR IGNORE INTO analysis_audit_queue
               (game_id,ply,fen,played_uci,context_sans_json,source,screen_loss,created_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            [(i["game_id"], int(i["ply"]), i["fen"], i["played_uci"],
              json.dumps(i.get("context_sans") or [], ensure_ascii=False),
              i["source"], i.get("screen_loss"), now_ts()) for i in items])
        conn.commit()
        return max(0, cur.rowcount or 0)
    finally:
        conn.close()


def pending_analysis_audit(limit=100):
    """감사 대기열. 스크리닝 손실이 큰(놓쳤을 가능성이 높은) 순."""
    conn = connect()
    try:
        rows = [_row_to_dict(r) for r in conn.execute(
            """SELECT * FROM analysis_audit_queue WHERE status='pending'
               ORDER BY COALESCE(screen_loss,0) DESC, id LIMIT ?""", (int(limit),))]
        for r in rows:
            try:
                r["context_sans"] = json.loads(r.get("context_sans_json") or "[]")
            except (ValueError, TypeError):
                r["context_sans"] = ""
        return rows
    finally:
        conn.close()


def complete_analysis_audit(audit_id, confirmed_loss, missed) -> None:
    conn = connect()
    try:
        conn.execute(
            """UPDATE analysis_audit_queue SET status='done', confirmed_loss=?,
               missed=?, audited_at=? WHERE id=?""",
            (confirmed_loss, 1 if missed else 0, now_ts(), int(audit_id)))
        conn.commit()
    finally:
        conn.close()


def analysis_audit_stats() -> Dict[str, Any]:
    """스크리닝 감사 지표: 대기/감사완료/놓친 실수/재현율 하한."""
    conn = connect()
    try:
        row = conn.execute(
            """SELECT SUM(status='pending') pending, SUM(status='done') audited,
                      SUM(missed) missed FROM analysis_audit_queue""").fetchone()
        confirmed = conn.execute(
            "SELECT COUNT(*) c FROM mistakes WHERE COALESCE(analysis_stage,'confirmed')='confirmed'"
        ).fetchone()["c"]
        pending = int(row["pending"] or 0); audited = int(row["audited"] or 0)
        missed = int(row["missed"] or 0)
        denom = confirmed + missed
        return {"pending": pending, "audited": audited, "missed": missed,
                "confirmed_mistakes": int(confirmed),
                "screening_recall": (confirmed / denom if denom else None),
                "recall_is_lower_bound": pending > 0}
    finally:
        conn.close()


def save_training_attempt(*, item_type="problem", item_id=None, problem_id=None, mistake_id=None,
                          attempts=1, hint_used=False, hint_level=0, revealed=False, time_ms=None,
                          confidence=None, candidate_san="", candidates=None, grade="", created_at=None,
                          move_grade="", threat_choice="", cause="", learn_san="") -> int:
    """훈련 시도 기록 (#120/#184). 힌트 단계·후보 목록·시간·자신감을 그대로 남긴다."""
    candidate_list = [str(c) for c in (candidates or []) if c]
    if not candidate_list and candidate_san:
        candidate_list = [candidate_san]
    if not candidate_san and candidate_list:
        candidate_san = candidate_list[-1]
    hint_level = max(0, int(hint_level or 0))
    if hint_used and hint_level == 0:
        hint_level = 1
    if problem_id is None and item_type == "problem":
        problem_id = item_id
    if mistake_id is None and item_type == "mistake":
        mistake_id = item_id
    if item_id is None:
        item_id = problem_id if item_type == "problem" else mistake_id
    conn = connect()
    try:
        _ensure_columns(conn, "training_attempts", {
            "hint_level": "INTEGER DEFAULT 0", "candidate_count": "INTEGER DEFAULT 0",
            "candidates_json": "TEXT DEFAULT '[]'", "move_grade": "TEXT DEFAULT ''",
            "threat_choice": "TEXT DEFAULT ''", "cause": "TEXT DEFAULT ''",
            "learn_san": "TEXT DEFAULT ''"})
        cur = conn.execute(
            "INSERT INTO training_attempts(item_type,item_id,problem_id,mistake_id,attempts,hint_used,hint_level,revealed,time_ms,confidence,candidate_san,candidate_count,candidates_json,grade,created_at,move_grade,threat_choice,cause,learn_san) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (item_type, item_id, problem_id, mistake_id, max(1, int(attempts or 1)),
             1 if (hint_used or hint_level) else 0, hint_level, 1 if revealed else 0, time_ms, confidence,
             candidate_san or "", len(candidate_list),
             json.dumps(candidate_list, ensure_ascii=False), grade or "", int(created_at or now_ts()),
             move_grade or "", threat_choice or "", cause or "", learn_san or ""))
        conn.commit(); return int(cur.lastrowid)
    finally:
        conn.close()


def list_training_attempts(item_type=None, item_id=None, limit=100):
    conn = connect()
    try:
        q = "SELECT * FROM training_attempts"; args=[]
        if item_type is not None:
            q += " WHERE item_type=?"; args.append(item_type)
            if item_id is not None:
                q += " AND item_id=?"; args.append(item_id)
        q += " ORDER BY created_at DESC, id DESC LIMIT ?"; args.append(int(limit))
        rows = [_row_to_dict(r) for r in conn.execute(q, args)]
        for row in rows:
            try:
                row["candidates"] = json.loads(row.get("candidates_json") or "[]")
            except (ValueError, TypeError):
                row["candidates"] = []
        return rows
    finally:
        conn.close()
