"""오늘 세션·성장·개인화 코칭 로직. 성장 판정은 실제 대국 기회 대비 손실만 쓴다."""
from __future__ import annotations
from collections import Counter, defaultdict
from typing import Any, Dict, Iterable, List, Optional
import chess
from core import config as cfg_mod
from core import curriculum, db
from core.utils import now_ts
BIG_LOSS = curriculum.BIG_LOSS_THRESHOLD
# 단일 기준은 core.config에 있다 (#289 UX-09). 여기서는 재노출만 한다.
SECONDS_PER_PROBLEM = cfg_mod.SECONDS_PER_PROBLEM
CHECKLISTS = {
 "hanging":"수를 두기 전, 내 기물이 공짜로 잡히는지 확인하기",
 "fork":"상대 나이트·퀸이 두 기물을 동시에 노리는지 확인하기",
 "back_rank":"킹의 도망 칸과 백 랭크를 확인하기",
 "missed_capture":"잡을 수 있는 기물이 있는지 먼저 찾기",
 "missed_mate":"체크와 메이트 후보를 먼저 찾기",
 "allowed_mate":"상대 체크·메이트 위협을 먼저 막기",
 "pin":"핀에 묶인 기물을 움직이기 전에 뒤 기물 확인하기",
 "endgame":"킹을 중앙으로, 폰 구조와 상대 킹 위치 확인하기",
 "opening":"오프닝에서는 기물 전개와 킹 안전을 먼저 확인하기",
 "tactic":"체크·캡처·위협 순서로 후보 수 찾기",
 "positional":"가장 나쁜 기물을 개선할 수 있는지 찾기"}

def _label(k): return curriculum.THEMES.get(k, curriculum.OPPORTUNITY_LABELS.get(k,k or "전술"))

def compose_today_session(limit=10, minutes=7, source=None):
    # minutes 기본값은 설정 기본 훈련 시간(7분)과 같다. 호출자는 설정값을 넘긴다.
    cap=min(max(1,int(limit or 10)),max(1,int(minutes or 7)*60//SECONDS_PER_PROBLEM))
    topics=exploration_topics(limit=3); strengths=strength_training_plan(limit=2,source=source)
    picked=[]; seen=set()
    def add(rows,kind,reason):
        for row in rows:
            key=(kind,row.get("id"),row.get("fen"))
            if key in seen or len(picked)>=cap: continue
            seen.add(key); item=dict(row); item.update(session_kind=kind,session_reason=reason,estimated_seconds=SECONDS_PER_PROBLEM,item_type="mistake" if row.get("best_san") else "problem"); picked.append(item)
    for t in topics[:1]: add(curriculum.recommend(limit=2,source=source,focus=t.get("theme")),"exploration",t["reason"])
    add(curriculum.recommend(limit=cap,source=source),"weakness","기회 대비 약점 패턴 우선")
    add(db.mistakes_due(limit=cap,source=source),"spaced","간격 반복 복습 예정")
    for p in strengths[:1]: add(curriculum.recommend(limit=1,source=source,focus=p.get("theme")),"strength",p["reason"])
    add(db.problems_due(limit=cap,source=source),"recall","실제 기보 수 재현")
    # 변형/대조: 검증 통과한 것만, 원본 일정에 영향 없는 연습으로 섞는다.
    base=next((i for i in picked if i.get("item_type")=="mistake"),None)
    if base is not None and cap>=3:
        for gen in generated_problems(base):
            if gen.get("generated_kind") in ("variant","contrast"):
                gen.update(session_kind=gen["generated_kind"],session_reason=gen["generated_reason"],
                           estimated_seconds=SECONDS_PER_PROBLEM,item_type="mistake",practice=True)
                picked.append(gen)
        picked=picked[:cap]
    counts=Counter(i["session_kind"] for i in picked); reasons=[]
    if counts.get("weakness"): reasons.append(f"약점 패턴 {counts['weakness']}문제")
    if counts.get("spaced"): reasons.append(f"간격 반복 {counts['spaced']}문제")
    if counts.get("exploration"): reasons.append("탐색에서 궁금했던 유형 포함")
    if counts.get("strength"): reasons.append("강점 유지 문제 소량 포함")
    if counts.get("variant") or counts.get("contrast"): reasons.append("검증된 변형/대조 문제 포함")
    if not picked: reasons.append("아직 복습할 실제 국면이 없습니다. 대국을 가져와 분석하면 세션이 구성됩니다.")
    return {"items":picked,"count":len(picked),"limit":cap,"estimated_minutes":round(len(picked)*SECONDS_PER_PROBLEM/60,1),
            "reasons":reasons,"missing":[] if picked else ["변형/대조 문제는 원본 문제가 있을 때 생성합니다."],
            "topics":topics,"strengths":strengths}

def session_feedback(results):
    rows=list(results or []); missed=[r for r in rows if r.get("grade") not in (None,"first_try") or r.get("revealed")]
    themes=Counter((r.get("theme") or "tactic") for r in missed); checklist=[]
    for theme,_ in themes.most_common(3):
        text=CHECKLISTS.get(theme,CHECKLISTS["tactic"])
        if text not in checklist: checklist.append(text)
    if not checklist: checklist=["수를 두기 전 상대의 체크·캡처·위협 확인하기"]
    clues=[f"{_label(t)} 단서를 {n}번 놓쳤습니다." for t,n in themes.most_common(3)]
    return {"done":len(rows),"missed":len(missed),"clues":clues,"checklist":checklist,
            "next_action":checklist[0],"summary":" · ".join(clues) if clues else "이번 세션에서는 큰 단서 누락이 없었습니다."}

def _valid(b): return b.is_valid() and not b.is_game_over()
def _target_san(item): return item.get("best_san") or item.get("target_san") or ""
def _target_legal(board,item):
    san=_target_san(item)
    if not san: return False
    try: board.parse_san(san); return True
    except Exception: return False
def _pattern_present(board,theme):
    side=board.turn; enemy=not side
    if theme=="hanging": return any(p.color==side and p.piece_type not in (chess.PAWN,chess.KING) and board.is_attacked_by(enemy,sq) for sq,p in board.piece_map().items())
    if theme=="fork": return bool(curriculum._fork_squares(board,side))
    if theme=="back_rank": return curriculum._back_rank_risk(board,side)
    if theme=="pin": return bool(curriculum._pin_set(board,side))
    if theme in ("missed_capture","capture"):
        return any(board.is_capture(m) and (board.piece_at(m.to_square) and board.piece_at(m.to_square).piece_type!=chess.PAWN) for m in board.legal_moves)
    if theme in ("missed_mate","mate_in_one"):
        for m in board.legal_moves:
            b=board.copy(stack=False); b.push(m)
            if b.is_checkmate(): return True
        return False
    if theme in ("allowed_mate","in_check"): return board.is_check()
    return None
def _generated_ok(original_board,cand,item,kind):
    if not _valid(cand) or not _target_legal(cand,item): return False
    theme=item.get("theme") or ""
    before=_pattern_present(original_board,theme); after=_pattern_present(cand,theme)
    if before is None or after is None: return True
    return after if kind=="variant" else (not after if before else True)
def generate_variant_problem(item):
    original=dict(item)
    try: board=chess.Board(item["fen"])
    except Exception: return {**original,"generated_kind":"fallback","generated_reason":"원본 FEN을 읽을 수 없어 원래 문제 사용"}
    for sq,piece in sorted(board.piece_map().items()):
        if piece.piece_type==chess.KING: continue
        f,r=chess.square_file(sq),chess.square_rank(sq)
        for df,dr in ((1,0),(-1,0),(0,1),(0,-1),(1,1),(-1,-1)):
            nf,nr=f+df,r+dr
            if not(0<=nf<8 and 0<=nr<8): continue
            dest=chess.square(nf,nr)
            if board.piece_at(dest) is not None or (piece.piece_type==chess.PAWN and nr in (0,7)): continue
            cand=board.copy(stack=False); cand.remove_piece_at(sq); cand.set_piece_at(dest,piece); cand.clear_stack()
            if _generated_ok(board,cand,item,"variant"): return {**original,"fen":cand.fen(),"generated_kind":"variant","generated_reason":f"{chess.square_name(sq)} 기물을 {chess.square_name(dest)}로 옮긴 변형"}
    return {**original,"generated_kind":"fallback","generated_reason":"합법 변형을 만들지 못해 원래 문제 사용"}
def generate_contrast_problem(item):
    original=dict(item)
    try: board=chess.Board(item["fen"])
    except Exception: return {**original,"generated_kind":"fallback","generated_reason":"원본 FEN을 읽을 수 없어 원래 문제 사용"}
    enemy=not board.turn
    cands=sorted(((curriculum.PIECE_VALUE[p.piece_type],sq) for sq,p in board.piece_map().items() if p.color==enemy and p.piece_type not in(chess.KING,chess.PAWN)),reverse=True)
    for _,sq in cands:
        cand=board.copy(stack=False); cand.remove_piece_at(sq); cand.clear_stack()
        if _generated_ok(board,cand,item,"contrast"): return {**original,"fen":cand.fen(),"generated_kind":"contrast","generated_reason":f"상대 {chess.square_name(sq)} 공격 기물을 제거한 대조 국면"}
    return {**original,"generated_kind":"fallback","generated_reason":"합법 대조 국면을 만들지 못해 원래 문제 사용"}
def generated_problems(item): return [generate_variant_problem(item),generate_contrast_problem(item)]

def _records_from_db(source=None):
    where=["dl.label_type='opportunity'","dl.label_key<>'missed_capture'"]; params=[]
    if source in("bot","human"): where.append("d.source=?"); params.append(source)
    conn=db.connect()
    try:
        rows=conn.execute(f"""SELECT dl.label_key pattern,COALESCE(d.engine_loss,m.loss) loss,
          COALESCE(d.created_at,0) created_at,d.clock_seconds,d.phase,d.fen_before,g.opening,g.eco
          FROM decision_labels dl JOIN decisions d ON d.id=dl.decision_id
          LEFT JOIN games g ON g.game_id=d.game_id
          LEFT JOIN mistakes m ON m.source_game_id=d.game_id AND m.ply=d.ply AND m.excluded=0
          WHERE {' AND '.join(where)}""",params).fetchall(); return [dict(r) for r in rows]
    finally: conn.close()

def pattern_period_metrics(records=None,weeks=4,now=None,source=None,phase=None):
    now=now_ts() if now is None else int(now); span=weeks*7*86400; groups={}
    if records is None:
        # #213: 관찰 행 전체를 가져오지 않고 패턴×기간 집계만 받는다.
        where=["dl.label_type='opportunity'","dl.label_key<>'missed_capture'"]; params=[now-span,now-2*span,BIG_LOSS]
        if source in("bot","human"): where.append("d.source=?"); params.append(source)
        if phase: where.append("d.phase=?"); params.append(phase)
        conn=db.connect()
        try:
            rows=conn.execute(f"""SELECT dl.label_key pattern,
              CASE WHEN COALESCE(d.created_at,0)>=? THEN 'recent'
                   WHEN COALESCE(d.created_at,0)>=? THEN 'prior' ELSE 'older' END period,
              COUNT(*) opportunities,
              SUM(CASE WHEN COALESCE(d.engine_loss,m.loss) IS NOT NULL THEN 1 ELSE 0 END) measured,
              SUM(CASE WHEN COALESCE(d.engine_loss,m.loss)>=? THEN 1 ELSE 0 END) big_losses,
              COALESCE(SUM(COALESCE(d.engine_loss,m.loss)),0) loss_sum
              FROM decision_labels dl JOIN decisions d ON d.id=dl.decision_id
              LEFT JOIN mistakes m ON m.source_game_id=d.game_id AND m.ply=d.ply AND m.excluded=0
              WHERE {' AND '.join(where)} GROUP BY dl.label_key, period""",params).fetchall()
        finally: conn.close()
        for r in rows:
            g=groups.setdefault(r["pattern"],{"pattern":r["pattern"],"label":_label(r["pattern"])})
            for key in("all",r["period"]):
                b=g.setdefault(key,{"opportunities":0,"measured":0,"big_losses":0,"loss_sum":0.0})
                b["opportunities"]+=int(r["opportunities"] or 0); b["measured"]+=int(r["measured"] or 0)
                b["big_losses"]+=int(r["big_losses"] or 0); b["loss_sum"]+=float(r["loss_sum"] or 0)
        rows=[]
    else:
        rows=list(records)
    for rec in rows:
        pattern=rec.get("pattern") or rec.get("label_key") or ""
        if not pattern: continue
        g=groups.setdefault(pattern,{"pattern":pattern,"label":_label(pattern)})
        ts=int(rec.get("created_at") or 0); period="recent" if ts>=now-span else "prior" if ts>=now-2*span else "older"
        for key in("all",period):
            b=g.setdefault(key,{"opportunities":0,"measured":0,"big_losses":0,"loss_sum":0.0}); b["opportunities"]+=1
            if rec.get("loss") is not None:
                loss=float(rec["loss"]); b["measured"]+=1; b["big_losses"]+=int(loss>=BIG_LOSS); b["loss_sum"]+=loss
    patterns=[]
    for g in groups.values():
        for key in("all","recent","prior","older"):
            b=g.setdefault(key,{"opportunities":0,"measured":0,"big_losses":0,"loss_sum":0.0})
            b["error_rate"]=b["big_losses"]/b["measured"] if b["measured"] else None
            b["avg_loss"]=b["loss_sum"]/b["measured"] if b["measured"] else None
            b["sample"]=curriculum.sample_band(b["measured"]); b.pop("loss_sum",None)
        g["sample"]=g["all"]["sample"]; patterns.append(g)
    patterns.sort(key=lambda p:(-(p["all"]["error_rate"] or -1),-p["all"]["opportunities"]))
    return {"patterns":patterns,"weeks":weeks,"now":now}

def _rate_text(bucket):
    if bucket.get("error_rate") is None: return "미측정"
    return f"{bucket['big_losses']}/{bucket['measured']}회 ({bucket['error_rate']:.0%})"

def growth_card_line(card):
    """성장 카드 한 줄: 기회·측정 수, 오류율 변화, 표본 상태를 함께 보인다 (#187)."""
    recent,prior=card["recent"],card["prior"]
    delta=card.get("delta")
    delta_text="변화 미측정" if delta is None else f"오류율 변화 {delta*100:+.0f}%p"
    strength="안정 표본" if card.get("strong_sample") else "패턴 후보(강한 결론 아님)" if card.get("enough_sample") else "표본 부족"
    return (f"{card['label']}: {card['direction']} · 최근 기회 {recent['opportunities']}회/측정 {recent['measured']}회 "
            f"{_rate_text(recent)} · 직전 기회 {prior['opportunities']}회/측정 {prior['measured']}회 {_rate_text(prior)} · "
            f"{delta_text} · 표본 {strength} (최근 {recent.get('sample','')}/직전 {prior.get('sample','')})")

def growth_trends(metrics=None,**kwargs):
    metrics=metrics or pattern_period_metrics(**kwargs); cards=[]
    for p in metrics.get("patterns",[]):
        recent,prior=p["recent"],p["prior"]
        # 기간당 측정 10개부터는 '패턴 후보' 방향만, 30개부터 강한 결론 (#187).
        enough=recent["measured"]>=10 and prior["measured"]>=10
        strong=recent["measured"]>=30 and prior["measured"]>=30
        delta=None; direction="판단 보류"
        if enough and recent["error_rate"] is not None and prior["error_rate"] is not None:
            delta=recent["error_rate"]-prior["error_rate"]
            direction="줄어드는 중" if delta<-0.03 else "늘어나는 중" if delta>0.03 else "비슷함"
        card={"pattern":p["pattern"],"label":p["label"],"direction":direction,"delta":delta,
          "recent":recent,"prior":prior,"sample":p["sample"],"enough_sample":enough,"strong_sample":strong,
          "next_action":CHECKLISTS.get(curriculum.OPPORTUNITY_TO_THEME.get(p["pattern"],p["pattern"]),CHECKLISTS["tactic"]) if enough else ""}
        card["message"]=growth_card_line(card) if enough else growth_card_line(card)+" · 표본 부족으로 개선 여부를 판단하지 않습니다."
        cards.append(card)
    worsening=next((c for c in cards if c["enough_sample"] and c["direction"]=="늘어나는 중"),None)
    sufficient=next((c for c in cards if c["enough_sample"]),None)
    if worsening: next_action=worsening["next_action"]
    elif sufficient: next_action=sufficient["next_action"]
    else: next_action="표본이 기간당 측정 10회 이상 쌓일 때까지 다음 행동을 단정하지 않습니다. 대국을 더 분석해 패턴 표본을 쌓기"
    return {"cards":cards,"next_action":next_action,"rating_note":"레이팅은 보조 지표이며 성장 판정에는 기회 대비 손실을 사용합니다."}

def time_pressure_line(metrics=None,**kwargs):
    """시간 압박 구간 표시 줄. clock이 없으면 비활성임을 명시한다 (#187)."""
    metrics=metrics or time_pressure_metrics(**kwargs); buckets=metrics["buckets"]
    if not metrics.get("enabled"):
        unknown=buckets["unknown"]
        return (f"시간 압박: clock 데이터가 없어 구간 분리 비활성입니다 "
                f"(clock 없음 기회 {unknown['opportunities']}회/측정 {unknown['measured']}회).")
    def part(title,key):
        b=buckets[key]; return f"{title} 기회 {b['opportunities']}회/측정 {b['measured']}회 {_rate_text(b)}"
    return (f"시간 압박 ({metrics['threshold_seconds']:.0f}초 미만): {part('압박','pressure')} · "
            f"{part('정상','normal')} · {part('clock 없음','unknown')}")

def time_pressure_metrics(records=None,threshold=30.0,source=None):
    if records is None:
        # #213: 구간×패턴 집계만 SQL로 받는다.
        where=["dl.label_type='opportunity'","dl.label_key<>'missed_capture'"]
        params=[threshold,BIG_LOSS]
        if source in("bot","human"): where.append("d.source=?"); params.append(source)
        conn=db.connect()
        try:
            agg=conn.execute(f"""SELECT CASE WHEN d.clock_seconds IS NULL THEN 'unknown'
                WHEN d.clock_seconds<? THEN 'pressure' ELSE 'normal' END bucket,
                dl.label_key pattern, COUNT(*) opportunities,
                SUM(CASE WHEN COALESCE(d.engine_loss,m.loss) IS NOT NULL THEN 1 ELSE 0 END) measured,
                SUM(CASE WHEN COALESCE(d.engine_loss,m.loss)>=? THEN 1 ELSE 0 END) big_losses,
                COALESCE(SUM(COALESCE(d.engine_loss,m.loss)),0) loss_sum
                FROM decision_labels dl JOIN decisions d ON d.id=dl.decision_id
                LEFT JOIN mistakes m ON m.source_game_id=d.game_id AND m.ply=d.ply AND m.excluded=0
                WHERE {' AND '.join(where)} GROUP BY bucket, dl.label_key""",params).fetchall()
        finally: conn.close()
        buckets={k:{"opportunities":0,"measured":0,"big_losses":0,"loss_sum":0.0} for k in("pressure","normal","unknown")}
        by_pattern={}
        for r in agg:
            b=buckets[r["bucket"]]; b["opportunities"]+=int(r["opportunities"] or 0)
            b["measured"]+=int(r["measured"] or 0); b["big_losses"]+=int(r["big_losses"] or 0)
            b["loss_sum"]+=float(r["loss_sum"] or 0)
            if r["bucket"]=="pressure":
                pp=by_pattern.setdefault(r["pattern"] or "tactic",{"pressure_measured":0,"pressure_big":0})
                pp["pressure_measured"]+=int(r["measured"] or 0); pp["pressure_big"]+=int(r["big_losses"] or 0)
        for b in buckets.values():
            b["error_rate"]=b["big_losses"]/b["measured"] if b["measured"] else None
            b["avg_loss"]=b["loss_sum"]/b["measured"] if b["measured"] else None; b.pop("loss_sum")
        enabled=buckets["pressure"]["measured"]+buckets["normal"]["measured"]>0
        return {"enabled":enabled,"threshold_seconds":threshold,"buckets":buckets,"by_pattern":by_pattern,
                "message":"시간 압박 구간을 분리해 표시합니다." if enabled else "clock 데이터가 없어 시간 압박 구간은 비활성입니다."}
    rows=list(records)
    buckets={k:{"opportunities":0,"measured":0,"big_losses":0,"loss_sum":0.0} for k in("pressure","normal","unknown")}
    by_pattern=defaultdict(lambda:{"pressure_measured":0,"pressure_big":0})
    for rec in rows:
        clock=rec.get("clock_seconds"); key="unknown" if clock is None else "pressure" if float(clock)<threshold else "normal"
        b=buckets[key]; b["opportunities"]+=1
        if rec.get("loss") is not None:
            loss=float(rec["loss"]); b["measured"]+=1; b["big_losses"]+=int(loss>=BIG_LOSS); b["loss_sum"]+=loss
            if key=="pressure":
                pp=by_pattern[rec.get("pattern") or "tactic"]; pp["pressure_measured"]+=1; pp["pressure_big"]+=int(loss>=BIG_LOSS)
    for b in buckets.values():
        b["error_rate"]=b["big_losses"]/b["measured"] if b["measured"] else None
        b["avg_loss"]=b["loss_sum"]/b["measured"] if b["measured"] else None; b.pop("loss_sum")
    enabled=buckets["pressure"]["measured"]+buckets["normal"]["measured"]>0
    return {"enabled":enabled,"threshold_seconds":threshold,"buckets":buckets,"by_pattern":dict(by_pattern),
            "message":"시간 압박 구간을 분리해 표시합니다." if enabled else "clock 데이터가 없어 시간 압박 구간은 비활성입니다."}

def exploration_topics(limit=5):
    try: rows=db.list_explorations(limit=200)
    except Exception: return []
    counts=Counter(); examples={}
    for row in rows:
        theme=curriculum.classify({"fen":row.get("start_fen") or chess.STARTING_FEN,"best_san":"","reply_san":"","loss":0})
        counts[theme]+=2 if str(row.get("prediction") or "") in("good","bad") else 1; examples.setdefault(theme,row)
    return [{"theme":t,"label":_label(t),"count":c,"fen":examples[t].get("start_fen"),
             "reason":f"탐색에서 {_label(t)} 유형을 궁금해해 다음 세션 주제로 반영"} for t,c in counts.most_common(limit)]

def opening_personalization(source=None,limit=10):
    # #213: 오프닝별 집계만 SQL로 받는다 (대표 FEN은 큰 손실 국면 우선).
    where=["dl.label_type='opportunity'","dl.label_key<>'missed_capture'"]; params=[BIG_LOSS]
    if source in("bot","human"): where.append("d.source=?"); params.append(source)
    conn=db.connect()
    try:
        rows=conn.execute(f"""SELECT COALESCE(NULLIF(TRIM(COALESCE(g.opening,'')),''),NULLIF(TRIM(COALESCE(g.eco,'')),''),'오프닝 미상') opening,
            COALESCE(g.eco,'') eco, COUNT(*) opportunities,
            SUM(CASE WHEN COALESCE(d.engine_loss,m.loss) IS NOT NULL THEN 1 ELSE 0 END) measured,
            SUM(CASE WHEN COALESCE(d.engine_loss,m.loss)>=? THEN 1 ELSE 0 END) big_losses,
            COALESCE(SUM(COALESCE(d.engine_loss,m.loss)),0) loss_sum,
            MAX(CASE WHEN COALESCE(d.engine_loss,m.loss)>={BIG_LOSS} THEN d.fen_before END) big_fen,
            MAX(d.fen_before) any_fen
            FROM decision_labels dl JOIN decisions d ON d.id=dl.decision_id
            LEFT JOIN games g ON g.game_id=d.game_id
            LEFT JOIN mistakes m ON m.source_game_id=d.game_id AND m.ply=d.ply AND m.excluded=0
            WHERE {' AND '.join(where)} GROUP BY opening, eco""",params).fetchall()
    finally: conn.close()
    out=[]
    for r in rows:
        g={"opening":r["opening"],"eco":r["eco"] or "","opportunities":int(r["opportunities"] or 0),
           "measured":int(r["measured"] or 0),"big_losses":int(r["big_losses"] or 0),
           "representative_fen":r["big_fen"] or r["any_fen"]}
        loss_sum=float(r["loss_sum"] or 0)
        g["error_rate"]=g["big_losses"]/g["measured"] if g["measured"] else None
        g["avg_loss"]=loss_sum/g["measured"] if g["measured"] else None
        g["sample"]=curriculum.sample_band(g["measured"]); out.append(g)
    out.sort(key=lambda x:(-(x["error_rate"] or -1),-x["opportunities"])); return out[:limit]

def endgame_curriculum(source=None):
    metrics=pattern_period_metrics(source=source,phase="endgame")
    total=sum(p["all"]["opportunities"] for p in metrics["patterns"])
    return {"opportunities":total,"patterns":metrics["patterns"],
      "sample":curriculum.sample_band(sum(p["all"]["measured"] for p in metrics["patterns"])),
      "training":["킹 중앙화","폰 엔드게임 대조","룩 엔드게임 체크 거리"],"checklist":CHECKLISTS["endgame"],
      "message":"엔드게임 약점을 다른 패턴과 섞지 않고 표시합니다." if total else "아직 엔드게임 기회 기록이 없습니다."}

def time_management_prescription(metrics=None):
    metrics=metrics or time_pressure_metrics(); pressure=metrics["buckets"]["pressure"]; normal=metrics["buckets"]["normal"]
    needed=bool(metrics.get("enabled") and pressure["measured"]>=10 and pressure["error_rate"] is not None and (normal["error_rate"] is None or pressure["error_rate"]>=normal["error_rate"]+0.1))
    return {"needed":needed,"prescription":"30초 미만에서는 체크·캡처·위협만 확인하고 안전한 수를 우선하기" if needed else "",
      "checklist":"시간이 적을수록 후보 수를 줄이고 킹 안전부터 확인하기" if needed else "",
      "message":"시간 압박 패턴이 확인되어 시간 관리 훈련을 처방합니다." if needed else "시간 압박 패턴이 확인되지 않아 처방하지 않습니다."}

def strength_training_plan(limit=3,source=None):
    result=curriculum.opportunity_weakness_stats(source=source); plans=[]
    for p in result.get("strong",[])[:limit]:
        theme=curriculum.OPPORTUNITY_TO_THEME.get(p["pattern"],p["pattern"])
        plans.append({"pattern":p["pattern"],"theme":theme,"label":p["label"],"quota":1,
                      "opportunities":p["opportunities"],"reason":f"강점 패턴 {p['label']} 유지 문제 1개 포함"})
    return plans

def maia_findability_experiment(records):
    rows=[r for r in records if r.get("findability") is not None and r.get("loss") is not None]
    if len(rows)<30: return {"n":len(rows),"conclusion":"insufficient","message":"표본 30개 미만이라 Maia 신호가 처방을 개선한다고 말할 수 없습니다."}
    rows.sort(key=lambda r:float(r["findability"])); half=len(rows)//2; low,high=rows[:half],rows[half:]
    rate=lambda xs:sum(float(x["loss"])>=BIG_LOSS for x in xs)/len(xs)
    low_rate,high_rate=rate(low),rate(high); positive=low_rate>=high_rate+0.05
    return {"n":len(rows),"low_findability_error_rate":low_rate,"high_findability_error_rate":high_rate,
      "conclusion":"positive" if positive else "not_positive",
      "message":"찾기 어려운 국면에서 큰 손실이 더 잦아 난이도 보정 후보입니다." if positive else "findability가 실제 오류를 충분히 설명하지 못했습니다."}

def difficulty_adjustment(findability=None, experiment_conclusion=None):
    # Gate (#193): Maia 보정은 #131 실험이 positive일 때만 켠다.
    # findability 값이 있어도 게이트를 통과하지 못하면 비활성 폴백을 유지한다.
    if findability is None:
        return {"enabled":False,"factor":1.0,"label":"모델 기준 찾기 쉬운 정도: 미측정"}
    f=max(0.0,min(1.0,float(findability)))
    if experiment_conclusion != "positive":
        return {"enabled":False,"factor":1.0,
                "label":f"모델 기준 찾기 쉬운 정도: {f:.0%} (실험 게이트 미통과로 보정 비활성)"}
    return {"enabled":True,"factor":round(1.2-0.4*f,3),"label":f"모델 기준 찾기 쉬운 정도: {f:.0%}"}


def personalization_summary(source=None):
    """오늘/성장 화면 표시용 개인화 근거 줄들. 표본이 없으면 없다고 말한다."""
    lines=[]
    openings=[o for o in opening_personalization(source=source,limit=3) if o.get("measured")]
    for o in openings[:1]:
        lines.append(f"오프닝 개인화: {o['opening']} 기회 {o['opportunities']}회 중 큰 손실 {o['big_losses']}회 ({o['sample']})")
    end=endgame_curriculum(source=source)
    if end["opportunities"]:
        lines.append(f"엔드게임: 기회 {end['opportunities']}회 · {end['checklist']}")
    time_rx=time_management_prescription()
    if time_rx["needed"]:
        lines.append(f"시간 관리: {time_rx['prescription']}")
    for plan in strength_training_plan(limit=1,source=source):
        lines.append(f"강점 유지: {plan['reason']} (기회 {plan['opportunities']}회 근거)")
    for topic in exploration_topics(limit=1):
        lines.append(f"탐색 주제: {topic['reason']} ({topic['count']}회)")
    return lines
