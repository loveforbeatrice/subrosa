'use strict';

/* ── Deneme destesi ve regex isteği ──────────────────────
   DOM'a dokunmayan yardımcılar. Örnek satırın alanlarından, aynı biçimde ama
   başka değerler taşıyan satırlar üretilir; her satır neyi sınadığını (probe)
   ve alanlarının gerçek değerini bilir, kartın puanı da buradan çıkar.
   Aynı parçalar (değerler + aradaki metin) anonimleştirmede de kullanılır:
   yapay zekâya giden belgede gerçek değer yerine biçimi aynı uydurma değer durur. */

function seeded(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6D2B79F5) >>> 0;
    let x = Math.imul(a ^ (a >>> 15), a | 1);
    x ^= x + Math.imul(x ^ (x >>> 7), x | 61);
    return ((x ^ (x >>> 14)) >>> 0) / 4294967296;
  };
}

const pick = (rng, list) => list[Math.floor(rng() * list.length)];

/* Yalnızca ikinci el veri gibi duran, gerçek bir kuruma ya da kişiye işaret etmeyen değerler. */
const VALUE_POOLS = {
  CUSTOMER: [
    'Kuzey Lojistik A.Ş.', 'Ardıç Enerji Ltd. Şti.', 'Selvi Yazılım Teknolojileri', 'Toros Tarım Ürünleri A.Ş.',
    'Liman Depolama Hizmetleri', 'Doruk Sağlık Hizmetleri A.Ş.', 'Yaprak Ambalaj San. Tic.', 'Çınar Mühendislik',
  ],
  PERSON: ['Ayşe Demir', 'Mehmet Kaya', 'Elif Şahin', 'Can Yıldız', 'Zeynep Arslan', 'Murat Çelik'],
  SERVICE_TYPE: ['METRO_ETHERNET', 'IP_TRANSIT', 'MPLS_VPN', 'DARK_FIBER', 'INTERNET_ACCESS', 'SD_WAN'],
  SITE: ['Ümraniye', 'Çankaya', 'Bayraklı', 'Nilüfer', 'Gebze', 'Muratpaşa', 'Tepebaşı', 'Kocasinan'],
  EMAIL_LOCAL: ['operasyon', 'destek', 'noc', 'fatura', 'teknik'],
  EMAIL_DOMAIN: ['kuzeylojistik.com.tr', 'ardicenerji.com', 'selviyazilim.com.tr', 'doruksaglik.com'],
};
VALUE_POOLS.LOCATION = VALUE_POOLS.SITE;
const BANDWIDTH_STEPS = ['10', '20', '50', '100', '200', '500', '1', '2', '5', '10'];
const VOWEL = /[aeıioöuüAEIİOÖUÜ]/;

function caseLike(sample, value) {
  if (!/\p{L}/u.test(sample)) return value;
  if (sample === sample.toLocaleUpperCase('tr')) return value.toLocaleUpperCase('tr');
  if (sample === sample.toLocaleLowerCase('tr')) return value.toLocaleLowerCase('tr');
  return value;
}

/** Harf harfe, rakam rakama, sesli sesliye karşılık gelir; uzunluk ve noktalama korunur. */
function scramble(value, rng) {
  let first = true;
  return value.replace(/\p{L}|\d/gu, (ch) => {
    if (/\d/.test(ch)) {
      const lead = first && ch !== '0';
      first = false;
      return String(lead ? 1 + Math.floor(rng() * 9) : Math.floor(rng() * 10));
    }
    first = false;
    const out = pick(rng, VOWEL.test(ch) ? 'aeiou' : 'bcdfghklmnprstvyz');
    return ch === ch.toLocaleLowerCase('tr') ? out : out.toUpperCase(); // kodlarda İ değil I
  });
}

function stretch(value, rng, size) {
  if (!size) return scramble(value, rng);
  const runs = [...value.matchAll(/\d+|\p{L}+/gu)];
  if (!runs.length) return value;
  const run = runs.reduce((a, b) => (b[0].length >= a[0].length ? b : a));
  const at = run.index + run[0].length;
  if (size > 0) {
    const extra = /\d/.test(run[0]) ? '00' : run[0].slice(0, 2);
    return scramble(value.slice(0, at) + extra + value.slice(at), rng);
  }
  const keep = Math.max(1, Math.ceil(run[0].length / 2));
  return scramble(value.slice(0, run.index + keep) + value.slice(at), rng);
}

/**
 * Aynı anlamı ve biçimi taşıyan başka bir değer.
 * @param {number} size 0: benzer uzunluk, 1: belirgin uzun, -1: belirgin kısa
 * @param {{maxLen?: number, force?: boolean}} opts  maxLen: sabit genişlikte sütuna sığsın;
 *        force: anlamı bilinmeyen kelimeler de değişsin (anonimleştirme)
 */
function synthValue(value, type, rng, size = 0, { maxLen = 0, force = false } = {}) {
  const fits = (v) => !maxLen || v.length <= maxLen;
  const pool = VALUE_POOLS[type];
  if (pool) {
    const ok = pool.filter((v) => v !== value && fits(v)
      && (size > 0 ? v.length > value.length + 3 : size < 0 ? v.length < value.length : true));
    const any = pool.filter((v) => v !== value && fits(v));
    if (ok.length || any.length) return caseLike(value, pick(rng, ok.length ? ok : any));
  }
  if (type === 'BANDWIDTH') {
    const m = /^(\d+(?:[.,]\d+)?)(\s*)(.*)$/.exec(value);
    if (m) {
      const all = BANDWIDTH_STEPS.filter((n) => n !== m[1] && fits(n + m[2] + m[3]));
      const steps = all.filter((n) => (size > 0 ? n.length > m[1].length : size < 0 ? n.length < m[1].length : true));
      if (all.length) return pick(rng, steps.length ? steps : all) + m[2] + m[3];
    }
  }
  if (type === 'IP_ADDRESS' && !maxLen) {
    const n = (lo, hi) => lo + Math.floor(rng() * (hi - lo + 1));
    return `10.${n(0, 255)}.${n(0, 255)}.${n(1, 254)}`;
  }
  if (type === 'EMAIL_ADDRESS' && !maxLen) return `${pick(rng, VALUE_POOLS.EMAIL_LOCAL)}@${pick(rng, VALUE_POOLS.EMAIL_DOMAIN)}`;
  // Anlamı bilinmeyen düz kelimeler uydurulmaz (anlamsız kelime üretmektense örneğinkini korur);
  // rakam taşıyan kodlar ise biçimi korunarak değişir.
  if (!force && !/\d/.test(value)) return value;
  return maxLen ? scramble(value, rng) : stretch(value, rng, size);
}

/* ── Satır parçaları ────────────────────────────────────
   Bir satır = gaps[0] + values[0] + gaps[1] + … + values[n-1] + gaps[n].
   Sabit genişlikte değerler sütun genişliğine (pads) tamamlanır. */

function joinParts({ gaps, values, pads }) {
  let line = gaps[0] || '';
  values.forEach((v, i) => {
    line += pads?.[i] ? v.padEnd(pads[i]) : v;
    line += gaps[i + 1] || '';
  });
  return line;
}

/** Örnek satırı parçalarına ayırır; alanlar başlangıca göre sıralı ve çakışmasız olmalı. */
function splitParts(line, fields) {
  const gaps = [];
  let cursor = 0;
  for (const f of fields) {
    gaps.push(line.slice(cursor, f.start));
    cursor = f.end;
  }
  gaps.push(line.slice(cursor));
  return { gaps, values: fields.map((f) => line.slice(f.start, f.end)) };
}

/** Sabit genişlikte her sütun, sağındaki dolguyu da kapsar (sunucudaki _compose_fixed ile aynı). */
function fixedParts(line, fields) {
  const gaps = [line.slice(0, fields[0]?.start ?? line.length)];
  const pads = [];
  fields.forEach((f, i) => {
    const limit = fields[i + 1]?.start ?? line.length;
    let end = f.end;
    while (end < limit && line[end] === ' ') end++;
    pads.push(i + 1 === fields.length && !line.slice(end).trim() ? 0 : end - f.start);
    gaps.push(line.slice(end, limit));
  });
  return { gaps, values: fields.map((f) => line.slice(f.start, f.end)), pads };
}

/** Ayraç olarak kullanılan işaretler (harf, rakam ve boşluk dışındaki karakterler). */
function delimitersOf(gaps) {
  const marks = new Set();
  gaps.slice(1, -1).forEach((g) => {
    const core = g.replace(/[^\S\t]+/g, '');
    if (core === '\t') marks.add('\t');
    else for (const ch of core) if (!/[\p{L}\p{N}]/u.test(ch)) marks.add(ch);
  });
  return [...marks];
}

const ALT_DELIMITER = { '|': ';', ';': '|', ',': ';', '\t': ';', '/': '|', '-': '|', ':': '|' };

/**
 * Deneme destesi: her kart {probe, line, gaps, values, names, pads?, focus?}.
 * @param {{line: string, fields: {name, start, end, type}[], structure: 'delimited'|'fixed'|'single',
 *          seed?: number, sentence?: [string, string]}} spec  sentence: tek değeri saran cümle
 */
function buildDeck({ line, fields, structure, seed = 1, sentence = ['', ''] }) {
  const rng = seeded(seed * 7919 + line.length);
  const fixed = structure === 'fixed';
  const base = fixed ? fixedParts(line, fields) : splitParts(line, fields);
  const names = fields.map((f) => f.name);
  const types = fields.map((f) => f.type);
  const cards = [];
  const seen = new Set([line]);
  const add = (probe, parts, focus) => {
    const card = { probe, names, ...base, ...parts };
    card.line = joinParts(card);
    if (!card.line.trim() || seen.has(card.line)) return;
    seen.add(card.line);
    cards.push(focus === undefined ? card : { ...card, focus });
  };
  const synthAll = (size = () => 0) => base.values.map((v, i) =>
    synthValue(v, types[i], rng, size(i), { maxLen: fixed ? (base.pads[i] || v.length + 8) : 0 }));
  // Ayraç oyunları yalnızca aradaki metin salt işaretten oluşuyorsa anlamlıdır ("durum:" gibi kalıp kelimede değil).
  const pureGaps = base.gaps.slice(1, -1).every((g) => !/[\p{L}\p{N}]/u.test(g));
  const masked = (i) => fields[i].type !== 'BANDWIDTH' && fields[i].type !== 'SERVICE_TYPE';

  if (structure === 'single') {
    const value = base.values[0];
    const other = synthValue(value, types[0], rng);
    add('shape', { values: [other] });
    add('sentence', { values: [synthValue(value, types[0], rng)], gaps: [base.gaps[0] + sentence[0], sentence[1] + base.gaps[1]] });
    add('length', { values: [synthValue(value, types[0], rng, 1)] });
    if (value.length > 3) add('partial', { values: [other.slice(0, -2)] });
    add('glued', { values: [synthValue(value, types[0], rng)], gaps: [base.gaps[0] + 'X', 'Y' + base.gaps[1]] });
    add('punct', { values: [synthValue(value, types[0], rng)], gaps: [base.gaps[0] + '(', '),' + base.gaps[1]] });
    if (/\p{Lu}/u.test(value)) add('case', { values: [other.toLocaleLowerCase('tr')] });
    return cards;
  }

  const n = fields.length;
  const marks = delimitersOf(base.gaps);
  const main = marks[0];
  const typed = fields.findIndex((f, i) => ['BANDWIDTH', 'NUMBER', 'RECORD_ID', 'IP_ADDRESS'].includes(f.type)
    || /^\d[\d.,]*\p{L}{0,4}$/u.test(base.values[i]));
  const literalLetters = base.gaps.some((g) => /\p{L}/u.test(g));

  add('shape', { values: synthAll() });
  if (n >= 2) {
    const cut = n - 1;
    add('missing', { values: synthAll().slice(0, cut), names: names.slice(0, cut), gaps: [...base.gaps.slice(0, cut), base.gaps[n]], pads: base.pads?.slice(0, cut) });
  }
  if (fixed) {
    // En geniş maskelenen sütuna sığmayan bir değer; sonraki sütunlar kayar.
    const k = base.pads.reduce((best, p, j) => (masked(j) && p > (base.pads[best] || 0) ? j : best), 0);
    const over = synthAll();
    over[k] = synthValue(base.values[k], types[k], rng, 1, { force: true });
    if (over[k].length <= base.pads[k]) over[k] += ' ' + base.values[k];
    add('overflow', { values: over, pads: base.pads.map((p, j) => (j === k ? 0 : p)) }, k);
    add('shift', { values: synthAll(), gaps: [' ' + base.gaps[0], ...base.gaps.slice(1)] });
    add('length', { values: synthAll().map((v, j) => (masked(j) ? synthValue(base.values[j], types[j], rng, -1, { maxLen: base.pads[j] || 0 }) : v)) });
  } else {
    add('length', { values: synthAll((i) => (masked(i) ? (i % 2 ? -1 : 1) : 0)) });
    add('embedded', { values: synthAll(), gaps: ['2026-10-21 09:14:07 ' + base.gaps[0], ...base.gaps.slice(1)] });
    if (main && pureGaps) {
      const alt = ALT_DELIMITER[main] || '|';
      add('delimiter', { values: synthAll(), gaps: base.gaps.map((g, i) => (i && i < n ? g.split(main).join(alt) : g)) });
      add('spacing', { values: synthAll(), gaps: base.gaps.map((g, i) => (i && i < n ? (/\s/.test(g) ? g.replace(/\s+/g, '') : g.split(main).join(`  ${main}  `)) : g)) });
    }
  }
  if (typed >= 0) add('type', { values: synthAll().map((v, i) => (i === typed ? 'N/A' : v)) }, typed);
  if (literalLetters) add('case', { values: synthAll().map((v) => v.toLocaleLowerCase('tr')), gaps: base.gaps.map((g) => g.toLocaleLowerCase('tr')) });
  if (!fixed && n >= 2 && main && pureGaps && main !== '\t') {
    const tail = base.gaps[n];
    add('extra', { values: [...synthAll(), '2026-10-21'], names: [...names, ''], gaps: [...base.gaps.slice(0, n), base.gaps[n - 1] || ' | ', tail] });
  }
  return cards.slice(0, 8);
}

/* ── Alan doğruluğu ve uzlaşma ──────────────────────────
   Üretilen kart her alanın gerçek değerini bilir (values/names); kullanıcının "doğru"
   dediği ayrım da karta doğru (truth) olarak iğnelenir. Satırı yakalamak yetmez: kuralın
   yakaladığı alanlar ad ad bu değerlerle aynı olmalı. */

const sameSpans = (a, b) => {
  a = a || [];
  b = b || [];
  return a.length === b.length && a.every((s, i) => s.name === b[i].name && s.start === b[i].start && s.end === b[i].end);
};

/** Kartın beklenen alan değerleri {ad: değer}; bilinmiyorsa null. Adı boş değer (ör. "fazladan alan") sayılmaz. */
function truthOf(card) {
  if (card.truth) return card.truth;
  if (!card.values || !card.names) return null;
  const out = {};
  card.values.forEach((v, i) => { if (card.names[i]) out[card.names[i]] = v.trim(); });
  return Object.keys(out).length ? out : null;
}

/**
 * Yanlış ayrılan alanlar: [{name, want, got}]. Kenar boşluğu önemsenmez.
 * @param {{name: string, text?: string}[]} spans  /api/rules/test yanıtındaki alanlar
 * @param {string[]} [names]  şu anki alan adları; listede olmayan (eskimiş) ad karşılaştırılmaz
 */
function splitDiff(card, spans, names) {
  const truth = truthOf(card);
  if (!truth) return [];
  const got = new Map((spans || []).map((s) => [s.name, String(s.text ?? '').trim()]));
  return Object.entries(truth)
    .filter(([name, want]) => (!names || names.includes(name)) && (got.get(name) ?? '') !== want)
    .map(([name, want]) => ({ name, want, got: got.get(name) ?? '' }));
}

const splitOk = (card, spans, names) => !splitDiff(card, spans, names).length;

/**
 * null: yanıt yok · true: kural kullanıcıyla aynı düşünüyor · false: düşünmüyor.
 * Yakalanmalı satırda alanlar da doğru ayrılmalı; "alanlar yanlış" denmiş satırda ayrım
 * reddedilenlerin hiçbiri olmamalı (wrongs: o satırda reddedilen tüm ayrımlar; değeri biliniyorsa onunla da aynı).
 * @param {{matched: boolean, spans: object[]}} result  kuralın bu satırdaki sonucu
 */
function cardAgrees(card, result, names) {
  if (card.expect === null || card.expect === undefined || !result) return null;
  const hit = Boolean(result.matched);
  if (hit !== card.expect) return false;
  if (!hit) return true;
  if (card.boundary && [card.wrong, ...(card.wrongs || [])].some((w) => sameSpans(result.spans, w))) return false;
  return splitOk(card, result.spans, names);
}

const deckScore = (results, cards, names) => cards.reduce((n, c, i) => n + (cardAgrees(c, results[i], names) === true ? 1 : 0), 0);

/* ── Anonimleştirme ─────────────────────────────────────
   Aynı gerçek değer belge boyunca aynı uydurma değere dönüşür; böylece yapay zekâ
   satırlar arasındaki tekrarı yine görür. */

function anonymizer(seed = 7) {
  const rng = seeded(seed);
  const seen = new Map();
  return (value, type, sameLength = false) => {
    const key = `${type}\0${value}`;
    if (!seen.has(key)) {
      const fake = value && value !== 'N/A' ? synthValue(value, type, rng, 0, { force: true, maxLen: sameLength ? value.length : 0 }) : value;
      seen.set(key, sameLength ? fake.padEnd(value.length) : fake);
    }
    return seen.get(key);
  };
}

/** Parçası bilinmeyen satır: kalıp kelimeler (örnekteki ara metin) dışında her şey karıştırılır. */
function scrambleLine(line, keepWords, rng) {
  return line.replace(/[\p{L}\p{N}]+/gu, (word) => (keepWords.has(word.toLocaleLowerCase('tr')) ? word : scramble(word, rng)));
}

/* ── Regex isteği (yapay zekâya götürülecek belge) ─────── */

const fence = (text) => {
  const ticks = '`'.repeat(Math.max(3, ...[...String(text).matchAll(/`+/g)].map((m) => m[0].length + 1)));
  return `${ticks}\n${text}\n${ticks}`;
};
const inline = (text) => {
  const s = String(text);
  if (!s.includes('`')) return `\`${s}\``;
  return `\`\` ${s} \`\``;
};
const visible = (text) => String(text).replace(/\t/g, '⇥');

/**
 * @param {object} ctx  bkz. builder.js briefContext()
 * @param {(key: string, params?: object) => string} tr  çeviri işlevi
 */
function briefMarkdown(ctx, tr) {
  const out = [];
  const push = (...lines) => out.push(...lines);
  push(`# ${tr('brief.title', { name: ctx.name || tr('brief.unnamed') })}`, '', tr('brief.intro'), '');

  push(`## ${tr('brief.h.rules')}`);
  push(`- ${tr('brief.rule.python')}`);
  push(`- ${tr(ctx.ignorecase ? 'brief.rule.flagsCase' : 'brief.rule.flagsNoCase')}`);
  if (ctx.structure === 'single') push(`- ${tr('brief.rule.single')}`);
  else push(`- ${tr(ctx.structure === 'fixed' || ctx.anchor ? 'brief.rule.anchor' : 'brief.rule.noAnchor')}`);
  push(`- ${tr('brief.rule.empty')}`, `- ${tr('brief.rule.backtrack')}`, '');

  if (ctx.open) {
    // Alanlar işaretlenmemiş: yapı ve alan tablosu yerine yapay zekâya işi açıkça bırakan tek bir bölüm.
    push(`## ${tr('brief.h.fields')}`, '', tr('brief.open'), '');
    push(`## ${tr('brief.h.example')}`, '', fence(visible(ctx.example)), '');
    if (ctx.samples?.length) {
      push(`## ${tr('brief.h.samples')}`, '', tr('brief.samplesHint'), '');
      ctx.samples.forEach((c, i) => push(`${i + 1}. ${inline(visible(c.line))}`));
      push('');
    }
    if (ctx.regex) push(`## ${tr('brief.h.attempt')}`, '', tr('brief.attemptHint'), '', fence(ctx.regex), '');
    push(`## ${tr('brief.h.answer')}`, '', tr('brief.answer'), '');
    return out.join('\n');
  }

  push(`## ${tr('brief.h.structure')}`);
  if (ctx.structure === 'fixed') {
    push(tr('brief.struct.fixed'), '');
    ctx.fields.forEach((f) => push(`- ${inline(f.name)}: ${tr('brief.struct.column', { from: f.start, to: f.start + f.width - 1, width: f.width })}${f.free ? ` ${tr('brief.struct.free')}` : ''}`));
  } else if (ctx.structure === 'single') {
    push(tr('brief.struct.single'));
  } else if (ctx.delimiters.length) {
    push(tr('brief.struct.delimited', { marks: ctx.delimiters.map((d) => inline(visible(d))).join(', ') }));
  } else {
    push(tr('brief.struct.spaces'));
  }
  push('');

  push(`## ${tr('brief.h.fields')}`, '', `| ${tr('brief.col.group')} | ${tr('brief.col.meaning')} | ${tr('brief.col.sample')} |`, '|---|---|---|');
  ctx.fields.forEach((f) => push(`| ${inline(f.name)} | ${f.label} | ${inline(visible(f.value))} |`));
  push('');

  push(`## ${tr('brief.h.example')}`, '', fence(visible(ctx.example)), '');

  const groupsLine = (groups) => (groups?.length ? `\n   ${groups.map((g) => `${g.name} = ${inline(visible(g.value))}`).join(', ')}` : '');
  if (ctx.must.length) {
    push(`## ${tr('brief.h.must')}`, '');
    ctx.must.forEach((c, i) => push(`${i + 1}. ${inline(visible(c.line))}${groupsLine(c.groups)}`));
    push('');
  }
  if (ctx.mustNot.length) {
    push(`## ${tr('brief.h.mustNot')}`, '');
    ctx.mustNot.forEach((c, i) => push(`${i + 1}. ${inline(visible(c.line))}`));
    push('');
  }
  if (ctx.boundary.length) {
    push(`## ${tr('brief.h.boundary')}`, '', tr('brief.boundaryHint'), '');
    // Satırda reddedilen her ayrım ayrı satırda; anonim belgede değerler gizli olduğundan aynı görünenler bir kez yazılır.
    const wrongLines = (c) => [...new Set((c.wrongs || []).filter((w) => w?.length).map((w) => `\n   ${tr('brief.wrongSplit')}: ${w.map((g) => `${g.name} = ${inline(visible(g.value))}`).join(', ')}`))].join('');
    ctx.boundary.forEach((c, i) => push(`${i + 1}. ${inline(visible(c.line))}${wrongLines(c)}`));
    push('');
  }
  if (ctx.regex) push(`## ${tr('brief.h.attempt')}`, '', tr('brief.attemptHint'), '', fence(ctx.regex), '');
  push(`## ${tr('brief.h.answer')}`, '', tr('brief.answer'), '');
  return out.join('\n');
}

/** Yapay zekâ yanıtından regex'i çıkarır: kod bloğu varsa onun içi, yoksa ilk dolu satır. */
function regexFromReply(reply) {
  const text = String(reply || '').trim();
  const block = /```[^\n]*\n([\s\S]*?)```/.exec(text);
  const body = (block ? block[1] : text).trim();
  const line = body.split('\n').map((l) => l.trim()).find(Boolean) || '';
  return line.replace(/^`+|`+$/g, '').replace(/^r?(['"])(.*)\1$/, '$2');
}
