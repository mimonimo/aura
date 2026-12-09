/* 로그인이 끝난 화면의 주기 요청 멈추기(12-10).
   로그아웃·세션 만료 뒤 열려 있던 기안기 화면이 1초마다 명령·이벤트·공동 편집 상태를 물어 10분에 1천 번 넘게 로그인 화면으로
   넘겨졌다. 서버는 화면이 아닌 요청에 401(login-required)을 돌려주고, 이 스크립트는 그 답을 한 번 받으면 같은 사이트 GET 요청을
   보내지 않고(바로 실패로) 로그인 안내 한 줄을 띄운다. 쓰기(POST)는 막지 않는다 — 서버가 401 로 거절한다. */
(function () {
  if (window.AuraSession) return;
  var raw = window.fetch && window.fetch.bind(window);
  if (!raw) return;
  var out = false;
  function sameOrigin(u) {
    try { return new URL(u, location.href).origin === location.origin; } catch (e) { return false; }
  }
  function notice() {
    if (document.getElementById('aura-session-out')) return;
    var b = document.createElement('div');
    b.id = 'aura-session-out';
    b.setAttribute('role', 'alert');
    b.style.cssText = 'position:fixed;left:50%;top:12px;transform:translateX(-50%);z-index:2147483000;background:#1f2937;color:#fff;' +
      'padding:8px 14px;border-radius:8px;font-size:14px;box-shadow:0 4px 16px rgba(0,0,0,.25)';
    var a = document.createElement('a');
    a.href = '/login'; a.textContent = '다시 로그인'; a.style.cssText = 'color:#93c5fd;margin-left:10px';
    b.appendChild(document.createTextNode('로그인이 끝났습니다'));
    b.appendChild(a);
    (document.body || document.documentElement).appendChild(b);
  }
  function markOut() {
    if (out) return;
    out = true;
    window.AURA_LOGGED_OUT = true;
    if (document.body) notice(); else document.addEventListener('DOMContentLoaded', notice);
  }
  window.fetch = function (input, init) {
    var url = typeof input === 'string' ? input : (input && input.url) || '';
    var method = ((init && init.method) || (input && input.method) || 'GET').toUpperCase();
    var mine = sameOrigin(url);
    if (out && mine && method === 'GET') return Promise.reject(new Error('logged-out'));
    return raw(input, init).then(function (r) {
      if (mine && r.status === 401) {
        var ct = r.headers.get('content-type') || '';
        if (ct.indexOf('json') >= 0) {
          r.clone().json().then(function (j) { if (j && j.detail === 'login-required') markOut(); }).catch(function () {});
        }
      }
      return r;
    });
  };
  window.AuraSession = {loggedOut: function () { return out; }, markOut: markOut};
})();
