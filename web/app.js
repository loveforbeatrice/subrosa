'use strict';

const $  = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

const TOKEN_RE = /msk-\d{7,10}/g;

const state = {
  view: 'mask',
  vault: [],
  rules: [],
  filters: new Set(),
  search: '',
  inferred: null,
};

/* ── Yardımcılar ─────────────────────────────────────── */

const esc = (s) => s.replace(/[&<>"']/g, (c) =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

const icon = (id) => `<svg class="ic"><use href="#${id}"/></svg>`;

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  });
  if (!res.ok) {
    let detail = t('error.request', { status: res.status });
    try { detail = (await res.json()).detail || detail; } catch { /* gövde JSON değil */ }
    throw new Error(detail);
  }
  return res.status === 204 ? null : res.json();
}

function toast(message, kind = 'ok') {
  const el = document.createElement('div');
  el.className = `toast ${kind}`;
  el.innerHTML = icon(kind === 'ok' ? 'i-check' : 'i-alert') + `<span>${esc(message)}</span>`;
  $('#toasts').append(el);
  setTimeout(() => {
    el.classList.add('out');
    setTimeout(() => el.remove(), 200);
  }, 2600);
}

function confirmDialog(title, body, confirmLabel) {
  confirmLabel = confirmLabel || t('common.confirm');
  return new Promise((resolve) => {
    const scrim = $('#scrim');
    $('#modalTitle').textContent = title;
    $('#modalBody').textContent = body;
    $('#modalConfirm').textContent = confirmLabel;
    scrim.hidden = false;

    const done = (value) => {
      scrim.hidden = true;
      $('#modalConfirm').onclick = null;
      $('#modalCancel').onclick = null;
      document.removeEventListener('keydown', onKey);
      resolve(value);
    };
    const onKey = (e) => { if (e.key === 'Escape') done(false); };

    $('#modalConfirm').onclick = () => done(true);
    $('#modalCancel').onclick = () => done(false);
    scrim.onclick = (e) => { if (e.target === scrim) done(false); };
    document.addEventListener('keydown', onKey);
  });
}

async function copyFrom(el, button) {
  const text = el.textContent;
  if (!text.trim()) return;
  await navigator.clipboard.writeText(text);
  button.classList.add('is-ok');
  button.innerHTML = icon('i-check');
  setTimeout(() => {
    button.classList.remove('is-ok');
    button.innerHTML = icon('i-copy');
  }, 1300);
}

/* ── Görünüm yönlendirme ─────────────────────────────── */

function showView(name) {
  state.view = name;
  $$('.nav-item').forEach((b) => b.classList.toggle('is-active', b.dataset.view === name));
  $$('.view').forEach((v) => v.classList.toggle('is-active', v.dataset.view === name));
  if (name === 'vault') loadVault();
  if (name === 'rules') loadRules();
}

/* ── Canlı tespit önizlemesi ─────────────────────────── */
/* Kullanıcı "Maskele"ye basmadan neyin yakalanacağını görsün: analiz-only
   uç noktası çağrılır, kasaya hiçbir şey yazılmaz. */

let previewTimer = null;
let previewSeq = 0;

function renderMirror(text, spans) {
  let html = '';
  let cursor = 0;
  for (const s of spans) {
    html += esc(text.slice(cursor, s.start));
    html += `<mark>${esc(text.slice(s.start, s.end))}</mark>`;
    cursor = s.end;
  }
  html += esc(text.slice(cursor));
  // Sondaki yeni satır tarayıcıda yutulur; ayna hizasını korumak için bir boşluk ekle.
  $('#maskMirror').innerHTML = html + '\n';
}

async function runPreview() {
  const text = $('#maskInput').value;
  const live = $('#livePreview');

  if (!text.trim()) {
    renderMirror('', []);
    $('#previewChips').innerHTML = '';
    live.className = 'live';
    $('#liveText').textContent = '—';
    return;
  }

  const seq = ++previewSeq;
  live.classList.add('is-busy');

  try {
    const { spans } = await api('/api/preview', {
      method: 'POST',
      body: JSON.stringify({ text, include_ner: $('#nerToggle').checked }),
    });
    if (seq !== previewSeq) return; // daha yeni bir istek var, bu sonucu at

    renderMirror(text, spans);

    const counts = spans.reduce((acc, s) => {
      acc[s.entity_type] = (acc[s.entity_type] || 0) + 1;
      return acc;
    }, {});
    $('#previewChips').innerHTML = Object.entries(counts)
      .map(([type, n]) => `<span class="chip">${esc(type)}<b>${n}</b></span>`).join('');

    live.className = spans.length ? 'live is-hot' : 'live';
    $('#liveText').textContent = spans.length ? t('mask.liveFields', { n: spans.length }) : t('mask.liveClean');
  } catch {
    if (seq === previewSeq) { live.className = 'live'; $('#liveText').textContent = '—'; }
  }
}

function schedulePreview() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(runPreview, 350);
}

/* ── Maskele ─────────────────────────────────────────── */

function highlightTokens(text) {
  return esc(text).replace(TOKEN_RE, (m) => `<span class="tok">${m}</span>`);
}

async function runMask() {
  const text = $('#maskInput').value;
  if (!text.trim()) { toast(t('toast.needText'), 'bad'); return; }

  const btn = $('#maskBtn');
  btn.disabled = true;
  try {
    const { masked, stats } = await api('/api/mask', {
      method: 'POST',
      body: JSON.stringify({ text, include_ner: $('#nerToggle').checked }),
    });

    $('#maskOutput').innerHTML = highlightTokens(masked);

    const entries = Object.entries(stats);
    $('#maskStats').innerHTML = entries.length
      ? entries.map(([type, n]) => `<span class="chip">${esc(type)}<b>${n}</b></span>`).join('')
      : `<span style="color:var(--fg-faint)">${esc(t('mask.noDetection'))}</span>`;

    const total = entries.reduce((sum, [, n]) => sum + n, 0);
    if (total) toast(t('toast.masked', { n: total }));
    refreshCounts();
  } catch (err) {
    toast(err.message, 'bad');
  } finally {
    btn.disabled = false;
  }
}

/* ── Geri dönüştür ───────────────────────────────────── */

async function runRestore() {
  const text = $('#restoreInput').value;
  if (!text.trim()) { toast(t('toast.needText'), 'bad'); return; }

  const btn = $('#restoreBtn');
  btn.disabled = true;
  try {
    const { text: restored } = await api('/api/unmask', {
      method: 'POST',
      body: JSON.stringify({ text }),
    });

    // Girdideki token'ların karşılık geldiği orijinal değerleri çıktıda vurgula.
    if (!state.vault.length) state.vault = (await api('/api/lookup')).rows;
    const tokens = [...new Set(text.match(TOKEN_RE) || [])];
    const originals = tokens
      .map((tok) => state.vault.find((r) => r.token === tok)?.original_value)
      .filter(Boolean);

    let html = esc(restored);
    for (const value of [...originals].sort((a, b) => b.length - a.length)) {
      const needle = esc(value).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
      html = html.replace(new RegExp(needle, 'g'), `<span class="tok-restored">${esc(value)}</span>`);
    }
    $('#restoreOutput').innerHTML = html;

    const unresolved = tokens.length - originals.length;
    $('#restoreMeta').textContent = unresolved
      ? t('restore.resolvedPartial', { n: originals.length, m: unresolved })
      : t('restore.resolved', { n: originals.length });

    if (unresolved) toast(t('toast.tokensMissing', { n: unresolved }), 'bad');
    else if (originals.length) toast(t('toast.tokensResolved', { n: originals.length }));
  } catch (err) {
    toast(err.message, 'bad');
  } finally {
    btn.disabled = false;
  }
}

/* ── Kasa ────────────────────────────────────────────── */

async function loadVault() {
  state.vault = (await api('/api/lookup')).rows;
  renderVault();
  refreshCounts();
}

function renderVault() {
  const types = [...new Set(state.vault.map((r) => r.entity_type))].sort();
  $('#vaultFilters').innerHTML = types
    .map((ty) => `<button class="filter ${state.filters.has(ty) ? 'is-on' : ''}" data-type="${esc(ty)}">${esc(ty)}</button>`)
    .join('');

  const needle = state.search.toLowerCase();
  const rows = state.vault.filter((r) => {
    const matchesType = !state.filters.size || state.filters.has(r.entity_type);
    const matchesText = !needle
      || r.token.toLowerCase().includes(needle)
      || r.original_value.toLowerCase().includes(needle);
    return matchesType && matchesText;
  });

  $('#vaultBody').innerHTML = rows.map((r) => `
    <tr>
      <td class="cell-token">${esc(r.token)}</td>
      <td><span class="tag">${esc(r.entity_type)}</span></td>
      <td class="cell-value">${esc(r.original_value)}</td>
      <td class="cell-time">${esc(r.created_at.replace('T', ' ').slice(0, 19))}</td>
      <td>
        <div class="row-actions">
          <button class="icon-btn" data-copy="${esc(r.token)}" title="${esc(t('vault.copyToken'))}">${icon('i-copy')}</button>
          <button class="icon-btn" data-drop="${esc(r.token)}" title="${esc(t('vault.deleteEntry'))}">${icon('i-trash')}</button>
        </div>
      </td>
    </tr>`).join('');

  $('#vaultEmpty').hidden = state.vault.length > 0;
  $('#vaultFoot').textContent = state.vault.length
    ? t('vault.showing', { shown: rows.length, total: state.vault.length })
    : '';
}

/* ── Kurallar ────────────────────────────────────────── */

async function loadRules() {
  state.rules = (await api('/api/rules')).rules;
  renderRules();
  refreshCounts();
}

function renderRules() {
  $('#rulesCount').textContent = state.rules.length;

  $('#rulesList').innerHTML = state.rules.length
    ? state.rules.map((r) => `
      <div class="rule">
        <div class="rule-top">
          <span class="rule-name">${esc(r.entity_type)}</span>
          <button class="icon-btn" data-del="${esc(r.entity_type)}" title="${esc(t('rules.delete'))}">${icon('i-trash')}</button>
        </div>
        <pre class="regex">${esc(r.patterns[0].regex)}</pre>
        ${r.description ? `<p class="rule-desc">${esc(r.description)}</p>` : ''}
      </div>`).join('')
    : `<div class="empty">${icon('i-rules')}<p>${esc(t('rules.none'))}</p><span>${esc(t('rules.noneHint'))}</span></div>`;
}

async function inferRule() {
  const examples = $('#ruleExamples').value.split('\n').map((s) => s.trim()).filter(Boolean);
  if (!examples.length) { toast(t('toast.needExample'), 'bad'); return; }

  try {
    const { regex } = await api('/api/rules/infer', {
      method: 'POST',
      body: JSON.stringify({ examples }),
    });
    state.inferred = regex;

    $('#inferRegex').textContent = regex;
    $('#inferResult').hidden = false;

    // Türetilen kuralı örneklere karşı doğrula — kullanıcı ne kaydettiğini görsün.
    let tester = null;
    try { tester = new RegExp(regex); } catch { /* JS'de derlenemezse doğrulamayı atla */ }

    $('#inferMatches').innerHTML = examples.map((ex) => {
      const ok = tester ? tester.test(ex) : true;
      return `<div class="match ${ok ? 'ok' : 'bad'}">${icon(ok ? 'i-check' : 'i-close')}<span>${esc(ex)}</span></div>`;
    }).join('');
  } catch (err) {
    toast(err.message, 'bad');
  }
}

async function saveRule() {
  const name = $('#ruleName').value.trim();
  if (!name) { toast(t('toast.needName'), 'bad'); return; }
  if (!state.inferred) return;

  try {
    await api('/api/rules', {
      method: 'POST',
      body: JSON.stringify({ entity_type: name, regex: state.inferred }),
    });
    toast(t('toast.ruleSaved'));
    $('#ruleName').value = '';
    $('#ruleExamples').value = '';
    $('#inferResult').hidden = true;
    state.inferred = null;
    loadRules();
  } catch (err) {
    toast(err.message, 'bad');
  }
}

async function importRules(file) {
  try {
    const definitions = JSON.parse(await file.text());
    if (!Array.isArray(definitions)) throw new Error(t('toast.badRuleFile'));

    const mode = state.rules.length
      ? (await confirmDialog(
          t('dialog.importMode'),
          t('dialog.importModeBody', { n: definitions.length, existing: state.rules.length }),
          t('dialog.importOverwrite')) ? 'replace' : 'merge')
      : 'merge';

    const { count } = await api('/api/rules/import', {
      method: 'POST',
      body: JSON.stringify({ definitions, mode }),
    });
    toast(t('toast.rulesImported', { n: count }));
    loadRules();
  } catch (err) {
    toast(err.message, 'bad');
  }
}

/* ── Sayaçlar ────────────────────────────────────────── */

async function refreshCounts() {
  const [vault, rules] = await Promise.all([api('/api/lookup'), api('/api/rules')]);
  state.vault = vault.rows;
  state.rules = rules.rules;
  $('#navVaultCount').textContent = state.vault.length;
  $('#navRulesCount').textContent = state.rules.length;
}

/* ── Olay bağlama ────────────────────────────────────── */

$$('.nav-item').forEach((b) => b.addEventListener('click', () => showView(b.dataset.view)));

$('#maskBtn').addEventListener('click', runMask);
$('#restoreBtn').addEventListener('click', runRestore);
$('#inferBtn').addEventListener('click', inferRule);
$('#saveRuleBtn').addEventListener('click', saveRule);

$('#copyMasked').addEventListener('click', (e) => copyFrom($('#maskOutput'), e.currentTarget));
$('#copyRestored').addEventListener('click', (e) => copyFrom($('#restoreOutput'), e.currentTarget));

$$('[data-clear]').forEach((b) => b.addEventListener('click', () => {
  const input = $(`#${b.dataset.clear}`);
  input.value = '';
  input.dispatchEvent(new Event('input'));
  input.focus();
}));

$('#maskInput').addEventListener('input', schedulePreview);
$('#nerToggle').addEventListener('change', runPreview);

/* Ayna katmanı textarea ile birlikte kaysın. */
$('#maskInput').addEventListener('scroll', (e) => {
  $('#maskMirror').scrollTop = e.target.scrollTop;
});

$('#vaultBody').addEventListener('click', async (e) => {
  const copyBtn = e.target.closest('[data-copy]');
  if (copyBtn) {
    await navigator.clipboard.writeText(copyBtn.dataset.copy);
    toast(t('toast.tokenCopied'));
    return;
  }

  const dropBtn = e.target.closest('[data-drop]');
  if (!dropBtn) return;
  const token = dropBtn.dataset.drop;
  const ok = await confirmDialog(
    t('dialog.deleteEntry'),
    t('dialog.deleteEntryBody', { token }),
    t('rules.delete'));
  if (!ok) return;
  await api(`/api/lookup/entry/${encodeURIComponent(token)}`, { method: 'DELETE' });
  toast(t('toast.entryDeleted'));
  loadVault();
});

$('#restoreInput').addEventListener('input', (e) => {
  const n = (e.target.value.match(TOKEN_RE) || []).length;
  $('#restoreInputMeta').textContent = t('restore.tokensFound', { n });
});

$('#vaultSearch').addEventListener('input', (e) => {
  state.search = e.target.value;
  renderVault();
});

$('#vaultFilters').addEventListener('click', (e) => {
  const btn = e.target.closest('.filter');
  if (!btn) return;
  const type = btn.dataset.type;
  state.filters.has(type) ? state.filters.delete(type) : state.filters.add(type);
  renderVault();
});

$('#clearVault').addEventListener('click', async () => {
  if (!state.vault.length) { toast(t('toast.vaultEmpty'), 'bad'); return; }
  const ok = await confirmDialog(
    t('dialog.clearVault'),
    t('dialog.clearVaultBody', { n: state.vault.length }),
    t('dialog.clearVaultConfirm'));
  if (!ok) return;
  await api('/api/lookup', { method: 'DELETE' });
  state.filters.clear();
  toast(t('toast.vaultCleared'));
  loadVault();
});

$('#rulesList').addEventListener('click', async (e) => {
  const btn = e.target.closest('[data-del]');
  if (!btn) return;
  const type = btn.dataset.del;
  const ok = await confirmDialog(t('dialog.deleteRule'), t('dialog.deleteRuleBody', { type }), t('rules.delete'));
  if (!ok) return;
  await api(`/api/rules/${encodeURIComponent(type)}`, { method: 'DELETE' });
  toast(t('toast.ruleDeleted'));
  loadRules();
});

$('#importBtn').addEventListener('click', () => $('#importFile').click());
$('#importFile').addEventListener('change', (e) => {
  if (e.target.files[0]) importRules(e.target.files[0]);
  e.target.value = '';
});

/* Sürükle-bırak ile kural içe aktarma */
let dragDepth = 0;
document.addEventListener('dragenter', (e) => {
  if (![...e.dataTransfer.types].includes('Files')) return;
  if (++dragDepth === 1) document.body.classList.add('dragging');
});
document.addEventListener('dragover', (e) => e.preventDefault());
document.addEventListener('dragleave', () => {
  if (--dragDepth <= 0) { dragDepth = 0; document.body.classList.remove('dragging'); }
});
document.addEventListener('drop', (e) => {
  e.preventDefault();
  dragDepth = 0;
  document.body.classList.remove('dragging');
  const file = e.dataTransfer.files[0];
  if (!file) return;
  showView('rules');
  importRules(file);
});

/* Klavye kısayolları */
document.addEventListener('keydown', (e) => {
  if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
    e.preventDefault();
    if (state.view === 'mask') runMask();
    if (state.view === 'restore') runRestore();
  }
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault();
    showView('vault');
    $('#vaultSearch').focus();
    $('#vaultSearch').select();
  }
});

/* ── Dil ─────────────────────────────────────────────── */

function renderLangSwitcher() {
  $('#langs').innerHTML = availableLanguages()
    .map((l) => `<button class="lang ${l.code === getLang() ? 'is-on' : ''}" data-lang="${l.code}">${esc(l.label)}</button>`)
    .join('');
}

$('#langs').addEventListener('click', (e) => {
  const btn = e.target.closest('[data-lang]');
  if (btn) setLanguage(btn.dataset.lang);
});

/* Dil değişince statik metinler i18n tarafından yenilenir; JS ile üretilen
   içerikleri burada yeniden çiziyoruz. */
document.addEventListener('languagechange', () => {
  renderLangSwitcher();
  applyModifierKeyLabels();
  renderVault();
  renderRules();
  runPreview();
  $('#restoreInput').dispatchEvent(new Event('input'));
});

/* ── Başlangıç ───────────────────────────────────────── */

/* Değiştirici tuş etiketi platforma göre: macOS'ta ⌘, diğerlerinde Ctrl.
   Tuş yakalama zaten her ikisini de kabul ediyor, burada yalnızca gösterim düzeltiliyor. */
function applyModifierKeyLabels() {
  if (/Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent)) return;
  $$('kbd.mod').forEach((el) => {
    el.textContent = 'Ctrl';
    el.style.fontSize = '9.5px';
  });
}

applyStaticTranslations();
applyModifierKeyLabels();
renderLangSwitcher();

refreshCounts();
loadRules();
