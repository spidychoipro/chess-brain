"""Global job lock and process-tree termination (#191)."""
import os, signal, subprocess, threading
from contextlib import contextmanager
_LOCK=threading.Lock(); _owner=None
@contextmanager
def global_job(name):
 global _owner
 if not _LOCK.acquire(blocking=False): raise RuntimeError(f"이미 다른 작업이 실행 중입니다: {_owner}")
 _owner=name
 try: yield
 finally: _owner=None; _LOCK.release()
def current_job(): return _owner
def creation_flags():
 return getattr(subprocess,"CREATE_NEW_PROCESS_GROUP",0)|getattr(subprocess,"CREATE_NO_WINDOW",0)
def terminate_tree(proc, timeout=3):
 if proc is None or proc.poll() is not None: return
 try:
  if os.name=="nt": subprocess.run(["taskkill","/PID",str(proc.pid),"/T","/F"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=timeout)
  else:
   try: os.killpg(os.getpgid(proc.pid),signal.SIGTERM)
   except Exception: proc.terminate()
  proc.wait(timeout=timeout)
 except Exception:
  try: proc.kill(); proc.wait(timeout=timeout)
  except Exception: pass
