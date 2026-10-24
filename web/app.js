'use strict';

const $  = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

// Tip etiketi isteğe bağlı (eski msk-1023845 biçimi de tanınır); gruplanan
// tiplerde sonda aile üyesi numarası bulunur: msk-cust-4821930-2.
const TOKEN_RE = /msk-(?:[a-z0-9_]+-)?\d{7,10}(?:-\d{1,6})?/g;
const FAMILY_RE = /^(msk-(?:[a-z0-9_]+-)?\d{7,10})-(\d{1,6})$/;
const SLUG_RE = /^msk-([a-z0-9_]+)-\d/;

// Bu boyutun üstünde canlı vurgu her tuşta yüzbinlerce karakterlik HTML kurar;
// tarayıcı takılır. Maskeleme yine çalışır, yalnızca ayna ve etiketler kapanır.
const LARGE_TEXT = 300_000;
// Bu kadar tespitin üstünde "yeni geleni mürekkeple" ayrımı yapılmaz; hepsi düz çizilir.
const DIFF_CAP = 2000;

// Yapılandırılmış kayıt alanlarına verilen anlamlar; geri kalan yerleşikler tespit tipidir.
const FIELD_MEANINGS = ['CUSTOMER', 'BANDWIDTH', 'SERVICE_TYPE', 'CIRCUIT_ID', 'SITE', 'TEXT', 'NUMBER'];
const NORMALIZERS = ['exact', 'lower', 'compact', 'text', 'company', 'number', 'digits', 'bandwidth', 'email_domain', 'ipv4_24'];

const state = {
  view: 'mask',
  stats: { vault: 0, rules: 0 },
  vault: { rows: [], total: 0, types: {} },
  vaultQuery: { q: '', types: new Set(), family: '' },
  rules: [],
  types: [],
  normalizers: NORMALIZERS,
  slugTypes: {},
  // Son maskelemenin token -> tip eşlemesi; çıktıyı renklendirmek için kasanın
  // tamamını çekmek gerekmesin.
  tokenTypes: {},
  lastMask: null,
  // Kullanıcının tespitler üzerinde yaptığı elle düzeltmeler. Konum değil değer
  // tutulur; böylece aynı değerin metindeki tüm geçişleri birlikte davranır.
  exclude: new Set(),
  manual: new Set(),
  // Son önizlemenin tespit anahtarları; yeni gelenler mürekkeple belirir.
  previewKeys: new Set(),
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

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

const icon = (id) => `<svg class="ic" aria-hidden="true"><use href="#${id}"/></svg>`;

function debounce(fn, ms) {
  let timer = null;
  const run = (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
  run.cancel = () => clearTimeout(timer);
  return run;
}

/* Gizli pencerede ya da depolama kapalıyken localStorage hata fırlatabilir. */
const prefs = {
  get(key) { try { return localStorage.getItem(`subrosa.${key}`); } catch { return null; } },
  set(key, value) { try { localStorage.setItem(`subrosa.${key}`, value); } catch { /* yok say */ } },
};

/** Sunucu dile bağımlı metin değil sabit kod döndürür (ör. "err.badRegex: …"). */
function errorText(code, status) {
  if (typeof code !== 'string' || !code.startsWith('err.')) return t('error.request', { status });
  const [key, ...rest] = code.split(': ');
  return rest.length ? `${t(key)}: ${rest.join(': ')}` : t(key);
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  });
  if (!res.ok) {
    let code = null;
    try { code = (await res.json()).detail; } catch { /* gövde JSON değil */ }
    throw new Error(errorText(code, res.status));
  }
  return res.status === 204 ? null : res.json();
}

const post = (path, body) => api(path, { method: 'POST', body: JSON.stringify(body) });

/* Sunucu ofsetleri Python kod noktasıdır, JS dizeleri UTF-16; emoji gibi BMP dışı
   karakterlerden sonra ikisi kayar. Dönüşümün bedeli yalnızca öyle bir metinde ödenir. */
function utf16At(text) {
  if (!/[\uD800-\uDFFF]/.test(text)) return (i) => i;
  const at = [0];
  for (const ch of text) at.push(at[at.length - 1] + ch.length);
  return (i) => at[i] ?? text.length;
}

/** Ters yön: JS (UTF-16) ofsetini sunucuya gidecek kod noktası ofsetine çevirir. */
const codePointAt = (text, i) => (/[\uD800-\uDFFF]/.test(text) ? [...text.slice(0, i)].length : i);

const TOAST_MAX = 3;

function toast(message, kind = 'ok') {
  const box = $('#toasts');
  while (box.children.length >= TOAST_MAX) box.firstElementChild.remove();
  const el = document.createElement('div');
  el.className = `toast ${kind}`;
  el.innerHTML = icon(kind === 'ok' ? 'i-check' : 'i-alert') + `<span>${esc(message)}</span>`;
  box.append(el);
  setTimeout(() => {
    el.classList.add('out');
    setTimeout(() => el.remove(), 200);
  }, 3200);
}

function confirmDialog(title, body, confirmLabel) {
  confirmLabel = confirmLabel || t('common.confirm');
  const opener = document.activeElement;
  return new Promise((resolve) => {
    const scrim = $('#scrim');
    $('#modalTitle').textContent = title;
    $('#modalBody').textContent = body;
    $('#modalConfirm').textContent = confirmLabel;
    scrim.hidden = false;
    $('#modalCancel').focus();

    const done = (value) => {
      scrim.hidden = true;
      $('#modalConfirm').onclick = null;
      $('#modalCancel').onclick = null;
      document.removeEventListener('keydown', onKey, true);
      opener?.focus?.({ preventScroll: true });
      resolve(value);
    };
    // Yakalama aşamasında dinlenir ki açık sihirbazın Esc'i de bu diyaloğa gelsin.
    // Tab iki düğme arasında döner; odak arkadaki görünmez denetimlere kaçmaz.
    const onKey = (e) => {
      if (e.key === 'Escape') { e.stopPropagation(); done(false); }
      if (e.key === 'Tab') {
        e.preventDefault();
        (document.activeElement === $('#modalCancel') ? $('#modalConfirm') : $('#modalCancel')).focus();
      }
    };

    $('#modalConfirm').onclick = () => done(true);
    $('#modalCancel').onclick = () => done(false);
    scrim.onclick = (e) => { if (e.target === scrim) done(false); };
    document.addEventListener('keydown', onKey, true);
  });
}

async function copyText(text, button) {
  if (!text.trim()) return;
  await navigator.clipboard.writeText(text);
  button.classList.add('is-ok');
  button.innerHTML = icon('i-check');
  setTimeout(() => {
    button.classList.remove('is-ok');
    button.innerHTML = icon('i-copy');
  }, 1300);
}

/* ── Tipler (anlamlar) ───────────────────────────────── */

async function loadTypes() {
  try {
    const data = await api('/api/types');
    state.types = data.types || [];
    state.normalizers = data.normalizers || NORMALIZERS;
  } catch { /* sunucu henüz desteklemiyorsa yerleşik etiketlerle devam */ }
  state.slugTypes = Object.fromEntries(state.types.map((ty) => [ty.slug, ty.type]));
  document.dispatchEvent(new CustomEvent('typeschange'));
}

const typeInfo = (type) => state.types.find((ty) => ty.type === type);

/** Kullanıcı etiketi > yerleşik tipin çevirisi > tip adı. */
function meaningLabel(type) {
  if (!type) return '';
  const label = typeInfo(type)?.label;
  if (label) return label;
  const key = `meaning.${type}`;
  const translated = t(key);
  return translated === key ? type : translated;
}

const defaultSlug = (type) =>
  (type || '').toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 16) || 'data';

const slugOf = (type) => typeInfo(type)?.slug || defaultSlug(type);

/* ── Görünüm yönlendirme ─────────────────────────────── */

/* Etkin sekmenin gül çubuğu tek bir öğedir; sekmeler arasında kayar. */
function moveNavBar() {
  const active = $('.nav-item.is-active');
  const bar = $('#navBar');
  if (!active || !bar) return;
  bar.style.transform = `translateX(${active.offsetLeft}px)`;
  bar.style.width = `${active.offsetWidth}px`;
}

/* Görünüm değişimi bir geçiş olarak çizilir: ana alan yer değiştirirken gül çubuğu yeni sekmeye
   kayar. Tarayıcı desteklemiyorsa ya da hareket azaltılmışsa doğrudan değişir. */
function showView(name) {
  const swap = () => swapView(name);
  const animated = document.startViewTransition && state.view && state.view !== name
    && !matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (animated) {
    const transition = document.startViewTransition(swap);
    transition.ready.catch(() => {}); // arka arkaya tıklamada atlanan geçiş hata sayılmaz
    return transition.updateCallbackDone;
  }
  swap();
  return Promise.resolve();
}

function swapView(name) {
  state.view = name;
  $$('.nav-item').forEach((b) => {
    b.classList.toggle('is-active', b.dataset.view === name);
    if (b.dataset.view === name) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
  });
  $$('.view').forEach((v) => v.classList.toggle('is-active', v.dataset.view === name));
  moveNavBar();
  if (name === 'mask') updateChipsOverflow();
  if (name === 'vault') { loadVault(); refreshCounts(); } // dışarıdan değişen kasa: rozet de tazelensin
  if (name === 'rules') { loadRules(); loadTypes(); }
  document.dispatchEvent(new CustomEvent('viewchange'));
}

/* ── Canlı tespit önizlemesi ─────────────────────────── */
/* Kullanıcı yazarken neyin yakalanacağını görsün: analiz-only uç noktası
   çağrılır, kasaya hiçbir şey yazılmaz. */

let previewTimer = null;
let previewSeq = 0;

/* Veri tipi renkleri.
 *
 * Sekiz ton; hepsi koyu kâğıt yüzeyine karşı doğrulandı: renk körlüğü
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

function hashOf(text) {
  let hash = 0;
  for (const ch of text) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0;
  return hash;
}

function typeColor(entityType) {
  return TYPE_COLORS[entityType] || FALLBACK_COLORS[hashOf(entityType || '') % FALLBACK_COLORS.length];
}

/* Yeni gelen tespitler mürekkeple belirir: önceki önizlemeyle konum+tip üzerinden
   karşılaştırılır; çok büyük metinde bu ayrım atlanır. */
function renderMirror(text, spans) {
  const at = utf16At(text);
  const diff = spans.length <= DIFF_CAP;
  const keys = new Set();
  let html = '';
  let cursor = 0;
  for (const s of spans) {
    const start = at(s.start);
    const end = at(s.end);
    const key = `${s.start}:${s.end}:${s.entity_type}`;
    keys.add(key);
    const fresh = diff && !state.previewKeys.has(key);
    html += esc(text.slice(cursor, start));
    html += `<mark class="${fresh ? 'is-new' : ''}" style="--c:${typeColor(s.entity_type)}">${esc(text.slice(start, end))}</mark>`;
    cursor = end;
  }
  html += esc(text.slice(cursor));
  state.previewKeys = diff ? keys : new Set();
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

/* İki alanı satır satır birlikte kaydırır. Maskeleme satırları korur ama genişlik değiştirir
   (bir token değerden kısa ya da uzun olabilir), bu yüzden bir satır iki yanda farklı sayıda
   görsel satıra sarılır. Oran ya da piksel işe yaramaz; bunun yerine üstteki mantıksal satır ve
   o satırın ne kadarının geçildiği iki yanda da ölçülür, karşı taraf aynı satırın aynı yerine getirilir. */
function linePane(scroller, { measure, ref = measure, before, watch, text }) {
  const pane = { scroller, dirty: true, nodes: [], starts: [0], key: null };
  const lineH = () => parseFloat(getComputedStyle(scroller).lineHeight) || 20;

  // Satır başlarının metindeki konumu ve metin düğümleri yalnızca içerik değişince yeniden çıkarılır.
  const index = () => {
    pane.el = measure();
    pane.nodes = [];
    let at = 0;
    let all = '';
    if (text) pane.el.textContent = text();
    const walk = document.createTreeWalker(pane.el, NodeFilter.SHOW_TEXT);
    for (let n = walk.nextNode(); n; n = walk.nextNode()) { pane.nodes.push({ n, at }); at += n.data.length; all += n.data; }
    pane.starts = [0];
    for (let k = all.indexOf('\n'); k >= 0; k = all.indexOf('\n', k + 1)) pane.starts.push(k + 1);
    pane.dirty = false;
  };
  if (watch) new MutationObserver(() => { pane.dirty = true; }).observe(watch, { childList: true, subtree: true, characterData: true });

  const nodeAt = (offset) => {
    const list = pane.nodes;
    if (!list.length) return null;
    let lo = 0;
    let hi = list.length - 1;
    while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (list[mid].at <= offset) lo = mid; else hi = mid - 1; }
    return { n: list[lo].n, o: Math.min(offset - list[lo].at, list[lo].n.data.length) };
  };

  // Satırın içerik içindeki dikey konumu (kaydırmadan bağımsız). İlk görsel satırın üstü.
  const rawY = (i) => {
    const p = nodeAt(pane.starts[i]);
    if (!p) return null;
    const r = document.createRange();
    r.setStart(p.n, p.o);
    r.setEnd(p.n, Math.min(p.o + 1, p.n.data.length));
    const rect = r.getClientRects()[0];
    if (!rect || (!rect.height && !rect.top)) return null;
    return rect.top - pane.refEl.getBoundingClientRect().top + pane.refEl.scrollTop;
  };
  pane.y = (i) => {
    let j = i;
    let y = rawY(j);
    while (y === null && j > 0) y = rawY(--j); // boş son satır gibi ölçülemeyenler öncekinden türetilir
    return (y ?? 0) + (i - j) * lineH();
  };
  pane.end = () => pane.refEl.scrollHeight;
  pane.prepare = () => {
    before?.();
    // Ölçü kopyası kullanan pane'de içerik ya da genişlik değişince yeniden dizilir.
    const key = text ? `${scroller.clientWidth}|${text()}` : scroller.clientWidth;
    if (pane.dirty || !pane.el || key !== pane.key) { index(); pane.key = key; }
    pane.refEl = ref();
  };
  return pane;
}

function syncLines(from, to) {
  from.prepare();
  to.prepare();
  const top = from.scroller.scrollTop;
  const maxFrom = from.scroller.scrollHeight - from.scroller.clientHeight;
  const maxTo = to.scroller.scrollHeight - to.scroller.clientHeight;
  if (maxFrom <= 0 || maxTo <= 0) return null;

  let target;
  if (top >= maxFrom - 1) target = maxTo; // sonuna inen, karşıyı da sonuna indirir
  else if (top <= from.y(0)) target = top; // ilk satırın üstündeki boşluk iki yanda aynıdır
  else {
    const nFrom = from.starts.length;
    const nTo = to.starts.length;
    let lo = 0;
    let hi = nFrom - 1;
    while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (from.y(mid) <= top + 1) lo = mid; else hi = mid - 1; }
    const y0 = from.y(lo);
    const y1 = lo + 1 < nFrom ? from.y(lo + 1) : from.end();
    const done = y1 > y0 ? Math.min(1, (top - y0) / (y1 - y0)) : 0; // satırın ne kadarı geçildi
    // Satır sayıları aynıysa satır numarası eşleşir; ayrışmışsa (satıra yayılan bir eşleşme) oranla yaklaşılır.
    const j = nFrom === nTo ? lo : Math.round((lo * (nTo - 1)) / Math.max(1, nFrom - 1));
    const t0 = to.y(j);
    const t1 = j + 1 < nTo ? to.y(j + 1) : to.end();
    target = t0 + done * (t1 - t0);
  }
  return Math.max(0, Math.min(maxTo, Math.round(target)));
}

function linkScroll(a, b) {
  const follow = (from, to) => {
    from.scroller.addEventListener('scroll', () => {
      if (from.scroller._echo) { from.scroller._echo = false; return; }
      const target = syncLines(from, to);
      const el = to.scroller;
      if (target === null || Math.abs(el.scrollTop - target) < 1) return;
      const was = el.scrollTop;
      el._echo = true; // kendi ürettiğimiz kaydırma olayı geri dönmesin
      el.scrollTop = target;
      if (el.scrollTop === was) el._echo = false;
    }, { passive: true });
  };
  follow(a, b);
  follow(b, a);
}

/* Maskele: girdinin metni aynada (#maskMirror) çizilir, çıktı kendi kutusunda. */
const maskOut = $('#maskOutput');
linkScroll(
  linePane($('#maskInput'), { measure: () => $('#maskMirror'), before: syncMirrorScroll, watch: $('#maskMirror') }),
  linePane(maskOut, { measure: () => maskOut.querySelector('.out-text') || maskOut, ref: () => maskOut, watch: maskOut }),
);

/* Geri dönüştür: girdi düz bir textarea; ölçmek için aynı biçimde dizilen görünmez bir kopya kullanılır. */
const ghost = document.createElement('div');
ghost.setAttribute('aria-hidden', 'true');
document.body.append(ghost);
const restoreIn = $('#restoreInput');
const restoreOut = $('#restoreOutput');
linkScroll(
  linePane(restoreIn, {
    measure: () => ghost,
    before: () => {
      const cs = getComputedStyle(restoreIn);
      ghost.style.cssText = `position:fixed;left:-99999px;top:0;visibility:hidden;pointer-events:none;overflow:hidden;box-sizing:border-box;`
        + `white-space:pre-wrap;word-break:break-word;width:${restoreIn.clientWidth}px;padding:${cs.padding};font:${cs.font};letter-spacing:${cs.letterSpacing};tab-size:${cs.tabSize}`;
    },
    text: () => restoreIn.value,
  }),
  linePane(restoreOut, { measure: () => restoreOut, watch: restoreOut }),
);

function setLive(cls, text) {
  $('#livePreview').className = cls;
  $('#liveText').textContent = text;
}

async function runPreview() {
  const text = $('#maskInput').value;
  const large = text.length > LARGE_TEXT;
  $('#maskEditor').classList.toggle('is-plain', large);

  if (!text.trim() || large) {
    $('#maskMirror').textContent = '';
    $('#previewChips').innerHTML = '';
    state.previewKeys = new Set();
    updateChipsOverflow();
    setLive('live', large ? t('mask.largeText') : '—');
    return;
  }

  const seq = ++previewSeq;
  $('#livePreview').classList.add('is-busy');

  // Metinde artık bulunmayan elle işaretlemeler birikmesin.
  for (const value of [...state.manual]) if (!text.includes(value)) state.manual.delete(value);
  for (const value of [...state.exclude]) if (!text.includes(value)) state.exclude.delete(value);

  try {
    const { spans } = await post('/api/preview', maskPayload(text));
    if (seq !== previewSeq) return; // daha yeni bir istek var, bu sonucu at

    renderMirror(text, spans);
    renderPreviewChips(spans);
    setLive(spans.length ? 'live is-hot' : 'live',
      spans.length ? t('mask.liveFields', { n: spans.length }) : t('mask.liveClean'));
  } catch {
    if (seq === previewSeq) setLive('live', '—');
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
    ><i class="dot"></i><span class="type">${esc(info.type)}</span><em>${esc(short(value))}</em>${info.count > 1 ? `<b>${info.count}</b>` : ''}</button>`;
  });

  const excluded = [...state.exclude].map((value) =>
    `<button class="chip is-off" data-chip="${esc(value)}" title="${esc(t('mask.chipRestore'))}"
    ><em>${esc(short(value))}</em></button>`);

  $('#previewChips').innerHTML = [...detected, ...excluded].join('');
  updateChipsOverflow();
}

/* Uzun metinde yüzlerce etiket çıkabilir; iki satırdan fazlası katlanır, "+N" açar. */
function updateChipsOverflow() {
  const foot = $('#maskFoot');
  const chips = $('#previewChips');
  const more = $('#chipsMore');
  if (!chips.offsetParent) return; // görünüm gizliyken ölçüm sıfır çıkar; görünür olunca yeniden hesaplanır
  const open = foot.classList.contains('is-open');
  const top = chips.offsetTop;
  const hiddenCount = open ? 0 : [...chips.children].filter((c) => c.offsetTop - top >= 60).length;
  more.hidden = !open && hiddenCount === 0;
  more.textContent = open ? t('mask.chipsLess') : t('mask.chipsMore', { n: hiddenCount });
}

function schedulePreview() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(runPreview, 350);
}

/* ── Token gösterimi ─────────────────────────────────── */

function tokenType(token) {
  const slug = SLUG_RE.exec(token)?.[1];
  return state.tokenTypes[token] || (slug && state.slugTypes[slug]) || '';
}

// Aynı gövdeyi paylaşan token'lar aynı alt çizgi rengini alır: okuyan kişi
// orijinali görmeden "aynı kök" ilişkisini fark etsin.
const stemColor = (stem) => `hsl(${hashOf(stem) % 360} 72% 66%)`;

function tokenHTML(token, index = 0) {
  const type = tokenType(token);
  const style = (type ? `--c:${typeColor(type)};` : '') + `--i:${Math.min(index, 24)}`;
  const family = FAMILY_RE.exec(token);
  if (!family) return `<span class="tok" style="${style}">${token}</span>`;
  const [, stem, member] = family;
  return `<span class="tok tok-fam" data-stem="${stem}" style="${style};--stem:${stemColor(stem)}"`
    + ` title="${esc(t('token.family', { stem }))}">${stem}<b class="tok-member">-${member}</b></span>`;
}

/** Metni kaçışlar ve içindeki token'ları tek geçişte renkli rozetlere çevirir. */
function highlightTokens(text) {
  let i = 0;
  return esc(text).replace(TOKEN_RE, (token) => tokenHTML(token, i++));
}

/* Bir aile token'ının üzerine gelince aynı gövdeli tüm token'lar belirginleşir,
   diğerleri hafifçe geri çekilir. */
function bindFamilyHover(container) {
  const mark = (e, on) => {
    const tok = e.target.closest?.('.tok-fam');
    if (!tok) return;
    container.classList.toggle('has-kin', on);
    $$(`.tok-fam[data-stem="${tok.dataset.stem}"]`, container).forEach((el) => el.classList.toggle('is-kin', on));
  };
  container.addEventListener('mouseover', (e) => mark(e, true));
  container.addEventListener('mouseout', (e) => mark(e, false));
}

/* ── Maskele ─────────────────────────────────────────── */

let maskSeq = 0;

/* Maskeleme tamamlanınca çıktı panelini bir gül kıl çizgisi süpürür; token'lar
   ardında hafif bir küçülmeyle yerine oturur. */
function renderMaskOutput({ sweep = false } = {}) {
  const out = $('#maskOutput');
  const last = state.lastMask;
  if (!last) { out.innerHTML = ''; out.classList.remove('is-sweep'); $('#maskStats').innerHTML = ''; return; }
  out.innerHTML = `<div class="out-text">${highlightTokens(last.masked)}</div>`
    + (last.legend ? `<div class="out-legend">${highlightTokens(last.legend)}</div>` : '');
  const entries = Object.entries(last.stats || {});
  $('#maskStats').innerHTML = entries.length
    ? entries.map(([type, n]) =>
        `<span class="chip" style="--chip: ${typeColor(type)}"><i class="dot"></i><span class="type">${esc(type)}</span><b>${n}</b></span>`).join('')
    : `<span class="faint">${esc(t('mask.noDetection'))}</span>`;
  out.classList.remove('is-sweep');
  if (sweep) {
    void out.offsetWidth;
    out.classList.add('is-sweep');
    const stop = (e) => { if (e.target === out) { out.classList.remove('is-sweep'); out.removeEventListener('animationend', stop); } };
    out.addEventListener('animationend', stop);
  }
}

/** Kopyalanan metin, ekrandakiyle aynı: maskeli metin + varsa benzerlik notu. */
const maskCopyText = () => {
  const last = state.lastMask;
  if (!last) return '';
  return last.legend ? `${last.masked.replace(/\n*$/, '')}\n\n${last.legend}` : last.masked;
};

/** @param {{silent?: boolean}} options  silent: kendiliğinden çalışan turlarda bildirim gösterme */
async function runMask({ silent = false } = {}) {
  const text = $('#maskInput').value;
  if (!text.trim()) {
    state.lastMask = null;
    renderMaskOutput();
    return;
  }

  const seq = ++maskSeq;
  try {
    const res = await post('/api/mask', { ...maskPayload(text), relations: $('#relToggle').checked });
    if (seq !== maskSeq) return; // daha yeni bir istek var, bu sonucu at

    state.tokenTypes = res.tokens || {};
    const changed = res.masked !== state.lastMask?.masked;
    state.lastMask = { masked: res.masked, legend: res.legend || '', stats: res.stats || {} };
    renderMaskOutput({ sweep: changed });
    refreshCounts();

    const total = Object.values(res.stats || {}).reduce((sum, n) => sum + n, 0);
    if (total && !silent) toast(t('toast.masked', { n: total }));
  } catch (err) {
    if (!silent) toast(err.message, 'bad');
  }
}

/* ── Geri dönüştür ───────────────────────────────────── */

let restoreSeq = 0;

/** Sunucunun verdiği aralıklarla tek geçişte vurgular; aralık dışında kalan
 *  token'lar kasada bulunamamıştır ve içi boş, kesikli bir rozetle gösterilir. */
function restoredHTML(text, ranges) {
  const at = utf16At(text);
  const missing = (chunk) => esc(chunk).replace(TOKEN_RE, (token) => `<span class="tok is-missing">${token}</span>`);
  let html = '';
  let cursor = 0;
  for (const range of [...ranges].sort((a, b) => a.start - b.start)) {
    const start = at(range.start);
    const end = at(range.end);
    if (start < cursor) continue;
    html += missing(text.slice(cursor, start)) + `<span class="tok-restored">${esc(text.slice(start, end))}</span>`;
    cursor = end;
  }
  return html + missing(text.slice(cursor));
}

async function runRestore({ silent = false } = {}) {
  const text = $('#restoreInput').value;
  if (!text.trim()) {
    $('#restoreOutput').innerHTML = '';
    $('#restoreMeta').innerHTML = '';
    return;
  }

  const seq = ++restoreSeq;
  try {
    const { text: restored, restored: ranges = [], unresolved = 0 } = await post('/api/unmask', { text });
    if (seq !== restoreSeq) return;

    $('#restoreOutput').innerHTML = restoredHTML(restored, ranges);
    const resolved = ranges.length;
    $('#restoreMeta').innerHTML = `<span class="chip is-ok"><i class="dot"></i>${esc(t('restore.chipResolved', { n: resolved }))}</span>`
      + (unresolved ? `<span class="chip is-warn"><i class="dot"></i>${esc(t('restore.chipMissing', { n: unresolved }))}</span>` : '');

    if (!silent) {
      if (unresolved) toast(t('toast.tokensMissing', { n: unresolved }), 'bad');
      else if (resolved) toast(t('toast.tokensResolved', { n: resolved }));
    }
  } catch (err) {
    if (!silent) toast(err.message, 'bad');
  }
}

/* ── Kasa ────────────────────────────────────────────── */
/* Arama, filtre ve sayfalama sunucuda: kasa milyonlarca satıra çıkabilir. */

const VAULT_PAGE = 200;
let vaultSeq = 0;

function vaultParams(offset) {
  const q = state.vaultQuery;
  const params = new URLSearchParams({ limit: VAULT_PAGE, offset });
  if (q.q) params.set('q', q.q);
  if (q.family) params.set('family', q.family);
  q.types.forEach((type) => params.append('type', type));
  return params;
}

async function loadVault({ append = false } = {}) {
  const seq = ++vaultSeq;
  try {
    const data = await api(`/api/lookup?${vaultParams(append ? state.vault.rows.length : 0)}`);
    if (seq !== vaultSeq) return;
    state.vault = {
      rows: append ? [...state.vault.rows, ...data.rows] : data.rows,
      total: data.total ?? data.rows.length,
      types: data.types || {},
    };
    renderVault();
  } catch (err) {
    if (seq === vaultSeq) toast(err.message, 'bad');
  }
}

const familyOf = (row) => row.family || FAMILY_RE.exec(row.token)?.[1] || '';

function renderVaultFilters() {
  const q = state.vaultQuery;
  const counts = { ...state.vault.types };
  q.types.forEach((type) => { counts[type] ??= 0; });
  const chips = Object.keys(counts).sort().map((type) => {
    const on = q.types.has(type);
    return `<button class="filter ${on ? 'is-on' : ''}" data-type="${esc(type)}" aria-pressed="${on}">${esc(type)} <b>${counts[type]}</b></button>`;
  });
  if (q.family) {
    chips.unshift(`<button class="filter is-on" data-family-clear title="${esc(t('vault.familyClear'))}">`
      + `${esc(t('vault.colFamily'))}: ${esc(q.family)} ${icon('i-close')}</button>`);
  }
  $('#vaultFilters').innerHTML = chips.join('');
}

function renderVault() {
  const { rows, total } = state.vault;
  const q = state.vaultQuery;
  const filtered = Boolean(q.q || q.family || q.types.size);
  renderVaultFilters();

  $('#vaultBody').innerHTML = rows.map((r) => {
    const family = familyOf(r);
    return `
    <tr>
      <td class="cell-token">${tokenHTML(r.token)}</td>
      <td><span class="tag"><i class="dot" style="--c:${typeColor(r.entity_type)}"></i>${esc(r.entity_type)}</span></td>
      <td>${family ? `<button class="fam" data-family="${esc(family)}" title="${esc(t('vault.familyFilter'))}">${esc(family)}</button>` : '<span class="faint">—</span>'}</td>
      <td class="cell-value">${esc(r.original_value)}</td>
      <td class="cell-time">${esc((r.created_at || '').replace('T', ' ').slice(0, 19))}</td>
      <td>
        <div class="row-actions">
          <button class="icon-btn" data-copy="${esc(r.token)}" title="${esc(t('vault.copyToken'))}" aria-label="${esc(t('vault.copyToken'))}">${icon('i-copy')}</button>
          <button class="icon-btn" data-drop="${esc(r.token)}" title="${esc(t('vault.deleteEntry'))}" aria-label="${esc(t('vault.deleteEntry'))}">${icon('i-trash')}</button>
        </div>
      </td>
    </tr>`;
  }).join('');

  $('#vaultEmpty').hidden = rows.length > 0;
  $('#vaultEmptyTitle').textContent = t(filtered ? 'vault.noMatch' : 'vault.empty');
  $('#vaultEmptyHint').textContent = t(filtered ? 'vault.noMatchHint' : 'vault.emptyHint');
  $('#vaultFoot').innerHTML = total
    ? `<span>${esc(t('vault.showing', { shown: rows.length, total }))}</span>`
      + (rows.length < total ? `<button class="btn-mini" id="vaultMore">${esc(t('common.more'))}</button>` : '')
    : '';
}

const scheduleVault = debounce(() => loadVault(), 200);

/* ── Kural dosyası içe aktarma ───────────────────────── */

async function importRules(file) {
  try {
    const parsed = JSON.parse(await file.text());
    // İki biçim kabul edilir: düz kural listesi ya da {rules, types} (sürüm 2).
    const rules = Array.isArray(parsed) ? parsed : parsed?.rules;
    if (!Array.isArray(rules)) throw new Error(t('toast.badRuleFile'));

    const mode = state.rules.length
      ? (await confirmDialog(
          t('dialog.importMode'),
          t('dialog.importModeBody', { n: rules.length, existing: state.rules.length }),
          t('dialog.importOverwrite')) ? 'replace' : 'merge')
      : 'merge';

    const { count } = await post('/api/rules/import', { definitions: parsed, mode });
    toast(t('toast.rulesImported', { n: count }));
    loadRules();
    loadTypes();
  } catch (err) {
    toast(err.message, 'bad');
  }
}

/* ── Sayaçlar ────────────────────────────────────────── */

function setCount(sel, value) {
  const el = $(sel);
  const text = String(value);
  el.classList.toggle('is-zero', !Number(value));
  if (el.textContent === text) return;
  el.textContent = text;
  el.classList.remove('is-bump');
  void el.offsetWidth;
  el.classList.add('is-bump');
}

async function refreshCounts() {
  try {
    state.stats = await api('/api/stats');
    setCount('#navVaultCount', state.stats.vault);
    setCount('#navRulesCount', state.stats.rules);
  } catch { /* sayaçlar yalnızca bilgi amaçlı */ }
}

/* ── Olay bağlama ────────────────────────────────────── */

$$('.nav-item').forEach((b) => b.addEventListener('click', () => showView(b.dataset.view)));
addEventListener('resize', moveNavBar);

$('#copyMasked').addEventListener('click', (e) => copyText(maskCopyText(), e.currentTarget));
$('#copyRestored').addEventListener('click', (e) => copyText($('#restoreOutput').textContent, e.currentTarget));

$$('[data-clear]').forEach((b) => b.addEventListener('click', () => {
  const input = $(`#${b.dataset.clear}`);
  input.value = '';
  input.dispatchEvent(new Event('input'));
  input.focus();
}));

$('#chipsMore').addEventListener('click', () => {
  $('#maskFoot').classList.toggle('is-open');
  updateChipsOverflow();
});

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

$('#relToggle').addEventListener('change', (e) => {
  prefs.set('relations', e.target.checked ? '1' : '0');
  runMask({ silent: true });
});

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

$('#vaultBody').addEventListener('click', async (e) => {
  const familyBtn = e.target.closest('[data-family]');
  if (familyBtn) {
    state.vaultQuery.family = familyBtn.dataset.family;
    loadVault();
    return;
  }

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
  try {
    await api(`/api/lookup/entry/${encodeURIComponent(token)}`, { method: 'DELETE' });
    toast(t('toast.entryDeleted'));
    loadVault();
    refreshCounts();
  } catch (err) {
    toast(err.message, 'bad');
  }
});

$('#restoreInput').addEventListener('input', (e) => {
  const n = (e.target.value.match(TOKEN_RE) || []).length;
  $('#restoreInputMeta').textContent = t('restore.tokensFound', { n });
});

$('#vaultSearch').addEventListener('input', (e) => {
  state.vaultQuery.q = e.target.value.trim();
  scheduleVault();
});

$('#vaultFilters').addEventListener('click', (e) => {
  const q = state.vaultQuery;
  if (e.target.closest('[data-family-clear]')) {
    q.family = '';
    loadVault();
    return;
  }
  const btn = e.target.closest('[data-type]');
  if (!btn) return;
  const type = btn.dataset.type;
  q.types.has(type) ? q.types.delete(type) : q.types.add(type);
  loadVault();
});

$('#vaultFoot').addEventListener('click', (e) => {
  if (e.target.closest('#vaultMore')) loadVault({ append: true });
});

$('#clearVault').addEventListener('click', async () => {
  await refreshCounts();
  if (!state.stats.vault) { toast(t('toast.vaultEmpty'), 'bad'); return; }
  const ok = await confirmDialog(
    t('dialog.clearVault'),
    t('dialog.clearVaultBody', { n: state.stats.vault }),
    t('dialog.clearVaultConfirm'));
  if (!ok) return;
  try {
    await api('/api/lookup', { method: 'DELETE' });
    state.vaultQuery = { q: '', types: new Set(), family: '' };
    $('#vaultSearch').value = '';
    toast(t('toast.vaultCleared'));
    loadVault();
    refreshCounts();
  } catch (err) {
    toast(err.message, 'bad');
  }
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
    if (state.view === 'rules') return; // sihirbaz kendi "İleri"sini bağlar
    e.preventDefault();
    if (state.view === 'mask') runMask();
    if (state.view === 'restore') runRestore();
    if (state.view === 'compare') runCompare();
  }
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault();
    showView('vault').then(() => {
      $('#vaultSearch').focus();
      $('#vaultSearch').select();
    });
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

/* Metinde bir şey seçiliyken düğme belirir; tıklanınca o değer elle eklenir. */
function refreshSelectionButton() {
  const input = $('#maskInput');
  const selected = input.value.slice(input.selectionStart, input.selectionEnd).trim();
  $('#addSelection').hidden = selected.length < 2;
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

bindFamilyHover($('#maskOutput'));

/* ── Dil ─────────────────────────────────────────────── */

function renderLangSwitcher() {
  $('#langs').innerHTML = availableLanguages()
    .map((l) => `<button class="lang ${l.code === getLang() ? 'is-on' : ''}" data-lang="${l.code}" aria-pressed="${l.code === getLang()}">${esc(l.label)}</button>`)
    .join('');
}

$('#langs').addEventListener('click', (e) => {
  const btn = e.target.closest('[data-lang]');
  if (btn) setLanguage(btn.dataset.lang);
});

/* Dil değişince statik metinler i18n tarafından yenilenir; JS ile üretilen
   içerikleri burada yeniden çiziyoruz. Diğer betikler kendi bölümlerini çizer. */
document.addEventListener('languagechange', () => {
  renderLangSwitcher();
  applyModifierKeyLabels();
  applyDropLabel();
  renderVault();
  renderMaskOutput();
  runPreview();
  updateChipsOverflow();
  $('#restoreInput').dispatchEvent(new Event('input'));
  moveNavBar();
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
$('#relToggle').checked = prefs.get('relations') === '1';
$('#restoreInputMeta').textContent = t('restore.tokensFound', { n: 0 });
moveNavBar();

// Kural ve tip yükleyicileri sonraki betiklerde tanımlı; hepsi yüklenince başlat.
document.addEventListener('DOMContentLoaded', () => {
  refreshCounts();
  loadTypes();
  loadRules();
  moveNavBar();
});
