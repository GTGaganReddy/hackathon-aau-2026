// Counsel desk: cases | chat with the AI about the open case | the contract with the AI's flags.
// The lawyer approves or rejects each flag and edits its wording directly in the contract; work autosaves.
const $ = id => document.getElementById(id);
const state = { cases: [], tab: 'open', current: null, notes: {}, view: 'contract', open: null, focus: null, contract: null, busy: false };
const STATUS = { waiting: 'New', in_review: 'In review', approved: 'Approved', changes_requested: 'Changes requested' };

function h(tag, cls = '', text = '') { const el = document.createElement(tag); if (cls) el.className = cls; if (text !== '') el.textContent = text; return el; }
async function api(path, options = {}) {
  const res = await fetch(path, options);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ? (typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail)) : `Request failed (${res.status})`);
  return data;
}
const json = body => ({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
function when(iso) { try { return new Date(iso).toLocaleString('en-GB', { dateStyle: 'medium', timeStyle: 'short' }); } catch { return iso || ''; } }
function pill(status) { return h('span', `pill ${status}`, STATUS[status] || status); }
const stripMarks = t => String(t || '').replace(/\s*\[\d+\]/g, '');
const isOpen = c => ['waiting', 'in_review'].includes(c?.status);
const findings = () => [...(state.current?.snapshot.findings || []), ...(state.current?.draft_review?.findings || [])];
const cites = () => [...(state.current?.snapshot.citations || []), ...(state.current?.draft_review?.citations || [])];
const drafted = () => !(state.current?.files || []).length;
const flagName = f => `${f.clause ? 'Clause ' + f.clause + ' · ' : ''}${f.title || ''}`;

// ---------------------------------------------------------------- cases
async function loadCases() {
  try { state.cases = await api('/api/lawyer/cases'); } catch (e) { $('case-list').replaceChildren(h('div', 'empty-list', e.message)); return; }
  renderList();
}
function renderList() {
  const list = $('case-list'); list.replaceChildren();
  const shown = state.cases.filter(c => state.tab === 'open' ? isOpen(c) : !isOpen(c));
  $('tab-open').textContent = `Open (${state.cases.filter(isOpen).length})`;
  $('tab-done').textContent = `Decided (${state.cases.filter(c => !isOpen(c)).length})`;
  if (!shown.length) list.appendChild(h('div', 'empty-list', state.tab === 'open' ? 'No open requests. New ones appear here automatically.' : 'Nothing decided yet.'));
  for (const c of shown) {
    const card = h('button', `case-card${state.current?.id === c.id ? ' active' : ''}`); card.type = 'button';
    const meta = h('div', 'case-meta'); meta.append(pill(c.status), h('span', '', when(c.created_at)), h('span', '', `${c.findings} flags`));
    if (c.notary) meta.appendChild(h('span', 'pill notary', 'Notary'));
    card.append(h('div', 'case-title', c.title || 'Contract review'), meta);
    if (c.customer_note) card.appendChild(h('div', 'case-note', `“${c.customer_note}”`));
    card.onclick = () => openCase(c.id);
    list.appendChild(card);
  }
}
async function openCase(id) {
  let c;
  try { c = await api(`/api/lawyer/cases/${id}`); } catch (e) { $('stage').replaceChildren(h('div', 'welcome', e.message)); return; }
  const uploaded = (c.files || []).length > 0;
  // a contract the AI drafted from the customer's details has no uploaded original: open on the draft itself
  state.current = c; state.open = null; state.focus = null; state.contract = null; state.view = 'contract';
  state.notes = {};
  for (const [n, v] of Object.entries((isOpen(c) ? c.work : (c.lawyer || {}).finding_notes) || {})) state.notes[n] = { ...v };
  $('doc-title').textContent = c.snapshot.title || 'Contract review';
  $('chat-title').textContent = uploaded ? (c.files || []).map(f => f.filename).join(', ') : (c.snapshot.title || 'This case');
  $('doc-meta').replaceChildren(pill(c.status), ...(c.notary ? [h('span', 'pill notary', 'Notary requested')] : []), h('span', '', `Received ${when(c.created_at)}`));
  $('doc-actions').classList.remove('hidden');
  $('view-contract').textContent = uploaded ? 'Contract & flags' : 'Draft & flags';
  renderCheckButton();
  $('pdf-link').classList.toggle('hidden', c.status !== 'approved'); $('pdf-link').href = `/api/lawyer/cases/${c.id}/contract.pdf`;
  $('chat-input').disabled = false; $('send').disabled = false;
  renderChat(); renderFocus();
  await loadContract();
  renderDoc(); renderDecision();
  await loadCases();
}

// ---------------------------------------------------------------- document
async function loadContract() {
  const c = state.current; state.contract = [];
  if (!(c.files || []).length) { state.contract = [{ file_id: 'draft', filename: 'AI-drafted contract', pages: c.draft_pages || [], drafted: true }]; return; }
  for (const f of c.files || []) {
    try { state.contract.push(await api(`/api/lawyer/cases/${c.id}/files/${f.id}/text`)); } catch (e) { state.contract.push({ file_id: f.id, filename: f.filename, error: e.message, pages: [] }); }
  }
}
function flagState(f) {
  const n = state.notes[f.n] || {};
  return { verdict: n.verdict || null, text: n.text || '', note: n.note || '' };
}
function finalText(f) {  // the wording the approved contract will contain
  const s = flagState(f);
  if (s.text) return s.text;
  if (s.verdict === 'agree' && f.revision) return f.revision.text;
  return null;
}
function renderProgress() {
  const all = findings().length, s = findings().map(flagState);
  const a = s.filter(x => x.verdict === 'agree').length, r = s.filter(x => x.verdict === 'disagree').length, e = s.filter(x => x.text).length;
  const p = $('progress'); p.classList.toggle('hidden', !all); p.replaceChildren();
  const bar = h('div', 'bar'); const ia = h('i', 'a'); ia.style.width = `${all ? 100 * a / all : 0}%`; const ir = h('i', 'r'); ir.style.width = `${all ? 100 * r / all : 0}%`; bar.append(ia, ir);
  p.append(h('span', '', `${a + r} of ${all} flags checked`), bar, h('span', '', `${a} approved · ${r} rejected · ${e} edited`));
}
function renderDoc() {
  renderProgress();
  for (const [id, view] of [['view-contract', 'contract'], ['view-report', 'report']]) {
    $(id).classList.toggle('on', state.view === view); $(id).setAttribute('aria-selected', String(state.view === view));
  }
  const stage = $('stage'), scroll = stage.scrollTop; stage.replaceChildren();
  const paper = h('article', 'paper'); stage.appendChild(paper);
  const c = state.current;
  const req = h('div', 'request'); req.appendChild(h('b', '', 'Request from the customer'));
  req.appendChild(h('div', '', c.customer_note || 'No message.'));
  if (c.notary) req.appendChild(h('div', 'notary', '⚖ The customer also needs a notary (e.g. certification or a notarial deed).'));
  paper.appendChild(req);
  if (state.view === 'report') { paper.appendChild(drafted() ? renderDraftReport() : renderReport()); stage.scrollTop = 0; return; }
  if (drafted()) paper.appendChild(checkBox());
  for (const doc of state.contract || []) {
    if (doc.error) { paper.appendChild(h('p', 'error', doc.error)); continue; }
    let section = null;
    for (const p of doc.pages || []) {
      if (doc.drafted) { if (p.heading && p.heading !== section) { section = p.heading; paper.appendChild(h('h3', 'draft-h', p.heading)); } }
      else paper.appendChild(h('div', 'page-no', `${doc.filename || 'Contract'} · page ${p.page}`));
      const body = h('div', 'contract'); const chars = Array.from(p.text || ''); let pos = 0;
      for (const f of findings().filter(x => x.file_id === doc.file_id && x.page === p.page).sort((a, b) => a.start - b.start)) {
        if (f.start < pos) continue;
        body.append(chars.slice(pos, f.start).join(''));
        body.appendChild(flagMark(f, chars.slice(f.start, f.end).join('')));
        if (state.open === f.n) body.appendChild(editor(f));
        pos = f.end;
      }
      body.append(chars.slice(pos).join('')); paper.appendChild(body);
    }
  }
  stage.scrollTop = scroll;
}
function flagMark(f, original) {
  const s = flagState(f), final = finalText(f);
  const m = h('mark', `${s.verdict === 'agree' ? 'approved' : s.verdict === 'disagree' ? 'rejected' : ''}${state.open === f.n ? ' active' : ''}`);
  m.id = `flag-${f.n}`; m.tabIndex = 0;
  m.title = `${f.n}. ${flagName(f)}\n${f.issue || ''}\nClick to check or edit`;
  m.appendChild(h('sup', '', String(f.n)));
  if (final && s.verdict !== 'disagree') m.append(h('del', '', original), ' ', h('ins', '', final));
  else m.append(original);
  const toggle = () => { state.open = state.open === f.n ? null : f.n; renderDoc(); if (state.open) setTimeout(() => $(`flag-${f.n}`)?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }), 30); };
  m.onclick = toggle; m.onkeydown = e => { if (e.key === 'Enter') toggle(); };
  return m;
}
function lawLine(c, cls = 'ed-law') {
  const line = h('div', cls); const a = h('a', '', c.label || c.law || 'Source');
  a.href = c.url || '#'; a.target = '_blank'; a.rel = 'noopener noreferrer'; line.appendChild(a);
  if (c.quote) { line.append(' '); line.appendChild(h('q', '', c.quote)); }
  return line;
}
function editor(f) {
  const c = state.current, ro = !isOpen(c), s = flagState(f);
  const box = h('div', 'editor'); box.onclick = e => e.stopPropagation();
  const head = h('div', 'ed-head'); const close = h('button', '', '×'); close.type = 'button'; close.title = 'Close';
  close.onclick = () => { state.open = null; renderDoc(); };
  head.append(h('strong', '', `${f.n} · ${flagName(f)}`), close); box.appendChild(head);
  box.append(h('div', 'ed-label', 'AI flag'), h('div', '', f.issue || ''));
  if (f.support === 'partial') box.append(h('div', 'ed-warn', `⚠ AI self-check: the cited law only partly supports this flag. ${f.support_note || ''}`));
  const laws = (f.cite || []).map(id => cites().find(x => x.id === id)).filter(Boolean);
  if (laws.length) { box.appendChild(h('div', 'ed-label', 'Legal basis (verified against RIS)')); laws.forEach(x => box.appendChild(lawLine(x))); }
  if (f.revision) {
    box.append(h('div', 'ed-label', 'AI wording the customer asked for'), h('div', 'ed-ai', f.revision.text));
  }
  box.appendChild(h('div', 'ed-label', 'Wording in the contract'));
  const ta = h('textarea'); ta.value = s.text || (s.verdict === 'agree' && f.revision ? f.revision.text : f.quote); ta.disabled = ro;
  box.appendChild(ta);
  box.appendChild(h('div', 'ed-label', 'Comment for the customer'));
  const note = h('input'); note.value = s.note; note.placeholder = 'Optional'; note.maxLength = 1000; note.disabled = ro;
  box.appendChild(note);
  if (!ro) {
    const act = h('div', 'ed-actions');
    const set = (patch) => { state.notes[f.n] = { ...flagState(f), ...patch }; saveWork(); renderDoc(); };
    const approve = h('button', `btn green${s.verdict === 'agree' ? ' on' : ''}`, s.verdict === 'agree' ? '✓ Approved' : '✓ Approve flag');
    approve.type = 'button'; approve.onclick = () => set({ verdict: s.verdict === 'agree' ? null : 'agree', note: note.value, text: cleanText(ta.value, f) });
    const reject = h('button', `btn red${s.verdict === 'disagree' ? ' on' : ''}`, s.verdict === 'disagree' ? '✕ Rejected' : '✕ Reject flag');
    reject.type = 'button'; reject.onclick = () => set({ verdict: s.verdict === 'disagree' ? null : 'disagree', note: note.value, text: '' });
    const save = h('button', 'btn', 'Save wording'); save.type = 'button';
    save.onclick = () => set({ verdict: flagState(f).verdict || 'agree', note: note.value, text: cleanText(ta.value, f) });
    const reset = h('button', 'btn', 'Original'); reset.type = 'button'; reset.title = 'Put the original contract wording back';
    reset.onclick = () => { ta.value = f.quote; };
    const ask = h('button', 'btn', 'Ask AI'); ask.type = 'button'; ask.onclick = () => { setFocus(f); $('chat-input').focus(); };
    note.onchange = () => { state.notes[f.n] = { ...flagState(f), note: note.value }; saveWork(); };
    act.append(approve, reject, h('span', 'spacer'), reset, save, ask); box.appendChild(act);
  }
  return box;
}
function cleanText(text, f) { const t = String(text || '').trim(); return t.replace(/\s+/g, ' ') === String(f.quote || '').replace(/\s+/g, ' ') ? '' : t; }
let saveTimer;
function saveWork() {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(async () => {
    try { await api(`/api/lawyer/cases/${state.current.id}/work`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ finding_notes: state.notes }) }); }
    catch (e) { addSystem(`Could not save: ${e.message}`); }
  }, 400);
}
function renderCheckButton() {
  const b = $('check-draft'), c = state.current;
  b.classList.toggle('hidden', !(c && drafted() && isOpen(c)));
  b.textContent = c?.draft_review ? 'Check again' : 'Check this draft';
}
function checkBox() {
  const c = state.current, r = c.draft_review, box = h('div', `check-box${r ? ' done' : ''}`);
  if (!r) {
    box.append(h('span', '', 'The AI wrote this contract from the answers the customer gave. Let the AI check it like a review: it reads the draft, checks the law in RIS and flags what you should look at.'));
    if (isOpen(c)) { const b = h('button', 'btn approve', 'Check this draft'); b.type = 'button'; b.onclick = checkDraft; box.appendChild(b); }
  } else {
    const n = (r.findings || []).length, sc = r.support_check || {};
    let text = `AI check ${when(r.ran_at)}: ${n} flag${n === 1 ? '' : 's'}.`;
    if (r.dropped) text += ` ${r.dropped} dropped (wording or source could not be verified).`;
    if (sc.partial) text += ` ${sc.partial} only partly supported.`;
    if (sc.error) text += ` Source check did not run: ${sc.error}`;
    box.append(h('span', '', text + (r.reply ? ` ${r.reply}` : '')));
  }
  return box;
}
async function checkDraft() {
  const c = state.current; if (!c || state.busy) return;
  state.busy = true; const b = $('check-draft'); b.disabled = true; b.textContent = 'Checking… (1–3 min)';
  document.querySelectorAll('.check-box .btn').forEach(x => { x.disabled = true; x.textContent = 'Checking… (1–3 min)'; });
  addSystem('Checking the draft: reading it, fetching the law from RIS, then testing every flag against its source…');
  try {
    const fresh = await api(`/api/lawyer/cases/${c.id}/check-draft`, json({}));
    if (state.current?.id === c.id) {
      state.current = fresh; await loadContract(); state.view = 'contract'; renderDoc(); renderCheckButton();
      const n = (fresh.draft_review?.findings || []).length;
      addSystem(`Draft checked: ${n} flag${n === 1 ? '' : 's'}. Click a highlight to approve, reject or edit it.`);
    }
  } catch (e) { addSystem(`The check failed: ${e.message}`); renderDoc(); }
  finally { state.busy = false; b.disabled = false; renderCheckButton(); }
}
const SOURCE = { input: 'customer said', user: 'customer answered', profile: 'from profile', file: 'from file' };
function renderDraftReport() {
  const c = state.current, r = c.draft_report || { facts: [], placeholders: [], backed: [], unbacked: [] };
  const box = h('div', 'report');
  box.appendChild(checkBox());
  const head = (title, note) => { const x = h('div', 'rep-h', title); if (note) x.appendChild(h('span', '', note)); return x; };
  box.appendChild(head('Still open in the text', r.placeholders.length ? `${r.placeholders.length} placeholder${r.placeholders.length === 1 ? '' : 's'}: not signable yet` : 'none: no blanks left'));
  for (const p of r.placeholders) {
    const row = h('div', 'rep-row'); const k = h('div', 'k', p.heading || `Page ${p.page}`);
    const v = h('div'); v.append(h('code', '', p.token), ' ', h('span', 'ctx', p.context)); row.append(k, v); box.appendChild(row);
  }
  box.appendChild(head('Facts the draft was built from', `${r.facts.length}`));
  if (!r.facts.length) box.appendChild(h('p', '', 'The draft names no facts from the customer.'));
  for (const f of r.facts) {
    const row = h('div', 'rep-row'); const v = h('div');
    v.append(h('div', '', String(f.value)), h('div', 'src', `${SOURCE[(f.source || {}).type] || 'source unknown'}${(f.source || {}).said ? ': “' + f.source.said + '”' : ''}${f.used_in?.length ? ' · used in ' + f.used_in.join(', ') : ''}`));
    row.append(h('div', 'k', f.label || f.name), v); box.appendChild(row);
  }
  box.appendChild(head('Legal basis', `${r.backed.length} clause${r.backed.length === 1 ? '' : 's'} cite the law · ${r.unbacked.length} without a legal source`));
  for (const x of r.backed) {
    const row = h('div', 'rep-row'); const v = h('div'); v.append(h('div', '', x.text));
    const laws = h('div', 'src rep-law'); laws.textContent = x.laws.join(' · '); v.appendChild(laws);
    row.append(h('div', 'k', x.heading || `Page ${x.page}`), v); box.appendChild(row);
  }
  if (r.unbacked.length) {
    const d = h('details'); d.appendChild(h('summary', '', `Show the ${r.unbacked.length} clauses without a legal source (read these closely)`));
    for (const x of r.unbacked) { const row = h('div', 'rep-row'); row.append(h('div', 'k', x.heading || `Page ${x.page}`), h('div', '', x.text)); d.appendChild(row); }
    box.appendChild(d);
  }
  return box;
}
function renderReport() {
  const r = h('div', 'report');
  for (const b of state.current.snapshot.blocks || []) {
    if (b.type === 'heading') r.appendChild(h('h3', '', b.text));
    else if (b.type === 'bullets') { const ul = h('ul'); for (const i of b.items || []) ul.appendChild(h('li', '', stripMarks(typeof i === 'object' ? i.text : i))); r.appendChild(ul); }
    else if (b.type === 'callout') r.appendChild(h('p', 'note', stripMarks(b.text)));
    else r.appendChild(h('p', '', stripMarks(b.text)));
  }
  if (cites().length) { r.appendChild(h('h3', '', 'Sources')); cites().forEach(c => r.appendChild(lawLine(c, 'law'))); }
  return r;
}

// ---------------------------------------------------------------- chat
function setFocus(f) { state.focus = f; renderFocus(); }
function renderFocus() {
  const chip = $('chip'), f = state.focus; chip.classList.toggle('hidden', !f); chip.replaceChildren();
  $('chat-input').placeholder = f ? `Ask about flag ${f.n} (${flagName(f)})` : 'Ask about this contract, or click "Ask AI" on a flag';
  if (!f) return;
  const x = h('button', '', '×'); x.type = 'button'; x.title = 'Clear'; x.onclick = () => setFocus(null);
  chip.append(h('span', '', `${f.n} · ${flagName(f)} – „${f.quote}“`), x);
}
function renderChat() {
  const box = $('messages'); box.replaceChildren();
  const chat = state.current?.chat || [];
  if (!chat.length) box.appendChild(h('div', 'chat-empty', 'Ask the AI anything about this contract, for example whether a flag really holds under the law, or for a better wording. It reads the contract, checks the law in RIS and cites its sources.'));
  for (const m of chat) box.appendChild(chatMessage(m));
  box.scrollTop = box.scrollHeight;
}
function chatMessage(m) {
  const el = h('div', `msg ${m.role}`);
  if (m.focus) { const f = findings().find(x => x.n === m.focus); el.appendChild(h('div', 'focus', `↳ ${m.focus} · ${f ? flagName(f) : ''}`)); }
  el.append(m.text || '');
  if (m.role === 'assistant') {
    if ((m.sources || []).length) { const s = h('div', 'sources'); m.sources.forEach((c, i) => { const l = lawLine(c, 'src'); l.prepend(`[${i + 1}] `); s.appendChild(l); }); el.appendChild(s); }
    if ((m.files || []).length) {
      const s = h('div', 'sources');
      for (const f of m.files) { const a = h('a', '', `↓ ${f.name}`); a.href = f.url; a.target = '_blank'; a.rel = 'noopener'; const l = h('div', 'src'); l.appendChild(a); s.appendChild(l); }
      el.appendChild(s);
    }
    if (m.unverified) el.appendChild(h('div', 'unverified', `${m.unverified} source${m.unverified === 1 ? '' : 's'} could not be verified and ${m.unverified === 1 ? 'is' : 'are'} not shown.`));
    if (m.suggestion) {
      const f = findings().find(x => x.n === m.suggestion.n);
      const sug = h('div', 'suggest'); sug.append(h('div', 'lbl', `Suggested wording for flag ${m.suggestion.n}`), h('p', '', m.suggestion.text));
      if (f && isOpen(state.current)) {
        const use = h('button', 'btn', `Use in flag ${m.suggestion.n}`); use.type = 'button';
        use.onclick = () => { state.notes[f.n] = { ...flagState(f), text: m.suggestion.text, verdict: flagState(f).verdict || 'agree' }; saveWork(); state.open = f.n; state.view = 'contract'; renderDoc(); $(`flag-${f.n}`)?.scrollIntoView({ block: 'center', behavior: 'smooth' }); };
        sug.appendChild(use);
      }
      el.appendChild(sug);
    }
  }
  return el;
}
function addSystem(text) { $('messages').appendChild(h('div', 'msg system', text)); }
async function sendChat() {
  const text = $('chat-input').value.trim(); if (!text || !state.current || state.busy) return;
  state.busy = true; $('send').disabled = true; $('chat-input').value = '';
  const box = $('messages'); box.querySelector('.chat-empty')?.remove();
  box.appendChild(chatMessage({ role: 'lawyer', text, focus: state.focus?.n }));
  const wait = h('div', 'msg assistant thinking', 'Reading the contract and checking the law…'); box.appendChild(wait); box.scrollTop = box.scrollHeight;
  const caseId = state.current.id;
  try {
    const r = await api(`/api/lawyer/cases/${caseId}/chat`, json({ message: text, focus: state.focus?.n || null }));
    if (state.current?.id === caseId) { state.current.chat = r.chat; renderChat(); }
  } catch (e) { wait.remove(); addSystem(e.message); }
  finally { state.busy = false; $('send').disabled = false; }
}

// ---------------------------------------------------------------- decision
function renderDecision() {
  const c = state.current, open = isOpen(c);
  $('decision').classList.toggle('hidden', !open); $('decided').classList.toggle('hidden', open);
  if (open) {
    try { $('lawyer-name').value = localStorage.getItem('counsel-name') || ''; } catch {}
    $('lawyer-note').value = ''; $('decision-error').classList.add('hidden');
  } else {
    const d = $('decided'); d.replaceChildren(h('span', '', `${STATUS[c.status]} by ${c.lawyer.name} on ${when(c.lawyer.decided_at)}.${c.lawyer.note ? ' “' + c.lawyer.note + '”' : ''}`));
    if (c.status === 'approved') {
      const links = h('span', 'actions');
      const fin = h('a', 'btn approve', 'Final contract ↗'); fin.href = `/api/lawyer/cases/${c.id}/contract.pdf`; fin.target = '_blank';
      const rep = h('a', 'btn', 'Lawyer\u2019s report ↗'); rep.href = `/api/lawyer/cases/${c.id}/verified.pdf`; rep.target = '_blank';
      links.append(fin, ' ');
      if ((c.files || []).some(f => /\.docx$/i.test(f.filename || ''))) {
        const w = h('a', 'btn', 'Word ↗'); w.href = `/api/lawyer/cases/${c.id}/contract.docx`; w.target = '_blank'; links.append(w, ' ');
      }
      links.append(rep); d.appendChild(links);
    }
  }
}
async function decide(decision) {
  const c = state.current; if (!c) return;
  const name = $('lawyer-name').value.trim(), note = $('lawyer-note').value.trim(), err = $('decision-error');
  err.classList.add('hidden');
  if (!name) { err.textContent = 'Enter your name: it goes on the verified document.'; err.classList.remove('hidden'); $('lawyer-name').focus(); return; }
  if (decision === 'changes_requested' && !note) { err.textContent = 'Tell the customer what should change.'; err.classList.remove('hidden'); $('lawyer-note').focus(); return; }
  if (decision === 'approved') {
    // a flag the lawyer confirmed but did not reword stays as it is in the final contract: say so once before signing
    const unchanged = findings().filter(f => flagState(f).verdict === 'agree' && !finalText(f));
    const key = unchanged.map(f => f.n).join(',');
    if (unchanged.length && state.warnedFor !== key) {
      state.warnedFor = key;
      err.textContent = `${unchanged.length} flag${unchanged.length === 1 ? '' : 's'} you approved (${unchanged.map(f => f.n).join(', ')}) still ${unchanged.length === 1 ? 'has' : 'have'} the original wording, so the final contract will contain ${unchanged.length === 1 ? 'it' : 'them'} unchanged. Edit the wording, or click Approve & sign again to sign as it is.`;
      err.classList.remove('hidden');
      return;
    }
  }
  try { localStorage.setItem('counsel-name', name); } catch {}
  for (const id of ['btn-approve', 'btn-changes']) $(id).disabled = true;
  try {
    await api(`/api/lawyer/cases/${c.id}/decision`, json({ decision, name, note, finding_notes: state.notes }));
    await openCase(c.id);
  } catch (e) { err.textContent = e.message; err.classList.remove('hidden'); }
  finally { for (const id of ['btn-approve', 'btn-changes']) $(id).disabled = false; }
}

// ---------------------------------------------------------------- wiring
$('decision').onsubmit = e => { e.preventDefault(); decide('approved'); };
$('btn-changes').onclick = () => decide('changes_requested');
$('send').onclick = sendChat;
$('chat-input').onkeydown = e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendChat(); } };
$('view-contract').onclick = () => { state.view = 'contract'; renderDoc(); };
$('check-draft').onclick = checkDraft;
$('view-report').onclick = () => { state.view = 'report'; renderDoc(); };
$('tab-open').onclick = () => { state.tab = 'open'; $('tab-open').classList.add('active'); $('tab-done').classList.remove('active'); renderList(); };
$('tab-done').onclick = () => { state.tab = 'done'; $('tab-done').classList.add('active'); $('tab-open').classList.remove('active'); renderList(); };
loadCases();
setInterval(loadCases, 15000);
