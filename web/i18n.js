'use strict';

/* Arayüz metinleri. Yeni bir dil eklemek için bu nesneye aynı anahtarlarla
   bir giriş daha yazmak yeterlidir; arayüzde otomatik olarak seçilebilir hâle gelir. */

const TRANSLATIONS = {
  tr: {
    _label: 'Türkçe',
    _htmlLang: 'tr',

    'nav.mask': 'Maskele',
    'nav.restore': 'Geri dönüştür',
    'nav.vault': 'Kasa',
    'nav.rules': 'Kurallar',

    'shortcut.run': 'Çalıştır',
    'shortcut.search': 'Kasada ara',

    'mask.title': 'Maskele',
    'mask.subtitle.before': 'Hassas alanlar geri döndürülebilir',
    'mask.subtitle.after': "token'larıyla değiştirilir.",
    'mask.ner': 'Kişi ve kurum adları',
    'mask.nerHint': 'İngilizce metinde güvenilir',
    'mask.run': 'Maskele',
    'mask.input': 'Girdi',
    'mask.output': 'Çıktı',
    'mask.inputPlaceholder':
      'Maskelenecek metni buraya yapıştırın…\n\nör.  10.10.10.10 sunucusu yanıt vermiyor, admin@sirket.com ile iletişime geçin',
    'mask.outputEmpty': 'Maskelenmiş metin burada belirecek.',
    'mask.noDetection': 'Tanınan bir veri tipi bulunamadı',
    'mask.liveClean': 'temiz',
    'mask.liveFields': '{n} alan',
    'mask.addSelection': 'Seçileni maskele',
    'mask.chipSkip': 'Bunu maskeleme',
    'mask.chipRestore': 'Yeniden maskele',
    'mask.chipRemove': 'Elle eklemeyi kaldır',
    'mask.selectionAdded': 'Elle eklendi: {value}',
    'mask.selectionExcluded': 'Artık maskelenmeyecek: {value}',

    'restore.title': 'Geri dönüştür',
    'restore.subtitle': "Çıktıdaki token'lar kasadaki orijinal değerlerle değiştirilir.",
    'restore.run': 'Geri dönüştür',
    'restore.input': "Token'lı metin",
    'restore.output': 'Orijinal',
    'restore.inputPlaceholder': "msk- token'ları içeren metni yapıştırın…",
    'restore.outputEmpty': 'Çözülmüş metin burada belirecek.',
    'restore.tokensFound': '{n} token bulundu',
    'restore.resolved': '{n} token çözüldü',
    'restore.resolvedPartial': '{n} token çözüldü · {m} tanesi kasada yok',

    'vault.title': 'Kasa',
    'vault.subtitle': 'Token ↔ orijinal değer eşlemeleri. Geri dönüşüm bu tabloyu kullanır.',
    'vault.clear': 'Temizle',
    'vault.search': 'Token veya orijinal değerde ara…  ör. 10.10.10',
    'vault.colToken': 'Token',
    'vault.colType': 'Veri tipi',
    'vault.colValue': 'Orijinal değer',
    'vault.colDate': 'Oluşturulma',
    'vault.empty': 'Kasa boş',
    'vault.emptyHint': 'Maskele sekmesinde bir metin işleyin.',
    'vault.showing': '{shown} / {total} kayıt gösteriliyor',
    'vault.copyToken': "Token'ı kopyala",
    'vault.deleteEntry': 'Eşlemeyi sil',

    'rules.title': 'Kurallar',
    'rules.subtitle': 'Kendi veri formatlarınızı tanımlayın, ekiple dosya üzerinden paylaşın.',
    'rules.export': 'Dışa aktar',
    'rules.import': 'İçe aktar',
    'rules.defined': 'Tanımlı kurallar',
    'rules.create': 'Örnekten kural türet',
    'rules.hintBefore':
      'Hazır tiplerin kaçırdığı bir alanınız varsa birkaç örnek verin, ortak yapı çözülüp genelleştirilmiş bir kural üretilir. Örneğin',
    'rules.hintAfter':
      'gibi bir adreste IP kendiliğinden yakalanır ama port açıkta kalır — ikisini tek parça maskelemek için kural gerekir.',
    'rules.name': 'Veri tipi adı',
    'rules.examples': 'Örnek değerler',
    'rules.examplesHint': 'her satıra bir tane · ne kadar çeşitli olursa o kadar iyi genelleşir',
    'rules.infer': 'Kural türet',
    'rules.inferred': 'Türetilen kural',
    'rules.save': 'Kaydet ve etkinleştir',
    'rules.none': 'Kural yok',
    'rules.noneHint': 'Sağdaki panelden örnek vererek oluşturun.',
    'rules.delete': 'Sil',

    'common.cancel': 'Vazgeç',
    'common.confirm': 'Onayla',
    'common.copy': 'Kopyala',
    'common.clear': 'Temizle',

    'toast.needText': 'Önce bir metin girin',
    'toast.masked': '{n} alan maskelendi',
    'toast.tokensMissing': '{n} token kasada bulunamadı',
    'toast.tokensResolved': '{n} token çözüldü',
    'toast.needExample': 'En az bir örnek girin',
    'toast.needName': 'Veri tipi adı gerekli',
    'toast.ruleSaved': 'Kural kaydedildi ve etkinleştirildi',
    'toast.ruleDeleted': 'Kural silindi',
    'toast.tokenCopied': 'Token kopyalandı',
    'toast.entryDeleted': 'Eşleme silindi',
    'toast.vaultEmpty': 'Kasa zaten boş',
    'toast.vaultCleared': 'Kasa temizlendi',
    'toast.rulesImported': '{n} kural içe aktarıldı',
    'toast.badRuleFile': 'Dosya bir kural listesi içermeli',

    'dialog.clearVault': 'Kasa temizlensin mi?',
    'dialog.clearVaultBody':
      "{n} eşleme kalıcı olarak silinecek. Bu işlemden sonra mevcut token'lar geri dönüştürülemez.",
    'dialog.clearVaultConfirm': 'Kalıcı olarak sil',
    'dialog.deleteRule': 'Kural silinsin mi?',
    'dialog.deleteRuleBody': '"{type}" kuralı kaldırılacak. Bu tip artık maskelenmeyecek.',
    'dialog.deleteEntry': 'Eşleme silinsin mi?',
    'dialog.deleteEntryBody':
      "{token} kasadan kaldırılacak. Bu token'ı içeren metinler artık geri dönüştürülemez.",
    'dialog.importMode': 'Mevcut kuralların üzerine yazılsın mı?',
    'dialog.importModeBody':
      '{n} kural içe aktarılacak. "Üzerine yaz" mevcut {existing} kuralı siler; "Birleştir" yalnızca aynı isimlileri günceller.',
    'dialog.importOverwrite': 'Üzerine yaz',

    'dropzone': 'Kural dosyasını bırakın',
    'rules.derived': 'Örneklerden türetildi',

    'error.request': 'İstek başarısız ({status})',
    'err.emptyText': 'Metin boş olamaz',
    'err.tokenNotFound': 'Token bulunamadı',
    'err.needExample': 'En az bir örnek gerekli',
    'err.needName': 'Veri tipi adı gerekli',
    'err.badMode': 'Geçersiz içe aktarma modu',
    'err.badRuleFile': "Geçersiz kural dosyası: 'entity_type' ve 'patterns' alanları gerekli",
  },

  en: {
    _label: 'English',
    _htmlLang: 'en',

    'nav.mask': 'Mask',
    'nav.restore': 'Restore',
    'nav.vault': 'Vault',
    'nav.rules': 'Rules',

    'shortcut.run': 'Run',
    'shortcut.search': 'Search vault',

    'mask.title': 'Mask',
    'mask.subtitle.before': 'Sensitive values are replaced with reversible',
    'mask.subtitle.after': 'tokens.',
    'mask.ner': 'Person and organisation names',
    'mask.nerHint': 'reliable in English text',
    'mask.run': 'Mask',
    'mask.input': 'Input',
    'mask.output': 'Output',
    'mask.inputPlaceholder':
      'Paste the text you want to mask…\n\ne.g.  server 10.10.10.10 is not responding, contact admin@company.com',
    'mask.outputEmpty': 'The masked text will appear here.',
    'mask.noDetection': 'No recognised data types found',
    'mask.liveClean': 'clean',
    'mask.liveFields': '{n} fields',
    'mask.addSelection': 'Mask selection',
    'mask.chipSkip': 'Do not mask this',
    'mask.chipRestore': 'Mask this again',
    'mask.chipRemove': 'Remove manual entry',
    'mask.selectionAdded': 'Added manually: {value}',
    'mask.selectionExcluded': 'No longer masked: {value}',

    'restore.title': 'Restore',
    'restore.subtitle': 'Tokens in the text are replaced with the original values from the vault.',
    'restore.run': 'Restore',
    'restore.input': 'Tokenised text',
    'restore.output': 'Original',
    'restore.inputPlaceholder': 'Paste text containing msk- tokens…',
    'restore.outputEmpty': 'The restored text will appear here.',
    'restore.tokensFound': '{n} tokens found',
    'restore.resolved': '{n} tokens resolved',
    'restore.resolvedPartial': '{n} tokens resolved · {m} not in the vault',

    'vault.title': 'Vault',
    'vault.subtitle': 'Token to original value mappings. Restoring uses this table.',
    'vault.clear': 'Clear',
    'vault.search': 'Search token or original value…  e.g. 10.10.10',
    'vault.colToken': 'Token',
    'vault.colType': 'Data type',
    'vault.colValue': 'Original value',
    'vault.colDate': 'Created',
    'vault.empty': 'The vault is empty',
    'vault.emptyHint': 'Process some text on the Mask tab.',
    'vault.showing': 'Showing {shown} of {total} entries',
    'vault.copyToken': 'Copy token',
    'vault.deleteEntry': 'Delete mapping',

    'rules.title': 'Rules',
    'rules.subtitle': 'Define your own data formats and share them as a file.',
    'rules.export': 'Export',
    'rules.import': 'Import',
    'rules.defined': 'Defined rules',
    'rules.create': 'Derive a rule from examples',
    'rules.hintBefore':
      'If a format is not covered by the built-in types, provide a few examples and a generalised rule will be derived. For instance, in an address like',
    'rules.hintAfter':
      'the IP part is detected automatically but the port is left exposed — a rule is needed to mask both as one unit.',
    'rules.name': 'Data type name',
    'rules.examples': 'Example values',
    'rules.examplesHint': 'one per line · the more varied, the better it generalises',
    'rules.infer': 'Derive rule',
    'rules.inferred': 'Derived rule',
    'rules.save': 'Save and activate',
    'rules.none': 'No rules yet',
    'rules.noneHint': 'Create one from examples in the panel on the right.',
    'rules.delete': 'Delete',

    'common.cancel': 'Cancel',
    'common.confirm': 'Confirm',
    'common.copy': 'Copy',
    'common.clear': 'Clear',

    'toast.needText': 'Enter some text first',
    'toast.masked': '{n} fields masked',
    'toast.tokensMissing': '{n} tokens were not found in the vault',
    'toast.tokensResolved': '{n} tokens resolved',
    'toast.needExample': 'Provide at least one example',
    'toast.needName': 'A data type name is required',
    'toast.ruleSaved': 'Rule saved and activated',
    'toast.ruleDeleted': 'Rule deleted',
    'toast.tokenCopied': 'Token copied',
    'toast.entryDeleted': 'Mapping deleted',
    'toast.vaultEmpty': 'The vault is already empty',
    'toast.vaultCleared': 'Vault cleared',
    'toast.rulesImported': '{n} rules imported',
    'toast.badRuleFile': 'The file must contain a list of rules',

    'dialog.clearVault': 'Clear the vault?',
    'dialog.clearVaultBody':
      '{n} mappings will be permanently deleted. Existing tokens can no longer be restored afterwards.',
    'dialog.clearVaultConfirm': 'Delete permanently',
    'dialog.deleteRule': 'Delete this rule?',
    'dialog.deleteRuleBody': 'The "{type}" rule will be removed. This type will no longer be masked.',
    'dialog.deleteEntry': 'Delete this mapping?',
    'dialog.deleteEntryBody':
      '{token} will be removed from the vault. Text containing this token can no longer be restored.',
    'dialog.importMode': 'Overwrite the existing rules?',
    'dialog.importModeBody':
      '{n} rules will be imported. "Overwrite" deletes the current {existing} rules; "Merge" only updates ones with the same name.',
    'dialog.importOverwrite': 'Overwrite',

    'dropzone': 'Drop the rule file',
    'rules.derived': 'Derived from examples',

    'error.request': 'Request failed ({status})',
    'err.emptyText': 'The text cannot be empty',
    'err.tokenNotFound': 'Token not found',
    'err.needExample': 'At least one example is required',
    'err.needName': 'A data type name is required',
    'err.badMode': 'Invalid import mode',
    'err.badRuleFile': "Invalid rule file: 'entity_type' and 'patterns' fields are required",
  },
};

const LANG_KEY = 'subrosa.lang';

function detectLanguage() {
  const saved = localStorage.getItem(LANG_KEY);
  if (saved && TRANSLATIONS[saved]) return saved;
  const nav = (navigator.language || 'en').slice(0, 2).toLowerCase();
  return TRANSLATIONS[nav] ? nav : 'en';
}

let currentLang = detectLanguage();

/** Çeviriyi getirir; {ad} yer tutucuları params ile doldurulur. */
function t(key, params) {
  const dict = TRANSLATIONS[currentLang] || TRANSLATIONS.en;
  let text = dict[key] ?? TRANSLATIONS.en[key] ?? key;
  if (params) {
    for (const [k, v] of Object.entries(params)) {
      text = text.replaceAll(`{${k}}`, v);
    }
  }
  return text;
}

function getLang() {
  return currentLang;
}

/** Statik işaretlemedeki data-i18n* özniteliklerini geçerli dile göre doldurur. */
function applyStaticTranslations(root = document) {
  root.querySelectorAll('[data-i18n]').forEach((el) => {
    el.textContent = t(el.dataset.i18n);
  });
  root.querySelectorAll('[data-i18n-placeholder]').forEach((el) => {
    el.placeholder = t(el.dataset.i18nPlaceholder);
  });
  root.querySelectorAll('[data-i18n-title]').forEach((el) => {
    el.title = t(el.dataset.i18nTitle);
  });
  root.querySelectorAll('[data-i18n-empty]').forEach((el) => {
    el.dataset.empty = t(el.dataset.i18nEmpty);
  });
  document.documentElement.lang = TRANSLATIONS[currentLang]._htmlLang;
}

function setLanguage(lang) {
  if (!TRANSLATIONS[lang]) return;
  currentLang = lang;
  localStorage.setItem(LANG_KEY, lang);
  applyStaticTranslations();
  document.dispatchEvent(new CustomEvent('languagechange'));
}

function availableLanguages() {
  return Object.entries(TRANSLATIONS).map(([code, dict]) => ({ code, label: dict._label }));
}
