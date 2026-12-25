/* The interface's own wiring: draw the reactor, keep the cards true, and show the work as it
   happens rather than after it. Everything arrives over one event stream from core/webui.py. */

const KEY = window.JARVIS_KEY;
const $ = (id) => document.getElementById(id);
const tasks = new Map();          /* id -> task, newest first in the DOM */
let busy = false, primed = false;

/* ---- the reactor ------------------------------------------------------------------------ */
const canvas = $('reactor'), ctx = canvas.getContext('2d');
let spin = 0, level = 0, want = 0;

function fit() {
  const box = canvas.parentElement.getBoundingClientRect();
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  canvas.width = box.width * dpr; canvas.height = box.height * dpr;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  fitPlate();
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
   Sixteen wound coils in a knurled housing, a counter-turning inner ring inside them, a ring of
   cells reading round the rim, and a white-hot core. The parts that never move are painted once
   onto a second canvas and stamped down each frame - there is a lot of fine detail here and an
   8 GB machine should not be redrawing all of it sixty times a second. */

const COILS = 16, CELLS = 72, INNER = 24;
const plate = document.createElement('canvas');

function paintPlate(g, w, h) {
  const cx = w / 2, cy = h / 2, R = Math.min(w, h) * 0.42;
  const line = (a, from, to, width, colour) => {
    g.beginPath();
    g.moveTo(cx + Math.cos(a) * from, cy + Math.sin(a) * from);
    g.lineTo(cx + Math.cos(a) * to, cy + Math.sin(a) * to);
    g.lineWidth = width; g.strokeStyle = colour; g.stroke();
  };
  const circle = (r, width, colour) => {
    g.beginPath(); g.arc(cx, cy, r, 0, Math.PI * 2);
    g.lineWidth = width; g.strokeStyle = colour; g.stroke();
  };

  /* knurling round the outside of the housing */
  for (let i = 0; i < 144; i++) {
    const a = (i / 144) * Math.PI * 2, deep = i % 6 === 0;
    line(a, R * 0.795, R * (deep ? 0.845 : 0.826), deep ? 1.1 : 0.7,
         `rgba(150,205,255,${deep ? 0.30 : 0.15})`);
  }
  circle(R * 0.79, 1.1, 'rgba(150,210,255,0.28)');
  circle(R * 0.849, 0.8, 'rgba(150,210,255,0.16)');

  /* the housing itself, with a light on it from above */
  const metal = g.createLinearGradient(cx, cy - R * 0.78, cx, cy + R * 0.78);
  metal.addColorStop(0, 'rgba(78,140,205,0.42)');
  metal.addColorStop(0.5, 'rgba(22,54,100,0.34)');
  metal.addColorStop(1, 'rgba(10,26,52,0.46)');
  g.beginPath(); g.arc(cx, cy, R * 0.775, 0, Math.PI * 2);
  g.arc(cx, cy, R * 0.685, 0, Math.PI * 2, true);
  g.fillStyle = metal; g.fill();
  circle(R * 0.775, 1.3, 'rgba(165,220,255,0.40)');
  circle(R * 0.685, 1.0, 'rgba(165,220,255,0.26)');

  /* hairlines the coils are seated between */
  circle(R * 0.665, 0.8, 'rgba(150,210,255,0.20)');
  circle(R * 0.415, 0.8, 'rgba(150,210,255,0.20)');

  /* the bezel around the core */
  for (let i = 0; i < 96; i++) {
    const a = (i / 96) * Math.PI * 2;
    line(a, R * 0.286, R * (i % 4 === 0 ? 0.312 : 0.301), i % 4 === 0 ? 1.0 : 0.6,
         `rgba(160,215,255,${i % 4 === 0 ? 0.34 : 0.17})`);
  }
  circle(R * 0.282, 1.0, 'rgba(160,215,255,0.30)');
}

function fitPlate() {
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  plate.width = canvas.width; plate.height = canvas.height;
  const g = plate.getContext('2d');
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, canvas.clientWidth, canvas.clientHeight);
  paintPlate(g, canvas.clientWidth, canvas.clientHeight);
}

function wedge(cx, cy, inner, outer, a0, a1) {
  ctx.beginPath();
  ctx.arc(cx, cy, outer, a0, a1);
  ctx.arc(cx, cy, inner, a1, a0, true);
  ctx.closePath();
}

function coils(cx, cy, inner, outer, heat) {
  const gap = 0.036;
  for (let i = 0; i < COILS; i++) {
    const a0 = (i / COILS) * Math.PI * 2 - Math.PI / 2 + gap;
    const a1 = ((i + 1) / COILS) * Math.PI * 2 - Math.PI / 2 - gap;
    const lit = 0.30 + 0.60 * Math.max(0, Math.sin(spin * 3.4 - i * 0.40));

    const body = ctx.createRadialGradient(cx, cy, inner, cx, cy, outer);
    body.addColorStop(0, `rgba(16,46,92,${0.62 * heat})`);
    body.addColorStop(0.55, `rgba(70,158,232,${(0.20 + lit * 0.26) * heat})`);
    body.addColorStop(1, `rgba(120,205,255,${(0.16 + lit * 0.30) * heat})`);
    wedge(cx, cy, inner, outer, a0, a1);
    ctx.fillStyle = body; ctx.fill();
    ctx.lineWidth = 0.9;
    ctx.strokeStyle = `rgba(150,215,255,${0.22 + lit * 0.26})`;
    ctx.stroke();

    /* the turns of wire, following the curve of the coil */
    for (let t = 1; t < 9; t++) {
      const r = inner + ((outer - inner) * t) / 9;
      ctx.beginPath(); ctx.arc(cx, cy, r, a0 + 0.010, a1 - 0.010);
      ctx.lineWidth = 0.7;
      ctx.strokeStyle = `rgba(185,230,255,${(0.07 + lit * 0.15) * heat})`;
      ctx.stroke();
    }
    /* the bright cap where the coil meets the housing */
    ctx.beginPath(); ctx.arc(cx, cy, outer - 1.4, a0 + 0.016, a1 - 0.016);
    ctx.lineWidth = 2.0;
    ctx.strokeStyle = `rgba(160,225,255,${(0.20 + lit * 0.55) * heat})`;
    ctx.shadowBlur = 9 * lit; ctx.shadowColor = 'rgba(110,200,255,0.8)';
    ctx.stroke(); ctx.shadowBlur = 0;
  }
}

function innerRing(cx, cy, inner, outer, heat) {
  for (let i = 0; i < INNER; i++) {
    const a0 = (i / INNER) * Math.PI * 2 + spin * 0.9 + 0.028;
    const a1 = ((i + 1) / INNER) * Math.PI * 2 + spin * 0.9 - 0.028;
    const lit = Math.max(0, Math.sin(spin * 5 + i * 0.85));
    wedge(cx, cy, inner, outer, a0, a1);
    const bar = ctx.createRadialGradient(cx, cy, inner, cx, cy, outer);
    bar.addColorStop(0, `rgba(60,150,230,${(0.16 + lit * 0.34) * heat})`);
    bar.addColorStop(1, `rgba(130,215,255,${(0.22 + lit * 0.52) * heat})`);
    ctx.fillStyle = bar; ctx.fill();
    ctx.lineWidth = 0.7;
    ctx.strokeStyle = `rgba(170,225,255,${(0.14 + lit * 0.26) * heat})`;
    ctx.stroke();
  }
}

function cellRing(cx, cy, inner, outer, heat) {
  for (let i = 0; i < CELLS; i++) {
    const a0 = (i / CELLS) * Math.PI * 2 + 0.010;
    const a1 = ((i + 1) / CELLS) * Math.PI * 2 - 0.010;
    const wave = Math.sin(spin * 2.2 - i * 0.26);
    const lit = wave > 0.72 ? 0.62 : 0.10 + Math.max(0, wave) * 0.12;
    wedge(cx, cy, inner, outer, a0, a1);
    ctx.fillStyle = `rgba(120,205,255,${lit * heat})`;
    ctx.fill();
  }
}

function core(cx, cy, r, heat, beat) {
  const hot = ctx.createRadialGradient(cx, cy, 0, cx, cy, r * 2.0);
  hot.addColorStop(0, `rgba(255,255,255,${0.94 * heat})`);
  hot.addColorStop(0.26, `rgba(200,240,255,${0.82 * heat})`);
  hot.addColorStop(0.56, `rgba(73,184,255,${0.40 * heat})`);
  hot.addColorStop(1, 'rgba(30,90,170,0)');
  ctx.beginPath(); ctx.arc(cx, cy, r * 2.0, 0, Math.PI * 2);
  ctx.fillStyle = hot; ctx.fill();

  /* a hexagon of fine struts holding the core */
  for (let i = 0; i < 6; i++) {
    const a = (i / 6) * Math.PI * 2 + spin * 0.5;
    ctx.beginPath();
    ctx.moveTo(cx + Math.cos(a) * r * 1.30, cy + Math.sin(a) * r * 1.30);
    ctx.lineTo(cx + Math.cos(a) * r * 1.92, cy + Math.sin(a) * r * 1.92);
    ctx.lineWidth = 1.1;
    ctx.strokeStyle = `rgba(190,235,255,${0.30 * heat})`;
    ctx.stroke();
  }
  ctx.beginPath();
  for (let i = 0; i < 6; i++) {
    const a = (i / 6) * Math.PI * 2 + spin * 0.5;
    const px = cx + Math.cos(a) * r * 1.30, py = cy + Math.sin(a) * r * 1.30;
    i ? ctx.lineTo(px, py) : ctx.moveTo(px, py);
  }
  ctx.closePath();
  ctx.lineWidth = 0.9; ctx.strokeStyle = `rgba(175,230,255,${0.34 * heat})`; ctx.stroke();

  ctx.beginPath(); ctx.arc(cx, cy, r * (0.60 + beat * 0.05), 0, Math.PI * 2);
  ctx.fillStyle = `rgba(255,255,255,${0.88 + beat * 0.12})`;
  ctx.shadowBlur = 32; ctx.shadowColor = 'rgba(150,220,255,0.95)';
  ctx.fill(); ctx.shadowBlur = 0;

  ctx.beginPath();
  for (let i = 0; i < 3; i++) {
    const a = (i / 3) * Math.PI * 2 - Math.PI / 2;
    const px = cx + Math.cos(a) * r * 1.10, py = cy + Math.sin(a) * r * 1.10;
    i ? ctx.lineTo(px, py) : ctx.moveTo(px, py);
  }
  ctx.closePath();
  ctx.lineWidth = Math.max(1.3, r * 0.10);
  ctx.strokeStyle = `rgba(230,248,255,${0.58 + beat * 0.28})`;
  ctx.shadowBlur = 16; ctx.shadowColor = 'rgba(120,205,255,0.9)';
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

/* ---- the orbits ---------------------------------------------------------------------------
   Brahma's signature, and the one piece of it worth taking wholesale: wide concentric rings well
   outside the housing, with a few small bodies travelling them at different rates.

   It works because it is the opposite of everything inside it. The reactor is dense, bright and
   symmetrical; this is sparse, dim and never repeats - the periods below are deliberately not
   whole multiples of each other, so the dots drift in and out of alignment and the whole thing
   never quite loops. Three rings, six bodies, and nothing in front of the core.                 */

const ORBITS = [
  { at: 0.95, speed: 0.055, bodies: [0, 2.3], size: 3.4 },
  { at: 1.13, speed: -0.037, bodies: [1.1], size: 2.8 },
  { at: 1.31, speed: 0.023, bodies: [0.6, 3.4, 5.0], size: 2.3 },
];

function orbits(cx, cy, R, heat, t) {
  for (const o of ORBITS) {
    const r = R * o.at;
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, Math.PI * 2);
    ctx.lineWidth = 0.9;
    ctx.strokeStyle = `rgba(130, 195, 255, ${0.17 * heat})`;
    ctx.stroke();

    for (const phase of o.bodies) {
      const a = phase + t * o.speed;
      const x = cx + Math.cos(a) * r, y = cy + Math.sin(a) * r;

      /* a short trail behind each one, so it reads as travelling rather than blinking */
      const TAIL = 14;
      for (let i = TAIL; i > 0; i--) {
        const back = a - Math.sign(o.speed) * i * 0.013;
        const fade = Math.pow(1 - i / TAIL, 2.4) * 0.46 * heat;
        ctx.beginPath();
        ctx.arc(cx + Math.cos(back) * r, cy + Math.sin(back) * r, o.size * 0.5, 0, Math.PI * 2);
        ctx.fillStyle = `rgba(150, 215, 255, ${fade})`;
        ctx.fill();
      }
      ctx.beginPath();
      ctx.arc(x, y, o.size, 0, Math.PI * 2);
      ctx.shadowBlur = 10; ctx.shadowColor = 'rgba(120, 205, 255, 0.85)';
      ctx.fillStyle = `rgba(214, 244, 255, ${0.95 * heat})`;
      ctx.fill();
      ctx.shadowBlur = 0;
    }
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
  halo.addColorStop(0, `rgba(110,195,255,${0.24 * heat})`);
  halo.addColorStop(0.42, `rgba(30,92,172,${0.12 * heat})`);
  halo.addColorStop(1, 'rgba(6,12,24,0)');
  ctx.fillStyle = halo;
  ctx.beginPath(); ctx.arc(cx, cy, R * 1.35, 0, Math.PI * 2); ctx.fill();

  /* --- the sweep, a trail rather than a slice ---------------------------------------------- */
  ctx.save();
  ctx.beginPath(); ctx.arc(cx, cy, R * 1.02, 0, Math.PI * 2); ctx.clip();
  ctx.translate(cx, cy); ctx.rotate(spin * 0.9);
  /* Twenty thin slices on a smooth curve, rather than a few wide ones: a wedge of any width has a
     radial edge, and the eye finds it immediately. Only the outer ring of it is ever seen - the
     reactor is drawn over the rest. */
  const SLICES = 20, ARC = 0.85;
  for (let i = 0; i < SLICES; i++) {
    const a0 = -ARC * ((i + 1) / SLICES), a1 = -ARC * (i / SLICES);
    const fade = Math.pow(1 - i / SLICES, 2.2) * 0.055 * heat;
    const fan = ctx.createRadialGradient(0, 0, R * 0.60, 0, 0, R);
    fan.addColorStop(0, 'rgba(73,184,255,0)');
    fan.addColorStop(1, `rgba(96,196,255,${fade})`);
    ctx.beginPath(); ctx.moveTo(0, 0);
    ctx.arc(0, 0, R, a0 - 0.004, a1 + 0.004); ctx.closePath();
    ctx.fillStyle = fan; ctx.fill();
  }
  ctx.restore();

  orbits(cx, cy, R, heat, spin * 10);

  /* --- fine spokes between the housing and the dots ---------------------------------------- */
  for (let i = 0; i < 60; i++) {
    const a = (i / 60) * Math.PI * 2 + spin * 0.14, long = i % 5 === 0;
    const from = R * 0.87, to = from + R * (long ? 0.10 : 0.04);
    ctx.beginPath();
    ctx.moveTo(cx + Math.cos(a) * from, cy + Math.sin(a) * from);
    ctx.lineTo(cx + Math.cos(a) * to, cy + Math.sin(a) * to);
    ctx.lineWidth = long ? 1.1 : 0.6;
    ctx.strokeStyle = `rgba(140,200,255,${(long ? 0.30 : 0.14) * heat})`;
    ctx.stroke();
  }

  /* --- everything that never moves ---------------------------------------------------------- */
  /* The very first frame can run before the stage has been laid out, and a 0x0 plate makes
     drawImage throw rather than draw nothing - which killed the whole animation loop for that
     frame. Repaint it once the size is real, then carry on. */
  if (plate.width !== canvas.width || plate.height !== canvas.height) fitPlate();
  if (plate.width > 0 && plate.height > 0) ctx.drawImage(plate, 0, 0, w, h);

  /* --- the reactor -------------------------------------------------------------------------- */
  /* the well the coils are seated in: without it the gaps show the room behind, and the whole
     thing looks printed on rather than built */
  const well = ctx.createRadialGradient(cx, cy, R * 0.30, cx, cy, R * 0.78);
  well.addColorStop(0, 'rgba(4,10,22,0.80)');
  well.addColorStop(0.7, 'rgba(5,12,26,0.88)');
  well.addColorStop(1, 'rgba(6,14,30,0.72)');
  ctx.beginPath(); ctx.arc(cx, cy, R * 0.775, 0, Math.PI * 2);
  ctx.fillStyle = well; ctx.fill();

  cellRing(cx, cy, R * 0.700, R * 0.760, heat);
  coils(cx, cy, R * 0.420, R * 0.660, heat);
  innerRing(cx, cy, R * 0.318, R * 0.408, heat);

  if (level > 0.02) {                       /* the voice, and only when there is one */
    const reach = R * 0.24, amp = R * level * 0.17;
    ctx.strokeStyle = `rgba(195,242,255,${0.5 + level * 0.5})`;
    ctx.shadowBlur = 14; ctx.shadowColor = 'rgba(120,210,255,0.9)';
    ctx.lineWidth = 1.4;
    for (let x = -reach; x <= reach; x += 3) {
      const fade = Math.pow(1 - Math.abs(x) / reach, 0.7);
      const a = amp * fade * (0.3 + 0.7 * Math.abs(Math.sin(x * 0.33 + spin * 7))
                                       * Math.abs(Math.sin(x * 0.11 - spin * 3.4)));
      ctx.beginPath(); ctx.moveTo(cx + x, cy - a); ctx.lineTo(cx + x, cy + a); ctx.stroke();
    }
    ctx.shadowBlur = 0;
  }

  core(cx, cy, R * 0.125, heat, beat);

  /* --- the ring of dots -------------------------------------------------------------------- */
  for (let i = 0; i < 88; i++) {
    const a = (i / 88) * Math.PI * 2 - spin * 0.22;
    const near = 0.24 + 0.50 * Math.pow(Math.max(0, -Math.sin(a)), 1.4);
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
    ctx.strokeStyle = `rgba(140,200,255,${(long ? 0.38 : 0.20) * heat})`;
    ctx.stroke();
  }

  /* --- three dots under it ----------------------------------------------------------------- */
  for (let i = -1; i <= 1; i++) {
    ctx.beginPath();
    ctx.arc(cx + i * R * 0.07, cy + R * 0.94, 1.6, 0, Math.PI * 2);
    ctx.fillStyle = `rgba(160,210,255,${0.30 + 0.35 * Math.max(0, Math.sin(spin * 4 - i))})`;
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

/* ---- the activity feed -------------------------------------------------------------------
   What JARVIS is doing while you are doing something else. It is a card rather than a popup on
   purpose: work that interrupts you to prove it happened has taken more from you than it gave.
   Open a line to see the whole of that task, whenever you want to and not before.

   Hand control is the one thing that stays out of here. It isn't background work - it is you,
   driving, in real time, with the pointer under your hand - and its running commentary would bury
   everything else. It reports on screen as it always has, and the detail sheet still keeps it. */

const FEED_LINES = 200, QUIET_STAGE = 'gesture';
const announced = new Map();     /* task id -> the state we have already put in the feed */
let latest = '';

function clock(at) {
  return new Date((at || Date.now() / 1000) * 1000)
    .toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', second: '2-digit'});
}

function activity(kind, text, id, at) {
  const box = $('activity');
  if (box.dataset.live !== 'yes') { box.innerHTML = ''; box.dataset.live = 'yes'; }
  /* stay pinned to the newest line, unless the reader has scrolled up to look at something */
  const pinned = box.scrollHeight - box.scrollTop - box.clientHeight < 28;
  const line = document.createElement('div');
  line.className = 'line' + (kind ? ' ' + kind : '');
  if (id) { line.dataset.id = id; latest = id; }
  line.innerHTML = `<span class="when">${clock(at)}</span><span class="what">${esc(text)}</span>`;
  box.appendChild(line);
  while (box.children.length > FEED_LINES) box.removeChild(box.firstChild);
  if (pinned) box.scrollTop = box.scrollHeight;
}

/* One line when a task starts, one when it ends, and nothing in between it hasn't earned. */
function noteTask(t, quiet) {
  if (announced.get(t.id) === t.state) return;
  const first = !announced.has(t.id);
  announced.set(t.id, t.state);
  if (quiet) return;
  if (t.state === 'running' && first) activity('begin', '\u25b8 ' + t.text, t.id, t.started);
  else if (t.state === 'done') activity('done', '\u2713 ' + t.text, t.id, t.finished);
  else if (t.state === 'failed') activity('failed', '\u2715 ' + t.text, t.id, t.finished);
}

/* On the first load, fill the card with what already happened, so opening the window tells you
   where things stand instead of showing you an empty box. */
function primeFeed(all) {
  const recent = [...all].sort((a, b) => a.started - b.started).slice(-8);
  for (const t of recent) {
    announced.delete(t.id);
    activity('begin', '\u25b8 ' + t.text, t.id, t.started);
    for (const step of t.steps || []) {
      if (step.stage !== QUIET_STAGE) activity('', step.text, t.id, step.at);
    }
    if (t.state === 'done' || t.state === 'failed') {
      activity(t.state, (t.state === 'done' ? '\u2713 ' : '\u2715 ') + t.text, t.id, t.finished);
      if (t.answer) activity('said', t.answer, t.id, t.finished);
    }
    announced.set(t.id, t.state);
  }
}

/* ---- live, while it works ------------------------------------------------------------------
   The card has two faces. Working, it is a window onto the thing actually happening; finished, it
   is the list again. The picture is a motion-JPEG stream straight from memory - when the work ends
   the server closes it and the last frame goes with it, so there is nothing to delete afterwards
   because nothing was ever kept. */

let liveOn = false, liveTask = '', liveSince = 0, liveTicker = 0;

function label(task) {
  liveTask = task ? task.id : 'loose';
  liveSince = (task && task.started) ? task.started * 1000 : Date.now();
  $('doing').textContent = task ? task.text : 'Working…';
  $('recent').innerHTML = '';
}

function working() {
  return [...tasks.values()].find(t => t.state === 'running' && !t.quiet) || null;
}

/* The card follows the PICTURE, not the task. A task is over the moment it has asked for something -
   "open google" finishes before Chrome is on the screen - so the picture runs on a few seconds and
   the card, and the window's place in front of everything else, run on with it. */
function goLive(task) {
  const id = task ? task.id : 'loose';
  if (liveOn && liveTask === id) return;      /* already watching this one */
  const fresh = !liveOn;
  if (!fresh && liveTask === 'loose' && !task) return;
  label(task);
  if (fresh) {
    liveOn = true;
    $('activity').hidden = true;
    $('watch').hidden = false;
    $('onair').classList.add('on');
    $('nosignal').classList.remove('gone');
    $('nosignal').textContent = 'Waiting for the picture…';
    const feed = $('livefeed');
    feed.classList.remove('on');
    feed.onload = () => { feed.classList.add('on'); $('nosignal').classList.add('gone'); };
    feed.onerror = () => { feed.classList.remove('on'); $('nosignal').classList.remove('gone'); };
    feed.src = '/live?k=' + KEY + '&t=' + Date.now();
    clearInterval(liveTicker);
    liveTicker = setInterval(() => {
      const s = Math.max(0, Math.round((Date.now() - liveSince) / 1000));
      $('elapsed').textContent = Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
    }, 500);
  }
}

function goCalm() {
  if (!liveOn) return;
  liveOn = false; liveTask = '';
  clearInterval(liveTicker);
  const feed = $('livefeed');
  feed.onload = feed.onerror = null;
  feed.src = '';                      /* closes the stream from this end too */
  feed.classList.remove('on');
  $('watch').hidden = true;
  $('activity').hidden = false;
  $('onair').classList.remove('on');
  $('activity').scrollTop = $('activity').scrollHeight;
}

function liveStep(text) {
  if (!liveOn) return;
  const box = $('recent');
  const row = document.createElement('div');
  row.textContent = text;
  box.appendChild(row);
  while (box.children.length > 3) box.removeChild(box.firstChild);
}

function clearFeed() {
  const box = $('activity');
  box.dataset.live = 'no';
  box.innerHTML = '<p class="quiet">Nothing has happened yet.</p>';
  announced.clear(); latest = '';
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
    if (!primed) { primed = true; primeFeed(s.tasks || []); }
    else (s.tasks || []).forEach(t => noteTask(t, true));   /* keep up, quietly: the stream speaks */
    /* the four-second backstop, in case an event was missed: the picture is the truth */
    if ((s.live || {}).on && !liveOn) goLive(working());
    else if (!(s.live || {}).on && liveOn) goCalm();
    const live = s.live || {};
    if (live.trouble && liveOn && !$('livefeed').classList.contains('on')) {
      $('nosignal').textContent = live.trouble;
    }
    /* A picture of the desktop and nothing else is worse than being told why. */
    $('blind').textContent = 'Only the desktop is visible: add JARVIS to System Settings > '
      + 'Privacy & Security > Screen Recording to watch it work in other windows.';
    $('blind').classList.toggle('gone', live.allowed !== false);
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
    if (m.kind === 'summoned') {
      summoned();
    } else if (m.kind === 'task') {
      tasks.set(m.task.id, m.task);
      paintTasks();
      noteTask(m.task);
      /* quiet: hand control. You are driving - the card stays a list and the window stays put. */
      if (m.task.quiet) goCalm();
      else if (liveOn && m.task.state === 'running') label(m.task);
      if ($('sheet').classList.contains('show') && $('sheet').dataset.id === m.task.id) {
        openTask(m.task.id);
      }
      want = m.task.state === 'running' ? 0.85 : 0.12;
    } else if (m.kind === 'step') {
      const t = tasks.get(m.id);
      if (t) {
        (t.steps = t.steps || []).push({stage: m.stage, text: m.text, at: Date.now() / 1000});
        paintTasks();
        if ($('sheet').classList.contains('show') && $('sheet').dataset.id === m.id) openTask(m.id);
      }
      /* work started from the phone or by voice has no task on this screen, and is exactly the
         kind of thing this card exists to show - so the line goes up either way */
      if (m.stage !== QUIET_STAGE) {
        activity('', m.text, m.id);
        liveStep(m.text);
      }
      want = 0.9;
    } else if (m.kind === 'watch') {
      if (m.on) goLive(working());
      else goCalm();
    } else if (m.kind === 'answer') {
      say(m.text);
      activity('said', m.text, m.id);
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
      tasks.clear(); paintTasks(); clearFeed(); goCalm();
      $('saying').classList.remove('show');
      say('Clean slate, sir.');
    } else if (m.kind === 'voice') {
      want = m.level != null ? m.level : (m.state === 'listening' ? 0.6 : 0.15);
    }
  };
  stream.onerror = () => { $('onlinedot').classList.add('off'); };
}

$('activity').addEventListener('click', (e) => {
  const line = e.target.closest('.line');
  if (line && line.dataset.id && tasks.has(line.dataset.id)) openTask(line.dataset.id);
});
$('showlatest').onclick = () => {
  if (latest && tasks.has(latest)) openTask(latest);
  else say('Nothing to open yet, sir.');
};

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

/* ---- the startup sequence -------------------------------------------------------------------
   The long one is owed after the machine has been away; every other open gets the short one. The
   server decides which (core/waking.py) and answering CONSUMES the long one, so closing the panel
   and opening it again gives the short version - which is what was asked for, and also the only
   version anyone would tolerate twice.

   Everything here is advisory. If the greeting cannot be fetched, or a step throws, the room
   arrives anyway: a flourish that can stop you reaching your assistant is not a flourish.       */

/* The name lands, THEN the systems report. Overlapping them read as a muddle: the wordmark was
   still half-resolved and blurred while the first line was already claiming to be ready. */
const BOOT_NAME = 1250;         /* ms before the first system reports in */
const BOOT_STEP = 380;          /* ms between them after that */

function roomArrives() {
  document.body.classList.remove('booting', 'arriving');
  document.body.classList.add('arrived');
}

/* Being summoned onto an already-open page. The window is simply raised - nothing reloads - so this
   is the page's only way of knowing it happened, and without it the hotkey looks like it did nothing
   at all. Replays the short arrival and gives the reactor a pulse, which is what makes it read as
   "JARVIS is listening" rather than "a window came forward". */
async function summoned() {
  const body = document.body;
  if (body.classList.contains('booting')) return;      /* the long one is already running */

  /* A window is usually ALREADY open - the daemon puts one up when it starts - so the hotkey mostly
     raises an existing page rather than loading a new one. If the greeting were only read at load,
     the long sequence would be owed forever and never play: force-quit JARVIS, hit the hotkey, and
     the window would simply come forward, which is exactly what it did. So ask again here. */
  try {
    const r = await fetch('/greeting?k=' + KEY);
    if ((await r.json()).greeting === 'boot') return bootSequence();
  } catch (e) { /* the sweep, then */ }

  body.classList.remove('arrived');
  void body.offsetWidth;                               /* restart the animations, not resume them */
  body.classList.add('arrived');
  want = 1.0;
  clearTimeout(summoned.calm);
  summoned.calm = setTimeout(() => { want = 0; }, 1400);
}

function skipBoot() {
  if (!document.body.classList.contains('booting')) return;
  roomArrives();
}

async function bootSequence() {
  const lines = [...document.querySelectorAll('#bootlines li')];
  const fill = $('bootfill');
  document.body.classList.add('booting');
  $('boot').onclick = skipBoot;          /* nobody should ever be trapped in an animation */

  /* What the lines actually say comes from the real systems readout, so the sequence is a report
     rather than a performance - if the uplink is down, the startup says so in orange. */
  let state = {};
  try { state = await (await fetch('/state?k=' + KEY)).json(); } catch (e) { /* report blanks */ }
  const found = new Map((state.systems || []).map(r => [r.name, r]));

  await new Promise(r => setTimeout(r, BOOT_NAME));

  for (let i = 0; i < lines.length; i++) {
    if (!document.body.classList.contains('booting')) return;   /* clicked through */
    const li = lines[i];
    const row = found.get(li.dataset.for);
    li.dataset.state = row ? String(row.state).toUpperCase() : 'READY';
    li.classList.add('up', row && row.ok === false ? 'off' : 'ok');
    fill.style.width = Math.round(((i + 1) / lines.length) * 100) + '%';
    await new Promise(r => setTimeout(r, BOOT_STEP));
  }
  await new Promise(r => setTimeout(r, 420));
  roomArrives();
}

async function greet() {
  let how = 'wake';
  try {
    const r = await fetch('/greeting?k=' + KEY);
    how = (await r.json()).greeting || 'wake';
  } catch (e) { /* the short one, then */ }
  if (how === 'boot') return bootSequence();
  requestAnimationFrame(roomArrives);    /* the short open: the room simply arrives */
}

greet();
