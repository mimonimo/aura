/* 한글 편집기 파일 미리 받기 — 교직원 화면이 쉴 때 편집기 wasm·스크립트를 받아 브라우저 캐시에 둔다.
   처음 한글 문서를 열 때 수십 MB 를 기다리지 않게(11-10 실측: 차가운 캐시로 처음 열기 12~90초, 따뜻하면 3초).
   판(version)마다 한 번만, 하나씩 차례로(다른 일을 막지 않게), 편집기 화면 안에서는 하지 않는다. */
(function () {
  if (window.top !== window.self) return;
  if (/^\/webhwpctrl\//.test(location.pathname)) return;
  var KEY = 'aura-editor-prefetch';
  function idle(fn) { (window.requestIdleCallback || function (f) { return setTimeout(f, 1500); })(fn, {timeout: 8000}); }
  function done(v) { try { localStorage.setItem(KEY, v); localStorage.removeItem(KEY + ':at'); } catch (e) {} }
  function seen() { try { return localStorage.getItem(KEY) || ''; } catch (e) { return ''; } }
  // 받은 자리 — 목록을 다 받기 전에 다른 화면으로 옮기면 다음 화면이 처음부터 다시 받았다(12-10: 자체 서명 인증서라 HTTP 캐시가 안 들어
  // 화면마다 수식 편집기 데이터 12초·글꼴 여러 개를 다시 받으며 연결을 붙잡음). 판·자리를 남겨 이어 받는다
  function at(v) { try { var x = (localStorage.getItem(KEY + ':at') || '').split('|'); return x[0] === v ? (+x[1] || 0) : 0; } catch (e) { return 0; } }
  function mark(v, i) { try { localStorage.setItem(KEY + ':at', v + '|' + i); } catch (e) {} }
  function run() {
    fetch('/webhwp-prefetch', {credentials: 'same-origin'}).then(function (r) { return r.ok ? r.json() : null; }).then(function (j) {
      if (!j || !j.version || !j.urls || !j.urls.length || seen() === j.version) return;
      var i = at(j.version);
      (function next() {
        if (i >= j.urls.length) { done(j.version); return; }
        mark(j.version, i);
        var u = j.urls[i++];
        // 엔진 wasm·글꼴 묶음은 브라우저 저장소에(editor-cache.js — 인증서 때문에 HTTP 캐시가 안 듣는 때도 남는다), 나머지는 HTTP 캐시에
        var C = window.auraEditorCache, k = C && C.ok && C.keyOf(u);
        (k ? C.warm(k) : fetch(u, {credentials: 'same-origin', priority: 'low'}).then(function (r) { return r.arrayBuffer(); }))
          .catch(function () {}).then(function () { mark(j.version, i); idle(next); });
      })();
    }).catch(function () {});
  }
  if (document.readyState === 'complete') idle(run); else window.addEventListener('load', function () { idle(run); });
})();
