"""한국어 Chess.com 화면 인식 + 세션 복원 끄기 회귀 테스트.

2026-12-20 Windows 실기기: 로그인된 한국어 Game History에서
모두 탭(id=tab-all)이 선택돼 있고 "모든 게임 (450)"이 떠 있는데도
앱이 영어 라벨만 찾아 all_tab_selected=false, checkbox_count=0,
total_count=22(오독)로 실패했다. 실제 DOM 구조를 스텁으로 재현한다.
"""
import json
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from core import history_download as hd

ROOT = Path(__file__).resolve().parent.parent

DOM_STUB = r"""
class El {
  constructor(tag, opts = {}) {
    this.tagName = tag.toUpperCase();
    this.id = opts.id || '';
    this.className = opts.className || '';
    this.innerText = opts.text || '';
    this.textContent = opts.text || '';
    this.disabled = !!opts.disabled;
    this.checked = !!opts.checked;
    this.attrs = opts.attrs || {};
    this.children = [];
    this.parent = null;
    this.onClick = opts.onClick || null;
    this.href = opts.href || '';
    this.value = opts.value || '';
  }
  getAttribute(name) {
    if (name === 'aria-label') return this.attrs['aria-label'] || null;
    return this.attrs[name] ?? null;
  }
  getBoundingClientRect() { return {width: 100, height: 20, top: 300}; }
  closest() { return null; }
  contains(other) { return this.children.includes(other); }
  click() { if (this.onClick) this.onClick(); }
  scrollIntoView() {}
}
const downloadBtn = new El('button', {
  attrs: {'aria-label': '다운로드'}, disabled: true});
const selectAllBtn = new El('button', {
  attrs: {'aria-label': '모두 선택'},
  onClick: () => { downloadBtn.disabled = false; }});
const elements = [
  new El('button', {id: 'tab-all', text: '모두',
    attrs: {'aria-selected': 'true'}}),
  new El('button', {id: 'tab-live', text: '실시간',
    attrs: {'aria-selected': 'false'}}),
  new El('button', {id: 'tab-daily', text: '일일',
    attrs: {'aria-selected': 'false'}}),
  new El('button', {id: 'tab-vsbot', text: '봇',
    attrs: {'aria-selected': 'false'}}),
  new El('button', {id: 'tab-coach', text: '코치',
    attrs: {'aria-selected': 'false'}}),
  new El('button', {text: '모든 게임 (450)'}),
  new El('button', {attrs: {'aria-label': '분석'}}),
  downloadBtn,
  selectAllBtn,
  new El('button', {attrs: {'aria-label': '즐겨찾기에 추가'}}),
  new El('button', {attrs: {'aria-label': '다음 페이지'}}),
  new El('button', {attrs: {'aria-label': '마지막 페이지'}}),
  new El('input', {id: 'sidebar-toggle'}),
];
global.document = {
  body: {innerText: '모두 즐겨찾기 실시간 일일 봇 코치 모든 게임 (450) ' +
    'Date: Latest First 2026년 12월 18일 22수'},
  querySelectorAll(sel) {
    if (sel.includes('input[type="checkbox"]')) {
      return elements.filter(e => e.id === 'sidebar-toggle');
    }
    if (sel.includes('button')) {
      return elements.filter(e => e.tagName === 'BUTTON');
    }
    return [];
  },
  querySelector() { return null; },
  getElementById(id) { return elements.find(e => e.id === id) || null; },
};
global.location = {href: 'https://www.chess.com/member/spidychoi/games',
  pathname: '/member/spidychoi/games'};
global.getComputedStyle = () => ({visibility: 'visible', display: 'block'});
"""


@unittest.skipUnless(shutil.which('node'), 'node 없음')
class KoreanDomTests(unittest.TestCase):
    def run_js(self, expr):
        script = DOM_STUB + f"\nconsole.log(JSON.stringify({expr}));"
        out = subprocess.run(
            ['node', '-e', script], capture_output=True, text=True,
            timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout.strip().splitlines()[-1])

    def test_snapshot_korean_page(self):
        snap = self.run_js(hd._JS_SNAPSHOT)
        self.assertFalse(snap['login_required'])
        self.assertTrue(snap['all_tab_selected'])
        self.assertEqual(snap['total_count'], 450)
        self.assertIsNone(snap['total_pages'])
        self.assertEqual(snap['checkbox_count'], 0)
        self.assertTrue(snap['select_all_available'])
        self.assertTrue(snap['selection_available'])
        # 선택 전 다운로드 버튼은 비활성이다.
        self.assertFalse(snap['download_available'])
        self.assertTrue(snap['next_available'])
        self.assertFalse(snap['live_tab_selected'])
        self.assertFalse(snap['daily_tab_selected'])
        self.assertFalse(snap['bot_tab_selected'])
        self.assertFalse(snap['coach_tab_selected'])

    def test_select_all_korean_enables_download(self):
        result = self.run_js(
            '(() => { const ok = ' + hd._JS_SELECT_ALL + ';' +
            ' return {ok, snap: ' + hd._JS_SNAPSHOT + '}; })()')
        self.assertTrue(result['ok'])
        self.assertTrue(result['snap']['download_available'])


class SessionRestoreTests(unittest.TestCase):
    def test_disable_session_restore_keeps_other_prefs(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp)
            prefs_path = profile / 'Default' / 'Preferences'
            prefs_path.parent.mkdir(parents=True)
            prefs_path.write_text(json.dumps({
                'session': {'restore_on_startup': 1,
                            'startup_urls': ['https://example.com']},
                'other': {'keep': True},
            }), encoding='utf-8')
            hd._disable_session_restore(profile)
            prefs = json.loads(prefs_path.read_text(encoding='utf-8'))
            self.assertEqual(prefs['session']['restore_on_startup'], 5)
            self.assertNotIn('startup_urls', prefs['session'])
            self.assertTrue(prefs['other']['keep'])

    def test_disable_session_restore_creates_prefs(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp)
            hd._disable_session_restore(profile)
            prefs = json.loads(
                (profile / 'Default' / 'Preferences')
                .read_text(encoding='utf-8'))
            self.assertEqual(prefs['session']['restore_on_startup'], 5)

    def test_launch_args_disable_crash_restore(self):
        src = (ROOT / 'core' / 'history_download.py').read_text(
            encoding='utf-8')
        self.assertIn('--disable-session-crashed-bubble', src)
        self.assertIn('_disable_session_restore(profile)', src)


class UserscriptKoreanTests(unittest.TestCase):
    def test_userscript_korean_labels(self):
        src = (ROOT / 'userscript'
               / 'chess-brain-history-download.user.js').read_text(
                   encoding='utf-8')
        self.assertIn("getElementById('tab-all')", src)
        self.assertIn('모두 선택', src)
        self.assertIn('sidebar-toggle', src)
        self.assertNotIn('document.cookie', src)


if __name__ == '__main__':
    unittest.main()
