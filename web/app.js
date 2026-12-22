// Woodhull floor scheduler, the page for all three links. The server holds the
// plan and does all calculations. This file only shows the plan and sends changes.
{
const $ = i => document.getElementById(i), esc = s => String(s ?? '').replace(/[&<>"']/g, c => '&#' + c.charCodeAt(0) + ';');
const [, view, KEY] = location.pathname.split('/');
const mem = k => 'wh:' + k + ':' + KEY.slice(0, 10);
const get = k => { try { return JSON.parse(localStorage.getItem(mem(k))) } catch { return null } };
const put = (k, v) => { try { localStorage.setItem(mem(k), JSON.stringify(v)) } catch {} };
const uid = () => [...crypto.getRandomValues(new Uint8Array(16))].map(x => x.toString(16).padStart(2, '0')).join('');
const types = ['S1', 'S2', 'S3', 'S4', 'S5', 'S6', 'S7', 'S8', 'S9', 'S10'], LX = { 1: 1194, 2: 803.5, 3: 415.5 };
let F = get('floor'), S = get('plan'), R, B, bays, roomBays, seen = get('seen'), online = true, busy = 0;
let lastToday = 0; const framed = self !== top;                       // shown inside the showcase page
let day = null, whole = false, print = false, q = '', showNext = false, D = null, queue = get('queue') || [], sending = false, etag = '';

// ---------- talking to the server
async function api(path, body, ms = 12000) {
  const h = { 'X-Key': KEY }; if (body) h['Content-Type'] = 'application/json'; if (path === '/api/plan' && etag) h['If-None-Match'] = etag;
  let r; try { r = await fetch(path, { method: body ? 'POST' : 'GET', headers: h, body: body && JSON.stringify(body), signal: AbortSignal.timeout(ms), cache: 'no-store' }) } catch { throw { net: 1, message: 'No connection.' } }
  if (r.status === 304) return null;
  const j = await r.json().catch(() => null);
  if (!r.ok) throw { status: r.status, net: r.status >= 502 && r.status <= 504, message: j?.error || 'The server has a problem. Nothing was changed.', code: j?.code };
  if (path === '/api/plan') etag = r.headers.get('ETag') || '';
  return j;
}
const live = (ok, t) => { online = ok; if (ok) { seen = Date.now(); put('seen', seen) } status() };
function status() {
  const t = seen ? new Date(seen).toLocaleString('en-US', { weekday: 'short', hour: 'numeric', minute: '2-digit' }) : '';
  $('stat').classList.toggle('bad', !online); $('stattext').textContent = online ? (queue.length ? 'Saving' : 'Up to date') : 'No connection';
  const w = !online ? `No connection. This is the plan from ${t}.` + (queue.length ? ` ${queue.length} finished ${queue.length === 1 ? 'mark waits' : 'marks wait'} on this device and will be sent later.` : '') : '';
  $('warn').hidden = !w; $('warntext').textContent = w;
}
let gen = 0;                                     // counts own changes, so that an older answer never replaces a newer one
function take(s) { gen++; S = s; put('plan', s) }
async function refresh() {
  if (busy || document.hidden) return;
  try {
    if (!F) { F = await api('/api/floor'); put('floor', F) }
    const g = gen, s = await api('/api/plan'); live(true); const had = !!S; if (g !== gen) return; if (s) take(s); setup(); if (s || !had) render(); flush();
  } catch (e) { if (e.status === 401) return dead(e.message); live(false); if (S && F) { setup(); render() } else $('load').textContent = 'No connection. Trying again.' }
}
function dead(m) { try { ['plan', 'floor', 'queue', 'seen'].forEach(k => localStorage.removeItem(mem(k))) } catch {} $('main').hidden = $('printsec').hidden = true; $('load').hidden = false; $('load').textContent = m; $('stattext').textContent = ''; clearInterval(timer) }
// One change. The same id is used for each try, so a change is never done twice.
async function change(op, args, silent) {
  const body = { op, args, request_id: uid() }; busy++; document.body.style.cursor = 'progress';
  try {
    for (let i = 0; ; i++) {
      try { const s = await api('/api/change', body); live(true); etag = ''; take(s); render(); return s }
      catch (e) { if (e.status === 401) { dead(e.message); throw e } if (e.net && i < 3) { await new Promise(r => setTimeout(r, 700 * 2 ** i)); continue } throw e }
    }
  } catch (e) { if (e.net) live(false); if (!silent) toast(e.net ? 'Not saved, because there is no connection. Try again.' : e.message, 1); throw e }
  finally { busy--; document.body.style.cursor = '' }
}
// "Finished" also works without a connection. The marks wait here until they are sent.
async function mark(b, yes) {
  queue = queue.filter(x => x.args.bay !== b); queue.push({ op: yes ? 'done' : 'undone', args: { bay: b }, request_id: uid() }); put('queue', queue); render(); flush();
}
async function flush() {
  if (sending || !queue.length) return; sending = true; status();
  while (queue.length) {
    const x = queue[0];
    try { const s = await api('/api/change', x); etag = ''; take(s); live(true) }
    catch (e) { if (e.net) { live(false); break } if (e.status === 401) { dead(e.message); break } toast(e.message, 1) }
    queue = queue.filter(y => y.request_id !== x.request_id); put('queue', queue);
  }
  sending = false; status(); if (S && F) render();
}
function setup() { if (R) return; R = F.R; B = F.B; bays = Object.keys(B); roomBays = {}; bays.forEach(b => B[b].r.forEach(r => (roomBays[r] ??= []).push(b))) }

// ---------- facts about the plan
const A = () => S.plan, on = d => bays.filter(b => A()[b] === d), load = d => on(d).reduce((s, b) => s + B[b].q, 0), last = () => Math.max(...bays.map(b => A()[b]));
const cap = d => S.caps[Math.min(4, Math.floor((d - 1) / 5))];
const isDone = b => { const x = queue.find(x => x.args.bay === b); return x ? x.op === 'done' : b in S.done };
const dt = iso => { const [y, m, d] = iso.split('-').map(Number); return new Date(y, m - 1, d) };
const fd = (iso, o = { weekday: 'short', month: 'short', day: 'numeric' }) => iso < '2010' ? 'Day ' + (S.dates.indexOf(iso) + 1 || '') : dt(iso).toLocaleDateString('en-US', o);
const fmt = (n, o) => S.start && S.dates[n - 1] ? fd(S.dates[n - 1], o) : 'Day ' + n;      // no start date yet: Day 1, Day 2
const LONG = { weekday: 'long', month: 'long', day: 'numeric' }, long = n => fmt(n, LONG), when = n => n ? fmt(n) : 'the waiting list';
const isToday = n => S.started && S.workday && n === S.today;
const hits = (r, d) => { const i = S.dates[d - 1]; return i && S.blocks.some(x => x.room === r && (x.dates.includes(i) || (x.from && i >= x.from))) };
const rn = r => R[r][4] || r, rfull = r => [R[r][5], R[r][4] ? r.replace('-', '\u2011') : ''].filter(Boolean).join(', ');
const names = b => { const l = B[b].r.map(rn); return (new Set(l).size < l.length ? B[b].r : l).join(', ') };
const about = b => [...new Set(B[b].r.map(r => [R[r][4], R[r][5]].filter(Boolean).join(' ')))].filter(Boolean).join('; ');
const roomDays = r => [...new Set(roomBays[r].filter(b => !isDone(b)).map(b => A()[b]).filter(Boolean))].sort((a, b) => a - b);
const roomDone = r => roomBays[r].every(isDone);
const dayDone = (r, d) => { const x = roomBays[r].filter(b => A()[b] === d); return x.length ? x.every(isDone) : roomDone(r) };   // finished for this day
const sum = bs => { const t = {}; bs.forEach(b => Object.entries(B[b].p).forEach(([k, v]) => t[k] = (t[k] || 0) + v)); return t };
const plist = p => types.filter(k => p[k]).map(k => `<b>${p[k]}</b> x ${k}`).join(', ');
const pos = b => { const [k, i, v] = B[b].l; return k === 'M' ? [v, 0] : [LX[i], k === 'N' ? v : -v] };
const route = bs => [...bs].sort((a, b) => pos(b)[0] - pos(a)[0] || pos(a)[1] - pos(b)[1]);
const dayRooms = d => { const o = []; route(on(d)).forEach(b => B[b].r.forEach(r => o.includes(r) || o.push(r))); return o };
const blockText = x => x.from ? 'From ' + fd(x.from) + ' until released' : x.dates.map(d => fd(d)).join(', ');
const pl = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;

// ---------- map
const SHAPE = [['M', 1183, 320], ['H', 1255], ['V', 503], ['H', 1467], ['V', 630], ['H', 1205], ['V', 668], ['H', 1183], ['V', 630], ['H', 812], ['V', 668], ['H', 795], ['V', 630], ['H', 425], ['V', 668], ['H', 407], ['V', 630], ['H', 194], ['V', 503], ['H', 407], ['V', 320], ['H', 474], ['V', 503], ['H', 795], ['V', 320], ['H', 862], ['V', 503], ['H', 1183]];
// The part of the floor with the rooms of one day
function area(d, next = []) {
  const rs = [...on(d), ...next].flatMap(b => B[b].r); if (!rs.length) return null; let x0 = 1e4, x1 = 0, y0 = 556, y1 = 590;
  rs.forEach(r => { const a = R[r]; x0 = Math.min(x0, a[0]); x1 = Math.max(x1, a[1]); y0 = Math.min(y0, a[2]); y1 = Math.max(y1, a[3]) }); return { x0: x0 - 30, y0: y0 - 20, w: x1 - x0 + 60, h: y1 - y0 + 40 };
}
// kind: 'zoom' the day's rooms, 'full' the whole floor with stairs and elevators, 'near' the close-up below the whole floor
function drawMap(svg, d, { kind = 'zoom', routeOn = false, paper = false, next = [] } = {}) {
  const bs = on(d), rs = new Set(bs.flatMap(b => B[b].r)), nx = new Map, full = kind === 'full'; next.forEach((b, i) => B[b].r.forEach(r => rs.has(r) || nx.has(r) || nx.set(r, i)));
  const cw = svg.parentElement.clientWidth || 736, k = full && !paper && cw < 640 ? 1.9 : 1, Y = y => 308 + (y - 308) * k, z = area(d, next); let vb = [180, 308, 1300, 372], w, h;
  if (full) { vb = [172, 296, 1318, (668 - 308) * k + 12 + (k > 1 ? 78 : 52)]; if (!paper) svg.style.height = cw * vb[3] / vb[2] + 'px' }
  else if (kind === 'near' && z) {
    let sc = Math.min(paper ? 140 / z.h : (cw < 640 ? 230 : 330) / z.h, 4); if (!paper) sc = Math.max(sc, 1.35); w = Math.max(z.w, cw / sc); h = z.h; vb = [Math.max(170, Math.min(1490 - w, z.x0 + (z.w - w) / 2)), z.y0, w, h];
    if (w > 1320) vb[0] = 830 - w / 2; if (!paper) { svg.style.width = w * sc + 'px'; svg.style.height = h * sc + 'px' }
  } else if (kind === 'zoom' && z) {
    const asp = (svg.clientWidth || 1100) / (svg.clientHeight || 400); w = Math.max(z.w, 110 + (svg.clientWidth || 1100) * .2); h = Math.max(z.h, w / asp); w = Math.max(w, h * asp); if (w > 1300) { w = 1300; h = w / asp }
    vb = [Math.max(170, Math.min(1490 - w, z.x0 + (z.w - w) / 2)), z.y0 + (z.h - h) / 2, w, h];
  }
  const OUT = SHAPE.map(p => p[0] + (p[0] === 'M' ? p[1] + ' ' + Y(p[2]) : p[0] === 'V' ? Y(p[1]) : p[1])).join('') + 'Z';
  svg.setAttribute('viewBox', vb.map(v => v.toFixed(1)).join(' ')); const px = (paper ? 736 : svg.clientWidth || cw) / vb[2], lab = !full && px > 1.2;
  const C = paper ? { f: '#fff', w: '#777', on: '#000', onx: '#fff', t: '#444', l: '#000' } : { f: 'var(--floor)', w: 'var(--wall)', on: 'var(--on)', onx: 'var(--onx)', t: 'var(--mut)', l: '#007a8b' }, hx = 'hx' + (paper ? 1 : 0);
  let o = `<defs><pattern id="${hx}" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="5" height="5" fill="#fff"/><rect width="2.4" height="5" fill="#c93316"/></pattern></defs><path d="${OUT}" fill="${C.f}" stroke="${C.w}" stroke-width="2"/>`;
  for (const r in R) {
    const [x0, x1, a0, a1, hn] = R[r], y0 = Y(a0), y1 = Y(a1), w = x1 - x0, h = y1 - y0, act = rs.has(r), bl = hits(r, d), dn = dayDone(r, d), cx = (x0 + x1) / 2, cy = (y0 + y1) / 2, sug = nx.has(r);
    const fill = bl ? `url(#${hx})` : dn ? (paper ? '#ddd' : '#7cc4cd') : act ? C.on : sug ? '#ffd400' : C.f, tc = bl ? '#8a1d08' : dn ? '#073c44' : act ? C.onx : sug ? '#0c1011' : C.t;
    const tx = view === 'hospital' && hn && !paper ? hn : r.replace('RM-', '').replace('COR-', 'C'), rot = h > w * 1.4 && tx.length > 3 && w < 24, fs = Math.min(8.5, rot ? w * .62 : (w - 2) / (tx.length * .58), h * .7);
    o += `<g ${paper ? '' : `class="rm" tabindex="${act || sug ? 0 : -1}" role="button" data-r="${r}"`}><title>${esc(rn(r) + ' ' + rfull(r))}</title><rect x="${x0}" y="${y0}" width="${w}" height="${h}" fill="${fill}" stroke="${C.w}" stroke-width=".8"/>${lab ? `<text x="${cx}" y="${cy}" font-size="${fs.toFixed(1)}" fill="${tc}" ${bl ? 'stroke="#fff" stroke-width="2.2" paint-order="stroke"' : ''} ${rot ? `transform="rotate(-90 ${cx} ${cy})"` : ''}>${esc(tx)}</text>` : ''}</g>`;
  }
  if (lab) o += [[1230, 540, 'Elevators 4 to 6'], [837, 519, 'Elevators 7 to 9'], [449, 519, 'Elevators 11, 12']].map(e => `<text x="${e[0]}" y="${e[1]}" font-size="5" fill="${C.t}">${e[2]}</text>`).join('');
  if (full) {
    const fs = Math.max(13, Math.min(30, 12 / px)), t = (x, y, s, a = 'middle') => `<text x="${x}" y="${y}" font-size="${fs}" style="text-anchor:${a}" fill="${paper ? '#000' : '#fff'}">${s}</text>`;
    o += t(416, Y(668) + fs * 1.5, 'Stair 4') + t(803, Y(668) + fs * 1.5, 'Stair 5') + t(1194, Y(668) + fs * 1.5, 'Stair 6') + t(1467, Y(630) + fs * .9, 'Stair 7', 'end') + t(194, Y(630) + fs * .9, 'Stair 3', 'start');
    o += t(1263, Y(503) - fs * .8, k > 1 ? 'Elev. 4-6' : 'Elevators 4 to 6', 'start') + t(870, Y(503) - fs * .8, k > 1 ? 'Elev. 7-9' : 'Elevators 7 to 9', 'start') + t(482, Y(503) - fs * .8, k > 1 ? 'Elev. 11, 12' : 'Elevators 11, 12', 'start');
  }
  const rr = full ? Math.max(11, Math.min(26, (k > 1 ? 9 : 12) / px)) : Math.max(5, Math.min(11, 13 / px)), used = [];
  const at = b => { const [k, i, v] = B[b].l, c = B[b].r.reduce((s, r) => s + (R[r][0] + R[r][1]) / 2, 0) / B[b].r.length; return k === 'M' ? [v > 1180 && v < 1210 ? c : v, 572, 0] : [LX[i], k === 'N' ? 572 - v : 552 + v, 1] }, fit = a => [a[0], Y(a[1]), a[2]];
  const dot = (a, t, f, c, s) => { let [x, y] = a; while (used.some(q => Math.hypot(q[0] - x, q[1] - y) < rr * 2)) x += a[2] ? rr * 2.1 : -rr * 2.1; used.push([x, y]); return `<circle cx="${x}" cy="${y}" r="${rr}" fill="${f}" stroke="${s}" stroke-width="${rr * .16}"/><text x="${x}" y="${y}" font-size="${rr * 1.25}" fill="${c}">${t}</text>` };
  if (routeOn) {
    const st = route(bs).map(at).map(fit); let p = ''; st.forEach((a, i) => { if (!i) p = `M${a[0]} ${a[1]}`; else { const z = st[i - 1]; p += z[0] === a[0] ? `V${a[1]}` : `V${Y(572)}H${a[0]}V${a[1]}` } });
    o += `<path d="${p}" fill="none" stroke="${C.l}" stroke-width="${(rr * .45).toFixed(1)}" stroke-linejoin="round"/>` + st.map((a, i) => dot(a, i + 1, paper ? '#fff' : '#007a8b', paper ? '#000' : '#fff', paper ? '#000' : '#fff')).join('');
  }
  o += next.map((b, i) => dot(fit(at(b)), 'ABCD'[i], '#ffd400', '#0c1011', '#0c1011')).join(''); svg.innerHTML = o;
}
const nextOn = () => view === 'installer' && isToday(day) && (showNext || allDone()) ? S.next.map(x => x.bay).filter(b => !isDone(b)) : [];
const allDone = () => on(S.today).length > 0 && on(S.today).every(isDone);

// ---------- screens
function render() {
  if (!S || !F) return; const L = last(); if (framed && lastToday !== S.today) { lastToday = S.today; day = null } day = Math.max(1, Math.min(day ?? S.today, L)); $('load').hidden = true; $('demo').hidden = !S.test || framed; $('demoday').textContent = fd(S.date, LONG);
  $('main').hidden = print; $('printsec').hidden = !print; status(); if (print) return paper();
  const st = $('strip'), sl = st.scrollLeft; st.innerHTML = Array.from({ length: L }, (_, i) => i + 1).filter(n => view === 'inovues' || n >= S.today || n === day).map(n => `<button data-day="${n}" aria-pressed="${n === day}"><small>${isToday(n) ? 'Today' : S.start ? fmt(n, { weekday: 'long' }) : n < S.today ? 'Over' : 'Work day'}</small><b>${fmt(n, { month: 'short', day: 'numeric' })}</b><small>${on(n).length ? (view === 'hospital' ? pl(dayRooms(n).length, 'room') : pl(load(n), 'panel')) : 'No work'}</small></button>`).join(''); st.scrollLeft = sl;
  const nx = nextOn();
  $('keys').innerHTML = [['var(--on)', view === 'hospital' ? 'Crew works here' : 'Work this day'], ...(nx.length ? [['#ffd400', 'Next rooms']] : []), ['repeating-linear-gradient(45deg,#c93316 0 3px,#fff 3px 6px)', 'Blocked'], ['#7cc4cd', 'Finished'], ['var(--floor)', 'Other rooms']].map(k => `<span><i style="background:${k[0]}"></i>${k[1]}</span>`).join('');
  $('zoom').textContent = whole ? 'Zoom to this day' : 'Show whole floor';
  const f = document.activeElement, id = f?.id, sel = id && f.selectionStart !== undefined ? [id, /date|number/.test(f.type) ? null : f.selectionStart, f.value] : null;
  ({ hospital, installer, inovues })[view](); maps(nx);
  if (sel && $(sel[0]) && $(sel[0]) !== document.activeElement) { $(sel[0]).value = sel[2]; $(sel[0]).focus({ preventScroll: true }); if (sel[1] != null) $(sel[0]).setSelectionRange(sel[1], sel[1]) }
}
let nearDay = null;
function maps(nx) {
  const crew = view === 'installer', z = area(day, nx); $('zoom').hidden = crew; $('nearbox').hidden = !crew || !z; $('map').classList.toggle('full', crew);
  if (!crew) return drawMap($('map'), day, { kind: whole ? 'whole' : 'zoom', routeOn: view !== 'hospital', next: nx });
  drawMap($('map'), day, { kind: 'full', routeOn: true, next: nx }); if (!z) return;
  drawMap($('near'), day, { kind: 'near', routeOn: true, next: nx }); const key = day + ':' + nx.length, box = $('near').parentElement; if (nearDay !== key) { nearDay = key; box.scrollLeft = box.scrollWidth }   // stop 1 is on the right
}
const title = n => isToday(n) ? 'Today, ' + fmt(n, { month: 'long', day: 'numeric' }) : long(n);
function hospital() {
  const rs = dayRooms(day), extra = new Set(on(day).filter(b => S.pulled[b] && isToday(day)).flatMap(b => B[b].r)); $('lead').innerHTML = ''; $('act').innerHTML = '';
  $('ttl').textContent = title(day) + (S.start ? '' : ` of ${last()}`); $('sub').textContent = rs.length ? `The crew works in ${pl(rs.length, 'room')}. Tap a room to block it.` : 'No work is planned on this day.';
  $('cols').innerHTML = `<div><h2>Rooms for this day</h2><div style="margin-top:12px">${rs.map(r => { const dn = dayDone(r, day), more = dn ? roomDays(r) : []; return `<div class="row ${dn ? 'is' : ''}"><b>${esc(rn(r))}</b><span>${esc(rfull(r) || ' ')}${extra.has(r) ? '<em class="tag" style="font-style:normal">Added today</em>' : ''}</span>${dn ? `<small style="text-align:right">Finished${more.length ? '<br>More work ' + more.map(n => fmt(n)).join(', ') : ''}</small>` : `<button data-block="${r}" data-d="${day}">Block</button>`}</div>` }).join('') || '<p class="mut">Select another day.</p>'}</div></div>
  <div><h2>Block a room in advance</h2><input id="find" autocomplete="off" placeholder="Room number or name" aria-label="Find a room" style="width:100%;margin-top:12px" value="${esc(q)}"><div id="found"></div>
  <h2 style="margin-top:32px">Blocked rooms</h2><div style="margin-top:12px">${S.blocks.filter(x => x.from || x.dates.some(d => d >= S.date)).map(x => `<div class="row"><b>${esc(rn(x.room))}</b><span>${esc(blockText(x))}<small>Work planned: ${roomDays(x.room).map(d => fmt(d)).join(', ') || (roomDone(x.room) ? 'finished' : 'waits for release')}</small></span><button data-free="${x.id}">Release</button></div>`).join('') || '<p class="mut">No rooms are blocked.</p>'}</div></div>`; found();
}
function found() { const e = $('found'); if (!e) return; const t = q.trim().toLowerCase(); e.innerHTML = !t ? '' : Object.keys(R).filter(r => (r + ' ' + r.replace('-', ' ') + ' ' + R[r][4] + ' ' + R[r][5]).toLowerCase().includes(t)).slice(0, 8).map(r => { const d = roomDays(r); return `<div class="row"><b>${esc(rn(r))}</b><span>${esc(rfull(r) || ' ')}<small>${d.length ? 'Planned ' + d.map(n => fmt(n)).join(', ') : roomDone(r) ? 'Finished' : 'Waits for release'}</small></span>${d.length ? `<button data-block="${r}" data-d="${d[0]}">Block</button>` : ''}</div>` }).join('') || '<p class="mut" style="margin-top:12px">No room found.</p>' }
const stop = (b, n, btn, cls = '', tag = '') => `<div class="stop ${cls}"><span class="n">${n}</span><div><h3>${B[b].r.join(', ')}${tag}</h3><p class="mut">Bay ${b}. ${esc(about(b))}</p></div><div class="q">${B[b].q}<small>panels</small></div><div class="x"><span style="flex:1 1 100%">${plist(B[b].p)}</span>${btn}</div></div>`;
function installer() {
  const bs = route(on(day)), t = sum(bs), now = isToday(day), nx = nextOn(), fin = allDone(), canNext = now && S.next.length;
  $('ttl').textContent = (now ? 'Today: ' : '') + (bs.length ? `${pl(load(day), 'panel')}, ${pl(bs.length, 'stop')}` : 'No work on this day'); $('sub').textContent = (S.start ? `${long(day)}, day ${day} of ${last()}` : `Day ${day} of ${last()}`) + (S.started && !S.workday && day === S.today ? '. This is the next work day.' : '');
  $('act').innerHTML = `${bs.length ? '<button class="go" id="pbtn">Print sheet</button>' : ''}${canNext && !fin ? `<button id="nbtn">${showNext ? 'Hide next rooms' : 'Finished early? Next rooms'}</button>` : ''}`;
  const open = S.open.filter(b => !isDone(b));
  $('lead').innerHTML = `${open.length ? `<div class="open"><h2>Not marked as finished on an earlier day</h2><p style="margin:6px 0 10px">Is this work finished?</p>${route(open).map(b => `<div class="row"><b>Bay ${b}</b><span>${B[b].r.join(', ')}<small>${fmt(A()[b])}, ${B[b].q} panels</small></span><span class="act"><button class="go" data-done="${b}">Finished</button><button data-carry="${b}">Not finished</button></span></div>`).join('')}</div>` : ''}
  ${nx.length ? `<div class="next"><h2>${fin ? 'Today is finished. These rooms are next' : 'Next rooms, if you finish early'}</h2><p class="mut" style="margin-top:4px">These rooms are nearest and not blocked. Ask the hospital staff before you enter.</p><div class="ng">${S.next.filter(x => nx.includes(x.bay)).map((x, i) => stop(x.bay, 'ABCD'[i], `<span class="mut" style="flex:1 1 100%">${x.from ? 'Planned for ' + fmt(x.from) : 'Was waiting for access'}${x.over ? `. This is ${x.over} above today's limit of ${cap(S.today)}.` : '.'}</span><button class="go" data-pull="${x.bay}">Do this next</button>`)).join('')}</div></div>` : ''}
  ${bs.length ? `<h2>Bring up ${now ? 'this morning' : 'for this day'}</h2><div class="bring" style="padding-bottom:22px">${types.filter(k => t[k]).map(k => `<div><span>${k}</span><b>${t[k]}</b></div>`).join('')}</div>` : ''}`;
  $('cols').innerHTML = `<div><h2>Rooms in walking order</h2><div style="margin-top:14px">${bs.map((b, i) => stop(b, i + 1, now ? `<button data-${isDone(b) ? 'undone' : 'done'}="${b}" class="${isDone(b) ? '' : 'go'}">${isDone(b) ? 'Undo finished' : 'Finished'}</button>${isDone(b) ? '' : `<button class="red" data-shut="${b}">Room is closed</button>${S.pulled[b] ? `<button data-putback="${b}">Take out of today</button>` : ''}`}` : '', isDone(b) ? 'done' : '', S.pulled[b] ? '<em class="tag" style="font-style:normal">Added</em>' : '')).join('') || '<p class="mut">No work on this day.</p>'}</div></div><div>${changes()}</div>`;
}
function changes() {
  const l = (S.log || []).filter(x => x.kind !== 'test' && !x.undone && x.moves.some(m => m.from === day || m.to === day)).slice(0, 6), li = (x, k, t, f = () => '') => x.moves.filter(m => m[k] === day).map(m => `<div><b>${t}:</b> ${B[m.bay].r.join(', ')}${f(m)}</div>`).join('');
  return '<h2 style="margin-bottom:12px">Changes to this day</h2>' + (l.map(x => `<div class="log">${li(x, 'to', 'Added')}${li(x, 'from', 'Removed', m => ', now ' + when(m.to))}<small>${esc(x.note)}. Changed ${clock(x.at)}</small></div>`).join('') || '<p class="mut">No changes.</p>');
}
const clock = t => new Date(t).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
function inovues() {
  const L = last(), dn = bays.filter(isDone).reduce((s, b) => s + B[b].q, 0), mx = Math.max(...S.caps, ...Array.from({ length: L }, (_, i) => load(i + 1))), w = on(0), open = S.open.filter(b => !isDone(b)), undo = S.log.find(x => x.kind === 'plan' && !x.undone); $('lead').innerHTML = '';
  $('ttl').textContent = S.start ? `Finish on ${fmt(L, { month: 'long', day: 'numeric' })}` : `${L} work days`; $('sub').textContent = `${long(day)}: ${load(day)} of ${cap(day)} panels`; $('act').innerHTML = undo ? `<button id="undo" data-rev="${undo.revision}">Undo last change</button>` : '';
  $('cols').innerHTML = `<div>${S.start ? '' : '<div class="note" style="margin:0 0 24px"><b>No start date yet.</b> The plan counts days: Day 1, Day 2. When you set the date, the blocked days change to real dates.</div>'}<div class="big"><div><b>${dn}</b>of ${S.total.toLocaleString('en-US')} panels finished</div><div><b>${L}</b>work days</div><div><b>${S.blocks.filter(x => x.from || x.dates.some(d => d >= S.date)).length}</b>rooms blocked now or later</div></div>
  ${open.length ? `<div class="open"><b>Not marked as finished on an earlier day</b>${open.map(b => `<div class="row"><b>Bay ${b}</b><span>${B[b].r.join(', ')}<small>${fmt(A()[b])}</small></span><span class="act"><button class="go" data-done="${b}">Finished</button><button data-carry="${b}">Not finished</button></span></div>`).join('')}</div>` : ''}
  ${w.length ? `<div class="note" style="margin:0 0 24px"><b>Waiting for access: ${pl(w.reduce((s, b) => s + B[b].q, 0), 'panel')}</b><br>${w.map(b => B[b].r.join(', ')).join('; ')}</div>` : ''}
  <h2>All days</h2><div style="margin-top:12px">${Array.from({ length: L }, (_, i) => i + 1).map(n => `<button class="pl ${isToday(n) ? 't' : ''}" data-day="${n}"><b>${fmt(n)}</b><span class="bar"><i style="width:${load(n) / mx * 100}%"></i></span><span class="r">${load(n)} of ${cap(n)}</span><small>${esc(dayRooms(n).join(', ') || 'No work')}</small></button>`).join('')}</div></div>
  <div><h2>Panel limit per day</h2><div class="caps">${S.caps.map((c, i) => `<div><label for="cap${i}">${i < 4 ? 'Week ' + (i + 1) : 'Week 5+'}</label><input id="cap${i}" type="number" inputmode="numeric" min="25" max="200" value="${c}"></div>`).join('')}</div><div class="act" style="margin-top:10px"><button id="limits">Apply limits</button><button id="tighten">Make the plan shorter</button></div>
  <h2 style="margin-top:28px">Start date</h2><label for="start" class="mut" style="font-size:14px;display:block;margin-top:6px">${dn ? 'Fixed, because work is finished already.' : 'Day 1. Weekends are not work days.'}</label><div class="act" style="margin-top:6px"><input id="start" type="date" value="${S.start || ''}" ${dn ? 'disabled' : ''}>${dn ? '' : `<button id="setstart">Set</button>${S.start ? '<button id="nostart">Remove date</button>' : ''}`}</div>
  ${S.start ? '' : '<!--'}<h2 style="margin-top:28px">Days off</h2><div class="act" style="margin-top:8px"><input id="offdate" type="date" aria-label="Day off" min="${S.date}"><button id="addoff">Add</button></div>${S.off.map(d => `<div class="row" style="grid-template-columns:minmax(0,1fr) auto"><span>${fd(d, LONG)}</span>${d >= S.date ? `<button data-onday="${d}">Remove</button>` : ''}</div>`).join('')}${S.start ? '' : '-->'}
  <h2 style="margin-top:28px">Private links</h2><div class="links">${['hospital', 'installer'].map(r => `<div><b>${r === 'hospital' ? 'Hospital' : 'Installer'}</b><button data-copy="${r}">Copy</button><button data-newkey="${r}">New link</button><code>${location.origin}/${r}/${S.keys?.[r] || ''}</code></div>`).join('')}${S.showcase ? `<div><b>Showcase, all screens</b><a href="/showcase/${S.showcase}" target="_blank" rel="noopener" style="color:var(--tealt);font-weight:700">Open</a><code>${location.origin}/showcase/${S.showcase}</code></div>` : ''}</div>
  <h2 style="margin-top:28px">Backups</h2>${backup()}<h2 style="margin-top:28px">History</h2><div style="margin-top:12px">${S.log.map(x => `<div class="log" ${x.undone ? 'style="opacity:.55"' : ''}>${esc(x.note)}${x.undone ? ' (undone)' : ''}<small>${clock(x.at)}, version ${x.revision}${x.moves.length ? '<br>' + x.moves.slice(0, 12).map(m => `${B[m.bay].r.join(', ')}: ${when(m.from)} to ${when(m.to)}`).join('<br>') + (x.moves.length > 12 ? `<br>and ${x.moves.length - 12} more` : '') : '. No rooms moved'}</small>${x.revision < S.revision ? `<button data-back="${x.revision}" style="min-height:36px;padding:4px 10px;font-size:14px;margin-top:6px">Go back to this version</button>` : ''}</div>`).join('') || '<p class="mut">No changes yet.</p>'}</div></div>`;
}
function backup() {
  const b = S.backup || {}, old = !b.last || Date.now() - new Date(b.last.at) > 26 * 36e5, bad = !b.on || old;
  return `<p style="margin-top:8px${bad ? ';color:var(--red);font-weight:700' : ''}">${!b.on ? 'Automatic backups are not set up.' : !b.last ? 'No backup yet. The first one comes in a few minutes.' : `Last backup: ${clock(b.last.at)}, version ${b.last.revision}.${old ? ' This is too old.' : ''}`}${b.error ? ' The last try failed. The app tries again every 5 minutes.' : ''}</p>${b.on ? '<p class="mut" style="font-size:14px">Every day, and 30 minutes after a change.</p>' : ''}<div class="act" style="margin-top:10px">${b.on ? '<button id="backup">Back up now</button>' : ''}<button id="export">Download a copy</button></div>`;
}
function paper() {
  const bs = route(on(day)), t = sum(bs), u = types.filter(k => t[k]), P = $('paper'); P.classList.toggle('many', bs.length > 5);
  P.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:end;border-bottom:3px solid #000;padding-bottom:8px"><div><b>Woodhull Hospital, 5th floor. INOVUES SWR</b><h1>${long(day)}</h1></div><div style="text-align:right"><b style="font-size:30px;line-height:1">${pl(load(day), 'panel')}</b><div>Day ${day} of ${last()}, ${pl(bs.length, 'stop')}</div></div></div>
  <h2>1. Bring up</h2><table><tr><th class="l">Panel type</th>${u.map(k => `<th>${k}</th>`).join('')}<th>Total</th></tr><tr class="tot"><td class="l">Quantity</td>${u.map(k => `<td>${t[k]}</td>`).join('')}<td>${load(day)}</td></tr><tr><td class="l">Loaded</td>${u.map(() => '<td><span class="chk"></span></td>').join('')}<td></td></tr></table>
  <h2>2. Rooms in walking order</h2><table><tr><th>Stop</th><th class="l">Rooms</th>${u.map(k => `<th>${k}</th>`).join('')}<th>Total</th><th>Done</th></tr>${bs.map((b, i) => `<tr><td><b>${i + 1}</b></td><td class="l"><b>${B[b].r.join(', ')}</b>, bay ${b}<br>${esc(about(b))}</td>${u.map(k => `<td>${B[b].p[k] || ''}</td>`).join('')}<td><b>${B[b].q}</b></td><td>${isDone(b) ? 'Yes' : '<span class="chk"></span>'}</td></tr>`).join('')}</table>
  <h2>3. Map</h2><div><svg id="pmap" style="height:${bs.length > 5 ? 205 : 215}px"></svg></div>${bs.length < 4 && area(day).w < 700 && area(day).h < 190 ? '<div><svg id="pnear" style="height:140px"></svg></div>' : ''}<h2>Notes</h2><div class="ln"></div><div class="ln"></div><p style="margin-top:8px;font-size:12px">Plan version ${S.revision}, printed ${new Date().toLocaleString('en-US', { dateStyle: 'medium', timeStyle: 'short' })}. ${online ? '' : 'Printed without a connection. '}The plan can change during the day. The app has the newest plan.</p>`;
  drawMap($('pmap'), day, { kind: 'full', paper: true, routeOn: true }); if ($('pnear')) drawMap($('pnear'), day, { kind: 'near', paper: true, routeOn: true });
}

// ---------- block a room
let ask = 0;
function openBlock(room, d) { const n = Math.max(d, S.today); D = { room, base: n, dates: [S.dates[n - 1]], from: null, pick: 0, opts: null }; drawDlg(); if (!$('dlg').open) $('dlg').showModal(); load3() }
async function load3() {
  const my = ++ask; D.opts = null; D.err = ''; D.pick = 0; drawDlg(); if (!D.dates.length && !D.from) { D.opts = []; return drawDlg() }
  try { const o = await api('/api/options', { room: D.room, dates: D.dates, from: D.from }); if (my !== ask || !D) return; D.opts = o } catch (e) { if (my !== ask || !D) return; D.opts = []; D.err = e.net ? 'No connection. A room can be blocked only with a connection.' : e.message } drawDlg();
}
function drawDlg() {
  const o = D.opts, nm = b => view === 'hospital' ? names(b) : B[b].r.join(', '), sel = n => !D.from && D.dates.includes(S.dates[n - 1]);
  const mates = [...new Set(roomBays[D.room].filter(b => !isDone(b) && (D.from ? A()[b] >= S.today : sel(A()[b]))).flatMap(b => B[b].r))].filter(r => r !== D.room);
  const card = (x, i) => {
    if (!x.moves.length) return '<p class="note" style="margin:8px 0 0">The plan does not change. No work is planned in this room on these days.</p>';
    const d = x.day, into = x.moves.filter(m => m.to === d), out = x.moves.filter(m => m.from === d), rest = x.moves.length - into.length - out.length, up = types.filter(k => x.bring?.[k]).map(k => `${x.bring[k]} x ${k}`);
    return `<button class="opt" data-pick="${i}" aria-pressed="${i === D.pick}"><b>${into.length ? 'Crew works in ' + esc(into.map(m => nm(m.bay)).join(' and ')) + ' instead' : 'No replacement room on ' + fmt(d)}</b>${out.map(m => `<span style="display:block">${esc(nm(m.bay))} ${B[m.bay].r.length > 1 ? 'move' : 'moves'} to ${when(m.to)}</span>`).join('')}${rest ? `<span style="display:block">${pl(rest, 'more move')} to obey all limits and blocks</span>` : ''}${view === 'installer' ? `<span style="display:block">${up.length ? 'Also bring up: ' + up.join(', ') : 'You have all the panels upstairs.'}</span>` : ''}</button>`;
  };
  $('dlg').innerHTML = `<div class="dh"><div><h2>Block ${esc(rn(D.room))}</h2><div>${esc(rfull(D.room))}</div></div><button data-x>Close</button></div><div class="db"><div><b>Which days is the room not available?</b><div class="chips">${Array.from({ length: 10 }, (_, i) => D.base + i).filter(n => S.dates[n - 1]).map(n => `<button data-dd="${n}" aria-pressed="${sel(n)}">${isToday(n) ? 'Today' : fmt(n)}</button>`).join('')}<button data-open aria-pressed="${!!D.from}">From today until released</button></div></div>
  ${mates.length ? `<p class="mut">${esc(mates.map(view === 'hospital' ? rn : r => r).join(', '))} ${mates.length === 1 ? 'moves' : 'move'} too, because the crew installs these windows together.</p>` : ''}
  <div><b>${o && o.length > 1 ? 'Select the alternative room' : 'What changes'}</b>${D.err ? `<p style="margin-top:8px;color:var(--red);font-weight:700">${esc(D.err)}</p>` : !o ? '<p class="mut" style="margin-top:8px">Calculating</p>' : o.map(card).join('') || '<p class="mut" style="margin-top:8px">Select at least one day.</p>'}</div><button class="go" data-ok ${o?.length && !D.saving ? '' : 'disabled'}>${D.saving ? 'Saving' : 'Block room and update the plan'}</button></div>`;
}
function confirmBox(title, text, yes, fn) { D = null; $('dlg').innerHTML = `<div class="dh"><h2>${title}</h2><button data-x>Close</button></div><div class="db"><p>${text}</p><button class="go" id="yes">${yes}</button></div>`; $('dlg').showModal(); $('yes').onclick = () => { $('dlg').close(); fn() } }
let tt; const toast = (m, bad) => { $('toast').textContent = m; $('toast').hidden = false; clearTimeout(tt); tt = setTimeout(() => $('toast').hidden = true, bad ? 7000 : 4200) };
const act = (op, args, msg) => change(op, args).then(s => (toast(typeof msg === 'function' ? msg(s) : msg), s)).catch(() => refresh());

// ---------- buttons
document.addEventListener('click', async e => {
  const t = e.target.closest('button,[data-r]'); if (!t || t.disabled) return; const d = t.dataset;
  if (d.day) { day = +d.day; whole = false; render(); if (t.classList.contains('pl')) $('days-sec').scrollIntoView(); return }
  if (d.r) { if (roomDone(d.r)) return toast(rn(d.r) + ' is finished'); const n = roomDays(d.r); if (!n.length) return toast(rn(d.r) + ' waits for release'); if (view === 'hospital') return openBlock(d.r, on(day).some(b => !isDone(b) && B[b].r.includes(d.r)) && day >= S.today ? day : n[0]); return toast(d.r + ': ' + n.map(x => fmt(x)).join(', ')) }
  if (d.block) return openBlock(d.block, +d.d);
  if (d.shut) { const rs = B[d.shut].r; if (rs.length === 1) return openBlock(rs[0], day); D = null; $('dlg').innerHTML = `<div class="dh"><h2>Which room is closed?</h2><button data-x>Close</button></div><div class="db">${rs.map(r => `<button data-shut1="${r}">${r}${R[r][4] ? ', ' + R[r][4] : ''}</button>`).join('')}</div>`; return $('dlg').showModal() }
  if (d.shut1) return openBlock(d.shut1, day);
  if (d.done) return mark(d.done, true); if (d.undone) return mark(d.undone, false);
  if (d.carry) return act('carry', { bay: d.carry }, s => 'New day: ' + when(s.plan[d.carry]));
  if (d.pull) { t.disabled = true; return act('pull', { bay: d.pull }, 'Added to today. The hospital sees it too.') }
  if (d.putback) return act('putback', { bay: d.putback }, s => 'Planned for ' + when(s.plan[d.putback]));
  if (d.free) { t.disabled = true; const x = S.blocks.find(b => b.id == d.free); return act('release', { id: +d.free }, rn(x.room) + ' is released.') }
  if ('x' in d) { D = null; return $('dlg').close() }
  if (d.dd) { const i = S.dates[d.dd - 1]; if (D.from) { D.from = null; D.dates = [i] } else D.dates = D.dates.includes(i) ? D.dates.filter(x => x !== i) : [...D.dates, i].sort(); return load3() }
  if ('open' in d) { D.from = D.from ? null : S.date; D.dates = D.from ? [] : [S.dates[D.base - 1]]; return load3() }
  if (d.pick) { D.pick = +d.pick; return drawDlg() }
  if ('ok' in d) { const o = D.opts[D.pick]; D.saving = true; drawDlg(); try { await change('block', { room: D.room, dates: D.dates, from: D.from, option: o.id }); D = null; $('dlg').close(); q = ''; render(); toast(o.moves.length ? 'Room blocked. The plan is updated for everyone.' : 'Room blocked. The plan did not change.') } catch (x) { if (D) { D.saving = false; if (x.code === 'conflict') { await refresh(); if (D) load3() } else drawDlg() } } return }
  if (d.onday) return act('dayoff', { date: d.onday, off: false }, 'This is a work day again.');
  if (d.copy) { const u = `${location.origin}/${d.copy}/${S.keys[d.copy]}`; try { await navigator.clipboard.writeText(u); toast('Link copied.') } catch { toast('Copy the link by hand.') } return }
  if (d.newkey) return confirmBox('Make a new link?', `The old ${d.newkey} link stops working immediately.`, 'Make a new link', async () => { try { take(await api('/api/link/' + d.newkey, {})); render(); toast('New link is ready.') } catch (x) { toast(x.message, 1) } });
  if (d.back) return confirmBox(`Go back to version ${d.back}?`, 'Finished work stays finished. You can undo this.', 'Go back', () => act('restore', { revision: +d.back }, 'The earlier plan is active.'));
  switch (t.id) {
    case 'zoom': whole = !whole; return render(); case 'pbtn': print = true; render(); return scrollTo(0, 0); case 'pgo': return window.print(); case 'pback': print = false; return render();
    case 'nbtn': showNext = !showNext; return render(); case 'undo': return act('undo', { revision: +d.rev }, 'The last change is undone.');
    case 'limits': return act('limits', { caps: [0, 1, 2, 3, 4].map(i => $('cap' + i).value) }, 'The limits are saved.'); case 'tighten': return act('tighten', {}, s => 'The plan is shorter now.');
    case 'nostart': return act('start', { date: null }, 'The plan counts days now.');
    case 'setstart': return $('start').value ? act('start', { date: $('start').value }, 'The start date is saved.') : toast('Select a date.'); case 'addoff': return $('offdate').value ? act('dayoff', { date: $('offdate').value, off: true }, 'The day off is saved.') : toast('Select a date.');
    case 'backup': t.disabled = true; try { take(await api('/api/backup', {}, 60000)); render(); toast('The backup is saved.') } catch (x) { toast(x.message, 1); render() } return;
    case 'export': try { const j = await api('/api/export', undefined, 30000), a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([JSON.stringify(j, null, 1)], { type: 'application/json' })); a.download = `woodhull-plan-${S.date}-v${S.revision}.json`; a.click() } catch (x) { toast(x.message, 1) } return;
    case 'dreset': day = null; showNext = false; return act('reset', {}, 'The test copy started again.');
    case 'dnext': case 'dprev': { const x = dt(S.date); do x.setDate(x.getDate() + (t.id === 'dnext' ? 1 : -1)); while (x.getDay() % 6 === 0); const p = n => String(n).padStart(2, '0'); day = null; showNext = false; return act('pretend', { date: `${x.getFullYear()}-${p(x.getMonth() + 1)}-${p(x.getDate())}` }, 'Test date changed.') }
  }
});
document.addEventListener('keydown', e => { if ((e.key === 'Enter' || e.key === ' ') && e.target.dataset?.r) { e.preventDefault(); e.target.dispatchEvent(new MouseEvent('click', { bubbles: true })) } });
document.addEventListener('input', e => { if (e.target.id === 'find') { q = e.target.value; found() } });
$('dlg').addEventListener('close', () => { D = null });
let rw = innerWidth; addEventListener('resize', () => { if (innerWidth !== rw) { rw = innerWidth; if (S && F && !print) render() } });
const editing = () => /^(cap\d|start|offdate)$/.test(document.activeElement?.id || '');
const tick = () => { if (!$('dlg').open && !editing()) refresh() };
const timer = setInterval(tick, framed ? 3000 : 15000); addEventListener('online', refresh); addEventListener('offline', () => live(false)); addEventListener('focus', tick); document.addEventListener('visibilitychange', tick);
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
document.title = { hospital: 'Hospital', installer: 'Installer', inovues: 'INOVUES' }[view] + ', Woodhull 5th floor';
if (location.hash === '#print') print = true;
if (S && F) { setup(); render() } refresh();
}
