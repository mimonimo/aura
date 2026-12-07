(() => {
  const root = document.getElementById('projectWorkspace');
  if (!root) return;
  const tabs = [...root.querySelectorAll('[data-project-tab]')];
  const key = 'projectTab:' + location.pathname;
  function activate(id, focus=false) {
    if (!tabs.some(tab => tab.dataset.projectTab === id)) return;
    tabs.forEach(tab => {
      const active = tab.dataset.projectTab === id;
      tab.setAttribute('aria-selected', String(active)); tab.tabIndex = active ? 0 : -1;
      document.getElementById(tab.dataset.projectTab).hidden = !active;
      if (active && focus) tab.focus();
    });
    try { sessionStorage.setItem(key, id); } catch (_) {}
  }
  tabs.forEach((tab,index) => {
    tab.addEventListener('click', () => activate(tab.dataset.projectTab));
    tab.addEventListener('keydown', event => {
      const next = event.key === 'ArrowRight' ? (index+1)%tabs.length : event.key === 'ArrowLeft' ? (index+tabs.length-1)%tabs.length : event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length-1 : -1;
      if (next>=0) { event.preventDefault(); activate(tabs[next].dataset.projectTab, true); }
    });
  });
  // 탭은 「대화·문서」 하나(「진행 현황」은 다른 화면으로 가는 링크)
  try { activate(sessionStorage.getItem(key) || 'projectConversations'); } catch (_) { activate('projectConversations'); }
  function revealLinkedSection() {
    const section = document.getElementById((location.hash || '').slice(1));
    const panel = section?.closest('.project-panel');
    if (panel && root.contains(panel)) {
      activate(panel.id);
      section.scrollIntoView({block:'nearest'});
    }
  }
  window.addEventListener('hashchange', revealLinkedSection);
  revealLinkedSection();
  // 탭을 옮겨도 작성 중인 지침과 질문은 DOM에 그대로 남긴다.
  const fields = [...root.querySelectorAll('textarea, input[name=question]:not([type=hidden]), input[type=file]')];
  const initial = new Map(fields.map(field => [field, field.value]));
  let submittingForm = null;
  root.addEventListener('submit', event => {
    if (event.defaultPrevented) return;
    submittingForm = event.target;
    queueMicrotask(() => { if (event.defaultPrevented) submittingForm = null; });
  });
  window.addEventListener('pageshow', () => { submittingForm = null; });
  // 새 대화 입력 상자 — Enter 보내기·Shift+Enter 줄바꿈(한글 조합 중 Enter 는 글자 확정), 글 길이에 맞춰 늘림, 첨부 이름 표시.
  // 보내는 길은 폼 제출 하나 — 보내는 중에는 단추·Enter 를 잠가 같은 첫 글로 대화가 둘 생기지 않게(12-07, 서버도 같은 글을 한 번만 받는다)
  const ask = document.getElementById('projectAsk');
  if (ask) {
    const area = ask.querySelector('textarea'), send = ask.querySelector('[type=submit]');
    const file = document.getElementById('projectAskFile'), names = document.getElementById('projectAskFiles');
    let sent = false;
    const grow = () => { area.style.height = 'auto'; area.style.height = Math.min(area.scrollHeight + 2, parseFloat(getComputedStyle(area).maxHeight) || 320) + 'px'; };
    const paint = () => { send.disabled = sent || !area.value.trim(); };
    area.addEventListener('input', () => { grow(); paint(); });
    area.addEventListener('keydown', event => {
      if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229) return;
      event.preventDefault();
      if (!sent && area.value.trim()) ask.requestSubmit ? ask.requestSubmit() : ask.submit();
    });
    ask.addEventListener('submit', event => {
      if (sent || !area.value.trim()) { event.preventDefault(); return; }
      sent = true;
      queueMicrotask(() => { if (event.defaultPrevented) sent = false; paint(); });
    });
    window.addEventListener('pageshow', () => { sent = false; paint(); });
    document.getElementById('projectAskAttach').addEventListener('click', () => file.click());
    file.addEventListener('change', () => {
      names.replaceChildren(...[...file.files].map(f => { const s_ = document.createElement('span'); s_.textContent = f.name; return s_; }));
      names.hidden = !file.files.length;
    });
    grow(); paint();
  }
  window.addEventListener('beforeunload', event => {
    if (fields.some(field => field.isConnected && !field.disabled && field.form !== submittingForm &&
      (field.type === 'file' ? field.files.length > 0 : field.value !== initial.get(field)))) {
      event.preventDefault(); event.returnValue = '';
    }
  });
})();
