#!/usr/bin/env python3
"""대규모 대국 수 합성 벤치마크 (#213).

실제 유명인 계정을 긁지 않는다. 합성 DB(판당 decisions 20행, 기회 라벨
5행, PGN 약 800자)를 5k/20k/50k/100k 규모로 만들어 시작 초기화,
아카이브 대조용 ID 조회, 분석 큐 조회, 약점/성장 집계, DB 크기를 잰다.
가져오기 비용은 실제 ingest_pgn_text로 표본을 재서 판당 비용으로 환산한다.

사용법: python scripts/benchmark_scale.py [--scales 5000,20000] [--ingest 1000]
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import coach, curriculum, db, pipeline, utils  # noqa: E402

PGN_MOVES = "1. e4 e5 " + " ".join(
    f"{i}. {'Nf3 Nc6' if i % 2 == 0 else 'Ng1 Nb8'}" for i in range(2, 21))
FEN = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"
PATTERNS = ["hanging_piece", "fork", "capture", "back_rank", "pin"]


def pgn(i: int) -> str:
    return (f'[White "Me"]\n[Black "Other{i}"]\n[Date "2024.{i % 12 + 1:02d}.01"]\n'
            f'[Result "1-0"]\n[TimeControl "600"]\n'
            f'[Link "https://www.chess.com/game/live/{1000000 + i}"]\n\n'
            f"{PGN_MOVES} 1-0\n\n")


def timed(fn):
    tracemalloc.start()
    t0 = time.perf_counter()
    out = fn()
    dt = time.perf_counter() - t0
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return out, dt, peak / 1e6


def build(root: Path, n: int) -> None:
    with patch("core.utils.project_root", return_value=root):
        db.init_db(force=True)
        conn = db.connect()
        try:
            now = int(time.time())
            games, decisions, labels = [], [], []
            did = 0
            for i in range(n):
                gid = f"g{i}"
                headers = {"White": "Me", "Black": f"Other{i}", "Date": "2024.01.01",
                           "Link": f"https://www.chess.com/game/live/{1000000 + i}"}
                games.append((gid, "human", "f", 1, 0, "none", pgn(i),
                              json.dumps(headers), "Me", f"Other{i}", "1-0",
                              f"2024.{i % 12 + 1:02d}.01", "600", str(1000000 + i)))
                for ply in range(20):
                    did += 1
                    decisions.append((did, gid, ply, "white", "e4", FEN, "human",
                                      now - (i % 90) * 86400, 1, 0.5))
                    if ply < 5:
                        labels.append((did, "opportunity", PATTERNS[ply], 1.0,
                                       "board", now))
            conn.executemany(
                "INSERT INTO games(game_id,source,file_id,processed,analyzed,"
                "analysis_status,pgn_text,headers_json,white_name,black_name,"
                "result,played_at,time_control,chesscom_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                games)
            conn.executemany(
                "INSERT INTO decisions(id,game_id,ply,side,move_san,fen_before,"
                "source,created_at,opportunity_scanned,engine_loss) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)", decisions)
            conn.executemany(
                "INSERT INTO decision_labels(decision_id,label_type,label_key,"
                "confidence,source,created_at) VALUES (?,?,?,?,?,?)", labels)
            conn.commit()
        finally:
            conn.close()


def bench_scale(n: int) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        build(root, n)
        with patch("core.utils.project_root", return_value=root):
            size_mb = (root / "data" / "app.db").stat().st_size / 1e6
            _, init_s, _ = timed(lambda: db.init_db(force=True))
            ids, ids_s, _ = timed(db.chesscom_link_ids)
            pending, queue_s, queue_mb = timed(lambda: db.games_needing_analysis("human"))
            pgn_mb = sum(len(g.get("pgn_text") or "") for g in pending) / 1e6
            _, weak_s, weak_mb = timed(curriculum.opportunity_weakness_stats)
            _, growth_s, growth_mb = timed(coach.pattern_period_metrics)
        return {"games": n, "db_mb": round(size_mb, 1),
                "kb_per_game": round(size_mb * 1000 / n, 2),
                "init_s": round(init_s, 3), "link_ids_s": round(ids_s, 3),
                "link_ids": len(ids), "queue_s": round(queue_s, 3),
                "queue_peak_mb": round(queue_mb, 1), "queue_pgn_mb": round(pgn_mb, 1),
                "weakness_s": round(weak_s, 3), "weakness_peak_mb": round(weak_mb, 1),
                "growth_s": round(growth_s, 3), "growth_peak_mb": round(growth_mb, 1)}


def bench_ingest(sample: int) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        cfg = {"chesscom": {"username": "Me", "fallback_color": "white"},
               "local": {"pgn_folder": str(root)}}
        text = "".join(pgn(i) for i in range(sample))
        with patch("core.utils.project_root", return_value=root):
            db.init_db(force=True)
            stats, dt, _ = timed(lambda: pipeline.ingest_pgn_text(
                text, "human", cfg, purge_variants=False))
        return {"sample": sample, "ingest_s": round(dt, 3),
                "ms_per_game": round(dt * 1000 / max(1, sample), 2),
                "new_games": stats.get("new_games")}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scales", default="5000,20000,50000,100000")
    ap.add_argument("--ingest", type=int, default=1000)
    args = ap.parse_args()
    for n in [int(s) for s in args.scales.split(",") if s.strip()]:
        print(json.dumps(bench_scale(n), ensure_ascii=False), flush=True)
    if args.ingest:
        print(json.dumps(bench_ingest(args.ingest), ensure_ascii=False))


if __name__ == "__main__":
    main()
