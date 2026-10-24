'use strict';

/* ── Kurallar: sicil ve kural sihirbazı ──────────────────
   Yeni kural bir örnek satırdan kurulur:
     Örnek          satır yazılır; alanlar fareyle seçilip anlam verilir (her alan kendi renginde)
     Alan haritası  işaretler alan bloklarına ayrılır: ad, anlam, maskele / açık bırak
     Yapı           ayraç satırdan okunur; sabit genişlik ya da tek değer seçilebilir;
                    regex sunucuda bu seçimlerden kurulur
     Deneme         üretilen satırlar kart kart sorulur: kural doğru mu okuyor? Kalan fark
                    ayarlarla kapatılmaya çalışılır; kapanmazsa yapay zekâ için belge hazırlanır
     Ad ve kayıt
   Hazır regex'i olan (ya da yapay zekâdan getiren) kullanıcı Regex adımından girer;
   kayıtlı kurallar da orada açılır, çünkü alan ofsetleri saklanmaz. */

const fieldColor = (i) => FALLBACK_COLORS[i % FALLBACK_COLORS.length];
const REDUCED_MOTION = matchMedia('(prefers-reduced-motion: reduce)');
const animate = () => !REDUCED_MOTION.matches;
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const DECK_VISIBLE = 3;
const SWIPE_AT = 110;
const MORE_CARDS = 6;

function freshBuilder() {
  return {
    editing: null,        // düzenlenen kuralın asıl adı
    base: null,           // düzenlenen kuralın sihirbazda görünmeyen ama korunacak alanları
    mode: 'record',       // 'record': örnekten kurulur · 'regex': kullanıcı yazar
    primary: '',          // örnek satır
    fields: [],           // {name, start, end, text, type, action, shape, autoName, autoAction}
    structure: 'delimited',
    structureChosen: false,
    anchor: true,         // kayıt satırın tamamı mı
    learn: false,         // tek değer: "doğru" denen kart değerleri de örnek sayılır
    composed: null,       // {regex, groups, checks}
    composeError: '',
    meta: {},             // regex biçimi: grup adı -> {type, action}
    groups: [],
    regexTest: null,      // regex adımındaki canlı deneme
    regexError: null,
    sample: null,
    deck: [],             // {id, origin, probe, line, values?, gaps?, names?, pads?, focus?, verdict, expect, boundary, wrong,
                          //  seen?: yanıtlarken görülen ayrım, truth?: onaylanan alan değerleri,
                          //  wrongs?: satırda reddedilen tüm ayrımlar}
    deckSig: '',
    seed: 1,
    deckLayout: '',       // destenin kurulduğu alan düzeni (örnek, alan yerleri ve adları)
    history: [],          // geri alma: {id: yanıtlanan kart, split: yanıt c.wrongs'a ayrım ekledi mi}
    proposal: null,       // uzlaşma önerisi
    negotiating: false,
    explodedSig: '',      // alan haritası en son hangi alanlarla açıldı
    step: 'example',
    visited: new Set(['example']),
    fromRule: false,
    dirty: false,
  };
}

let B = freshBuilder();
let wizardOpen = false;
let wizardOpener = null;
let advancing = false; // İleri/Kaydet yeniden girişe kapalı: çift tık adım atlatmasın, çift kayıt olmasın
let cardSeq = 0;

/** Dosya açıkken kabuk ve gövde sınıf alır: arkadaki görünüm solar, bildirimler alt çubuğun üstüne çıkar. */
function setSheetOpen(on) {
  $('#main').classList.toggle('has-sheet', on);
  document.body.classList.toggle('has-sheet', on);
}

/* ── Kural listesi (sicil) ───────────────────────────── */

async function loadRules() {
  try {
    state.rules = (await api('/api/rules')).rules;
  } catch (err) {
    toast(err.message, 'bad');
  }
  renderRules();
  refreshCounts();
}

/** Kayıtlı tanımı POST /api/rules gövdesine çevirir (aç/kapa ve düzenleme için). */
function ruleRequest(def) {
  const pattern = def.patterns?.[0] || {};
  return {
    entity_type: def.entity_type,
    description: def.description || '',
    regex: pattern.regex || '',
    score: pattern.score ?? 0.8,
    context: def.context || [],
    deny_list: def.deny_list || [],
    enabled: def.enabled !== false,
    multiline: Boolean(def.multiline),
    ignorecase: def.ignorecase !== false,
    fields: def.fields || [],
    examples: def.examples || [],
  };
}

function fieldChip(f) {
  const keep = f.action === 'keep';
  const action = t(keep ? 'builder.actionKeep' : 'builder.actionMask');
  return `<span class="fchip ${keep ? 'is-keep' : ''}" title="${esc(action)}">${icon(keep ? 'i-eye' : 'i-mask')}`
    + `<span class="sr-only">${esc(action)}:</span><code>${esc(f.group)}</code><span aria-hidden="true">→</span>${esc(meaningLabel(f.type))}</span>`;
}

function ruleRow(r) {
  const name = r.entity_type;
  const enabled = r.enabled !== false;
  const fields = r.fields || [];
  const regex = r.patterns?.[0]?.regex || (r.deny_list || []).join(', ');
  const fallback = fields.length ? 'rules.structured' : (r.patterns?.length ? 'rules.derived' : 'rules.denyList');
  return `
    <article class="rule ${enabled ? '' : 'is-off'} ${wizardOpen && B.editing === name ? 'is-editing' : ''}" data-rule="${esc(name)}">
      <div class="rule-main">
        <div class="rule-top">
          <span class="rule-name">${esc(name)}</span>
          ${fields.length ? `<span class="badge is-accent">${esc(t('rules.structuredBadge'))}</span>` : ''}
        </div>
        <p class="rule-desc">${esc(r.description || t(fallback))}</p>
        ${regex ? `<pre class="regex"><span class="clamp">${esc(regex)}</span></pre>` : ''}
        ${fields.length ? `<div class="fchips">${fields.map(fieldChip).join('')}</div>` : ''}
      </div>
      <div class="rule-side">
        <label class="switch switch-sm" title="${esc(t(enabled ? 'rules.enabled' : 'rules.disabled'))}">
          <input type="checkbox" data-toggle="${esc(name)}" ${enabled ? 'checked' : ''} aria-label="${esc(t('rules.enabledFor', { name }))}">
          <span class="switch-track"><span class="switch-thumb"></span></span>
        </label>
        <button class="icon-btn" data-edit="${esc(name)}" title="${esc(t('rules.edit'))}" aria-label="${esc(t('rules.edit'))}: ${esc(name)}">${icon('i-edit')}</button>
        <button class="icon-btn" data-del="${esc(name)}" title="${esc(t('rules.delete'))}" aria-label="${esc(t('rules.delete'))}: ${esc(name)}">${icon('i-trash')}</button>
      </div>
    </article>`;
}

function renderRules() {
  $('#rulesCount').textContent = state.rules.length;
  $('#rulesList').innerHTML = state.rules.length
    ? state.rules.map(ruleRow).join('')
    : `<div class="empty">${icon('i-rules')}<p>${esc(t('rules.none'))}</p><span>${esc(t('rules.noneHint'))}</span>`
      + `<button type="button" class="btn btn-ghost" id="ruleFirst">${icon('i-plus')}<span>${esc(t('rules.firstRule'))}</span></button></div>`;
}

async function toggleRule(input) {
  const def = state.rules.find((r) => r.entity_type === input.dataset.toggle);
  if (!def) return;
  try {
    await post('/api/rules', { ...ruleRequest(def), enabled: input.checked });
    // Sihirbazda açık olan kural kaydedilince eski anlık görüntü bu seçimi geri almasın.
    if (B.editing === def.entity_type && B.base) B.base.enabled = input.checked;
    toast(t(input.checked ? 'toast.ruleEnabled' : 'toast.ruleDisabled', { name: def.entity_type }));
    await loadRules();
    // Liste yeniden çizildi; klavye odağı aynı anahtarda kalsın.
    $(`[data-toggle="${CSS.escape(def.entity_type)}"]`)?.focus({ preventScroll: true });
  } catch (err) {
    input.checked = !input.checked;
    toast(err.message, 'bad');
  }
}

async function deleteRule(type) {
  const ok = await confirmDialog(t('dialog.deleteRule'), t('dialog.deleteRuleBody', { type }), t('rules.delete'));
  if (!ok) return;
  try {
    await api(`/api/rules/${encodeURIComponent(type)}`, { method: 'DELETE' });
    toast(t('toast.ruleDeleted'));
    if (B.editing === type) { if (wizardOpen) hideSheet(resetBuilder); else resetBuilder(); }
    loadRules();
  } catch (err) {
    toast(err.message, 'bad');
  }
}

/* ── Motor: ortak okuyucular ─────────────────────────── */

const normalizeName = (value) => value.trim().toUpperCase().replace(/[\s-]+/g, '_');

/* Sunucu grup adını builder._safe_name ile yeniden yazar (Türkçe katlanır, küçük harf,
   en çok 32); buradaki ad onun sabit noktası olmalı ki regex ile alanlar aynı adı taşısın. */
const safeGroupName = (name) => {
  const slug = String(name || '').replace(/ı/g, 'i').normalize('NFKD').replace(/\p{M}/gu, '').toLowerCase()
    .replace(/[.'’`]/g, '').split(/[^\p{L}\p{N}]+/u).filter(Boolean).join('_')
    .replace(/[^a-z0-9_]/g, '').replace(/_+/g, '_').replace(/^_/, '').slice(0, 32).replace(/_$/, '');
  return (/^\d/.test(slug) ? `_${slug}` : slug) || t('builder.fieldBase');
};

/** Sunucu yinelenen adı reddeder; çakışan ada onun gibi _2, _3 eklenir. */
function uniqueGroupName(name, taken) {
  const base = safeGroupName(name);
  let unique = base;
  for (let n = 2; taken.has(unique); n++) unique = safeGroupName(`${base.slice(0, 28)}_${n}`);
  return unique;
}

const isRecord = () => B.mode === 'record';
const fixedMode = () => isRecord() && B.structure === 'fixed';

function currentRegex() {
  return isRecord() ? (B.composed?.regex || '') : $('#bRegex').value;
}

/** Görünen alan satırları; örnekten kurulan kuralda işaretler, regex biçiminde gruplar. */
function fieldRows() {
  if (isRecord()) return B.fields;
  return B.groups.map((name) => ({ name, type: '', action: 'mask', ...B.meta[name] }));
}

/** Kaydedilen/denenen alanlar: anlamı seçilmemiş gruplar alan sayılmaz. */
const apiFields = () => fieldRows().filter((f) => f.type)
  .map((f) => ({ group: f.name, type: f.type, action: f.action }));

function rowIndex() {
  return new Map(fieldRows().map((f, index) => [f.name, { ...f, index }]));
}

function markDirty() {
  B.dirty = true;
}

/* ── Anlamlar ─────────────────────────────────────────── */

const FIELD_NAMES = {
  CUSTOMER: 'musteri', BANDWIDTH: 'kapasite', SERVICE_TYPE: 'tur', CIRCUIT_ID: 'devre', RECORD_ID: 'kayit',
  SITE: 'lokasyon', NUMBER: 'sayi', TEXT: 'metin', IP_ADDRESS: 'ip', EMAIL_ADDRESS: 'eposta',
  PHONE_NUMBER: 'telefon', PERSON: 'kisi', LOCATION: 'konum',
};
const KEEP_BY_DEFAULT = new Set(['BANDWIDTH', 'SERVICE_TYPE']);
/* Sunucudaki builder._SERVICE_WORDS ile aynı liste. Büyük harfli değer ancak "_" ile ayrılan bir
   parçası bu sözcüklerden biri ya da kapasiteyse hizmet türüdür; KADIKOY, KADIKOY_MODA gibi yer
   adları hizmet türü sayılıp açık bırakılmasın. */
const SERVICE_WORDS = new Set(`mpls vpn ipvpn vpls me metro ethernet internet dia sdwan wan lan adsl vdsl xdsl shdsl
  ftth fttb fttx gpon lte voip sip pri iptv sdh tdm dwdm wdm iplc`.split(/\s+/));
/* semantics.bandwidth_kbps'in eşi: birimi (K/M/G/T) olmayan sayı kapasite değildir. */
const BANDWIDTH_VALUE = /^\s*([1-9]\d{0,2}(?:\.000){1,4}|[1-9]\d{0,2}(?:,000){1,4}|\d{1,15}(?:[.,]\d{1,15})?)\s*([kmgt]?)\s*(?:b(?:ps|its?(?:\/?s)?|\/s)?|bps)?\s*$/i;
const isBandwidth = (v) => v.length <= 64 && Boolean(BANDWIDTH_VALUE.exec(v)?.[2]);
const COMPANY_MARK = /\b(ltd|limited|şti|sti|a\.?ş|as|inc|llc|gmbh|corp|plc|holding|grup|group|telekom|bilişim|teknoloji|yazılım|enerji|lojistik|sanayi|ticaret)\b\.?/iu;

/** Seçilen parçanın en olası anlamı; sunucudaki builder.guess_type'ın arayüz eşi
 *  (kapasite ve hizmet türü kuralları birebir aynı). */
function guessMeaning(text) {
  const v = text.trim();
  if (isBandwidth(v)) return 'BANDWIDTH';
  if (/^\d{1,3}(?:\.\d{1,3}){3}$/.test(v)) return 'IP_ADDRESS';
  if (/^[\w.+-]+@[\w-]+(?:\.[\w-]+)+$/.test(v)) return 'EMAIL_ADDRESS';
  if (/^\+?\d[\d ()-]{8,}\d$/.test(v) && /\s|-|\(/.test(v)) return 'PHONE_NUMBER';
  if (/^\d+$/.test(v)) return 'NUMBER';
  if (COMPANY_MARK.test(v)) return 'CUSTOMER';
  if (/^[A-ZÇĞİÖŞÜ]{2,}(?:_[A-ZÇĞİÖŞÜ0-9]+)*$/.test(v)
    && v.split('_').some((w) => SERVICE_WORDS.has(w.toLowerCase()) || isBandwidth(w))) return 'SERVICE_TYPE';
  if (/\d/.test(v) && /\p{L}/u.test(v) && !/\s/.test(v)) return 'CIRCUIT_ID';
  return 'TEXT';
}

function meaningChoices() {
  const types = (state.types.length ? state.types : FIELD_MEANINGS.map((type) => ({ type, builtin: true })))
    .filter((ty) => ty.type !== 'MANUAL');
  const isField = (ty) => FIELD_MEANINGS.includes(ty.type) || !ty.builtin;
  const order = (ty) => (FIELD_MEANINGS.includes(ty.type) ? FIELD_MEANINGS.indexOf(ty.type) : 99);
  const fields = types.filter(isField).sort((a, b) => order(a) - order(b) || a.type.localeCompare(b.type));
  const detect = types.filter((ty) => !isField(ty)).sort((a, b) => meaningLabel(a.type).localeCompare(meaningLabel(b.type), getLang()));
  return [...fields.map((ty) => ({ type: ty.type, field: true })), ...detect.map((ty) => ({ type: ty.type, field: false }))];
}

function meaningOptions(selected) {
  const choices = meaningChoices();
  const opt = (c) => `<option value="${esc(c.type)}" ${c.type === selected ? 'selected' : ''}>${esc(meaningLabel(c.type))}</option>`;
  const unknown = selected && !choices.some((c) => c.type === selected)
    ? `<option value="${esc(selected)}" selected>${esc(selected)}</option>` : '';
  return `<option value="" ${selected ? '' : 'selected'}>${esc(t('builder.unmapped'))}</option>${unknown}`
    + `<optgroup label="${esc(t('builder.fieldMeanings'))}">${choices.filter((c) => c.field).map(opt).join('')}</optgroup>`
    + `<optgroup label="${esc(t('builder.detectTypes'))}">${choices.filter((c) => !c.field).map(opt).join('')}</optgroup>`
    + `<option value="__new__">${esc(t('builder.newMeaning'))}</option>`;
}

function nameFor(type, taken) {
  return uniqueGroupName(FIELD_NAMES[type] || meaningLabel(type) || type, taken);
}

const pill = (type) => `<span class="tok tok-pill" style="--c:${typeColor(type)}">msk-${esc(slugOf(type))}-…</span>`;

/* ── Vurgulama ───────────────────────────────────────── */

/* İç içe gruplarda dıştaki kazanır; aralıklar örtüşmeden sıralanır.
   Sunucu ofsetleri satırın UTF-16 dizinlerine çevrilir. */
function orderedSpans(line, spans = []) {
  const at = utf16At(line);
  return spans.map((s) => ({ ...s, start: at(s.start), end: at(s.end) }))
    .sort((a, b) => a.start - b.start || b.end - a.end);
}

function markLine(line, spans) {
  const rows = rowIndex();
  let html = '';
  let cursor = 0;
  for (const s of orderedSpans(line, spans)) {
    if (s.start < cursor || s.end <= s.start) continue;
    const row = rows.get(s.name);
    const style = row?.type ? ` style="--c:${fieldColor(row.index)}"` : '';
    html += esc(line.slice(cursor, s.start))
      + `<mark class="fmark ${row?.type ? '' : 'is-unmapped'}"${style} title="${esc(s.name)}">${esc(line.slice(s.start, s.end))}</mark>`;
    cursor = s.end;
  }
  return html + esc(line.slice(cursor));
}

/* Alanı olmayan kuralda eşleşmenin yeri sunucu yanıtında yok; yalnızca
   önizleme için Python sözdizimi JS'ye çevrilip denenir. */
function jsMatch(regex, line) {
  try {
    const source = regex.replace(/\(\?P</g, '(?<').replace(/\(\?P=(\w+)\)/g, '\\k<$1>');
    const flags = ($('#bIgnoreCase').checked ? 'i' : '') + ($('#bMultiline').checked ? 's' : '') + 'mu';
    const m = new RegExp(source, flags).exec(line);
    return m && m[0] ? [m.index, m.index + m[0].length] : null;
  } catch {
    return null;
  }
}

function markWhole(line) {
  const [start, end] = jsMatch(currentRegex(), line) || [0, 0];
  if (end <= start) return esc(line);
  return esc(line.slice(0, start)) + `<mark class="fmark" style="--c:var(--ok)">${esc(line.slice(start, end))}</mark>` + esc(line.slice(end));
}

/** Maskelenince satırın nasıl görüneceği: mask alanı token, keep alanı açık metin. */
function maskedLine(line, spans) {
  const rows = rowIndex();
  if (!apiFields().length) {
    const [start, end] = jsMatch(currentRegex(), line) || [0, line.length];
    return esc(line.slice(0, start)) + pill(normalizeName($('#bName').value) || 'DATA') + esc(line.slice(end));
  }
  let html = '';
  let cursor = 0;
  for (const s of orderedSpans(line, spans)) {
    if (s.start < cursor || s.end <= s.start) continue;
    const row = rows.get(s.name);
    const text = line.slice(s.start, s.end);
    html += esc(line.slice(cursor, s.start));
    if (!row?.type) html += `<span class="dim">${esc(text)}</span>`;
    else html += row.action === 'keep' ? esc(text) : pill(row.type);
    cursor = s.end;
  }
  return html + esc(line.slice(cursor));
}

function checkLine(ok, html) {
  return `<div class="match ${ok ? 'ok' : 'bad'}">${icon(ok ? 'i-check' : 'i-close')}`
    + `<span class="sr-only">${esc(t(ok ? 'builder.matched' : 'builder.notMatched'))}</span><span>${html}</span></div>`;
}

const regexErrorText = (err) => `${errorText(err.code || 'err.badRegex')}${err.message ? ` — ${err.message}` : ''}`;

/** Örnek satırın işaretli hali; ayna katmanı, alan haritası ve yapı görünümü ortak kullanır. */
function markHTML(line, fields, { pending = null, fresh = -1 } = {}) {
  const segs = fields.map((f, i) => ({ ...f, i }))
    .filter((f) => !pending || f.end <= pending.start || f.start >= pending.end);
  if (pending) segs.push({ ...pending, pending: true });
  segs.sort((a, b) => a.start - b.start);
  let html = '';
  let cursor = 0;
  for (const s of segs) {
    if (s.start < cursor) continue;
    html += esc(line.slice(cursor, s.start));
    const text = esc(line.slice(s.start, s.end));
    html += s.pending
      ? `<mark class="mk is-pending" style="--c:${fieldColor(B.fields.length)}">${text}</mark>`
      : `<mark class="mk${s.i === fresh ? ' is-fresh' : ''}" data-i="${s.i}" data-name="${esc(s.name)}" style="--c:${fieldColor(s.i)};--i:${s.i}">${text}</mark>`;
    cursor = s.end;
  }
  return html + esc(line.slice(cursor));
}

/* ── Örnek: yazı alanı ve işaretleme ─────────────────── */

let tagger = null; // {mode: 'new'|'edit', start, end, index, query, active}

function renderScript({ fresh = -1 } = {}) {
  const pending = tagger?.mode === 'new' ? tagger : null;
  // Boş satırda ayna yüksekliğini sıfır genişlikli bir karakter korur.
  $('#bMirror').innerHTML = (markHTML(B.primary, B.fields, { pending, fresh }) || '') + '​';
  $('#bScript').classList.toggle('has-text', Boolean(B.primary));
}

/** Örnek düzenlenince alan ofsetleri değişen bölgenin çevresinde kaydırılır;
 *  böylece "50M"yi "100M" yapmak alanı kaybettirmez. */
function reanchor(oldText, newText) {
  let p = 0;
  while (p < oldText.length && p < newText.length && oldText[p] === newText[p]) p++;
  let s = 0;
  while (s < oldText.length - p && s < newText.length - p
    && oldText[oldText.length - 1 - s] === newText[newText.length - 1 - s]) s++;
  const oldEnd = oldText.length - s;
  const delta = newText.length - oldText.length;
  const move = (x, isEnd) => {
    if (x < p || (x === p && !isEnd)) return x;
    if (x >= oldEnd) return x + delta;
    return isEnd ? oldEnd + delta : p;
  };
  let last = 0; // bitişik alanlar kaydırılınca üst üste binmesin
  B.fields = B.fields
    .map((f) => {
      const start = Math.max(move(f.start, false), last);
      const end = move(f.end, true);
      last = Math.max(last, end);
      return { ...f, start, end };
    })
    .filter((f) => f.end > f.start && newText.slice(f.start, f.end).trim())
    .map((f) => ({ ...f, text: newText.slice(f.start, f.end) }));
}

function exampleChanged() {
  B.composed = null;
  B.composeError = '';
  B.proposal = null;
  markDirty();
  renderLegend();
  renderTip();
  refreshChrome();
}

function onExampleInput() {
  const value = $('#bExample').value.replace(/\r?\n/g, ' ');
  if (value !== $('#bExample').value) $('#bExample').value = value;
  if (B.fields.length) reanchor(B.primary, value);
  B.primary = value;
  if (tagger) closeTagger({ restore: false });
  renderScript();
  exampleChanged();
}

/* Çok satırlı yapıştırmada ilk dolu satır örnek olur; kalanlar deneme destesine kart olarak girer. */
function onExamplePaste(e) {
  const text = e.clipboardData?.getData('text/plain') || '';
  const lines = text.split(/\r?\n/).map((l) => l.replace(/\s+$/, '')).filter((l) => l.trim());
  if (lines.length < 2) return;
  e.preventDefault();
  const el = $('#bExample');
  el.setRangeText(lines[0], el.selectionStart, el.selectionEnd, 'end');
  addUserLines(lines.slice(1));
  onExampleInput();
  scanScript();
  renderTip(t('wizard.tip.extra', { n: lines.length - 1 }));
}

function scanScript() {
  const box = $('#bScript');
  if (!animate()) return;
  box.classList.remove('is-scanning');
  void box.offsetWidth;
  box.classList.add('is-scanning');
  onAnimationEnd(box, () => box.classList.remove('is-scanning'));
}

function fieldAt(pos) {
  return B.fields.findIndex((f) => pos >= f.start && pos <= f.end);
}

function trimmedSelection() {
  const el = $('#bExample');
  let start = el.selectionStart;
  let end = el.selectionEnd;
  while (start < end && /\s/.test(B.primary[start])) start++;
  while (end > start && /\s/.test(B.primary[end - 1])) end--;
  return { start, end };
}

/** Fareyle yapılan seçim etiket kutusunu hemen açar; klavyede seçim uzatılırken açmaz, ↵ bekler. */
function onScriptSelect({ open }) {
  if (tagger || document.activeElement !== $('#bExample')) return;
  const { start, end } = trimmedSelection();
  $$('#bLegend .lg').forEach((li) => li.classList.remove('is-current'));
  if (end > start) {
    if (open) openTagger({ mode: 'new', start, end });
    else renderTip(t('wizard.tip.pressEnter'));
    return;
  }
  const i = fieldAt(start);
  if (i >= 0) {
    $(`#bLegend .lg[data-i="${i}"]`)?.classList.add('is-current');
    renderTip(t('wizard.tip.inField', { name: B.fields[i].name }));
  } else {
    renderTip();
  }
}

function renderTip(text) {
  const tip = $('#bTip');
  const has = Boolean(B.primary.trim());
  tip.textContent = text ?? (!has ? '' : B.fields.length ? t('wizard.tip.marked', { n: B.fields.length }) : t('wizard.tip.select'));
  $('#bSuggest').hidden = !has || B.fields.length > 0;
}

/** Kaynak metin içindeki bir aralığın ekrandaki dikdörtgenleri (ayna katmanından). */
function rangeRects(container, start, end) {
  const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT);
  const range = document.createRange();
  let pos = 0;
  let startSet = false;
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const len = node.textContent.length;
    if (!startSet && start <= pos + len) { range.setStart(node, Math.max(0, start - pos)); startSet = true; }
    if (startSet && end <= pos + len) { range.setEnd(node, Math.max(0, end - pos)); return [...range.getClientRects()]; }
    pos += len;
  }
  return [];
}

/* ── Örnek: etiket kutusu ("Bu alan ne?") ─────────────── */

function taggerOptions() {
  const value = B.primary.slice(tagger.start, tagger.end);
  const guess = guessMeaning(value);
  const query = tagger.query.trim().toLocaleLowerCase('tr');
  const all = meaningChoices();
  const ranked = [...all.filter((c) => c.type === guess), ...all.filter((c) => c.type !== guess)];
  const hits = query
    ? ranked.filter((c) => `${meaningLabel(c.type)} ${c.type}`.toLocaleLowerCase('tr').includes(query))
    : ranked;
  return { hits, guess };
}

function renderTaggerList() {
  const { hits, guess } = taggerOptions();
  tagger.hits = hits;
  tagger.active = Math.min(tagger.active, hits.length);
  const current = tagger.mode === 'edit' ? B.fields[tagger.index]?.type : '';
  let html = '';
  let divided = false;
  hits.forEach((c, i) => {
    if (!c.field && !divided && i > 0 && !tagger.query) { html += '<hr>'; divided = true; }
    html += `<button type="button" class="topt" role="option" id="topt-${i}" data-type="${esc(c.type)}" aria-selected="${i === tagger.active}">`
      + `<span class="topt-label">${esc(meaningLabel(c.type))}</span>`
      + (c.type === guess && !tagger.query ? `<em>${esc(t('tagger.suggested'))}</em>` : '')
      + (c.type === current ? icon('i-check') : '')
      + `<code>msk-${esc(slugOf(c.type))}</code>`
      + (i < 9 && !tagger.query ? `<kbd>${i + 1}</kbd>` : '')
      + '</button>';
  });
  html += `<button type="button" class="topt is-new" role="option" id="topt-${hits.length}" data-type="__new__" aria-selected="${tagger.active === hits.length}">`
    + `${icon('i-plus')}<span class="topt-label">${esc(t('tagger.newMeaning'))}</span></button>`;
  $('#bTaggerList').innerHTML = html;
  $('#bTaggerSearch').setAttribute('aria-activedescendant', `topt-${tagger.active}`);
  $(`#topt-${tagger.active}`)?.scrollIntoView({ block: 'nearest' });
}

function renderTaggerFoot() {
  const foot = $('#bTaggerFoot');
  if (tagger.mode !== 'edit') { foot.innerHTML = `<span class="faint">${esc(t('tagger.hint'))}</span>`; return; }
  const f = B.fields[tagger.index];
  foot.innerHTML = `<label class="tagger-name"><span>${esc(t('tagger.name'))}</span>`
    + `<input type="text" id="bTaggerName" value="${esc(f.name)}" spellcheck="false" autocomplete="off"></label>`
    + `<button type="button" class="btn-mini is-danger" data-remove>${icon('i-trash')}<span>${esc(t('builder.removeField'))}</span></button>`;
}

function openTagger(target) {
  tagger = { query: '', active: 0, ...target };
  const box = $('#bTagger');
  $('#bTaggerValue').textContent = B.primary.slice(tagger.start, tagger.end);
  $('#bTaggerValue').style.setProperty('--c', fieldColor(tagger.mode === 'edit' ? tagger.index : B.fields.length));
  $('#bTaggerSearch').value = '';
  renderScript();
  renderTaggerList();
  renderTaggerFoot();
  box.hidden = false;
  placeTagger();
  box.classList.remove('is-open');
  void box.offsetWidth;
  box.classList.add('is-open');
  $('#bTaggerSearch').focus({ preventScroll: true });
}

function placeTagger() {
  const box = $('#bTagger');
  const page = $('#wizPage');
  const rects = rangeRects($('#bMirror'), tagger.start, tagger.end);
  const anchor = rects[rects.length - 1] || $('#bScript').getBoundingClientRect();
  const pr = page.getBoundingClientRect();
  const width = box.offsetWidth;
  const left = Math.min(Math.max(anchor.left - pr.left, 12), pr.width - width - 12);
  box.style.left = `${left}px`;
  box.style.top = `${anchor.bottom - pr.top + page.scrollTop + 10}px`;
}

function closeTagger({ restore = true } = {}) {
  if (!tagger) return;
  const { end } = tagger;
  tagger = null;
  $('#bTagger').hidden = true;
  renderScript();
  if (restore) {
    const el = $('#bExample');
    el.focus({ preventScroll: true });
    el.setSelectionRange(end, end);
  }
}

function pickMeaning(type) {
  if (!tagger) return;
  const target = { ...tagger };
  if (type === '__new__') {
    closeTagger({ restore: false });
    openTypeForm($('#bTypeForm'), {}, (created) => applyMeaning(target, created));
    $('#bTypeForm').scrollIntoView({ block: 'nearest', behavior: animate() ? 'smooth' : 'auto' });
    return;
  }
  closeTagger();
  applyMeaning(target, type);
}

function applyMeaning(target, type) {
  if (target.mode === 'edit') {
    const f = B.fields[target.index];
    if (!f) return;
    f.type = type;
    if (f.autoName) f.name = nameFor(type, otherNames(target.index));
    if (f.autoAction) f.action = KEEP_BY_DEFAULT.has(type) ? 'keep' : 'mask';
    renderScript({ fresh: target.index });
    exampleChanged();
    return;
  }
  createField({ start: target.start, end: target.end }, type);
}

const otherNames = (i) => new Set(B.fields.filter((_, j) => j !== i).map((f) => f.name));

function createField(sel, type) {
  // Seçimle çakışan alanlar seçimin yerini alır: bir alanı bölmenin yolu budur.
  B.fields = B.fields.filter((f) => f.end <= sel.start || f.start >= sel.end);
  const field = {
    name: nameFor(type, new Set(B.fields.map((f) => f.name))),
    ...sel,
    text: B.primary.slice(sel.start, sel.end),
    type,
    action: KEEP_BY_DEFAULT.has(type) ? 'keep' : 'mask',
    shape: 'auto',
    autoName: true,
    autoAction: true,
  };
  B.fields.push(field);
  B.fields.sort((a, b) => a.start - b.start);
  renderScript({ fresh: B.fields.indexOf(field) });
  exampleChanged();
}

function removeField(i) {
  B.fields.splice(i, 1);
  renderScript();
  exampleChanged();
}

function renameField(i, value) {
  const f = B.fields[i];
  if (!f) return;
  const from = f.name;
  const layout = fieldLayout();
  f.name = uniqueGroupName(value, otherNames(i));
  f.autoName = false;
  // Kartların doğruları aşağıda yeni ada taşınır; bekleyen başka düzen değişikliği yoksa deste düzeni de taşınır.
  if (B.deckLayout === layout) B.deckLayout = fieldLayout();
  // Kartların bildiği alan değerleri ve ayrımlar yeni adla eşleşmeye devam etsin (deste ad değişince yenilenmez).
  const swap = (n) => (n === from ? f.name : n);
  const swapSpans = (spans) => spans && spans.map((s) => ({ ...s, name: swap(s.name) }));
  B.deck.forEach((c) => {
    if (c.names) c.names = c.names.map(swap);
    if (c.truth) c.truth = Object.fromEntries(Object.entries(c.truth).map(([k, v]) => [swap(k), v]));
    Object.assign(c, { seen: swapSpans(c.seen), wrong: swapSpans(c.wrong), wrongs: c.wrongs?.map(swapSpans) });
  });
  B.composed = null; // regex'in grup adı da değişir: deneme ve kayıt yeni adla yeniden kurar
  markDirty();
}

function renderLegend() {
  const box = $('#bLegend');
  box.innerHTML = B.fields.map((f, i) => `
    <li class="lg" data-i="${i}" style="--c:${fieldColor(i)};--i:${i}">
      <button type="button" class="lg-main" data-edit title="${esc(t('wizard.legendEdit'))}">
        <i class="swatch" aria-hidden="true"></i><code>${esc(f.name)}</code>
        <span class="lg-meaning">${esc(meaningLabel(f.type))}</span>
        <span class="lg-value">${esc(f.text)}</span>
      </button>
      <button type="button" class="icon-btn" data-remove aria-label="${esc(t('builder.removeField'))}: ${esc(f.name)}">${icon('i-close')}</button>
    </li>`).join('');
}

/** Sunucu örneği alanlara böler (ayraç ve tür tahmini); işaretler sırayla boyanır. */
async function suggestFields() {
  const line = B.primary;
  if (!line.trim()) return;
  try {
    const { parts } = await post('/api/rules/segment', { example: line });
    if (line !== B.primary) return;
    const at = utf16At(line);
    const taken = new Set();
    B.fields = parts.map((p) => {
      const start = at(p.start);
      const end = at(p.end);
      const text = line.slice(start, end);
      // Sunucunun tahmini arayüzünkinden ayrışırsa yer adı hizmet türü sayılıp açık bırakılmasın.
      const demote = p.type === 'SERVICE_TYPE' && guessMeaning(text) !== 'SERVICE_TYPE';
      const type = demote ? 'TEXT' : p.type || 'TEXT';
      const name = nameFor(type, taken);
      taken.add(name);
      return { name, start, end, text, type, action: demote ? 'mask' : p.action || 'mask', shape: 'auto', autoName: true, autoAction: true };
    });
    renderScript();
    paint($('#bMirror'));
    exampleChanged();
  } catch (err) {
    toast(err.message, 'bad');
  }
}

function paint(el) {
  if (!animate()) return;
  el.classList.remove('is-painting');
  void el.offsetWidth;
  el.classList.add('is-painting');
  setTimeout(() => el.classList.remove('is-painting'), Math.min(B.fields.length, 8) * 70 + 360);
}

/* ── Alan haritası ───────────────────────────────────── */

/** Haritanın kaynağı: örnekten kurulan kuralda örnek satır; regex biçiminde regex'in
 *  okuyabildiği ilk satır (örnek, kartlar ya da üretilen örnek). */
function mapSpecimen() {
  if (isRecord()) return { line: B.primary, fields: B.fields };
  const pools = [B.regexTest?.results || [], B.deck.map((c) => (c.verdict ? { line: c.line, ...c.verdict } : null)).filter(Boolean)];
  for (const results of pools) {
    const hit = results.find((r) => r.matched && r.spans?.length);
    if (hit) return specimenFrom(hit.line, hit.spans);
  }
  if (B.sample?.matched) return specimenFrom(B.sample.sample, B.sample.groups);
  return { line: '', fields: [] };
}

function specimenFrom(line, spans) {
  const at = utf16At(line);
  const fields = B.groups.map((name) => {
    const s = spans.find((x) => x.name === name);
    return s ? { ...B.meta[name], name, start: at(s.start), end: at(s.end), text: line.slice(at(s.start), at(s.end)) } : null;
  }).filter(Boolean).sort((a, b) => a.start - b.start);
  return { line, fields };
}

function jointGlyph(gap) {
  const core = gap.replace(/[^\S\t]+/g, ' ').trim();
  if (gap === '') return '∅';
  if (!core) return gap.includes('\t') ? '⇥' : '␣';
  return core.replace(/\t/g, '⇥');
}

function blockHTML(f, i, value) {
  const editable = isRecord();
  const keep = f.action === 'keep';
  return `
    <article class="fblock ${f.type ? '' : 'is-unmapped'}" data-i="${i}" data-name="${esc(f.name)}" style="--c:${fieldColor(i)};--i:${i}">
      <header class="fblock-head">
        <i class="swatch" aria-hidden="true"></i>
        ${editable
          ? `<input class="fname" value="${esc(f.name)}" spellcheck="false" autocomplete="off" aria-label="${esc(t('builder.groupName'))}">`
          : `<code class="fname">${esc(f.name)}</code>`}
      </header>
      <div class="fblock-value" title="${esc(value)}">${esc(value || '—')}</div>
      <select class="fmeaning" aria-label="${esc(t('builder.meaningFor', { name: f.name }))}">${meaningOptions(f.type)}</select>
      <div class="seg seg-act" role="group" aria-label="${esc(t('builder.actionFor', { name: f.name }))}">
        <button type="button" data-action="mask" aria-pressed="${!keep}" title="${esc(t('builder.actionMask'))}">${icon('i-mask')}<span>${esc(t('builder.actionMask'))}</span></button>
        <button type="button" data-action="keep" aria-pressed="${keep}" title="${esc(t('builder.actionKeep'))}">${icon('i-eye')}<span>${esc(t('builder.actionKeep'))}</span></button>
      </div>
      <div class="fblock-token">${tokenPreview(f, value)}</div>
    </article>`;
}

function tokenPreview(f, value) {
  if (!f.type) return `<span class="faint">${esc(t('wizard.map.unmapped'))}</span>`;
  return f.action === 'keep' ? `<span class="fblock-plain">${icon('i-eye')}${esc(value)}</span>` : pill(f.type);
}

function renderMap() {
  const spec = mapSpecimen();
  const rows = fieldRows();
  const source = $('#bMapSource');
  const board = $('#bMapBoard');
  source.innerHTML = spec.line
    ? markHTML(spec.line, spec.fields.map((f) => ({ ...f, i: rows.findIndex((r) => r.name === f.name) })))
    : `<span class="faint">${esc(t('wizard.map.noSpecimen'))}</span>`;
  // markHTML alan dizinini kendi sırasından verir; renk satırdaki dizinle eşleşsin.
  $$('.mk', source).forEach((m) => {
    const i = rows.findIndex((r) => r.name === m.dataset.name);
    m.dataset.i = i;
    m.style.setProperty('--c', fieldColor(i));
  });
  const ordered = rows.map((f, i) => ({ f, i, at: spec.fields.find((s) => s.name === f.name) }))
    .sort((a, b) => (a.at?.start ?? 1e9) - (b.at?.start ?? 1e9));
  let html = '';
  ordered.forEach(({ f, i, at }, k) => {
    if (k > 0 && at && ordered[k - 1].at) {
      const gap = spec.line.slice(ordered[k - 1].at.end, at.start);
      html += `<span class="joint" style="--i:${k}" title="${esc(JSON.stringify(gap))}"><code>${esc(jointGlyph(gap))}</code></span>`;
    }
    html += blockHTML(f, i, at?.text ?? '');
  });
  board.innerHTML = html || `<p class="faint">${esc(t('builder.noGroups'))}</p>`;
  const sig = JSON.stringify([spec.line, rows.map((f) => f.name)]);
  const explode = sig !== B.explodedSig && animate();
  B.explodedSig = sig;
  requestAnimationFrame(() => {
    drawWires();
    if (explode) explodeMap();
  });
}

/* Haritanın tek büyük anı: işaretler satırdan kopup alan bloklarına dönüşür,
   bloklar masaya düşer gibi yerine oturur, aralarındaki ayraçlar sonra belirir. */
function explodeMap() {
  const map = $('#bMap');
  map.classList.remove('is-exploding');
  void map.offsetWidth;
  map.classList.add('is-exploding');
  setTimeout(() => map.classList.remove('is-exploding'), 1200);
  $$('#bMapBoard .fblock').forEach((el, k) => {
    const mark = $(`#bMapSource .mk[data-i="${el.dataset.i}"]`);
    if (!mark) return;
    const b = el.getBoundingClientRect();
    const m = mark.getBoundingClientRect();
    const dx = m.left + m.width / 2 - (b.left + b.width / 2);
    const dy = m.top + m.height / 2 - (b.top + b.height / 2);
    const s = Math.max(0.18, Math.min(1, m.width / b.width));
    el.animate([
      { transform: `translate(${dx}px, ${dy}px) scale(${s}) rotateX(-58deg)`, opacity: 0 },
      { opacity: 1, offset: 0.3 },
      { transform: 'none', opacity: 1 },
    ], { duration: 560, delay: Math.min(k, 6) * 60, easing: 'cubic-bezier(.2,.8,.2,1)', fill: 'backwards' });
  });
  $$('#bMapWires path').forEach((p, k) => {
    const len = p.getTotalLength();
    p.style.strokeDasharray = `${len}`;
    p.animate([{ strokeDashoffset: len }, { strokeDashoffset: 0 }],
      { duration: 460, delay: 120 + Math.min(k, 6) * 60, easing: 'cubic-bezier(.22,.61,.36,1)', fill: 'backwards' });
  });
}

/** Her işaretten kendi bloğuna inen ince bağ; renk alanın rengidir. Konumlar ofsetlerden
 *  okunur: patlama animasyonu sürerken bile bağlar blokların varacağı yere çizilir. */
function drawWires() {
  const map = $('#bMap');
  const svg = $('#bMapWires');
  const source = $('#bMapSource');
  const board = $('#bMapBoard');
  if (!map || map.offsetParent === null) return;
  const width = map.offsetWidth;
  const height = map.offsetHeight;
  svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
  svg.setAttribute('width', width);
  svg.setAttribute('height', height);
  svg.innerHTML = $$('.fblock', board).map((el) => {
    const mark = $(`.mk[data-i="${el.dataset.i}"]`, source);
    if (!mark) return '';
    const x1 = source.offsetLeft + mark.offsetLeft + mark.offsetWidth / 2;
    const y1 = source.offsetTop + mark.offsetTop + mark.offsetHeight + 3;
    const x2 = board.offsetLeft + el.offsetLeft + el.offsetWidth / 2;
    const y2 = board.offsetTop + el.offsetTop - 1;
    const bend = Math.max(18, (y2 - y1) * 0.55);
    return `<path data-i="${el.dataset.i}" d="M${x1},${y1} C${x1},${y1 + bend} ${x2},${y2 - bend} ${x2},${y2}" style="--c:${fieldColor(Number(el.dataset.i))}"/>`;
  }).join('');
}

const wiresLater = (() => {
  let raf = 0;
  return () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(() => { if (B.step === 'map') drawWires(); }); };
})();

function linkHot(i, on) {
  $$(`#bMap [data-i="${i}"]`).forEach((el) => el.classList.toggle('is-hot', on));
  $('#bMap').classList.toggle('has-hot', on);
}

function setRowMeta(i, patch) {
  if (isRecord()) {
    Object.assign(B.fields[i], patch);
    if ('type' in patch) {
      B.fields[i].autoName = false;
      B.composed = null; // alanın deseni anlamından kurulur
    }
    if ('action' in patch) B.fields[i].autoAction = false;
    return;
  }
  const name = B.groups[i];
  B.meta[name] = { type: '', action: 'mask', ...B.meta[name], ...patch };
}

function refreshBlock(i) {
  const el = $(`#bMapBoard .fblock[data-i="${i}"]`);
  const f = fieldRows()[i];
  if (!el || !f) return;
  el.classList.toggle('is-unmapped', !f.type);
  const token = $('.fblock-token', el);
  token.innerHTML = tokenPreview(f, $('.fblock-value', el).textContent);
  token.classList.remove('is-flip');
  void token.offsetWidth;
  token.classList.add('is-flip');
}

function openMeaningForm(i, select) {
  const row = fieldRows()[i];
  select.value = row.type;
  const guess = row.name.toUpperCase().replace(/[^A-Z0-9_]+/g, '_');
  const prefill = /^[A-Z]/.test(guess) && !typeInfo(guess) ? { type: guess } : {};
  openTypeForm($('#bMapTypeForm'), prefill, (type) => {
    setRowMeta(i, { type });
    renderMap();
    $(`#bMapBoard .fblock[data-i="${i}"] .fmeaning`)?.focus();
    markDirty();
  });
  $('#bMapTypeForm').scrollIntoView({ block: 'nearest', behavior: animate() ? 'smooth' : 'auto' });
}

/* ── Yapı ────────────────────────────────────────────── */

function gapsOf() {
  const parts = splitParts(B.primary, B.fields);
  return parts.gaps;
}

const coversLine = () => B.fields.length === 1
  && !B.primary.slice(0, B.fields[0].start).trim() && !B.primary.slice(B.fields[0].end).trim();

function suggestStructure() {
  if (coversLine()) return 'single';
  const inner = gapsOf().slice(1, -1);
  if (B.fields.length >= 2 && inner.every((g) => !g.trim()) && inner.some((g) => g === '' || / {2,}/.test(g))) return 'fixed';
  return 'delimited';
}

/** Veri sabit sütunlu görünüyor mu: yapı önerisi öyle diyorsa ya da ayraçsız satırda sütun dolgusu varsa.
 *  Ayraçlı veride sabit genişlik ne önerilir ne de deneme destesini belirler. */
function fixedPlausible() {
  if (suggestStructure() === 'fixed') return true;
  const { values, pads } = fixedParts(B.primary, B.fields);
  // Dolgu ayırıcı tek boşluğu da kapsar; sütun dolgusu ondan fazlasıdır.
  return !delimitersOf(gapsOf()).length && pads.some((p, i) => p > values[i].length + 1);
}

const deckStructure = () => (B.structure === 'fixed' && !fixedPlausible() ? 'delimited' : B.structure);

function structureAllowed(structure) {
  if (structure === 'single') return coversLine();
  return true;
}

function renderStructure({ intro = false } = {}) {
  const gaps = gapsOf();
  const marks = delimitersOf(gaps);
  const literal = gaps.slice(1, -1).find((g) => /[\p{L}\p{N}]/u.test(g)) || gaps.find((g) => /[\p{L}\p{N}]/u.test(g));
  const chip = (s) => `<code class="jt">${esc(s === '\t' ? '⇥' : s)}</code>`;
  $('#bStructDelimited').innerHTML = marks.length
    ? `${esc(t('wizard.struct.found'))} ${marks.map(chip).join(' ')}`
    : literal ? `${esc(t('wizard.struct.literal'))} ${chip(literal.trim())}` : esc(t('wizard.struct.spaces'));
  $('#bStructSingle').textContent = t(coversLine() ? 'wizard.struct.singleHint' : 'wizard.struct.singleOff');
  $$('#bStructs .struct').forEach((card) => {
    const s = card.dataset.structure;
    const on = s === B.structure;
    card.setAttribute('aria-checked', String(on));
    card.tabIndex = on ? 0 : -1;
    card.disabled = !structureAllowed(s);
  });
  $('#bLooseWrap').hidden = B.structure !== 'delimited';
  $('#bLoose').checked = !B.anchor;
  renderAnatomy({ intro });
  renderBuildStatus();
}

/* Yapının satırdaki karşılığı: ayraçlar kutulanır, sabit genişlikte karakter cetveli ve
   sütun bantları çizilir, tek değerde değer metnin ortasında durur. */
function renderAnatomy({ intro = false } = {}) {
  const box = $('#bAnatomy');
  const line = B.primary;
  const fields = B.fields;
  let html = '';
  if (B.structure === 'single') {
    const f = fields[0];
    html = `<div class="anat-line"><span class="anat-ghost">…</span> <mark class="mk" style="--c:${fieldColor(0)}" data-name="${esc(f?.name || '')}">${esc(f?.text || line.trim())}</mark> <span class="anat-ghost">…</span></div>`;
  } else {
    let cursor = 0;
    let body = '';
    const joint = (text) => esc(text).replace(/([^\s\p{L}\p{N}&;#]|&amp;|&lt;|&gt;|&quot;|&#39;)/gu, '<b class="jt">$1</b>').replace(/\t/g, '<b class="jt">⇥</b>');
    fields.forEach((f, i) => {
      const gap = line.slice(cursor, f.start);
      body += B.structure === 'delimited' ? joint(gap) : esc(gap);
      body += `<mark class="mk" data-i="${i}" data-name="${esc(f.name)}" style="--c:${fieldColor(i)};--i:${i}">${esc(line.slice(f.start, f.end))}</mark>`;
      cursor = f.end;
    });
    body += B.structure === 'delimited' ? joint(line.slice(cursor)) : esc(line.slice(cursor));
    html = `<div class="anat-line">${body}</div>`;
    if (B.structure === 'fixed') {
      const parts = fixedParts(line, fields);
      const bands = fields.map((f, i) => {
        const width = parts.pads[i] || line.length - f.start;
        return `<span class="band" style="--c:${fieldColor(i)};--x:${f.start};--w:${width};--i:${i}"><b>${f.start}</b><em>${width}</em></span>`;
      }).join('');
      const ticks = Array.from({ length: Math.floor(line.length / 10) + 1 }, (_, k) => `<span class="tick" style="--x:${k * 10}"><i>${k * 10}</i></span>`).join('');
      html += `<div class="ruler" style="--n:${line.length}">${ticks}</div><div class="bands" style="--n:${line.length}">${bands}</div>`;
    }
  }
  box.className = `anatomy is-${B.structure}`;
  box.innerHTML = html;
  if (intro && animate()) {
    void box.offsetWidth;
    box.classList.add('is-intro');
  }
}

function renderBuildStatus() {
  const box = $('#bBuildStatus');
  const footnote = $('#bComposed');
  if (!isRecord()) { box.innerHTML = ''; footnote.hidden = true; return; }
  footnote.hidden = !B.composed?.regex;
  $('#bComposedRegex').textContent = B.composed?.regex || '';
  if (B.composeError) box.innerHTML = `<span class="is-bad">${icon('i-alert')}${esc(B.composeError)}</span>`;
  else if (B.composed) box.innerHTML = `<span class="is-ok">${icon('i-check')}${esc(t('wizard.struct.reads'))}</span>${noticesHTML(B.composed.warnings)}`;
  else box.innerHTML = '';
}

/* Sunucunun uyarıları ("warn.broadRule" gibi kodlar) akışı kesmez; ilgili adımda sessiz bir not olur. */
const warnText = (code) => {
  const [key, ...rest] = String(code).split(': ');
  return rest.length ? `${t(key)}: ${rest.join(': ')}` : t(key);
};
const noticesHTML = (codes) => (codes || []).map((code) => `<span class="notice">${icon('i-alert')}<span>${esc(warnText(code))}</span></span>`).join('');
const currentWarnings = () => (isRecord() ? B.composed?.warnings : B.regexTest?.warnings) || [];

/* ── Regex'i kurma (yapı + ayarlar) ──────────────────── */

const currentConfig = () => ({
  structure: B.structure,
  anchor: B.anchor,
  ignorecase: $('#bIgnoreCase').checked,
  shapes: B.fields.map((f) => f.shape || 'auto'),
  learn: B.learn,
});

/** Tek değerde "doğru" denen kartların değerleri de çıkarıma örnek olur. */
const learnedValues = () => B.deck.filter((c) => c.expect === true && !c.boundary && c.values?.length === 1).map((c) => c.values[0]);

async function buildWith(config, lines = []) {
  const fields = B.fields;
  if (config.structure === 'single') {
    const f = fields[0];
    const examples = [f.text.trim(), ...(config.learn ? learnedValues() : [])];
    const { regex, warnings } = await post('/api/rules/infer', { examples: [...new Set(examples)] });
    return { regex: `(?P<${f.name}>${regex})`, groups: [f.name], warnings };
  }
  const cp = (i) => codePointAt(B.primary, i);
  return post('/api/rules/compose', {
    example: B.primary,
    fields: fields.map((f, i) => ({ start: cp(f.start), end: cp(f.end), name: f.name, type: f.type || 'TEXT', action: f.action, shape: config.shapes[i] || 'auto' })),
    examples: lines,
    anchor_line: config.anchor,
    fixed_width: config.structure === 'fixed',
  });
}

let buildSeq = 0;

async function build() {
  if (!isRecord()) return;
  const seq = ++buildSeq;
  if (!B.fields.length || !B.primary.trim()) {
    B.composed = null;
    B.composeError = '';
    renderBuildStatus();
    return;
  }
  const names = B.fields.map((f) => f.name);
  try {
    const res = await buildWith(currentConfig());
    if (seq !== buildSeq) return;
    B.composed = res;
    B.composeError = '';
    // Regex'teki adlar sunucunun düzelttiği adlardır; deneme ve kayıt da onları kullansın.
    if (B.fields.length === names.length) {
      B.fields.forEach((f, i) => { if (res.groups?.[i] && f.name === names[i]) f.name = res.groups[i]; });
    }
  } catch (err) {
    if (seq !== buildSeq) return;
    B.composed = null;
    B.composeError = err.message;
  }
  renderBuildStatus();
  refreshChrome();
}

async function evaluate(regex, lines, ignorecase = $('#bIgnoreCase').checked) {
  // Satır olmasa da sunucuya sorulur: regex'in grupları ve hatası yine gerekir.
  if (!regex.trim()) return { error: null, groups: [], results: lines.map((line) => ({ line, matched: false, spans: [] })) };
  return post('/api/rules/test', {
    regex, fields: apiFields(), lines, ignorecase, multiline: $('#bMultiline').checked,
  });
}

/* ── Regex biçimi ────────────────────────────────────── */

function regexProbeLines() {
  return [...new Set([B.primary, ...B.deck.map((c) => c.line)].filter((l) => l.trim()))].slice(0, 12);
}

let regexSeq = 0;

async function runRegex() {
  const regex = $('#bRegex').value;
  const seq = ++regexSeq;
  if (!regex.trim()) {
    B.regexTest = null;
    B.regexError = null;
    if (B.groups.length) B.groups = [];
    renderRegexStep();
    refreshChrome();
    return;
  }
  try {
    const res = await evaluate(regex, regexProbeLines());
    if (seq !== regexSeq) return;
    B.regexTest = res;
    B.regexError = res.error || null;
    // Hatalı regex yazılırken mevcut alanlar kaybolmasın.
    if (!res.error) {
      const changedGroups = (res.groups || []).join('\0') !== B.groups.join('\0');
      B.groups = res.groups || [];
      if (changedGroups) renderGroups({ enter: true });
    }
  } catch (err) {
    if (seq !== regexSeq) return;
    B.regexTest = null;
    B.regexError = { code: 'err.badRegex', message: err.message };
  }
  renderRegexStep();
  refreshChrome();
}

const scheduleRegex = debounce(runRegex, 250);

function renderRegexStep() {
  renderRegexError();
  renderGroups();
  const results = B.regexError ? [] : (B.regexTest?.results || []);
  $('#bRegexChecks').innerHTML = (B.regexError ? '' : noticesHTML(B.regexTest?.warnings)) + results.slice(0, 6).map((r) => checkLine(r.matched, apiFields().length ? markLine(r.line, r.spans) : markWhole(r.line))).join('');
}

function renderRegexError() {
  const box = $('#bRegexError');
  const err = B.regexError;
  box.hidden = B.mode !== 'regex' || !err;
  if (box.hidden) return;
  const regex = $('#bRegex').value;
  let caret = '';
  if (Number.isInteger(err.pos)) {
    const pos = utf16At(regex)(err.pos);
    const lineStart = regex.lastIndexOf('\n', pos - 1) + 1;
    const lineEnd = regex.indexOf('\n', pos);
    const line = regex.slice(lineStart, lineEnd < 0 ? undefined : lineEnd);
    // Sekmeler korunur ki imleç işareti aynı sütuna düşsün.
    const pad = regex.slice(lineStart, pos).replace(/[^\t]/g, ' ');
    caret = `<pre class="caret" aria-hidden="true">${esc(line)}\n${pad}<b>^</b></pre>`;
  }
  box.innerHTML = `<div class="match bad">${icon('i-alert')}<span>${esc(regexErrorText(err))}</span></div>${caret}`;
}

function renderGroups({ enter = false } = {}) {
  const box = $('#bGroups');
  box.classList.toggle('is-entering', enter && animate());
  box.innerHTML = B.mode === 'regex' && !B.regexError
    ? B.groups.map((name, i) => `<span class="tag" style="--c:${fieldColor(i)};--i:${i}"><i class="dot"></i>${esc(name)}</span>`).join('')
      || (($('#bRegex').value.trim()) ? `<span class="faint">${esc(t('builder.noGroups'))}</span>` : '')
    : '';
  if (enter) setTimeout(() => box.classList.remove('is-entering'), 600);
}

async function generateSample() {
  const regex = $('#bRegex').value;
  if (!regex.trim()) { toast(t('err.needRegex'), 'bad'); return; }
  try {
    const res = await post('/api/rules/sample', {
      regex, ignorecase: $('#bIgnoreCase').checked, multiline: $('#bMultiline').checked,
    });
    if (res.error) {
      B.regexError = res.error;
      renderRegexError();
      return;
    }
    B.sample = res;
    renderSample();
  } catch (err) {
    toast(err.message, 'bad');
  }
}

function renderSample() {
  const box = $('#bSampleOut');
  const s = B.sample;
  box.hidden = B.mode !== 'regex' || !s;
  if (box.hidden) return;
  box.innerHTML = `<span class="tlabel">${esc(t('builder.sampleLabel'))}</span><code>${markLine(s.sample || '', s.groups)}</code>`
    + (s.matched ? '' : `<span class="bad-text">${esc(t('builder.sampleNoMatch'))}</span>`);
}

/** Örnekten kurulan alanların anlamları grup adıyla korunarak regex biçimine taşınır. */
function adoptFields() {
  for (const f of B.fields) B.meta[f.name] = { type: f.type, action: f.action };
  B.groups = B.fields.map((f) => f.name);
}

function toRegexMode(regex) {
  $('#bRegex').value = regex;
  adoptFields();
  B.mode = 'regex';
  B.regexError = null;
  B.visited = new Set(['example', 'regex']);
  markDirty();
  go('regex');
}

/* ── Deneme destesi ──────────────────────────────────── */

const unanswered = () => B.deck.filter((c) => c.expect === null);

function newCard(fields) {
  return { id: `c${++cardSeq}`, verdict: null, expect: null, boundary: false, wrong: null, ...fields };
}

function addUserLines(lines, { front = false } = {}) {
  const known = new Set(B.deck.map((c) => c.line));
  const cards = lines.filter((l) => l.trim() && !known.has(l)).map((line) => newCard({ origin: 'user', probe: 'user', line }));
  B.deck = front ? [...cards, ...B.deck] : [...B.deck, ...cards];
  return cards;
}

function deckSignature() {
  if (!isRecord()) return 'regex';
  return JSON.stringify([B.primary, B.fields.map((f) => [f.start, f.end, f.type]), deckStructure()]);
}

/** Onaylanan alan değerlerinin (truth) dayandığı düzen: anlam, eylem ya da yapı bunu değiştirmez. */
const fieldLayout = () => JSON.stringify([B.primary, B.fields.map((f) => [f.start, f.end, f.name])]);

/** Deste örnekten üretilir; örnek, alanlar ya da yapı değişince üretilen kartlar yenilenir,
 *  kullanıcının kendi satırları ve verdiği yanıtlar (satıra dair beklenti) korunur. Onaylanan
 *  alan değerleri yalnızca alan düzeni değişince düşer; ayrımı değişen satır yeniden sorulur. */
async function ensureDeck() {
  const sig = deckSignature();
  const hasGen = B.deck.some((c) => c.origin === 'gen');
  if (sig === B.deckSig && hasGen) return;
  // Regex'e geçince (ör. yapay zekâdan gelen) yanıtlanmış kartlar yeniden sorulmadan yeni regex'le tartılır.
  if (sig === 'regex' && hasGen) { B.deckSig = sig; return; }
  if (sig !== B.deckSig && sig !== 'regex') {
    B.deck = B.deck.filter((c) => c.origin !== 'gen');
    if (B.deckSig === 'regex' || fieldLayout() !== B.deckLayout) B.deck.forEach((c) => { c.truth = undefined; });
    B.deckLayout = fieldLayout();
  }
  B.deckSig = sig;
  B.history = [];
  B.proposal = null;
  const spec = await deckSpec();
  if (spec) B.deck.push(...generate(spec, B.seed));
}

async function deckSpec() {
  const sentence = [t('deck.sentenceBefore'), t('deck.sentenceAfter')];
  if (isRecord()) {
    if (!B.fields.length) return null;
    // Ayraçlı görünen veride kural sabit genişlikli olsa da kartlar değişken uzunluğu sınar;
    // örneğin genişliğine doldurulmuş kartlar sabit düzeni kendiliğinden doğrulardı.
    return { line: B.primary, fields: B.fields, structure: deckStructure(), sentence };
  }
  let spec = mapSpecimen();
  if (!spec.line && $('#bRegex').value.trim()) {
    await generateSample();
    spec = mapSpecimen();
  }
  if (!spec.line || !spec.fields.length) return null;
  return { line: spec.line, fields: spec.fields.map((f) => ({ ...f, type: f.type || 'TEXT' })), structure: 'delimited', sentence };
}

function generate(spec, seed) {
  return buildDeck({ ...spec, seed }).map((c) => newCard({ origin: 'gen', ...c }));
}

let deckSeq = 0;

async function evaluateDeck() {
  const seq = ++deckSeq;
  const regex = currentRegex();
  const lines = B.deck.map((c) => c.line);
  try {
    const res = await evaluate(regex, lines);
    if (seq !== deckSeq) return;
    B.deck.forEach((c, i) => {
      const r = res.results?.[i];
      const verdict = { matched: Boolean(r?.matched), spans: r?.spans || [] };
      // Değeri bilinmeyen "yakalanmalı" satırın ayrımı kullanıcının gördüğünden farklıysa onay
      // sayılmaz, yeniden sorulur ("alanlar yanlış" denmiş satır da böyle). Kayıtlı örnek de ilk
      // açılışta bir kez sorulur: ayrımı hiç gösterilmedi.
      if (c.expect === true && verdict.matched && !truthOf(c) && !sameSpans(verdict.spans, c.seen)) Object.assign(c, { expect: null, boundary: false, wrong: null });
      c.verdict = verdict;
    });
  } catch (err) {
    if (seq !== deckSeq) return;
    toast(err.message, 'bad');
  }
}

const fieldNames = () => fieldRows().map((f) => f.name);

/** null: yanıt yok · true: kural kullanıcıyla aynı düşünüyor (alan ayrımı dahil) · false: düşünmüyor */
const agreement = (c) => cardAgrees(c, c.verdict, fieldNames());

/** Yakalanmalı satır yakalanıyor ama alanlar yanlış ayrılıyor. */
const splitWrong = (c) => c.expect === true && Boolean(c.verdict?.matched) && agreement(c) === false;

async function enterTest() {
  $('#bStack').innerHTML = `<div class="card is-skeleton"><span></span><span></span></div>`;
  if (isRecord() && !B.composed) await build();
  await ensureDeck();
  await evaluateDeck();
  renderDeck({ intro: true });
}

function renderDeck({ intro = false } = {}) {
  const done = B.deck.length > 0 && !unanswered().length;
  $('#bDeck').hidden = done;
  $('#bAccord').hidden = !done;
  renderPips();
  $('#bUndo').disabled = !B.history.length;
  if (done) renderAccord();
  else renderStack({ intro });
  refreshChrome();
}

function renderPips() {
  const current = unanswered()[0];
  $('#bPips').innerHTML = B.deck.map((c) => {
    const a = agreement(c);
    const cls = a === true ? 'is-ok' : a === false ? 'is-bad' : c === current ? 'is-current' : '';
    return `<i class="${cls}"></i>`;
  }).join('') + `<span>${B.deck.length - unanswered().length} / ${B.deck.length}</span>`;
}

function cardInner(c) {
  const v = c.verdict || { matched: false, spans: [] };
  const hasFields = apiFields().length > 0;
  const line = v.matched ? (hasFields ? markLine(c.line, v.spans) : markWhole(c.line)) : esc(c.line);
  const focus = c.focus !== undefined ? c.names?.[c.focus] : '';
  // Daha önce yanıtlanıp yeniden sorulan kart: kullanıcı yeni ayrımı görsün.
  const reasked = c.seen !== undefined;
  return `
    <div class="card-head">
      <span class="card-verdict ${v.matched ? 'is-hit' : ''}"><i aria-hidden="true"></i>${esc(t(v.matched ? 'deck.hit' : 'deck.miss'))}</span>
      <span class="card-probe ${reasked ? 'is-reask' : ''}">${esc(reasked ? t('deck.reask') : t(`probe.${c.probe}`, { name: focus || '' }))}</span>
    </div>
    <p class="card-line">${line.replace(/\t/g, '<span class="tabmark">⇥</span>')}</p>
    ${v.matched ? `<p class="card-masked"><span class="tlabel">${esc(t('builder.maskedView'))}</span>${maskedLine(c.line, v.spans)}</p>` : `<p class="card-masked is-plain">${esc(t('deck.untouched'))}</p>`}
    <div class="card-ask" hidden>
      <span>${esc(t('deck.whatWrong'))}</span>
      <button type="button" class="btn btn-sm" data-ask="miss"><kbd>1</kbd>${esc(t('deck.shouldMiss'))}</button>
      <button type="button" class="btn btn-sm" data-ask="split"><kbd>2</kbd>${esc(t('deck.wrongSplit'))}</button>
    </div>
    <span class="card-stamp is-yes" aria-hidden="true">${esc(t('deck.yes'))}</span>
    <span class="card-stamp is-no" aria-hidden="true">${esc(t('deck.no'))}</span>`;
}

/* Yığın anahtarlı çizilir: kalan kartlar yerinde kalır, yalnızca derinlikleri değişir;
   böylece üstteki kart gidince alttakiler yumuşakça bir sıra öne çıkar. */
function renderStack({ intro = false } = {}) {
  const stack = $('#bStack');
  const visible = unanswered().slice(0, DECK_VISIBLE);
  const live = new Map($$('.card', stack).filter((el) => !el.classList.contains('is-leaving')).map((el) => [el.dataset.id, el]));
  live.forEach((el, id) => { if (!visible.some((c) => c.id === id)) el.remove(); });
  $$('.card.is-skeleton', stack).forEach((el) => el.remove());
  visible.forEach((c, depth) => {
    let el = live.get(c.id);
    const html = cardInner(c);
    if (!el) {
      el = document.createElement('article');
      el.className = 'card';
      el.dataset.id = c.id;
      el.innerHTML = html;
      el.dataset.html = html;
      if (intro && animate()) el.style.animationDelay = `${depth * 70}ms`;
      el.classList.toggle('is-entering', animate());
      stack.prepend(el);
    } else if (el.dataset.html !== html) {
      el.innerHTML = html;
      el.dataset.html = html;
    }
    el.style.setProperty('--depth', depth);
    el.style.zIndex = String(DECK_VISIBLE - depth);
    el.toggleAttribute('inert', depth > 0);
    el.setAttribute('aria-hidden', String(depth > 0));
  });
  const top = visible[0];
  $('#bDeckLive').textContent = top ? `${t(top.verdict?.matched ? 'deck.hit' : 'deck.miss')}: ${top.line}` : '';
}

const topCardEl = () => $$('#bStack .card:not(.is-leaving)').find((el) => el.style.getPropertyValue('--depth') === '0');

function answer(yes, { dx = 0 } = {}) {
  const c = unanswered()[0];
  const el = topCardEl();
  if (!c || !el || el.classList.contains('is-asking')) return;
  if (!yes && c.verdict?.matched && apiFields().length) {
    // Kural yakalamış ama kullanıcı yanlış diyor: yakalanmamalı mı, yoksa alanlar mı yanlış?
    el.classList.add('is-asking');
    $('.card-ask', el).hidden = false;
    el.animate([{ transform: el.style.transform || 'none' }, { transform: 'translateX(-14px) rotate(-1.5deg)' }],
      { duration: 220, easing: 'cubic-bezier(.34,1.56,.64,1)', fill: 'forwards' });
    $('.card-ask button', el).focus({ preventScroll: true });
    return;
  }
  commit(c, el, yes ? c.verdict?.matched ?? false : !(c.verdict?.matched ?? false), { dir: yes ? 1 : -1, dx });
}

function commit(c, el, expect, { dir, dx = 0, boundary = false }) {
  const seen = c.verdict?.matched ? c.verdict.spans : null;
  c.expect = expect;
  c.boundary = boundary;
  c.seen = seen;
  c.wrong = boundary ? seen : null;
  // Yeniden sorulan satırda önceki ret de geçerli: öneri reddedilmiş bir ayrıma geri dönmesin.
  if (boundary) c.wrongs = [...(c.wrongs || []), seen];
  // Değeri bilinmeyen satırda "doğru" denen ayrım kartın doğrusu olur; "alanlar yanlış" denince düşer.
  if (!c.values) c.truth = expect && !boundary && seen?.length ? Object.fromEntries(seen.map((s) => [s.name, String(s.text ?? '').trim()])) : null;
  B.history.push({ id: c.id, split: boundary });
  B.proposal = null;
  markDirty();
  fly(el, dir, dx);
  renderDeck();
}

function fly(el, dir, dx) {
  el.classList.add('is-leaving');
  el.removeAttribute('inert');
  el.style.zIndex = '10';
  el.style.setProperty(dir > 0 ? '--yes' : '--no', '1'); // düğmeyle verilen karar da damgasını gösterir
  if (!animate()) { el.remove(); return; }
  const width = el.offsetWidth;
  el.getAnimations().forEach((a) => a.cancel());
  el.animate([
    { transform: `translateX(${dx}px) rotate(${dx * 0.05}deg)`, opacity: 1 },
    { transform: `translateX(${dir * (width * 0.9 + 160)}px) translateY(24px) rotate(${dir * 16}deg)`, opacity: 0 },
  ], { duration: 340, easing: 'cubic-bezier(.4,0,.2,1)', fill: 'forwards' }).finished.then(() => el.remove(), () => el.remove());
}

function answerAsk(kind) {
  const c = unanswered()[0];
  const el = topCardEl();
  if (!c || !el) return;
  commit(c, el, kind === 'split', { dir: -1, dx: -14, boundary: kind === 'split' });
}

function undo() {
  const { id, split } = B.history.pop() || {};
  const c = B.deck.find((x) => x.id === id);
  if (!c) return;
  // Kart arada yeniden sorulmuş olabilir (boundary düşer); ret yanıtla birlikte kaydedildiği için o geri alınır.
  if (split) c.wrongs?.pop();
  Object.assign(c, { expect: null, boundary: false, wrong: null, seen: undefined, truth: undefined });
  // Geri alınan kart yığının en üstüne döner.
  B.deck = [c, ...B.deck.filter((x) => x !== c)];
  B.proposal = null;
  $$('#bStack .card').forEach((el) => el.remove());
  renderDeck({ intro: true });
}

/* Sürükle-bırak: kart parmağı izler, eğilir, eşik geçilince karar damgası belirir. */
function bindDrag() {
  const stack = $('#bStack');
  stack.addEventListener('pointerdown', (e) => {
    const el = e.target.closest('.card');
    if (!el || e.button !== 0 || e.target.closest('button') || el !== topCardEl() || el.classList.contains('is-asking')) return;
    const x0 = e.clientX;
    let dx = 0;
    el.setPointerCapture(e.pointerId);
    el.classList.add('is-dragging');
    const move = (ev) => {
      dx = ev.clientX - x0;
      el.style.transform = `translateX(${dx}px) rotate(${dx * 0.05}deg)`;
      el.style.setProperty('--yes', String(Math.max(0, Math.min(1, dx / SWIPE_AT))));
      el.style.setProperty('--no', String(Math.max(0, Math.min(1, -dx / SWIPE_AT))));
    };
    const up = () => {
      el.removeEventListener('pointermove', move);
      el.classList.remove('is-dragging');
      el.style.setProperty('--yes', '0');
      el.style.setProperty('--no', '0');
      if (Math.abs(dx) >= SWIPE_AT) { answer(dx > 0, { dx }); return; }
      const from = el.style.transform;
      el.style.transform = '';
      if (dx && animate()) el.animate([{ transform: from }, { transform: 'none' }], { duration: 320, easing: 'cubic-bezier(.34,1.56,.64,1)' });
    };
    el.addEventListener('pointermove', move);
    el.addEventListener('pointerup', up, { once: true });
    el.addEventListener('pointercancel', up, { once: true });
  });
}

/* ── Uzlaşma ─────────────────────────────────────────── */

/** Uzun değerin iki ucu da görünsün: yanlış kesim çoğu zaman sonda belli olur ("…|KO"). */
const clipMiddle = (s, n = 32) => (s.length > n ? `${s.slice(0, n - 13)}…${s.slice(-12)}` : s);

function neighbours(config) {
  const out = [];
  const with_ = (patch) => out.push({ ...config, ...patch, shapes: patch.shapes || config.shapes });
  with_({ ignorecase: !config.ignorecase });
  if (!isRecord()) return out;
  if (config.structure === 'single') {
    with_({ learn: !config.learn });
    with_({ structure: 'delimited' });
    return out;
  }
  if (config.structure === 'delimited') with_({ anchor: !config.anchor });
  // Sabit genişlik her zaman kendi örneğini okur; ayraçlı veride önerilirse kartları yanlış bölerek "kazanır".
  if (config.structure === 'fixed') with_({ structure: 'delimited' });
  else if (fixedPlausible()) with_({ structure: 'fixed' });
  if (coversLine()) with_({ structure: 'single' });
  if (config.structure !== 'fixed') {
    config.shapes.forEach((shape, i) => {
      for (const alt of ['auto', 'strict', 'loose']) {
        if (alt !== shape) with_({ shapes: config.shapes.map((s, j) => (j === i ? alt : s)) });
      }
    });
  }
  return out;
}

/** Bir ayar setinin puanı: kartlardan kaçında kural kullanıcıyla aynı düşünüyor (alanların
 *  ayrımı dahil); örnek satırı okuyamayan ayar elenir. */
async function scoreConfig(config, cards) {
  try {
    const regex = isRecord() ? (await buildWith(config)).regex : $('#bRegex').value;
    const lines = isRecord() ? [B.primary, ...cards.map((c) => c.line)] : cards.map((c) => c.line);
    const res = await evaluate(regex, lines, config.ignorecase);
    if (res.error) return -1;
    const results = isRecord() ? res.results.slice(1) : res.results;
    if (isRecord() && !res.results[0]?.matched) return -1;
    return deckScore(results, cards, fieldNames());
  } catch {
    return -1;
  }
}

/* Kalan farkı kapatan en küçük ayar değişikliği aranır: her turda tek bir ayar denenir,
   en çok kartı uzlaştıran kalır; üç turda iyileşme durursa arama biter. */
async function negotiate() {
  // "Alanlar yanlış" denmiş satırlar da sayılır: ayrımı değiştiren ayar onlarda puan alır.
  const cards = B.deck.filter((c) => c.expect !== null);
  const base = currentConfig();
  B.negotiating = true;
  renderAccord();
  let best = { config: base, score: await scoreConfig(base, cards) };
  for (let round = 0; round < 3 && best.score < cards.length; round++) {
    const options = neighbours(best.config);
    const scores = await Promise.all(options.map((o) => scoreConfig(o, cards)));
    const top = scores.reduce((k, s, i) => (s > (k < 0 ? best.score : scores[k]) ? i : k), -1);
    if (top < 0) break;
    best = { config: options[top], score: scores[top] };
  }
  B.negotiating = false;
  const changes = describeChanges(base, best.config);
  B.proposal = changes.length ? { config: best.config, score: best.score, total: cards.length, changes } : { none: true };
  if (wizardOpen && B.step === 'test') renderAccord();
}

function describeChanges(from, to) {
  const out = [];
  if (from.structure !== to.structure) out.push(t(`fix.structure.${to.structure}`));
  if (from.anchor !== to.anchor) out.push(t(to.anchor ? 'fix.anchorOn' : 'fix.anchorOff'));
  if (from.ignorecase !== to.ignorecase) out.push(t(to.ignorecase ? 'fix.caseOff' : 'fix.caseOn'));
  if (from.learn !== to.learn) out.push(t('fix.learn'));
  to.shapes.forEach((s, i) => { if (s !== from.shapes[i]) out.push(t(`fix.shape.${s}`, { name: B.fields[i]?.name || '' })); });
  return out;
}

async function applyProposal() {
  const p = B.proposal;
  if (!p?.config) return;
  const c = p.config;
  B.structure = c.structure;
  B.structureChosen = true;
  B.anchor = c.anchor;
  B.learn = c.learn;
  $('#bIgnoreCase').checked = c.ignorecase;
  B.fields.forEach((f, i) => { f.shape = c.shapes[i] || 'auto'; });
  B.proposal = null;
  markDirty();
  await build();
  // Yapı değiştiyse kartlar yine aynı satırlardır; yanıtlar satıra dair olduğundan korunur.
  B.deckSig = deckSignature();
  await evaluateDeck();
  renderDeck();
  toast(t('toast.fixApplied'));
}

function renderAccord() {
  const box = $('#bAccord');
  if (box.hidden) return;
  const answered = B.deck.filter((c) => c.expect !== null);
  const agreed = answered.filter((c) => agreement(c) === true);
  const missed = answered.filter((c) => agreement(c) === false);
  const all = !missed.length;
  const names = fieldNames();
  const ledger = missed.map((c) => {
    const split = c.boundary || splitWrong(c);
    const want = split ? t('deck.wantSplit') : t(c.expect ? 'deck.wantHit' : 'deck.wantMiss');
    const got = split ? '' : `, ${t(c.verdict?.matched ? 'deck.gotHit' : 'deck.gotMiss')}`;
    // Hangi alanın nerede yanlış kesildiği: musteri  LİMAN…|KO ≠ LİMAN DEPOLAMA HİZMETLERİ
    const diff = splitWrong(c) ? splitDiff(c, c.verdict.spans, names).map((d) => `<li><code>${esc(d.name)}</code>`
      + `<span class="sr-only">${esc(t('deck.diffGot'))}</span><s title="${esc(d.got)}">${esc(clipMiddle(d.got) || '∅')}</s><i aria-hidden="true">≠</i>`
      + `<span class="sr-only">${esc(t('deck.diffWant'))}</span><b title="${esc(d.want)}">${esc(clipMiddle(d.want) || '∅')}</b></li>`).join('') : '';
    return `<li><code>${esc(c.line)}</code><span>${esc(want + got)}</span>${diff ? `<ul class="ledger-diff">${diff}</ul>` : ''}</li>`;
  }).join('');
  let resolve = '';
  if (!all) {
    const p = B.proposal;
    if (B.negotiating) resolve = `<p class="accord-busy"><i class="spin" aria-hidden="true"></i>${esc(t('accord.searching'))}</p>`;
    else if (p?.config) {
      resolve = `<div class="proposal"><p>${esc(p.score === p.total ? t('accord.fixAll') : t('accord.fixSome', { ok: p.score, n: p.total }))}</p>`
        + `<ul>${p.changes.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>`
        + `<button type="button" class="btn btn-primary btn-sm" data-accord="apply">${icon('i-check')}<span>${esc(t('accord.apply'))}</span></button></div>`;
    }
    if (p?.none || (p?.config && p.score < p.total) || missed.some((c) => c.boundary)) {
      resolve += `<div class="handoff"><p>${esc(t('accord.noFix'))}</p>`
        + `<button type="button" class="btn btn-sm" data-accord="brief">${icon('i-edit')}<span>${esc(t('accord.brief'))}</span></button></div>`;
    }
  }
  box.className = `accord ${all ? 'is-agreed' : ''}`;
  box.innerHTML = `
    <div class="accord-seal" aria-hidden="true">${icon(all ? 'i-check' : 'i-alert')}</div>
    <h4 class="accord-title">${esc(all ? t('accord.agreed', { n: answered.length }) : t('accord.partial', { ok: agreed.length, n: answered.length }))}</h4>
    <p class="accord-sub">${esc(all ? t('accord.agreedHint') : t('accord.partialHint'))}</p>
    ${ledger ? `<ul class="ledger">${ledger}</ul>` : ''}
    ${resolve}
    <div class="accord-more">
      <button type="button" class="btn btn-sm btn-ghost" data-accord="more">${icon('i-plus')}<span>${esc(t('accord.more'))}</span></button>
      <button type="button" class="btn btn-sm btn-ghost" data-accord="brief-any">${icon('i-edit')}<span>${esc(t('accord.briefAny'))}</span></button>
    </div>`;
  if (!all && !B.proposal && !B.negotiating) negotiate();
}

async function moreCards() {
  B.seed += 1;
  const spec = await deckSpec();
  if (spec) {
    const known = new Set(B.deck.map((c) => c.line));
    B.deck.push(...generate(spec, B.seed).filter((c) => !known.has(c.line)).slice(0, MORE_CARDS));
  }
  await evaluateDeck();
  renderDeck({ intro: true });
}

/* ── Yapay zekâ için regex isteği ────────────────────── */

function briefContext(anon) {
  const fake = anon ? anonymizer(B.seed * 31 + 7) : (v) => v;
  const fixed = fixedMode();
  const rows = fieldRows();
  const typeOf = (name) => rows.find((r) => r.name === name)?.type || 'TEXT';
  const spec = mapSpecimen();
  // Alanlar henüz işaretlenmediyse (sihirbazın başı) örnekte neyin veri neyin kalıp olduğu bilinmez:
  // anonim belgede satırın tamamı karıştırılır, hiçbir kelime olduğu gibi gitmez.
  const open = !spec.fields.length;
  const line = open ? (spec.line || B.primary || '') : spec.line;
  const parts = open ? { values: [], gaps: [], pads: [] } : fixed ? fixedParts(spec.line, spec.fields) : splitParts(spec.line, spec.fields);
  const values = parts.values.map((v, i) => fake(v, spec.fields[i]?.type || 'TEXT', fixed));
  const example = !line ? '' : open ? (anon ? scrambleLine(line, new Set(), seeded(B.seed * 17 + 3)) : line) : joinParts({ ...parts, values, pads: fixed ? parts.pads : undefined });
  const keepWords = new Set(parts.gaps.join(' ').toLocaleLowerCase('tr').match(/[\p{L}\p{N}]+/gu) || []);
  const rng = seeded(B.seed * 13 + 5);
  const cardLine = (c) => {
    if (!anon) return c.line;
    // Adı olmayan değer (ör. "fazladan alan" kartının tarihi) kullanıcıdan gelmez; olduğu gibi kalır.
    if (c.values) return joinParts({ ...c, values: c.values.map((v, i) => (c.names?.[i] ? fake(v, typeOf(c.names[i]), fixed) : v)) });
    return scrambleLine(c.line, keepWords, rng);
  };
  const cardGroups = (c) => {
    if (c.values && c.names) return c.values.map((v, i) => ({ name: c.names[i], value: fake(v, typeOf(c.names[i]), fixed).trim() })).filter((g) => g.name);
    return [];
  };
  const spansOf = (c, spans) => (spans || []).map((s) => ({ name: s.name, value: anon ? '…' : c.line.slice(utf16At(c.line)(s.start), utf16At(c.line)(s.end)) }));
  const answered = B.deck.filter((c) => c.expect !== null);
  return {
    name: normalizeName($('#bName').value) || B.editing || '',
    structure: isRecord() ? B.structure : 'delimited',
    anchor: isRecord() ? B.anchor : /^\^/.test($('#bRegex').value),
    ignorecase: $('#bIgnoreCase').checked,
    open,
    leftover: !open && parts.gaps.some((g) => /[\p{L}\p{N}]/u.test(g)),
    delimiters: open ? [] : delimitersOf(parts.gaps),
    samples: open ? B.deck.filter((c) => c.origin === 'user' && c.expect === null && c.line !== line).map((c) => ({ line: cardLine(c) })) : [],
    fields: spec.fields.map((f, i) => ({
      name: f.name,
      label: `${meaningLabel(f.type) || t('builder.unmapped')}${f.action === 'keep' ? ` (${t('brief.kept')})` : ''}`,
      value: values[i],
      start: f.start,
      width: fixed ? (parts.pads[i] || spec.line.length - f.start) : f.end - f.start,
      free: fixed && !parts.pads[i],
    })),
    example,
    must: answered.filter((c) => c.expect === true && !c.boundary).map((c) => ({ line: cardLine(c), groups: cardGroups(c) })),
    mustNot: answered.filter((c) => c.expect === false).map((c) => ({ line: cardLine(c) })),
    boundary: answered.filter((c) => c.boundary).map((c) => ({ line: cardLine(c), wrongs: (c.wrongs || [c.wrong]).map((w) => spansOf(c, w)) })),
    regex: currentRegex(),
  };
}

function renderBrief() {
  const anon = $('#briefAnon').checked;
  const ctx = briefContext(anon);
  $('#briefDoc').textContent = briefMarkdown(ctx, t);
  $('#briefNotice').hidden = !(anon && ctx.leftover);
}

/** Sihirbazın başından ve regex adımından: örnek satır yoksa belge anlamsız olur, önce onu iste. */
function openBriefEarly() {
  if (!B.primary.trim()) {
    toast(t('brief.needExample'), 'bad');
    $('#bExample').focus();
    return;
  }
  openBrief();
}

function openBrief() {
  renderBrief();
  const drawer = $('#bBrief');
  drawer.hidden = false;
  drawer.classList.remove('is-closing');
  $('#wizard').classList.add('has-drawer');
  $('#briefCopy').focus({ preventScroll: true });
}

function closeBrief() {
  const drawer = $('#bBrief');
  if (drawer.hidden) return;
  $('#wizard').classList.remove('has-drawer');
  const done = () => { drawer.hidden = true; drawer.classList.remove('is-closing'); };
  if (!animate()) { done(); return; }
  drawer.classList.add('is-closing');
  onAnimationEnd(drawer, done);
}

function onBriefReply() {
  const regex = regexFromReply($('#briefReply').value);
  $('#briefParsed').innerHTML = regex ? `${esc(t('brief.ui.parsed'))} <code>${esc(regex.length > 64 ? `${regex.slice(0, 64)}…` : regex)}</code>` : '';
  $('#briefTry').disabled = !regex;
}

function tryBriefRegex() {
  const regex = regexFromReply($('#briefReply').value);
  if (!regex) return;
  closeBrief();
  toRegexMode(regex);
}

async function copyBrief() {
  const button = $('#briefCopy');
  await navigator.clipboard.writeText($('#briefDoc').textContent);
  const label = $('span', button);
  label.textContent = t('common.copied');
  button.classList.add('is-ok');
  setTimeout(() => { label.textContent = t('common.copy'); button.classList.remove('is-ok'); }, 1400);
}

function downloadBrief() {
  const name = (normalizeName($('#bName').value) || 'kural').toLowerCase();
  const blob = new Blob([$('#briefDoc').textContent], { type: 'text/markdown;charset=utf-8' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = `${t('brief.ui.file')}-${name}.md`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

/* ── Özet ────────────────────────────────────────────── */

function renderSummary() {
  const fields = apiFields();
  const regex = currentRegex();
  const name = normalizeName($('#bName').value) || 'DATA';
  const masked = fields.filter((f) => f.action !== 'keep');
  const answered = B.deck.filter((c) => c.expect !== null);
  const agreed = answered.filter((c) => agreement(c) === true).length;
  const split = answered.filter(splitWrong).length;
  const test = esc(t('wizard.sum.test', { ok: agreed, n: answered.length }))
    + (split ? ` <span class="is-warn">· ${esc(t('wizard.sum.splitWrong', { n: split }))}</span>` : '');
  const rows = [
    [t('wizard.summary.structure'), esc(isRecord() ? t(`wizard.struct.${B.structure}`) : t('builder.modeRegex'))],
    fields.length ? [t('wizard.summary.fields'), `<div class="fchips">${fields.map(fieldChip).join('')}</div>`] : null,
    regex ? [t('wizard.summary.regex'), `<pre class="regex"><span class="clamp">${esc(regex)}</span></pre>`] : null,
    answered.length ? [t('wizard.summary.test'), test] : null,
    [t('wizard.summary.token'), masked.length ? masked.map((f) => pill(f.type)).join(' ') : pill(name)],
  ].filter(Boolean);
  $('#bSummary').innerHTML = rows.map(([k, v]) => `<div class="sum-row"><span class="sum-key">${esc(k)}</span><div>${v}</div></div>`).join('')
    + noticesHTML(currentWarnings());
}

/* ── Sihirbaz: adım denetleyicisi ────────────────────── */

const STEP_KEY = {
  example: 'wizard.step.example', map: 'wizard.step.map', structure: 'wizard.step.structure',
  regex: 'wizard.step.regex', test: 'wizard.step.test', save: 'wizard.step.save',
};

function path() {
  return isRecord() ? ['example', 'map', 'structure', 'test', 'save'] : ['example', 'regex', 'map', 'test', 'save'];
}

function stepSummary(step) {
  switch (step) {
    case 'example':
      if (!isRecord()) return { text: B.fromRule ? t('wizard.sum.fromRule') : t('wizard.sum.optional') };
      return { text: B.fields.length ? t('wizard.sum.fields', { n: B.fields.length }) : '' };
    case 'map': {
      const rows = fieldRows();
      if (!rows.length) return { text: '' };
      const unmapped = rows.filter((f) => !f.type).length;
      if (unmapped) return { text: t('wizard.sum.unmapped', { n: unmapped }), warn: true };
      return { text: t('wizard.sum.masked', { n: rows.filter((f) => f.action !== 'keep').length }) };
    }
    case 'structure':
      return { text: B.visited.has('structure') ? t(`wizard.struct.${B.structure}`) : '' };
    case 'regex': {
      if (!$('#bRegex').value.trim() || B.regexError) return { text: '' };
      return { text: B.groups.length ? t('wizard.sum.groups', { n: B.groups.length }) : t('wizard.sum.noGroups') };
    }
    case 'test': {
      const answered = B.deck.filter((c) => c.expect !== null);
      if (!answered.length) return { text: '' };
      const ok = answered.filter((c) => agreement(c) === true).length;
      return { text: t('wizard.sum.test', { ok, n: answered.length }), warn: ok < answered.length };
    }
    case 'save': return { text: normalizeName($('#bName').value) };
    default: return { text: '' };
  }
}

function renderTabs() {
  const steps = path();
  const list = $('#wizTabs');
  const bar = $('#wizBar');
  const current = steps.indexOf(B.step);
  const existing = $$('.tab', list).map((li) => li.dataset.step);
  if (existing.join() !== steps.join()) {
    $$('.tab', list).forEach((li) => li.remove());
    steps.forEach((step, i) => {
      const li = document.createElement('li');
      li.className = 'tab';
      li.dataset.step = step;
      li.style.setProperty('--i', i);
      li.innerHTML = `<button type="button"><span class="tab-num"></span><span class="tab-text"><b></b><em></em></span></button>`;
      list.append(li);
    });
  }
  $$('.tab', list).forEach((li, i) => {
    const step = li.dataset.step;
    const locked = step === 'example' && !isRecord();
    const done = i < current && B.visited.has(step) && !locked;
    const reachable = B.visited.has(step) || i <= current;
    li.classList.toggle('is-current', i === current);
    li.classList.toggle('is-done', done);
    li.classList.toggle('is-locked', locked);
    const num = $('.tab-num', li);
    const want = done ? icon('i-check') : String(i + 1);
    if (num.innerHTML !== want) num.innerHTML = want;
    $('.tab-text b', li).textContent = t(locked ? 'wizard.step.fromExample' : STEP_KEY[step]);
    const sum = stepSummary(step);
    const em = $('.tab-text em', li);
    em.textContent = sum.text;
    em.classList.toggle('is-warn', Boolean(sum.warn));
    $('button', li).disabled = !reachable && !locked;
    $('button', li).setAttribute('aria-current', i === current ? 'step' : 'false');
  });
  bar.style.transform = `translateY(${current * 56}px)`;
  bar.style.opacity = current < 0 ? 0 : 1;
}

function canAdvance() {
  const ok = () => ({ ok: true });
  const no = (reason, focus) => ({ ok: false, reason: t(reason), focus });
  switch (B.step) {
    case 'example':
      if (!B.primary.trim()) return no('wizard.reason.example', '#bScript');
      return B.fields.length ? ok() : no('wizard.reason.fields', '#bScript');
    case 'structure': return B.composed?.regex && !B.composeError ? ok() : no('wizard.reason.structure', '#bStructs');
    case 'regex': return ($('#bRegex').value.trim() || B.base?.deny_list?.length) && !B.regexError ? ok() : no('wizard.reason.regex', '#bRegex');
    case 'save': return normalizeName($('#bName').value) ? ok() : no('wizard.reason.name', '#bName');
    default: return ok();
  }
}

function renderFooter() {
  if (!wizardOpen) return;
  const steps = path();
  const i = steps.indexOf(B.step);
  const last = B.step === 'save';
  const missed = B.step === 'test' && B.deck.some((c) => agreement(c) === false);
  $('#wizBack').hidden = i <= 0 || (!isRecord() && steps[i - 1] === 'example');
  const next = $('#wizNext');
  next.classList.toggle('is-warn', missed);
  next.setAttribute('aria-disabled', String(!canAdvance().ok));
  next.innerHTML = `<span id="wizNextLabel">${esc(last ? t('rules.save') : missed ? t('wizard.anyway') : t('wizard.next'))}</span>${icon(last ? 'i-check' : 'i-arrow-r')}`;
}

/** Sekme ve alt çubuk, motor her durum değiştirdiğinde tazelenir. */
function refreshChrome() {
  if (!wizardOpen) return;
  renderTabs();
  renderFooter();
}

let reasonTimer = null;

/* İleri kapalıyken sebep alt çubukta belirir ve sorumlu alan bir saniye uyarı halkası alır; sallanmaz. */
function showReason({ reason, focus }) {
  const box = $('#wizReason');
  box.textContent = reason;
  box.classList.add('is-on', 'is-warn');
  clearTimeout(reasonTimer);
  reasonTimer = setTimeout(() => box.classList.remove('is-on'), 2600);
  const el = focus && $(focus);
  if (!el) return;
  el.classList.add('is-warn');
  setTimeout(() => el.classList.remove('is-warn'), 1000);
  (el.matches('input, textarea') ? el : $('input, textarea', el) || el).focus?.({ preventScroll: false });
}

function announce() {
  const steps = path();
  $('#wizLive').textContent = t('wizard.live', { i: steps.indexOf(B.step) + 1, n: steps.length, title: t(STEP_KEY[B.step]) });
}

/** Bir öğenin kendi animasyonu bitince çağırır; çocuklardan kabaran olayları yok sayar. */
function onAnimationEnd(el, fn) {
  const handler = (e) => { if (e.target === el) { el.removeEventListener('animationend', handler); fn(); } };
  el.addEventListener('animationend', handler);
}

function focusLater(sel) {
  setTimeout(() => $(sel)?.focus({ preventScroll: true }), 60);
}

/* Sayfa çevrilir: giden sayfa sola kayıp solar, gelen sağdan gelir; geri yön ayna görüntüsüdür. */
function go(step, { back = false } = {}) {
  if (!path().includes(step)) return;
  if (tagger) closeTagger({ restore: false });
  const from = $(`.step[data-step="${B.step}"]`);
  const to = $(`.step[data-step="${step}"]`);
  if (from !== to) {
    from.classList.remove('is-active');
    if (animate() && !from.classList.contains('is-leaving') && wizardOpen) {
      from.classList.add('is-leaving');
      from.classList.toggle('is-back', back);
      onAnimationEnd(from, () => from.classList.remove('is-leaving', 'is-back'));
    }
  }
  B.step = step;
  B.visited.add(step);
  to.classList.remove('is-leaving');
  to.classList.toggle('is-back', back);
  to.classList.add('is-active');
  $('#wizPage').scrollTop = 0;
  enterStep(step);
  renderTabs();
  renderFooter();
  announce();
}

/* Adıma girince motorun ilgili parçası kendiliğinden çalışır: kullanıcı düğme aramaz. */
function enterStep(step) {
  switch (step) {
    case 'example':
      $('#bExample').value = B.primary;
      renderScript();
      renderLegend();
      renderTip();
      focusLater('#bExample');
      break;
    case 'map':
      renderMap();
      focusLater('.step[data-step="map"] .step-title');
      break;
    case 'structure':
      if (!B.structureChosen || !structureAllowed(B.structure)) B.structure = suggestStructure();
      renderStructure({ intro: true });
      build().then(() => { if (B.step === 'structure') renderBuildStatus(); });
      focusLater('.step[data-step="structure"] .step-title');
      break;
    case 'regex':
      renderSample();
      renderGroups({ enter: true });
      renderRegexStep();
      runRegex();
      focusLater('#bRegex');
      break;
    case 'test':
      enterTest();
      focusLater('.step[data-step="test"] .step-title');
      break;
    case 'save':
      if (!$('#bName').value.trim()) $('#bName').value = suggestName();
      renderSummary();
      // Alan haritasından sekmeyle gelindiyse (ad ya da anlam değişmiş) regex kurulur, kartlar onunla tartılır.
      if (isRecord() && !B.composed) {
        build().then(() => B.deck.length && evaluateDeck()).then(() => { if (B.step === 'save') renderSummary(); });
      }
      focusLater('#bName');
      break;
    default:
  }
}

/** Tek alanlı kuralda ad alanın anlamından önerilir (ör. CIRCUIT_ID → DEVRE). */
function suggestName() {
  const rows = fieldRows().filter((f) => f.type);
  if (B.editing || rows.length !== 1) return '';
  return normalizeName(safeGroupName(meaningLabel(rows[0].type)));
}

async function next() {
  if (!wizardOpen || advancing) return;
  advancing = true;
  const step = B.step;
  try {
    // Bekleyen gecikmeli deneme iptal edilir; karar güncel sonuçla verilir, bayat hatayla değil.
    if (step === 'regex') { scheduleRegex.cancel(); await runRegex(); }
    if (step === 'structure') await build();
    if (!wizardOpen || B.step !== step) return;
    const check = canAdvance();
    if (!check.ok) { showReason(check); return; }
    if (step === 'save') { await saveBuilder(); return; }
    const steps = path();
    go(steps[steps.indexOf(step) + 1]);
  } finally {
    advancing = false;
  }
}

function back() {
  const steps = path();
  const i = steps.indexOf(B.step);
  if (i <= 0 || (!isRecord() && steps[i - 1] === 'example')) return;
  go(steps[i - 1], { back: true });
}

function openWizard(opener) {
  wizardOpen = true;
  wizardOpener = opener || document.activeElement;
  const sheet = $('#wizard');
  sheet.classList.remove('is-closing');
  sheet.hidden = false;
  setSheetOpen(true);
  $('#wizTitle').textContent = t(B.editing ? 'wizard.edit' : 'wizard.new');
  $('#wizRuleName').hidden = !B.editing;
  $('#wizRuleName').textContent = B.editing || '';
  $$('.step').forEach((s) => s.classList.remove('is-active', 'is-leaving', 'is-back'));
  $(`.step[data-step="${B.step}"]`).classList.add('is-active');
  $('#wizReason').classList.remove('is-on');
  renderTabs();
  enterStep(B.step);
  renderFooter();
  announce();
  renderRules();
}

/** Dosyayı kapatır; `after` kapanış animasyonundan sonra çalışır. */
function hideSheet(after) {
  const sheet = $('#wizard');
  const edited = B.editing;
  wizardOpen = false;
  setSheetOpen(false);
  if (tagger) closeTagger({ restore: false });
  $('#bBrief').hidden = true;
  sheet.classList.remove('has-drawer');
  const done = () => {
    sheet.hidden = true;
    sheet.classList.remove('is-closing');
    after?.();
    renderRules();
    // Açan düğme liste yeniden çizilince kopmuş olabilir; aynı kuralın düğmesine ya da "Yeni kural"a dönülür.
    const opener = wizardOpener && document.contains(wizardOpener) && wizardOpener !== document.body
      ? wizardOpener
      : (edited && $(`[data-edit="${CSS.escape(edited)}"]`)) || $('#ruleNew');
    opener?.focus?.({ preventScroll: true });
  };
  if (animate() && !sheet.hidden) {
    sheet.classList.add('is-closing');
    onAnimationEnd(sheet, done);
  } else {
    done();
  }
}

async function closeWizard() {
  if (B.dirty && !await confirmDialog(t('wizard.dirtyTitle'), t('wizard.dirtyBody'), t('wizard.discard'))) return;
  hideSheet(resetBuilder);
}

function startWizard() {
  const opener = document.activeElement; // resetBuilder listeyi çizip düğmeyi koparmadan önce
  resetBuilder();
  openWizard(opener);
}

/* Regex biçimindeyken Örnek sekmesi "örnekten kur"a döner. Kayıtlı kuralın ilk örneği
   regex'le okunabiliyorsa işaretler o eşleşmeden geri kurulur. */
async function rebuildFromExample() {
  // Boş regex'te kaybedilecek bir şey yok; onay sorulmaz.
  if ($('#bRegex').value.trim() && !await confirmDialog(t('wizard.rederiveTitle'), t('wizard.rederiveBody'), t('wizard.rederive'))) return;
  const hit = (B.regexTest?.results || []).find((r) => r.matched && r.spans?.length);
  if (hit) {
    const spec = specimenFrom(hit.line, hit.spans);
    B.primary = spec.line;
    B.fields = spec.fields.map((f) => ({ ...f, type: f.type || 'TEXT', action: f.action || 'mask', shape: 'auto', autoName: false, autoAction: false }));
  }
  B.mode = 'record';
  B.fromRule = false;
  B.composed = null;
  B.structureChosen = false;
  B.visited = new Set(['example']);
  markDirty();
  go('example', { back: true });
}

/* Sekme içinde odak döner; arkadaki solmuş görünüme Tab ile düşülmez. */
function trapFocus(e) {
  const scope = $('#bBrief').hidden ? $('#wizard') : $('#bBrief');
  const items = $$('button:not([disabled]):not([hidden]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [tabindex="-1"].step-title, [tabindex="0"], summary', scope)
    .filter((el) => el.offsetParent !== null && !el.closest('[inert]'));
  if (!items.length) return;
  const first = items[0];
  const last = items[items.length - 1];
  if (e.shiftKey && (document.activeElement === first || !scope.contains(document.activeElement))) { e.preventDefault(); last.focus(); }
  else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
}

/* ── Kaydetme ve damga ───────────────────────────────── */

function resetBuilder() {
  B = freshBuilder();
  ['#bExample', '#bRegex', '#bName', '#bDesc', '#briefReply', '#bOwn'].forEach((id) => { $(id).value = ''; });
  $('#bIgnoreCase').checked = true;
  $('#bMultiline').checked = false;
  closeTypeForm($('#bTypeForm'));
  closeTypeForm($('#bMapTypeForm'));
  tagger = null;
  $('#bTagger').hidden = true;
  ['#bMirror', '#bLegend', '#bMapSource', '#bMapBoard', '#bMapWires', '#bAnatomy', '#bStack', '#bPips', '#bAccord', '#bSummary', '#bGroups', '#bRegexChecks', '#bSampleOut', '#bRegexError'].forEach((id) => { $(id).innerHTML = ''; });
  $('#bSampleOut').hidden = true;
  $('#bRegexError').hidden = true;
  $('#bBrief').hidden = true;
  $$('.step').forEach((s) => s.classList.remove('is-active', 'is-leaving', 'is-back'));
  renderRules();
}

/** Kayıtlı kural Regex biçiminde açılır: ofsetler saklanmadığı için tek kayıpsız gösterim bu. */
function builderLoad(def) {
  const opener = document.activeElement;
  resetBuilder();
  B.editing = def.entity_type;
  B.base = ruleRequest(def);
  B.fromRule = true;
  $('#bName').value = def.entity_type;
  $('#bDesc').value = def.description || '';
  $('#bIgnoreCase').checked = def.ignorecase !== false;
  $('#bMultiline').checked = Boolean(def.multiline);
  $('#bRegex').value = def.patterns?.[0]?.regex || '';
  for (const f of def.fields || []) B.meta[f.group] = { type: f.type, action: f.action };
  B.groups = (def.fields || []).map((f) => f.group);
  // Kayıtlı örnekler daha önce doğrulanmış satırlardır: yanıtlanmış kart olarak girer.
  addUserLines(def.examples || []).forEach((c) => { c.expect = true; c.probe = 'saved'; });
  B.mode = 'regex';
  B.step = 'regex';
  B.visited = new Set(['example', 'regex']);
  openWizard(opener);
}

/** Yanıtlanmamış kayıtlı örnek, regex değişmediyse kayıtta kalır: sunucu onu bu regex'le doğrulamıştı;
 *  düşerse kuralın ayraç güvencesi de (örneklerden okunan ayraç) gider. */
const keptSaved = (c) => c.probe === 'saved' && c.expect === null && Boolean(c.verdict?.matched) && currentRegex() === B.base?.regex;

/** Kayda giden örnekler: kuralın okuduğu, alanlarını da doğru ayırdığı ve kullanıcının
 *  yakalanmalı dediği satırlar (sunucu her örneğin eşleşmesini ister). */
function saveExamples() {
  const lines = [];
  const primary = B.composed?.checks?.[0];
  const marks = { truth: Object.fromEntries(B.fields.map((f) => [f.name, f.text.trim()])) };
  if (isRecord() && primary?.matched && splitOk(marks, primary.groups, fieldNames())) lines.push(B.primary);
  for (const c of B.deck) if ((c.expect === true && agreement(c) === true) || keptSaved(c)) lines.push(c.line);
  return [...new Set(lines)].slice(0, 20);
}

/** Kayıttan önce sorulacaklar: kullanıcıyla uyuşmayan satırlar, yeniden sorulup onaylanmamış
 *  satırlar (kayıtlı örnek ya da yapıştırılan satır; örnek olarak kaydedilmezler) ve geniş kural
 *  uyarısı. Her biri ayrı paragraf. */
function saveConcerns() {
  const out = [];
  const bad = B.deck.filter((c) => agreement(c) === false);
  if (bad.length) {
    out.push([t('wizard.saveMissBody', { n: bad.length }), ...bad.slice(0, 3).map((c) => `· ${clipMiddle(c.line, 72)}`),
      ...(bad.length > 3 ? [t('wizard.saveMore', { n: bad.length - 3 })] : [])].join('\n'));
  }
  // commit seen'i hep yazar; yeniden sorma onu bırakır: seen'i olan yanıtsız kart onayı düşmüş karttır.
  const unconfirmed = B.deck.filter((c) => c.expect === null && (c.probe === 'saved' || c.seen !== undefined) && !keptSaved(c)).length;
  if (unconfirmed) out.push(t('wizard.saveUnconfirmed', { n: unconfirmed }));
  if (currentWarnings().some((w) => String(w).startsWith('warn.broadRule'))) out.push(t('warn.broadRule'));
  return out;
}

/* Damga özet kartına iner ve bir an durur; sonra dosya düşer, yeni satır sicile kayar. */
async function showStamp() {
  const stamp = document.createElement('span');
  stamp.className = 'stamp';
  stamp.textContent = t('wizard.stamp');
  $('#bSummary').append(stamp);
  await wait(animate() ? 360 + 720 : 200);
}

function landRow(name, from) {
  const row = $(`.rule[data-rule="${CSS.escape(name)}"]`);
  if (!row) return;
  row.classList.add('is-new');
  row.scrollIntoView({ block: 'nearest', behavior: animate() ? 'smooth' : 'auto' });
  if (!animate() || !from) return;
  const to = row.getBoundingClientRect();
  if (to.bottom < 0 || to.top > innerHeight) return;
  const ghost = document.createElement('div');
  ghost.className = 'rule';
  ghost.style.cssText = `position:fixed;z-index:60;pointer-events:none;margin:0;left:${from.left}px;top:${from.top}px;width:${from.width}px;height:${from.height}px;border-color:var(--rose)`;
  document.body.append(ghost);
  ghost.animate([
    { left: `${from.left}px`, top: `${from.top}px`, width: `${from.width}px`, height: `${from.height}px`, opacity: .9 },
    { left: `${to.left}px`, top: `${to.top}px`, width: `${to.width}px`, height: `${to.height}px`, opacity: 0 },
  ], { duration: 360, easing: 'cubic-bezier(.34,1.56,.64,1)', fill: 'forwards' }).onfinish = () => ghost.remove();
}

let saving = false;

async function saveBuilder() {
  if (saving) return;
  const name = normalizeName($('#bName').value);
  $('#bName').value = name;
  if (!name) { showReason({ reason: t('wizard.reason.name'), focus: '#bName' }); return; }
  saving = true;
  try { await saveRule(name); } finally { saving = false; }
}

async function saveRule(name) {
  if (isRecord()) await build();
  const base = B.base || {};
  const regex = currentRegex();
  if (!regex.trim() && !base.deny_list?.length) {
    toast(t('err.needRegex'), 'bad');
    return;
  }
  // Kartlar kaydedilecek regex'le yeniden tartılır: yapı deneme adımından sonra değişmiş olabilir.
  if (B.deck.length) await evaluateDeck();
  const concerns = saveConcerns();
  if (concerns.length && !await confirmDialog(t('wizard.saveCheckTitle'), concerns.join('\n\n'), t('wizard.saveAnyway'))) return;
  const fields = apiFields();
  const button = $('#wizNext');
  button.setAttribute('aria-disabled', 'true');
  button.innerHTML = `<i class="spin" aria-hidden="true"></i><span>${esc(t('wizard.saving'))}</span>`;
  try {
    await post('/api/rules', {
      ...base,
      entity_type: name,
      description: $('#bDesc').value.trim(),
      regex,
      score: fields.length ? 1.0 : (base.score ?? 0.8),
      fields,
      examples: saveExamples(),
      enabled: base.enabled ?? true,
      ignorecase: $('#bIgnoreCase').checked,
      multiline: $('#bMultiline').checked,
      original_name: B.editing || '',
    });
    const from = $('#bSummary').getBoundingClientRect();
    await showStamp();
    hideSheet(async () => {
      resetBuilder();
      await loadRules();
      landRow(name, from);
    });
    toast(t('toast.ruleSaved'));
  } catch (err) {
    renderFooter(); // sihirbaz olduğu gibi kalır, kullanıcı düzeltip yeniden dener
    showReason({ reason: err.message });
    toast(err.message, 'bad');
  }
}

/* ── Olay bağlama: sicil ─────────────────────────────── */

$('#rulesList').addEventListener('change', (e) => {
  if (e.target.matches('[data-toggle]')) toggleRule(e.target);
});

$('#rulesList').addEventListener('click', (e) => {
  if (e.target.closest('#ruleFirst')) { startWizard(); return; }
  const edit = e.target.closest('[data-edit]');
  if (edit) {
    const def = state.rules.find((r) => r.entity_type === edit.dataset.edit);
    if (def) builderLoad(def);
    return;
  }
  const del = e.target.closest('[data-del]');
  if (del) deleteRule(del.dataset.del);
});

$('#ruleNew').addEventListener('click', startWizard);

$('#rulesTabs').addEventListener('click', (e) => {
  const btn = e.target.closest('[data-tab]');
  if (!btn) return;
  $$('#rulesTabs [data-tab]').forEach((b) => b.setAttribute('aria-pressed', String(b === btn)));
  $$('[data-rpane]').forEach((pane) => { pane.hidden = pane.dataset.rpane !== btn.dataset.tab; });
});

/* ── Olay bağlama: sihirbaz kabuğu ───────────────────── */

$('#wizNext').addEventListener('click', next);
$('#wizBack').addEventListener('click', back);
$('#wizCancel').addEventListener('click', closeWizard);

$('#wizTabs').addEventListener('click', (e) => {
  const li = e.target.closest('.tab');
  if (!li || !wizardOpen) return;
  const step = li.dataset.step;
  if (li.classList.contains('is-locked')) { rebuildFromExample(); return; }
  if ($('button', li).disabled || step === B.step) return;
  go(step, { back: path().indexOf(step) < path().indexOf(B.step) });
});

$('#wizPage').addEventListener('scroll', () => { if (tagger) placeTagger(); }, { passive: true });

document.addEventListener('keydown', (e) => {
  if (!wizardOpen || $('#wizard').hidden || !$('#scrim').hidden) return;
  const mod = e.metaKey || e.ctrlKey;
  const inField = e.target.matches?.('input, textarea, select');
  if (e.key === 'Escape') {
    e.preventDefault();
    if (tagger) closeTagger();
    else if (!$('#bBrief').hidden) closeBrief();
    else closeWizard();
    return;
  }
  if (e.key === 'Tab') { trapFocus(e); return; }
  if (!$('#bBrief').hidden) return;
  if (mod && e.key === 'Enter') { e.preventDefault(); next(); return; }
  // Metin alanında Option/Alt+ok sözcük atlatır; orada adım değiştirilmez.
  if (e.altKey && !inField && e.key === 'ArrowRight') { e.preventDefault(); next(); return; }
  if (e.altKey && !inField && e.key === 'ArrowLeft') { e.preventDefault(); back(); return; }
  if (B.step === 'test' && !inField && !mod && !e.altKey) {
    const asking = topCardEl()?.classList.contains('is-asking');
    if (asking && (e.key === '1' || e.key === '2')) { e.preventDefault(); answerAsk(e.key === '1' ? 'miss' : 'split'); return; }
    if (!asking && e.key === 'ArrowRight') { e.preventDefault(); answer(true); return; }
    if (!asking && e.key === 'ArrowLeft') { e.preventDefault(); answer(false); return; }
    if (e.key === 'Backspace') { e.preventDefault(); undo(); return; }
  }
  if (e.key === 'Enter' && !e.shiftKey && !mod && e.target.matches?.('#bName, #bDesc')) { e.preventDefault(); next(); }
});

document.addEventListener('viewchange', () => {
  if (!wizardOpen) return;
  const onRules = state.view === 'rules';
  $('#wizard').hidden = !onRules;
  setSheetOpen(onRules);
});

/* ── Olay bağlama: örnek ve etiket kutusu ────────────── */

const script = $('#bExample');
script.addEventListener('input', onExampleInput);
script.addEventListener('paste', onExamplePaste);
script.addEventListener('mouseup', () => onScriptSelect({ open: true }));
script.addEventListener('keyup', (e) => {
  if (e.key === 'Enter' || e.key === 'Escape') return;
  onScriptSelect({ open: false });
});
script.addEventListener('keydown', (e) => {
  if (e.key !== 'Enter' || e.metaKey || e.ctrlKey) return;
  e.preventDefault(); // tek satır: yeni satır yok
  const { start, end } = trimmedSelection();
  if (end > start) { openTagger({ mode: 'new', start, end }); return; }
  const i = fieldAt(script.selectionStart);
  if (i >= 0) openTagger({ mode: 'edit', index: i, start: B.fields[i].start, end: B.fields[i].end });
});

$('#bSuggest').addEventListener('click', () => { suggestFields(); });
$('#bAiPath').addEventListener('click', openBriefEarly);
$('#bAiRegex').addEventListener('click', openBriefEarly);
$('#bHaveRegex').addEventListener('click', () => {
  B.mode = 'regex';
  B.visited = new Set(['example', 'regex']);
  markDirty();
  go('regex');
});

$('#bLegend').addEventListener('click', (e) => {
  const li = e.target.closest('.lg');
  if (!li) return;
  const i = Number(li.dataset.i);
  if (e.target.closest('[data-remove]')) { removeField(i); return; }
  if (e.target.closest('[data-edit]')) openTagger({ mode: 'edit', index: i, start: B.fields[i].start, end: B.fields[i].end });
});
$('#bLegend').addEventListener('mouseover', (e) => {
  const li = e.target.closest('.lg');
  $$('#bMirror .mk').forEach((m) => m.classList.toggle('is-hot', Boolean(li) && m.dataset.i === li.dataset.i));
});
$('#bLegend').addEventListener('mouseleave', () => $$('#bMirror .mk').forEach((m) => m.classList.remove('is-hot')));

const search = $('#bTaggerSearch');
search.addEventListener('input', () => {
  tagger.query = search.value;
  tagger.active = 0;
  renderTaggerList();
});
search.addEventListener('keydown', (e) => {
  if (!tagger) return;
  const total = tagger.hits.length + 1;
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    e.preventDefault();
    tagger.active = (tagger.active + (e.key === 'ArrowDown' ? 1 : -1) + total) % total;
    renderTaggerList();
    return;
  }
  if (e.key === 'Enter') {
    e.preventDefault();
    pickMeaning(tagger.active < tagger.hits.length ? tagger.hits[tagger.active].type : '__new__');
    return;
  }
  if (!search.value && /^[1-9]$/.test(e.key) && Number(e.key) <= tagger.hits.length) {
    e.preventDefault();
    pickMeaning(tagger.hits[Number(e.key) - 1].type);
  }
});
$('#bTaggerList').addEventListener('mousedown', (e) => e.preventDefault()); // seçim ve odak yerinde kalsın
$('#bTaggerList').addEventListener('click', (e) => {
  const opt = e.target.closest('.topt');
  if (opt) pickMeaning(opt.dataset.type);
});
$('#bTaggerFoot').addEventListener('input', (e) => {
  if (e.target.id === 'bTaggerName' && tagger) {
    renameField(tagger.index, e.target.value);
    renderScript();
    renderLegend();
  }
});
$('#bTaggerFoot').addEventListener('change', (e) => {
  if (e.target.id === 'bTaggerName' && tagger) e.target.value = B.fields[tagger.index].name;
});
$('#bTaggerFoot').addEventListener('click', (e) => {
  if (!e.target.closest('[data-remove]') || !tagger) return;
  const i = tagger.index;
  closeTagger();
  removeField(i);
});
document.addEventListener('pointerdown', (e) => {
  if (tagger && !e.target.closest('#bTagger')) closeTagger({ restore: false });
}, true);

/* ── Olay bağlama: alan haritası ─────────────────────── */

const mapBoard = $('#bMapBoard');
const blockIndex = (el) => Number(el.closest('.fblock').dataset.i);

mapBoard.addEventListener('input', (e) => {
  if (!e.target.matches('.fname')) return;
  renameField(blockIndex(e.target), e.target.value);
});
mapBoard.addEventListener('change', (e) => {
  const i = blockIndex(e.target);
  if (e.target.matches('.fname')) {
    e.target.value = B.fields[i].name;
    e.target.closest('.fblock').dataset.name = B.fields[i].name;
    $(`#bMapSource .mk[data-i="${i}"]`)?.setAttribute('data-name', B.fields[i].name);
    return;
  }
  if (!e.target.matches('.fmeaning')) return;
  if (e.target.value === '__new__') { openMeaningForm(i, e.target); return; }
  setRowMeta(i, { type: e.target.value });
  markDirty();
  refreshBlock(i);
  refreshChrome();
});
mapBoard.addEventListener('click', (e) => {
  const btn = e.target.closest('[data-action]');
  if (!btn) return;
  const i = blockIndex(btn);
  setRowMeta(i, { action: btn.dataset.action });
  $$('[data-action]', btn.parentElement).forEach((b) => b.setAttribute('aria-pressed', String(b === btn)));
  markDirty();
  refreshBlock(i);
  refreshChrome();
});
$('#bMap').addEventListener('mouseover', (e) => {
  const el = e.target.closest('[data-i]');
  $$('#bMap .is-hot').forEach((x) => x.classList.remove('is-hot'));
  if (el && el.dataset.i !== undefined) linkHot(el.dataset.i, true);
  else $('#bMap').classList.remove('has-hot');
});
$('#bMap').addEventListener('mouseleave', () => {
  $$('#bMap .is-hot').forEach((x) => x.classList.remove('is-hot'));
  $('#bMap').classList.remove('has-hot');
});
new ResizeObserver(wiresLater).observe($('#bMap'));

/* ── Olay bağlama: yapı ──────────────────────────────── */

$('#bStructs').addEventListener('click', (e) => {
  const card = e.target.closest('[data-structure]');
  if (!card || card.disabled) return;
  chooseStructure(card.dataset.structure);
});
$('#bStructs').addEventListener('keydown', (e) => {
  const delta = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
  if (!delta) return;
  e.preventDefault();
  const order = ['delimited', 'fixed', 'single'].filter(structureAllowed);
  const next_ = order[(order.indexOf(B.structure) + delta + order.length) % order.length];
  chooseStructure(next_);
  $(`#bStructs [data-structure="${next_}"]`).focus();
});

function chooseStructure(structure) {
  if (structure === B.structure) return;
  B.structure = structure;
  B.structureChosen = true;
  B.composed = null;
  markDirty();
  renderStructure({ intro: true });
  build();
}

$('#bLoose').addEventListener('change', (e) => {
  B.anchor = !e.target.checked;
  markDirty();
  build();
});
$('#bToRegex').addEventListener('click', () => { if (B.composed?.regex) toRegexMode(B.composed.regex); });

/* ── Olay bağlama: regex ─────────────────────────────── */

$('#bRegex').addEventListener('input', () => {
  markDirty();
  B.sample = null;
  renderSample();
  scheduleRegex();
});
$('#bSample').addEventListener('click', generateSample);

/* ── Olay bağlama: deste ve uzlaşma ──────────────────── */

bindDrag();
$('#bYes').addEventListener('click', () => answer(true));
$('#bNo').addEventListener('click', () => answer(false));
$('#bUndo').addEventListener('click', undo);
$('#bStack').addEventListener('click', (e) => {
  const ask = e.target.closest('[data-ask]');
  if (ask) answerAsk(ask.dataset.ask);
});
$('#bOwnForm').addEventListener('submit', async (e) => {
  e.preventDefault();
  const line = $('#bOwn').value.replace(/\s+$/, '');
  if (!line.trim()) return;
  $('#bOwn').value = '';
  const [card] = addUserLines([line], { front: true });
  if (!card) return;
  // Yeni kart yanıtlanmamışların başına geçer; yığın baştan çizilir.
  B.deck = [card, ...B.deck.filter((c) => c !== card)];
  markDirty();
  await evaluateDeck();
  $$('#bStack .card').forEach((el) => el.remove());
  renderDeck({ intro: true });
});
$('#bAccord').addEventListener('click', (e) => {
  const act = e.target.closest('[data-accord]')?.dataset.accord;
  if (act === 'apply') applyProposal();
  if (act === 'brief' || act === 'brief-any') openBrief();
  if (act === 'more') moreCards();
});
['#bIgnoreCase', '#bMultiline'].forEach((id) => $(id).addEventListener('change', async () => {
  markDirty();
  B.proposal = null;
  if (B.step === 'test') { await evaluateDeck(); renderDeck(); }
}));

/* ── Olay bağlama: regex isteği ──────────────────────── */

$('#briefClose').addEventListener('click', closeBrief);
$('#briefAnon').addEventListener('change', renderBrief);
$('#briefCopy').addEventListener('click', copyBrief);
$('#briefDownload').addEventListener('click', downloadBrief);
$('#briefReply').addEventListener('input', onBriefReply);
$('#briefTry').addEventListener('click', tryBriefRegex);

/* ── Olay bağlama: ad ve kayıt ───────────────────────── */

$('#bName').addEventListener('input', () => { markDirty(); renderSummary(); refreshChrome(); });
$('#bName').addEventListener('change', (e) => { e.target.value = normalizeName(e.target.value); renderSummary(); });
$('#bDesc').addEventListener('input', markDirty);

document.addEventListener('typeschange', () => {
  renderRules();
  if (!wizardOpen) return;
  if (B.step === 'map') renderMap();
  if (B.step === 'example') renderLegend();
  if (B.step === 'save') renderSummary();
});

document.addEventListener('languagechange', () => {
  closeTypeForm($('#bTypeForm'));
  closeTypeForm($('#bMapTypeForm'));
  renderRules();
  if (!wizardOpen) return;
  $('#wizTitle').textContent = t(B.editing ? 'wizard.edit' : 'wizard.new');
  enterStep(B.step);
  refreshChrome();
  announce();
});
