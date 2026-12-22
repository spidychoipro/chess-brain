"""JSON config load/save.

Everything the app needs to remember (drive folder, stockfish path, SR
thresholds) lives in one small json file next to the code so the whole
folder can be copied around as a unit.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any, Dict

from core.utils import config_dir, ensure_dirs

DEFAULTS: Dict[str, Any] = {
    "chesscom": {
        "username": "",          # 내 chess.com 아이디 (빈 값이면 아래 색 기준)
        "fallback_color": "white",
        # 레거시 외부 도구 경로. #227부터 앱 내장 동기화가 기본이라 비워 둔다.
        "auto_fetch": False,       # 앱을 켤 때 chess.com 에서 새 대국 먼저 받기
        "sync_script": "",
        "python": "",            # 비우면 도구 옆 python.cmd 에 적힌 파이썬 사용
        "fetch_timeout": 900,    # 초. 최근 7일 확인용
        "full_fetch_timeout": 3600,  # 초. 사람+봇 과거 전부 따라잡기용
        "skip_drive_list": True,  # 드라이브 목록 대신 로컬 파일+processed로 중복 판단(빠름)
        # #227/#243 주 경로: 봇 대국은 로그인 세션이 필요한 본인 전용
        # 자료라 세션 없는 비공식 RPC는 401로 거절될 수 있다. 로그인된
        # 앱 전용 브라우저의 공식 Game History 전체 다운로드를 기본으로
        # 쓰고, RPC는 이 설정을 끈 경우의 보조 경로로만 둔다.
        "browser_path": "",      # 비우면 시스템 기본 브라우저 우선 (Firefox/Zen 기본이면 수동 안내)
        "history_download_fallback": True,  # 공식 전체 다운로드 주 경로 사용
        "history_download_main_migrated": False,
    },
    "google_drive": {
        "parent_folder_id": "",
        "parent_folder_name": "",
        # 폴더를 '링크가 있는 모든 사용자'로 공유했을 때 쓰는 API 키.
        # 있으면 구글 로그인(OAuth) 없이 바로 읽는다. (무료)
        "api_key": "",
    },
    "local": {
        "pgn_folder": "",        # 로컬 PGN 폴더 (드라이브에서 내려받을 위치)
    },
    "rclone": {
        # rclone 으로 드라이브 폴더를 로컬로 가져올 때 쓴다.
        # rclone 이 자체적으로 구글 인증을 갖고 있어서 앱은 API 키/OAuth 가 필요 없다.
        "binary": "",            # rclone.exe 경로 (비우면 PATH/흔한 위치 자동 탐색)
        "config": "",            # rclone.conf 경로 (비우면 rclone 기본 위치)
        "remote": "",            # 예: "gdrive:chess분석"
        "mount_point": "",       # mount 할 드라이브 문자 (예: "X:")
    },
    "stockfish": {
        "path": "",
        "depth": 12,
        "threads": 0,            # 0 = CPU 코어 자동 (예전엔 1스레드라 느렸음)
        "hash_mb": 256,
    },
    "analysis": {
        # 대규모 백로그 정책 (#214): depth를 낮춰 통계를 섞지 않는다.
        # 최근 대국은 전수, 오래된 대국은 시간·소스 층화 표본을 먼저 분석한다.
        "recent_full_games": 500,
        "old_sample_games": 500,
        "max_minutes_per_run": 60,  # 0이면 제한 없음. 끊긴 나머지는 다음 실행에 재개
        "workers": 0,  # 0=자동(CPU-2, 최대 4). 1스레드 엔진 병렬 개수 (#231)
        # 2단계 분석 (#231): 모든 수를 얕게 스크리닝하고 후보만 depth 12로 확정.
        # 실수 카드는 확정 결과만으로 만들고, 스크리닝 손실은 provenance에
        # stage=screening으로 구분해 남긴다(통계에 조용히 섞지 않음).
        "screening": True,
        "screen_depth": 8,
        "screen_nodes": 15000,
        "screen_candidate_loss": 0.25,  # 이 이상 추정 손실이면 확정 분석
        # 놓친 실수 감사 (#231): 비후보를 뒤에서 천천히 확정 분석해
        # 늦게 찾은 실수 카드를 추가한다. 첫 결과를 막지 않도록 실행당
        # 시간 예산을 두고 나머지는 다음 실행에 재개한다.
        "audit_enabled": True,
        "audit_seconds_per_run": 120,
    },
    "mistakes": {
        "loss_threshold": 0.80,  # pawn 단위 손실 임계값
        "skip_lost_positions": True,  # 이미 4점 이상 진 국면은 실수 카드로 만들지 않음
        "source": "human",       # 실수 분석 기본 소스
    },
    "training": {
        "session_minutes": 7,
        "default_source": "both",  # bot|human|both (화면 기본값 전체로 통일 #287)
        "default_mode": "recall",  # recall|drill
    },
    "sr": {
        "wrong_due_seconds": 600,  # 오답 후 재출제까지(초)
    },
    "ui": {
        "last_tab": "mistakes",
        # 첫 실행 체크리스트를 사용자가 숨겼는지 (#289 UX-09).
        "setup_checklist_dismissed": False,
        "theme": "default",  # default|dracula|dark|light
    },
}

# 문제 1개 예상 시간의 단일 기준 (#289 UX-09). 훈련 시간 설정으로 문제
# 수를 정할 때와 오늘 화면 예상 시간을 표시할 때 모두 이 값을 쓴다.
# 예전에는 설정 쪽이 40초, 오늘 화면이 72초·12분 고정이라 어긋났다.
SECONDS_PER_PROBLEM = 72


def config_path() -> Path:
    ensure_dirs()
    return config_dir() / "config.json"


def session_minutes(cfg: Dict[str, Any]) -> int:
    """설정한 오늘 훈련 시간(분). 문제 수·예상 시간 계산이 공유한다."""
    return max(1, int(get(cfg, "training.session_minutes", 7) or 7))


def session_problem_limit(cfg: Dict[str, Any]) -> int:
    """훈련 시간 안에 들어가는 문제 수. 오늘 화면 예상 시간과 같은 기준."""
    return max(1, min(10, session_minutes(cfg) * 60 // SECONDS_PER_PROBLEM))


LAST_LOAD_WARNING = ""


def load_config() -> Dict[str, Any]:
    global LAST_LOAD_WARNING
    LAST_LOAD_WARNING = ""
    p = config_path()
    if not p.exists():
        save_config(DEFAULTS)
        return json.loads(json.dumps(DEFAULTS))

    try:
        with p.open("r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("config root must be an object")
    except Exception:
        # 손상 원본을 보존한다. 다음 저장이 복구 기회를 없애면 안 된다 (#177).
        try:
            stamp = time.strftime('%Y%m%d%H%M%S') + f"-{time.time_ns() % 1000000:06d}"
            backup = p.with_name(f"config.corrupt-{stamp}.json")
            n=1
            while backup.exists():
                backup = p.with_name(f"config.corrupt-{stamp}-{n}.json"); n+=1
            shutil.copy2(p, backup)
            LAST_LOAD_WARNING = f"손상된 설정을 {backup.name}에 백업하고 기본값으로 시작합니다."
        except Exception:
            LAST_LOAD_WARNING = "손상된 설정을 읽지 못해 기본값으로 시작합니다."
        data = {}

    merged = json.loads(json.dumps(DEFAULTS))
    for k, v in data.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k].update(v)
        else:
            merged[k] = v
    # #243 마이그레이션: 옛 기본값 False가 저장돼 있어도 공식 다운로드를
    # 주 경로로 한 번 켠다. 이후 사용자가 끄면 그 선택은 존중한다.
    chesscom_cfg = merged.setdefault("chesscom", {})
    if not chesscom_cfg.get("history_download_main_migrated"):
        chesscom_cfg["history_download_fallback"] = True
        chesscom_cfg["history_download_main_migrated"] = True
    return merged


def save_config(cfg: Dict[str, Any]) -> None:
    """임시 파일에 쓰고 fsync 후 rename해 원자적으로 교체한다 (#177)."""
    ensure_dirs()
    p = config_path()
    fd, tmp = tempfile.mkstemp(prefix=".config-", suffix=".tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
        try: os.chmod(p, 0o600)
        except OSError: pass
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def get(cfg: Dict[str, Any], path: str, default: Any = None) -> Any:
    """cfg 에서 'a.b.c' 형태로 안전하게 값을 꺼낸다."""
    node: Any = cfg
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def set_(cfg: Dict[str, Any], path: str, value: Any) -> None:
    parts = path.split(".")
    node = cfg
    for part in parts[:-1]:
        nxt = node.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            node[part] = nxt
        node = nxt
    node[parts[-1]] = value
