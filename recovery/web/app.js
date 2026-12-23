'use strict';
// All text from the scanned drive goes in through textContent, never as HTML.

const $ = id => document.getElementById(id);
const STATES = {
  ok: 'Opens correctly', check: 'Check by opening', damaged: 'Damaged or incomplete', gone: 'Contents gone',
  unchecked: 'Not checked', checking: 'Checking', failed: 'Not saved',
};
const ORDER = { ok: 0, check: 1, damaged: 2, checking: 3, unchecked: 4, gone: 5 };
const FACTS = {
  offset: 'Offset on the drive', first_cluster: 'First cluster', clusters: 'Clusters', pieces: 'Pieces',
  lost_clusters: 'Clusters lost', places_tried: 'Places tried', place_inferred: 'Location inferred',
  first_letter_lost: 'First letter of the name lost', record_checksum: 'Record checksum',
};
const PAGE = 300;

let items = new Map(), rows = new Map(), picked = new Set();
let scan = null, scanId = 0, rev = 0, recovery = null, system = '', polling = null;
let sort = { key: 'state', up: true }, limit = PAGE, openId = 0, lastPlan = '', planFor = null, dismissed = false;

function el(tag, props = {}, ...kids) {
  const e = Object.assign(document.createElement(tag), props);
  e.append(...kids.filter(k => k !== null && k !== undefined));
  return e;
}

function size(n) {
  if (n < 1000) return n + ' B';
  const units = ['KB', 'MB', 'GB', 'TB'];
  let i = -1;
  do { n /= 1000; i++; } while (n >= 999.5 && i < 3);
  return (n < 10 ? n.toFixed(1) : Math.round(n)) + ' ' + units[i];
}

const count = (n, one, many = one + 's') => n.toLocaleString('en') + ' ' + (n === 1 ? one : many);

async function ask(path, body) {
  let r;
  try {
    r = await fetch('/api/' + path, body === undefined ? {} : {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    });
  } catch {
    throw Object.assign(new Error('The tool is not running. Close this and start it again.'), { code: 'offline' });
  }
  const data = await r.json();
  if (!r.ok) throw Object.assign(new Error(data.error), { code: data.code });
  return data;
}

function showError(id, text) {
  $(id).textContent = text || '';
  $(id).hidden = !text;
}

// --- What to look for ---

async function loadDrives() {
  try {
    const d = await ask('drives');
    system = d.system;
    if (!$('folder').value) $('folder').value = d.output;
    $('drives').replaceChildren(...d.drives.map(v => {
      const what = v.letter === system ? 'This PC' : v.label || (v.type === 2 ? 'USB drive' : 'Drive');
      const b = el('button', { type: 'button' }, `${what} (${v.letter})${v.size ? ', ' + size(v.size) : ''}`);
      b.onclick = () => { $('path').value = v.letter + '\\'; explain(); $('path').focus(); };
      return b;
    }));
    lock();
  } catch (e) { showError('path-error', e.message); }
}

let planTimer;
function planSoon() { clearTimeout(planTimer); planTimer = setTimeout(explain, 400); }

// Says what this version can do for the typed place before anything is scanned.
async function explain() {
  clearTimeout(planTimer);
  const path = $('path').value.trim();
  if (path === lastPlan) return;
  lastPlan = path;
  planFor = null;
  showError('path-error', '');
  if (path) {
    try {
      const p = await ask('plan', { path });
      if (path !== lastPlan) return;
      planFor = p;
    } catch (e) {
      if (path === lastPlan && /^[a-z]:\\/i.test(path)) showError('path-error', e.message);
    }
  }
  drawPlan();
}

function drawPlan() {
  const lines = [];
  if (planFor) {
    if (planFor.lost_name) lines.push(`Looking for everything deleted from the folder that held "${planFor.lost_name}".`);
    lines.push(...planFor.notes);
    if (planFor.raw) lines.push('Don\'t save anything to this drive until you have your files back.');
  }
  $('plan').replaceChildren(...lines.map(t => el('p', {}, t)));
  $('deep-row').hidden = !planFor?.raw;
  $('deep-help').textContent = 'Slower: it reads all the free space. Finds pictures, PDF and Office files, without their names and folders.'
    + (planFor?.folder ? ' It covers the whole drive, not only the folder you typed.' : '');
}

$('path').addEventListener('input', () => { showError('path-error', ''); planSoon(); });
$('path').addEventListener('change', explain);

async function browse(input, title, error, after) {
  try {
    const r = await ask('pick', { title });
    if (r.path) { input.value = r.path; after?.(); }
    input.focus();
  } catch (e) { showError(error, e.message); }
}
$('browse').onclick = () => browse($('path'), 'Folder the file was in', 'path-error', explain);
$('browse-folder').onclick = () => browse($('folder'), 'Save recovered files to', 'folder-error', () => showError('folder-error', ''));

$('form').onsubmit = async e => {
  e.preventDefault();
  if ($('scan').disabled) return;
  await startScan();
};

async function startScan() {
  showError('path-error', '');
  $('scan').disabled = true;
  await explain();
  try {
    const groups = [...document.querySelectorAll('#groups input:checked')].map(i => i.value);
    await ask('scan', { path: $('path').value, groups, deep: $('deep').checked && !$('deep-row').hidden });
    await poll();
  } catch (err) {
    showError('path-error', err.message);
    $('path').focus();
  }
  lock();
}

$('cancel').onclick = async () => {
  $('cancel').disabled = true;
  try { await ask('cancel', {}); await poll(); } catch (e) { showError('path-error', e.message); }
};

const running = () => scan?.status === 'running';

function lock() {
  const on = running();
  for (const i of document.querySelectorAll('#path, #browse, #groups input, #drives button, #deep')) i.disabled = on;
  $('scan').hidden = on;
  $('scan').disabled = on;
  $('cancel').hidden = !on;
  if (!on) $('cancel').disabled = false;
}

// --- Following the scan ---

async function poll() {
  clearTimeout(polling);
  let s;
  try {
    s = await ask('state?since=' + rev);
    if (s.scan && s.scan_id !== scanId) {
      if (rev) s = await ask('state?since=0');
      items = new Map(); rows = new Map(); picked = new Set();
      openId = 0; limit = PAGE; dismissed = false;
      $('preview').hidden = true;
      $('filter').value = '';
    }
  } catch (e) {
    showMessage('The tool stopped', [e.message], [], true);
    $('progress').hidden = true;
    return;
  }
  const was = scan?.status;
  scanId = s.scan_id;
  scan = s.scan;
  recovery = s.recovery;
  if (scan) {
    rev = scan.rev;
    for (const id of scan.dropped) { items.delete(id); rows.delete(id); picked.delete(id); }
    for (const i of scan.items) {
      items.set(i.id, i);
      rows.delete(i.id);
      if (!i.can) picked.delete(i.id);
      if (i.id === openId) openPreview(i.id);
    }
    draw();
  } else { rev = 0; }
  drawRecovery();
  if (was !== scan?.status) lock();
  if (running() || recovery?.status === 'running') polling = setTimeout(poll, 400);
}

function draw() {
  const on = running(), list = [...items.values()];
  const useful = list.filter(i => i.state !== 'gone'), gone = list.length - useful.length;
  $('progress').hidden = !on;
  $('phase').textContent = scan.phase;
  $('found').textContent = useful.length ? count(useful.length, 'file') + ' found' : '';
  if (scan.progress === null) $('bar').removeAttribute('value'); else $('bar').value = scan.progress;

  $('results').hidden = !list.length;
  $('save').hidden = !useful.length;
  const n = s => list.filter(i => i.state === s).length;
  const parts = [[n('ok'), 'can be opened'], [n('check'), 'to check by opening'], [n('damaged'), 'damaged'], [n('unchecked'), 'not checked']]
    .filter(p => p[0]).map(p => p[0].toLocaleString('en') + ' ' + p[1]);
  $('summary').textContent = useful.length ? `${count(useful.length, 'file')}: ${parts.join(', ')}` : 'No recoverable files';
  $('gone-label').hidden = !gone;
  $('gone-text').textContent = `Show ${count(gone, 'file')} whose contents are gone`;
  $('notes').hidden = !(scan.notes.length && list.length);
  $('notes').querySelector('summary').textContent = count(scan.notes.length, 'note') + ' about this scan';
  $('notes').querySelector('ul').replaceChildren(...scan.notes.map(t => el('li', {}, t)));
  drawTable();
  drawEnd(useful.length, gone);
}

function drawEnd(useful, gone) {
  if (scan.status === 'running') return showMessage();
  if (scan.status === 'failed') {
    const again = scan.problem.code === 'removed' || scan.problem.code === 'denied';
    const title = { removed: 'The drive is no longer there', denied: 'Windows refused access',
      unsupported: 'This drive can\'t be searched', broken: 'The drive\'s format is damaged' }[scan.problem.code] || 'The scan stopped';
    return showMessage(title, [scan.problem.text], again ? [['Try again', startScan]] : [], true);
  }
  if (scan.status === 'cancelled') {
    return showMessage('Scan stopped', [useful ? 'These are the files found so far. The rest of the drive was not searched.'
      : 'Nothing was found before it was stopped.'], []);
  }
  if (useful) return showMessage();
  const tips = [];
  if (gone) tips.push('Some deleted files are still listed, but their contents are gone.');
  if (scan.folder && !scan.deep) tips.push('It may have been in another folder.');
  if (scan.raw && !scan.deep) tips.push('To look for files that no folder lists any more, tick "Also search free space" and scan again.');
  if (scan.raw) tips.push('If the file was an Office document, an unsaved copy may be on this PC. Scan ' + system + '\\ for that.');
  else if (!scan.office) tips.push('Only the Recycle Bin of this drive could be searched.');
  const all = scan.folder ? [['Search the whole drive', wholeDrive]] : [];
  showMessage('Nothing recoverable was found', [...(gone ? [] : scan.notes), ...tips], all);
}

function wholeDrive() {
  const p = $('path').value.trim();
  const image = p.match(/^.*\.(img|bin|dd|raw|ima)(?=\\)/i);
  $('path').value = image ? image[0] : p.slice(0, 2) + '\\';
  explain();
  startScan();
}

let shown = '';
function showMessage(title = '', lines = [], buttons = [], bad = false) {
  const key = JSON.stringify([title, lines, bad]);
  if (key === shown) return;
  shown = key;
  $('message').className = bad ? 'problem' : '';
  $('message').replaceChildren(...(title ? [el('h2', {}, title)] : []), ...lines.map(t => el('p', {}, t)),
    ...(buttons.length ? [el('div', { className: 'buttons' }, ...buttons.map(([t, f]) => el('button', { type: 'button', onclick: f }, t)))] : []));
}

// --- The list ---

const dateOf = i => i.deleted || i.modified || '';
// Office copies live in long system paths that say nothing to a person. The full path is in the preview.
const placeOf = i => i.source === 'office' ? 'Office copy: ' + i.facts.found_in : i.folder;
const SOURCES = { deleted: 'Deleted files on the drive', search: 'Free space', recycle: 'Recycle Bin', office: 'Office\'s own copies' };

// Turkish has four letters i. Typing any of them finds all of them, whatever language Windows uses.
const fold = s => s.toLowerCase().replace(/ı|i\u0307/g, 'i');

function visible() {
  const words = fold($('filter').value.trim()), gone = $('gone').checked;
  const list = [...items.values()].filter(i => (gone || i.state !== 'gone')
    && (!words || fold(placeOf(i) + '\\' + i.name).includes(words)));
  const by = {
    name: (a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }), folder: (a, b) => placeOf(a).localeCompare(placeOf(b), undefined, { numeric: true }),
    date: (a, b) => dateOf(a).localeCompare(dateOf(b)), size: (a, b) => a.size - b.size,
    state: (a, b) => ORDER[a.state] - ORDER[b.state] || dateOf(b).localeCompare(dateOf(a)),
  }[sort.key];
  return list.sort((a, b) => (sort.up ? by(a, b) : by(b, a)) || a.id - b.id);
}

function makeRow(i) {
  const box = el('input', { type: 'checkbox', disabled: !i.can, checked: picked.has(i.id) });
  box.setAttribute('aria-label', 'Select ' + i.name);
  box.onchange = () => { box.checked ? picked.add(i.id) : picked.delete(i.id); drawPicked(); };
  const name = el('button', { type: 'button', className: 'name', title: i.name }, i.name);
  const tr = el('tr', { className: (i.can ? '' : 'off ') + (i.id === openId ? 'open' : '') },
    el('td', { className: 'pick' }, box), el('td', {}, name), el('td', { className: 'folder', title: i.folder }, placeOf(i)),
    el('td', { className: 'date', title: i.deleted ? 'Deleted' : 'Last changed' }, dateOf(i)),
    el('td', { className: 'num' }, i.size ? size(i.size) : ''),
    el('td', {}, el('span', { className: 'state ' + i.state }, STATES[i.state])));
  tr.onclick = e => { if (e.target !== box && !e.target.classList.contains('pick')) openPreview(i.id); };
  return tr;
}

function drawTable() {
  const list = visible(), part = list.slice(0, limit), body = $('rows');
  const want = part.map(i => {
    if (!rows.has(i.id)) rows.set(i.id, makeRow(i));
    return rows.get(i.id);
  });
  if (want.length !== body.children.length || want.some((r, k) => body.children[k] !== r)) {
    const kept = body.contains(document.activeElement) ? document.activeElement : null;
    const at = kept && [...body.children].indexOf(kept.closest('tr')), wasName = kept?.classList.contains('name');
    body.replaceChildren(...want);
    if (kept?.isConnected) kept.focus({ preventScroll: true });
    else if (kept && want[at]) want[at].querySelector(wasName ? '.name' : 'input').focus({ preventScroll: true });
  }
  $('no-match').hidden = list.length > 0;
  $('more').hidden = list.length <= limit;
  $('more').textContent = `Show ${Math.min(PAGE, list.length - limit)} more of ${list.length.toLocaleString('en')}`;
  for (const b of document.querySelectorAll('th button')) {
    const th = b.parentElement;
    if (b.dataset.sort === sort.key) th.setAttribute('aria-sort', sort.up ? 'ascending' : 'descending');
    else th.removeAttribute('aria-sort');
  }
  drawPicked();
}

function drawPicked() {
  const able = visible().filter(i => i.can), chosen = [...picked].map(id => items.get(id)).filter(Boolean);
  const here = able.filter(i => picked.has(i.id)).length;
  $('all').checked = able.length > 0 && here === able.length;
  $('all').indeterminate = here > 0 && here < able.length;
  $('all').disabled = !able.length;
  $('picked').textContent = chosen.length ? `${count(chosen.length, 'file')} selected, ${size(chosen.reduce((s, i) => s + i.size, 0))}`
    : 'Select the files to recover';
  $('recover').textContent = chosen.length ? `Recover ${count(chosen.length, 'file')}` : 'Recover';
  $('recover').disabled = !chosen.length || running();
  $('recover').title = running() ? 'Wait for the scan to finish, or stop it' : '';
}

$('all').onchange = () => {
  for (const i of visible()) {
    if (!i.can) continue;
    $('all').checked ? picked.add(i.id) : picked.delete(i.id);
    const box = rows.get(i.id)?.querySelector('input');
    if (box) box.checked = $('all').checked;
  }
  drawPicked();
};
$('filter').oninput = () => { limit = PAGE; drawTable(); };
$('gone').onchange = drawTable;
$('more').onclick = () => { limit += PAGE; drawTable(); };
for (const b of document.querySelectorAll('th button')) {
  b.onclick = () => {
    sort = { key: b.dataset.sort, up: sort.key === b.dataset.sort ? !sort.up : !['date', 'size'].includes(b.dataset.sort) };
    drawTable();
  };
}

// --- Preview ---

async function openPreview(id) {
  const i = items.get(id);
  if (!i) return;
  const fresh = id !== openId;
  rows.get(openId)?.classList.remove('open');
  openId = id;
  rows.get(id)?.classList.add('open');
  const view = el('div', { className: 'view' }, el('p', {}, i.can ? 'Loading preview…' : 'There is nothing to preview.'));
  const close = el('button', { type: 'button' }, 'Close');
  close.onclick = closePreview;
  const facts = Object.entries(i.facts).filter(([k]) => FACTS[k]).flatMap(([k, v]) => [el('dt', {}, FACTS[k]), el('dd', {}, v === true ? 'Yes' : String(v))]);
  const about = [['Type', i.type], ['Size', i.size ? `${size(i.size)} (${i.size.toLocaleString('en')} bytes)` : ''], [i.source === 'office' ? 'Kept in' : 'Was in', i.folder],
    ['Found in', SOURCES[i.source]], ['Last changed', i.modified], ['Deleted', i.deleted], ['Will be saved as', i.can && i.save_as !== i.name ? i.save_as : '']]
    .filter(p => p[1]).flatMap(([k, v]) => [el('dt', {}, k), el('dd', {}, v)]);
  $('preview').replaceChildren(
    el('div', { className: 'preview-head' }, el('h2', {}, i.name), close),
    el('div', {}, el('strong', { className: 'state ' + i.state }, STATES[i.state]), el('p', {}, i.reason)),
    ...i.notes.map(t => el('p', {}, t)), view, el('dl', {}, ...about),
    ...(facts.length ? [el('details', {}, el('summary', {}, 'Technical details'), el('dl', {}, ...facts))] : []));
  $('preview').hidden = false;
  if (fresh) $('preview').scrollTop = 0;
  if (!i.can) return;
  let p;
  try { p = await ask(`items/${id}/preview`); } catch (e) { p = { show: 'none', why: e.message }; }
  if (openId !== id || !view.isConnected) return;
  const url = `/api/items/${id}/content`;
  if (p.show === 'image') {
    const img = el('img', { alt: 'Preview of ' + i.name });
    img.onerror = () => view.replaceChildren(el('p', {}, 'The browser can\'t draw this picture.'));
    img.src = url;
    view.replaceChildren(img);
  } else if (p.show === 'pdf') {
    view.replaceChildren(el('iframe', { src: url, title: 'Preview of ' + i.name }));
    view.after(el('a', { href: url, target: '_blank', rel: 'noopener' }, 'Open the PDF larger'));
  } else if (p.show === 'text') {
    const pre = el('pre', { tabIndex: 0 }, p.text);
    view.replaceChildren(pre);
    if (p.cut) view.after(el('p', {}, 'Only the beginning is shown.'));
  } else if (p.show === 'table') {
    view.replaceChildren(el('div', { className: 'sheet', tabIndex: 0 },
      el('table', {}, el('tbody', {}, ...p.rows.map(r => el('tr', {}, ...r.map(c => el('td', {}, c))))))));
    if (p.cut) view.after(el('p', {}, 'Only the beginning of the first sheet is shown.'));
  } else {
    view.replaceChildren(el('p', {}, p.why));
  }
}

function closePreview() {
  const row = rows.get(openId);
  openId = 0;
  row?.classList.remove('open');
  $('preview').hidden = true;
  $('preview').replaceChildren();
  row?.querySelector('.name').focus();
}
document.addEventListener('keydown', e => { if (e.key === 'Escape' && openId && !$('done').open) closePreview(); });

// --- Saving ---

$('folder').oninput = () => showError('folder-error', '');
$('save-form').onsubmit = async e => {
  e.preventDefault();
  if ($('recover').disabled) return;
  $('recover').disabled = true;
  showError('folder-error', '');
  try {
    await ask('recover', { ids: [...picked], folder: $('folder').value });
    dismissed = false;
    await poll();
  } catch (err) {
    showError('folder-error', err.message);
    $('folder').focus();
  }
  drawPicked();
};

function drawRecovery() {
  const r = recovery, box = $('done');
  if (!r || dismissed) return;
  const on = r.status === 'running', body = $('done-body');
  $('done-stop').hidden = !on;
  $('done-close').hidden = on;
  const saved = r.results.filter(x => x.saved), n = s => saved.filter(x => x.state === s).length;
  $('done-open').hidden = on || !saved.length;
  if (on) {
    $('done-title').textContent = `Recovering ${count(r.count, 'file')}`;
    let bar = body.querySelector('progress');
    if (!bar) {
      bar = el('progress', { max: 1 });
      bar.setAttribute('aria-label', 'Recovery progress');
      body.replaceChildren(el('p', {}), bar);
    }
    bar.value = r.progress;
    body.querySelector('p').textContent = r.current;
  } else {
    const all = saved.length === r.count;
    $('done-title').textContent = !saved.length ? 'Nothing was saved' : all ? `Saved ${count(saved.length, 'file')}`
      : `Saved ${saved.length.toLocaleString('en')} of ${count(r.count, 'file')}`;
    const parts = [[n('ok'), 'opens correctly', 'open correctly'], [n('check'), 'to check by opening', 'to check by opening'], [n('damaged'), 'damaged or incomplete', 'damaged or incomplete']]
      .filter(p => p[0]).map(p => p[0].toLocaleString('en') + ' ' + (p[0] === 1 ? p[1] : p[2]));
    body.replaceChildren(
      ...(r.problem ? [el('p', { className: 'error' }, r.problem)] : []),
      ...(r.status === 'cancelled' ? [el('p', {}, 'You stopped it. Files saved before that are kept.')] : []),
      ...(saved.length ? [el('p', {}, `In ${r.folder}: ${parts.join(', ')}.`)] : []),
      ...(r.results.length ? [el('ul', { tabIndex: 0 }, ...r.results.map(x => el('li', {}, el('div', {}, x.saved || x.name),
        el('span', { className: 'state ' + x.state }, STATES[x.state]), el('p', {}, x.reason))))] : []),
      ...(saved.length ? [el('details', {}, el('summary', {}, 'Checksums (SHA-256)'),
        el('dl', {}, ...saved.flatMap(x => [el('dt', {}, x.saved), el('dd', {}, x.sha256)])))] : []));
  }
  if (!box.open) box.showModal();
}
$('done').oncancel = e => { if (recovery?.status === 'running') e.preventDefault(); };
$('done').onclose = () => { dismissed = true; };
$('done-close').onclick = () => $('done').close();
$('done-stop').onclick = () => ask('cancel', {}).catch(() => {});
$('done-open').onclick = () => ask('open', {}).catch(e => $('done-body').prepend(el('p', { className: 'error' }, e.message)));

loadDrives();
poll().then(() => {
  if (scan && !$('path').value) { $('path').value = /^[A-Z]:/.test(scan.target) ? scan.target : ''; explain(); }
  if (recovery && recovery.status !== 'running') { dismissed = true; $('done').close(); }
});
addEventListener('focus', () => { if (!running()) loadDrives(); });
