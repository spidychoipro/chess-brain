"""Job locks and process-tree termination (#191, #211).

Background sync must not block analysis (and vice versa), so locks are
per-category and re-entrant for the owning thread: ``auto_catch_up`` may call
``sync_local_folder`` while already holding the sync lock. Two different
categories may run at once; the same category still excludes itself.
``global_job`` keeps its old all-blocking meaning for other callers.
"""
import os, signal, subprocess, threading
from contextlib import contextmanager

_LOCK = threading.Lock()
_owner = None
_named: dict = {}
_named_guard = threading.Lock()


@contextmanager
def global_job(name):
    global _owner
    if not _LOCK.acquire(blocking=False):
        raise RuntimeError(f"이미 다른 작업이 실행 중입니다: {_owner}")
    _owner = name
    try:
        yield
    finally:
        _owner = None
        _LOCK.release()


@contextmanager
def named_job(category, name=None):
    """Hold only ``category`` (e.g. sync/analysis), re-entrant per thread."""
    ident = threading.get_ident()
    with _named_guard:
        entry = _named.get(category)
        if entry is not None and entry[0] != ident:
            raise RuntimeError(f"이미 다른 작업이 실행 중입니다: {entry[1] or category}")
        if entry is None:
            _named[category] = [ident, name or category, 1]
        else:
            entry[2] += 1
    try:
        yield
    finally:
        with _named_guard:
            entry = _named.get(category)
            if entry is not None and entry[0] == ident:
                entry[2] -= 1
                if entry[2] <= 0:
                    del _named[category]


def current_job():
    return _owner


def current_named_jobs():
    with _named_guard:
        return {k: v[1] for k, v in _named.items()}


def creation_flags():
    return getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
        subprocess, "CREATE_NO_WINDOW", 0
    )


def terminate_tree(proc, timeout=3):
    if proc is None or proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout,
                creationflags=creation_flags(),
            )
        else:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except Exception:
                proc.terminate()
        proc.wait(timeout=timeout)
    except Exception:
        try:
            proc.kill(); proc.wait(timeout=timeout)
        except Exception:
            pass
