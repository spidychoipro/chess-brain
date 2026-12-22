"""Run a long pipeline call on a thread so the window keeps breathing."""
from __future__ import annotations

import inspect
from typing import Any, Callable, Dict

from PySide6.QtCore import QThread, Signal

# 실행 중인 워커를 스레드가 완전히 끝날 때까지 살려 둔다.
# ended 신호는 run() 안에서 나가므로, 그 슬롯이 참조를 None으로
# 지우면 QThread 객체가 스레드 종료 전에 파괴돼
# "QThread: Destroyed while thread is still running"으로 앱 전체가
# abort 된다 (실기기 자동 종료, 2026-12-22). 참조를 어디서 지우든
# finished까지는 이 집합이 붙잡는다.
_LIVE_WORKERS: set = set()


class PipelineWorker(QThread):
    message = Signal(str)
    progressed = Signal(int, int, str)  # 현재, 전체, 설명
    done = Signal(dict)
    failed = Signal(str)
    ended = Signal(str)  # done / cancelled / failed — 상태 라벨 정리용
    refreshed = Signal()  # 단계 완료로 화면을 다시 읽어도 될 때 (#211)

    def __init__(self, fn: Callable[..., Dict[str, Any]], **kwargs: Any):
        super().__init__()
        self._fn = fn
        self._kwargs = kwargs
        self._retained = False

    def start(self, *args: Any, **kwargs: Any) -> None:  # noqa: D102
        if not self._retained:
            self._retained = True
            _LIVE_WORKERS.add(self)
            self.finished.connect(lambda: _LIVE_WORKERS.discard(self))
        super().start(*args, **kwargs)

    def run(self) -> None:  # noqa: D401 - Qt entry point
        def report(value):
            if isinstance(value, dict):
                done = int(value.get("done", 0) or 0)
                total = int(value.get("total", 0) or 0)
                text = str(value.get("message", "") or "")
                self.progressed.emit(done, total, text)
                if value.get("refresh"):
                    self.refreshed.emit()
            else:
                text = str(value)
            self.message.emit(text)

        try:
            if self.isInterruptionRequested():
                raise InterruptedError("작업이 중단되었습니다.")
            report("작업을 시작합니다…")
            kwargs = dict(self._kwargs)

            def accepts(name):
                # 시그니처에 없는 인자를 넘기면 TypeError로 작업 전체가
                # 실패한다(중복 정리 on_progress 사고). 받는 함수에만 넘긴다.
                try:
                    params = inspect.signature(self._fn).parameters
                except (TypeError, ValueError):
                    return True
                return name in params or any(
                    q.kind == inspect.Parameter.VAR_KEYWORD
                    for q in params.values()
                )

            if accepts("is_cancelled"):
                kwargs.setdefault("is_cancelled", self.isInterruptionRequested)
            if accepts("on_progress"):
                kwargs.setdefault("on_progress", report)
            result = self._fn(**kwargs)
            if self.isInterruptionRequested():
                raise InterruptedError("작업이 중단되었습니다.")
            self.done.emit(result or {})
            self.ended.emit("done")
        except InterruptedError:
            self.ended.emit("cancelled")
        except Exception as exc:  # surface to the UI instead of dying silently
            self.failed.emit(str(exc))
            self.ended.emit("failed")
