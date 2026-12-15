// 프로젝트 진행 현황 대시보드 — 참여자 줄(사람·기간 거르기), 사용량 그림(날짜별 요청 수 막대 SVG·사람별 비율 막대),
// 요청 기록(대화별로 묶어 펼친 시간순 목록·더 보기), 작업 요약 카드(더 보기·요약 만들기). 값은 서버가 센 #paData 에서만 다시 묶는다.

// 날짜별 막대 그림의 셈 — 화면 없이 시험한다(tests/test_project_activity_chart.py 가 node 로 부른다)
const PA_CHART = (() => {
  function niceMax(v) {
    // 눈금 넷 — 요청 수(정수)라 한 칸은 1·2·2.5·5×10^k 가운데 정수
    const raw = Math.max(v, 4) / 4, p = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = [1, 2, 2.5, 5, 10].map(k => k * p).find(k => k >= raw && Number.isInteger(k));
    return step * 4;
  }
  // 막대 하나의 자리 — 칸 폭 band, 그림 높이 ph, 값 v, 눈금 끝 top, 값 있는 칸 수 filled.
  // 값이 있으면 아무리 작아도 3px, 값 있는 칸이 적으면(7개 이하) 칸 폭 비율을 키워 가늘지 않게
  function barBox(band, ph, v, top, filled) {
    const ratio = filled <= 7 ? 0.8 : 0.68, cap = filled <= 7 ? 56 : 32;
    const w = Math.min(cap, Math.max(3, band * ratio));
    const h = v > 0 ? Math.min(ph, Math.max(3, ph * v / top)) : 0;
    return {w, h, x: (band - w) / 2};
  }
  // 툴팁 자리 — 칸(x0~x0+band) 오른쪽 옆, 넘치면 왼쪽 옆. 칸 위는 덮지 않고, 위아래는 그림 상자 안에(W·H)
  function tipPos(x0, band, tw, th, W, H, top) {
    const gap = 6;
    let left = x0 + band + gap;
    if (left + tw > W) left = x0 - gap - tw;
    if (left < 0) left = Math.max(0, Math.min(W - tw, x0 + band + gap));
    const y = Math.max(0, Math.min(H - th, top));
    return {left, top: y};
  }
  return {niceMax, barBox, tipPos};
})();
if (typeof module !== 'undefined' && module.exports) module.exports = PA_CHART;

(() => {
  if (typeof document === 'undefined') return;
  const root = document.querySelector('.pa-root');
  if (!root) return;
  const pid = root.dataset.project;
  const num = n => Number(n || 0).toLocaleString('ko-KR');
  const $ = id => document.getElementById(id);
  const SVG = 'http://www.w3.org/2000/svg';
  let data = {records: [], names: {}, reqs: []};
  try { data = Object.assign(data, JSON.parse($('paData')?.textContent || '{}')); } catch (_) { /* 자료가 없으면 빈 그림 */ }

  const ymd = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  const parse = s => { const [y, m, d] = s.split('-').map(Number); return new Date(y, m - 1, d); };
  const addDays = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
  const today = () => ymd(new Date());

  const state = {who: '', days: parseInt($('paPeriod')?.value || '0', 10), reqShown: 10, cardShown: 6};
  const since = () => (state.days ? ymd(addDays(new Date(), 1 - state.days)) : '');
  const inPeriod = day => !state.days || ((day || '') >= since() && (day || '') <= today());
  const periodLabel = () => (state.days ? `최근 ${state.days}일` : '전체 기간');

  // ── 참여자: 칩 줄과 「모두 보기」 창이 같은 거르기 하나를 쓴다
  const pickers = [...root.querySelectorAll('[data-pa-user]')];
  const whoBox = $('paWho');
  function pick(user) {
    state.who = state.who === user ? '' : user;
    pickers.forEach(x => x.setAttribute('aria-pressed', String(x.dataset.paUser === state.who)));
    if (whoBox) {
      whoBox.hidden = !state.who;
      whoBox.querySelector('[data-pa-who-name]').textContent = state.who ? (data.names[state.who] || state.who) : '';
    }
    const chip = root.querySelector(`.pa-person[data-pa-user="${CSS.escape(state.who)}"]`);
    chip?.scrollIntoView({block: 'nearest', inline: 'nearest'});
    state.reqShown = 10; state.cardShown = 6;
    render();
  }
  pickers.forEach(c => c.addEventListener('click', () => { pick(c.dataset.paUser); closePop(); }));
  root.querySelector('[data-pa-who-clear]')?.addEventListener('click', () => pick(state.who));

  const popBtn = $('paPeopleAll'), pop = $('paPeoplePop'), find = $('paPeopleFind'), popWrap = $('paPopWrap'), strip = $('paStrip');
  // 「모두 보기」 는 칩이 한 줄을 넘칠 때만
  function syncPopWrap() {
    if (!popWrap || !strip) return;
    const over = strip.scrollWidth > strip.clientWidth + 1;
    popWrap.hidden = !over;
    if (!over) closePop();
  }
  function closePop() { if (pop && !pop.hidden) { pop.hidden = true; popBtn.setAttribute('aria-expanded', 'false'); } }
  popBtn?.addEventListener('click', e => {
    e.stopPropagation();
    const open = pop.hidden;
    pop.hidden = !open; popBtn.setAttribute('aria-expanded', String(open));
    if (open) find?.focus();
  });
  document.addEventListener('click', e => { if (pop && !pop.hidden && !pop.contains(e.target)) closePop(); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && pop && !pop.hidden) { closePop(); popBtn.focus(); } });
  find?.addEventListener('input', () => {
    const q = find.value.trim().toLowerCase();
    let n = 0;
    pop.querySelectorAll('.pa-prow').forEach(r => { const ok = !q || (r.dataset.find || '').includes(q); r.hidden = !ok; n += ok ? 1 : 0; });
    pop.querySelector('[data-pa-find-none]').hidden = n > 0;
  });
  syncPopWrap();
  if (window.ResizeObserver && strip) new ResizeObserver(syncPopWrap).observe(strip);
  $('paPeriod')?.addEventListener('change', e => { state.days = parseInt(e.target.value || '0', 10); state.reqShown = 10; render(); });

  // ── 사용량 그림

  function buckets() {
    // 기간 칸 — 최근 n일은 하루씩, 전체 기간은 처음 기록부터 오늘까지(9주가 넘으면 주 단위)
    let start;
    if (state.days) start = parse(since());
    else {
      const all = [...data.reqs.map(r => r[1]), ...data.records.map(r => r.day)].filter(Boolean).sort();
      start = parse(all.length ? all[0] : ymd(addDays(new Date(), -6)));
    }
    const end = parse(today());
    const span = Math.round((end - start) / 864e5) + 1;
    const weekly = span > 63;
    if (weekly) start = addDays(start, -((start.getDay() + 6) % 7));          // 월요일부터
    const out = [], idx = new Map();
    for (let d = new Date(start); d <= end; d = addDays(d, weekly ? 7 : 1)) {
      const b = {key: ymd(d), label: ymd(d).slice(5).replace('-', '.'), weekly, req: 0, answers: 0, tok: 0, calls: 0};
      idx.set(b.key, b); out.push(b);
      if (weekly) for (let i = 1; i < 7; i++) idx.set(ymd(addDays(d, i)), b);
    }
    return {list: out, at: day => idx.get(day)};
  }

  const svg = (tag, attrs, text) => {
    const e = document.createElementNS(SVG, tag);
    Object.entries(attrs || {}).forEach(([k, v]) => e.setAttribute(k, v));
    if (text != null) e.textContent = text;
    return e;
  };

  function drawDays(B) {
    const box = $('paDayChart');
    if (!box) return;
    const W = Math.max(240, box.clientWidth), H = box.clientHeight || 200;
    const vals = B.list.map(b => b.req);
    const top = PA_CHART.niceMax(Math.max(0, ...vals));
    const ticks = [0, 1, 2, 3, 4].map(i => top * i / 4);
    const padL = Math.max(...ticks.map(t => num(t).length)) * 7 + 12, padB = 22, padT = 12, padR = 4;
    const pw = W - padL - padR, ph = H - padT - padB;
    const band = pw / B.list.length;
    const filled = vals.filter(v => v > 0).length;
    const s = svg('svg', {viewBox: `0 0 ${W} ${H}`, width: W, height: H, 'aria-hidden': 'true'});
    ticks.forEach((t, i) => {
      const y = padT + ph - ph * i / 4;
      s.append(svg('line', {class: i ? 'gl' : 'base', x1: padL, x2: W - padR, y1: y, y2: y}));
      s.append(svg('text', {class: 'ax', x: padL - 8, y: y + 4, 'text-anchor': 'end'}, num(t)));
    });
    const step = Math.max(1, Math.ceil(44 / band));
    const tip = box.querySelector('.pa-tip') || Object.assign(document.createElement('div'), {className: 'pa-tip', hidden: true});
    const bars = [];
    // 막대를 먼저, 그 위에 칸 전체 높이의 투명 영역 — 마우스는 늘 칸이 받는다(막대 위에서 빠지지 않음, 값 0인 날도)
    B.list.forEach((b, i) => {
      const x0 = padL + band * i, v = vals[i];
      if (i % step === 0) s.append(svg('text', {class: 'ax', x: x0 + band / 2, y: H - 6, 'text-anchor': 'middle'}, b.label));
      const g = PA_CHART.barBox(band, ph, v, top, filled);
      const bx = x0 + g.x, by = padT + ph - g.h, r = Math.min(3, g.w / 2, g.h);
      const bar = svg('path', {class: 'bar', d: g.h ? `M${bx},${by + g.h}V${by + r}Q${bx},${by} ${bx + r},${by}H${bx + g.w - r}Q${bx + g.w},${by} ${bx + g.w},${by + r}V${by + g.h}Z` : ''});
      s.append(bar); bars.push(bar);
    });
    B.list.forEach((b, i) => {
      const x0 = padL + band * i;
      const hit = svg('rect', {class: 'hit', x: x0, y: padT, width: band, height: ph, tabindex: '0',
        'aria-label': `${b.label} 요청 ${b.req} 입력 토큰 ${b.tok}`});
      s.append(hit);
      const show = () => {
        tip.replaceChildren();
        const head = document.createElement('b');
        head.textContent = b.weekly ? `${b.label} 주` : b.key;
        tip.append(head, `요청 ${num(b.req)} · 답 ${num(b.answers)}`, document.createElement('br'), `입력 토큰 ${num(b.tok)} · 호출 ${num(b.calls)}`);
        tip.hidden = false;
        const p = PA_CHART.tipPos(x0, band, tip.offsetWidth, tip.offsetHeight, W, H, padT);
        tip.style.left = `${p.left}px`; tip.style.top = `${p.top}px`;
        bars.forEach((x, j) => x.classList.toggle('on', j === i));
      };
      const hide = () => { tip.hidden = true; bars[i].classList.remove('on'); };
      hit.addEventListener('mouseenter', show); hit.addEventListener('focus', show);
      hit.addEventListener('mouseleave', hide); hit.addEventListener('blur', hide);
    });
    if (!vals.some(Boolean)) s.append(svg('text', {class: 'none', x: padL + pw / 2, y: padT + ph / 2, 'text-anchor': 'middle'}, '이 기간에는 기록이 없습니다'));
    tip.hidden = true;
    box.replaceChildren(s, tip);
    box.setAttribute('aria-label', `날짜별 요청 수 · ${periodLabel()}`);
  }

  function drawPeople(per) {
    const box = $('paPersonBars');
    if (!box) return;
    const key = 'req';
    const rows = [...per.values()].filter(p => p[key] > 0).sort((a, b) => b[key] - a[key]);
    const total = rows.reduce((a, p) => a + p[key], 0);
    const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
    if (!rows.length) { box.replaceChildren(el('p', 'pa-empty', '이 기간에는 기록이 없습니다.')); return; }
    // 한 사람뿐이면 막대가 늘 100% — 보여 줄 비교가 없어 그림을 감춘다(12-15)
    const fig = box.closest('figure');
    if (fig) fig.hidden = rows.length < 2;
    let shown = rows.slice(0, rows.length > 7 ? 6 : 7);
    if (state.who && !shown.some(p => p.user === state.who)) { const me = rows.find(p => p.user === state.who); if (me) shown = [...shown.slice(0, 5), me]; }
    const rest = rows.filter(p => !shown.includes(p));
    const lines = shown.map(p => ({name: data.names[p.user] || p.user || '알 수 없음', v: p[key], user: p.user, p}));
    if (rest.length) lines.push({name: `그 외 ${rest.length}명`, v: rest.reduce((a, p) => a + p[key], 0), user: null});
    const top = Math.max(...lines.map(l => l.v));
    box.replaceChildren(...lines.map(l => {
      const row = el('div', 'pa-pbar' + (state.who && l.user !== state.who ? ' dim' : ''));
      const track = el('span', 'pa-pbar-track'), fill = el('i');
      fill.style.width = `${(l.v / top * 100).toFixed(1)}%`;
      track.append(fill);
      if (l.p) row.title = `${l.name} · 요청 ${num(l.p.req)} · 답 ${num(l.p.answers)} · 입력 토큰 ${num(l.p.tok)} · 호출 ${num(l.p.calls)} · 줄임 ${num(l.p.trimmed)}`;
      row.append(el('span', 'pa-pbar-name', l.name), track, el('span', 'v', num(l.v)), el('span', 'p', `${Math.round(l.v / total * 100)}%`));
      return row;
    }));
  }

  function drawUsage() {
    const B = buckets(), per = new Map();
    const P = u => { if (!per.has(u)) per.set(u, {user: u, req: 0, answers: 0, tok: 0, calls: 0, trimmed: 0}); return per.get(u); };
    let req = 0, tok = 0;
    data.reqs.forEach(([u, day]) => {
      if (!inPeriod(day)) return;
      P(u).req++;
      if (state.who && u !== state.who) return;
      req++; const b = B.at(day); if (b) b.req++;
    });
    data.records.forEach(r => {
      if (!inPeriod(r.day)) return;
      const p = P(r.user); p.answers++; p.tok += r.prompt || 0; p.calls += r.calls || 0; p.trimmed += r.trimmed ? 1 : 0;
      if (state.who && r.user !== state.who) return;
      tok += r.prompt || 0; const b = B.at(r.day); if (b) { b.answers++; b.tok += r.prompt || 0; b.calls += r.calls || 0; }
    });
    drawDays(B);
    drawPeople(per);
    const sum = $('paUsageSum');
    if (sum) sum.textContent = `${periodLabel()} · 요청 ${num(req)} · 입력 토큰 ${num(tok)}`;   // 단위가 앞에 붙은 원래 숫자
  }

  // ── 요청 기록: 대화별로 묶어 펼친 목록, 사람·기간으로 거르고 대화 10개씩 더 보기
  const convs = [...root.querySelectorAll('.pa-conv')];
  const more = $('paReqMore'), none = $('paNoMatch'), count = $('paReqCount');
  more?.addEventListener('click', () => { state.reqShown += 10; drawRequests(); });
  function drawRequests() {
    let shownConv = 0, shownReq = 0, matched = 0;
    convs.forEach(c => {
      let n = 0;
      c.querySelectorAll('.pa-conv-reqs li').forEach(li => {
        const ok = (!state.who || c.dataset.user === state.who) && inPeriod(li.firstElementChild.dataset.day);
        li.hidden = !ok; n += ok ? 1 : 0;
      });
      c.querySelector('[data-pa-n]').textContent = String(n);
      if (n > 0) { matched++; shownReq += n; }
      c.hidden = !n || matched > state.reqShown;
      if (!c.hidden) shownConv++;
    });
    if (none) none.hidden = !convs.length || matched > 0;
    if (more) { more.hidden = matched <= state.reqShown; more.textContent = `더 보기 (${matched - shownConv}개 대화 남음)`; }
    if (count) count.textContent = `대화 ${matched} · 요청 ${shownReq}`;
  }

  // ── 작업 요약 카드: 사람 거르기, 6개씩
  const cards = [...root.querySelectorAll('[data-pa-summary]')];
  const cardMore = $('paCardMore');
  cardMore?.addEventListener('click', () => { state.cardShown += 6; drawCards(); });
  function drawCards() {
    const ok = cards.filter(c => !state.who || c.dataset.paSummary === state.who);
    cards.forEach(c => { c.hidden = true; });
    ok.slice(0, state.cardShown).forEach(c => { c.hidden = false; });
    if (cardMore) { cardMore.hidden = ok.length <= state.cardShown; cardMore.textContent = `더 보기 (${ok.length - state.cardShown}명 남음)`; }
  }

  function render() { drawUsage(); drawRequests(); drawCards(); }
  render();
  let lastW = $('paDayChart')?.clientWidth || 0;
  if (window.ResizeObserver && $('paDayChart')) new ResizeObserver(() => {
    const w = $('paDayChart').clientWidth;
    if (Math.abs(w - lastW) > 1) { lastW = w; drawUsage(); }
  }).observe($('paDayChart'));

  // ── 작업 요약 만들기
  root.querySelectorAll('[data-pa-make]').forEach(btn => btn.addEventListener('click', async () => {
    const card = btn.closest('[data-pa-summary]');
    const body = card.querySelector('[data-pa-text]');
    const at = card.querySelector('[data-pa-at]');
    const label = btn.textContent;
    btn.disabled = true; btn.textContent = '요약하는 중…';
    try {
      const r = await fetch(`/api/project/${pid}/activity/summary`, {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({user: btn.dataset.paMake}),
      });
      const d = await r.json().catch(() => ({}));
      if (r.ok && d.ok) {
        body.classList.remove('err'); body.textContent = d.text;
        at.textContent = `${d.at} 요약 · 요청 ${d.n}건 기준`;
        btn.textContent = '다시 요약';
      } else {
        body.classList.add('err'); body.textContent = d.error || d.detail || '요약을 만들지 못했습니다.';
        btn.textContent = label;
      }
    } catch (_) {
      body.classList.add('err'); body.textContent = '서버에 닿지 않아 요약을 만들지 못했습니다.';
      btn.textContent = label;
    } finally { btn.disabled = false; }
  }));
})();
