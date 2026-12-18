"""Maia-2 로컬 실행 가능성 측정. 패키지가 없으면 unavailable로 기록한다."""
from __future__ import annotations
import argparse, json, resource, time
def main():
    ap=argparse.ArgumentParser(); ap.add_argument("--positions",type=int,default=20); args=ap.parse_args(); started=time.perf_counter()
    try: import maia2
    except Exception as exc:
        print(json.dumps({"available":False,"reason":f"maia2 패키지 없음: {exc}","gpu_required":False,"positions":args.positions},ensure_ascii=False)); return 0
    print(json.dumps({"available":True,"module":getattr(maia2,"__file__",""),"load_seconds":round(time.perf_counter()-started,3),
      "max_rss_kb":resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,"positions":args.positions,
      "note":"포지션 추론 벤치는 모델 파일 경로가 확정된 뒤 실행"},ensure_ascii=False)); return 0
if __name__=="__main__": raise SystemExit(main())
