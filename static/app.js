const $ = (id) => document.getElementById(id);
const state = { showSources: (() => { const q = new URLSearchParams(location.search).get('sources'); if (q !== null) return q === '1'; try { return localStorage.getItem('clause-studio-show-sources') === '1'; } catch { return false; } })(), lang: (() => { try { return localStorage.getItem('clause-studio-lang') || (navigator.language.startsWith('de') ? 'de' : 'en'); } catch { return 'de'; } })(), sid: null, mode: 'review', sessions: [], files: [], messages: [], preferences: [], tab: 'sources', query: '', offset: 0, results: [], health: {}, providers: null, loginTimer: null };

const I18N = [
  // [selector, English, German, attribute]
  ['#new-session span', 'New conversation', 'Neues Gespräch'],
  ['#open-workspace span', 'Workspace', 'Arbeitsbereich'],
  ['#open-skills span', 'How it works', 'So funktioniert es'],
  ['#open-settings span', 'Settings', 'Einstellungen'],
  ['.chat-header .eyebrow', 'LEGAL DOCUMENT WORKSPACE', 'RECHTS-ARBEITSBEREICH'],
  ['.chat-header h1', 'Good evening', 'Guten Abend'],
  ['#welcome h2', 'What would you like to work on?', 'Woran möchten Sie arbeiten?'],
  ['#welcome p', 'Create a contract from your details, or upload one to check clauses and prepare a revised draft.', 'Erstellen Sie einen Vertrag aus Ihren Angaben oder laden Sie einen hoch, um Klauseln prüfen zu lassen.'],
  ['#start-create strong', 'Create a contract', 'Vertrag erstellen'],
  ['#start-create small', 'Start with a few essential details', 'Mit wenigen wichtigen Angaben starten'],
  ['#start-review strong', 'Review a contract', 'Vertrag prüfen'],
  ['#start-review small', 'Find issues and suggested changes', 'Probleme und Änderungsvorschläge finden'],
  ['.compose-hint', 'Sources are shown with each finding', 'Zu jeder Aussage wird die Quelle angezeigt'],
  ['#message-input', 'Ask about a contract, or describe what you need...', 'Fragen Sie zu einem Vertrag oder beschreiben Sie Ihr Anliegen …', 'placeholder'],
  ['.footnote', 'Drafts are for review. Check important terms before use.', 'Entwürfe dienen der Prüfung. Keine Rechtsberatung.'],
  ['.document-header .eyebrow', 'DOCUMENT WORKSPACE', 'DOKUMENT'],
  ['#empty-document h3', 'A space for the work itself', 'Platz für das Ergebnis'],
  ['#empty-document p', 'Upload a contract to inspect it here. A new draft will appear as a PDF when it is ready.', 'Laden Sie einen Vertrag hoch, um ihn hier anzusehen. Der Bericht erscheint hier als PDF.'],
  ['#download', '↓ Download PDF', '↓ PDF herunterladen'],
];
const T = {
  en: { review: 'Review mode', create: 'Create mode', missing: 'missing – asked', rejected: 'citation(s) rejected (source not retrieved)', removed: 'uncited statement(s) removed', changed: 'Changed', updated: 'updated', steps: 'Steps', thinking: ['Reading your question…', 'Searching your document…', 'Reading the law in RIS…', 'Checking the sources…', 'Writing the answer…'], waiting: 'Waiting for the answer…', newConversation: 'New conversation', rename: 'Rename', delete: 'Delete', deleteConfirm: 'Delete from list?', yes: 'Yes', no: 'No', ready: 'Agent ready', connect: 'Connect an agent', pinpoint: 'reference not found in RIS structure', checklistTitle: 'Details:', askingNow: 'Being asked now', allCollected: 'All criteria met' },
  de: { review: 'Prüfmodus', create: 'Erstellmodus', missing: 'fehlt – nachgefragt', rejected: 'Zitat(e) verworfen (Quelle nicht abgerufen)', removed: 'unbelegte Aussage(n) entfernt', changed: 'Geändert', updated: 'aktualisiert', steps: 'Schritte', thinking: ['Lese Ihre Frage…', 'Durchsuche Ihr Dokument…', 'Lese das Gesetz im RIS…', 'Prüfe die Quellen…', 'Formuliere die Antwort…'], waiting: 'Warte auf die Antwort…', newConversation: 'Neues Gespräch', rename: 'Umbenennen', delete: 'Löschen', deleteConfirm: 'Aus der Liste löschen?', yes: 'Ja', no: 'Nein', ready: 'Agent bereit', connect: 'Agent verbinden', pinpoint: 'Fundstelle nicht in der RIS-Struktur gefunden', checklistTitle: 'Angaben:', askingNow: 'Wird gerade erfragt', allCollected: 'Alle Kriterien erfüllt' },
};
// German checklist labels (the API only returns the English label); unknown names fall back to the API label
const LABEL_DE = {
  contract_type: 'Vertragsart', consumer_status: 'Privatperson', contract_date: 'Abschlussdatum', clause_text: 'Zu prüfende Klausel',
  counterparty: 'Vertragspartner', parties: 'Vertragsparteien', subject: 'Vertragsgegenstand', price: 'Preis', start_date: 'Beginn',
  event_name: 'Name der Veranstaltung', municipality: 'Gemeinde', event_date: 'Datum', expected_attendees: 'Erwartete Besucher',
  venue_type: 'Veranstaltungsort', alcohol_served: 'Alkoholausschank', amplified_music: 'Verstärkte Musik',
};
function t(key) { return T[state.lang][key]; }
function applyLang() {
  for (const [sel, en, de, attr] of I18N) {
    const el = document.querySelector(sel); if (!el) continue;
    const value = state.lang === 'de' ? de : en;
    if (attr) el.setAttribute(attr, value); else if (sel === '.chat-header h1') el.firstChild.textContent = value; else el.textContent = value;
  }
  document.documentElement.lang = state.lang;
  $('lang-toggle').textContent = state.lang === 'de' ? 'EN' : 'DE';
  updateMode(); refreshHealth(); applySourcesMode();
  if (typeof renderLawyerButton === 'function' && $('ask-lawyer')) renderLawyerButton();
}
async function api(path, options = {}) {
  const r = await fetch(path, options);
  let body;
  try { body = await r.json(); } catch { body = {}; }
  if (!r.ok) throw new Error(body.detail || `Request failed (${r.status})`);
  return body;
}
function h(tag, className = '', text = '') {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text) el.textContent = text;
  return el;
}
const SHOW_DETAILS = new URLSearchParams(location.search).has('details');  // technical panel only with ?details=1
function appendFacts(result) {
  if (!SHOW_DETAILS) return;
  const msgs = $('messages').querySelectorAll('.message.assistant');
  const el = msgs[msgs.length - 1]; if (!el || !result.parameters) return;
  const box = h('div', 'facts'); const table = h('table');
  for (const [name, item] of Object.entries(result.parameters)) {
    const tr = h('tr'); const src = item.source || {};
    tr.append(h('td', 'ok', '✓ ' + name), h('td', '', String(item.value).slice(0, 90)),
      h('td', '', src.type === 'file' ? `file p.${src.page}` : (src.type || '')));
    table.appendChild(tr);
  }
  for (const name of result.missing || []) { const tr = h('tr'); tr.append(h('td', 'missing', '? ' + name), h('td', 'missing', t('missing')), h('td')); table.appendChild(tr); }
  box.appendChild(table);
  const notes = [];
  for (const m of result.mapping_checks || []) notes.push(`Mapping ${m.law} § ${m.paragraph} ${m.pinpoint || ''}: ${m.status}`);
  if ((result.rejected_citations || []).length) notes.push(`${result.rejected_citations.length} ${t('rejected')}`);
  if ((result.dropped_claims || []).length) notes.push(`${result.dropped_claims.length} ${t('removed')}`);
  for (const c of result.citations || []) if (c.pinpoint_verified === false) notes.push(`${c.pinpoint_claimed}: ${t('pinpoint')}`);
  if ((result.kept_sections || []).length || (result.updated_sections || []).length && (result.changed_parameters || []).length)
    notes.push(`${t('changed')}: ${(result.changed_parameters || []).join(', ') || '–'} → ${t('updated')} ${(result.updated_sections || []).join(', ') || '–'}`);
  const steps = (result.steps || []).map(s => s.type === 'web' ? 'web' : s.type === 'ris' ? `RIS ${s.law} § ${s.paragraph} (${s.as_of})` : s.type === 'search' ? `search "${s.query}"` : s.type === 'file' ? `page ${s.pages}` : s.type);
  if (steps.length) notes.push(t('steps') + ': ' + steps.join(' → '));
  for (const n of notes) box.appendChild(h('div', /rejected|removed|not_|verworfen|entfernt|nicht in der/.test(n) ? 'warn' : '', n));
  el.appendChild(box);
}
// ---- progress checklist: a tray that drops out of the latest agent reply while required details are missing
const domainCache = {};
function domainInfo(id) {
  return domainCache[id] ||= api(`/api/domains/${encodeURIComponent(id)}`).catch(e => { delete domainCache[id]; throw e; });
}
function friendlyLabel(p) {
  if (state.lang === 'de' && LABEL_DE[p.name]) return LABEL_DE[p.name];
  return String(p.label || '').replace(/\s*\([^)]*\)/g, '').trim() || p.label;  // "Start date (YYYY-MM-DD)" -> "Start date"
}
async function trayContent(result, mode) {
  const missing = result.missing || [];
  if (!missing.length) return [h('span', 'check-item done', '✓ ' + t('allCollected'))];
  const info = await domainInfo(result.domain);  // no labels -> throws -> no tray (never show technical names)
  const items = info.parameters.filter(p => (p.required_in || []).includes(mode) || missing.includes(p.name));
  const done = items.filter(p => !missing.includes(p.name));
  const open = missing.map(name => items.find(p => p.name === name)).filter(Boolean);  // missing[0] = asked now
  return [h('span', 'checklist-title', t('checklistTitle')),
    ...done.map(p => h('span', 'check-item done', '✓ ' + friendlyLabel(p))),
    ...open.map((p, i) => { const el = h('span', `check-item ${i === 0 ? 'current' : ''}`, '◻ ' + friendlyLabel(p)); if (i === 0) el.title = t('askingNow'); return el; })];
}
function openTray(bubble, content) {
  const tray = h('div', 'reply-tray'), clip = h('div', 'reply-tray-clip'), body = h('div', 'reply-tray-body');
  tray.setAttribute('aria-live', 'polite'); body.append(...content); clip.appendChild(body); tray.appendChild(clip);
  bubble.after(tray);
  requestAnimationFrame(() => requestAnimationFrame(() => tray.classList.add('open')));  // start collapsed, then slide down
  return tray;
}
function closeTray(tray) {
  if (!tray) return;
  tray.classList.remove('open', 'busy');  // slide back up, then remove
  setTimeout(() => tray.remove(), 400);
}
let trayRun = 0;
function hideChecklist() { trayRun++; clearTimeout(state.trayTimer); closeTray(state.tray); state.tray = null; }
async function renderChecklist(result, bubble, mode = state.mode) {
  const run = ++trayRun; clearTimeout(state.trayTimer);
  closeTray(state.tray); state.tray = null;  // the previous reply's tray goes back up
  const met = !(result.missing || []).length;
  const alreadyMet = !!state.status?.met;    // later edits after the report don't repeat "all criteria met"
  state.status = { result, mode, met };
  if (!bubble || (met && alreadyMet)) return;
  let content;
  try { content = await trayContent(result, mode); } catch { return; }
  if (run !== trayRun) return;  // a newer reply or a reset arrived meanwhile
  const tray = state.tray = openTray(bubble, content);
  if (met) state.trayTimer = setTimeout(() => { if (state.tray === tray) { closeTray(tray); state.tray = null; } }, 3000);
}
async function relabelTray() {  // language switch: same tray, new labels, no animation
  const tray = state.tray, status = state.status;
  if (!tray || !status) return;
  try { const content = await trayContent(status.result, status.mode); if (state.tray === tray) tray.querySelector('.reply-tray-body').replaceChildren(...content); } catch {}
}
// ---- thinking state: animated bubble with rotating messages while the answer is prepared (10–30 s)
function startThinking() {
  const bubble = h('div', 'message thinking'); bubble.setAttribute('role', 'status');
  const dots = h('span', 'thinking-dots'); dots.setAttribute('aria-hidden', 'true'); dots.append(h('span'), h('span'), h('span'));
  const label = h('span', 'thinking-text'); bubble.append(dots, label);
  $('messages').appendChild(bubble); $('chat-scroll').scrollTop = $('chat-scroll').scrollHeight;
  // pipeline order; the document step only when a file is uploaded; afterwards loop over the last three
  const hasFile = state.files.length > 0;
  const lines = () => t('thinking').filter((_, i) => i !== 1 || hasFile);  // re-read each tick: follows a language switch
  let n = 0;
  const text = () => { const l = lines(); return n < l.length ? l[n] : l.slice(-3)[(n - l.length) % 3]; };
  label.textContent = text();
  const timer = setInterval(() => {
    n++; label.classList.add('fade');
    setTimeout(() => { label.textContent = text(); label.classList.remove('fade'); }, 250);
  }, 3500);
  return () => { clearInterval(timer); bubble.remove(); };
}
function appendMessage(role, text, citations = []) {
  $('welcome').classList.add('hidden');
  // plain text for end users: drop simple markdown (**bold**, # headings) the model may still emit
  const clean = String(text || '').replace(/\*\*(.+?)\*\*/g, '$1').replace(/^#{1,6}\s+/gm, '');
  const el = h('div', `message ${role}`, clean);
  // sources are one click away, not shown by default
  const shown = citations.filter(c => (c.file_id && c.page) || /^https:\/\//.test(c.url || c.citation_url || ''));
  let target = el;
  if (shown.length) {
    target = h('details', 'msg-sources');
    target.appendChild(h('summary', '', `${state.lang === 'de' ? 'Quellen' : 'Sources'} (${shown.length})`));
    el.appendChild(target);
  }
  for (const source of shown) {
    if (source.file_id && source.page) {
      const label = `${source.filename || source.title || 'Uploaded file'} · page ${source.page}`;
      const button = h('button', 'cite cite-button', label);
      button.onclick = () => openCitationPage(source.file_id, Number(source.page));
      target.appendChild(button);
      if (source.quote) target.appendChild(h('span', 'quote', `„${source.quote}“`));
      continue;
    }
    const url = source.url || source.citation_url;
    if (!url || !/^https:\/\//.test(url)) continue;
    const a = h('a', 'cite', `${source.label || source.title || source.law || 'Source'} · ${source.attribution || (url.includes('ris.bka.gv.at') ? 'Datenquelle: RIS' : 'Source')}`);
    a.href = url; a.target = '_blank'; a.rel = 'noopener noreferrer'; target.appendChild(a);
    if (source.quote) target.appendChild(h('span', 'quote', `„${source.quote}“`));
  }
  $('messages').appendChild(el);
  $('chat-scroll').scrollTop = $('chat-scroll').scrollHeight;
  return el;
}
async function openCitationPage(fileId, page) {
  let libDoc = null;
  try {
    const file = state.files.find(item => item.id === fileId);
    if (file && file.filename.toLowerCase().endsWith('.pdf')) {
      showFile(file);
      $('draft-view').classList.add('hidden');
      $('pdf-frame').src = `/api/sessions/${state.sid}/files/${fileId}#page=${page}&toolbar=0&navpanes=0&view=FitH`;
    } else if (!file && (libDoc = (await api('/api/library')).find(d => d.file_id === fileId)) && libDoc.filename.toLowerCase().endsWith('.pdf')) {
      const doc = libDoc;
      $('document-title').textContent = doc.title || doc.filename;
      $('empty-document').classList.add('hidden'); $('text-preview').classList.add('hidden');
      $('draft-view').classList.add('hidden');
      $('pdf-frame').src = `/api/library/${fileId}/file#page=${page}&toolbar=0&navpanes=0&view=FitH`; $('pdf-frame').classList.remove('hidden');
      $('page-hint').textContent = `Library · page ${page}`;
    } else {
      const endpoint = file ? `/api/sessions/${state.sid}/files/${fileId}/window` : `/api/library/${fileId}/window`;
      const data = await api(`${endpoint}?page=${page}&radius=2`);
      $('document-title').textContent = file?.filename || 'Source document';
      hideStage();
      $('text-preview').textContent = data.pages.map(p => `Page ${p.page}\n${p.text}`).join('\n\n');
      $('text-preview').classList.remove('hidden');
      $('page-hint').textContent = `Source page ${page} with surrounding pages`;
    }
  } catch (error) { appendMessage('system', error.message); }
}
// inline SVG icons: render everywhere (emoji like 🗑 need an emoji font and can show up as an empty box)
const ICON_ATTRS = 'viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"';
const ICON_PENCIL = `<svg ${ICON_ATTRS}><path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>`;
const ICON_TRASH = `<svg ${ICON_ATTRS}><path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M19 6l-1 14H6L5 6"/><path d="M10 11v6M14 11v6"/></svg>`;
// ---- conversation list: lives in this browser's localStorage as [{id, title, renamed?, at?}]; `at` = last activity (ISO)
function saveSessions() { localStorage.setItem('clause-studio-sessions', JSON.stringify(state.sessions)); }
function sortedSessions() {  // most recent activity first; entries without a date keep "newest added first" at the end
  const order = new Map(state.sessions.map((s, i) => [s.id, i]));
  return state.sessions.slice().sort((a, b) => (b.at || '').localeCompare(a.at || '') || order.get(b.id) - order.get(a.id));
}
function sessionTitle(item) { return item.renamed ? item.title : (item.title && item.title !== 'New conversation' ? item.title : t('newConversation')); }
function sessionDate(iso) {  // "12 Nov" (de: "12. Nov."), with the year when it is not this year
  const d = new Date(iso); if (isNaN(d)) return '';
  const opts = { day: 'numeric', month: 'short', ...(d.getFullYear() !== new Date().getFullYear() && { year: 'numeric' }) };
  return d.toLocaleDateString(state.lang === 'de' ? 'de-AT' : 'en-GB', opts);
}
function touchSession(sid) {
  const item = state.sessions.find(x => x.id === sid); if (!item) return;
  item.at = new Date().toISOString(); saveSessions(); renderSessionList();
}
async function backfillSessionDates() {  // older entries have no date: take the last message's time once, then it is stored
  const todo = state.sessions.filter(s => !s.at);
  await Promise.all(todo.map(async item => {
    try {
      const last = (await api(`/api/sessions/${item.id}`)).messages.at(-1)?.created_at;  // SQLite UTC "YYYY-MM-DD HH:MM:SS"
      if (last) item.at = new Date(last.replace(' ', 'T') + 'Z').toISOString();
    } catch { /* unknown on this server: no date */ }
  }));
  if (todo.some(s => s.at)) { saveSessions(); renderSessionList(); }
}
function renderSessionList() {
  const list = $('session-list'); list.replaceChildren();
  const edit = state.sessionEdit || {};
  for (const item of sortedSessions()) {
    const row = h('div', `session-row ${item.id === state.sid ? 'active' : ''}`);
    if (edit.id === item.id && edit.mode === 'rename') {
      const input = h('input', 'session-rename'); input.value = sessionTitle(item); input.maxLength = 80;
      input.setAttribute('aria-label', t('rename'));
      let done = false;
      const finish = save => {
        if (done) return; done = true; state.sessionEdit = null;
        const value = input.value.trim();
        if (save && value) { item.title = value; item.renamed = true; saveSessions(); }  // empty name keeps the old one
        renderSessionList();
      };
      input.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); finish(true); } else if (e.key === 'Escape') finish(false); };
      input.onblur = () => finish(true);
      row.appendChild(input); list.appendChild(row);
      requestAnimationFrame(() => { input.focus(); input.select(); });
      continue;
    }
    if (edit.id === item.id && edit.mode === 'delete') {
      row.classList.add('confirm');
      const yes = h('button', 'session-confirm danger', t('yes')), no = h('button', 'session-confirm', t('no'));
      yes.onclick = () => deleteSession(item.id);
      no.onclick = () => { state.sessionEdit = null; renderSessionList(); };
      row.onkeydown = e => { if (e.key === 'Escape') no.onclick(); };
      row.append(h('span', 'session-confirm-text', t('deleteConfirm')), yes, no); list.appendChild(row);
      requestAnimationFrame(() => no.focus());
      continue;
    }
    const button = h('button', 'session-item');
    button.append(h('span', 'session-title', sessionTitle(item)));
    if (item.at) button.append(h('span', 'session-date', sessionDate(item.at)));
    button.title = sessionTitle(item);
    button.onclick = () => loadSession(item.id);
    const actions = h('span', 'session-actions');
    const rename = h('button', 'session-action'), del = h('button', 'session-action delete');
    rename.innerHTML = ICON_PENCIL; del.innerHTML = ICON_TRASH;
    rename.title = t('rename'); rename.setAttribute('aria-label', `${t('rename')}: ${sessionTitle(item)}`);
    del.title = t('delete'); del.setAttribute('aria-label', `${t('delete')}: ${sessionTitle(item)}`);
    rename.onclick = () => { state.sessionEdit = { id: item.id, mode: 'rename' }; renderSessionList(); };
    del.onclick = () => { state.sessionEdit = { id: item.id, mode: 'delete' }; renderSessionList(); };
    actions.append(rename, del); row.append(button, actions); list.appendChild(row);
  }
}
async function deleteSession(sid) {  // removes it from this browser's list; the server keeps the data in data/
  state.sessionEdit = null;
  state.sessions = state.sessions.filter(s => s.id !== sid); saveSessions();
  if (sid !== state.sid) { renderSessionList(); return; }
  const next = sortedSessions()[0];
  try { if (next) await loadSession(next.id); else await newSession(); } catch { await newSession(); }
}
async function newSession() {
  const data = await api('/api/sessions', { method: 'POST' });
  state.sessions.push({ id: data.id, title: 'New conversation', at: new Date().toISOString() });
  saveSessions();
  await loadSession(data.id);
}
async function loadSession(sid) {
  const data = await api(`/api/sessions/${sid}`);
  state.sid = sid; state.files = data.files; state.messages = data.messages; state.preferences = data.preferences;
  clearFocus(); state.lawyer = null; state.lastDraft = null; refreshLawyer();
  // restore the conversation's mode and domain (a create-mode draft must not reopen in review mode)
  state.mode = data.mode || (data.draft_url ? 'create' : 'review'); updateMode();
  if (data.domain && [...$('domain-select').options].some(o => o.value === data.domain)) $('domain-select').value = data.domain;
  localStorage.setItem('clause-studio-current', sid);
  hideChecklist(); state.status = data.draft_url ? { met: true } : null;
  $('messages').replaceChildren();
  $('welcome').classList.toggle('hidden', state.messages.length > 0);
  for (const msg of state.messages) appendMessage(msg.role, msg.text);
  renderSessionList();
  if (data.draft_url) showDraft(data.draft_url, data.draft?.title, data.draft);
  else if (state.files.length) showFile(state.files[state.files.length - 1]);
  else showEmpty();
}
function showEmpty() {
  $('draft-view').classList.add('hidden'); $('open-sources').classList.add('hidden');
  $('findings-view').classList.add('hidden'); $('open-findings').classList.add('hidden'); state.lastDraft = null;
  renderLawyerButton();
  $('document-title').textContent = 'Your document';
  $('empty-document').classList.remove('hidden');
  $('pdf-frame').classList.add('hidden');
  $('text-preview').classList.add('hidden');
  $('download').classList.add('hidden');
  $('office-viewer').classList.add('hidden');
}
function showFile(file) {
  $('document-title').textContent = file.filename;
  $('draft-view').classList.add('hidden'); $('open-sources').classList.add('hidden');
  $('findings-view').classList.add('hidden'); $('open-findings').classList.add('hidden');
  $('empty-document').classList.add('hidden');
  $('download').classList.add('hidden');
  $('office-viewer').classList.add('hidden');
  if (file.filename.toLowerCase().endsWith('.pdf')) {
    $('text-preview').classList.add('hidden');
    $('pdf-frame').src = `/api/sessions/${state.sid}/files/${file.id}#toolbar=0&navpanes=0&view=FitH`;
    $('pdf-frame').classList.remove('hidden');
  } else {
    $('pdf-frame').classList.add('hidden');
    $('text-preview').classList.remove('hidden');
    api(`/api/sessions/${state.sid}/files/${file.id}/window?page=1&radius=2`).then(data => {
      $('text-preview').textContent = data.pages.map(p => `Page ${p.page}\n${p.text}`).join('\n\n');
    });
  }
  $('page-hint').textContent = `${file.page_count} indexed page${file.page_count === 1 ? '' : 's'}`;
}
const MARK_RE = /\s*\[(\d+)\]/g;
function stripMarks(text) { return String(text || '').replace(MARK_RE, ''); }
function markNumbers(text) { return [...String(text || '').matchAll(MARK_RE)].map(m => Number(m[1])); }
function tr(de, en) { return state.lang === 'de' ? de : en; }

// one floating card for all tags: full source on hover/focus (content set as text, never HTML)
function tipEl() {
  let tip = document.getElementById('tag-tip');
  if (!tip) { tip = h('div', 'tag-tip hidden'); tip.id = 'tag-tip'; tip.setAttribute('role', 'tooltip'); document.body.appendChild(tip); }
  return tip;
}
function showTip(anchor, lines) {
  const tip = tipEl(); tip.replaceChildren();
  for (const [cls, text] of lines) if (text) tip.appendChild(h('div', cls, text));
  tip.classList.remove('hidden');
  const r = anchor.getBoundingClientRect(), w = Math.min(380, window.innerWidth - 24);
  tip.style.width = w + 'px';
  tip.style.left = Math.max(12, Math.min(r.left, window.innerWidth - w - 12)) + 'px';
  const below = r.bottom + 8, height = tip.offsetHeight;
  tip.style.top = (below + height > window.innerHeight - 8 ? Math.max(8, r.top - height - 8) : below) + 'px';
}
function hideTip() { tipEl().classList.add('hidden'); }
function makeTag(kind, text, lines, onClick) {
  const tag = h(onClick ? 'button' : 'span', `src-tag tag-${kind}`, text);
  tag.tabIndex = 0;
  tag.onmouseenter = tag.onfocus = () => showTip(tag, lines);
  tag.onmouseleave = tag.onblur = hideTip;
  if (onClick) { tag.type = 'button'; tag.onclick = e => { e.preventDefault(); hideTip(); onClick(); }; }
  return tag;
}
function citationTag(c) {
  if (!c) return null;
  const quote = c.quote ? `„${c.quote}“` : '';
  if (c.type === 'ris' || /ris\.bka\.gv\.at/.test(c.url || '')) {
    const label = String(c.label || '').replace(/\s*\(Fassung[^)]*\)/, '');
    return makeTag('ris', `RIS · ${label}`, [['tip-title', c.label], ['tip-attr', c.attribution || 'Datenquelle: RIS'], ['tip-quote', quote],
      ['tip-hint', tr('Klicken öffnet den Paragraphen im RIS', 'Click to open the paragraph in RIS')]],
      () => window.open(c.url, '_blank', 'noopener'));
  }
  if (c.file_id && c.page) {
    return makeTag('file', `${tr('Dokument', 'Document')} · ${tr('S.', 'p.')} ${c.page}`,
      [['tip-title', c.label || c.filename], ['tip-quote', quote], ['tip-hint', tr('Klicken öffnet die Seite', 'Click to open the page')]],
      () => openCitationPage(c.file_id, Number(c.page)));
  }
  if (c.url) {
    const host = c.url.replace(/^https?:\/\/(www\.)?/, '').split('/')[0];
    return makeTag('web', host, [['tip-title', c.label], ['tip-attr', c.attribution], ['tip-quote', quote],
      ['tip-hint', tr('Klicken öffnet die Seite', 'Click to open the page')]], () => window.open(c.url, '_blank', 'noopener'));
  }
  return null;
}
function focusChatMessage(text) {
  const target = [...document.querySelectorAll('.message.user')].find(m => m.textContent.trim() === String(text || '').trim());
  if (!target) return;
  target.scrollIntoView({ behavior: 'smooth', block: 'center' });
  target.classList.add('flash'); setTimeout(() => target.classList.remove('flash'), 1400);
}
function factTag(f) {
  const s = f.source || {};
  const value = `${f.label}: ${f.value}`;
  if (s.type === 'profile') return makeTag('profile', tr('Profil', 'Profile'),
    [['tip-title', value], ['tip-attr', tr('Aus Ihrem Profil – in einem früheren Gespräch gelernt', 'From your profile – learned in an earlier conversation')]]);
  if (s.type === 'file') return makeTag('file', `${tr('Dokument', 'Document')} · ${tr('S.', 'p.')} ${s.page}`,
    [['tip-title', value], ['tip-hint', tr('Klicken öffnet die Seite', 'Click to open the page')]], () => openCitationPage(s.file_id, Number(s.page)));
  const asked = s.asked && s.type === 'user';
  return makeTag(asked ? 'asked' : 'you', asked ? tr('Ihre Antwort', 'Your answer') : tr('Ihre Angabe', 'Your input'),
    [['tip-title', value],
     ['tip-attr', asked ? `${tr('Agent fragte', 'Agent asked')}: „${s.asked}“` : ''],
     ['tip-quote', s.said ? `${tr('Sie schrieben', 'You wrote')}: „${s.said}“` : ''],
     ['tip-hint', s.said ? tr('Klicken zeigt die Nachricht im Chat', 'Click to show the message in the chat') : '']],
    s.said ? () => focusChatMessage(s.said) : null);
}
function tagRow(block, texts, citations) {
  const numbers = (block.cites && block.cites.length) ? block.cites : [...new Set(texts.flatMap(markNumbers))];
  const tags = numbers.map(n => citationTag(citations[n - 1])).filter(Boolean);
  for (const f of block.facts || []) tags.push(factTag(f));
  if (!tags.length) tags.push(makeTag('draft', tr('KI-Entwurf', 'AI draft'),
    [['tip-title', tr('Vom Agenten formuliert', 'Worded by the agent')], ['tip-attr', tr('Keine Quelle – Vertragstext zur Prüfung, keine Rechtsaussage', 'No source – contract wording to review, not a legal statement')]]));
  const row = h('span', 'tag-row');
  for (const t of tags) row.appendChild(t);
  return row;
}
function renderDraftView(draft) {
  hideTip();
  const root = $('draft-view'); root.replaceChildren();
  const citations = draft.citations || [];
  const paper = h('article', 'paper');
  paper.appendChild(h('div', 'paper-eyebrow', tr('ENTWURF · ZUR PRÜFUNG', 'DRAFT · FOR REVIEW')));
  paper.appendChild(h('h1', 'paper-title', draft.title || ''));
  for (const b of draft.blocks || []) {
    if (b.type === 'heading') { paper.appendChild(h('h2', 'paper-h2', b.text)); continue; }
    if (b.type === 'callout') { paper.appendChild(h('p', 'paper-note', stripMarks(b.text))); continue; }
    if (b.type === 'bullets') {
      const items = (b.items || []).map(i => (typeof i === 'object' ? i.text : i));
      const list = h(b.numbered ? 'ol' : 'ul', 'paper-list');
      items.forEach((text, i) => {
        const li = h('li', '', stripMarks(text));
        if (i === items.length - 1) li.appendChild(tagRow(b, items, citations));
        list.appendChild(li);
      });
      paper.appendChild(list); continue;
    }
    const el = h(b.type === 'quote' ? 'blockquote' : 'p', b.type === 'quote' ? 'paper-quote' : 'paper-p', stripMarks(b.text));
    el.appendChild(tagRow(b, [b.text], citations));
    paper.appendChild(el);
  }
  state.sourceCount = citations.length;
  root.appendChild(paper); root.scrollTop = 0;
  root.onscroll = hideTip;
  applySourcesMode();
}
function applySourcesMode() {
  // citation mode: clean reading view by default; the switch reveals numbers, highlights and the source list
  $('draft-view').classList.toggle('show-sources', state.showSources);
  const btn = $('open-sources');
  const n = state.sourceCount || 0;
  btn.textContent = state.showSources
    ? (state.lang === 'de' ? '✓ Herkunft sichtbar' : '✓ Sources shown')
    : (state.lang === 'de' ? '☷ Herkunft anzeigen' : '☷ Show sources');
  btn.classList.toggle('active', state.showSources);
  btn.setAttribute('aria-pressed', String(state.showSources));
  btn.title = state.lang === 'de' ? 'Belege im Dokument ein- oder ausblenden' : 'Show or hide the sources in the document';
}
function hideStage() {
  for (const id of ['empty-document', 'text-preview', 'pdf-frame', 'draft-view', 'open-sources', 'findings-view', 'open-findings']) $(id).classList.add('hidden');
}
// ---- flagged clauses: the original contract with each verified finding highlighted and numbered
function findingsLabel(n) { return tr(`◉ ${n} markierte Klausel${n === 1 ? '' : 'n'}`, `◉ ${n} flagged clause${n === 1 ? '' : 's'}`); }
function focusFlag(n) {
  const m = $(`flag-${n}`); if (!m) return;
  m.scrollIntoView({ behavior: 'smooth', block: 'center' });
  m.classList.add('pulse'); setTimeout(() => m.classList.remove('pulse'), 1400);
}
function findingName(f) { return `${f.clause ? tr('Klausel', 'Clause') + ' ' + f.clause + ' · ' : ''}${f.title || ''}`; }
function findingTip(f, citations) {
  const laws = (f.cite || []).map(id => citations.find(c => c.id === id)).filter(Boolean);
  return [['tip-title', `${f.n} · ${findingName(f)}`], ['tip-attr', f.issue],
    ['tip-hint', f.support === 'partial' ? tr('⚠ Die Quelle stützt das nur teilweise: ', '⚠ The source only partly supports this: ') + (f.support_note || '') : ''],
    ...laws.map(c => ['tip-quote', `${c.label}${c.quote ? ': „' + c.quote + '“' : ''}`]),
    ['tip-attr', f.revision ? tr('Geändert: ', 'Changed: ') + (f.revision.note || '') : ''],
    ['tip-hint', tr('Klicken: diese Klausel im Chat besprechen oder ändern', 'Click to discuss or fix this clause in the chat')]];
}
// ---- selecting a flagged clause: the next message is about that clause only
function selectFinding(f) {
  state.focus = f;
  document.querySelectorAll('mark.flag.selected, .finding-item.selected').forEach(el => el.classList.remove('selected'));
  $(`flag-${f.n}`)?.classList.add('selected'); $(`finding-${f.n}`)?.classList.add('selected');
  renderFocusChip();
  $('message-input').focus();
}
function clearFocus() {
  state.focus = null;
  document.querySelectorAll('mark.flag.selected, .finding-item.selected').forEach(el => el.classList.remove('selected'));
  renderFocusChip();
}
function renderFocusChip() {
  const chip = $('focus-chip'); chip.replaceChildren();
  const f = state.focus;
  chip.classList.toggle('hidden', !f);
  $('message-input').placeholder = f ? tr(`Frage zu Klausel ${f.clause || f.n} – oder „Bitte ändern“`, `Ask about clause ${f.clause || f.n}, or ask me to fix it`)
    : (state.lang === 'de' ? 'Fragen Sie zu einem Vertrag oder beschreiben Sie Ihr Anliegen …' : 'Ask about a contract, or describe what you need...');
  if (!f) return;
  const text = h('span', 'chip-text'); text.append(h('b', '', `${f.n} · ${findingName(f)}`), ` – „${(f.quote || '').slice(0, 90)}${(f.quote || '').length > 90 ? '…' : ''}“`);
  const fix = h('button', '', tr('Faire Fassung vorschlagen', 'Suggest a fair version')); fix.type = 'button';
  fix.onclick = () => { $('message-input').value = tr('Bitte formuliere diese Klausel so um, dass sie für mich fair und rechtlich zulässig ist.', 'Please rewrite this clause so it is fair to me and lawful.'); send(); };
  const close = h('button', 'chip-close', '×'); close.type = 'button'; close.title = tr('Auswahl aufheben', 'Clear selection'); close.onclick = clearFocus;
  chip.append(text, fix, close);
}
async function showFindings(draft = state.lastDraft?.draft) {
  const findings = draft?.findings || [];
  if (!findings.length) return;
  hideTip(); hideStage();
  const citations = draft.citations || [];
  const root = $('findings-view'); root.replaceChildren(); root.classList.remove('hidden');
  const btn = $('open-findings'); btn.textContent = tr('☰ Bericht anzeigen', '☰ Show report'); btn.classList.remove('hidden'); state.findingsOpen = true;
  const fileName = state.files.find(x => x.id === findings[0].file_id)?.filename;
  if (fileName) $('document-title').textContent = fileName;
  const paper = h('article', 'paper');
  const head = h('div', 'findings-head');
  head.append(h('strong', '', findingsLabel(findings.length).replace('◉ ', '')),
    h('small', '', tr('Jede Markierung steht wörtlich so im Vertrag und ist mit einer geprüften Gesetzesstelle belegt. Zeigen Sie auf eine Markierung, um das Problem zu sehen; klicken Sie darauf, um nur diese Klausel im Chat zu besprechen oder ändern zu lassen.',
      'Each highlight is the exact wording in your contract and is backed by a verified legal source. Hover a highlight to see the problem; click it to discuss or fix just that clause in the chat.')));
  const list = h('ol', 'findings-list');
  for (const f of findings) {
    const li = h('li', 'finding-item'); li.tabIndex = 0; li.id = `finding-${f.n}`;
    const title = h('span', 'finding-title', findingName(f));
    if (f.revision) title.appendChild(h('span', 'fix-state', tr('✓ geändert', '✓ changed')));
    if (f.support === 'partial') { const w = h('span', 'partial-state', tr('⚠ nur teilweise belegt', '⚠ partly supported')); w.title = f.support_note || ''; title.appendChild(w); }
    li.append(h('span', 'flag-n', String(f.n)), title);
    const issue = h('span', 'finding-issue', f.issue || '');
    for (const id of f.cite || []) { const tag = citationTag(citations.find(c => c.id === id)); if (tag) { issue.append(' '); issue.appendChild(tag); } }
    li.appendChild(issue);
    li.onclick = e => { if (!e.target.closest('.src-tag')) { focusFlag(f.n); selectFinding(f); } };
    li.onkeydown = e => { if (e.key === 'Enter') { focusFlag(f.n); selectFinding(f); } };
    list.appendChild(li);
  }
  paper.append(head, list);
  root.appendChild(paper);
  for (const fileId of [...new Set(findings.map(f => f.file_id))]) {
    let data;
    try { data = await api(`/api/sessions/${state.sid}/files/${fileId}/text`); } catch (error) { paper.appendChild(h('p', 'settings-error', error.message)); continue; }
    paper.appendChild(h('h2', 'contract-file', data.filename || tr('Vertrag', 'Contract')));
    for (const p of data.pages || []) {
      paper.appendChild(h('div', 'contract-page-no', `${tr('Seite', 'Page')} ${p.page}`));
      const body = h('div', 'contract-text');
      const chars = Array.from(p.text || '');  // offsets are in characters (code points), as on the server
      let pos = 0;
      for (const f of findings.filter(x => x.file_id === fileId && x.page === p.page).sort((a, b) => a.start - b.start)) {
        if (f.start < pos) continue;
        body.append(chars.slice(pos, f.start).join(''));
        const mark = h('mark', f.revision ? 'flag revised' : 'flag'); mark.id = `flag-${f.n}`; mark.tabIndex = 0;
        const original = chars.slice(f.start, f.end).join('');
        if (f.revision) mark.append(h('span', 'flag-n', String(f.n)), h('del', '', original), h('ins', '', f.revision.text));
        else mark.append(h('span', 'flag-n', String(f.n)), original);
        mark.onmouseenter = mark.onfocus = () => showTip(mark, findingTip(f, citations));
        mark.onmouseleave = mark.onblur = hideTip;
        mark.onclick = () => { hideTip(); selectFinding(f); };
        mark.onkeydown = e => { if (e.key === 'Enter') selectFinding(f); };
        if (state.focus?.n === f.n) mark.classList.add('selected');
        body.appendChild(mark); pos = f.end;
      }
      body.append(chars.slice(pos).join(''));
      paper.appendChild(body);
    }
  }
  root.onscroll = hideTip;
  if (state.focus) { $(`finding-${state.focus.n}`)?.classList.add('selected'); focusFlag(state.focus.n); } else root.scrollTop = 0;
  $('page-hint').textContent = tr('Ihr Vertrag mit markierten Klauseln', 'Your contract with the flagged clauses');
}
function showDraft(url, title, draft, opts = {}) {
  $('document-title').textContent = title || (state.lang === 'de' ? 'Entwurf' : 'Draft');
  hideStage();
  state.lastDraft = { url, title, draft }; state.findingsOpen = false;
  renderLawyerButton();
  const nFindings = (draft?.findings || []).length;
  $('open-findings').textContent = findingsLabel(nFindings);
  $('open-findings').classList.toggle('hidden', !nFindings);
  if (state.focus && !(draft?.findings || []).some(f => f.n === state.focus.n)) clearFocus();
  // a review with flagged clauses opens on the contract itself; the report is one click away
  if (nFindings && !opts.report) {
    $('download').href = url; $('download').classList.remove('hidden');
    showFindings(draft);
    return;
  }
  if (draft && (draft.blocks || []).length) {
    renderDraftView(draft); $('draft-view').classList.remove('hidden'); $('open-sources').classList.remove('hidden');
  } else {
    $('pdf-frame').src = `${url}?v=${Date.now()}#toolbar=0&navpanes=0&view=FitH`; $('pdf-frame').classList.remove('hidden');
  }
  $('download').href = url;
  $('download').classList.remove('hidden');
  $('page-hint').textContent = state.lang === 'de' ? 'Entwurf zur Prüfung · PDF zum Herunterladen' : 'Draft for review · PDF available for download';
}
async function upload(file) {
  if (!file) return;
  const form = new FormData(); form.append('file', file);
  $('attachment-name').textContent = `Uploading ${file.name}…`;
  try {
    const data = await api(`/api/sessions/${state.sid}/files`, { method: 'POST', body: form });
    state.files.push(data); showFile(data);
    $('attachment-name').textContent = data.filename;
    appendMessage('system', `Added ${data.filename} · ${data.page_count} page${data.page_count === 1 ? '' : 's'} indexed`);
    state.mode = 'review'; updateMode();
  } catch (error) { appendMessage('system', error.message); $('attachment-name').textContent = ''; }
}
function updateMode() {
  $('mode-label').textContent = t(state.mode === 'create' ? 'create' : 'review');
  if (state.status && state.status.mode !== state.mode) { hideChecklist(); state.status = null; }
}
function fileSize(n) { return n > 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`; }
function appendFiles(bubble, files) {  // files the agent made in the code interpreter this turn
  if (!bubble || !files.length) return;
  const box = h('div', 'msg-files');
  for (const f of files) {
    const a = h('a', 'msg-file'); a.href = f.url; a.target = '_blank'; a.rel = 'noopener';
    a.append(h('span', 'msg-file-icon', '↓'), h('span', 'msg-file-name', f.name), h('small', '', fileSize(f.size)));
    box.appendChild(a);
  }
  bubble.appendChild(box);
}
async function send() {
  if (state.sending) return;  // Enter must not bypass the disabled send button
  const text = $('message-input').value.trim();
  if (!text || !state.sid) return;
  $('message-input').value = '';
  const focus = state.focus;
  const userBubble = appendMessage('user', text);
  if (focus) userBubble.prepend(h('div', 'focus-label', `↳ ${focus.n} · ${findingName(focus)}`));
  const item = state.sessions.find(x => x.id === state.sid);
  if (item && !item.renamed && item.title === 'New conversation') item.title = text.slice(0, 34);  // a user's name is never overwritten
  touchSession(state.sid);  // last activity: saves and re-sorts the list
  state.sending = true; state.tray?.classList.add('busy');
  const sendButton = $('send'), sendTitle = sendButton.title;
  sendButton.disabled = true; sendButton.title = t('waiting');
  const sid = state.sid;
  const stopThinking = startThinking();
  try {
    const result = await api(`/api/sessions/${state.sid}/chat`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message: text, mode: state.mode, domain: $('domain-select').value || null, lang: state.lang, focus: focus ? focus.n : null }),
    });
    stopThinking();  // the answer takes the thinking bubble's place
    // a draft lives on the right: keep the chat short, sources are in the document
    const hasDraft = (result.blocks || []).length > 0;
    const bubble = appendMessage('assistant', result.reply || result.question || 'Draft ready.',
      (result.answer_citations || []).length ? result.answer_citations : hasDraft ? [] : (result.citations || []));
    appendFiles(bubble, result.files || []);
    if (hasDraft) {
      const msgs = $('messages').querySelectorAll('.message.assistant');
      const link = h('button', 'cite cite-button', state.lang === 'de' ? '→ Dokument anzeigen' : '→ Show document');
      link.onclick = () => showDraft(result.pdf_url, result.draft_title, { title: result.draft_title, blocks: result.blocks, citations: result.citations, findings: result.findings });
      msgs[msgs.length - 1].appendChild(link);
      const n = (result.findings || []).length;
      if (n) link.textContent = tr(`→ ${n} markierte Klausel${n === 1 ? '' : 'n'} im Vertrag anzeigen`, `→ Show ${n} flagged clause${n === 1 ? '' : 's'} in your contract`);
    }
    appendFacts(result);
    if (state.sid === sid) renderChecklist(result, bubble);
    if (result.pdf_url) showDraft(result.pdf_url, result.draft_title, { title: result.draft_title, blocks: result.blocks, citations: result.citations, findings: result.findings });
    if (result.office_result) {
      appendMessage('system', 'Editable Word version available through the Office MCP.');
      if (result.office_result.viewer_url) {
        $('office-viewer').href = result.office_result.viewer_url;
        $('office-viewer').classList.remove('hidden');
      }
    }
    state.preferences = (await api(`/api/sessions/${state.sid}`)).preferences;
  } catch (error) { stopThinking(); appendMessage('system', error.message); }
  finally {
    stopThinking(); state.sending = false;
    sendButton.disabled = false; sendButton.title = sendTitle; state.tray?.classList.remove('busy');
  }
}
function openDrawer(tab) {
  state.tab = tab;
  $('drawer').classList.remove('hidden'); $('drawer-backdrop').classList.remove('hidden');
  for (const b of document.querySelectorAll('.drawer-tabs button')) b.classList.toggle('active', b.dataset.tab === tab);
  $('drawer-title').textContent = ({ sources: 'Sources', skills: 'How it works', memory: 'What I remember', settings: 'Settings' })[tab];
  renderDrawer();
  if (tab === 'settings') refreshProviders();
}
function closeDrawer() { $('drawer').classList.add('hidden'); $('drawer-backdrop').classList.add('hidden'); clearInterval(state.loginTimer); state.loginTimer = null; }
async function refreshProviders() {
  try { state.providers = await api('/api/settings/providers'); if (state.tab === 'settings') renderDrawer(); }
  catch (error) { $('drawer-content').appendChild(h('p', 'settings-error', error.message)); }
}
function settingsCard(title, description, statusText) {
  const card = h('div', 'skill-card provider-card');
  card.append(h('strong', '', title), h('small', '', description), h('small', 'provider-status', statusText));
  return card;
}
function selectButton(card, provider, available) {
  const button = h('button', 'button-secondary', state.providers.selected === provider ? 'Selected' : 'Use for chat');
  button.disabled = state.providers.selected === provider || !available;
  button.onclick = async () => {
    try { state.providers = await api('/api/settings/provider', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ provider }) }); renderDrawer(); await refreshHealth(); }
    catch (error) { card.appendChild(h('p', 'settings-error', error.message)); }
  };
  card.appendChild(button);
}
function keyForm(card, provider) {
  const form = h('form', 'drawer-input key-form');
  const input = h('input'); input.type = 'password'; input.placeholder = `${provider === 'openai' ? 'OpenAI' : 'Anthropic'} API key`; input.autocomplete = 'off'; input.required = true; input.minLength = 20;
  const save = h('button', '', 'Save key'); form.append(input, save);
  form.onsubmit = async e => {
    e.preventDefault(); save.disabled = true;
    try { state.providers = await api(`/api/settings/keys/${provider}`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ key: input.value }) }); input.value = ''; renderDrawer(); await refreshHealth(); }
    catch (error) { card.appendChild(h('p', 'settings-error', error.message)); save.disabled = false; }
  };
  card.appendChild(form);
  if (state.providers[`${provider}_stored_key`]) {
    const remove = h('button', 'button-secondary', 'Remove saved key');
    remove.onclick = async () => {
      try { state.providers = await api(`/api/settings/keys/${provider}`, { method: 'DELETE' }); renderDrawer(); await refreshHealth(); }
      catch (error) { card.appendChild(h('p', 'settings-error', error.message)); }
    };
    card.appendChild(remove);
  }
}
function renderSettings(root) {
  if (!state.providers) { root.appendChild(h('p', '', 'Checking connections…')); return; }
  root.appendChild(h('p', '', 'Choose the agent for this local workspace. Account approval stays on the provider’s own page. API keys are stored in your operating system credential vault.'));
  const claudeAccount = settingsCard('Claude account · Claude Code', 'Uses the official Claude Code CLI with your own Claude login (no API key). Sign in once in a terminal with: claude auth login', state.providers.claude_logged_in ? `Signed in${state.providers.claude_plan ? ' · ' + state.providers.claude_plan : ''}` : state.providers.claude_installed ? 'Not signed in – run: claude auth login' : 'Claude Code not found');
  selectButton(claudeAccount, 'claude_account', state.providers.claude_logged_in); root.appendChild(claudeAccount);
  const codex = settingsCard('ChatGPT account · Codex', 'Use the Codex CLI with your eligible ChatGPT plan. The device code is entered on OpenAI’s page.', state.providers.codex_logged_in ? 'Connected on this computer' : state.providers.codex_installed ? 'Not connected' : 'Codex CLI not installed');
  if (state.providers.codex_installed) {
    const connect = h('button', 'button-secondary', state.providers.codex_logged_in ? 'Reconnect ChatGPT' : 'Connect ChatGPT');
    connect.onclick = async () => {
      try { await api('/api/settings/codex-login', { method: 'POST' }); showDeviceLogin(codex); }
      catch (error) { codex.appendChild(h('p', 'settings-error', error.message)); }
    };
    codex.appendChild(connect);
  }
  selectButton(codex, 'codex_account', state.providers.codex_logged_in); root.appendChild(codex);
  root.appendChild(h('h3', '', 'Optional: API keys'));
  const claude = settingsCard('Claude API key', 'Use the Claude Agent SDK. API usage is billed separately from a Claude subscription.', state.providers.anthropic_api_key ? 'Key configured' : 'No key configured');
  keyForm(claude, 'anthropic'); selectButton(claude, 'claude_api', state.providers.anthropic_api_key); root.appendChild(claude);
  const openai = settingsCard('OpenAI API key · Codex', 'Use Codex with an OpenAI Platform API key and API billing.', state.providers.openai_api_key ? 'Key configured' : 'No key configured');
  keyForm(openai, 'openai'); selectButton(openai, 'codex_api', state.providers.openai_api_key && state.providers.codex_installed); root.appendChild(openai);
}
async function showDeviceLogin(card) {
  clearInterval(state.loginTimer);
  let done = false;
  const panel = h('div', 'login-panel'); card.appendChild(panel);
  const poll = async () => {
    try {
      const result = await api('/api/settings/codex-login'); panel.replaceChildren();
      if (result.logged_in) {
        done = true;
        clearInterval(state.loginTimer); state.loginTimer = null; await refreshProviders(); await refreshHealth(); return;
      }
      if (result.url && /^https:\/\//.test(result.url)) {
        const link = h('a', 'button-secondary', 'Open OpenAI sign-in ↗'); link.href = result.url; link.target = '_blank'; link.rel = 'noopener noreferrer'; panel.appendChild(link);
      } else panel.appendChild(h('small', '', 'Preparing sign-in page…'));
      if (result.code) panel.appendChild(h('div', 'device-code', result.code));
      panel.appendChild(h('small', '', 'Enter the code on OpenAI’s page and approve access.'));
      if (result.error || !result.running) { done = true; panel.appendChild(h('small', 'settings-error', result.error || 'Sign-in stopped')); clearInterval(state.loginTimer); state.loginTimer = null; }
    } catch (error) { done = true; panel.appendChild(h('small', 'settings-error', error.message)); clearInterval(state.loginTimer); state.loginTimer = null; }
  };
  await poll(); if (!done) state.loginTimer = setInterval(poll, 2000);
}
function renderDrawer() {
  const root = $('drawer-content'); root.replaceChildren();
  if (state.tab === 'settings') {
    renderSettings(root);
  } else if (state.tab === 'skills') {
    root.appendChild(h('p', '', 'A visible record of the workflow. Each step is tied to a specific tool or source.'));
    const steps = [
      ['1 · Understand the task', 'Create or review; ask for essential missing details.'],
      ['2 · Search the library', 'Retrieve five chunks, then open nearby pages or request the next five.'],
      ['3 · Check Austrian law', 'Fetch a paragraph for the relevant date. Each citation shows Datenquelle: RIS.'],
      ['4 · Analyze selected files', 'Run Python only with selected document text in an offline container.'],
      ['5 · Prepare the document', 'Create a PDF preview and an editable Word file through the Office MCP.'],
    ];
    for (const [name, description] of steps) {
      const card = h('div', 'skill-card'); card.append(h('strong', '', name), h('small', '', description)); root.appendChild(card);
    }
  } else if (state.tab === 'memory') {
    root.appendChild(h('p', '', 'Saved preferences help with future drafts in this conversation. You can edit or remove them.'));
    for (const item of state.preferences) {
      const card = h('div', 'memory-card');
      card.append(h('strong', '', `${item.name}: ${item.value}`), h('small', '', item.source));
      const remove = h('button', '', 'Remove'); remove.onclick = async () => {
        await api(`/api/sessions/${state.sid}/preferences/${encodeURIComponent(item.name)}`, { method: 'DELETE' });
        state.preferences = state.preferences.filter(x => x.name !== item.name); renderDrawer();
      }; card.appendChild(remove); root.appendChild(card);
    }
    const form = h('form', 'drawer-input');
    const name = h('input'); name.placeholder = 'Preference'; name.required = true;
    const value = h('input'); value.placeholder = 'Value'; value.required = true;
    const save = h('button', '', 'Save'); form.append(name, value, save);
    form.onsubmit = async e => { e.preventDefault(); await api(`/api/sessions/${state.sid}/preferences`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: name.value, value: value.value }),
    }); state.preferences = (await api(`/api/sessions/${state.sid}`)).preferences; renderDrawer(); };
    root.appendChild(form);
  } else {
    root.appendChild(h('p', '', 'Search uploaded files. Open a result to read its surrounding pages.'));
    const form = h('form', 'drawer-input');
    const input = h('input'); input.placeholder = 'Search documents'; input.value = state.query;
    const button = h('button', '', 'Search'); form.append(input, button);
    form.onsubmit = async e => { e.preventDefault(); state.query = input.value.trim(); state.offset = 0; state.results = []; await searchSources(); };
    root.appendChild(form);
    for (const file of state.files) {
      const card = h('div', 'source-card'); card.append(h('strong', '', file.filename), h('small', '', `${file.page_count} pages`));
      const open = h('button', '', 'Open document'); open.onclick = () => { showFile(file); closeDrawer(); }; card.appendChild(open); root.appendChild(card);
    }
    for (const result of state.results) {
      const card = h('div', 'source-card');
      card.append(h('strong', '', result.filename || 'Bubble RAG source'), h('small', '', `Page ${result.page_number || (result.pages || []).join(', ') || '—'}`));
      card.appendChild(h('div', 'result-text', (result.text || result.text_preview || '').slice(0, 600)));
      const resultPage = result.page_number || (result.pages || [])[0];
      if (result.file_id && resultPage) {
        const expand = h('button', '', 'Read nearby pages'); expand.onclick = async () => {
          const endpoint = result.page_number
            ? `/api/sessions/${state.sid}/files/${result.file_id}/window`
            : `/api/library/${result.file_id}/window`;
          const data = await api(`${endpoint}?page=${resultPage}&radius=2`);
          card.appendChild(h('div', 'result-text', data.pages.map(p => `Page ${p.page}\n${p.text}`).join('\n\n').slice(0, 10000)));
        }; card.appendChild(expand);
      }
      root.appendChild(card);
    }
    if (state.query) {
      const more = h('button', 'button-secondary', state.offset ? 'Next five results' : 'Search results');
      more.onclick = searchSources; root.appendChild(more);
    }
    const libTitle = h('h3', '', state.lang === 'de' ? 'Bibliothek (RAG)' : 'Library (RAG)'); libTitle.style.marginTop = '32px'; root.appendChild(libTitle);
    root.appendChild(h('small', '', state.lang === 'de'
      ? 'Große Referenzdokumente: werden gechunkt, eingebettet und mit Seiten-/Abschnittsmetadaten durchsuchbar.'
      : 'Large reference documents: chunked, embedded and searchable with page/section metadata.'));
    const libList = h('div'); root.appendChild(libList);
    api('/api/library').then(docs => {
      for (const d of docs) {
        const card = h('div', 'source-card'); card.append(h('strong', '', d.title || d.filename), h('small', '', `${d.page_count} pages · ${d.chunk_count} chunks`));
        const open = h('button', '', state.lang === 'de' ? 'Öffnen' : 'Open');
        open.onclick = () => { $('draft-view').classList.add('hidden'); $('pdf-frame').src = `/api/library/${d.file_id}/file#toolbar=0&navpanes=0&view=FitH`; $('pdf-frame').classList.remove('hidden'); $('empty-document').classList.add('hidden'); $('text-preview').classList.add('hidden'); $('document-title').textContent = d.title || d.filename; closeDrawer(); };
        card.appendChild(open); libList.appendChild(card);
      }
    }).catch(() => {});
    const libLabel = h('label', 'button-secondary library-add', state.lang === 'de' ? '＋ Zur Bibliothek hinzufügen' : '＋ Add to library');
    const libInput = h('input'); libInput.type = 'file'; libInput.accept = '.pdf,.docx,.txt,.md'; libInput.hidden = true; libLabel.appendChild(libInput);
    libInput.onchange = async () => {
      const file = libInput.files[0]; if (!file) return;
      const status = h('small', '', state.lang === 'de' ? `Indexiere ${file.name} …` : `Indexing ${file.name} …`); root.insertBefore(status, libLabel.nextSibling);
      try { const form = new FormData(); form.append('file', file); const r = await api('/api/library', { method: 'POST', body: form }); status.textContent = `${r.filename}: ${r.status} · ${r.page_count} pages · ${r.chunk_count} chunks`; setTimeout(renderDrawer, 1200); }
      catch (error) { status.textContent = error.message; status.className = 'settings-error'; }
    };
    root.appendChild(libLabel);
    const risTitle = h('h3', '', 'RIS law check'); risTitle.style.marginTop = '32px'; root.appendChild(risTitle);
    const risForm = h('form', 'drawer-input');
    const law = h('input'); law.placeholder = 'KSchG'; law.value = 'KSchG'; law.style.maxWidth = '75px';
    const para = h('input'); para.placeholder = '§'; para.value = '6'; para.style.maxWidth = '55px';
    const date = h('input'); date.type = 'date'; date.value = new Intl.DateTimeFormat('en-CA', { timeZone: 'Europe/Vienna', year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date());
    const lookup = h('button', '', 'Fetch'); risForm.append(law, para, date, lookup); root.appendChild(risForm);
    risForm.onsubmit = async e => { e.preventDefault(); try {
      const data = await api(`/api/ris?law=${encodeURIComponent(law.value)}&paragraph=${encodeURIComponent(para.value)}&as_of=${date.value}`);
      const card = h('div', 'source-card'); card.append(h('strong', '', `${data.law} § ${data.paragraph}`), h('small', '', `${data.as_of} · Datenquelle: RIS`));
      const link = h('a', 'link', data.citation_url); link.href = data.citation_url; link.target = '_blank'; card.append(link, h('div', 'result-text', data.text.slice(0, 3500))); root.appendChild(card);
    } catch (error) { root.appendChild(h('p', '', error.message)); } };
  }
}
async function searchSources() {
  if (!state.query) return;
  try {
    const data = await api(`/api/sessions/${state.sid}/search`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ query: state.query, offset: state.offset }),
    });
    state.results.push(...data.results); state.offset = data.next_offset; renderDrawer();
  } catch (error) { $('drawer-content').appendChild(h('p', '', error.message)); }
}
async function loadDomains() {
  try {
    const list = await api('/api/domains'); const sel = $('domain-select'); sel.replaceChildren();
    for (const d of list) { const o = h('option', '', d.title); o.value = d.id; o.title = d.description; sel.appendChild(o); }
  } catch { /* domain list is optional */ }
}
async function init() {
  applyLang();
  await loadDomains();
  state.sessions = JSON.parse(localStorage.getItem('clause-studio-sessions') || '[]');
  const current = new URLSearchParams(location.search).get('session') || localStorage.getItem('clause-studio-current');
  try { if (current) await loadSession(current); else await newSession(); } catch { await newSession(); }
  backfillSessionDates();
  await refreshHealth();
}
async function refreshHealth() {
  try {
    const status = await api('/api/health'); state.health = status;
    $('status').textContent = status.agent_ready ? t('ready') : t('connect');
    $('status').prepend(h('span', `status-dot ${status.agent_ready ? '' : 'off'}`));
  } catch { $('status').textContent = 'Service unavailable'; }
}
$('new-session').onclick = newSession;
$('lang-toggle').onclick = () => { state.lang = state.lang === 'de' ? 'en' : 'de'; try { localStorage.setItem('clause-studio-lang', state.lang); } catch {} applyLang(); renderSessionList();
  relabelTray(); };
$('domain-select').onchange = () => { hideChecklist(); state.status = null; };
$('start-create').onclick = () => { state.mode = 'create'; updateMode(); $('message-input').placeholder = 'Describe the contract you want to create...'; $('message-input').focus(); };
$('start-review').onclick = () => { state.mode = 'review'; updateMode(); $('file-input').click(); };
$('send').onclick = send;
$('message-input').onkeydown = e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); } };
$('file-input').onchange = e => upload(e.target.files[0]);
$('stage-file-input').onchange = e => upload(e.target.files[0]);
$('open-workspace').onclick = () => openDrawer('sources');
$('open-sources').onclick = () => {
  state.showSources = !state.showSources;
  try { localStorage.setItem('clause-studio-show-sources', state.showSources ? '1' : '0'); } catch {}
  applySourcesMode();
};
// ---- "Do you want a real lawyer to look at it?": request, status in the header, verified PDF when approved
function closeLawyerModal() { $('lawyer-modal').classList.add('hidden'); }
function lawyerModal(title, body, actions, aside = null) {
  // aside: optional dark left panel (two-column layout, used by the request dialog)
  $('lawyer-modal-box').classList.toggle('split', !!aside);
  $('lawyer-modal-aside').classList.toggle('hidden', !aside);
  $('lawyer-modal-aside').replaceChildren(...(aside || []));
  $('lawyer-modal-close').setAttribute('aria-label', tr('Schließen', 'Close'));
  $('lawyer-modal-title').textContent = title;
  $('lawyer-modal-body').replaceChildren(...body);
  $('lawyer-modal-actions').replaceChildren(...actions.map(([label, cls, fn]) => {
    const b = h('button', cls, label); b.type = 'button'; b.onclick = fn; return b;
  }));
  $('lawyer-modal').classList.remove('hidden');
}
function lawyerWhen(iso) { try { return new Date(iso).toLocaleString(state.lang === 'de' ? 'de-AT' : 'en-GB', { dateStyle: 'medium', timeStyle: 'short' }); } catch { return iso || ''; } }
function renderLawyerButton() {
  const btn = $('ask-lawyer'), c = state.lawyer;
  btn.classList.toggle('hidden', !state.lastDraft);
  btn.classList.remove('waiting', 'verified', 'changes');
  if (c?.status === 'waiting' || c?.status === 'in_review') {
    btn.classList.add('waiting');
    btn.textContent = c.status === 'waiting' ? tr('⏳ Wartet auf Anwalt', '⏳ Waiting for a lawyer') : tr('⚖ Anwalt prüft', '⚖ Lawyer is reviewing');
  } else if (c?.status === 'approved') {
    btn.classList.add('verified'); btn.textContent = tr(`✓ Geprüft von ${c.lawyer_name}`, `✓ Verified by ${c.lawyer_name}`);
  } else if (c?.status === 'changes_requested') {
    btn.classList.add('changes'); btn.textContent = tr('⚖ Anwalt bittet um Änderungen', '⚖ Lawyer asked for changes');
  } else btn.textContent = tr('⚖ Anwalt fragen', '⚖ Ask a lawyer');
}
function askLawyer() {
  const note = h('textarea'); note.id = 'lawyer-note'; note.maxLength = 2000;
  note.placeholder = tr('z. B. Ich möchte vor allem wissen, ob ich jederzeit kündigen kann.', 'e.g. I mainly want to know whether I can cancel at any time.');
  const label = h('label', '', tr('Ihre Nachricht an den Anwalt (optional)', 'Your message to the lawyer (optional)')); label.htmlFor = 'lawyer-note';
  // step 1: notary yes/no; step 2: the message box appears
  let notary = null;
  const message = h('div', 'lawyer-message hidden'); message.append(label, note);
  const choice = h('div', 'notary-choice');
  const question = h('p', 'notary-q', tr('Brauchen Sie zusätzlich einen Notar?', 'Do you also need a notary?'));
  const hint = h('small', 'notary-hint', tr('Zum Beispiel, wenn der Vertrag beglaubigt oder als Notariatsakt errichtet werden muss.',
    'For example, if the contract has to be certified or signed in front of a notary.'));
  const yesNo = h('div', 'seg-choice');
  for (const [val, label] of [[true, tr('Ja', 'Yes')], [false, tr('Nein', 'No')]]) {
    const b = h('button', '', label); b.type = 'button'; b.setAttribute('aria-pressed', 'false');
    b.onclick = () => {
      notary = val;
      yesNo.querySelectorAll('button').forEach(x => { x.classList.toggle('on', x === b); x.setAttribute('aria-pressed', String(x === b)); });
      message.classList.remove('hidden');
      const sendBtn = $('lawyer-modal-actions').querySelector('.primary'); if (sendBtn) sendBtn.disabled = false;
      setTimeout(() => note.focus(), 30);
    };
    yesNo.appendChild(b);
  }
  const choiceText = h('div', 'notary-text'); choiceText.append(question, hint);
  choice.append(choiceText, yesNo);
  const send = async (btn) => {
    if (notary === null) return;
    btn.disabled = true;
    try {
      state.lawyer = await api(`/api/sessions/${state.sid}/lawyer`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ note: note.value, lang: state.lang, notary }) });
      closeLawyerModal(); renderLawyerButton(); watchLawyer();
      appendMessage('system', tr('An einen Anwalt geschickt. Sie sehen den Stand oben rechts; das geprüfte Dokument erscheint dort, sobald es freigegeben ist.',
        'Sent to a lawyer. You can follow the status at the top right; the verified document appears there once it is approved.'));
    } catch (error) { btn.disabled = false; $('lawyer-modal-body').appendChild(h('p', 'settings-error', error.message)); }
  };
  lawyerModal(tr('Soll sich ein echter Anwalt das ansehen?', 'Do you want a real lawyer to look at it?'), [
    h('p', '', tr('Ein Anwalt prüft die Bewertung, die markierten Klauseln und Ihre Änderungen. Wenn alles stimmt, erhalten Sie ein geprüftes Dokument mit Name und Datum.',
      'A lawyer checks the review, the flagged clauses and any changes you made. If it holds up, you get a verified document with their name and the date.')),
    choice, message,
  ], [[tr('Nicht jetzt', 'Not now'), '', closeLawyerModal], [tr('An einen Anwalt senden', 'Send to a lawyer'), 'primary arrow', e => send(e.currentTarget)]],
  lawyerAside());
  $('lawyer-modal-actions').querySelector('.primary').disabled = true;  // enabled once the notary question is answered
  setTimeout(() => yesNo.querySelector('button').focus(), 30);
}
function downloadRow(href, title, text, primary) {
  const a = h('a', `download-row${primary ? ' primary' : ''}`); a.href = href; a.target = '_blank'; a.rel = 'noopener';
  const t = h('span', 'dl-text'); t.append(h('strong', '', title), h('small', '', text));
  a.append(h('span', 'dl-icon', '↓'), t);
  return a;
}
function showVerified(c) {
  const body = [
    h('p', '', tr(`${c.lawyer_name} hat Ihr Dokument am ${lawyerWhen(c.decided_at)} geprüft und freigegeben.`,
      `${c.lawyer_name} reviewed and approved your document on ${lawyerWhen(c.decided_at)}.`)),
    downloadRow(`/api/sessions/${state.sid}/contract.pdf`, tr('Fertiger Vertrag', 'Final contract'),
      tr('Nur der Vertrag mit den freigegebenen Änderungen: ohne Notizen, ohne Bericht. Bereit zur Unterschrift.',
        'Just the contract with the approved changes: no notes, no report. Ready to sign.'), true),
    ...(c.final_docx ? [downloadRow(`/api/sessions/${state.sid}/contract.docx`, tr('Fertiger Vertrag als Word-Datei', 'Final contract as Word file'),
      tr('Ihr eigenes Dokument mit den Änderungen, im selben Layout. Zum Weiterbearbeiten.',
        'Your own document with the changes, in the same layout. For further editing.'), false)] : []),
    downloadRow(`/api/sessions/${state.sid}/verified.pdf`, tr('Bericht des Anwalts', "Lawyer's report"),
      tr('Die Prüfung mit Freigabevermerk, Anmerkungen zu jeder Klausel und den Quellen.',
        'The review with the approval stamp, notes on each clause and the sources.'), false),
  ];
  if (c.lawyer_note) body.push(h('div', 'lawyer-quote', c.lawyer_note));
  lawyerModal(tr('Ihr Vertrag ist geprüft', 'Your contract is verified'), body, [[tr('Schließen', 'Close'), '', closeLawyerModal]]);
}
function lawyerAside() {  // left panel of the request dialog: only claims this app actually delivers
  const list = h('ul', 'aside-list');
  for (const item of [tr('Jede markierte Klausel bestätigt oder abgelehnt', 'Every flagged clause approved or rejected'),
    tr('Formulierungen geprüft und angepasst', 'Suggested wording checked and edited'),
    tr('Fertiger Vertrag und Anwaltsbericht als PDF', 'Final contract and lawyer\'s report as PDF')]) list.appendChild(h('li', '', item));
  return [h('div', 'aside-icon', '⚖'), h('span', 'aside-pill', tr('Anwaltsprüfung', 'Lawyer review')),
    h('h3', 'aside-title', tr('Ein Mensch prüft mit', 'Human legal counsel in the loop')),
    h('p', 'aside-desc', tr('Die KI findet die Risiken, ein Anwalt prüft sie nach österreichischem Recht, bevor etwas freigegeben wird.',
      'The AI finds the risks; a lawyer checks them against Austrian law before anything is signed off.')),
    h('hr', 'aside-rule'), list];
}
function lawyerInfo() {
  const c = state.lawyer;
  if (!c || !['waiting', 'in_review', 'approved', 'changes_requested'].includes(c.status)) return askLawyer();
  if (c.status === 'approved') { showVerified(c); return; }
  const body = [];
  if (c.status === 'changes_requested') {
    body.push(h('p', '', tr(`${c.lawyer_name} hat am ${lawyerWhen(c.decided_at)} geantwortet:`, `${c.lawyer_name} replied on ${lawyerWhen(c.decided_at)}:`)));
    body.push(h('div', 'lawyer-quote', c.lawyer_note || '–'));
    body.push(h('p', '', tr('Sie können die Klauseln im Chat anpassen und den Anwalt danach erneut fragen.', 'You can adjust the clauses in the chat and then ask the lawyer again.')));
    lawyerModal(tr('Der Anwalt bittet um Änderungen', 'The lawyer asked for changes'), body,
      [[tr('Schließen', 'Close'), '', closeLawyerModal], [tr('Erneut an Anwalt senden', 'Send to the lawyer again'), 'primary', () => askLawyer()]]);
    return;
  }
  body.push(h('p', '', c.status === 'waiting'
    ? tr(`Gesendet am ${lawyerWhen(c.created_at)}. Ein Anwalt hat den Fall noch nicht geöffnet.`, `Sent on ${lawyerWhen(c.created_at)}. No lawyer has opened it yet.`)
    : tr('Ein Anwalt sieht sich Ihr Dokument gerade an.', 'A lawyer is looking at your document right now.')));
  body.push(h('p', '', c.notary ? tr('Sie haben zusätzlich einen Notar angefragt.', 'You also asked for a notary.')
    : tr('Ohne Notar.', 'No notary requested.')));
  if (c.customer_note) body.push(h('div', 'lawyer-quote', c.customer_note));
  lawyerModal(tr('Ihre Anfrage beim Anwalt', 'Your request to the lawyer'), body, [[tr('Schließen', 'Close'), 'primary', closeLawyerModal]]);
}
async function refreshLawyer() {
  const sid = state.sid;
  try { const c = await api(`/api/sessions/${sid}/lawyer`); if (state.sid !== sid) return;
    const before = state.lawyer;
    state.lawyer = c;
    if (before && c && before.id === c.id && before.status !== c.status && ['approved', 'changes_requested'].includes(c.status)) {
      appendMessage('system', c.status === 'approved'
        ? tr(`✓ ${c.lawyer_name} hat Ihr Dokument geprüft und freigegeben. Den fertigen Vertrag und den Bericht finden Sie oben rechts unter „Geprüft“.`, `✓ ${c.lawyer_name} reviewed and approved your document. Get the final contract and the lawyer's report from the “Verified” button at the top right.`)
        : tr(`${c.lawyer_name} bittet um Änderungen. Klicken Sie oben rechts, um die Nachricht zu lesen.`, `${c.lawyer_name} asked for changes. Click the button at the top right to read their message.`));
    }
  } catch { state.lawyer = null; }
  renderLawyerButton(); watchLawyer();
}
function watchLawyer() {  // poll only while a lawyer has the case
  clearTimeout(state.lawyerTimer);
  if (['waiting', 'in_review'].includes(state.lawyer?.status)) state.lawyerTimer = setTimeout(refreshLawyer, 10000);
}
$('ask-lawyer').onclick = lawyerInfo;
$('lawyer-modal').onclick = e => { if (e.target === $('lawyer-modal')) closeLawyerModal(); };
$('lawyer-modal-close').onclick = closeLawyerModal;
document.addEventListener('keydown', e => { if (e.key === 'Escape' && !$('lawyer-modal').classList.contains('hidden')) closeLawyerModal(); });
$('open-findings').onclick = () => {  // toggles between the report and the highlighted contract
  const d = state.lastDraft; if (!d) return;
  if (state.findingsOpen) showDraft(d.url, d.title, d.draft, { report: true }); else showFindings(d.draft);
};
$('open-skills').onclick = () => openDrawer('skills');
$('open-settings').onclick = () => openDrawer('settings');
$('close-drawer').onclick = closeDrawer;
$('drawer-backdrop').onclick = closeDrawer;
for (const b of document.querySelectorAll('.drawer-tabs button')) b.onclick = () => openDrawer(b.dataset.tab);
init();
