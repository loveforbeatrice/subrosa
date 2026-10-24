// web/probe.js için node ile çalışan öz-denetim; tests/test_probe.py çağırır.
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const ctx = {};
vm.createContext(ctx);
vm.runInContext(`${fs.readFileSync(path.join(__dirname, '..', 'web', 'probe.js'), 'utf8')}
this.api = { buildDeck, anonymizer, briefMarkdown, regexFromReply, joinParts, truthOf, splitDiff, splitOk, cardAgrees, deckScore, sameSpans };`, ctx);
const { buildDeck, anonymizer, briefMarkdown, regexFromReply, joinParts, truthOf, splitDiff, splitOk, cardAgrees, deckScore, sameSpans } = ctx.api;
// vm bağlamındaki nesnelerin prototipi farklıdır; yapılar JSON üzerinden karşılaştırılır.
const same = (actual, expected, message) => assert.strictEqual(JSON.stringify(actual), JSON.stringify(expected), message);

const select = (line, specs) => specs.map(([text, type, name]) =>
  ({ start: line.indexOf(text), end: line.indexOf(text) + text.length, type, name }));

const line = 'Kuzey Lojistik A.Ş. | 100M | METRO_ETHERNET';
const fields = select(line, [['Kuzey Lojistik A.Ş.', 'CUSTOMER', 'musteri'], ['100M', 'BANDWIDTH', 'kapasite'],
  ['METRO_ETHERNET', 'SERVICE_TYPE', 'tur']]);
const deck = buildDeck({ line, fields, structure: 'delimited' });
assert.ok(deck.length >= 6 && deck.length <= 8, 'deste 6-8 kart');
assert.ok(deck.every((c) => c.line === joinParts(c) && c.line !== line), 'kart satırı parçalarından kurulur');
assert.strictEqual(new Set(deck.map((c) => c.line)).size, deck.length, 'kartlar tekrar etmez');
assert.ok(deck.find((c) => c.probe === 'missing').values.length === 2, 'eksik alan kartı bir alan eksik');
assert.deepStrictEqual(buildDeck({ line, fields, structure: 'delimited' }).map((c) => c.line), deck.map((c) => c.line), 'aynı tohum aynı deste');

const fixedLine = 'TT00412  Kuzey Lojistik      100M  IST';
const fixedFields = select(fixedLine, [['TT00412', 'CIRCUIT_ID', 'devre'], ['Kuzey Lojistik', 'CUSTOMER', 'musteri'],
  ['100M', 'BANDWIDTH', 'kapasite'], ['IST', 'SITE', 'yer']]);
const shape = buildDeck({ line: fixedLine, fields: fixedFields, structure: 'fixed' }).find((c) => c.probe === 'shape');
assert.deepStrictEqual([9, 29, 35].map((at) => shape.line[at - 1]), [' ', ' ', ' '], 'sabit genişlikte sütunlar yerinde kalır');

// Alan doğruluğu: üretilen kart her alanın değerini bilir; kural satırı yakalasa da alanları yanlış keserse uyuşmaz.
const pipe = '100007731204|02-KUZEY LOJISTIK DEPOLAMA A|KADIKOY-MODA SK|ME_20M_M';
const pipeFields = select(pipe, [['100007731204', 'IMT_ID', 'imt_id'], ['02-KUZEY LOJISTIK DEPOLAMA A', 'CUSTOMER', 'musteri'],
  ['KADIKOY-MODA SK', 'SITE', 'lokasyon'], ['ME', 'SERVICE_TYPE', 'tur'], ['20M', 'BANDWIDTH', 'kapasite']]);
const pipeDeck = buildDeck({ line: pipe, fields: pipeFields, structure: 'delimited' });
const card = pipeDeck.find((c) => c.probe === 'shape');
const truth = truthOf(card);
same(Object.keys(truth), ['imt_id', 'musteri', 'lokasyon', 'tur', 'kapasite'], 'üretilen kartın doğrusu alan adlarıyla gelir');
assert.ok(Object.values(truth).every((v) => v && v === v.trim() && card.line.includes(v)), 'doğru değerler satırda geçer ve kırpılmıştır');
const extra = pipeDeck.find((c) => c.probe === 'extra');
if (extra) assert.ok(!('' in truthOf(extra)) && Object.keys(truthOf(extra)).length === 5, 'adı boş fazladan değer doğruya girmez');
assert.strictEqual(truthOf({ line: 'x' }), null, 'değeri bilinmeyen kartın doğrusu yok');
same(truthOf({ values: ['a'], names: ['n'], truth: { n: 'iğne' } }), { n: 'iğne' }, 'iğnelenen doğru üretilen değerin önüne geçer');

const spansOf = (t) => {
  let at = 0;
  return Object.entries(t).map(([name, text]) => ({ name, start: at, end: (at += text.length + 1) - 1, text }));
};
const right = spansOf(truth);
const shifted = spansOf({ ...truth, musteri: `${truth.musteri}|KO`, lokasyon: truth.lokasyon.slice(2) });
assert.ok(splitOk(card, right), 'aynı değerler: ayrım doğru');
assert.ok(splitOk(card, spansOf(Object.fromEntries(Object.entries(truth).map(([k, v]) => [k, ` ${v}  `])))), 'kenar boşluğu önemsenmez');
assert.ok(!splitOk(card, shifted), 'kayan alan: ayrım yanlış');
same(splitDiff(card, shifted).map((d) => [d.name, d.got === `${truth.musteri}|KO` || d.name === 'lokasyon']), [['musteri', true], ['lokasyon', true]], 'fark alan alan döner');
assert.ok(!splitOk(card, right.filter((s) => s.name !== 'tur')), 'yakalanmayan alan yanlıştır');
assert.ok(splitOk(card, shifted, ['imt_id', 'tur', 'kapasite']), 'şu anki alanlarda olmayan (eskimiş) ad karşılaştırılmaz');
assert.ok(splitOk({ line: pipe }, shifted), 'doğrusu bilinmeyen kartta ölçülecek ayrım yok');

const want = (fields) => ({ ...card, expect: true, boundary: false, wrong: null, ...fields });
assert.strictEqual(cardAgrees(want({ expect: null }), { matched: true, spans: right }), null, 'yanıtsız kart: null');
assert.strictEqual(cardAgrees(want(), { matched: true, spans: right }), true, 'yakalanmalı + doğru ayrım: uyuşur');
assert.strictEqual(cardAgrees(want(), { matched: true, spans: shifted }), false, 'yakalanmalı + yanlış ayrım: uyuşmaz');
assert.strictEqual(cardAgrees(want(), { matched: false, spans: [] }), false, 'yakalanmalı ama kaçırıyor: uyuşmaz');
assert.strictEqual(cardAgrees(want({ expect: false }), { matched: false, spans: [] }), true, 'yakalanmamalı ve kaçırıyor: uyuşur');
const user = { line: pipe, expect: true, boundary: true, wrong: shifted };
assert.strictEqual(cardAgrees(user, { matched: true, spans: shifted }), false, 'reddedilen ayrım aynen dönerse uyuşmaz');
assert.strictEqual(cardAgrees(user, { matched: true, spans: right }), true, 'ayrım değişince (doğrusu bilinmiyorsa) uyuşur');
assert.strictEqual(cardAgrees(want({ boundary: true, wrong: right }), { matched: true, spans: shifted }), false, 'ayrım değişse de doğrudan farklıysa uyuşmaz');
const twice = { ...user, wrong: right, wrongs: [shifted, right] };
assert.strictEqual(cardAgrees(twice, { matched: true, spans: shifted }), false, 'daha önce reddedilen ayrım da unutulmaz');
assert.ok(sameSpans(null, []) && !sameSpans(right, shifted.slice(1)), 'boş ayrım karşılaştırılabilir');

const cards = [want(), want(), want({ expect: false }), user];
const hits = [{ matched: true, spans: right }, { matched: true, spans: shifted }, { matched: false, spans: [] }, { matched: true, spans: shifted }];
assert.strictEqual(deckScore(hits, cards), 2, 'puan alan ayrımını da sayar');

const anon = anonymizer();
assert.strictEqual(anon('Kuzey Lojistik', 'TEXT'), anon('Kuzey Lojistik', 'TEXT'), 'aynı değer aynı takma ada döner');
assert.notStrictEqual(anon('Kuzey Lojistik', 'TEXT'), 'Kuzey Lojistik', 'anonimleştirme kelimeyi değiştirir');
assert.strictEqual(anon('TT00412', 'CIRCUIT_ID', true).length, 7, 'sabit genişlikte uzunluk korunur');

assert.strictEqual(regexFromReply('İşte:\n```regex\n^(?P<a>\\d+)$\n```'), '^(?P<a>\\d+)$');
assert.strictEqual(regexFromReply("r'^x$'"), '^x$');

const doc = briefMarkdown({
  name: 'DEVRE', structure: 'delimited', anchor: true, ignorecase: true, delimiters: ['|'],
  fields: [{ name: 'musteri', label: 'Müşteri', value: 'Selvi', start: 0, width: 5 }],
  example: 'Selvi | 1G', must: [{ line: 'Toros | 2G', groups: [{ name: 'musteri', value: 'Toros' }] }],
  mustNot: [{ line: 'Toros ; 2G' }], boundary: [], regex: '^x$',
}, (key, params) => `${key}${params ? JSON.stringify(params) : ''}`);
for (const part of ['brief.h.must', 'brief.h.mustNot', '`musteri`', 'Toros ; 2G', '```\n^x$\n```']) {
  assert.ok(doc.includes(part), `belgede ${part} var`);
}

/* ── builder.js: sihirbazın deste ve kayıt durumu ───────
   builder.js DOM'a bağlıdır; her çağrıya ve özelliğe kendini döndüren sahte bir DOM ile yüklenir.
   Değeri okunan birkaç öğe gerçek nesnedir; /api/rules/test yanıtı regex JS'te çalıştırılarak taklit edilir. */
const dom = new Proxy(function () {}, {
  get: (_, key) => (key === Symbol.toPrimitive ? () => '' : key === 'then' ? undefined : dom),
  apply: () => dom, construct: () => dom, set: () => true,
});
const els = {};
function ruleTest({ regex, lines, ignorecase }) {
  const re = new RegExp(regex.replace(/\(\?P</g, '(?<'), ignorecase ? 'di' : 'd');
  return {
    error: null,
    results: lines.map((text) => {
      const m = re.exec(text);
      const spans = Object.entries(m?.indices.groups || {}).filter(([, at]) => at)
        .map(([name, [start, end]]) => ({ name, start, end, text: text.slice(start, end) }));
      return { line: text, matched: Boolean(m), spans };
    }),
  };
}
const page = {
  console, setTimeout, clearTimeout, Promise, JSON, Math, Object, Array, Set, Map, String, Number, Boolean, RegExp, Error, Symbol,
  $: (sel) => els[sel] || dom,
  t: (key, params) => `${key}${params ? JSON.stringify(params) : ''}`,
  utf16At: () => (i) => i, // app.js'teki eşlem; deneme satırları ASCII olduğundan konum aynıdır
  post: async (url, body) => {
    if (url === '/api/rules/test') return ruleTest(body);
    // Kurulan regex: alanlar "|" ile ayrılır (sunucunun ayraçlı biçiminin kabası).
    if (url === '/api/rules/compose') return { regex: `^${body.fields.map((f) => `(?P<${f.name}>[^|]+)`).join('\\|')}$`, groups: body.fields.map((f) => f.name), checks: [] };
    throw new Error(url);
  },
};
const wiz = vm.createContext(new Proxy(page, { has: () => true, get: (target, key) => (key in target ? target[key] : dom) }));
for (const file of ['probe.js', 'builder.js']) vm.runInContext(fs.readFileSync(path.join(__dirname, '..', 'web', file), 'utf8'), wiz);
Object.assign(els, { '#bRegex': { value: '' }, '#bIgnoreCase': { checked: true }, '#bMultiline': { checked: false } });
Object.assign(page, { renderDeck() {}, fly() {} }); // yığın çizimi ve kart uçuşu DOM işidir
const w = (code) => vm.runInContext(code, wiz);

const rec = 'TT00412|Kuzey Lojistik|ME_20M_M';
const OLD = '^(?P<devre>[^|]+)\\|(?P<musteri>[^|]+)\\|ME_(?P<kapasite>\\d+M_M)$';
const NEW = '^(?P<devre>[^|]+)\\|(?P<musteri>[^|]+)\\|ME_(?P<kapasite>\\d+[MG])_M$';
const pasted = 'TT00413|Ardic Enerji|ME_50M_M';
const recordMode = () => {
  w('B = freshBuilder()');
  const B = w('B');
  B.primary = rec;
  B.fields = select(rec, [['TT00412', 'CIRCUIT_ID', 'devre'], ['Kuzey Lojistik', 'CUSTOMER', 'musteri'], ['20M_M', 'BANDWIDTH', 'kapasite']])
    .map((f) => ({ ...f, text: rec.slice(f.start, f.end), action: 'mask', shape: 'auto' }));
  return B;
};
const userCard = (fields) => w('newCard')({ origin: 'user', probe: 'user', ...fields });
const spansFor = (regex, text) => ruleTest({ regex, lines: [text] }).results[0].spans;

const checks = [];
const check = (name, fn) => checks.push([name, fn]);

check('kayıtlı kural yeniden kaydedilince örnekleri korunur', async () => {
  w('B = freshBuilder()');
  const B = w('B');
  const regex = '^(?P<devre>[^|]+)\\|(?P<musteri>[^|]+)\\|';
  Object.assign(B, { mode: 'regex', base: { regex }, groups: ['devre', 'musteri'],
    meta: { devre: { type: 'CIRCUIT_ID', action: 'mask' }, musteri: { type: 'CUSTOMER', action: 'mask' } } });
  els['#bRegex'].value = regex;
  const saved = [rec, 'TT00415|Doruk Saglik|ME_100M_M'];
  w('addUserLines')(saved).forEach((c) => { c.expect = true; c.probe = 'saved'; });
  await w('evaluateDeck()');
  assert.ok(B.deck.every((c) => c.expect === null), 'kayıtlı örnek ilk açılışta yeniden sorulur');
  same(w('saveExamples()'), saved, 'regex değişmediyse yanıtlanmamış kayıtlı örnek kayıtta kalır');
  same(w('saveConcerns()'), [], 'kalacak örnek için uyarı çıkmaz');
  B.deck[1].expect = false;
  same(w('saveExamples()'), [rec], 'yakalanmamalı denen kayıtlı örnek düşer');
  B.deck[1].expect = null;
  els['#bRegex'].value = `${regex}.*`;
  await w('evaluateDeck()');
  same(w('saveExamples()'), [], 'regex değişince onaylanmamış kayıtlı örnek düşer');
  same(w('saveConcerns()'), ['wizard.saveUnconfirmed{"n":2}'], 'düşecek örnekler kayıttan önce söylenir');
});

check('alan adı değişince kurulan regex geçersizleşir', async () => {
  const B = recordMode();
  const plain = '^(?P<devre>[^|]+)\\|(?P<musteri>[^|]+)\\|(?P<kapasite>[^|]+)$'; // sahte compose'un kurduğu biçim
  B.composed = { regex: plain, checks: [] };
  const right = userCard({ line: pasted, expect: true, seen: spansFor(plain, pasted),
    truth: { devre: 'TT00413', musteri: 'Ardic Enerji', kapasite: 'ME_50M_M' } });
  const other = 'TT00416|Selvi Yazilim|ME_1G_M';
  const rejected = spansFor(plain, other);
  const split = userCard({ line: other, expect: true, boundary: true, seen: rejected, wrong: rejected, wrongs: [rejected] });
  B.deck = [right, split];
  await w('evaluateDeck()');
  assert.strictEqual(w('agreement')(right), true, 'ad değişmeden önce kart uyuşur');
  w('renameField(1, "firma")');
  assert.strictEqual(B.composed, null, 'grup adı değişti: deneme ve kayıt regex\'i yeniden kurar');
  for (const spans of [split.seen, split.wrong, split.wrongs[0]]) {
    same(spans.map((s) => s.name), ['devre', 'firma', 'kapasite'], 'görülen ve reddedilen ayrım da yeni adı taşır');
  }
  w('enterStep("save")'); // alan haritasından doğrudan kayıt sekmesine
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.ok(B.composed?.regex.includes('(?P<firma>'), 'kayıt adımı regex\'i yeni adla kurar');
  assert.strictEqual(w('agreement')(right), true, 'yeniden tartılan kart "alanlar yanlış" görünmez');
  assert.strictEqual(split.expect, true, 'yalnızca ad değişti: reddedilen ayrım yeniden sorulmaz');
  w('setRowMeta(2, { type: "TEXT" })');
  assert.strictEqual(B.composed, null, 'anlam değişince de regex yeniden kurulur');
});

check('alan düzeni değişince iğnelenen doğru düşer', async () => {
  const B = recordMode();
  const truth = { devre: 'TT00413', musteri: 'Ardic Enerji', kapasite: '50M_M' };
  B.deck = [userCard({ line: pasted, expect: true, seen: spansFor(OLD, pasted), truth })];
  B.deckSig = w('deckSignature()');
  Object.assign(B.fields[2], { end: B.fields[2].end - 2, text: '20M' }); // "_M" artık alanın dışında
  B.composed = { regex: NEW, checks: [] };
  await w('ensureDeck()');
  await w('evaluateDeck()');
  const card = B.deck.find((c) => c.line === pasted);
  assert.strictEqual(card.truth, undefined, 'eski düzenin alan değerleri kartta kalmaz');
  assert.strictEqual(card.expect, null, 'ayrımı değişen satır yeniden sorulur; kalıcı "alanlar yanlış" kalmaz');
});

check('yeniden sorulan kullanıcı satırı kayıttan önce söylenir', async () => {
  const B = recordMode();
  const missed = 'TT00414|Liman Depolama|ME_1G_M';
  B.deck = [userCard({ line: missed, expect: true, seen: null, truth: null })]; // kural kaçırmıştı, "yanlış" dendi
  B.composed = { regex: NEW, checks: [] };
  await w('evaluateDeck()');
  assert.strictEqual(B.deck[0].expect, null, 'artık yakalanan satır yeniden sorulur');
  same(w('saveConcerns()'), ['wizard.saveUnconfirmed{"n":1}'], 'sessizce düşmez, uyarıda sayılır');
  assert.ok(!w('saveExamples()').includes(missed), 'onaylanmamış ayrım örnek olarak kaydedilmez');
});

check('reddedilen her ayrım hatırlanır', async () => {
  const B = recordMode();
  const card = userCard({ line: pasted });
  B.deck = [card];
  const w1 = [{ name: 'musteri', start: 8, end: 13 }];
  const w2 = [{ name: 'musteri', start: 8, end: 20 }];
  const reject = (spans) => {
    Object.assign(card, { expect: null, boundary: false, wrong: null, verdict: { matched: true, spans } }); // yeniden sorulmuş kart
    w('commit')(card, dom, true, { dir: -1, boundary: true });
  };
  reject(w1);
  reject(w2);
  assert.strictEqual(w('agreement')({ ...card, verdict: { matched: true, spans: w1 } }), false, 'ilk reddedilen ayrım yeniden önerilemez');
  w('undo()');
  same(card.wrongs.map((s) => s[0].end), [13], 'geri alınan ret listeden çıkar, öncekiler kalır');
});

check('yeniden sorulan kartta geri alınan ret de unutulur', async () => {
  const B = recordMode();
  B.composed = { regex: OLD, checks: [] };
  const card = userCard({ line: pasted });
  B.deck = [card];
  await w('evaluateDeck()');
  w('commit')(card, dom, true, { dir: -1, boundary: true }); // "alanlar yanlış"
  B.composed = { regex: NEW, checks: [] }; // öneri uygulandı: ayrım değişti
  await w('evaluateDeck()');
  assert.ok(card.expect === null && !card.boundary, 'ayrımı değişen kart yeniden sorulur');
  w('undo()');
  same(card.wrongs, [], 'geri alınan yanıtın eklediği ret de geri alınır');
});

check('yalnızca anlam değişince iğnelenen doğru kalır', async () => {
  const B = recordMode();
  B.composed = { regex: OLD, checks: [] };
  const card = userCard({ line: pasted });
  B.deck = [card];
  await w('ensureDeck()');
  await w('evaluateDeck()');
  w('commit')(card, dom, true, { dir: 1 }); // "doğru": ayrım karta iğnelenir
  const truth = { devre: 'TT00413', musteri: 'Ardic Enerji', kapasite: '50M_M' };
  same(card.truth, truth, 'onaylanan ayrım kartın doğrusu olur');
  w('setRowMeta(1, { type: "TEXT" })'); // deste imzası değişir, alan düzeni aynı
  await w('ensureDeck()');
  same(card.truth, truth, 'anlam değişince onaylanan değerler kalır');
  w('renameField(2, "hiz")');
  w('setRowMeta(2, { action: "keep" }); setRowMeta(2, { type: "TEXT" })');
  await w('ensureDeck()');
  same(card.truth, { devre: 'TT00413', musteri: 'Ardic Enerji', hiz: '50M_M' }, 'ad değişip ardından anlam değişince de doğru yeni adla kalır');
  Object.assign(B.fields[2], { end: B.fields[2].end - 2, text: '20M' });
  await w('ensureDeck()');
  assert.strictEqual(card.truth, undefined, 'alan yeri değişince eski düzenin değerleri düşer');
});

check('yapay zekâ isteği satırda reddedilen her ayrımı yazar', async () => {
  const B = recordMode();
  const w1 = spansFor(OLD, pasted);
  const w2 = spansFor(NEW, pasted);
  B.deck = [userCard({ line: pasted, expect: true, boundary: true, seen: w2, wrong: w2, wrongs: [w1, w2] })];
  const ctx = w('briefContext(false)');
  same(ctx.boundary[0].wrongs.map((s) => s.at(-1).value), ['50M_M', '50M'], 'iki ret de isteğe girer');
  const doc = briefMarkdown(ctx, (key) => key);
  assert.ok(doc.includes('kapasite = `50M_M`') && doc.includes('kapasite = `50M`'), 'belgede iki yanlış ayrım da var');
  const anon = briefMarkdown(w('briefContext(true)'), (key) => key);
  assert.strictEqual(anon.split('brief.wrongSplit').length - 1, 1, 'anonimde aynı görünen ayrımlar bir kez yazılır');
});

check('sabit genişlik yalnızca gerçek sütun dolgusunda akla yatar', async () => {
  w('B = freshBuilder()');
  const B = w('B');
  B.primary = 'TT00412 Kuzey Lojistik 100M IST';
  B.fields = select(B.primary, [['TT00412', 'CIRCUIT_ID', 'devre'], ['Kuzey Lojistik', 'CUSTOMER', 'musteri'], ['100M', 'BANDWIDTH', 'kapasite'], ['IST', 'SITE', 'yer']]);
  assert.strictEqual(w('fixedPlausible()'), false, 'tek boşlukla ayrılmış satır sütun dolgulu sayılmaz');
  B.primary = 'devre TT00412   musteri Kuzey';
  B.fields = select(B.primary, [['TT00412', 'CIRCUIT_ID', 'devre'], ['Kuzey', 'CUSTOMER', 'musteri']]);
  assert.strictEqual(w('fixedPlausible()'), true, 'kalıp kelimeli satırda iki ve daha çok boşluk dolgudur');
});

check('anlam tahmini sunucudaki guess_type ile aynı', async () => {
  const guess = (values) => values.map((v) => w('guessMeaning')(v));
  const service = ['SDH', 'DWDM', 'LTE', 'VPLS', 'IPTV', 'LAN', 'TDM', 'XDSL', 'ME', 'ME_20M', 'METRO_ETHERNET', 'SD_WAN', 'ABC_20M'];
  same(guess(service), service.map(() => 'SERVICE_TYPE'), 'büyük harfli hizmet sözcüğü ya da kapasite parçası hizmet türüdür');
  same(guess(['Metro', 'internet', 'Dia', 'KADIKOY', 'KADIKOY_MODA', 'SD-WAN']), Array(6).fill('TEXT'), 'küçük harfli, yer adı ya da tireli değer hizmet türü değildir');
  same(guess(['20M', '1G', '100 Mbps', '1.5 Gbit/s', '1.000 Mbps']), Array(5).fill('BANDWIDTH'), 'kapasite sunucu gibi çözülür');
  same(guess(['100bps', '20Mx']), ['CIRCUIT_ID', 'CIRCUIT_ID'], 'birimi çözülemeyen değer kapasite değildir');
});

(async () => {
  const failed = [];
  for (const [name, fn] of checks) {
    try { await fn(); } catch (err) { failed.push(`${name}: ${err.message}`); }
  }
  if (failed.length) {
    console.error(failed.join('\n'));
    process.exit(1);
  }
  console.log('ok');
})();
