// ==UserScript==
// @name         chess-brain 전체 다운로드
// @namespace    https://github.com/spidychoipro/chess-brain
// @version      0.1.0
// @description  Chess.com Game History를 페이지 단위로 전체 선택해 다운로드합니다. chess-brain 앱이 다운로드 폴더에서 파일을 가져갑니다.
// @match        https://www.chess.com/member/*/games*
// @grant        none
// @run-at       document-idle
// ==/UserScript==

// 이 스크립트는 chess.com 페이지 안에서만 동작합니다.
// 쿠키를 읽거나 밖으로 보내는 코드가 없습니다. 로그인 상태는
// 평소 브라우저의 것을 그대로 쓰고, 앱은 다운로드된 파일만 받습니다.
(function () {
  'use strict';

  var STATE_KEY = 'chess-brain-history-download-state';

  function text(el) {
    return ((el.getAttribute && (el.getAttribute('aria-label') ||
      el.getAttribute('title'))) || el.innerText || el.textContent ||
      el.value || '').trim().replace(/\s+/g, ' ');
  }
  function visible(el) {
    var r = el.getBoundingClientRect();
    var s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' &&
      s.display !== 'none';
  }
  function buttons() {
    return Array.from(document.querySelectorAll(
      'button, a, [role="button"], [role="tab"], ' +
      'input[type="button"], input[type="submit"]'))
      .filter(function (el) {
        return visible(el) && !el.disabled &&
          el.getAttribute('aria-disabled') !== 'true';
      });
  }
  // 체크박스 후보: 앱 전용 브라우저 경로(PR #252)와 같은 기준.
  // 실제 로그인 페이지 구조는 미검증이라, 못 찾으면 성공으로
  // 처리하지 않고 화면에 메시지를 남긴다.
  function boxes() {
    var candidates = Array.from(document.querySelectorAll(
      'input[type="checkbox"], [role="checkbox"], ' +
      '[class*="checkbox" i], [data-testid*="checkbox" i]'))
      .filter(function (el) { return el.id !== 'sidebar-toggle'; })
      .filter(visible);
    return candidates.filter(function (el) {
      return !candidates.some(function (other) {
        return other !== el && el.contains(other);
      });
    });
  }
  function checked(el) {
    return el.checked === true ||
      el.getAttribute('aria-checked') === 'true' ||
      el.getAttribute('data-checked') === 'true' ||
      /(^|[-_\s])(checked|is-checked)([-_\s]|$)/i
        .test(String(el.className || ''));
  }
  function isSelectAll(el) {
    return /select all|모두 선택|전체 선택/i.test(text(el)) ||
      !!el.closest('thead');
  }
  function rowBoxes() {
    var rows = boxes().filter(function (el) { return !isSelectAll(el); });
    return rows.length ? rows : boxes();
  }
  function downloadButton() {
    return buttons().find(function (el) {
      return /^(download|다운로드)$/i.test(text(el));
    }) || buttons().find(function (el) {
      return /download|다운로드/i.test(text(el));
    });
  }
  function nextButton() {
    return buttons().find(function (el) {
      return /^(next|다음|›|»|>)$/i.test(text(el));
    }) || buttons().find(function (el) {
      return /(next page|다음 페이지)/i.test(text(el));
    });
  }
  function selectAllButton() {
    return buttons().find(function (el) {
      return /^(select all|모두 선택|전체 선택)$/i.test(text(el));
    });
  }
  function allTab() {
    // 실기기 DOM: <button id="tab-all" aria-selected="true">모두</button>
    var byId = document.getElementById('tab-all');
    if (byId && visible(byId)) return byId;
    return buttons().find(function (el) {
      return /^(all|모두|전체|모든 대국)$/i.test(text(el));
    });
  }
  function selected(el) {
    return !!el && (
      el.getAttribute('aria-selected') === 'true' ||
      el.getAttribute('aria-current') === 'true' ||
      el.getAttribute('aria-current') === 'page' ||
      /(^|[-_\s])(active|selected|current)([-_\s]|$)/i
        .test(String(el.className || '')));
  }
  function filterActive() {
    return Array.from(document.querySelectorAll(
      'select, input[type="search"], input[type="date"], ' +
      'input[type="text"]'))
      .filter(function (el) {
        return visible(el) && /filter|search|date|opponent|type|result|time|필터|검색|날짜|상대|종류|결과|시간/i
          .test([el.name, el.id, el.getAttribute('aria-label'),
            el.placeholder].filter(Boolean).join(' '));
      })
      .some(function (el) {
        var value = String(el.value || '').trim().toLowerCase();
        return value &&
          ['all', 'any', 'default', '전체'].indexOf(value) < 0;
      });
  }
  function loginRequired() {
    if (document.querySelector('input[type="password"]') ||
        /\/login(\/|$|\?)/.test(location.pathname)) return true;
    var controls = buttons().filter(function (el) {
      var r = el.getBoundingClientRect();
      return !!el.closest('header, nav, [class*="header" i], ' +
        '[class*="nav" i]') || r.top < 160;
    });
    var kinds = {};
    controls.forEach(function (el) {
      var path = '';
      try {
        path = new URL(el.href || el.getAttribute('href') || '',
          location.href).pathname;
      } catch (e) { path = ''; }
      var t = text(el);
      if (/^\/login(\/|$)/.test(path) || /^(log in|로그인)$/i.test(t)) {
        kinds.login = true;
      }
      if (/^\/(register|signup|sign-up)(\/|$)/.test(path) ||
          /^(sign up|회원가입)$/i.test(t)) {
        kinds.signup = true;
      }
    });
    return !!(kinds.login && kinds.signup);
  }

  function loadState() {
    try {
      return JSON.parse(sessionStorage.getItem(STATE_KEY) || 'null');
    } catch (e) {
      return null;
    }
  }
  function saveState(state) {
    try {
      if (state) {
        sessionStorage.setItem(STATE_KEY, JSON.stringify(state));
      } else {
        sessionStorage.removeItem(STATE_KEY);
      }
    } catch (e) { /* sessionStorage 불가 시 이번 페이지만 진행 */ }
  }

  var panel = document.createElement('div');
  panel.style.cssText = 'position:fixed;right:16px;bottom:16px;' +
    'z-index:99999;background:#262421;color:#fff;padding:12px;' +
    'border-radius:8px;font:14px sans-serif;max-width:320px;' +
    'box-shadow:0 2px 12px rgba(0,0,0,.5)';
  var btn = document.createElement('button');
  btn.textContent = 'chess-brain 전체 다운로드';
  btn.style.cssText = 'background:#81b64c;color:#fff;border:0;' +
    'padding:8px 14px;border-radius:6px;cursor:pointer;font-weight:bold';
  var msg = document.createElement('div');
  msg.style.cssText = 'margin-top:8px;line-height:1.4';
  panel.appendChild(btn);
  panel.appendChild(msg);
  document.body.appendChild(panel);

  function say(s) { msg.textContent = s; }
  function fail(s) {
    saveState(null);
    btn.disabled = false;
    say('중단: ' + s);
  }

  function waitFor(fn, timeoutMs) {
    return new Promise(function (resolve) {
      var started = Date.now();
      (function poll() {
        var value = fn();
        if (value) { resolve(value); return; }
        if (Date.now() - started > timeoutMs) { resolve(null); return; }
        setTimeout(poll, 300);
      })();
    });
  }
  function sleep(ms) {
    return new Promise(function (resolve) { setTimeout(resolve, ms); });
  }

  async function runPage(state) {
    btn.disabled = true;
    if (loginRequired()) {
      fail('로그인된 페이지가 아닙니다. 평소 브라우저에서 Chess.com에 ' +
        '로그인한 뒤 다시 눌러주세요.');
      return;
    }
    var tab = allTab();
    if (tab && !selected(tab)) {
      fail('All(전체) 탭이 선택돼 있지 않습니다. All 탭을 누른 뒤 ' +
        '다시 시작하세요. 일부만 받는 것을 막기 위해 중단합니다.');
      return;
    }
    if (filterActive()) {
      fail('필터가 걸려 있는 것 같습니다. 필터를 해제한 뒤 다시 ' +
        '시작하세요.');
      return;
    }

    // 실기기 구조: 행 체크박스 input이 없고 "모두 선택" 버튼이
    // 전체 선택을 담당한다. 선택 전 다운로드 버튼은 비활성이라
    // 선택 후 활성화가 확인 신호다.
    var ready = await waitFor(function () {
      return (selectAllButton() || rowBoxes().length) ? true : null;
    }, 15000);
    if (!ready) {
      fail('전체 선택 버튼을 찾지 못했습니다. 페이지 구조가 ' +
        '바뀌었을 수 있습니다. chess-brain에 이 화면을 알려주세요.');
      return;
    }

    say(state.page + '페이지 전체 선택 중…');
    var selectAllBtn = selectAllButton();
    if (selectAllBtn) selectAllBtn.click();
    var selectAll = boxes().find(isSelectAll);
    if (selectAll && !checked(selectAll)) selectAll.click();
    await sleep(500);
    rowBoxes().forEach(function (el) {
      if (!checked(el)) el.click();
    });
    await sleep(500);
    var after = rowBoxes();
    if (after.length) {
      var checkedCount = after.filter(checked).length;
      if (checkedCount < after.length) {
        fail(state.page + '페이지에서 ' + after.length + '개 중 ' +
          checkedCount + '개만 선택됐습니다. 일부만 받지 않기 위해 ' +
          '중단합니다.');
        return;
      }
    } else if (!downloadButton()) {
      fail(state.page + '페이지 전체 선택 후에도 다운로드 버튼이 ' +
        '활성화되지 않았습니다. 중단합니다.');
      return;
    }

    var dl = downloadButton();
    if (!dl) {
      fail('Download 버튼을 찾지 못했습니다.');
      return;
    }
    say(state.page + '페이지 다운로드 중…');
    dl.click();
    // 다운로드가 시작될 시간을 주고 다음 페이지로 넘어간다.
    await sleep(2500);

    var next = nextButton();
    if (!next) {
      saveState(null);
      btn.disabled = false;
      say('완료: ' + state.page + '페이지까지 다운로드했습니다. ' +
        'chess-brain 앱이 다운로드 폴더에서 가져갑니다.');
      return;
    }
    saveState({ page: state.page + 1, running: true });
    say(state.page + '페이지 완료, 다음 페이지로 이동합니다…');
    // SPA 다음 버튼 이동은 선택 상태가 남아 같은 파일이 다시
    // 다운로드될 수 있어, 페이지 URL로 새로 로드한다.
    location.href = location.pathname + '?page=' + (state.page + 1);
    // SPA라 페이지 이동 없이 목록만 바뀔 수 있다. URL/목록이
    // 바뀌지 않으면 같은 페이지를 다시 받는 셈이라 중단한다.
    var before = location.href;
    await sleep(2000);
    if (location.href === before) {
      var again = loadState();
      if (again && again.running && again.page === state.page + 1) {
        // 목록이 제자리에서 갱신된 경우로 보고 이어서 진행한다.
        runPage(again);
      }
    }
    // URL이 바뀌면 새 페이지에서 스크립트가 다시 실행돼 이어받는다.
  }

  btn.addEventListener('click', function () {
    runPage({ page: 1, running: true });
  });

  // 다음 페이지로 이동해 다시 실행된 경우 이어서 진행한다.
  var resumed = loadState();
  if (resumed && resumed.running) {
    say(resumed.page + '페이지부터 이어서 다운로드합니다…');
    setTimeout(function () { runPage(resumed); }, 1200);
  }
})();
