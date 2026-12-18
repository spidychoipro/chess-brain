"""Maia-2 로컬 실행 가능성 측정 (Windows 포함 크로스플랫폼).

패키지가 없으면 unavailable로 기록한다. 큰 다운로드는 하지 않는다.
Windows에서는 Unix 전용 resource 모듈을 import하지 않는다.
"""
from __future__ import annotations
import argparse, json, platform, sys, time

def max_rss_mb():
    """최대 RSS(MB). 플랫폼별로 가능한 방법만 쓰고, 안 되면 None."""
    try:
        import resource  # Unix 전용
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        # Linux는 KB, macOS는 bytes
        return round(rss / (1024 * 1024) if sys.platform == "darwin" else rss / 1024, 1)
    except Exception:
        pass
    if sys.platform.startswith("win"):
        try:
            import ctypes
            from ctypes import wintypes
            class PMC(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
            pmc = PMC(); pmc.cb = ctypes.sizeof(PMC)
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
                return round(pmc.PeakWorkingSetSize / (1024 * 1024), 1)
        except Exception:
            pass
    return None

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--positions", type=int, default=20); args = ap.parse_args()
    started = time.perf_counter()
    base = {"platform": platform.platform(), "python": sys.version.split()[0],
            "gpu_required": False, "positions": args.positions}
    try:
        import maia2
    except Exception as exc:
        print(json.dumps({**base, "available": False, "reason": f"maia2 패키지 없음: {exc}",
                          "max_rss_mb": max_rss_mb()}, ensure_ascii=False)); return 0
    # 패키지가 있어도 모델 가중치/추론 API가 확정되지 않으면 추론 지연을 지어내지 않는다.
    print(json.dumps({**base, "available": True, "module": getattr(maia2, "__file__", ""),
                      "load_seconds": round(time.perf_counter() - started, 3),
                      "max_rss_mb": max_rss_mb(),
                      "inference_measured": False,
                      "note": "모델 파일 경로와 추론 API가 확정된 뒤 포지션 추론 지연을 측정"}, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
