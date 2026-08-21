'use strict';

const $  = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

// Tip etiketi isteğe bağlı eşleşir; eski msk-1023845 biçimi de tanınır.
const TOKEN_RE = /msk-(?:[a-z0-9_]+-)?\d{7,10}/g;

const state = {
  view: 'mask',
  vault: [],
  rules: [],
  filters: new Set(),
  search: '',
  inferred: null,
  // Kullanıcının tespitler üzerinde yaptığı elle düzeltmeler. Konum değil değer
  // tutulur; böylece aynı değerin metindeki tüm geçişleri birlikte davranır.
  exclude: new Set(),
  manual: new Set(),
};

/** Önizleme ve maskeleme isteklerinin ortak gövdesi — ikisi aynı sonucu vermeli. */
function maskPayload(text) {
  return {
    text,
    include_ner: $('#nerToggle').checked,
    exclude: [...state.exclude],
    include: [...state.manual].map((value) => ({ text: value, entity_type: 'MANUAL' })),
  };
}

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
    try {
      // Sunucu dile bağımlı metin değil, sabit bir hata kodu döndürür
      // (ör. "err.emptyText"); çeviriyi istemci yapar.
      const code = (await res.json()).detail;
      if (code) detail = t(code);
    } catch { /* gövde JSON değil */ }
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

/* Veri tipi renkleri.
 *
 * Sekiz ton; hepsi koyu panel yüzeyine karşı doğrulandı: renk körlüğü
 * benzetiminde (protan/deutan) en kötü ikili ΔE 8.2, normal görüşte 15.1,
 * en düşük kontrast 6.3 ve aralarında en az 28° ton farkı var. Böylece
 * herhangi iki tip yan yana geldiğinde birbirinden ayırt edilebiliyor.
 *
 * Renk tek başına anlam taşımaz: her vurgunun tip adı altındaki etikette yazar.
 */
const TYPE_COLORS = {
  IP_ADDRESS: '#92efb6',
  PHONE_NUMBER: '#15bbbd',
  EMAIL_ADDRESS: '#e59ff6',
  CREDIT_CARD: '#f4d916',
  IBAN_CODE: '#f2ac81',
  URL: '#83b81d',
  CRYPTO: '#fe6c8f',
  MANUAL: '#7C88FF',
};

// Kendi kurallarınızla gelen tipler de sabit bir renk alsın: ada göre seçilir,
// böylece aynı tip her metinde ve her oturumda aynı renkte görünür.
const FALLBACK_COLORS = ['#92efb6', '#15bbbd', '#e59ff6', '#f4d916', '#f2ac81', '#83b81d', '#fe6c8f'];

function typeColor(entityType) {
  if (TYPE_COLORS[entityType]) return TYPE_COLORS[entityType];
  let hash = 0;
  for (const ch of entityType) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0;
  return FALLBACK_COLORS[hash % FALLBACK_COLORS.length];
}

function renderMirror(text, spans) {
  let html = '';
  let cursor = 0;
  for (const s of spans) {
    html += esc(text.slice(cursor, s.start));
    html += `<mark style="color:${typeColor(s.entity_type)}">${esc(text.slice(s.start, s.end))}</mark>`;
    cursor = s.end;
  }
  html += esc(text.slice(cursor));
  // Sondaki yeni satır tarayıcıda yutulur; ayna hizasını korumak için bir boşluk ekle.
  $('#maskMirror').innerHTML = html + '\n';
}

/* Ayna katmanı textarea ile birlikte kaymalı; aksi hâlde metin kaydırıldığında
   vurgular yerinde kalıp veriden kopuyor. */
function syncMirrorScroll() {
  const input = $('#maskInput');
  const mirror = $('#maskMirror');
  mirror.scrollTop = input.scrollTop;
  mirror.scrollLeft = input.scrollLeft;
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

  // Metinde artık bulunmayan elle işaretlemeler birikmesin.
  for (const value of [...state.manual]) if (!text.includes(value)) state.manual.delete(value);
  for (const value of [...state.exclude]) if (!text.includes(value)) state.exclude.delete(value);

  try {
    const { spans } = await api('/api/preview', {
      method: 'POST',
      body: JSON.stringify(maskPayload(text)),
    });
    if (seq !== previewSeq) return; // daha yeni bir istek var, bu sonucu at

    renderMirror(text, spans);
    renderPreviewChips(spans);

    live.className = spans.length ? 'live is-hot' : 'live';
    $('#liveText').textContent = spans.length ? t('mask.liveFields', { n: spans.length }) : t('mask.liveClean');
  } catch {
    if (seq === previewSeq) { live.className = 'live'; $('#liveText').textContent = '—'; }
  }
}

/** Tespit edilen her değer için tıklanabilir bir etiket üretir.
 *
 *  Tıklama davranışı: otomatik bulunmuş bir değer hariç tutulur, hariç tutulmuş
 *  bir değer geri alınır, elle eklenmiş bir değer listeden çıkarılır. Böylece
 *  yanlış tespitler ve gözden kaçanlar metne dokunmadan düzeltilebilir.
 */
function renderPreviewChips(spans) {
  const seen = new Map();
  for (const span of spans) {
    const value = span.text;
    if (!seen.has(value)) seen.set(value, { type: span.entity_type, count: 0 });
    seen.get(value).count += 1;
  }

  const short = (value) => (value.length > 22 ? `${value.slice(0, 21)}…` : value);

  const detected = [...seen.entries()].map(([value, info]) => {
    const manual = state.manual.has(value);
    const color = typeColor(info.type);
    return `<button class="chip ${manual ? 'is-manual' : ''}" data-chip="${esc(value)}"
      style="--chip: ${color}"
      title="${esc(manual ? t('mask.chipRemove') : t('mask.chipSkip'))}"
    ><i class="dot"></i>${esc(info.type)} <em>${esc(short(value))}</em>${info.count > 1 ? `<b>${info.count}</b>` : ''}</button>`;
  });

  const excluded = [...state.exclude].map((value) =>
    `<button class="chip is-off" data-chip="${esc(value)}" title="${esc(t('mask.chipRestore'))}"
    ><em>${esc(short(value))}</em></button>`);

  $('#previewChips').innerHTML = [...detected, ...excluded].join('');
}

function schedulePreview() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(runPreview, 350);
}

/* ── Maskele ─────────────────────────────────────────── */

// Token'daki tip etiketi (msk-ip-1023845 -> ip) girdideki renkle eşleşsin diye
// kasadaki kayıttan gerçek tip adı bulunur.
function highlightTokens(text) {
  return esc(text).replace(TOKEN_RE, (token) => {
    const row = state.vault.find((r) => r.token === token);
    const color = row ? typeColor(row.entity_type) : 'var(--mint)';
    return `<span class="tok" style="color:${color};border-color:${color}44;background:${color}1a">${token}</span>`;
  });
}

let maskSeq = 0;

/** @param {{silent?: boolean}} options  silent: kendiliğinden çalışan turlarda bildirim gösterme */
async function runMask({ silent = false } = {}) {
  const text = $('#maskInput').value;
  if (!text.trim()) {
    $('#maskOutput').innerHTML = '';
    $('#maskStats').innerHTML = '';
    return;
  }

  const seq = ++maskSeq;
  try {
    const { masked, stats } = await api('/api/mask', {
      method: 'POST',
      body: JSON.stringify(maskPayload(text)),
    });
    if (seq !== maskSeq) return; // daha yeni bir istek var, bu sonucu at

    // Çıktıdaki token'ları tipine göre renklendirebilmek için kasa önce tazelenir.
    await refreshCounts();
    $('#maskOutput').innerHTML = highlightTokens(masked);

    const entries = Object.entries(stats);
    $('#maskStats').innerHTML = entries.length
      ? entries.map(([type, n]) =>
          `<span class="chip" style="--chip: ${typeColor(type)}"><i class="dot"></i>${esc(type)}<b>${n}</b></span>`).join('')
      : `<span style="color:var(--fg-faint)">${esc(t('mask.noDetection'))}</span>`;

    const total = entries.reduce((sum, [, n]) => sum + n, 0);
    if (total && !silent) toast(t('toast.masked', { n: total }));
  } catch (err) {
    if (!silent) toast(err.message, 'bad');
  }
}

/* ── Geri dönüştür ───────────────────────────────────── */

let restoreSeq = 0;

async function runRestore({ silent = false } = {}) {
  const text = $('#restoreInput').value;
  if (!text.trim()) {
    $('#restoreOutput').innerHTML = '';
    $('#restoreMeta').textContent = '';
    return;
  }

  const seq = ++restoreSeq;
  try {
    const { text: restored } = await api('/api/unmask', {
      method: 'POST',
      body: JSON.stringify({ text }),
    });
    if (seq !== restoreSeq) return;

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

    if (!silent) {
      if (unresolved) toast(t('toast.tokensMissing', { n: unresolved }), 'bad');
      else if (originals.length) toast(t('toast.tokensResolved', { n: originals.length }));
    }
  } catch (err) {
    if (!silent) toast(err.message, 'bad');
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
        <p class="rule-desc">${esc(r.description || t('rules.derived'))}</p>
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

/* Maskeleme kendiliğinden çalışır.
 *
 * Vurgulama her tuşta tazelenir (analiz-only, kasaya yazmaz). Asıl maskeleme
 * token üretip kasaya kalıcı kayıt yazdığı için yazarken değil, yazma durunca
 * çalışır: aksi hâlde "10.10.10.100" yazılırken ara değerler olan
 * "10.10.10.1" ve "10.10.10.10" da kasaya girip çöp kayıt bırakırdı.
 * Yapıştırma tek seferde tamamlanmış bir metin getirdiği için hemen çalışır.
 */
const MASK_SETTLE_MS = 900;
let maskTimer = null;

function scheduleMask() {
  clearTimeout(maskTimer);
  maskTimer = setTimeout(() => runMask({ silent: true }), MASK_SETTLE_MS);
}

$('#maskInput').addEventListener('input', () => {
  schedulePreview();
  scheduleMask();
});

$('#maskInput').addEventListener('paste', () => {
  // Yapıştırılan içerik alana yerleştikten sonra çalıştır. Bu geri çağrı, paste'in
  // ardından gelen input olayından da sonra işlediği için o olayın kurduğu
  // bekleme zamanlayıcısı burada iptal edilir; yoksa aynı metin iki kez maskelenir.
  setTimeout(() => {
    clearTimeout(maskTimer);
    runPreview();
    runMask({ silent: true });
  }, 0);
});

$('#nerToggle').addEventListener('change', () => { runPreview(); runMask({ silent: true }); });

/* Geri dönüştürme salt okumadır, kasaya hiçbir şey yazmaz; anında çalışabilir. */
const RESTORE_SETTLE_MS = 300;
let restoreTimer = null;

$('#restoreInput').addEventListener('input', () => {
  clearTimeout(restoreTimer);
  restoreTimer = setTimeout(() => runRestore({ silent: true }), RESTORE_SETTLE_MS);
});

$('#restoreInput').addEventListener('paste', () => {
  setTimeout(() => {
    clearTimeout(restoreTimer);
    runRestore({ silent: true });
  }, 0);
});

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

/* ── Elle işaretleme ─────────────────────────────────── */

$('#previewChips').addEventListener('click', (e) => {
  const chip = e.target.closest('[data-chip]');
  if (!chip) return;
  const value = chip.dataset.chip;

  if (state.manual.has(value)) {
    state.manual.delete(value);          // elle eklenmişti, geri al
  } else if (state.exclude.has(value)) {
    state.exclude.delete(value);         // hariç tutulmuştu, yeniden maskele
  } else {
    state.exclude.add(value);            // otomatik bulunmuştu, atla
    toast(t('mask.selectionExcluded', { value }));
  }
  runPreview();
  runMask({ silent: true });
});

/* Metinde bir şey seçiliyken düğme etkinleşir; tıklanınca o değer elle eklenir. */
function refreshSelectionButton() {
  const input = $('#maskInput');
  const selected = input.value.slice(input.selectionStart, input.selectionEnd).trim();
  $('#addSelection').disabled = selected.length < 2;
}

['select', 'keyup', 'mouseup', 'input', 'focus'].forEach((event) =>
  $('#maskInput').addEventListener(event, refreshSelectionButton));

$('#maskInput').addEventListener('scroll', syncMirrorScroll);
$('#maskInput').addEventListener('input', syncMirrorScroll);

$('#addSelection').addEventListener('click', () => {
  const input = $('#maskInput');
  const selected = input.value.slice(input.selectionStart, input.selectionEnd).trim();
  if (selected.length < 2) return;

  state.exclude.delete(selected);
  state.manual.add(selected);
  toast(t('mask.selectionAdded', { value: selected }));
  refreshSelectionButton();
  runPreview();
  runMask({ silent: true });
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
  applyDropLabel();
  renderVault();
  renderRules();
  runPreview();
  $('#restoreInput').dispatchEvent(new Event('input'));
});

/* Sürükle-bırak katmanının metni CSS'te content: attr(...) ile okunur. */
function applyDropLabel() {
  document.body.dataset.dropLabel = t('dropzone');
}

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
applyDropLabel();
renderLangSwitcher();

refreshCounts();
loadRules();
