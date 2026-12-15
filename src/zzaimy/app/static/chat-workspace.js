(() => {
  const root = document.getElementById('chatWorkspace');
  if (!root) return;
  const form = document.getElementById('chatForm');
  const input = document.getElementById('chatInput');
  const file = document.getElementById('chatFile');
  const send = document.getElementById('sendBtn');
  const status = document.getElementById('chatSendState');
  const hint = document.getElementById('dockHint');
  const scroller = document.getElementById('chatScroll');
  const latest = document.getElementById('chatLatest');
  const editNote = document.getElementById('chatEditNote');
  const topbar = document.querySelector('.topbar');
  if (topbar) new ResizeObserver(() => {
    document.documentElement.style.setProperty('--workspace-topbar-height', topbar.offsetHeight + 'px');
  }).observe(topbar);
  let waiting = root.dataset.waiting === 'true';
  let sending = false;
  let timer;
  let previousInput = null;
  let mustAttach = false;
  let editor = null;
  try {
    const transfer = JSON.parse(sessionStorage.getItem('agentDraftTransfer') || 'null');
    sessionStorage.removeItem('agentDraftTransfer');
    if (transfer && String(transfer.session) === root.dataset.session) {
      input.value = (transfer.quote ? '「' + transfer.quote + '」\n' : '') + transfer.text;
      resize();
    }
  } catch (_) {}
  function resize() {
    input.style.height = 'auto';
    input.style.height = Math.min(input.scrollHeight, 190) + 'px';
  }
  function paint() {
    // 답을 쓰는 중에도 보낼 수 있다 — 서버가 대기열에 넣고 지금 답이 끝나면 차례로 처리한다(chat_queue). 첨부는 답이 끝난 뒤
    send.disabled = sending || !input.value.trim();
    const label = sending ? '전송 중' : (waiting ? '다음 요청으로 넣기' : '보내기');
    send.setAttribute('aria-label', label);
    send.title = label;
    send.querySelector('iconify-icon').setAttribute('icon', sending ? 'solar:hourglass-linear' : 'solar:arrow-up-linear');
    form.setAttribute('aria-busy', String(sending));
  }
  // 안내는 입력 상자 아래 상태 글 자리에 몇 초 띄웠다가 원래 글로 돌린다 — 새 줄을 끼워 넣지 않아 배치가 흔들리지 않는다
  const footer = status ? status.closest('.chat-dock-footer') : null;
  let flash = null, flashTimer = 0;
  function notify(text) {
    if (!footer) { hint.textContent = text; hint.hidden = false; return; }
    if (!flash) {
      flash = document.createElement('span');
      flash.className = 'chat-dock-flash'; flash.setAttribute('role', 'alert');
      footer.append(flash);
    }
    flash.textContent = text; flash.title = text; flash.hidden = false;
    footer.classList.add('is-flash');
    clearTimeout(flashTimer);
    flashTimer = setTimeout(() => { flash.hidden = true; footer.classList.remove('is-flash'); }, text.length > 30 ? 6000 : 4000);
  }
  // 대화 칸 고정(chat-scroll.js) — 보낸 뒤·답이 온 뒤 늦게 늘어나는 높이에도 최신 글에 남고, 사용자가 스크롤하면 놓는다
  const pin = window.ChatScroll ? window.ChatScroll.createPin(scroller) : {
    toBottom() { scroller.scrollTop = scroller.scrollHeight; }, toLatest() { scroller.scrollTop = scroller.scrollHeight; },
    release() {}, active() { return false; }, nearBottom() { return scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 100; },
  };
  if (window.ChatScroll) window.ChatScroll.releaseOnUserScroll(scroller, pin);
  // 따라 내려가기 — 위로 올려 읽기 시작하면 멈추고, 스스로 맨 아래까지 내려오면 다시 따라간다.
  // 「맨 아래에서 80px 안」으로만 재면 조금 올린 사람도 0.7초마다 다시 끌려 내려갔다(11-28)
  let follow = true, lastTop = scroller.scrollTop;
  scroller.addEventListener('wheel', e => { if (e.deltaY < 0) follow = false; }, {passive:true});
  scroller.addEventListener('keydown', e => { if (e.key === 'ArrowUp' || e.key === 'PageUp' || e.key === 'Home') follow = false; });
  scroller.addEventListener('scroll', () => {
    const top = scroller.scrollTop;
    if (top < lastTop - 2 && !pin.active()) follow = false;
    else if (top > lastTop && scroller.scrollHeight - top - scroller.clientHeight < 24) follow = true;
    lastTop = top;
  }, {passive:true});
  function bottom() { follow = true; pin.toBottom(); latest.hidden = true; }
  function nearBottom() { return pin.nearBottom(); }
  function newestAnswer() {
    const answers = scroller.querySelectorAll('.turn.assistant:not(.chat-progress)');
    return answers[answers.length - 1] || null;
  }
  // 쓰는 중인 답 — 최종 답(서버 md_view)과 같은 꼴로 그린다: 문단은 <p>, 글머리 항목은 <ul><li>, 제목·표·코드 블록도 같은 모양.
  // 11-30 시연①: 「•」 글자로 흉내 낸 줄을 줄바꿈으로만 나눴는데 답 칸의 white-space:normal 에 줄바꿈이 사라져 목록이 한 문단에 붙고,
  // 닫히지 않은 「**」 가 그대로 보였다가 답이 끝나면 모양이 바뀌었다
  function lightMarkdown(text) {
    const esc = s => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    // 서버 md_view 와 같은 규칙 — 줄 안 코드는 먼저 떼고, 굵게·기울임·<br> 만 되살린다(답이 끝날 때 모양이 바뀌지 않게, 12-15)
    const rich0 = s => {
      let t = esc(s).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>');
      t = t.replace(/(^|[^\w*\/\-.])\*(?=\S)([^*\n]+?)([^\s\/\-])\*(?![\w*])/g, '$1<i>$2$3</i>');
      t = t.replace(/\*\*/g, '');                      // 아직 닫히지 않은 굵게 기호는 감춘다(닫히면 위에서 굵게가 된다)
      return t.replace(/&lt;br\s*\/?&gt;/g, '<br>');
    };
    const rich = s => s.split(/(`[^`\n]+`)/).map(x => (x.length > 1 && x[0] === '`' && x.endsWith('`')) ? '<code>' + esc(x.slice(1, -1)) + '</code>' : rich0(x)).join('');
    const nw = c => c.replace(/[*`_]/g, '').length <= 16 ? ' class="nw"' : '';
    const codeBlock = (lang, body) => '<div class="md-codeblock"><div class="md-codehead"><span>' + esc(lang) + '</span><button type="button" class="md-copy" data-code-copy>복사</button></div><pre><code>' + esc(body.join('\n')) + '</code></pre></div>';
    const ITEM = /^\s*(?:[-•]|\*(?!\*))\s+/, NUM = /^\s*(?:\d{1,2}|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+)[.)]\s+/;
    const lines = text.split('\n'), out = [];
    let i = 0;
    while (i < lines.length) {
      const ln = lines[i];
      if (/^\s*```/.test(ln)) {
        const lang = ln.trim().slice(3).trim().split(' ')[0].slice(0, 20) || '코드', body = [];
        i++;
        while (i < lines.length && !/^\s*```/.test(lines[i])) body.push(lines[i++]);
        i++; out.push(codeBlock(lang, body)); continue;
      }
      if (ln.startsWith('|') && ln.trim().endsWith('|')) {
        const rows = [];
        while (i < lines.length && lines[i].trim().startsWith('|')) {
          const r = lines[i++].trim();
          if (/^[|\-: ]+$/.test(r)) continue;
          rows.push(r.replace(/^\||\|$/g, '').split('|').map(c => c.trim()));
        }
        if (rows.length) out.push('<div class="table-scroll"><table class="extract"><tr>' + rows[0].map(c => '<th' + nw(c) + '>' + rich(c) + '</th>').join('') + '</tr>'
          + rows.slice(1).map(r => '<tr>' + r.map(c => '<td' + nw(c) + '>' + rich(c) + '</td>').join('') + '</tr>').join('') + '</table></div>');
        continue;
      }
      if (/^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/.test(ln)) { out.push('<hr>'); i++; continue; }
      let m;
      if ((m = /^#{4,6}\s+(.*)$/.exec(ln))) out.push('<h5 style="margin:14px 0 6px; font-size:14px;">' + rich(m[1]) + '</h5>');
      else if (ln.startsWith('# ')) out.push('<h3 style="margin:18px 0 8px;">' + rich(ln.slice(2)) + '</h3>');
      else if (ln.startsWith('## ')) out.push('<h4 class="extract-h">' + rich(ln.slice(3)) + '</h4>');
      else if (ln.startsWith('### ')) out.push('<h5 style="margin:12px 0 4px; font-size:13.5px;">' + rich(ln.slice(4)) + '</h5>');
      else if (ITEM.test(ln)) {
        const items = [];
        while (i < lines.length && ITEM.test(lines[i])) {
          const cur = lines[i], depth = Math.floor((cur.length - cur.trimStart().length) / 2), body = [cur.replace(ITEM, '')];
          i++;
          while (i < lines.length && lines[i].trim() && !ITEM.test(lines[i]) && !NUM.test(lines[i]) && !/^[#|]/.test(lines[i])) body.push(lines[i++].trim());
          items.push('<li style="margin-left:' + depth * 16 + 'px;">' + rich(body.join(' ')) + '</li>');
        }
        out.push('<ul style="margin:4px 0 10px; padding-left:20px; font-size:13.5px; line-height:1.7;">' + items.join('') + '</ul>');
        continue;
      }
      else if (ln.trim() && ln.trim().length <= 40 && /:\s*$/.test(ln) && i + 1 < lines.length && (ITEM.test(lines[i + 1]) || NUM.test(lines[i + 1])))
        out.push('<p class="md-label">' + rich(ln.trim()) + '</p>');   // 목록 머리 줄 — 서버 md_view 와 같게
      else if (ln.trim()) out.push('<p style="margin:4px 0; font-size:13.5px; line-height:1.75;">' + rich(ln) + '</p>');
      i++;
    }
    return out.join('\n');
  }
  // 코드 블록 복사 단추
  root.addEventListener('click', async event => {
    const btn = event.target.closest('[data-code-copy]');
    if (!btn) return;
    const code = btn.closest('.md-codeblock')?.querySelector('code');
    if (!code) return;
    try { await navigator.clipboard.writeText(code.textContent); btn.textContent = '복사됨'; setTimeout(() => { btn.textContent = '복사'; }, 1500); }
    catch (_) { btn.textContent = '복사 못 함'; }
  });
  // 답 평가(베타 수집) — 도움됨은 바로, 아쉬움은 까닭·한 줄 의견을 받아 보낸다. 같은 단추를 다시 누르면 평가를 거둔다
  root.addEventListener('click', async event => {
    const btn = event.target.closest('[data-feedback]');
    if (!btn) return;
    const acts = btn.closest('.turn-acts'), mid = btn.dataset.mid, verdict = btn.dataset.feedback;
    const session = root.dataset.session;
    if (!session || !mid) return;
    const send = async (v, reasons = [], note = '') => {
      const body = new FormData(); body.append('verdict', v); reasons.forEach(r => body.append('reasons', r)); body.append('note', note);
      const r = await fetch(`/chat/${session}/messages/${mid}/feedback`, {method:'POST', body});
      if (!r.ok) throw new Error('평가를 저장하지 못했습니다');
      acts.querySelectorAll('[data-feedback]').forEach(b => { const on = b.dataset.feedback === v; b.classList.toggle('on', on); b.setAttribute('aria-pressed', String(on)); });
      acts.parentElement.querySelector('.feedback-form')?.remove();
      status.textContent = v ? '평가를 남겼습니다. 개선에 씁니다.' : '평가를 거뒀습니다.';
    };
    try {
      if (btn.classList.contains('on')) { await send(''); return; }
      if (verdict === 'good') { await send('good'); return; }
      if (acts.parentElement.querySelector('.feedback-form')) return;
      const form = document.getElementById('feedbackFormTpl').content.firstElementChild.cloneNode(true);
      acts.after(form);
      form.querySelector('[data-feedback-cancel]').onclick = () => form.remove();
      form.addEventListener('submit', async e => {
        e.preventDefault();
        await send('bad', [...form.querySelectorAll('[name=reasons]:checked')].map(x => x.value), form.querySelector('[name=note]').value.trim());
      });
      form.querySelector('input[type=checkbox]')?.focus();
    } catch (e) { status.textContent = e.message; }
  });
  let progressFolded = false;
  function showProgress(progress) {
    const panel = document.getElementById('chatProgress');
    if (!panel || !progress || !Array.isArray(progress.steps) || !progress.steps.length) return;
    const steps = progress.steps.filter(step => typeof step === 'string');
    if (!steps.length) return;
    panel.querySelector('[data-progress-label]').textContent = steps[steps.length - 1];
    if (Number.isFinite(progress.started_at)) {
      const now0 = Number.isFinite(progress.now) ? progress.now : Date.now() / 1000;
      panel.dataset.startedAt = String(progress.started_at);
      panel.dataset.clockSkew = String(Date.now() / 1000 - now0);          // 서버·브라우저 시계 차이를 빼고 센다
      panel.querySelector('[data-progress-time]').textContent = AuraTime.elapsed(now0 - progress.started_at);
    }
    const list = panel.querySelector('ol');
    // 작업 내역은 끝난 단계만(걸린 초와 함께) — 지금 단계와 경과 초는 머리 줄에 이미 있어 같은 글이 두 번 보이던 것(12-07)
    const at = Array.isArray(progress.at) && progress.at.length === progress.steps.length ? progress.at : null;
    const done = steps.slice(0, -1);
    const items = done.map((text, index) => {
      const item = document.createElement('li');
      item.textContent = text;
      if (at && Number.isFinite(at[index]) && Number.isFinite(at[index + 1]) && at[index + 1] - at[index] >= 0.1) {   // 「0.0초」 처럼 뜻 없는 시간은 빼고
        const sec = document.createElement('span');
        sec.className = 'chat-step-sec';
        sec.textContent = ' · ' + AuraTime.elapsed(at[index + 1] - at[index], 1);
        item.append(sec);
      }
      return item;
    });
    // 지금 걸음도 목록 끝에 — 그 걸음의 초가 1초마다 오른다. 끝난 마지막 걸음이 진하게 보여 지금 하는 일로 읽히고
    // 지금 걸음의 초는 어디에도 없던 것(12-14 사용자 「아래 초가 실시간으로 안 뜸」)
    if (done.length) {
      const now = document.createElement('li');
      now.className = 'is-now';
      now.textContent = steps[steps.length - 1];
      const startNow = at && Number.isFinite(at[at.length - 1]) ? at[at.length - 1] : NaN;
      if (Number.isFinite(startNow)) {
        const sec = document.createElement('span');
        sec.className = 'chat-step-sec';
        sec.dataset.stepStart = String(startNow);
        const now0 = Number.isFinite(progress.now) ? progress.now : Date.now() / 1000;
        sec.textContent = ' · ' + AuraTime.elapsed(Math.max(0, now0 - startNow));
        now.append(sec);
      }
      items.push(now);
    }
    list.replaceChildren(...items);
    const toggle = panel.querySelector('[data-progress-toggle]');
    if (toggle) {
      // 작업 중에는 단계 목록을 펼쳐 둔다(사용자가 접으면 그대로) — 머리의 초만 오르고 무엇을 하는지 안 보였다(12-15 사용자)
      toggle.hidden = !done.length;
      list.hidden = !done.length || progressFolded;
      toggle.setAttribute('aria-expanded', String(!list.hidden));
      toggle.textContent = list.hidden ? '작업 내역 ' + steps.length + '단계' : '접기';
    }
    status.textContent = steps[steps.length - 1];
    // 쓰는 중인 단계 추론 — 답이 나오기 전에도 글이 흘러나오게(11-25). 답이 시작되면 접어서 한 줄만
    let cot = panel.querySelector('.chat-live-cot');
    if (typeof progress.reasoning === 'string' && progress.reasoning.trim()) {
      if (!cot) {
        cot = document.createElement('div');
        cot.className = 'chat-live-cot';
        cot.setAttribute('aria-live', 'off');
        cot.innerHTML = '<div class="chat-live-cot-head">생각 과정</div><div class="chat-live-cot-body"></div>';
        panel.querySelector('.chat-progress-head').after(cot);
      }
      const body = cot.querySelector('.chat-live-cot-body');
      body.textContent = progress.reasoning;
      body.scrollTop = body.scrollHeight;
      cot.classList.toggle('is-done', typeof progress.partial === 'string' && !!progress.partial.trim());
    } else if (cot) cot.remove();
    // 쓰는 중인 답 — 다 쓰면 최종 답(가림·출처 처리 후)으로 바뀐다
    // 진행 카드(생각·작업 내역) 안이 아니라 그 아래 보통 답 자리에 — 생각 칸 안에 답이 써지는 것처럼 보였다(11-28)
    let draft = document.getElementById('chatPartial');
    if (typeof progress.partial === 'string' && progress.partial.trim()) {
      if (!draft) {
        draft = document.createElement('div');
        draft.id = 'chatPartial';
        draft.className = 'turn assistant chat-partial-turn';
        draft.innerHTML = '<div class="chat-speaker">AURA</div><div class="msg assistant chat-partial" aria-live="off"></div>';
      }
      if (draft.previousElementSibling !== panel) panel.after(draft);
      draft.querySelector('.chat-partial').innerHTML = lightMarkdown(progress.partial);
    } else if (draft) draft.remove();
    // 작성 카드 — 에이전트가 문서에 쓰는 동안 지금 쓰는 절과 이번 요청에서 쓴 절
    const writing = progress.writing && typeof progress.writing === 'object' ? progress.writing : null;
    let card = panel.querySelector('.chat-writing');
    if (writing && (writing.state === 'writing' || (Array.isArray(writing.done) && writing.done.length))) {
      if (!card) {
        card = document.createElement('div');
        card.className = 'chat-writing';
        card.innerHTML = '<span class="aura-cursor-mark" aria-hidden="true"></span><div><b></b><small></small></div>';
        panel.querySelector('.chat-progress-head').after(card);
      }
      const now = writing.state === 'writing';
      card.classList.toggle('is-writing', now);
      // 지금 쓰는 절 이름은 바로 위 진행 줄에 있다 — 카드는 문서 단위로(무엇을 하는지·지금까지 쓴 절)
      card.querySelector('b').textContent = now
        ? 'AURA가 문서를 ' + (writing.act === 'rewrite_section' ? '다시 쓰고' : writing.act === 'edit_document' ? '고치고' : writing.act === 'create_document' ? '만들고' : '쓰고') + ' 있습니다'
        : '다음 작업 준비 중';
      const done = (writing.done || []).filter(x => typeof x === 'string');
      card.querySelector('small').textContent = done.length ? '이번 요청에서 쓴 절 ' + done.length + '개 · ' + done.join(', ') : '';
    } else if (card) card.remove();
    if (follow && !pin.active()) scroller.scrollTop = scroller.scrollHeight;   // 맨 아래를 보던 사람만 따라 내려간다
    // 문서 패널(chat-documents.js)도 같은 진행 단계를 편집기 위에 표시한다
    root.dispatchEvent(new CustomEvent('chat-progress', {detail:{label:steps[steps.length - 1], steps, writing}}));
  }
  // 기다리는 동안 경과 초를 1초마다 — 서버에 다시 묻는 간격(2~4초)마다 뛰어 「끊겨 보이는」 것을 막는다
  setInterval(() => {
    const panel = document.getElementById('chatProgress');
    if (!panel || panel.hidden) return;
    const time = panel.querySelector('[data-progress-time]');
    const started = Number(panel.dataset.startedAt), skew = Number(panel.dataset.clockSkew || 0);
    if (time && Number.isFinite(started) && started > 0) time.textContent = AuraTime.elapsed(Date.now() / 1000 - skew - started);
    const cur = panel.querySelector('li.is-now [data-step-start]');
    const s0 = cur ? Number(cur.dataset.stepStart) : NaN;
    if (cur && Number.isFinite(s0)) cur.textContent = ' · ' + AuraTime.elapsed(Math.max(0, Date.now() / 1000 - skew - s0));
  }, 1000);
  // 앞 답이 「필요한 값 입력」을 가리키면 그 카드로 데려간다(카드는 마지막 답 아래, 받지 못한 값이 있는 동안 늘 있다)
  scroller.addEventListener('click', event => {
    if (!event.target.closest('[data-jump-form]')) return;
    const valueForm = document.getElementById('chatValueForm');
    if (!valueForm) return;
    pin.release();
    valueForm.scrollIntoView({block:'center'});
    ([...valueForm.querySelectorAll('textarea:not(:disabled)')].find(t => !t.value) || valueForm.querySelector('textarea:not(:disabled)'))?.focus({preventScroll:true});   // 빈 칸부터
  });
  scroller.addEventListener('click', event => {
    const button = event.target.closest('[data-progress-toggle]');
    if (!button) return;
    const list = document.getElementById('chatProgressSteps');
    list.hidden = !list.hidden; progressFolded = list.hidden;
    button.setAttribute('aria-expanded', String(!list.hidden));
    button.textContent = list.hidden ? '작업 내역 ' + (list.children.length) + '단계' : '접기';
    if (!list.hidden) revealEnd(button.closest('.chat-progress'), true);
  });
  // 펼친 카드의 끝이 대화 칸 아래로 넘치면 끝이 보이게 굴린다 — 카드 머리는 화면 밖으로 밀어내지 않는다
  function revealEnd(el, smooth) {
    if (!el) return;
    const box = scroller.getBoundingClientRect(), r = el.getBoundingClientRect();
    const over = r.bottom - box.bottom + 12;
    if (over <= 0) return;
    const by = Math.min(over, Math.max(0, r.top - box.top - 12));
    if (by > 0) scroller.scrollTo({top: scroller.scrollTop + by, behavior: smooth ? 'smooth' : 'auto'});
  }
  // 필요한 값 입력 — 채운 수·저장 단추 글, 키보드 이동, 「이름: 값」 붙여 넣어 나눠 채우기, 모름·나중에, 자료 값 확인/고치기.
  // 붙여 넣기 나누기는 서버 asks.parse_pairs 와 같은 규칙(물었던 이름만, 「이름: 값」·「이름은 값」, 끝말 「입니다」 떼기)
  const PAIR_SEP = /[;\n]|,\s*(?=[^,]{1,40}?\s*(?:[:：]|은|는|이|가)\s)/;
  const PAIR_TAIL = /\s*(?:입니다|이다|이고|이며|임|예요|에요)\.?$/;
  const escapeRe = text => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  // 서버 asks.parse_pairs 와 같은 규칙 — 여러 줄 값(표 칸·목록): 이름 뒤가 비면 다음 줄들이 값(빈 줄·다음 이름 줄까지),
  // 값이 있는 이름 뒤에는 목록 글머리·표 줄로 시작하는 줄만 잇는다
  const ITEM_LINE = /^\s*(?:[-•·∙*○●□■▪]|\d{1,2}[.)]|[①-⑳]|\|)/;
  function parsePairs(text, names) {
    const out = {};
    if (!text || !names.length) return out;
    const ordered = [...names].sort((a, b) => b.length - a.length);
    const match = piece => {
      for (const name of ordered) {
        const m = piece.match(new RegExp('^\\s*' + escapeRe(name) + '\\s*(?:[:：]|은|는|이|가)\\s*(.*)$'));
        if (m) return [name, m[1].trim()];
      }
      return null;
    };
    const keep = (name, raw) => {
      const value = raw.includes('\n') ? raw.trim() : raw.trim().replace(PAIR_TAIL, '').replace(/^[ .]+|[ .]+$/g, '');
      if (value && !/^(?:[○◯?？]+|\(값\)|\(번호\))$/.test(value)) out[name] = value;
    };
    let block = null, open = false, lines = [];
    const close = () => { if (block !== null && lines.length) keep(block, lines.join('\n')); block = null; lines = []; };
    for (const line of text.split('\n')) {
      if (!line.trim()) { close(); continue; }
      if (block !== null) {
        if (!match(line) && (!lines.length || ITEM_LINE.test(line) || open)) { lines.push(line.trimEnd()); continue; }
        close();
      }
      const pieces = line.split(PAIR_SEP).filter(piece => piece && piece.trim());
      pieces.forEach((piece, index) => {
        const got = match(piece);
        if (!got) return;
        const [name, raw] = got;
        if (index === pieces.length - 1) { block = name; open = !raw; lines = raw ? [raw] : []; if (raw) keep(name, raw); }
        else keep(name, raw);
      });
    }
    close();
    return out;
  }
  window.ChatValueForm = {parsePairs};
  // 값 갈래별 입력 칸(연도·날짜·기간·금액·숫자) — 보낼 값은 늘 숨은 글칸(textarea)에 모은다(저장·세기·붙여 넣기는 그 글칸 하나로)
  const LEAVE = '확인 필요';
  const typedOf = row => [...row.querySelectorAll('[data-typed]')];
  const toKoDate = v => { const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(v || ''); return m ? m[1] + '. ' + Number(m[2]) + '. ' + Number(m[3]) + '.' : ''; };
  const fromKoDate = t => { const m = /(\d{4})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})/.exec(t || ''); return m ? m[1] + '-' + m[2].padStart(2, '0') + '-' + m[3].padStart(2, '0') : ''; };
  const commas = digits => digits.replace(/^0+(?=\d)/, '').replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  function typedValue(row) {
    const get = kind => row.querySelector('[data-typed="' + kind + '"]');
    const type = row.querySelector('.chat-form-input')?.dataset.type;
    if (type === 'year') return get('year').value ? get('year').value + '년' : '';
    if (type === 'date') return toKoDate(get('date').value);
    if (type === 'period') {
      const a = toKoDate(get('period-from').value), b = toKoDate(get('period-to').value);
      return a || b ? (a || '') + ' ~ ' + (b || '') : '';
    }
    if (type === 'amount') { const el = get('amount'), d = el.value.replace(/[^\d]/g, ''); return d ? commas(d) + (el.dataset.unit || '원') : ''; }
    if (type === 'number') return get('number').value.trim();
    return null;
  }
  function fillTyped(row) {                                                                  // 미리 채운 값(자료 제안)을 고르기 칸에도
    const area = rowArea(row), v = (area?.value || '').trim(), type = row.querySelector('.chat-form-input')?.dataset.type;
    const get = kind => row.querySelector('[data-typed="' + kind + '"]');
    if (type === 'year') {
      const box = get('year'), now = new Date().getFullYear(), have = (/(\d{4})/.exec(v) || [])[1];
      if (box.options.length <= 1) for (let y = now + 6; y >= now - 10; y--) box.add(new Option(y + '년', String(y)));
      if (have && !box.querySelector('option[value="' + have + '"]')) box.add(new Option(have + '년', have));
      if (have) box.value = have;
    } else if (type === 'date') get('date').value = fromKoDate(v);
    else if (type === 'period') {
      const [a, b] = v.split(/~|부터|-(?=\s*\d{4})/);
      get('period-from').value = fromKoDate(a); get('period-to').value = fromKoDate(b);
    } else if (type === 'amount') { const d = v.replace(/[^\d]/g, ''); get('amount').value = d ? commas(d) : ''; }
    else if (type === 'number') get('number').value = v;
    if (v === LEAVE) markLeave(row, true);
  }
  function markLeave(row, on) {                                                              // 모름 — 「확인 필요」 로 두고 이어 쓴다
    const btn = row.querySelector('[data-leave]'), area = rowArea(row);
    if (!btn || !area) return;
    if (on) markLater(row, false);
    btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    row.classList.toggle('is-left', on);
    typedOf(row).forEach(el => { el.disabled = on; });
    area.readOnly = on;
    if (on) { if (area.value.trim() !== LEAVE) { area.dataset.before = area.value; area.value = LEAVE; } }
    else if (area.value.trim() === LEAVE) { area.value = area.dataset.before || ''; }
  }
  function markLater(row, on) {                                                              // 나중에 — 이번에는 넘기고 다음 차례에
    const btn = row.querySelector('[data-later]'), box = row.querySelector('[data-later-input]');
    if (!btn || !box) return;
    if (on && row.classList.contains('is-left')) markLeave(row, false);
    btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    box.disabled = !on;
  }
  // 글꼴이 이 컴퓨터에 있는가 — 대체 글꼴 둘(monospace·serif)과 너비가 모두 같으면 없는 것(document.fonts.check 는 시스템 글꼴을 가리지 못한다)
  const fontCanvas = document.createElement('canvas').getContext('2d');
  function hasFont(name) {
    if (!fontCanvas) return true;
    const text = '가나다라 AURA mmwwii 2026', clean = name.replace(/["\\]/g, '');
    return ['monospace', 'serif'].some(base => {
      fontCanvas.font = '24px ' + base; const a = fontCanvas.measureText(text).width;
      fontCanvas.font = '24px "' + clean + '", ' + base; return fontCanvas.measureText(text).width !== a;
    });
  }
  function initValueForms(scope) {
    (scope || scroller).querySelectorAll('form.chat-suggestion-form .chat-form-field').forEach(row => {
      if (row.dataset.typedReady) return;
      row.dataset.typedReady = '1';
      fillTyped(row);
      const ta = row.querySelector('textarea');
      if (ta) growArea(ta);
    });
    if (window.PeoplePicker) PeoplePicker.mountAll(scope || scroller);
    (scope || scroller).querySelectorAll('[data-font-check]').forEach(note => {              // 이 컴퓨터에 없는 글꼴은 비슷한 글꼴로 보인다고 알린다
      const font = note.dataset.fontCheck;
      if (!font || note.dataset.checked) return;
      note.dataset.checked = '1';
      if (!hasFont(font)) note.textContent += ' · 이 컴퓨터에 없어 비슷한 글꼴로 보임';
    });
  }
  // 값 칸은 글 길이만큼 저절로 늘어난다 — 손잡이를 끌어 늘리던 것(12-05 사용자: 「칸 늘리는 것도 개선」)
  function growArea(ta) { ta.style.height = 'auto'; ta.style.height = Math.min(ta.scrollHeight + 2, 240) + 'px'; ta.style.overflowY = ta.scrollHeight > 238 ? 'auto' : 'hidden'; }
  scroller.addEventListener('input', event => {
    const ta = event.target.closest('form.chat-suggestion-form .chat-form-field textarea');
    if (ta) growArea(ta);
  });
  scroller.addEventListener('input', event => {
    const el = event.target.closest('form.chat-suggestion-form [data-typed]');
    if (!el) return;
    if (el.dataset.typed === 'amount') {                                                     // 치는 대로 천 단위 쉼표
      const d = el.value.replace(/[^\d]/g, ''); el.value = d ? commas(d) : '';
    }
    const row = el.closest('.chat-form-field'), area = rowArea(row), v = typedValue(row);
    if (v !== null && area) { area.value = v; area.dispatchEvent(new Event('input', {bubbles: true})); }
  }, true);
  scroller.addEventListener('change', event => {
    const el = event.target.closest('form.chat-suggestion-form [data-typed]');
    if (!el) return;
    const row = el.closest('.chat-form-field'), area = rowArea(row), v = typedValue(row);
    if (v !== null && area) { area.value = v; paintValueForm(el.form); }
  }, true);
  scroller.addEventListener('pp:pick', event => {                                            // 교직원에서 찾아 고르면 이름을 글칸에
    const box = event.target.closest('form.chat-suggestion-form .chat-form-people');
    if (!box) return;
    const row = box.closest('.chat-form-field'), area = rowArea(row), p = event.detail || {};
    if (!area || !p.name) return;
    area.value = p.name;
    area.dispatchEvent(new Event('input', {bubbles: true}));
  });
  const valueRows = form_ => [...form_.querySelectorAll('.chat-form-field')];
  const rowArea = row => row.querySelector('textarea');
  const isLater = row => { const box = row.querySelector('[data-later-input]'); return Boolean(box && !box.disabled); };
  function valueCounts(form_) {
    let filled = 0, later = 0;
    for (const row of valueRows(form_)) {
      if (isLater(row)) { later++; continue; }
      if (rowArea(row).value.trim()) filled++;
    }
    return {filled, later};
  }
  function paintValueForm(form_) {
    const total = Number(form_.dataset.total) || valueRows(form_).length;
    for (const row of valueRows(form_)) {
      const later = isLater(row), area = rowArea(row);
      area.disabled = later;
      typedOf(row).forEach(el => { el.disabled = later || row.classList.contains('is-left'); });
      row.classList.toggle('is-later', later);
      row.classList.toggle('is-filled', !later && Boolean(area.value.trim()));
      const chip = row.querySelector('[data-chip-value]');
      if (chip) chip.classList.toggle('is-on', !later && area.value.trim() === chip.dataset.chipValue);
    }
    const {filled, later} = valueCounts(form_);
    const empty = valueRows(form_).filter(row => !isLater(row) && !rowArea(row).value.trim());
    const count = form_.querySelector('[data-form-count]');
    if (count) count.textContent = total + '개 중 ' + filled + '개 채움' + (later ? ' · 나중에 ' + later + '개' : '');
    form_.style.setProperty('--vf-done', String(total ? Math.min(1, (filled + later) / total) : 0));
    const find = form_.querySelector('[data-bulk=find]');
    if (find) { find.hidden = !empty.length; find.textContent = '빈 칸 ' + empty.length + '개 자료에서 찾기'; }
    const submit = form_.querySelector('[data-form-submit]');
    if (submit) submit.title = empty.length ? '빈 칸 ' + empty.length + '개는 다음 차례에 다시 묻습니다' : '';
  }
  function paintValueForms() { scroller.querySelectorAll('form.chat-suggestion-form').forEach(paintValueForm); }
  function formStatus(form_, text) {
    const box = form_.querySelector('[data-form-status], [data-choice-status]');
    if (!box) return;
    box.textContent = text;
    clearTimeout(box._clear);
    if (text) box._clear = setTimeout(() => { box.textContent = ''; }, 5000);           // 알림은 잠깐만, 남아 있으면 지금 상태로 오해한다
  }
  scroller.addEventListener('input', event => {
    const form_ = event.target.closest('form.chat-suggestion-form');
    if (form_) { formStatus(form_, ''); paintValueForm(form_); }
  });
  scroller.addEventListener('keydown', event => {
    const typed = event.target.closest('form.chat-suggestion-form input[data-typed]');
    if (typed && event.key === 'Enter' && !event.isComposing) {                             // 고르기 칸의 Enter 는 보내기가 아니라 다음 칸으로
      event.preventDefault();
      const all = [...typed.form.querySelectorAll('[data-typed], textarea:not([hidden])')].filter(item => !item.disabled);
      (all[all.indexOf(typed) + 1] || typed.form.querySelector('[data-form-submit]'))?.focus();
      return;
    }
    const area = event.target.closest('form.chat-suggestion-form textarea');
    if (!area) return;
    const form_ = area.form;
    if (event.key === 'Escape') { event.preventDefault(); area.blur(); return; }      // 값은 그대로, 칸에서만 빠진다
    if (event.key !== 'Enter' || event.shiftKey || event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.isComposing || event.keyCode === 229) return;                                // 한글 조합 중 Enter 는 글자 확정
    event.preventDefault();
    const areas = [...form_.querySelectorAll('textarea')].filter(item => !item.disabled);
    const next = areas[areas.indexOf(area) + 1];
    if (next) { next.focus(); next.setSelectionRange(next.value.length, next.value.length); }
    else form_.requestSubmit();
  });
  scroller.addEventListener('paste', event => {
    const area = event.target.closest('form.chat-suggestion-form textarea');
    if (!area) return;
    const form_ = area.form;
    const text = event.clipboardData?.getData('text') || '';
    const rows = valueRows(form_);
    const pairs = parsePairs(text, rows.map(row => rowArea(row).dataset.field));
    const names = Object.keys(pairs);
    if (!names.length) return;                                                             // 값 하나 — 보통 붙여 넣기
    event.preventDefault();
    for (const row of rows) {
      const target = rowArea(row);
      if (!(target.dataset.field in pairs)) continue;
      markLater(row, false);
      target.value = pairs[target.dataset.field];
    }
    paintValueForm(form_);
    const lines = text.split(PAIR_SEP).filter(line => line.trim()).length;
    formStatus(form_, '붙여 넣은 ' + names.length + '개를 칸에 나눠 채움' + (lines > names.length ? ' · 맞는 칸이 없는 ' + (lines - names.length) + '줄은 넣지 않음' : ''));
  });
  scroller.addEventListener('click', event => {
    const leave = event.target.closest('form.chat-suggestion-form [data-leave]');
    if (leave) { markLeave(leave.closest('.chat-form-field'), leave.getAttribute('aria-pressed') !== 'true'); paintValueForm(leave.form); return; }
    const later = event.target.closest('form.chat-suggestion-form [data-later]');
    if (later) { markLater(later.closest('.chat-form-field'), later.getAttribute('aria-pressed') !== 'true'); paintValueForm(later.form); return; }
    const chip = event.target.closest('form.chat-suggestion-form [data-chip-value]');
    if (chip) {                                                                              // 자료에서 찾은 값 — 누르면 칸에 들어가고, 보내면 확인한 값이 된다
      const row = chip.closest('.chat-form-field'), area = rowArea(row);
      markLeave(row, false); markLater(row, false);
      area.value = chip.dataset.chipValue;
      fillTyped(row);
      const note = row.querySelector('[data-source-state]');
      if (note) note.textContent = note.textContent.replace('확인 전', '보내면 확인');
      paintValueForm(chip.form);
      const areas = [...chip.form.querySelectorAll('textarea')].filter(item => !item.disabled);
      (areas.slice(areas.indexOf(area) + 1).find(item => !item.value.trim()) || chip.form.querySelector('[data-form-submit]'))?.focus();
      return;
    }
    const find = event.target.closest('form.chat-suggestion-form [data-bulk=find]');
    if (find) {                                                                              // 빈 칸 값을 에이전트가 자료에서 찾아 「확인 전」 제안으로
      const names = valueRows(find.form).filter(row => !isLater(row) && !rowArea(row).value.trim()).map(row => rowArea(row).dataset.field);
      if (names.length && input && form) {
        input.value = names.map(name => '「' + name + '」').join(', ') + ' 값을 이 프로젝트 자료에서 찾아 채워 줘';
        input.dispatchEvent(new Event('input', {bubbles: true}));
        form.requestSubmit();
      }
      return;
    }
    const hint = event.target.closest('form.chat-suggestion-form .chat-form-hint');
    if (hint) hint.classList.toggle('is-open');
  });
  // 선택 카드 — 고른 선택지를 표시하고 미리 보기를 띄운다. 보내면 「머리: 2번 이름」 이 다음 요청으로 들어간다
  scroller.addEventListener('change', event => {
    const pick = event.target.closest('form[data-choice-card] input[name^="pick_"]');
    if (!pick) return;
    pick.closest('.cc-q').querySelectorAll('.cc-opt').forEach(opt => opt.classList.toggle('is-on', opt.querySelector('input').checked));
    formStatus(pick.form, '');
  });
  function sentNote(form_, label, items) {                                                    // 보낸 뒤 카드 아래 한 줄 — 무엇을 보냈는지
    const sent = document.createElement('div');
    sent.className = 'chat-form-sent'; sent.setAttribute('role', 'status');
    sent.innerHTML = '<span class="chat-progress-dot" aria-hidden="true"></span><span></span>';
    sent.lastChild.textContent = label;
    if (items.length) {
      const list = document.createElement('ul');
      list.className = 'chat-form-sent-list';
      items.forEach(([head, value]) => {
        const li = document.createElement('li'), name = document.createElement('b');
        name.textContent = head;
        li.append(name, document.createTextNode(' ' + value.slice(0, 80)));
        list.append(li);
      });
      sent.append(list);
    }
    form_.append(sent); form_.classList.add('is-sent');
    return sent;
  }
  async function postCard(form_, payload, label, sent, failText) {
    sending = true; paint();
    try {
      const response = await fetch(form_.action, {method:'POST', body:payload});
      if (!response.ok) throw new Error('send failed');
      installPage(await response.text(), response.url, true);
      const progress = document.querySelector('#chatProgress [data-progress-label]');
      if (progress && label) { progress.textContent = label; status.textContent = label; }
    } catch (_) {
      sent.remove(); form_.classList.remove('is-sent');
      formStatus(form_, failText);
    } finally {
      sending = false; paint();
      if (waiting) { clearTimeout(timer); timer = setTimeout(poll, 600); }
    }
  }
  async function sendChoiceCard(form_) {
    if (sending || waiting) return;
    const items = [...form_.querySelectorAll('.cc-q')].map(q => {
      const head = q.querySelector('.cc-q-head')?.textContent.trim() || '';
      const picked = [...q.querySelectorAll('input[name^="pick_"]:checked')].map(i => i.closest('.cc-opt').querySelector('.cc-opt-label').textContent.trim());
      const other = q.querySelector('input[name^="other_"]')?.value.trim();
      if (other) picked.push(other);
      return [head, picked.join(', ')];
    }).filter(([, v]) => v);
    if (!items.length) { formStatus(form_, '하나를 고르거나 직접 입력해 주세요.'); form_.querySelector('input[name^="pick_"]')?.focus(); return; }
    const sent = sentNote(form_, '고른 것을 반영하는 중', items);
    await postCard(form_, new FormData(form_), '고른 것을 반영하는 중', sent, '보내지 못했습니다. 고른 것은 그대로 있습니다. 잠시 후 다시 보내 주세요.');
  }
  async function sendValueForm(form_) {
    if (sending || waiting) return;
    const {filled} = valueCounts(form_);
    const payload = new FormData(form_);
    for (const [key, value] of [...payload.entries()]) {                                  // 비운 칸은 보내지 않는다
      if (key.startsWith('field_') && !String(value).trim()) payload.delete(key);
    }
    const label = filled ? '받은 값 ' + filled + '개를 넣고 이어서 쓰는 중' : '이 칸들은 다음 차례로. 다음 값을 불러오는 중';
    const items = valueRows(form_).filter(row => !isLater(row) && rowArea(row).value.trim())
      .map(row => [row.querySelector('.chat-form-label')?.textContent.trim() || '', rowArea(row).value.trim()]);
    const sent = sentNote(form_, label, items);
    await postCard(form_, payload, filled ? label : '', sent, '보내지 못했습니다. 적은 값은 그대로 있습니다. 잠시 후 다시 보내 주세요.');
  }
  function installPage(html, url, forceScroll = false) {
    const parsed = new DOMParser().parseFromString(html, 'text/html');
    const next = parsed.getElementById('chatWorkspace');
    const nextScroll = parsed.getElementById('chatScroll');
    const target = new URL(url, location.href);
    if (!next || !nextScroll || target.origin !== location.origin || !/^\/chat\/\d+$/.test(target.pathname)) {
      throw new Error('invalid chat response');
    }
    const shouldScroll = forceScroll || pin.active() || (follow && nearBottom());
    const position = scroller.scrollTop;
    scroller.innerHTML = nextScroll.innerHTML;
    const heading = next.querySelector('.chat-heading');
    if (heading) root.querySelector('.chat-heading').replaceChildren(...heading.childNodes);
    const sessions = parsed.getElementById('chatSessionList');
    if (sessions) document.getElementById('chatSessionList').replaceChildren(...sessions.childNodes);
    const sources = parsed.getElementById('chatSources');
    if (sources) document.getElementById('chatSources').innerHTML = sources.innerHTML;
    root.dataset.session = next.dataset.session;
    root.dataset.last = next.dataset.last || '0';
    waiting = next.dataset.waiting === 'true';
    if (!waiting) renderQueue(0, []);                        // 답이 다 끝났으면 대기열도 비었다(남았으면 이어 돈다)
    root.dataset.waiting = String(waiting);
    root.dispatchEvent(new CustomEvent('chat-session-updated', {detail:{session:next.dataset.session, waiting}}));
    let sessionField = form.querySelector('[name="session_id"]');
    if (!sessionField) {
      sessionField = document.createElement('input');
      sessionField.type = 'hidden'; sessionField.name = 'session_id'; form.appendChild(sessionField);
    }
    sessionField.value = next.dataset.session;
    history.replaceState(null, '', target.pathname);
    try {
      const criteria = [...form.querySelectorAll('[name="criteria"]')].map(item => Number(item.value));
      sessionStorage.setItem('chatCriteria:' + next.dataset.session, JSON.stringify(criteria));
      sessionStorage.removeItem('chatCriteria:new');
    } catch (_) {}
    // 보낸 직후는 맨 아래(진행 줄), 답이 막 온 때는 새 답으로 — 긴 답이면 답의 머리에 맞춘다
    if (forceScroll || (shouldScroll && waiting)) bottom();
    else if (shouldScroll) { pin.toLatest(newestAnswer()); latest.hidden = true; }
    else { scroller.scrollTop = position; latest.hidden = false; }
    status.textContent = waiting ? '요청 처리 중' : '';
    paint();
    initValueForms(); paintValueForms();
    clearTimeout(timer);
    if (waiting) timer = setTimeout(poll, 600);
  }
  // 대기 중인 요청 카드 — 요청마다 첫 줄·함께 고른 자료 수와 「즉시 보내기」「고치기」「지우기」, 2건 이상이면 「모두 취소」
  const queueBox = document.getElementById('chatQueue');
  const queueAct = (act, icon, text) => {
    const b = document.createElement('button');
    b.type = 'button'; b.dataset.queueAct = act; b.title = text;
    b.innerHTML = '<iconify-icon icon="' + icon + '" aria-hidden="true"></iconify-icon><span></span>';
    b.querySelector('span').textContent = text;
    return b;
  };
  function renderQueue(n, next) {
    if (!queueBox) return;
    const rows = Array.isArray(next) ? next : [];
    queueBox.hidden = !n;
    document.getElementById('chatQueueCount').textContent = '대기 ' + n + '건';
    document.getElementById('chatQueueClear').hidden = n < 2;
    const list = document.getElementById('chatQueueList');
    list.replaceChildren(...rows.map((x, k) => {
      const li = document.createElement('li');
      li.className = 'chat-queue-card'; li.dataset.queueId = x.id; li.dataset.queueFull = x.full || x.text || '';
      const no = document.createElement('span'); no.className = 'chat-queue-no'; no.textContent = String(k + 1);
      const t = document.createElement('span'); t.className = 'chat-queue-text'; t.textContent = x.text; t.title = x.full || x.text;
      li.append(no, t);
      if (x.criteria > 0) {
        const att = document.createElement('span'); att.className = 'chat-queue-att'; att.title = '함께 고른 자료';
        att.innerHTML = '<iconify-icon icon="solar:paperclip-linear" aria-hidden="true"></iconify-icon><span></span>';
        att.querySelector('span').textContent = String(x.criteria);
        li.append(att);
      }
      const acts = document.createElement('div'); acts.className = 'chat-queue-acts';
      acts.append(queueAct('now', 'solar:plain-2-linear', '즉시 보내기'), queueAct('edit', 'solar:pen-linear', '고치기'),
                  queueAct('drop', 'solar:trash-bin-minimalistic-linear', '지우기'));
      li.append(acts);
      return li;
    }));
    if (n > rows.length) { const more = document.createElement('li'); more.className = 'chat-queue-more'; more.textContent = '외 ' + (n - rows.length) + '건'; list.append(more); }
  }
  if (queueBox) {
    try { const q0 = JSON.parse(queueBox.dataset.queue || '{}'); renderQueue(q0.queued || 0, q0.next); } catch (_) {}
    const queuePost = async (url, failText) => {
      try {
        const r = await fetch(url, {method:'POST', headers:{accept:'application/json'}});
        if (!r.ok) throw new Error('queue');
        const st = await r.json(); renderQueue(st.queued, st.next);
        return st;
      } catch (_) { notify(failText || '대기 중인 요청을 고치지 못했습니다. 잠시 후 다시 해 주세요.'); return null; }
    };
    document.getElementById('chatQueueClear').addEventListener('click', () => queuePost('/chat/' + root.dataset.session + '/queue/clear'));
    queueBox.addEventListener('click', async e => {
      const b = e.target.closest('[data-queue-act]');
      if (!b) return;
      const card = b.closest('[data-queue-id]'), act = b.dataset.queueAct;
      const base = '/chat/' + root.dataset.session + '/queue/' + encodeURIComponent(card.dataset.queueId);
      if (act === 'edit' && input.value.trim()) { notify('입력칸의 글을 보내거나 비운 뒤 고쳐 주세요.'); input.focus(); return; }
      card.querySelectorAll('button').forEach(x => x.disabled = true);
      if (act === 'now') {
        const st = await queuePost(base + '/now', '즉시 보내지 못했습니다. 잠시 후 다시 해 주세요.');
        if (st && !st.ok) notify('이 요청은 이미 시작됐습니다.');
        else if (st) { status.textContent = st.stopping ? '지금 답을 멈추는 중' : '요청 처리 중'; waiting = true; clearTimeout(timer); timer = setTimeout(poll, 400); }
        return;
      }
      const full = card.dataset.queueFull;
      const st = await queuePost(base + '/drop');
      if (!st) return;
      if (!st.ok) { notify('이 요청은 이미 시작됐습니다.'); return; }
      if (act === 'edit') { input.value = st.q || full; resize(); paint(); input.focus(); }
    });
  }
  async function poll() {
    if (!waiting || sending) return;
    const session = root.dataset.session;
    if (!session) return;
    try {
      const response = await fetch('/chat/' + session + '/status', {cache:'no-store'});
      if (!response.ok || response.redirected) throw new Error('status failed');
      const state = await response.json();
      if (typeof state.waiting !== 'boolean') throw new Error('invalid status');
      if (!state.waiting) {
        const page = await fetch('/chat/' + session, {cache:'no-store'});
        if (!page.ok) throw new Error('page failed');
        installPage(await page.text(), page.url);
        return;
      }
      if (state.last && String(state.last) !== root.dataset.last) {
        // 대기 요청이 이어 돈다(멈춤 답·다음 질문이 새로 붙음) — 답을 기다리는 동안에도 새 글을 그린다
        const page = await fetch('/chat/' + session, {cache:'no-store'});
        if (page.ok && !page.redirected) { installPage(await page.text(), page.url); return; }
      }
      status.textContent = state.llm_wait > 0 ? `모델 대기 중 · 앞에 ${state.llm_wait}건` : '요청 처리 중입니다.';   // 여럿이 한꺼번에 요청해 차례를 기다릴 때
      if (typeof state.queued === 'number') renderQueue(state.queued, state.next);
      showProgress(state.progress);
      timer = setTimeout(poll, state.progress && state.progress.partial ? 700 : 1000);   // 기다리는 동안 1초, 답이 흘러나오는 동안은 0.7초마다(11-25 3초 → 1초)
      return;
    } catch (_) {
      status.textContent = '연결을 다시 확인하고 있습니다. 작성 중인 내용은 유지됩니다.';
    }
    timer = setTimeout(poll, 4000);
  }
  form.addEventListener('submit', event => { event.preventDefault(); sendChat(); });
  // pick: 답 아래 선택지처럼 입력칸을 거치지 않고 보낼 질문·답 길({question, web}) — 입력칸 글은 건드리지 않는다
  async function sendChat(pick = null) {
    if (sending) return;
    if (waiting && !pick) { await queueChat(); return; }
    if (waiting) return;
    if (pick) {
      sending = true; hint.hidden = true; paint();
      const payload = new FormData(form);
      payload.set('question', pick.question);
      if (pick.web != null) payload.set('web', pick.web);
      try {
        const response = await fetch(form.action, {method:'POST', body:payload});
        if (!response.ok) { notify('전송하지 못했습니다. 잠시 후 다시 선택해 주세요.'); return; }
        installPage(await response.text(), response.url, true);
      } catch (_) {
        notify('전송 결과를 확인하지 못했습니다. 대화 기록에서 전송 여부를 확인해 주세요.');
      } finally {
        sending = false; paint();
        if (waiting) { clearTimeout(timer); timer = setTimeout(poll, 600); }
      }
      return;
    }
    if (editor) { editor.querySelector('textarea').focus(); notify('질문 수정을 저장하거나 취소한 뒤 보내세요.'); return; }
    if (!input.value.trim()) { notify('보낼 내용을 입력하세요.'); input.focus(); return; }
    if (mustAttach && !file.files.length) {
      notify('이전 질문에 첨부한 파일은 자동으로 다시 전송되지 않습니다. 파일을 다시 선택해 주세요.');
      document.getElementById('attachButton').focus(); return;
    }
    sending = true;
    hint.hidden = true;
    paint();
    const sentText = input.value;
    const sentFile = file.files[0];
    const payload = new FormData(form);
    // 보내자마자 질문과 진행 줄을 화면에 — 서버가 새 화면을 그려 줄 때까지(1~3초) 아무 변화가 없던 것(11-25 사용자 「지연이 문제」)
    const pending = showPending(sentText, sentFile);
    input.value = ''; resize();
    const restore = () => { pending.forEach(n => n.remove()); if (!input.value) { input.value = sentText; resize(); } };
    try {
      const response = await fetch(form.action, {method:'POST', body:payload});
      if (!response.ok) {
        restore();
        notify(response.status === 400 ? '파일 형식과 입력 내용을 확인한 뒤 다시 보내세요.' : '전송하지 못했습니다. 입력을 유지했으니 잠시 후 다시 보내세요.');
        return;
      }
      installPage(await response.text(), response.url, true);
      if (input.value === sentText) input.value = '';
      if (file.files[0] === sentFile) { file.value = ''; file.dispatchEvent(new Event('change')); }
      previousInput = null;
      mustAttach = false;
      editNote.hidden = true;
      resize();
      input.focus();
    } catch (_) {
      restore();
      notify('전송 결과를 확인하지 못했습니다. 입력은 유지됩니다. 대화 기록에서 전송 여부를 확인한 뒤 다시 보내세요.');
    } finally {
      sending = false;
      paint();
      if (waiting) { clearTimeout(timer); timer = setTimeout(poll, 600); }
    }
  }
  // 보내는 동안 보이는 첨부 카드 — 서버 화면(main.py _attach_view)과 같은 꼴. 서버 화면이 오면 그쪽 카드로 바뀐다
  const ATTACH_KINDS = [[/\.pdf$/i, 'PDF', 'file-text', 'pdf'], [/\.hwpx?$/i, '한글', 'document-text', 'hwp'],
    [/\.(xlsx?|csv)$/i, '엑셀', 'chart-square', 'xls'], [/\.docx?$/i, '워드', 'document', 'doc'],
    [/\.pptx?$/i, '발표', 'presentation-graph', 'ppt'], [/\.(png|jpe?g|gif|webp|bmp)$/i, '그림', 'gallery', 'img']];
  function pendingCard(f) {
    const [, label, icon, tone] = ATTACH_KINDS.find(k => k[0].test(f.name)) || [null, (f.name.match(/\.(\w{1,5})$/) || [, '파일'])[1].toUpperCase(), 'file', 'etc'];
    const mb = f.size >= 1048576 ? (f.size / 1048576).toFixed(1) + 'MB' : f.size ? Math.max(1, Math.round(f.size / 1024)) + 'KB' : '';
    const row = document.createElement('div'); row.className = 'chat-attach-row';
    const c = document.createElement('span'); c.className = 'chat-attach'; c.title = f.name;
    c.innerHTML = `<span class="chat-attach-icon tone-${tone}"><iconify-icon icon="solar:${icon}-linear"></iconify-icon></span><span class="chat-attach-text"><span class="chat-attach-name"></span><span class="chat-attach-meta"></span></span>`;
    c.querySelector('.chat-attach-name').textContent = f.name.replace(/\.\w{1,5}$/, '');
    c.querySelector('.chat-attach-meta').textContent = [label, mb].filter(Boolean).join(' · ');
    row.append(c);
    return row;
  }
  // 보낸 질문·진행 줄을 서버 화면이 오기 전에 먼저 붙인다 — 새 화면(installPage)이 오면 통째로 바뀐다
  function showPending(text, attached) {
    const anchor = scroller.querySelector('.turn') || scroller.querySelector('.chat-empty-state');
    const host = anchor ? anchor.parentElement : scroller;
    scroller.querySelector('.chat-empty-state')?.setAttribute('hidden', '');
    const turn = document.createElement('div');
    turn.className = 'turn user is-pending';
    const who = document.createElement('div'); who.className = 'chat-speaker'; who.textContent = '나';
    const msg = document.createElement('div'); msg.className = 'msg user';
    if (attached) msg.append(pendingCard(attached));
    msg.append(text);
    msg.style.whiteSpace = 'pre-wrap';
    turn.append(who, msg);
    const prog = document.createElement('div');
    prog.className = 'turn assistant chat-progress is-pending';
    prog.innerHTML = '<div class="chat-progress-head"><span class="chat-progress-dot" aria-hidden="true"></span><span role="status"></span></div>';
    prog.querySelector('[role=status]').textContent = '요청 보내는 중';
    host.append(turn, prog);
    scroller.scrollTop = scroller.scrollHeight;
    return [turn, prog];
  }
  // 답을 쓰는 중에 보낸 요청 — 대기열에 넣고 입력칸을 비운다(첨부는 답이 끝난 뒤 보낸다)
  async function queueChat() {
    if (!input.value.trim()) { notify('보낼 내용을 입력하세요.'); input.focus(); return; }
    if (file.files.length) { notify('첨부는 지금 답이 끝난 뒤 보내 주세요.'); return; }
    sending = true; paint();
    const sentText = input.value;
    try {
      const response = await fetch(form.action, {method:'POST', body:new FormData(form), headers:{accept:'application/json'}});
      if (response.ok && !(response.headers.get('content-type') || '').includes('json')) {
        // 그사이 앞 답이 끝나 바로 시작됐다 — 보통 보내기와 같이 화면을 바꾼다
        installPage(await response.text(), response.url, true);
        if (input.value === sentText) input.value = '';
        resize(); input.focus();
        return;
      }
      const st = response.ok ? await response.json() : null;
      if (!st || !st.ok) { notify((st && st.message) || '대기열에 넣지 못했습니다. 입력을 유지했으니 잠시 후 다시 보내세요.'); return; }
      if (input.value === sentText) input.value = '';
      resize(); input.focus();
      // 카드는 바로 다음 상태 묻기(0.5초 뒤)가 그린다 — 대기 건수만 먼저
      if (queueBox) { queueBox.hidden = false; document.getElementById('chatQueueCount').textContent = '대기 ' + st.queued + '건'; }
      clearTimeout(timer); timer = setTimeout(poll, 500);
    } catch (_) {
      notify('대기열에 넣었는지 확인하지 못했습니다. 잠시 후 대기 줄을 확인해 주세요.');
    } finally {
      sending = false; paint();
    }
  }
  // 답변 갱신으로 교체되는 제안에도 같은 비동기 채팅 전송 경로를 사용한다.
  scroller.addEventListener('submit', event => {
    const choice = event.target.closest('form[data-choice-card]');
    if (choice) { event.preventDefault(); sendChoiceCard(choice); return; }
    const suggestion = event.target.closest('form.chat-suggestion');
    if (!suggestion) return;
    event.preventDefault();
    if (suggestion.matches('.chat-suggestion-form')) { sendValueForm(suggestion); return; }   // 칸 값은 칸 폼 그대로(field_·template·later)
    if (sending || waiting) return;
    if (editor || input.value.trim() || file.files.length || mustAttach) {
      notify('작성 중인 질문을 보내거나 비운 뒤 제안을 선택해 주세요.');
      (editor?.querySelector('textarea') || input).focus();
      return;
    }
    const question = suggestion.querySelector('[name=question]')?.value;
    if (!question?.trim()) return;
    // 질문은 입력칸에 넣지 않고 바로 보낸다(입력칸에 잠깐 비쳤다 사라지지 않게).
    // 「인터넷에서 찾아보기」 같은 제안은 그 질문만 다른 답 길(web 값)로 — 입력줄의 방식은 그대로 둔다
    const webOf = suggestion.querySelector('[name=web]');
    sendChat({question, web: webOf ? webOf.value : null});
  });
  input.addEventListener('input', () => { paint(); resize(); });
  // 첨부 — 내 PC 파일, 또는 문서함(부서 폴더)에서 골라 내려받지 않고 바로 붙인다(12-15 사용자 「문서 첨부부터 불편한 것」)
  const attachBtn = document.getElementById('attachButton'), attachMenu = document.getElementById('attachMenu');
  const closeAttach = () => { if (attachMenu) attachMenu.hidden = true; attachBtn.setAttribute('aria-expanded', 'false'); };
  attachBtn.addEventListener('click', (e) => {
    if (!attachMenu || !window.AuraFinder) { file.click(); return; }
    e.stopPropagation();
    const open = attachMenu.hidden;
    attachMenu.hidden = !open; attachBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (open) attachMenu.querySelector('button')?.focus();
  });
  document.addEventListener('click', (e) => { if (attachMenu && !attachMenu.hidden && !attachMenu.contains(e.target)) closeAttach(); });
  attachMenu?.addEventListener('keydown', (e) => { if (e.key === 'Escape') { closeAttach(); attachBtn.focus(); } });
  attachMenu?.addEventListener('click', async (e) => {
    const b = e.target.closest('[data-attach]'); if (!b) return;
    closeAttach();
    if (b.dataset.attach === 'pc') { file.click(); return; }
    const items = await window.AuraFinder.open({title: '문서함에서 첨부', accept: 'docs', multiple: true, openLabel: '첨부', recent: true, start: 'recent'});
    if (!items || !items.length) return;
    const got = [], skipped = [];
    notify('첨부할 문서를 가져오는 중');
    for (const it of items) {
      if (it.source !== 'dept' || !it.id) { skipped.push(it.name || '문서'); continue; }
      try {
        const r = await fetch('/hwp/' + encodeURIComponent(it.id) + '/raw', {credentials: 'same-origin'});
        if (!r.ok) { skipped.push(it.name || '문서'); continue; }
        got.push(new File([await r.blob()], it.name || ('문서-' + it.id), {type: 'application/octet-stream'}));
      } catch (_) { skipped.push(it.name || '문서'); }
    }
    if (got.length && window.auraChatAddFiles) window.auraChatAddFiles(got);
    notify(skipped.length ? ('붙이지 못한 문서: ' + skipped.join(', ') + (items.some(x => x.source === 'drive') ? ' (드라이브 문서는 내려받아 첨부)' : '')) : '');
    input.focus();
  });
  function editQuestion(button) {
    if (waiting || sending) { notify('답변 작성이 끝난 뒤 수정해 주세요.'); return; }
    if (editor) { editor.querySelector('textarea').focus(); return; }
    const turn = button.closest('[data-message-id]');
    const original = button.dataset.editQuestion;
    const tail = scroller.querySelectorAll('[data-message-id]');
    const expectedTail = tail[tail.length - 1].dataset.messageId;
    const box = document.createElement('form');
    box.className = 'chat-inline-editor';
    box.innerHTML = '<textarea rows="2" required aria-label="수정할 질문"></textarea><p class="chat-edit-explanation">수정하면 답변을 다시 작성합니다. 이후 대화는 수정 이력에 남습니다.</p><div class="chat-edit-attachment"><input type="file" name="attachment" hidden aria-label="교체할 첨부 파일"><span class="chat-edit-filename" role="status"></span></div><div class="chat-edit-actions"><button type="button" class="secondary chat-edit-file"><iconify-icon icon="solar:paperclip-linear"></iconify-icon><span>첨부 변경</span></button><button type="button" class="secondary" data-edit-cancel>취소</button><button type="submit">저장하고 다시 받기</button></div><p role="status" class="chat-edit-status"></p>';
    const area = box.querySelector('textarea');
    area.value = original.startsWith('[첨부') ? original.substring(original.indexOf('\n') + 1) : original;
    area.defaultValue = area.value;
    const replacement = box.querySelector('[type=file]');
    replacement.accept = file.accept;
    const attachmentButton = box.querySelector('.chat-edit-file');
    attachmentButton.querySelector('span').textContent = original.startsWith('[첨부') ? '첨부 변경' : '파일 첨부';
    attachmentButton.onclick = () => replacement.click();
    replacement.onchange = () => { box.querySelector('.chat-edit-filename').textContent = replacement.files[0]?.name || ''; };
    const message = turn.querySelector('.msg');
    const actions = turn.querySelector('.turn-acts');
    message.hidden = actions.hidden = true;
    turn.appendChild(box); editor = box; area.focus();
    function sizeEditor() { area.style.height = 'auto'; area.style.height = Math.min(Math.max(area.scrollHeight, 56), 180) + 'px'; }
    sizeEditor(); area.addEventListener('input', sizeEditor);
    box.querySelector('[data-edit-cancel]').addEventListener('click', () => {
      if (sending) return;
      box.remove(); editor = null; message.hidden = actions.hidden = false; button.focus();
    });
    box.addEventListener('submit', async event => {
      event.preventDefault();
      if (sending || !area.value.trim()) return;
      const payload = new FormData(box);
      payload.set('question', area.value.trim());
      payload.set('expected_content', original);
      payload.set('expected_tail_id', expectedTail);
      sending = true; paint();
      box.querySelectorAll('button').forEach(item => item.disabled = true);
      const localStatus = box.querySelector('.chat-edit-status');
      localStatus.textContent = '수정 내용을 저장하고 있습니다…';
      let saved = false;
      try {
        const response = await fetch('/chat/' + root.dataset.session + '/messages/' + turn.dataset.messageId + '/edit', {method:'POST', body:payload});
        if (!response.ok) {
          const result = await response.json();
          throw new Error(typeof result.detail === 'string' ? result.detail : '수정 내용을 확인해 주세요.');
        }
        saved = true;
        const page = await fetch('/chat/' + root.dataset.session, {cache:'no-store'});
        if (!page.ok || page.redirected) throw new Error('수정은 저장되었습니다. 새로고침하여 대화를 확인해 주세요.');
        installPage(await page.text(), page.url, true); editor = null;
      } catch (error) {
        localStatus.textContent = saved ? '수정은 저장되었습니다. 새로고침하여 대화를 확인해 주세요.' : (error.message === 'Failed to fetch' ? '연결을 확인해 주세요. 수정 입력은 유지됩니다. 저장 여부를 확인한 뒤 다시 시도하세요.' : error.message);
      } finally {
        sending = false; paint();
        box.querySelectorAll('button').forEach(item => item.disabled = false);
        if (waiting) { clearTimeout(timer); timer = setTimeout(poll, 600); }
      }
    });
  }
  document.getElementById('chatHistory')?.addEventListener('click', async () => {
    if (document.querySelector('.chat-history-dialog')) return;
    const dialog = document.createElement('dialog'); dialog.className = 'chat-history-dialog';
    dialog.setAttribute('aria-labelledby', 'revisionDialogTitle');
    dialog.innerHTML = '<header><h2 id="revisionDialogTitle">수정 이력</h2><button type="button" class="secondary" aria-label="수정 이력 닫기" title="닫기"><iconify-icon icon="solar:close-square-linear"></iconify-icon></button></header><div class="chat-history-content" role="status">이력을 불러오는 중…</div>';
    document.body.appendChild(dialog);
    dialog.querySelector('button').onclick = () => dialog.close();
    dialog.addEventListener('close', () => dialog.remove()); dialog.showModal();
    const content = dialog.querySelector('[role=status]');
    try {
      const response = await fetch('/chat/' + root.dataset.session + '/revisions', {cache:'no-store'});
      if (!response.ok || response.redirected) throw new Error();
      const data = await response.json(); content.textContent = data.revisions.length ? '' : '아직 수정한 질문이 없습니다.';
      data.revisions.forEach(revision => {
        const item = document.createElement('details'); const title = document.createElement('summary');
        title.textContent = new Date(revision.created_at).toLocaleString() + ' · ' + revision.messages[0].content.slice(0, 70);
        item.appendChild(title);
        revision.messages.forEach(message => {
          const text = document.createElement('p'); text.textContent = (message.role === 'user' ? '나: ' : '에이전트: ') + message.content; item.appendChild(text);
        }); content.appendChild(item);
      });
    } catch (_) { content.textContent = '이력을 불러오지 못했습니다. 잠시 후 다시 확인해 주세요.'; }
  });
  scroller.addEventListener('click', async event => {
    const button = event.target.closest('[data-edit-question],[data-resend-question]');
    if (!button) return;
    if (button.hasAttribute('data-edit-question')) { editQuestion(button); return; }
    if (sending || waiting) { notify('답변 작성이 끝난 뒤 다시 생성해 주세요.'); return; }
    if (editor) { notify('수정 중인 질문을 저장하거나 취소해 주세요.'); editor.querySelector('textarea').focus(); return; }
    const original = button.dataset.resendQuestion;
    const messageId = button.dataset.resendId;
    const turns = scroller.querySelectorAll('[data-message-id]');
    if (!messageId || !turns.length) return;
    const question = original.startsWith('[첨부') && original.includes('\n')
      ? original.substring(original.indexOf('\n') + 1) : original;
    const payload = new FormData();
    payload.set('question', question);
    payload.set('expected_content', original);
    payload.set('expected_tail_id', turns[turns.length - 1].dataset.messageId);
    sending = true; paint(); button.disabled = true;
    status.textContent = '선택한 질문부터 답변을 다시 생성합니다…';
    let saved = false;
    try {
      const response = await fetch('/chat/' + root.dataset.session + '/messages/' + messageId + '/edit', {method:'POST', body:payload});
      if (!response.ok || response.redirected) {
        const result = await response.json().catch(() => ({}));
        throw new Error(typeof result.detail === 'string' ? result.detail : '다시 생성하지 못했습니다. 잠시 후 다시 시도해 주세요.');
      }
      saved = true;
      const page = await fetch('/chat/' + root.dataset.session, {cache:'no-store'});
      if (!page.ok || page.redirected) throw new Error();
      installPage(await page.text(), page.url);
      const selected = scroller.querySelector('[data-message-id="' + messageId + '"]');
      selected?.querySelector('[data-resend-question]')?.focus({preventScroll:true});
      notify('이 질문부터 다시 생성했습니다. 이전 답변과 이후 대화는 수정 이력에서 볼 수 있습니다.');
    } catch (error) {
      notify(saved ? '재생성 요청은 저장되었습니다. 새로고침하여 답변을 확인해 주세요.'
        : (error.message === 'Failed to fetch' ? '연결을 확인해 주세요. 입력 중인 내용은 유지됩니다.' : error.message));
      status.textContent = '재생성 상태를 확인해 주세요.';
    } finally {
      sending = false; button.disabled = false; paint();
      if (waiting) { clearTimeout(timer); timer = setTimeout(poll, 600); }
    }
  });
  document.getElementById('chatEditCancel').addEventListener('click', () => {
    input.value = previousInput ?? '';
    previousInput = null; mustAttach = false; editNote.hidden = true;
    paint(); resize(); input.focus();
  });
  // 시작 제안은 기존 템플릿에서 입력을 채운다. 버튼 상태만 동기화한다.
  document.querySelectorAll('[data-fill]').forEach(button => button.addEventListener('click', paint));
  latest.addEventListener('click', bottom);
  // 새 답변 알약은 입력 칸 위 12px — 입력 칸(글이 길면 높아진다) 위로 늘 같은 틈을 둔다
  const dock_ = latest.parentElement?.querySelector('form');
  const placeLatest = () => { if (dock_) latest.style.setProperty('--latest-bottom', (dock_.offsetHeight + 12) + 'px'); };
  if (dock_ && window.ResizeObserver) new ResizeObserver(placeLatest).observe(dock_);
  placeLatest();
  scroller.addEventListener('scroll', () => { if (nearBottom()) latest.hidden = true; });
  window.addEventListener('beforeunload', event => {
    const edited = editor && (editor.querySelector('textarea').value !== editor.querySelector('textarea').defaultValue ||
      editor.querySelector('[type=file]').files.length > 0);
    if (input.value.trim() || file.files.length || sending || edited) {
      event.preventDefault(); event.returnValue = '';
    }
  });
  paint();
  initValueForms();
  paintValueForms();
  // 처음 연 화면도 최신 글에서 — 아이콘·단추가 늦게 그려져도 맨 위로 밀리지 않게
  if (scroller.querySelector('.turn')) bottom();
  if (waiting) timer = setTimeout(poll, 600);
})();
