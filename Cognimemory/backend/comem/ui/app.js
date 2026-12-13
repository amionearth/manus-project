/* COMEM front-end. Plain JS, no build step, served locally by FastAPI. */
const COMEM = (() => {
  const token = () => localStorage.getItem('comem_token');
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const $ = (sel, root = document) => root.querySelector(sel);
  const fmt = (iso) => iso ? new Date(iso).toLocaleString([], {dateStyle: 'medium', timeStyle: 'short'}) : '';

  async function api(path, opts = {}) {
    const headers = Object.assign({}, opts.headers || {});
    if (token()) headers['Authorization'] = 'Bearer ' + token();
    if (opts.body && !(opts.body instanceof FormData)) {
      headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(opts.body);
    }
    const r = await fetch(path, {...opts, headers});
    if (r.status === 401) { location.href = '/login'; throw new Error('login required'); }
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.detail || ('HTTP ' + r.status));
    return data;
  }

  function who() {
    try { return JSON.parse(localStorage.getItem('comem_user') || 'null'); } catch { return null; }
  }

  function wireChrome() {
    const u = who();
    if ($('#who')) $('#who').textContent = u ? `${u.display_name} · ${u.role}` : '';
    if ($('#today')) $('#today').textContent = new Date().toLocaleDateString([], {weekday: 'long', day: 'numeric', month: 'long'});
    const out = $('#logout');
    if (out) out.onclick = async (e) => { e.preventDefault(); await api('/api/auth/logout', {method: 'POST'}); localStorage.clear(); location.href = '/login'; };
    document.querySelectorAll('.nav-item[data-page]').forEach(btn => {
      btn.onclick = () => {
        document.querySelectorAll('.nav-item').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        render(btn.dataset.page);
      };
    });
    refreshStatus();
    setInterval(refreshStatus, 15000);
  }

  async function refreshStatus() {
    try {
      const h = await api('/api/health');
      const jobs = h.jobs.by_status || {};
      const pending = (jobs.queued || 0) + (jobs.running || 0);
      if ($('#status-jobs')) {
        $('#status-jobs').textContent = h.background_paused ? 'Background paused for a live request' : `Background: ${pending} job(s)`;
        $('#status-jobs').className = 'pill ' + (h.background_paused ? 'warn' : 'ok');
      }
    } catch (e) { /* status is non-critical */ }
  }

  // ---------- caregiver pages ----------
  const pages = {
    async overview() {
      const d = await api('/api/dashboard');
      const ev = d.today_events.length ? d.today_events.map(e => `
        <div class="item"><div class="title">${esc(e.title || 'An event')}</div>
        <div class="when">${fmt(e.occurred_at)} · ${e.sources || ''} source(s) · ${e.people || ''} person(s)</div></div>`).join('')
        : '<div class="empty">Nothing captured yet today.</div>';
      const tasks = d.open_tasks.length ? d.open_tasks.map(t => `
        <div class="item"><div class="title">${esc(t.title)}</div>
        <div class="when">${t.due_at_local ? fmt(t.due_at_local) : 'No time set'} · ${esc(t.status)}</div></div>`).join('')
        : '<div class="empty">No reminders due.</div>';
      return `
        <h1>Good ${new Date().getHours() < 12 ? 'morning' : new Date().getHours() < 18 ? 'afternoon' : 'evening'}</h1>
        <p class="sub">A calm view of today's memories and reminders.</p>
        <div class="quick">
          <button data-go="assistant">Ask Memory</button>
          <button id="quick-remember">Remember This</button>
          <button data-go="timeline">Open Timeline</button>
        </div>
        <div class="grid three" style="margin-top:16px">
          <div class="card"><h3>Unknown people</h3><div class="q">${d.unknown_people}</div><div class="meta">Waiting to be named by family</div></div>
          <div class="card"><h3>Family messages today</h3><div class="q">${d.family_messages_today}</div><div class="meta"><a href="/family">Open family portal</a></div></div>
          <div class="card"><h3>Last capture</h3><div class="meta" style="margin-top:10px">${d.last_capture_at ? fmt(d.last_capture_at) : 'No capture yet'}</div></div>
        </div>
        <div class="grid two" style="margin-top:16px">
          <section class="card"><h2>Today</h2><div class="list">${ev}</div></section>
          <section class="card"><h2>Reminders</h2><div class="list">${tasks}</div>
            ${d.needs_scheduling.length ? `<p class="meta">${d.needs_scheduling.length} task(s) need a time.</p>` : ''}</section>
        </div>`;
    },
    async assistant() {
      return `
        <h1>Live Assistant</h1>
        <p class="sub">Ask a question in your own words. Answers always cite the evidence they used, or say they don't know.</p>
        <section class="card">
          <textarea id="question" placeholder="Who visited me yesterday?"></textarea>
          <div class="row" style="margin-top:12px">
            <button class="btn primary" id="ask">Ask</button>
            <button class="btn" id="ask-voice">Speak a question</button>
            <span class="muted" id="ask-state"></span>
          </div>
          <div id="answer-area"></div>
        </section>`;
    },
    async timeline() {
      const events = await api('/api/events?limit=50');
      const rows = events.map(e => `
        <div class="item" data-event="${esc(e.event_id)}">
          <div class="title">${esc(e.title || 'Untitled event')} <span class="when">${fmt(e.occurred_at)}</span></div>
          <div class="when">${e.sources} source(s) · ${e.people} person(s)</div>
        </div>`).join('') || '<div class="empty">No events yet. Captures appear here once they arrive.</div>';
      return `<h1>Memory Timeline</h1><p class="sub">Every row is a real captured event. Click one to see its evidence.</p>
        <div class="grid two"><section class="card"><div class="list">${rows}</div></section>
        <section class="card" id="event-detail"><div class="empty">Select an event.</div></section></div>`;
    },
    async people() {
      const people = await api('/api/people');
      const cards = people.map(p => `
        <div class="item">
          <div class="title">${esc(p.display_label)} <span class="tag ${esc(p.status)}">${esc(p.status)}</span></div>
          <div class="when">${p.encounters} encounter(s) · last ${p.last_seen ? fmt(p.last_seen) : 'never'}
            · voice: ${p.links.filter(l => l.module === 'voice').length} · face: ${p.links.filter(l => l.module === 'face').length}</div>
          <div class="row" style="margin-top:8px">
            <button class="btn" data-rename="${esc(p.person_id)}">Rename</button>
            <button class="btn" data-profile="${esc(p.person_id)}">Profile</button>
          </div>
        </div>`).join('') || '<div class="empty">Nobody registered yet.</div>';
      return `<h1>People</h1><p class="sub">One profile per person, shared by face and voice. Names are never guessed.</p>
        <div class="grid two"><section class="card"><div class="list">${cards}</div></section>
        <section class="card" id="person-detail"><div class="empty">Select a person.</div></section></div>`;
    },
    async photos() { return mediaPage('photo', 'Photos'); },
    async audio() { return mediaPage('audio', 'Audio'); },
    async tasks() {
      const tasks = await api('/api/tasks');
      const rows = tasks.map(t => `
        <div class="item">
          <div class="title">${esc(t.title)} <span class="tag">${esc(t.created_by)}</span></div>
          <div class="when">${t.due_at_local ? fmt(t.due_at_local) : 'Needs scheduling'} · ${esc(t.status)}
            ${t.medical ? (t.status === 'needs_scheduling'
              ? ' · medical (requires caregiver confirmation)'
              : ' · medical') : ''}</div>
          <div class="row" style="margin-top:8px">
            ${t.status === 'delivered' || t.status === 'pending' ? `<button class="btn" data-ack="${esc(t.task_id)}">Acknowledge</button>` : ''}
            ${t.status === 'delivered' ? `<button class="btn" data-snooze="${esc(t.task_id)}">Snooze 10 min</button>` : ''}
          </div>
        </div>`).join('') || '<div class="empty">No tasks.</div>';
      return `<h1>Tasks &amp; Reminders</h1><p class="sub">Acknowledging a reminder is not proof that the action happened.</p>
        <section class="card" style="margin-bottom:16px">
          <h2>New reminder</h2>
          <div class="row"><input id="task-title" placeholder="e.g. Call Anil" />
          <input id="task-due" type="datetime-local" />
          <button class="btn primary" id="task-create">Add</button></div>
        </section>
        <section class="card"><div class="list">${rows}</div></section>`;
    },
    async family() {
      return `<h1>Family</h1><p class="sub">Family messages are kept as evidence with their sender, never attributed to the patient.</p>
        <section class="card"><div id="family-thread" class="list"></div>
        <div class="row" style="margin-top:12px"><input id="family-msg" placeholder="Write a message..." />
        <button class="btn primary" id="family-send">Send</button></div></section>
        <p class="meta">The full family portal is at <a href="/family">/family</a>.</p>`;
    },
    async devices() {
      const [m, j] = await Promise.all([api('/api/models'), api('/api/jobs')]);
      const models = Object.entries(m).filter(([, v]) => v && typeof v === 'object').map(([k, v]) => `
        <div class="item"><div class="title">${esc(k)}</div>
        <div class="when">${v.available ? 'available' : 'not available'} · ${esc(v.path || v.model || '')}</div></div>`).join('');
      const jobs = j.jobs.slice(0, 15).map(x => `
        <div class="item"><div class="title">${esc(x.job_type)} · P${x.priority} <span class="tag">${esc(x.status)}</span></div>
        <div class="when">${fmt(x.created_at)} ${x.error ? '· ' + esc(x.error.slice(0, 120)) : ''}</div></div>`).join('')
        || '<div class="empty">No jobs yet.</div>';
      return `<h1>Device &amp; Models</h1><p class="sub">Diagnostics live here, away from the patient screens.</p>
        <p class="meta">Phone capture key (send as <code>X-Device-Key</code>; keep it private):
          <code>${esc(m.device_key || '')}</code></p>
        <div class="grid two"><section class="card"><h2>Models</h2><div class="list">${models}</div></section>
        <section class="card"><h2>Job queue</h2><div class="list">${jobs}</div></section></div>`;
    },
    async settings() {
      const u = who();
      return `<h1>Privacy &amp; Settings</h1>
        <div class="grid two">
          <section class="card"><h2>Local-first</h2>
            <p class="muted">All processing runs on this computer. The database is not encrypted at rest in v1; keep Windows BitLocker enabled and restrict the folder to your account.</p>
            <p class="muted">Default timezone: Asia/Kolkata. Timezone changes require a config edit and restart.</p></section>
          <section class="card"><h2>Your account</h2>
            <p>${esc(u ? u.display_name + ' (' + u.role + ')' : '')}</p>
            <a class="btn" href="/family">Family portal</a></section>
        </div>`;
    }
  };

  async function mediaPage(modality, title) {
    const sources = await api('/api/sources?modality=' + modality);
    const rows = sources.map(s => `
      <div class="item"><div class="title">${fmt(s.captured_at)} <span class="tag">${esc(s.modality)}</span></div>
      <div class="when">device ${esc(s.device_id)} · ${esc((s.sha256 || '').slice(0, 12))}</div>
      ${modality === 'photo' ? `<img class="thumb" loading="lazy" src="/api/media/${esc(s.source_id)}" alt="photo" />`
        : `<audio controls src="/api/media/${esc(s.source_id)}"></audio>`}
      </div>`).join('') || `<div class="empty">No ${modality} captured yet.</div>`;
    return `<h1>${title}</h1><p class="sub">Original media only. AI output never overwrites a recording or photo.</p>
      <section class="card"><div class="list">${rows}</div></section>`;
  }

  async function render(page) {
    const view = $('#view');
    if (!view) return;
    view.innerHTML = '<div class="empty">Loading…</div>';
    try {
      view.innerHTML = await (pages[page] || pages.overview)();
      bind(page);
    } catch (e) {
      view.innerHTML = `<div class="card"><h2>Could not load</h2><p class="error">${esc(e.message)}</p></div>`;
    }
  }

  function bind(page) {
    document.querySelectorAll('[data-go]').forEach(b => b.onclick = () => {
      document.querySelectorAll('.nav-item').forEach(x => x.classList.toggle('active', x.dataset.page === b.dataset.go));
      render(b.dataset.go);
    });
    if (page === 'overview') {
      const q = $('#quick-remember');
      if (q) q.onclick = async () => {
        const t = prompt('What should I remember?');
        if (!t) return;
        try {
          await api('/api/note', {method: 'POST', body: {question: t}});
          alert('Saved to memory.');
        } catch (e) { alert('Could not save: ' + e.message); }
      };
    }
    if (page === 'assistant') bindAssistant();
    if (page === 'timeline') bindTimeline();
    if (page === 'people') bindPeople();
    if (page === 'tasks') bindTasks();
    if (page === 'family') bindFamilyThread();
  }

  function renderAnswer(a) {
    const claims = (a.claims || []).map(c => `<div class="item"><span class="tag ${esc(c.kind)}">${esc(c.kind)}</span> ${esc(c.text)}</div>`).join('');
    const cites = (a.citations || []).map(c => `<code>${esc(c.type)}:${esc(c.id)}</code>`).join(' ');
    return `<div class="answer">${esc(a.spoken_answer)}</div>
      ${a.repeat_count > 1 ? `<p class="meta">Same question asked ${a.repeat_count} times recently.</p>` : ''}
      ${a.abstained ? '<p class="meta">The assistant abstained: no supporting evidence was found.</p>' : ''}
      <details class="evidence"><summary>Why this answer?</summary>
        <p>${esc(a.caregiver_answer)}</p>${claims}<p>Citations: ${cites || 'none'}</p>
        <p class="meta">${a.latency_ms} ms</p></details>`;
  }

  function bindAssistant() {
    const ask = async () => {
      const q = $('#question').value.trim();
      if (!q) return;
      $('#ask-state').textContent = 'Thinking…';
      try {
        const a = await api('/api/ask', {method: 'POST', body: {question: q}});
        $('#answer-area').innerHTML = renderAnswer(a);
        speak(a.spoken_answer);
      } catch (e) { $('#answer-area').innerHTML = `<p class="error">${esc(e.message)}</p>`; }
      $('#ask-state').textContent = '';
    };
    $('#ask').onclick = ask;
    $('#ask-voice').onclick = async () => {
      try {
        const blob = await recordOnce();
        $('#ask-state').textContent = 'Transcribing…';
        const fd = new FormData();
        fd.append('file', blob, 'question.webm');
        const a = await api('/api/ask/voice', {method: 'POST', body: fd});
        $('#question').value = a.question || '';
        $('#answer-area').innerHTML = renderAnswer(a);
      } catch (e) { $('#ask-state').textContent = e.message; }
      finally { $('#ask-state').textContent = ''; }
    };
  }

  function speak(text) {
    if (!text || !window.speechSynthesis) return;
    const u = new SpeechSynthesisUtterance(text);
    u.lang = 'en-IN'; u.rate = 0.95;
    speechSynthesis.cancel(); speechSynthesis.speak(u);
  }

  function recordOnce(ms = 6000) {
    return new Promise(async (resolve, reject) => {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({audio: true});
        const rec = new MediaRecorder(stream);
        const chunks = [];
        rec.ondataavailable = e => chunks.push(e.data);
        rec.onstop = () => { stream.getTracks().forEach(t => t.stop()); resolve(new Blob(chunks, {type: rec.mimeType})); };
        rec.start(); setTimeout(() => rec.stop(), ms);
      } catch (e) { reject(new Error('Microphone unavailable: ' + e.message)); }
    });
  }

  function bindTimeline() {
    document.querySelectorAll('[data-event]').forEach(el => el.onclick = async () => {
      const d = await api('/api/events/' + el.dataset.event);
      const utts = d.utterances.map(u => `<div class="item"><div class="when">${u.start_s?.toFixed(1)}s · ${esc(u.display_label)} <span class="tag ${esc(u.speaker_status)}">${esc(u.speaker_status)}</span></div>${esc(u.text)}</div>`).join('') || '<div class="empty">No transcript yet.</div>';
      const media = d.sources.map(s => s.modality === 'photo'
        ? `<img class="thumb" src="/api/media/${esc(s.source_id)}" />`
        : `<audio controls src="/api/media/${esc(s.source_id)}"></audio>`).join('');
      const ppl = d.people.map(p => `<span class="tag ${esc(p.status)}">${esc(p.name || 'Unknown')} (${esc(p.relation || '?')})</span>`).join('');
      $('#event-detail').innerHTML = `<h2>${esc(d.title || 'Event')}</h2><div class="meta">${fmt(d.occurred_at)}</div>
        <p>${ppl || '<span class="muted">No people linked.</span>'}</p>${media}
        <h3 style="margin-top:14px">Transcript</h3><div class="list">${utts}</div>`;
    });
  }

  function bindPeople() {
    document.querySelectorAll('[data-rename]').forEach(b => b.onclick = async () => {
      const name = prompt('Name'); if (!name) return;
      const relation = prompt('Relation (e.g. son, neighbour)', '') || '';
      await api(`/api/people/${b.dataset.rename}/rename`, {method: 'POST', body: {name, relation}});
      render('people');
    });
    document.querySelectorAll('[data-profile]').forEach(b => b.onclick = async () => {
      const p = await api('/api/people/' + b.dataset.profile);
      const links = p.links.map(l => `<div class="item">${esc(l.module)}: <code>${esc(l.external_id)}</code> · ${esc(l.status)}
        ${l.status === 'candidate' ? `<button class="btn" data-confirm="${esc(l.link_id)}">Confirm</button>` : ''}</div>`).join('') || '<div class="empty">No voice or face link yet.</div>';
      const evs = p.events.map(e => `<div class="item">${fmt(e.occurred_at)} · ${esc(e.title || 'Event')}</div>`).join('') || '<div class="empty">No encounters.</div>';
      $('#person-detail').innerHTML = `<h2>${esc(p.display_label)}</h2><p class="meta">${esc(p.status)} · consent: ${esc(p.consent)}</p>
        <h3>Identity links</h3><div class="list">${links}</div><h3>Encounters</h3><div class="list">${evs}</div>`;
      document.querySelectorAll('[data-confirm]').forEach(x => x.onclick = async () => {
        await api('/api/links/' + x.dataset.confirm + '/confirm', {method: 'POST'});
        render('people');
      });
    });
  }

  function bindTasks() {
    $('#task-create').onclick = async () => {
      const title = $('#task-title').value.trim(); if (!title) return;
      const due = $('#task-due').value || null;
      await api('/api/tasks', {method: 'POST', body: {title, due_local: due}});
      render('tasks');
    };
    document.querySelectorAll('[data-ack]').forEach(b => b.onclick = async () => {
      await api(`/api/tasks/${b.dataset.ack}/ack`, {method: 'POST', body: {kind: 'acknowledged'}});
      render('tasks');
    });
    document.querySelectorAll('[data-snooze]').forEach(b => b.onclick = async () => {
      await api(`/api/tasks/${b.dataset.snooze}/snooze`, {method: 'POST', body: {minutes: 10}});
      render('tasks');
    });
  }

  async function bindFamilyThread() {
    const t = $('#family-thread'); if (!t) return;
    const data = await api('/api/family/messages');
    t.innerHTML = data.messages.map(m => `<div class="item"><div class="when">${esc(m.role)} · ${esc(m.sender_name || m.role)} · ${fmt(m.created_at)}</div>${esc(m.text)}</div>`).join('') || '<div class="empty">No messages yet.</div>';
    $('#family-send').onclick = async () => {
      const text = $('#family-msg').value.trim(); if (!text) return;
      await api('/api/family/messages', {method: 'POST', body: {text}});
      render('family');
    };
  }

  // ---------- patient mode ----------
  function patient() {
    if (!token()) { location.href = '/login'; return; }
    const askCard = $('#ask-card'), rememberCard = $('#remember-card');
    $('#btn-ask').onclick = () => askCard.classList.toggle('hidden');
    $('#btn-remember').onclick = () => rememberCard.classList.toggle('hidden');
    $('#send').onclick = async () => {
      const q = $('#q').value.trim(); if (!q) return;
      $('#answer').textContent = 'Let me think…';
      try {
        const a = await api('/api/ask', {method: 'POST', body: {question: q}});
        $('#answer').textContent = a.spoken_answer;
        speak(a.spoken_answer);
      } catch (e) { $('#answer').textContent = 'Sorry, I could not answer: ' + e.message; }
    };
    $('#mic').onclick = async () => {
      $('#mic-state').textContent = 'Listening…';
      try {
        const blob = await recordOnce(7000);
        const fd = new FormData(); fd.append('file', blob, 'question.webm');
        $('#mic-state').textContent = 'Thinking…';
        const a = await api('/api/ask/voice', {method: 'POST', body: fd});
        $('#q').value = a.question || '';
        $('#answer').textContent = a.spoken_answer;
        speak(a.spoken_answer);
      } catch (e) { $('#mic-state').textContent = e.message; }
      finally { setTimeout(() => $('#mic-state').textContent = '', 2000); }
    };
    $('#save-note').onclick = async () => {
      const text = $('#note').value.trim(); if (!text) return;
      await api('/api/note', {method: 'POST', body: {text}});
      $('#note-state').textContent = 'Saved to your memories.';
      $('#note').value = '';
    };
    $('#mic-note').onclick = async () => {
      $('#note-state').textContent = 'Recording…';
      try {
        const blob = await recordOnce(10000);
        const fd = new FormData(); fd.append('file', blob, 'note.webm');
        fd.append('captured_at', new Date().toISOString());
        await api('/api/capture', {method: 'POST', body: fd});
        $('#note-state').textContent = 'Voice note saved. It will be understood in the background.';
      } catch (e) { $('#note-state').textContent = e.message; }
    };
    const out = $('#logout');
    if (out) out.onclick = async (e) => { e.preventDefault(); await api('/api/auth/logout', {method: 'POST'}); localStorage.clear(); location.href = '/login'; };
    $('#who').textContent = (who() || {}).display_name || '';
  }

  // ---------- family portal ----------
  async function family() {
    if (!token()) { location.href = '/login'; return; }
    $('#who').textContent = ((who() || {}).display_name || '');
    $('#logout').onclick = async (e) => { e.preventDefault(); await api('/api/auth/logout', {method: 'POST'}); localStorage.clear(); location.href = '/login'; };
    const load = async () => {
      const data = await api('/api/family/messages');
      $('#thread').innerHTML = data.messages.map(m => `<div class="item"><div class="when">${esc(m.role)} · ${esc(m.sender_name || m.role)} · ${fmt(m.created_at)}</div>${esc(m.text)}</div>`).join('') || '<div class="empty">No messages yet.</div>';
      $('#thread').scrollTop = 1e6;
      const people = await api('/api/people?include_unknown=true');
      const unknown = people.filter(p => p.status === 'unknown' || p.status === 'candidate');
      $('#unknowns').innerHTML = unknown.map(p => `<div class="item" data-unknown="${esc(p.person_id)}">
        <div class="title">${esc(p.display_label)} <span class="tag ${esc(p.status)}">${esc(p.status)}</span></div>
        <div class="when">${p.encounters} encounter(s)</div>
        <button class="btn" data-pick="${esc(p.person_id)}">Select</button></div>`).join('') || '<div class="empty">No unknown people to name.</div>';
      let selected = null;
      document.querySelectorAll('[data-pick]').forEach(b => b.onclick = () => {
        selected = b.dataset.pick;
        $('#name-state').textContent = 'Selected ' + selected;
      });
      $('#save-name').onclick = async () => {
        if (!selected) { $('#name-state').textContent = 'Select a person first.'; return; }
        const name = $('#new-name').value.trim(); if (!name) return;
        await api(`/api/people/${selected}/rename`, {method: 'POST', body: {name, relation: $('#new-relation').value}});
        $('#name-state').textContent = 'Saved. Past events will show the new name.';
        load();
      };
    };
    $('#send-msg').onclick = async () => {
      const text = $('#msg').value.trim(); if (!text) return;
      await api('/api/family/messages', {method: 'POST', body: {text}});
      $('#msg').value = '';
      load();
    };
    await load();
    setInterval(load, 10000);
  }

  function caregiver() {
    if (!token()) { location.href = '/login'; return; }
    wireChrome();
    render('overview');
  }

  return { caregiver, patient, family };
})();
