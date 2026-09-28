/* The interface's own wiring: draw the reactor, keep the cards true, and show the work as it
   happens rather than after it. Everything arrives over one event stream from core/webui.py. */

const KEY = window.JARVIS_KEY;
const $ = (id) => document.getElementById(id);
const tasks = new Map();          /* id -> task, newest first in the DOM */
let busy = false;

/* ---- the reactor ------------------------------------------------------------------------ */
const canvas = $('reactor'), ctx = canvas.getContext('2d');
let spin = 0, level = 0, want = 0;

function fit() {
  const box = canvas.parentElement.getBoundingClientRect();
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  canvas.width = box.width * dpr; canvas.height = box.height * dpr;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
}
addEventListener('resize', fit);

function ring(cx, cy, r, from, to, width, colour, glow) {
  ctx.beginPath();
  ctx.arc(cx, cy, r, from, to);
  ctx.lineWidth = width; ctx.strokeStyle = colour;
  ctx.shadowBlur = glow || 0; ctx.shadowColor = colour;
  ctx.stroke(); ctx.shadowBlur = 0;
}

/* ---- the reactor itself ------------------------------------------------------------------
   A real one: a ring of ten wound coils in a housing, an inner ring, and a white-hot core with
   the triangle in it. Everything around it - the dotted ring, the ticks, the two arcs facing each
   other, the chevrons on the axis - is the instrument panel it sits in. */

const COILS = 10;

function wedge(cx, cy, inner, outer, a0, a1) {
  ctx.beginPath();
  ctx.arc(cx, cy, outer, a0, a1);
  ctx.arc(cx, cy, inner, a1, a0, true);
  ctx.closePath();
}

function coils(cx, cy, inner, outer, heat) {
  const gap = 0.055;
  for (let i = 0; i < COILS; i++) {
    const a0 = (i / COILS) * Math.PI * 2 - Math.PI / 2 + gap;
    const a1 = ((i + 1) / COILS) * Math.PI * 2 - Math.PI / 2 - gap;
    const lit = 0.34 + 0.55 * Math.max(0, Math.sin(spin * 4 - i * 0.63));

    const body = ctx.createRadialGradient(cx, cy, inner, cx, cy, outer);
    body.addColorStop(0, `rgba(96,190,255,${(0.30 + lit * 0.34) * heat})`);
    body.addColorStop(1, `rgba(18,52,102,${0.42 * heat})`);
    wedge(cx, cy, inner, outer, a0, a1);
    ctx.fillStyle = body; ctx.fill();
    ctx.lineWidth = 1; ctx.strokeStyle = `rgba(150,215,255,${0.30 + lit * 0.30})`;
    ctx.stroke();

    /* the windings: turns of wire around the post, so they follow the curve of the coil */
    const turns = 6;
    for (let t = 1; t < turns; t++) {
      const r = inner + ((outer - inner) * t) / turns;
      ctx.beginPath(); ctx.arc(cx, cy, r, a0 + 0.012, a1 - 0.012);
      ctx.lineWidth = 0.8;
      ctx.strokeStyle = `rgba(175,225,255,${(0.10 + lit * 0.20) * heat})`;
      ctx.stroke();
    }
  }
}

function core(cx, cy, r, heat, beat) {
  const hot = ctx.createRadialGradient(cx, cy, 0, cx, cy, r * 1.9);
  hot.addColorStop(0, `rgba(255,255,255,${0.92 * heat})`);
  hot.addColorStop(0.28, `rgba(196,238,255,${0.80 * heat})`);
  hot.addColorStop(0.58, `rgba(73,184,255,${0.42 * heat})`);
  hot.addColorStop(1, 'rgba(30,90,170,0)');
  ctx.beginPath(); ctx.arc(cx, cy, r * 1.9, 0, Math.PI * 2);
  ctx.fillStyle = hot; ctx.fill();

  ctx.beginPath(); ctx.arc(cx, cy, r * (0.62 + beat * 0.05), 0, Math.PI * 2);
  ctx.fillStyle = `rgba(255,255,255,${0.86 + beat * 0.14})`;
  ctx.shadowBlur = 34; ctx.shadowColor = 'rgba(150,220,255,0.95)';
  ctx.fill(); ctx.shadowBlur = 0;

  /* the triangle in the middle of it */
  ctx.beginPath();
  for (let i = 0; i < 3; i++) {
    const a = (i / 3) * Math.PI * 2 - Math.PI / 2;
    const px = cx + Math.cos(a) * r * 1.18, py = cy + Math.sin(a) * r * 1.18;
    i ? ctx.lineTo(px, py) : ctx.moveTo(px, py);
  }
  ctx.closePath();
  ctx.lineWidth = Math.max(1.4, r * 0.11);
  ctx.strokeStyle = `rgba(226,246,255,${0.55 + beat * 0.30})`;
  ctx.shadowBlur = 18; ctx.shadowColor = 'rgba(120,205,255,0.9)';
  ctx.stroke(); ctx.shadowBlur = 0;
}

function chevron(cx, cy, size, pointLeft, colour) {
  const d = pointLeft ? -1 : 1;
  ctx.beginPath();
  ctx.moveTo(cx - d * size * 0.5, cy - size * 0.55);
  ctx.lineTo(cx + d * size * 0.5, cy);
  ctx.lineTo(cx - d * size * 0.5, cy + size * 0.55);
  ctx.closePath();
  ctx.lineWidth = 1.2; ctx.strokeStyle = colour; ctx.stroke();
}

function dottedRun(cx, cy, from, to, step, colour) {
  ctx.fillStyle = colour;
  for (let x = from; x <= to; x += step) {
    ctx.beginPath(); ctx.arc(cx + x, cy, 1.1, 0, Math.PI * 2); ctx.fill();
  }
}

function draw() {
  const w = canvas.clientWidth, h = canvas.clientHeight;
  const cx = w / 2, cy = h / 2, R = Math.min(w, h) * 0.42;
  ctx.clearRect(0, 0, w, h);
  level += (want - level) * 0.08;
  spin += 0.006;
  const beat = 0.5 + 0.5 * Math.sin(spin * 7);
  const heat = 0.64 + level * 0.36 + beat * 0.07;

  /* --- the glow it all sits in ------------------------------------------------------------- */
  const halo = ctx.createRadialGradient(cx, cy, 0, cx, cy, R * 1.35);
  halo.addColorStop(0, `rgba(110,195,255,${0.26 * heat})`);
  halo.addColorStop(0.42, `rgba(30,92,172,${0.13 * heat})`);
  halo.addColorStop(1, 'rgba(6,12,24,0)');
  ctx.fillStyle = halo;
  ctx.beginPath(); ctx.arc(cx, cy, R * 1.35, 0, Math.PI * 2); ctx.fill();

  /* --- the sweep, behind the housing ------------------------------------------------------- */
  ctx.save();
  ctx.beginPath(); ctx.arc(cx, cy, R * 1.02, 0, Math.PI * 2); ctx.clip();
  ctx.translate(cx, cy); ctx.rotate(spin * 0.9);
  /* A sweep is a trail, not a slice: several wedges, each narrower and fainter than the last, so
     it fades out behind itself instead of ending on a hard edge. */
  for (let i = 0; i < 7; i++) {
    const span = 0.62 - i * 0.075, fade = (1 - i / 7) * 0.040 * heat;
    const fan = ctx.createRadialGradient(0, 0, R * 0.60, 0, 0, R);
    fan.addColorStop(0, 'rgba(73,184,255,0)');
    fan.addColorStop(1, `rgba(96,196,255,${fade})`);
    ctx.beginPath(); ctx.moveTo(0, 0); ctx.arc(0, 0, R, -span, 0); ctx.closePath();
    ctx.fillStyle = fan; ctx.fill();
  }
  ctx.restore();

  /* --- instrument rings between the housing and the dots ----------------------------------- */
  for (let i = 0; i < 44; i++) {
    const a = (i / 44) * Math.PI * 2 + spin * 0.16;
    const from = R * 0.84, to = from + R * (i % 4 === 0 ? 0.11 : 0.05);
    ctx.beginPath();
    ctx.moveTo(cx + Math.cos(a) * from, cy + Math.sin(a) * from);
    ctx.lineTo(cx + Math.cos(a) * to, cy + Math.sin(a) * to);
    ctx.lineWidth = i % 4 === 0 ? 1.2 : 0.7;
    ctx.strokeStyle = `rgba(140,200,255,${(i % 4 === 0 ? 0.34 : 0.18) * heat})`;
    ctx.stroke();
  }
  for (let i = 0; i < 5; i++) {
    const a0 = (i / 5) * Math.PI * 2 + spin * 0.4, a1 = a0 + 0.86;
    ring(cx, cy, R * 0.80, a0, a1, 1.1, `rgba(120,195,255,${0.22 * heat})`, 6);
  }

  /* --- the reactor: housing, coils, inner ring, core ---------------------------------------- */
  ring(cx, cy, R * 0.70, 0, Math.PI * 2, R * 0.055, `rgba(26,62,112,${0.62 * heat})`, 0);
  ring(cx, cy, R * 0.727, 0, Math.PI * 2, 1.3, `rgba(160,215,255,${0.46 * heat})`, 14 * heat);
  ring(cx, cy, R * 0.673, 0, Math.PI * 2, 0.9, 'rgba(160,215,255,0.22)', 0);

  coils(cx, cy, R * 0.355, R * 0.655, heat);

  ring(cx, cy, R * 0.335, 0, Math.PI * 2, R * 0.030, `rgba(20,54,102,${0.7 * heat})`, 0);
  ring(cx, cy, R * 0.318, 0, Math.PI * 2, 1.5, `rgba(150,225,255,${0.72 * heat})`, 18 * heat);

  /* the voice, across the core, and only when there is one */
  if (level > 0.02) {
    const reach = R * 0.27, amp = R * level * 0.20;
    ctx.strokeStyle = `rgba(190,240,255,${0.5 + level * 0.5})`;
    ctx.shadowBlur = 16; ctx.shadowColor = 'rgba(120,210,255,0.9)';
    ctx.lineWidth = 1.5;
    for (let x = -reach; x <= reach; x += 3.2) {
      const fade = Math.pow(1 - Math.abs(x) / reach, 0.7);
      const a = amp * fade * (0.3 + 0.7 * Math.abs(Math.sin(x * 0.33 + spin * 7))
                                       * Math.abs(Math.sin(x * 0.11 - spin * 3.4)));
      ctx.beginPath(); ctx.moveTo(cx + x, cy - a); ctx.lineTo(cx + x, cy + a); ctx.stroke();
    }
    ctx.shadowBlur = 0;
  }

  core(cx, cy, R * 0.135, heat, beat);

  /* --- the ring of dots -------------------------------------------------------------------- */
  for (let i = 0; i < 88; i++) {
    const a = (i / 88) * Math.PI * 2 - spin * 0.22;
    const near = 0.26 + 0.52 * Math.pow(Math.max(0, -Math.sin(a)), 1.4);
    ctx.beginPath();
    ctx.arc(cx + Math.cos(a) * R * 1.04, cy + Math.sin(a) * R * 1.04, 1.15, 0, Math.PI * 2);
    ctx.fillStyle = `rgba(170,215,255,${near * heat})`;
    ctx.fill();
  }

  /* --- ticks, outside everything ----------------------------------------------------------- */
  for (let i = 0; i < 36; i++) {
    const a = (i / 36) * Math.PI * 2 + spin * 0.10;
    const long = i % 3 === 0, from = R * 1.09, to = from + (long ? R * 0.07 : R * 0.035);
    ctx.beginPath();
    ctx.moveTo(cx + Math.cos(a) * from, cy + Math.sin(a) * from);
    ctx.lineTo(cx + Math.cos(a) * to, cy + Math.sin(a) * to);
    ctx.lineWidth = long ? 1.3 : 0.8;
    ctx.strokeStyle = `rgba(140,200,255,${(long ? 0.40 : 0.22) * heat})`;
    ctx.stroke();
  }

  /* --- three dots under it ----------------------------------------------------------------- */
  for (let i = -1; i <= 1; i++) {
    ctx.beginPath();
    ctx.arc(cx + i * R * 0.07, cy + R * 0.88, 1.6, 0, Math.PI * 2);
    ctx.fillStyle = `rgba(160,210,255,${0.32 + 0.35 * Math.max(0, Math.sin(spin * 4 - i))})`;
    ctx.fill();
  }

  /* --- the axis: dots out to a chevron on either side -------------------------------------- */
  const axis = `rgba(150,205,255,${0.32 * heat})`;
  dottedRun(cx, cy, -R * 1.34, -R * 1.10, 7, axis);
  dottedRun(cx, cy, R * 1.10, R * 1.34, 7, axis);
  chevron(cx - R * 1.24, cy, R * 0.09, false, `rgba(255,170,95,${0.75 * heat})`);
  chevron(cx + R * 1.24, cy, R * 0.09, true, `rgba(120,200,255,${0.8 * heat})`);

  /* --- the two arcs facing each other across it -------------------------------------------- */
  const lean = Math.sin(spin * 1.6) * 0.05;
  ctx.lineCap = 'round';
  ring(cx, cy, R * 1.19, 2.30 + lean, 3.98 + lean, 4.2, 'rgba(255,152,70,0.92)', 26);
  ring(cx, cy, R * 1.19, -0.84 - lean, 0.84 - lean, 4.2, 'rgba(73,184,255,0.96)', 26);
  ctx.lineCap = 'butt';

  requestAnimationFrame(draw);
}

/* ---- drawing the cards ------------------------------------------------------------------ */
function facts(where, rows) {
  where.innerHTML = rows.map(r =>
    `<div class="fact"><div class="k">${esc(r.label)}</div><div class="v">${esc(r.value)}</div></div>`
  ).join('') || '<p class="quiet">Nothing to report.</p>';
}

function systems(rows) {
  const ready = rows.filter(r => r.ok).length;
  $('ready').textContent = ready + '/' + rows.length;
  $('systems').innerHTML = rows.map(r =>
    `<div class="line"><span class="name">${esc(r.name)}</span>
      <span class="state ${r.ok ? '' : 'off'}">${esc(r.state)}
      <span class="dot ${r.ok ? '' : 'off'}"></span></span></div>`).join('');
}

function taskCard(t) {
  const last = t.steps && t.steps.length ? t.steps[t.steps.length - 1].text : '';
  const age = t.state === 'running' ? 'WORKING' : (t.state === 'failed' ? 'FAILED' : 'DONE');
  return `<div class="task ${t.state}" data-id="${t.id}">
      <div class="what">${esc(t.text)}</div>
      <div class="how"><span class="pip"></span>${age}</div>
      ${last ? `<div class="last">${esc(last)}</div>` : ''}
    </div>`;
}

function paintTasks() {
  const all = [...tasks.values()].sort((a, b) => b.started - a.started);
  const live = all.filter(t => t.state === 'running').length;
  $('taskcount').textContent = live || all.length;
  $('tasks').innerHTML = all.length ? all.map(taskCard).join('')
                                    : '<p class="quiet">Nothing queued.</p>';
  [...document.querySelectorAll('.task')].forEach(el => {
    el.onclick = () => openTask(el.dataset.id);
  });
}

function openTask(id) {
  const t = tasks.get(id);
  if (!t) return;
  $('sheettitle').textContent = t.state === 'running' ? 'WORKING' : 'WHAT IT DID';
  $('sheetbody').innerHTML =
    `<div class="said">${esc(t.text)}</div>` +
    (t.answer ? `<div class="said" style="color:var(--cyan)">${esc(t.answer)}</div>` : '') +
    (t.steps || []).map(s =>
      `<div class="stepline"><span class="stage">${esc(s.stage || '')}</span>
       <span class="text">${esc(s.text)}</span></div>`).join('');
  $('sheet').classList.add('show');
  $('sheet').dataset.id = id;
}

function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"]/g,
    c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
}

function say(text) {
  const box = $('saying');
  box.textContent = text;
  box.classList.add('show');
  clearTimeout(say.timer);
  say.timer = setTimeout(() => box.classList.remove('show'), 9000);
}

/* ---- talking to the engine -------------------------------------------------------------- */
async function refresh() {
  try {
    const res = await fetch('/state?k=' + KEY, {cache: 'no-store'});
    if (!res.ok) return;
    const s = await res.json();
    systems(s.systems || []);
    facts($('awareness'), s.awareness || []);
    facts($('memory'), s.memory || []);
    (s.tasks || []).forEach(t => tasks.set(t.id, t));
    paintTasks();
    $('onlinedot').classList.remove('off');
    $('online').textContent = 'ONLINE';
  } catch (e) {
    $('onlinedot').classList.add('off');
    $('online').textContent = 'ENGINE AWAY';
  }
}

function listen() {
  const stream = new EventSource('/events?k=' + KEY);
  stream.onmessage = (e) => {
    let m; try { m = JSON.parse(e.data); } catch (err) { return; }
    if (m.kind === 'task') {
      tasks.set(m.task.id, m.task);
      paintTasks();
      if ($('sheet').classList.contains('show') && $('sheet').dataset.id === m.task.id) {
        openTask(m.task.id);
      }
      want = m.task.state === 'running' ? 0.85 : 0.12;
    } else if (m.kind === 'step') {
      const t = tasks.get(m.id);
      if (t) {
        (t.steps = t.steps || []).push({stage: m.stage, text: m.text});
        paintTasks();
        if ($('sheet').classList.contains('show') && $('sheet').dataset.id === m.id) openTask(m.id);
      }
      want = 0.9;
    } else if (m.kind === 'answer') {
      say(m.text);
      want = 0.2;
    } else if (m.kind === 'confirm') {
      $('asking').textContent = m.summary || 'JARVIS wants to do something.';
      $('askingdetail').textContent = m.details || '';
      $('permit').dataset.id = m.id;
      $('permit').classList.add('show');
      want = 0.5;
    } else if (m.kind === 'confirmed') {
      if ($('permit').dataset.id === m.id) $('permit').classList.remove('show');
    } else if (m.kind === 'reset') {
      tasks.clear(); paintTasks();
      $('saying').classList.remove('show');
      say('Clean slate, sir.');
    } else if (m.kind === 'voice') {
      want = m.level != null ? m.level : (m.state === 'listening' ? 0.6 : 0.15);
    }
  };
  stream.onerror = () => { $('onlinedot').classList.add('off'); };
}

$('askform').addEventListener('submit', async (e) => {
  e.preventDefault();
  const text = $('ask').value.trim();
  if (!text || busy) return;
  $('ask').value = '';
  busy = true; want = 0.8;
  try {
    await fetch('/ask?k=' + KEY, {method: 'POST', headers: {'Content-Type': 'application/json'},
                                  body: JSON.stringify({text})});
  } catch (err) { say("I couldn't reach the engine, sir."); }
  busy = false;
});

/* the microphone: the browser's own ear, for typing-free asking */
$('mic').addEventListener('click', () => {
  const Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!Rec) { say('This window has no speech recognition, sir - use the voice wake word.'); return; }
  const rec = new Rec();
  rec.lang = 'en-IN'; rec.interimResults = false;
  $('mic').classList.add('on'); want = 0.7;
  rec.onresult = (e) => { $('ask').value = e.results[0][0].transcript;
                          $('askform').dispatchEvent(new Event('submit')); };
  rec.onend = () => { $('mic').classList.remove('on'); want = 0.15; };
  try { rec.start(); } catch (err) { $('mic').classList.remove('on'); }
});

function decide(choice) {
  const id = $('permit').dataset.id;
  $('permit').classList.remove('show');
  fetch('/decide?k=' + KEY, {method: 'POST', headers: {'Content-Type': 'application/json'},
                             body: JSON.stringify({id, decision: choice})}).catch(() => {});
}
$('once').onclick = () => decide('once');
$('always').onclick = () => decide('always');
$('deny').onclick = () => decide('deny');

$('sheetclose').onclick = () => $('sheet').classList.remove('show');
$('sheet').onclick = (e) => { if (e.target === $('sheet')) $('sheet').classList.remove('show'); };
$('showtasks').onclick = () => {
  const running = [...tasks.values()].find(t => t.state === 'running') || [...tasks.values()][0];
  if (running) openTask(running.id); else say('Nothing to show, sir.');
};
$('showmemory').onclick = () => $('ask').focus();
$('showawareness').onclick = () => $('ask').focus();
$('showsystem').onclick = () => $('ask').focus();
addEventListener('keydown', (e) => {
  if (e.key === 'Escape') $('sheet').classList.remove('show');
  if (e.key === '/' && document.activeElement !== $('ask')) { e.preventDefault(); $('ask').focus(); }
});

fit(); draw(); refresh(); listen();
setInterval(refresh, 4000);
setInterval(() => { if (!busy) want = Math.max(0.1, want * 0.85); }, 1200);
$('ask').focus();
