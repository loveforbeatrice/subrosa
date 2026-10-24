'use strict';

/* ── Karşılaştır ─────────────────────────────────────────
   İki kaynaktaki kayıtlar sunucuda (yerelde) eşleştirilir. İlişki her zaman
   işaret + sözcükle gösterilir; renk tek başına anlam taşımaz. */

const RELATIONS = {
  equal: '=',
  same: '≡',
  family: '≈',
  similar: '~',
  different: '≠',
};

// Çok büyük girdilerde binlerce kart DOM'u kilitler; listeler parça parça açılır.
const CMP_PAGE = 200;

const C = { result: null, error: '', busy: false, limits: {} };
let cmpSeq = 0;

const resetLimits = () => { C.limits = { pairs: CMP_PAGE, only_a: CMP_PAGE, only_b: CMP_PAGE, values: CMP_PAGE }; };
resetLimits();

async function runCompare() {
  const a = $('#cmpA').value;
  const b = $('#cmpB').value;
  const seq = ++cmpSeq;
  if (!a.trim() || !b.trim()) {
    Object.assign(C, { result: null, error: '', busy: false });
    renderCompare();
    return;
  }
  C.busy = true;
  renderStatus();
  try {
    const res = await post('/api/compare', { a, b, threshold: Number($('#cmpThreshold').value) });
    if (seq !== cmpSeq) return;
    Object.assign(C, { result: res, error: '' });
    resetLimits();
  } catch (err) {
    if (seq !== cmpSeq) return;
    Object.assign(C, { result: null, error: err.message });
  }
  C.busy = false;
  renderCompare();
}

const scheduleCompare = debounce(runCompare, 500);

/* ── Parçalar ────────────────────────────────────────── */

/** Orijinal ya da ondan türeyen metin (fark, açıklama) yalnızca açıkken ya da keep alanında yazılır. */
const showsOriginal = (action) => $('#cmpOriginals').checked || action === 'keep';

/** Kapalıyken token gösterilir; token'ı olmayan (kasada bulunmayan) maskelenecek değer
 *  de açık yazılmaz, yerine anlamı gelir. keep alanları girdideki hâliyle (içindeki
 *  token'larla, `shown`) görünür. Açıkken orijinal. */
function cmpValue(value, token, { type, action } = {}, shown = null) {
  const open = $('#cmpOriginals').checked;
  if (!open && token) return tokenHTML(token);
  if (!open && shown != null) value = shown;
  if (value === null || value === undefined || value === '') return '<span class="faint">—</span>';
  if (!showsOriginal(action)) {
    return `<span class="cval is-hidden" title="${esc(t('compare.notInVault'))}">[${esc(meaningLabel(type) || '•••')}]</span>`;
  }
  return `<span class="cval">${esc(value)}</span>`;
}

function relBadge(relation, score) {
  const name = RELATIONS[relation] ? relation : 'different';
  const label = t(`rel.${name}`);
  const title = typeof score === 'number' ? `${label} · ${score.toFixed(2)}` : label;
  return `<span class="rel rel-${name}" title="${esc(title)}"><b aria-hidden="true">${RELATIONS[name]}</b>${esc(label)}</span>`;
}

function scoreMeter(score) {
  const value = typeof score === 'number' ? score : 0;
  return `<span class="meter" role="img" aria-label="${esc(t('compare.score', { n: value.toFixed(2) }))}">`
    + `<span class="meter-bar"><i style="width:${Math.round(value * 100)}%"></i></span>${value.toFixed(2)}</span>`;
}

const lineTag = (record) => (typeof record?.line === 'number' ? t('compare.line', { n: record.line }) : '');

function pairCard(p) {
  const where = [lineTag(p.a) && `A ${lineTag(p.a)}`, lineTag(p.b) && `B ${lineTag(p.b)}`].filter(Boolean).join(' · ');
  return `
    <article class="pair">
      <header class="pair-head">
        <span class="rule-name">${esc(p.rule)}</span>
        ${where ? `<span class="faint">${esc(where)}</span>` : ''}
        <span class="grow"></span>
        ${scoreMeter(p.score)}
      </header>
      <div class="pf pf-head" aria-hidden="true"><span>${esc(t('compare.field'))}</span><span>A</span><span></span><span>B</span><span></span></div>
      ${(p.fields || []).map((f) => `
        <div class="pf">
          <span class="pf-name"><code>${esc(f.name)}</code><em>${esc(meaningLabel(f.type))}</em></span>
          <span class="pf-val"><span class="sr-only">A:</span>${cmpValue(f.a, f.a_token, f, f.a_shown)}</span>
          ${relBadge(f.relation, f.score)}
          <span class="pf-val"><span class="sr-only">B:</span>${cmpValue(f.b, f.b_token, f, f.b_shown)}</span>
          <span class="pf-delta">${deltaText(f)}</span>
        </div>`).join('')}
    </article>`;
}

/** Fark orijinallerden türer: keep alanı token'dan çözülen değer taşıyorsa kapalıyken yazılmaz. */
function deltaText(f) {
  const fromVault = (f.a_shown ?? f.a) !== f.a || (f.b_shown ?? f.b) !== f.b;
  return showsOriginal(f.action) && ($('#cmpOriginals').checked || !fromVault) ? esc(f.delta || '') : '';
}

function recordRow(record) {
  return `<li class="crec"><span class="rule-name">${esc(record.rule)}</span>${lineTag(record) ? `<span class="faint">${esc(lineTag(record))}</span>` : ''}`
    + (record.fields || []).map((f) => `<span class="crec-field"><code>${esc(f.name)}</code>${cmpValue(f.value, f.token, f, f.shown)}</span>`).join('')
    + '</li>';
}

/* Sunucu uzun listeleri kırpar, tam sayıyı özette verir; kırpılan kısım yalnızca sayıyla anılır. */
function moreButton(key, list, total) {
  const shown = Math.min(C.limits[key], list.length);
  if (shown < list.length) {
    return `<button class="btn-mini cmp-more" data-more="${key}">${esc(t('compare.more', { shown, total }))}</button>`;
  }
  return total > shown ? `<p class="faint cmp-more">${esc(t('compare.truncated', { n: total - shown }))}</p>` : '';
}

function section(title, count, body) {
  return `<section class="cmp-section"><div class="section-label"><span>${esc(title)}</span> <span>${count}</span></div>${body}</section>`;
}

function summaryChips(s) {
  const stat = (label, n, glyph = '') =>
    `<span class="stat">${glyph ? `<b class="stat-glyph" aria-hidden="true">${glyph}</b>` : ''}${esc(label)}<b>${n ?? 0}</b></span>`;
  return `<div class="cmp-summary">
      ${stat(t('compare.matched'), s.matched)}
      ${stat(t('compare.onlyA'), s.only_a)}
      ${stat(t('compare.onlyB'), s.only_b)}
      <span class="cmp-sep" aria-hidden="true"></span>
      ${Object.entries(RELATIONS).map(([name, glyph]) => stat(t(`rel.${name}`), s[name], glyph)).join('')}
    </div>
    <p class="faint cmp-counts">${esc(t('compare.records', { a: s.records_a ?? 0, b: s.records_b ?? 0 }))}</p>`;
}

function valuesTable(values) {
  return `<div class="table-wrap"><table class="table table-compact">
    <thead><tr><th>${esc(t('compare.colType'))}</th><th>A</th><th>${esc(t('compare.colRelation'))}</th><th>B</th><th>${esc(t('compare.colScore'))}</th></tr></thead>
    <tbody>${values.slice(0, C.limits.values).map((v) => `
      <tr>
        <td><span class="tag">${esc(meaningLabel(v.type))}</span></td>
        <td>${cmpValue(v.a, v.a_token, v)}</td>
        <td>${relBadge(v.relation, v.score)}</td>
        <td>${cmpValue(v.b, v.b_token, v)}</td>
        <td class="mono">${typeof v.score === 'number' ? v.score.toFixed(2) : ''}</td>
      </tr>`).join('')}</tbody>
  </table></div>`;
}

/* ── Çizim ───────────────────────────────────────────── */

function renderStatus() {
  const status = $('#cmpStatus');
  status.classList.toggle('is-busy', C.busy);
  if (C.busy) { status.textContent = t('compare.running'); return; }
  const s = C.result?.summary;
  status.textContent = s ? t('compare.done', { n: s.matched ?? 0 }) : '';
}

/* Sonuç varken girişler daralır ki eşleşmeler ilk bakışta görünsün; "Genişlet" geri açar. */
function renderInputsSize() {
  const view = $('.view[data-view="compare"]');
  view.classList.toggle('has-results', Boolean(C.result));
  const btn = $('#cmpExpand');
  btn.hidden = !C.result;
  btn.textContent = t(view.classList.contains('is-expanded') ? 'compare.collapse' : 'compare.expand');
}

function renderCompare() {
  renderStatus();
  renderInputsSize();
  const out = $('#cmpResults');
  if (C.error) {
    out.innerHTML = `<div class="cmp-error" role="alert">${icon('i-alert')}<span>${esc(C.error)}</span></div>`;
    return;
  }
  if (!C.result) {
    out.innerHTML = `<div class="empty">${icon('i-compare')}<p>${esc(t('compare.empty'))}</p><span>${esc(t('compare.emptyHint'))}</span></div>`;
    return;
  }
  const { summary = {}, pairs = [], only_a: onlyA = [], only_b: onlyB = [], values = [] } = C.result;
  const nothing = !pairs.length && !onlyA.length && !onlyB.length && !values.length;
  // Eski sunucu summary.values göndermez; o zaman liste uzunluğu tam sayıdır.
  const total = (list, count) => Math.max(list.length, count ?? 0);
  const n = {
    pairs: total(pairs, summary.matched),
    only_a: total(onlyA, summary.only_a),
    only_b: total(onlyB, summary.only_b),
    values: total(values, summary.values),
  };
  out.innerHTML = summaryChips(summary)
    + (nothing ? `<div class="empty"><p>${esc(t('compare.noRecords'))}</p><span>${esc(t('compare.noRecordsHint'))}</span></div>` : '')
    + (pairs.length ? section(t('compare.pairs'), n.pairs,
        pairs.slice(0, C.limits.pairs).map(pairCard).join('') + moreButton('pairs', pairs, n.pairs)) : '')
    + (onlyA.length ? section(t('compare.onlyA'), n.only_a,
        `<ul class="crecs">${onlyA.slice(0, C.limits.only_a).map(recordRow).join('')}</ul>${moreButton('only_a', onlyA, n.only_a)}`) : '')
    + (onlyB.length ? section(t('compare.onlyB'), n.only_b,
        `<ul class="crecs">${onlyB.slice(0, C.limits.only_b).map(recordRow).join('')}</ul>${moreButton('only_b', onlyB, n.only_b)}`) : '')
    + (values.length ? section(t('compare.values'), n.values, valuesTable(values) + moreButton('values', values, n.values)) : '');
}

/* ── Olay bağlama ────────────────────────────────────── */

['#cmpA', '#cmpB'].forEach((id) => $(id).addEventListener('input', scheduleCompare));

$('#cmpThreshold').addEventListener('input', (e) => {
  $('#cmpThresholdOut').textContent = Number(e.target.value).toFixed(2);
  scheduleCompare();
});

$('#cmpOriginals').addEventListener('change', renderCompare);

$('#cmpExpand').addEventListener('click', () => {
  $('.view[data-view="compare"]').classList.toggle('is-expanded');
  renderInputsSize();
});

$('#cmpResults').addEventListener('click', (e) => {
  const more = e.target.closest('[data-more]');
  if (!more) return;
  C.limits[more.dataset.more] += CMP_PAGE;
  renderCompare();
});

bindFamilyHover($('#cmpResults'));
document.addEventListener('languagechange', renderCompare);
document.addEventListener('typeschange', () => { if (C.result) renderCompare(); });

renderCompare();
