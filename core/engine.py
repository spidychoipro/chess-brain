"""Optional Stockfish bridge.

The engine is only ever used to *find my mistakes* in human games. The
notation training sub-feature never depends on it, so a missing or wrong
path simply disables the mistakes tab instead of breaking the app.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

import chess
import chess.engine


def engine_available(path: str) -> bool:
    return bool(path) and os.path.isfile(path)


def default_threads() -> int:
    """분석용 스레드 수.

    이 앱은 depth 6~20 사이의 *짧은* 탐색을 수백 번 돌린다. 이 구간에선
    Stockfish Lazy SMP 의 동기화/하이퍼스레딩 오버헤드가 이득을 넘어서서
    1스레드가 가장 빠르다(실측: depth12 1t 2.5s vs 8t 4.8s). 그래서 기본 1.
    아주 깊게(depth 24+) 돌릴 때만 늘리는 게 낫다.
    """
    return 1


MAX_ANALYSIS_WORKERS = 4


class EngineStartError(RuntimeError):
    """Stockfish 프로세스를 시작하지 못했을 때.

    Windows 리소스 고갈(0xc000012d 등)로 엔진 시작이 실패하면 분석을
    계속 시도하지 않고 즉시 중단해야 한다. 반복 재시도는 셸까지
    멈추게 만든다.
    """


def default_workers(cpu_count: Optional[int] = None) -> int:
    """병렬 분석 워커 수 (#231).

    엔진 하나에 스레드를 몰아주는 대신 1스레드 엔진 여러 개를 동시에
    돌린다. 다만 CPU-1개(최대 8개)까지 쓰면 Windows 셸이 Alt+Tab
    전환을 그릴 여유가 없어지고, 리소스 고갈 오류(0xc000012d)와
    작업표시줄 재시작까지 이어진 실측이 있었다. 그래서 코어 2개를
    시스템/UI 몫으로 남기고 상한도 4개로 낮춘다.
    """
    cpu = cpu_count if cpu_count is not None else (os.cpu_count() or 2)
    return max(1, min(MAX_ANALYSIS_WORKERS, cpu - 2))


def clamp_workers(value: Any) -> int:
    """설정값이 있어도 안전한 워커 수로 자른다. 0/음수는 자동."""
    try:
        workers = int(value or 0)
    except (TypeError, ValueError):
        workers = 0
    if workers <= 0:
        return default_workers()
    return max(1, min(MAX_ANALYSIS_WORKERS, workers))


# -- stockfish 자동 감지 ------------------------------------------------------

# 이름에 CPU 명령셋이 들어간 빌드가 여러 개 있으면 빠른 것부터 고른다.
def _sf_rank(name: str) -> int:
    n = name.lower()
    if n == "stockfish.exe":
        return 0
    for i, tag in enumerate(("bmi2", "avx2", "avx", "popcnt", "sse41"), start=1):
        if tag in n:
            return i
    return 6


# 훑을 때 건너뛸 폴더. OneDrive 는 규칙상 아예 열지 않는다(placeholder 다운로드 방지).
_SKIP_DIRS = {
    "windows", "$recycle.bin", "system volume information", "onedrive",
    "node_modules", ".git", ".venv", "venv", "__pycache__", "appdata",
    "saved games", "searches", "links", "favorites", "recent", "contacts",
    "templates", "nethood", "printhood", "start menu", "시작 메뉴",
    "my documents", "application data", "local settings", "cookies",
    "music", "pictures", "videos", "3d objects",
}


def _common_dirs() -> List[str]:
    env = os.environ.get
    home = env("USERPROFILE", "")
    local = env("LOCALAPPDATA", "")
    dirs = [
        local + r"\Programs",
        local + r"\Microsoft\WinGet\Links",
        local + r"\Microsoft\WinGet\Packages",
        home + r"\scoop\shims",
        home + r"\scoop\apps",
        r"C:\Program Files",
        r"C:\Program Files (x86)",
        r"C:\ProgramData\chocolatey\bin",
        r"C:\stockfish",
        home,
        home + r"\Downloads",
        home + r"\Desktop",
        home + r"\Documents",
        home + r"\Projects",
        home + r"\Dev",
        home + r"\chess분석",
        home + r"\chess-brain",
        home + r"\chesscom_pgn_auto",
    ]
    return [d for d in dirs if d and os.path.isdir(d)]


def _app_dirs() -> List[str]:
    """앱(또는 소스) 옆에 stockfish 를 같이 둔 경우를 잡는다."""
    dirs: List[str] = []
    try:
        from core.utils import project_root

        root = project_root()
        dirs += [str(root), str(root / "engines"), str(root.parent)]
    except Exception:
        pass
    dirs += [os.getcwd(), os.path.join(os.getcwd(), "engines")]
    seen, out = set(), []
    for d in dirs:
        ad = os.path.abspath(d)
        if ad not in seen and os.path.isdir(ad):
            seen.add(ad)
            out.append(ad)
    return out


def _walk_for_sf(root: str, max_depth: int = 3) -> List[str]:
    root = os.path.abspath(root)
    base = root.rstrip("\\/").count(os.sep)
    found: List[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        depth = dirpath.rstrip("\\/").count(os.sep) - base
        if depth >= max_depth:
            dirnames[:] = []
        else:
            dirnames[:] = [d for d in dirnames if d.lower() not in _SKIP_DIRS]
        for fn in filenames:
            low = fn.lower()
            if low.startswith("stockfish") and low.endswith(".exe"):
                found.append(os.path.join(dirpath, fn))
    return found


def find_stockfish(fast: bool = False) -> Optional[str]:
    """stockfish.exe 를 찾는다. ``fast=True`` 면 널리 훑지 않고 흔한 자리만 본다.

    PATH → 앱 옆 → 흔한 설치 위치 순. 결과는 CPU 명령셋이 빠른 빌드 우선.
    """
    which = shutil.which("stockfish")
    if which and os.path.isfile(which):
        return which

    candidates: List[str] = []
    # 앱 폴더도 재귀적으로 본다. 번들 엔진은 engines\stockfish\ 안에 있어서
    # 한 겹만 보면 못 찾는다 (릴리스 zip 이 그 구조로 들어간다).
    for d in _app_dirs():
        candidates += _walk_for_sf(d, max_depth=2)

    dirs = _common_dirs()
    # fast 는 한 단계만(=예: Downloads\stockfish\stockfish.exe 같은 한 겹 안쪽까지),
    # 버튼을 눌렀을 땐 몇 단계 더 들어가 본다.
    depth = 1 if fast else 3
    for d in dirs:
        candidates += _walk_for_sf(d, max_depth=depth)

    if not candidates:
        return None
    # 중복 제거 후 CPU 명령셋 빠른 빌드 우선.
    uniq = sorted(set(candidates))
    uniq.sort(key=lambda p: (_sf_rank(os.path.basename(p)), os.path.basename(p).lower()))
    return uniq[0]


def resolve_engine_path(path: str) -> str:
    """설정 경로가 비었거나 깨졌으면 앱 폴더의 번들/시스템 엔진으로 대체한다.

    릴리스 zip 에는 ``engines\\stockfish\\`` 가 같이 들어간다. 새 사용자는 설정을
    하나도 안 건드려도 분석이 돌아야 하므로, 저장된 경로가 없거나 예전 컴퓨터를
    가리키고 있으면 자동 감지로 넘어간다.
    """
    if path:
        p = os.path.expanduser(path)
        root = None
        try:
            from core.utils import project_root

            root = project_root()
        except Exception:
            pass
        if os.path.isabs(p) and os.path.isfile(p):
            return os.path.abspath(p)
        # 상대 경로는 cwd 가 아니라 앱 폴더 기준으로 먼저 찾는다. 더블클릭 실행 시
        # cwd 가 어디든 ( 바로가기 '시작 위치' 등 ) 번들 엔진을 찾을 수 있게.
        if root is not None:
            alt = root / p
            if alt.is_file():
                return str(alt.resolve())
        if os.path.isfile(p):
            return os.path.abspath(p)
    return find_stockfish(fast=True) or ""


def _to_pawns(pov) -> float:
    """Convert a PovScore to pawns from White's point of view."""
    score = pov.white()
    return float(score.score(mate_score=10000) or 0) / 100.0


@dataclass
class MistakeResult:
    eval_before: float
    eval_after: float
    loss: float
    best_san: str
    my_san: str
    reply_san: str = ""   # 내가 둔 수에 대한 상대의 최선 응수(왜 나빴는지)
    accepted_sans: List[str] = field(default_factory=list)
    best_line: List[str] = field(default_factory=list)
    reply_line: List[str] = field(default_factory=list)
    mate_before: Optional[int] = None
    mate_after: Optional[int] = None


def engine_popen_kwargs() -> Dict[str, Any]:
    """엔진 프로세스 실행 옵션 (#240).

    앱은 windowed 빌드(console=False)라 부모 콘솔이 없고, Stockfish는
    콘솔 실행 파일이라 플래그가 없으면 Windows가 엔진마다 새 터미널
    창을 연다. 병렬 분석은 워커마다 엔진을 띄우므로 창이 한꺼번에
    여러 개 열린다. CREATE_NO_WINDOW로 창 없이 실행한다.

    분석은 백그라운드 작업이므로 BELOW_NORMAL 우선순위로 띄운다.
    엔진이 CPU를 다 먹어도 Windows 셸과 다른 앱이 먼저 응답하게
    하기 위해서다.
    """
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        flags |= getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x00004000)
        return {"creationflags": flags}
    return {}


def _lower_engine_priority(engine: Any) -> None:
    """POSIX에서 엔진 프로세스 우선순위를 낮춘다. 실패해도 진행한다."""
    if os.name == "nt" or not hasattr(os, "setpriority"):
        return
    pid = getattr(engine, "pid", None)
    if not pid:
        proc = getattr(engine, "process", None)
        pid = getattr(proc, "pid", None)
    if not pid:
        return
    try:
        os.setpriority(os.PRIO_PROCESS, int(pid), 10)
    except (OSError, ValueError):
        pass


class Stockfish:
    """Thin wrapper so callers don't juggle process lifecycles."""

    def __init__(
        self,
        path: str,
        depth: int = 12,
        threads: Optional[int] = None,
        hash_mb: Optional[int] = None,
    ):
        resolved = resolve_engine_path(path) if path else find_stockfish(fast=True) or ""
        if not engine_available(resolved):
            raise FileNotFoundError(f"stockfish not found: {path or '(설정 없음)'}")
        self.path = resolved
        self.depth = depth
        # 0/None 이면 자동. 기본이 1스레드라 분석이 유난히 느렸다.
        self.threads = threads or default_threads()
        self.hash_mb = hash_mb if hash_mb is not None else 256
        self._engine: Optional[chess.engine.SimpleEngine] = None
        self.engine_name = os.path.basename(resolved)
        self.engine_version = ""

    def __enter__(self) -> "Stockfish":
        try:
            self._engine = chess.engine.SimpleEngine.popen_uci(
                self.path, **engine_popen_kwargs())
        except (OSError, chess.engine.EngineError) as exc:
            self._engine = None
            raise EngineStartError(
                "Stockfish를 시작하지 못해 분석을 중단했어요. "
                "시스템 리소스가 부족할 수 있으니 다른 앱을 닫고 "
                f"잠시 뒤 다시 시도해주세요. (원본 오류: {exc})"
            ) from exc
        _lower_engine_priority(self._engine)
        ident = getattr(self._engine, "id", {}) or {}
        full = str(ident.get("name") or "").strip()
        if full:
            self.engine_name = full
            parts = full.split()
            self.engine_version = parts[-1] if len(parts) > 1 else ""
        # 스레드/해시를 안 주면 1스레드라 실수 분석이 오래 걸린다.
        try:
            self._engine.configure({"Threads": int(self.threads), "Hash": int(self.hash_mb)})
        except Exception:  # noqa: BLE001 - 엔진이 옵션을 안 받아도 그냥 진행
            pass
        return self

    def __exit__(self, *exc: Any) -> None:
        if self._engine is not None:
            try:
                self._engine.quit()
            finally:
                self._engine = None

    def best_move(self, board: chess.Board) -> Dict[str, Any]:
        assert self._engine is not None
        info = self._engine.analyse(board, chess.engine.Limit(depth=self.depth))
        pv = info.get("pv") or []
        best = pv[0] if pv else None
        return {
            "info": info,
            "best": best,
            "best_san": board.san(best) if best else "",
            "pawns_white": _to_pawns(info["score"]),
        }

    def evaluate(self, board: chess.Board) -> float:
        info = self._engine.analyse(board, chess.engine.Limit(depth=self.depth))  # type: ignore[union-attr]
        return _to_pawns(info["score"])

    def candidates(self, board: chess.Board) -> List[Dict[str, Any]]:
        assert self._engine is not None
        infos = self._engine.analyse(board, chess.engine.Limit(depth=self.depth), multipv=3)
        return [{"info": info, "best_san": board.san(info["pv"][0]),
                 "pawns_white": _to_pawns(info["score"])}
                for info in infos if info.get("pv")]

    def screen_loss(self, board: chess.Board, move: chess.Move,
                    depth: int = 8, nodes: int = 20000) -> Dict[str, Any]:
        """2단계 분석의 1단계 스크리닝 (#231).

        MultiPV 1 + 노드 상한으로 빠르게 손실만 추정한다. 여기서 후보로
        걸린 수만 depth 12 MultiPV 3으로 확정 분석하므로, 실수 카드의
        품질은 그대로고 전체 시간은 후보 비율만큼으로 줄어든다.
        반환 loss는 내 관점 폰 단위(양수=손해).
        """
        assert self._engine is not None
        limit = chess.engine.Limit(depth=max(4, depth), nodes=max(1000, nodes))
        sign = 1.0 if board.turn == chess.WHITE else -1.0
        info = self._engine.analyse(board, limit)
        pv = info.get("pv") or []
        best_san = board.san(pv[0]) if pv else ""
        eval_before = _to_pawns(info["score"]) * sign
        mate_before = info["score"].pov(board.turn).mate()
        after_board = board.copy()
        after_board.push(move)
        mate_after = None
        if after_board.is_checkmate():
            eval_after = 100.0
        elif after_board.is_game_over():
            eval_after = 0.0
        else:
            after = self._engine.analyse(after_board, limit)
            eval_after = _to_pawns(after["score"]) * sign
            mate_after = after["score"].pov(board.turn).mate()
        return {
            "loss": round(max(0.0, eval_before - eval_after), 3),
            "eval_before": round(eval_before, 3),
            "eval_after": round(eval_after, 3),
            "best_san": best_san,
            "mate_before": mate_before,
            "mate_after": mate_after,
        }


def find_mistake(
    path: str,
    fen_before: str,
    played_uci: str,
    threshold: float = 0.80,
    depth: int = 12,
    engine: Optional[Stockfish] = None,
    skip_lost: bool = True,
    on_evaluation: Optional[Callable[[float], None]] = None,
    on_candidates: Optional[Callable[[list], None]] = None,
) -> Optional[MistakeResult]:
    """Return a MistakeResult when my move lost >= threshold pawns.

    ``skip_lost`` 가 켜지면 이미 4점 이상 지고 있거나 메이트당하기 직전인
    국면은 건너뛴다. 거기선 무슨 수를 둬도 갈라지지 않아서 복습 카드가
    될 수 없고, 연습 시간만 잡아먹는다.
    """
    board = chess.Board(fen_before)
    try:
        move = chess.Move.from_uci(played_uci)
    except ValueError:
        return None
    if move not in board.legal_moves:
        return None

    owns_engine = engine is None
    if owns_engine:
        engine = Stockfish(path, depth)
        engine.__enter__()

    try:
        candidates = engine.candidates(board)
        if not candidates:
            return None
        before = candidates[0]
        sign = 1.0 if board.turn == chess.WHITE else -1.0
        score_before = before["pawns_white"] * sign
        mate_before = before["info"]["score"].pov(board.turn).mate()
        if on_candidates:
            on_candidates([
                {"san": c["best_san"], "pawns_white": c["pawns_white"],
                 "mate": c["info"]["score"].pov(board.turn).mate()}
                for c in candidates
            ])
        # 패배 국면이어도 손실은 측정해 남긴다 (#189). 실수 카드만 만들지 않는다.
        lost_position = bool(skip_lost and (score_before <= -4.0 or (mate_before is not None and mate_before < 0)))

        my_san = board.san(move)
        best_san = before["best_san"]
        accepted = []
        for candidate in candidates:
            mate = candidate["info"]["score"].pov(board.turn).mate()
            value = candidate["pawns_white"] * sign
            if (mate_before is not None and mate_before > 0 and mate is not None and mate > 0) or (
                mate_before is None and mate is None and score_before - value <= 0.25
            ):
                accepted.append(candidate["best_san"])
        if best_san not in accepted:
            accepted.insert(0, best_san)

        # 엔진 최선수를 그대로 둔 건 실수가 아니다. 메이트 수용 포함해
        # 측정된 손실은 항상 남긴다 (#189): 메이트를 유지하면 손실 0.
        if my_san in accepted:
            if on_evaluation:
                candidate = next(c for c in candidates if c["best_san"] == my_san)
                cand_mate = candidate["info"]["score"].pov(board.turn).mate()
                if mate_before is not None and mate_before > 0 and cand_mate is not None and cand_mate > 0:
                    on_evaluation(0.0)
                elif mate_before is not None and mate_before < 0 and cand_mate is not None and cand_mate < 0:
                    on_evaluation(0.0)
                else:
                    on_evaluation(max(0.0, score_before - candidate["pawns_white"] * sign))
            return None

        after_board = board.copy()
        after_board.push(move)
        after = None
        mate_after = None
        # 수를 둔 뒤 국면이 끝났으면 엔진 점수를 믿지 말고 직접 판정한다.
        # 체크메이트 직후 Stockfish 는 Mate(0) 을 주는데, _to_pawns 가 부호를
        # 못 살려서 -100 으로 뒤집히는 문제가 있었다(메이트를 걸었는데 손실 200).
        if after_board.is_checkmate():
            score_after = 100.0              # 내가 메이트를 걸었다
        elif after_board.is_game_over():     # 스테일메이트/기물부족/50수 = 무승부
            score_after = 0.0
        else:
            after = engine.best_move(after_board)
            score_after = after["pawns_white"] * sign
            mate_after = after["info"]["score"].pov(board.turn).mate()

        loss = score_before - score_after
        if on_evaluation:
            on_evaluation(max(0.0, loss))

        if lost_position:
            return None
        if loss >= threshold:
            # 왜 나빴는지: 상대가 어떻게 응수했을지(처벌 수)를 같이 남긴다.
            # 국면이 끝났으면(메이트/무승부) 응수가 없으니 건너뛴다.
            reply_san = ""
            if not after_board.is_game_over():
                try:
                    reply_san = (after.get("best_san") or "") if after else ""
                except Exception:  # noqa: BLE001 - 응수 못 구해도 실수 자체는 살린다
                    reply_san = ""
            return MistakeResult(
                eval_before=round(score_before, 3),
                eval_after=round(score_after, 3),
                loss=round(loss, 3),
                best_san=best_san,
                my_san=my_san,
                reply_san=reply_san,
                accepted_sans=accepted,
                best_line=[m.uci() for m in before["info"].get("pv", [])[:8]],
                reply_line=([move.uci()] + [m.uci() for m in after["info"].get("pv", [])[:7]]) if after else [move.uci()],
                mate_before=mate_before,
                mate_after=mate_after,
            )
        return None
    finally:
        if owns_engine and engine is not None:
            engine.__exit__(None, None, None)
