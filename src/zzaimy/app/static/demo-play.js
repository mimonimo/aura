// 대화 화면 녹화용 자동 진행(11-30, 공동 편집 시연의 자동 진행과 같은 꼴) — 같은 사이트 스크립트가 남긴 한 번 쓰는 표(localStorage 「aura-chat-play」, 10분)가
// 있을 때만: 요청을 한 글자씩 입력해 보내고, AURA 가 마치면 오른쪽 문서 패널의 작업본을 위에서 아래로 천천히 내려 보여 준 뒤 다음 요청. 사람이 누르지 않아
// 브라우저 자동 조작 표시 없이 화면 녹화만 하면 된다. 주소 인자로는 켜지지 않는다(링크 하나로 그 사람 이름의 요청이 가지 않게).
// 표: {at, steps: [{text, scroll}], i} — 요청을 보낸 뒤 화면이 새로 열려도 이어 가도록 남은 차례를 다시 적어 둔다(다음 화면이 읽고 지움).
(() => {
  const KEY = 'aura-chat-play';
  let arm = null;
  try { arm = JSON.parse(localStorage.getItem(KEY) || 'null'); localStorage.removeItem(KEY); } catch (_) { arm = null; }
  if (!arm || !(Date.now() - (+arm.at || 0) < 600000) || !Array.isArray(arm.steps)) return;
  const input = document.getElementById('chatInput');
  const form = document.getElementById('chatForm');
  if (!input || !form) return;
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  const session = () => (location.pathname.match(/chat\/(\d+)/) || [])[1] || (document.getElementById('chatWorkspace') || {dataset: {}}).dataset.session || '';
  async function busy() {
    const s = session();
    if (!s) return false;
    try { const j = await fetch('/chat/' + s + '/status', {cache: 'no-store'}).then((r) => r.json()); return !!j.waiting; } catch (_) { return true; }
  }
  function panelView() {
    for (const f of document.querySelectorAll('iframe')) {
      try {
        if (!f.contentWindow.auraCtrl) continue;
        for (const g of f.contentWindow.document.querySelectorAll('iframe')) {
          const v = g.contentDocument && g.contentDocument.getElementById('hcwoViewScroll');
          if (v) return v;
        }
      } catch (_) {}
    }
    return null;
  }
  function openPanel() {                          // 이미 열려 있으면 그대로(단추가 여닫기라 두 번 누르면 닫힌다)
    if (panelView()) return;
    // 패널이 열려 있으면(작업본 전 문서 목록·편집기가 뜨는 중) 누르지 않는다 — 열기 단추는 여닫기라 2초마다 눌러 패널이 깜빡였다(11-30 시연2)
    const pane = document.getElementById('chatDocumentPanel');
    if (pane && !pane.hidden) return;
    if (document.querySelector('.chat-doc-open')) return;
    const open = document.getElementById('chatDocumentOpen');
    // 패널이 열려 있으면 단추가 숨는다 — 편집기가 아직 뜨는 중(panelView 없음)에 또 누르면 닫히므로 보일 때만
    if (open && !open.hidden && open.getAttribute('aria-expanded') !== 'true') open.click();
  }
  async function glide(sec) {                       // 작업본을 맨 위에서 아래로 고르게
    let v = null;
    for (let i = 0; i < 40 && !v; i++) { v = panelView(); if (!v) await wait(1000); }
    if (!v) return;
    v.scrollTop = 0; await wait(1200);
    const end = v.scrollHeight - v.clientHeight, t0 = performance.now();
    for (;;) { const k = Math.min(1, (performance.now() - t0) / (sec * 1000)); v.scrollTop = end * k; if (k >= 1) break; await wait(40); }
  }
  async function typeIn(text) {
    input.focus();
    for (const ch of text) {
      input.value += ch;
      input.dispatchEvent(new Event('input', {bubbles: true}));
      await wait(ch === ' ' ? 70 : 35 + Math.random() * 40);
    }
  }
  (async () => {
    await wait(+arm.lead || 2500);
    for (let i = 0; i < 600 && await busy(); i++) { if (arm.i) openPanel(); await wait(2000); }   // 앞 요청이 아직 돌면(화면이 새로 열린 경우) 마칠 때까지 — 그동안도 문서 패널을 열어 AURA 가 쓰는 것을 보인다
    let i = +arm.i || 0;
    if (arm.pendingScroll) { openPanel(); await wait(2000); await glide(arm.pendingScroll); }
    else if (arm.i) openPanel();
    for (; i < arm.steps.length; i++) {
      const st = arm.steps[i] || {};
      if (!st.text) continue;
      // 보낸 뒤 화면이 새로 열리면 그 화면이 나머지를 잇는다 — 열리지 않으면 아래에서 표를 거둬 두 번 돌지 않게
      localStorage.setItem(KEY, JSON.stringify(Object.assign({}, arm, {at: Date.now(), i: i + 1, pendingScroll: +st.scroll || 0, lead: 1500})));
      await typeIn(String(st.text)); await wait(700);
      form.requestSubmit();
      await wait(3000);
      // 쓰는 동안 문서 패널을 열어 둔다 — 작업본이 생기는 대로 열고, 패널(공동 편집)이 AURA 가 쓰는 칸을 저절로 따라간다.
      // 11-30 시연2 지적: 다 끝난 뒤 문서를 훑지 말고 「입력 → 문서가 만들어지는」 흐름이 보여야 한다
      for (let k = 0; k < 900 && await busy(); k++) { if (!panelView()) openPanel(); await wait(2000); }
      localStorage.removeItem(KEY);
      if (!panelView()) openPanel();
      await wait(3000);
      if (+st.scroll) await glide(+st.scroll);
      await wait(1500);
    }
  })();
})();
