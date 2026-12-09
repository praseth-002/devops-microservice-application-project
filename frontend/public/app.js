/* Study Room Booking frontend.
 * Talks to the backends through /api (Nginx locally, Vercel rewrites online; see docs/CONTRACT.md).
 * Every request sends an X-Correlation-ID, and errors show it so a failed request can be found in Loki.
 */
'use strict';

const API = '/api';
const REQUEST_TIMEOUT_MS = 100000; // a sleeping Render service can take ~1 minute to wake
const WAKE_NOTICE_AFTER_MS = 5000;
const MON = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];

const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const iso = d => `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;
const parseIso = s => { const [y, m, d] = s.split('-').map(Number); return new Date(y, m - 1, d); };
const longDate = s => parseIso(s).toLocaleDateString('en-US', {weekday:'long', day:'numeric', month:'long'});
const slotStart = (date, time) => { const d = parseIso(date); const [h, m] = time.split(':').map(Number); d.setHours(h, m || 0, 0, 0); return d; };
const isPast = (date, time) => slotStart(date, time) <= new Date();
const firstName = n => String(n || '').trim().split(/\s+/)[0] || 'there';

function nextDays(n) {
  return Array.from({length: n}, (_, i) => { const d = new Date(); d.setHours(0, 0, 0, 0); d.setDate(d.getDate() + i); return d; });
}

function newCorrelationId() {
  if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, c => {
    const r = Math.random() * 16 | 0; return (c === 'x' ? r : (r & 0x3 | 0x8)).toString(16);
  });
}

/* ---------------- API client ---------------- */

class ApiError extends Error {
  constructor(status, message, correlationId) { super(message); this.status = status; this.correlationId = correlationId; }
}

let slowRequests = 0;
function setSlow(delta) { slowRequests += delta; $('wake').hidden = slowRequests <= 0; }

function friendlyMessage(status, detail) {
  if (status === 0) return 'Could not reach the server. Check your connection and try again.';
  if (status === 409 && /slot/i.test(detail)) return 'Slot not available. Someone else just booked this time.';
  if (status === 502 || status === 503 || status === 504) return 'A service is not responding right now. Please try again in a moment.';
  if (status >= 500) return 'Something went wrong on our side. Please try again.';
  return detail || `Request failed (${status}).`;
}

function detailOf(data) {
  if (!data) return '';
  if (typeof data.detail === 'string') return data.detail;
  if (Array.isArray(data.detail) && data.detail[0]) return data.detail[0].msg || '';
  return '';
}

async function api(method, path, body) {
  const cid = newCorrelationId();
  const ctrl = new AbortController();
  const abort = setTimeout(() => ctrl.abort(), REQUEST_TIMEOUT_MS);
  let slow = false;
  const slowTimer = setTimeout(() => { slow = true; setSlow(1); }, WAKE_NOTICE_AFTER_MS);
  let res;
  try {
    res = await fetch(API + path, {
      method,
      headers: {'Accept': 'application/json', 'X-Correlation-ID': cid, ...(body ? {'Content-Type': 'application/json'} : {})},
      body: body ? JSON.stringify(body) : undefined,
      signal: ctrl.signal,
    });
  } catch (e) {
    throw new ApiError(0, friendlyMessage(0), cid);
  } finally {
    clearTimeout(abort); clearTimeout(slowTimer);
    if (slow) setSlow(-1);
  }
  const refId = res.headers.get('X-Correlation-ID') || cid;
  let data = null;
  try { data = await res.json(); } catch (_) { /* empty or non-JSON body */ }
  if (!res.ok) {
    const detail = detailOf(data);
    const err = new ApiError(res.status, friendlyMessage(res.status, detail), refId);
    err.detail = detail;
    throw err;
  }
  return data;
}

const Api = {
  register: (name, email) => api('POST', '/students', {name, email}),
  student: id => api('GET', `/students/${encodeURIComponent(id)}`),
  studentByEmail: email => api('GET', `/students?email=${encodeURIComponent(email)}`),
  rooms: () => api('GET', '/rooms'),
  room: id => api('GET', `/rooms/${encodeURIComponent(id)}`),
  slots: (roomId, date) => api('GET', `/rooms/${encodeURIComponent(roomId)}/slots?date=${date}`),
  book: (studentId, slotId) => api('POST', '/bookings', {student_id: studentId, slot_id: slotId}),
  myBookings: studentId => api('GET', `/bookings?student_id=${studentId}&status=active`),
  cancel: id => api('DELETE', `/bookings/${encodeURIComponent(id)}`),
};

function alertBox(err, title) {
  const ref = err && err.correlationId && err.status !== 0 ? `<small>Reference: ${esc(err.correlationId)}</small>` : '';
  return `<div class="alert" role="alert">${title ? `<b>${esc(title)}</b>` : ''}${esc(err.message || err)}${ref}</div>`;
}

let toastTimer;
function toast(msg) {
  $('toast').textContent = msg; $('toast').hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { $('toast').hidden = true; }, 3500);
}

/* ---------------- Session ---------------- */

const SESSION_KEY = 'studyroom.student';
let user = null;
try { user = JSON.parse(localStorage.getItem(SESSION_KEY)); } catch (_) { user = null; }
if (!user || !user.id) user = null;

function signIn(student) {
  user = {id: student.id, name: student.name, email: student.email};
  localStorage.setItem(SESSION_KEY, JSON.stringify(user));
  location.hash = '#rooms';
  route();
  refreshCount();
}

function signOut(message) {
  user = null; roomsCache = null;
  localStorage.removeItem(SESSION_KEY);
  location.hash = '#register';
  route();
  if (message) $('formalert').innerHTML = `<div class="alert info">${esc(message)}</div>`;
}

/* ---------------- Shared data ---------------- */

let roomsCache = null;
async function getRooms() {
  if (!roomsCache) roomsCache = await Api.rooms();
  return roomsCache;
}

async function refreshCount() {
  if (!user) return;
  try { setCount((await Api.myBookings(user.id)).filter(b => !isPast(b.date, b.end_time || b.start_time)).length); }
  catch (_) { /* the badge is optional */ }
}
function setCount(n) { $('cnt').hidden = !n; $('cnt').textContent = n; }

// A 404 "Student not found" means the saved session points to a student that no longer exists.
function handleStudentGone(err) {
  if (err.status === 404 && /student/i.test(err.detail || '')) {
    signOut('Your account was not found. Please register again.');
    return true;
  }
  return false;
}

/* ---------------- Rooms ---------------- */

const ICONS = {
  users: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c0-3.6 2.9-6 6.5-6s6.5 2.4 6.5 6M16 4.6a3.5 3.5 0 0 1 0 6.8M18 14.2c2.1.7 3.5 2.7 3.5 5.8"/>',
  pin: '<path d="M12 21s-7-6.2-7-11.5a7 7 0 0 1 14 0C19 14.8 12 21 12 21z"/><circle cx="12" cy="9.5" r="2.5"/>',
  cal: '<rect x="3.5" y="5" width="17" height="15" rx="3"/><path d="M3.5 10h17M8 3v4M16 3v4"/>',
  clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
  door: '<path d="M5 21V4.5A1.5 1.5 0 0 1 6.5 3h11A1.5 1.5 0 0 1 19 4.5V21M3 21h18"/><circle cx="15" cy="12" r="1"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  arrow: '<path d="M5 12h14M13 6l6 6-6 6"/>',
};
const ico = name => `<svg class="ico" viewBox="0 0 24 24" aria-hidden="true">${ICONS[name]}</svg>`;

function roomPhoto(capacity) {
  return `img/room-${capacity <= 4 ? 'small' : capacity <= 8 ? 'medium' : 'large'}.jpg`;
}

async function renderRooms(tok) {
  const el = $('rooms');
  el.innerHTML = `<h1>Hi, ${esc(firstName(user.name))}. Where do you want to study?</h1><p class="sub">Pick a room to see which times are free today.</p>
    <div class="rooms">${[0, 1, 2].map(() => '<div class="skel" style="height:320px"></div>').join('')}</div>`;
  let rooms;
  try { rooms = await getRooms(); } catch (err) {
    if (tok !== navTok) return;
    el.querySelector('.rooms').outerHTML = alertBox(err, 'Could not load the rooms.') + '<button class="btn ghost" id="retry">Try again</button>';
    $('retry').onclick = () => route();
    return;
  }
  if (tok !== navTok) return;
  if (!rooms.length) {
    el.querySelector('.rooms').outerHTML = '<div class="card empty"><h2>No rooms yet</h2><p>Rooms will appear here once they are added.</p></div>';
    return;
  }
  el.querySelector('.rooms').innerHTML = rooms.map(r => `<div class="card room">
      <div class="band"><img src="${roomPhoto(r.capacity)}" alt="${esc(r.name)}" loading="lazy"><span class="free" id="free-${r.id}">Checking…</span></div>
      <div class="rbody"><h2>${esc(r.name)}</h2>
        <div class="chips"><span class="chip">Seats ${esc(r.capacity)}</span>${r.location ? `<span class="chip">${esc(r.location)}</span>` : ''}</div>
        <a class="btn" href="#book/${r.id}">See free slots</a></div></div>`).join('');

  const today = iso(new Date());
  rooms.forEach(async r => {
    try {
      const slots = await Api.slots(r.id, today);
      const free = slots.filter(s => !s.reserved && !isPast(s.date, s.start_time)).length;
      const badge = $(`free-${r.id}`);
      if (tok !== navTok || !badge) return;
      badge.textContent = free ? `${free} free today` : 'None left today';
      badge.classList.toggle('full', !free);
    } catch (_) {
      const badge = $(`free-${r.id}`); if (badge) badge.hidden = true;
    }
  });
}

/* ---------------- Book a slot ---------------- */

const book = {room: null, date: iso(new Date()), slots: [], mine: new Set(), sel: null, alert: '', showPast: false};

async function renderBook(id, tok) {
  const el = $('book');
  if (!book.room || book.room.id !== +id) {
    book.room = null; book.sel = null; book.alert = ''; book.showPast = false; book.date = iso(new Date());
    el.innerHTML = '<div class="skel" style="height:40px;width:40%;margin-bottom:16px"></div><div class="skel" style="height:300px"></div>';
    try {
      const rooms = await getRooms();
      book.room = rooms.find(r => r.id === +id) || await Api.room(id);
    } catch (err) {
      if (tok !== navTok) return;
      el.innerHTML = `<a class="crumb" href="#rooms">← All rooms</a>${alertBox(err, err.status === 404 ? 'Room not found.' : 'Could not load this room.')}`;
      return;
    }
    if (tok !== navTok) return;
  }
  const r = book.room;
  const today = iso(new Date()), tomorrow = iso(nextDays(2)[1]);
  const dayName = d => iso(d) === today ? 'Today' : iso(d) === tomorrow ? 'Tomorrow' : d.toLocaleDateString('en-US', {weekday: 'short'});
  el.innerHTML = `<a class="crumb" href="#rooms">← All rooms</a>
    <div class="card rhead">
      <img src="${roomPhoto(r.capacity)}" alt="${esc(r.name)}">
      <div class="rhead-body">
        <h1>${esc(r.name)}</h1>
        <div class="facts"><span>${ico('users')}${esc(r.capacity)} seats</span>${r.location ? `<span>${ico('pin')}${esc(r.location)}</span>` : ''}</div>
        <div class="prog"><span class="done"><b>✓</b>Room</span><em></em><span class="now" id="p2"><b>2</b>Day and time</span><em></em><span id="p3"><b>3</b>Confirm</span></div>
      </div>
    </div>
    <div class="layout"><div>
      <section class="card pane">
        <h2 class="ph">${ico('cal')}Pick a day</h2>
        <div class="days" role="group" aria-label="Choose a day">${nextDays(7).map(d => `<button type="button" class="day${iso(d) === book.date ? ' on' : ''}" data-d="${iso(d)}" aria-pressed="${iso(d) === book.date}"><span>${dayName(d)}</span><b>${d.getDate()}</b>${MON[d.getMonth()]}</button>`).join('')}</div>
      </section>
      <section class="card pane">
        <div class="phrow"><h2 class="ph">${ico('clock')}Pick a time</h2>
          <div class="legend"><span>Free</span><span class="s">Your pick</span><span class="m">Booked by you</span><span class="t">Taken</span></div></div>
        <div id="slotarea"></div>
      </section>
    </div>
    <aside class="card sum" aria-live="polite"><h2>Your booking</h2><div id="sumbody"></div></aside></div>`;
  const pickDay = date => {
    book.date = date; book.sel = null; book.alert = ''; book.showPast = false;
    el.querySelectorAll('.day').forEach(x => { const on = x.dataset.d === date; x.classList.toggle('on', on); x.setAttribute('aria-pressed', on); });
    loadSlots(tok);
  };
  book.pickDay = pickDay;
  el.querySelectorAll('.day').forEach(b => b.onclick = () => pickDay(b.dataset.d));
  loadSlots(tok);
}

async function loadSlots(tok) {
  const r = book.room, date = book.date;
  $('slotarea').innerHTML = `<div class="slots">${Array.from({length: 8}, () => '<div class="skel" style="height:64px"></div>').join('')}</div>`;
  summary();
  try {
    const [slots, mine] = await Promise.all([Api.slots(r.id, date), Api.myBookings(user.id)]);
    if (tok !== navTok || book.date !== date || book.room !== r) return;
    book.slots = slots;
    book.mine = new Set(mine.map(b => b.slot_id));
    setCount(mine.filter(b => !isPast(b.date, b.end_time || b.start_time)).length);
  } catch (err) {
    if (tok !== navTok || book.date !== date) return;
    $('slotarea').innerHTML = alertBox(err, 'Could not load the time slots.') + '<button class="btn ghost" id="retry">Try again</button>';
    $('retry').onclick = () => loadSlots(tok);
    return;
  }
  drawSlots();
}

function slotState(s) {
  if (book.mine.has(s.id)) return 'mine';
  if (s.reserved) return 'taken';
  if (isPast(s.date, s.start_time)) return 'past';
  return 'free';
}

function drawSlots() {
  const label = {mine: 'Booked by you', taken: 'Taken', past: 'Past', free: 'Free'};
  const btn = s => {
    const st = slotState(s), time = `${esc(s.start_time)} – ${esc(s.end_time)}`;
    if (st === 'free') {
      const on = book.sel && book.sel.id === s.id;
      return `<button type="button" class="slot${on ? ' sel' : ''}" data-id="${s.id}" aria-pressed="${on}">${time}<small>${on ? ico('check') + 'Your pick' : 'Free'}</small></button>`;
    }
    return `<button type="button" class="slot ${st === 'mine' ? 'mine' : 'off'}" disabled>${time}<small>${st === 'mine' ? ico('check') : ''}${label[st]}</small></button>`;
  };
  const past = book.slots.filter(s => slotState(s) === 'past');
  const shown = book.showPast ? book.slots : book.slots.filter(s => slotState(s) !== 'past');
  const morning = shown.filter(s => s.start_time < '12:00'), afternoon = shown.filter(s => s.start_time >= '12:00');
  const group = (title, list) => list.length ? `<div class="gl">${title}</div><div class="slots">${list.map(btn).join('')}</div>` : '';
  const anyFree = book.slots.some(s => slotState(s) === 'free');
  const days = nextDays(7).map(iso), next = days[days.indexOf(book.date) + 1];
  const nextLabel = next ? parseIso(next).toLocaleDateString('en-US', {weekday: 'short', day: 'numeric', month: 'short'}) : '';
  const empty = !book.slots.length ? 'No time slots on this day.' : !anyFree ? 'No free times left.' : '';
  $('slotarea').innerHTML =
    (empty ? `<div class="none-left">${ico('cal')}<div><b>${empty}</b><p>${next ? 'Try the next day instead.' : 'Try another day.'}</p></div>${next ? `<button type="button" class="btn" id="nextday">Check ${esc(nextLabel)} ${ico('arrow')}</button>` : ''}</div>` : '')
    + group('Morning', morning) + group('Afternoon', afternoon)
    + (past.length ? `<button type="button" class="linkish pasttoggle" id="pasttoggle">${book.showPast ? 'Hide' : 'Show'} ${past.length} past time${past.length > 1 ? 's' : ''}</button>` : '');
  $('slotarea').querySelectorAll('.slot[data-id]').forEach(b => b.onclick = () => {
    book.sel = book.slots.find(s => s.id === +b.dataset.id); book.alert = '';
    drawSlots();
  });
  if ($('pasttoggle')) $('pasttoggle').onclick = () => { book.showPast = !book.showPast; drawSlots(); };
  if ($('nextday')) $('nextday').onclick = () => book.pickDay(next);
  summary();
}

function summary() {
  const r = book.room, s = book.sel;
  $('p2').className = s ? 'done' : 'now'; $('p2').querySelector('b').textContent = s ? '✓' : '2';
  $('p3').className = s ? 'now' : '';
  const row = (icon, label, value) => `<li class="${value ? '' : 'todo'}">${ico(icon)}<div><small>${label}</small>${value ? esc(value) : 'Not chosen yet'}</div></li>`;
  $('sumbody').innerHTML = book.alert
    + `<ul class="facts-list">${row('door', 'Room', r.name)}${row('cal', 'Date', longDate(s ? s.date : book.date))}${row('clock', 'Time', s ? `${s.start_time} – ${s.end_time}` : '')}</ul>`
    + (s ? '<button class="btn wide" id="go">Confirm booking</button><p class="hint">You can cancel any time from My bookings.</p>'
         : '<button class="btn wide" disabled>Pick a time first</button>');
  if (s) $('go').onclick = confirmBooking;
}

async function confirmBooking() {
  const r = book.room, s = book.sel, tok = navTok, go = $('go');
  go.disabled = true; go.textContent = 'Booking…';
  try {
    await Api.book(user.id, s.id);
  } catch (err) {
    if (handleStudentGone(err)) return;
    if (tok !== navTok) return;
    book.alert = alertBox(err, err.status === 409 ? 'Sorry!' : 'Booking failed.');
    book.sel = null;
    // The slot list is probably out of date (e.g. someone else just booked), so reload it.
    loadSlots(tok);
    return;
  }
  book.sel = null; book.alert = '';
  $('dm').textContent = `${r.name} · ${longDate(s.date)} · ${s.start_time} – ${s.end_time}`;
  openDialog('veil', 'd1');
  if (tok === navTok) loadSlots(tok);
}

/* ---------------- My bookings ---------------- */

async function renderBookings(tok) {
  const el = $('bookings');
  el.innerHTML = '<h1>My bookings</h1><p class="sub">Cancel a booking and the slot is free for others.</p><div id="blist">' +
    [0, 1].map(() => '<div class="skel" style="height:90px;margin-bottom:14px"></div>').join('') + '</div>';
  let list, rooms;
  try {
    [list, rooms] = await Promise.all([Api.myBookings(user.id), getRooms().catch(() => [])]);
  } catch (err) {
    if (tok !== navTok) return;
    $('blist').innerHTML = alertBox(err, 'Could not load your bookings.') + '<button class="btn ghost" id="retry">Try again</button>';
    $('retry').onclick = () => route();
    return;
  }
  if (tok !== navTok) return;
  const roomName = id => (rooms.find(r => r.id === id) || {}).name || `Room ${id ?? ''}`;
  const roomLoc = id => (rooms.find(r => r.id === id) || {}).location;
  const key = b => `${b.date || ''} ${b.start_time || ''}`;
  const upcoming = list.filter(b => !b.date || !isPast(b.date, b.end_time || b.start_time)).sort((a, b) => key(a).localeCompare(key(b)));
  const past = list.filter(b => b.date && isPast(b.date, b.end_time || b.start_time)).sort((a, b) => key(b).localeCompare(key(a)));
  setCount(upcoming.length);

  const row = (b, isOld) => {
    const [, m, d] = (b.date || '--').split('-');
    const when = b.start_time ? `${esc(b.start_time)} – ${esc(b.end_time)}` : 'Time unknown';
    const loc = roomLoc(b.room_id);
    return `<div class="card brow${isOld ? ' past' : ''}"><div class="date"><small>${m ? MON[+m - 1] : ''}</small><b>${d ? +d : '?'}</b></div>
      <div class="info"><b>${esc(roomName(b.room_id))}</b><div class="meta">${b.date ? esc(longDate(b.date)) + ' · ' : ''}${when}${loc ? ' · ' + esc(loc) : ''}</div></div>
      ${isOld ? '<span class="meta">Finished</span>' : `<button type="button" class="btn danger" data-id="${b.id}">Cancel booking</button>`}</div>`;
  };

  if (!list.length) {
    $('blist').innerHTML = `<div class="card empty"><svg viewBox="0 0 120 100" width="120" aria-hidden="true"><circle cx="60" cy="50" r="46" fill="#f3f0ff"/><rect x="32" y="28" width="56" height="50" rx="9" fill="#fff" stroke="#b9a8ff" stroke-width="3"/><path d="M32 44h56M46 22v12M74 22v12" stroke="#6b46e5" stroke-width="3" stroke-linecap="round"/><path d="M60 54v18M51 63h18" stroke="#6b46e5" stroke-width="3.5" stroke-linecap="round"/></svg><h2>No bookings yet</h2><p>Find a free room and it will show up here.</p><a class="btn" href="#rooms">Browse rooms</a></div>`;
    return;
  }
  $('blist').innerHTML = (upcoming.length ? upcoming.map(b => row(b, false)).join('') : '<div class="alert info">You have no upcoming bookings.</div>')
    + (past.length ? `<div class="gl" style="margin-top:32px">Past</div>${past.map(b => row(b, true)).join('')}` : '');
  $('blist').querySelectorAll('[data-id]').forEach(btn => btn.onclick = () => {
    const b = list.find(x => x.id === +btn.dataset.id);
    askCancel(b, `${roomName(b.room_id)}${b.date ? ' · ' + longDate(b.date) : ''}${b.start_time ? ' · ' + b.start_time + ' – ' + b.end_time : ''}`);
  });
}

let pendingCancel = null;
function askCancel(b, text) {
  pendingCancel = b;
  $('cm').textContent = text; $('calert').innerHTML = '';
  $('c1').disabled = false; $('c1').textContent = 'Yes, cancel it';
  openDialog('cveil', 'c2');
}

$('c1').onclick = async () => {
  if (!pendingCancel) return;
  $('c1').disabled = true; $('c1').textContent = 'Cancelling…';
  try {
    await Api.cancel(pendingCancel.id);
  } catch (err) {
    if (err.status !== 409) { // 409 = already cancelled, which is what the user wanted anyway
      $('calert').innerHTML = alertBox(err, 'Could not cancel.');
      $('c1').disabled = false; $('c1').textContent = 'Try again';
      return;
    }
  }
  pendingCancel = null;
  closeDialogs();
  toast('Booking cancelled. The slot is free again.');
  route();
};
$('c2').onclick = () => { pendingCancel = null; closeDialogs(); };

/* ---------------- Dialogs ---------------- */

let lastFocus = null;
function openDialog(id, focusId) { lastFocus = document.activeElement; $(id).classList.add('on'); $(focusId).focus(); }
function closeDialogs() {
  document.querySelectorAll('.veil.on').forEach(v => v.classList.remove('on'));
  if (lastFocus && document.contains(lastFocus)) lastFocus.focus();
}
$('d1').onclick = () => closeDialogs();
$('d2').onclick = () => { closeDialogs(); location.hash = '#rooms'; };
document.querySelectorAll('.veil').forEach(v => v.addEventListener('click', e => { if (e.target === v) { pendingCancel = null; closeDialogs(); } }));
addEventListener('keydown', e => { if (e.key === 'Escape') { pendingCancel = null; closeDialogs(); } });

/* ---------------- Register / sign in ---------------- */

let mode = 'reg';
function setMode(m) {
  mode = m;
  $('tabreg').classList.toggle('on', m === 'reg'); $('tabreg').setAttribute('aria-selected', m === 'reg');
  $('tabin').classList.toggle('on', m === 'in'); $('tabin').setAttribute('aria-selected', m === 'in');
  $('regf').hidden = m !== 'reg'; $('inf').hidden = m !== 'in';
  $('sbtn').textContent = m === 'reg' ? 'Create account' : 'Sign in';
  $('formhint').textContent = m === 'reg' ? 'It takes less than 10 seconds.' : 'Use the student ID or email you registered with.';
  $('formalert').innerHTML = '';
  ['e1', 'e2', 'e3'].forEach(e => { $(e).textContent = ''; });
}
$('tabreg').onclick = () => setMode('reg');
$('tabin').onclick = () => setMode('in');

function fieldError(inputId, errId, msg) {
  $(errId).textContent = msg || '';
  $(inputId).setAttribute('aria-invalid', msg ? 'true' : 'false');
  return !msg;
}

$('reg').onsubmit = async e => {
  e.preventDefault();
  $('formalert').innerHTML = '';
  const btn = $('sbtn'), label = btn.textContent;
  const busy = on => { btn.disabled = on; btn.textContent = on ? (mode === 'reg' ? 'Creating account…' : 'Signing in…') : label; };

  if (mode === 'in') {
    const v = $('sid').value.trim();
    const byEmail = v.includes('@');
    if (!fieldError('sid', 'e3', !v ? 'Please enter your student ID or email.' : (!byEmail && !/^\d+$/.test(v) ? 'A student ID is a number, like 12.' : ''))) return;
    busy(true);
    try {
      signIn(byEmail ? await Api.studentByEmail(v) : await Api.student(v));
    } catch (err) {
      if (err.status === 404) fieldError('sid', 'e3', 'No student found. Check it, or register a new account.');
      else $('formalert').innerHTML = alertBox(err);
    } finally { busy(false); }
    return;
  }

  const name = $('name').value.trim(), email = $('email').value.trim();
  const okName = fieldError('name', 'e1', name ? '' : 'Please enter your name.');
  const okMail = fieldError('email', 'e2', /^\S+@\S+\.\S+$/.test(email) ? '' : 'Please enter a valid email, like you@school.edu.');
  if (!okName || !okMail) return;
  busy(true);
  try {
    const student = await Api.register(name, email);
    signIn(student);
    toast(`Welcome, ${firstName(student.name)}! Your student ID is ${student.id}.`);
  } catch (err) {
    if (err.status === 409) {
      $('formalert').innerHTML = '<div class="alert info">This email is already registered. <button type="button" class="linkish" id="gosign">Sign in instead</button></div>';
      $('gosign').onclick = () => { setMode('in'); $('sid').value = email; $('sid').focus(); };
    } else if (err.status === 422) {
      fieldError('email', 'e2', 'Please enter a valid email, like you@school.edu.');
    } else {
      $('formalert').innerHTML = alertBox(err, 'Could not create your account.');
    }
  } finally { busy(false); }
};

$('logout').onclick = () => signOut();

/* ---------------- Router ---------------- */

let navTok = 0;
function route() {
  const tok = ++navTok;
  let [page, arg] = (location.hash.slice(1) || 'register').split('/');
  if (!['register', 'rooms', 'book', 'bookings'].includes(page)) page = 'rooms';
  if (!user) page = 'register';
  else if (page === 'register') page = 'rooms';
  if (page === 'book' && !/^\d+$/.test(arg || '')) page = 'rooms';

  document.querySelectorAll('.screen').forEach(s => s.classList.toggle('on', s.id === page));
  $('nav').hidden = !user;
  if (user) {
    $('av').textContent = (user.name || '?').trim()[0].toUpperCase();
    $('who').textContent = firstName(user.name);
    $('sidlbl').textContent = `ID ${user.id}`;
  }
  document.querySelectorAll('nav a').forEach(a => a.classList.toggle('on', a.dataset.n === page || (page === 'book' && a.dataset.n === 'rooms')));
  if (page !== 'book') book.room = null;

  if (page === 'rooms') renderRooms(tok);
  else if (page === 'book') renderBook(arg, tok);
  else if (page === 'bookings') renderBookings(tok);
  window.scrollTo(0, 0);
}

addEventListener('hashchange', route);
route();
refreshCount();
