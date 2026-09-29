/* JARVIS where nothing can switch it off.
 *
 * This runs on Cloudflare's free plan - no card, no server, no machine to keep awake. It answers
 * your WhatsApp whether or not the Mac is on, remembers the conversation, and puts anything that
 * genuinely needs the Mac into a queue that the Mac drains the moment it wakes up.
 *
 * What it needs, all set in the dashboard (see cloud/README.md):
 *   secrets:  GROQ_KEY  WA_TOKEN  WA_PHONE_ID  VERIFY  LINK_SECRET  ALLOWED
 *   KV:       JARVIS  (a namespace bound under this name)
 */

const GRAPH = 'https://graph.facebook.com/v21.0';
const MODEL = 'openai/gpt-oss-120b';
const TURNS = 12;                    /* how much of the conversation is remembered */
const RULES =
  "You are JARVIS, Shivam's assistant. You address him as sir, briefly and drily - never servile. " +
  "Answer in at most three short sentences, no lists, no markdown.\n" +
  "You are running in the cloud. You have NO hands: you cannot see, start, stop, open, close, check " +
  "or change one single thing on his Mac, his camera, his files or his apps. So you must NEVER say " +
  "you have done, started, stopped, checked or halted anything - that is a lie, and he will believe " +
  "it and walk away while nothing happened.\n" +
  "If his message asks for ANYTHING to happen on his computer - start or stop something, hand " +
  "control, the camera, a screenshot, opening or closing an app or file, typing, the browser, " +
  "music, volume, what is on screen, battery, anything at all involving the machine - reply with " +
  "exactly LAPTOP: followed by his request in plain words, and nothing else. Say it once.\n" +
  "When you are not sure whether something needs the Mac, use LAPTOP:. Only answer directly when " +
  "the question is pure conversation or general knowledge that needs no machine of his.";

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname;
    try {
      if (path === '/wa' && request.method === 'GET') return verify(url, env);
      if (path === '/wa' && request.method === 'POST') return whatsapp(request, env);
      if (path === '/jobs') return jobs(request, url, env);
      if (path === '/ping') return text('awake');
      return text('no such page', 404);
    } catch (err) {
      console.log('failed: ' + err.stack);
      return text('ok');            /* never make Meta retry: it would do everything twice */
    }
  }
};

const text = (body, status = 200) => new Response(body, {status, headers: {'content-type': 'text/plain'}});
const json = (body, status = 200) => new Response(JSON.stringify(body), {status, headers: {'content-type': 'application/json'}});
const digits = (s) => String(s || '').replace(/\D/g, '');

/* Meta proves the address is yours once, by asking for a word you chose. */
function verify(url, env) {
  const asked = url.searchParams;
  if (asked.get('hub.mode') === 'subscribe' && asked.get('hub.verify_token') === env.VERIFY) {
    return text(asked.get('hub.challenge') || '');
  }
  return text('no', 403);
}

/* ---- a message arrives ------------------------------------------------------------------------ */

async function whatsapp(request, env) {
  const payload = await request.json().catch(() => ({}));
  const messages = read(payload);
  /* Answer Meta immediately and do the thinking afterwards: it re-sends anything it is not
     promptly told arrived, and a slow reply becomes the same request carried out twice. */
  for (const message of messages) await handle(message, env);
  return text('ok');
}

function read(payload) {
  const out = [];
  for (const entry of payload.entry || []) {
    for (const change of entry.changes || []) {
      for (const message of (change.value || {}).messages || []) {
        let body = '', voice = '';
        if (message.type === 'text') body = ((message.text || {}).body || '').trim();
        else if (message.type === 'interactive' || message.type === 'button') {
          const inner = message[message.type] || {};
          body = String(inner.text || (inner.button_reply || {}).title || (inner.list_reply || {}).title || '').trim();
        }
        else if (message.type === 'audio' || message.type === 'voice') {
          /* A voice note: the words come later, from `hear`. Meta sends an id, not the sound. */
          voice = String(((message.audio || message.voice) || {}).id || '');
        }
        if (body || voice) out.push({id: message.id, from: digits(message.from), text: body, voice});
      }
    }
  }
  return out;
}

async function handle(message, env) {
  const allowed = String(env.ALLOWED || '').split(',').map(digits).filter(Boolean);
  if (allowed.length && !allowed.includes(message.from)) return;
  if (await env.JARVIS.get('seen:' + message.id)) return;         /* a re-delivery, not a new order */
  await env.JARVIS.put('seen:' + message.id, '1', {expirationTtl: 3600});

  let heard = '';
  if (!message.text && message.voice) {
    heard = await hear(message.voice, env);
    if (!heard) {
      await say("I couldn't make out that voice note, sir - say it again, or type it.", message.from, env);
      return;
    }
    message.text = heard;
  }

  const history = JSON.parse((await env.JARVIS.get('history:' + message.from)) || '[]');
  let answer = await think(message.text, history, env);

  if (/LAPTOP:/i.test(answer)) {
    /* Whatever follows the LAST marker is the request - a model being helpful sometimes repeats
       itself, "do the thingLAPTOP: do the thing", and the Mac should not be handed that. */
    const job = answer.split(/LAPTOP:\s*/i).pop().trim();
    await queue(job, message.from, env);
    answer = "Over to the Mac, sir - I'll tell you what it says.";
  }
  history.push({role: 'user', content: message.text}, {role: 'assistant', content: answer});
  await env.JARVIS.put('history:' + message.from, JSON.stringify(history.slice(-TURNS)),
                       {expirationTtl: 86400});
  /* Say back what was heard, once, above the answer. A misheard word otherwise makes the reply
     baffling rather than wrong, and you cannot tell which from the answer alone. */
  await say(heard ? '\u201c' + heard + '\u201d\n\n' + answer : answer, message.from, env);
}

async function think(request, history, env) {
  const res = await fetch('https://api.groq.com/openai/v1/chat/completions', {
    method: 'POST',
    headers: {'content-type': 'application/json', authorization: 'Bearer ' + env.GROQ_KEY},
    body: JSON.stringify({
      model: env.MODEL || MODEL, max_tokens: 400,
      messages: [{role: 'system', content: RULES}, ...history, {role: 'user', content: request}]
    })
  });
  if (!res.ok) return 'My thinking is out of reach for the moment, sir (' + res.status + ').';
  const body = await res.json();
  return ((body.choices || [{}])[0].message || {}).content?.trim()
         || "I've nothing useful to say to that, sir.";
}

/* A voice note, turned into words. Meta hands over an id; the sound itself has to be fetched with
   the same token, and Groq's Whisper turns it into text. Nothing is stored: the audio exists for the
   length of this request and the transcription goes the same way as a typed message would. */
async function hear(mediaId, env) {
  try {
    const found = await fetch(GRAPH + '/' + mediaId, {
      headers: {authorization: 'Bearer ' + env.WA_TOKEN}});
    const where = (await found.json().catch(() => ({}))).url;
    if (!where) return '';
    const sound = await fetch(where, {headers: {authorization: 'Bearer ' + env.WA_TOKEN}});
    if (!sound.ok) return '';
    const form = new FormData();
    form.append('file', await sound.blob(), 'note.ogg');
    form.append('model', 'whisper-large-v3-turbo');
    form.append('response_format', 'text');
    const words = await fetch('https://api.groq.com/openai/v1/audio/transcriptions', {
      method: 'POST', headers: {authorization: 'Bearer ' + env.GROQ_KEY}, body: form});
    if (!words.ok) return '';
    return (await words.text()).trim().slice(0, 1500);
  } catch (e) {
    return '';
  }
}

async function say(body, to, env) {
  await fetch(GRAPH + '/' + env.WA_PHONE_ID + '/messages', {
    method: 'POST',
    headers: {'content-type': 'application/json', authorization: 'Bearer ' + env.WA_TOKEN},
    body: JSON.stringify({messaging_product: 'whatsapp', to: digits(to), type: 'text',
                          text: {body: String(body).slice(0, 3900)}})
  });
}

/* ---- the queue the Mac drains ------------------------------------------------------------------ */

async function queue(job, from, env) {
  const all = JSON.parse((await env.JARVIS.get('queue')) || '[]');
  all.push({id: crypto.randomUUID(), text: job, from: from, at: Date.now()});
  await env.JARVIS.put('queue', JSON.stringify(all.slice(-50)));
}

/* The Mac asks for work with GET, and reports what it did with POST. Both need the shared secret -
   this is the one door into your Mac's to-do list. */
async function jobs(request, url, env) {
  if (url.searchParams.get('s') !== env.LINK_SECRET) return text('no', 403);
  if (request.method === 'GET') {
    const all = JSON.parse((await env.JARVIS.get('queue')) || '[]');
    if (all.length) await env.JARVIS.put('queue', '[]');
    return json({jobs: all});
  }
  if (request.method === 'POST') {
    const done = await request.json().catch(() => ({}));
    if (done.text && done.to) await say(done.text, done.to, env);
    return json({ok: true});
  }
  return text('no such method', 405);
}
