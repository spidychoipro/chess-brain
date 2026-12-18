import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import chess
from core import backup,coach,db
class CoachWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent); self.root=Path(self.temp.name)
        self.patcher=patch('core.utils.project_root',return_value=self.root); self.patcher.start(); db.init_db()
    def tearDown(self): self.patcher.stop(); self.temp.cleanup()
    def add_mistake(self,i=0):
        return db.add_mistake(fen=chess.STARTING_FEN,context_sans='',my_san='a3',best_san='e4',eval_before=1,eval_after=-1,loss=2,source_game_id=f'g{i}',source='human',ply=i+1,theme='hanging')
    def test_today_session(self):
        for i in range(3): self.add_mistake(i)
        s=coach.compose_today_session(limit=10,minutes=12,source='human')
        self.assertGreaterEqual(s['count'],1); self.assertLessEqual(s['count'],10); self.assertTrue(s['reasons'])
    def test_generated_validates_target_and_pattern(self):
        # 정답이 불법이 되는 변형/대조는 출제하지 않고 fallback
        item={'fen':'4k3/8/8/3q4/8/4P3/8/3RK3 w - - 0 1','best_san':'Rxd5','theme':'missed_capture'}
        for g in coach.generated_problems(item):
            if g['generated_kind'] in ('variant','contrast'):
                chess.Board(g['fen']).parse_san('Rxd5')  # 합법이어야 함
            self.assertIn(g['generated_kind'],('variant','contrast','fallback'))
        # 오늘 세션에 검증된 생성 문제가 연습으로 섞이고 개인화 요약이 나온다
        for i in range(3): self.add_mistake(i)
        s=coach.compose_today_session(limit=10,minutes=12,source='human')
        self.assertTrue(all(i.get('item_type') in ('mistake','problem') for i in s['items']))
        self.assertEqual(coach.SECONDS_PER_PROBLEM,72)
        self.assertIsInstance(coach.personalization_summary(),list)
    def test_feedback(self):
        fb=coach.session_feedback([{'theme':'hanging','grade':'revealed','revealed':True}])
        self.assertIn('공짜',fb['checklist'][0])
    def test_generated_legal(self):
        for g in coach.generated_problems({'fen':'4k3/8/8/3q4/8/4P3/8/3RK3 w - - 0 1'}):
            self.assertTrue(chess.Board(g['fen']).is_valid(),g)
    def test_growth(self):
        now=1800000000; span=4*7*86400
        records=[{'pattern':'fork','loss':3,'created_at':now-1}]*12+[{'pattern':'fork','loss':0,'created_at':now-span-1}]*12
        m=coach.pattern_period_metrics(records,now=now)
        self.assertEqual(m['patterns'][0]['recent']['big_losses'],12)
        self.assertEqual(coach.growth_trends(m)['cards'][0]['direction'],'늘어나는 중')
        self.assertEqual(coach.growth_trends(coach.pattern_period_metrics(records[:2],now=now))['cards'][0]['direction'],'판단 보류')
    def test_time_pressure(self):
        records=[{'pattern':'fork','loss':3,'clock_seconds':10}]*12+[{'pattern':'fork','loss':0,'clock_seconds':120}]*12
        m=coach.time_pressure_metrics(records); self.assertTrue(m['enabled'])
        self.assertTrue(coach.time_management_prescription(m)['needed'])
        self.assertFalse(coach.time_pressure_metrics([{'pattern':'fork','loss':1}])['enabled'])
    def test_personalization(self):
        db.upsert_game('g1','human',headers={'Opening':'Ruy Lopez','ECO':'C60'})
        db.replace_decisions('g1',[{'ply':1,'side':'w','move_san':'e4','fen_before':chess.STARTING_FEN,'source':'human','clock_seconds':20,'phase':'endgame'}])
        conn=db.connect(); did=conn.execute('SELECT id FROM decisions').fetchone()['id']
        conn.execute('UPDATE decisions SET engine_loss=3 WHERE id=?',(did,)); conn.commit(); conn.close()
        db.add_decision_label(did,'opportunity','fork',0.9,'test')
        db.save_exploration(start_fen=chess.STARTING_FEN,prediction='good',result_summary='test')
        self.assertEqual(coach.opening_personalization()[0]['opening'],'Ruy Lopez')
        self.assertEqual(coach.endgame_curriculum()['opportunities'],1); self.assertTrue(coach.exploration_topics())
    def test_maia_guard(self):
        self.assertEqual(coach.maia_findability_experiment([])['conclusion'],'insufficient')
        rows=[{'findability':0.1,'loss':3}]*20+[{'findability':0.9,'loss':0}]*20
        self.assertEqual(coach.maia_findability_experiment(rows)['conclusion'],'positive')
        self.assertFalse(coach.difficulty_adjustment(None)['enabled'])
        # 게이트 미통과면 findability가 있어도 보정 비활성 (#193)
        self.assertFalse(coach.difficulty_adjustment(0.2)['enabled'])
        self.assertEqual(coach.difficulty_adjustment(0.2)['factor'],1.0)
        self.assertFalse(coach.difficulty_adjustment(0.2,'insufficient')['enabled'])
        self.assertTrue(coach.difficulty_adjustment(0.2,'positive')['enabled'])
    def test_backup_redacts_and_restores(self):
        (self.root/'config').mkdir(exist_ok=True); (self.root/'data').mkdir(exist_ok=True)
        (self.root/'config'/'config.json').write_text(json.dumps({'google_drive':{'api_key':'secret-value'}}),encoding='utf-8')
        backup.reset_for_tests(); backup.rotate(); backed=list(backup.backup_dir().glob('config-*.json'))[0]
        self.assertNotIn('secret-value',backed.read_text(encoding='utf-8')); self.assertTrue(backup.restore_backup(backed).exists())
    def test_stockfish_pinned(self):
        text=(Path(__file__).resolve().parents[1]/'fetch-stockfish.ps1').read_text(encoding='utf-8')
        self.assertIn('sf_19',text); self.assertIn('pinnedSha256',text); self.assertNotIn('releases/latest',text)
    def test_ci_exists(self):
        text=(Path(__file__).resolve().parents[1]/'docs/ci-tests-workflow.yml').read_text(encoding='utf-8')
        self.assertIn('unittest discover',text); self.assertIn('pull_request',text)
if __name__=='__main__': unittest.main()
