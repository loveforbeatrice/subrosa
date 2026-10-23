# Arbor Alert Scraper — nasıl çalışıyor

Bu dosya sistemin tasarımını anlatır: hangi veri nereden alınıyor, nasıl işleniyor,
nerede kullanılıyor.

## Ne işe yarıyor

Arbor Sightline arayüzünde elle yapılan şu işi otomatikleştiriyor:

1. Alarm ekranında tarih aralığı ve severity seç, arama kutusuna segment numarasını yaz
2. Çıkan alarmların hepsini tek tek aç
3. Her birinde "Download All Patterns" ile CSV indir
4. İndirilen dosyalardan saldırı hedefi olan IP'leri çıkar


## Parçalar

```
tarayıcı  ──►  app.py (FastAPI, 127.0.0.1:8610)
                 │
                 ├─ ui.html          tek sayfalık arayüz
                 └─ sightline.py     asıl iş: login, alarm listesi, pattern, hedef çıkarımı
                        │
                        ▼
                   Arbor Sightline  (https://10.42.2.42)
                        │
                        ▼
                   runs/<zaman>_<aralık>/   çıktı dosyaları
                        │
                        ▼
                   match_customers.py  (envanterle eşleştirir; arayüzden
                        │               ya da komut satırından)
                        ▼
                   runs/<zaman>_<aralık>/musteriler.xlsx
```

| Dosya | Görevi |
| --- | --- |
| `sightline.py` | Kütüphane. Arbor'a bağlanan, veriyi çeken ve işleyen tüm kod burada. |
| `app.py` | Web sunucusu. Formu alır, işi arka planda başlatır, durumu ve dosyaları servis eder. |
| `ui.html` | Arayüz. Form, ilerleme çubuğu, canlı log, sonuç tablosu. |
| `scrape.py` | Aynı işin komut satırı sürümü (arayüz olmadan). |
| `match_customers.py` | Çıktıyı IP envanteri ve IMT listesiyle eşleştirir, Excel üretir. Arayüzden de tetiklenir. |
| `run.sh` / `run.bat` | Sunucuyu başlatır. `setup.sh` / `setup.bat` kurulumu yapar. |

## Veri nereden geliyor

Sightline'ın açık bir API'si kullanılmıyor; arayüzün kendi isteklerinin aynısı
taklit ediliyor. Üç ayrı istek tipi var.

### 1. Giriş

```
POST /index          username, password, Submit=Log In
```

Yanıtta "Login incorrect" ya da şifre alanı varsa giriş başarısız sayılır. Başarılıysa
oturum çerezi (`SESSIONID`) `httpx.Client` içinde tutulur ve sonraki tüm isteklerde
otomatik gider. Cihaz kendinden imzalı sertifika kullandığı için TLS doğrulaması kapalı
(`VERIFY_TLS = False`).

### 2. Alarm listesi

Arama ekranındaki "Search Wizard" formunun POST'u:

```
POST /page?id=alerts_all&rpc=search_wizard
```

Gövde, arayüzdeki üç widget'ın alanlarının tamamını içerir. Widget adları hash'li
(`AlertSearchWidget_<32 hex>`), bu yüzden istek öncesi `/page?id=alerts_all` sayfası
GET ile çekilip hash'ler ve `cache_id` HTML'den okunur (`extract_ids`). Sayfada
bulunamazsa `DEFAULT_WIDGETS` içindeki bilinen değerler kullanılır.

Gönderilen ana alanlar:

| Alan | Değer |
| --- | --- |
| `search_string` | `"<arama terimi> sev:<severity>"` — asıl süzme burada |
| `start_month1/day1/year1`, `..2` | tarih aralığı (wizard ve arama widget'ında ayrı ayrı) |
| `importance_<severity>` | wizard'daki severity kutusu |
| `page_size` / `search_limit` | 250 / 10000 |
| `currpage` | sayfa numarası |

**Yanıt HTML değil, JavaScript.** Sayfa parçaları `decodeURIComponent('...')`
çağrılarının içinde URL-encode edilmiş halde gelir. Bu yüzden yanıt önce regex ile
parçalanıp `unquote` ile çözülüyor, sonra BeautifulSoup'a veriliyor (`search_page`).

Tablo `compact_listing_table` sınıfındaki `<table>`; her satırdan çıkarılanlar
(`parse_alerts`): alarm id, detay sayfası linki, severity, fast flood, severity yüzdesi,
max impact, alarm tipi, "Incoming Host Alert to X" satırı, managed object, misuse types,
başlangıç/bitiş/süre, classification, annotation.

Sayfalama: ilk yanıttaki `class="paging"` div'inden toplam sayfa okunur, `currpage`
artırılarak devam edilir. Her sayfadan sonra `alerts.csv` yeniden yazılır, böylece iş
yarıda kesilse de o ana kadarki veri durur.

### 3. Pattern CSV'leri

Her alarm için iki istek gerekir.

Önce detay sayfası GET edilir (`detail_path`, örn. `/page?id=host_alert&alert_id=...`
ya da `/page?id=profiled_router_alert&...`). Bu sayfadan indirme formunun alanları
çıkarılır (`pattern_form`):

- `widget_id` — "Download All Patterns" butonunu kapsayan, id'si `Widget_<hash>` veya
  `<Ad>Alert_<hash>` olan eleman; bulunamazsa HTML'de regex ile aranır
- `start` / `end` — `data-time_start` / `data-time_stop` öznitelikleri, yoksa sayfaya
  gömülü JSON'daki `"start"` / `"stop"`
- `unit` — `data-unit`, yoksa JSON'daki `rate_unit` (bps/pps)

Sonra indirme:

```
POST /page?id=<tip>&alert_id=<id>&rpc=download_patterns
     widget_id, start, end, unit
```

Yanıt CSV olmalı. JavaScript dönerse form alanları yanlış demektir; o alarm atlanır ve
detay sayfası `debug/` altına yazılır. CSV sütunları:
`src_addr, protocol, flags, src_port, dest_addr, dest_port, router, max bps`

Detay sayfaları sunucu tarafında yavaş üretildiği için 4 alarm paralel indirilir
(`PATTERN_WORKERS`). Dosyası zaten varsa atlanır, yani aynı çalışma klasörüyle devam
edilebilir.

## Hedef adresler nasıl çıkarılıyor

`extract_destinations` üç kaynaktan IP topluyor; her hedef için hangi alarmlarda
göründüğü, hangi kaynaktan geldiği ve hangi router'da görüldüğü tutuluyor.

| Kaynak | Nereden | Ne kadar güvenilir |
| --- | --- | --- |
| `alert_detail` | Host alarmındaki "Incoming Host Alert to **X**" | Kurbanın kendisi |
| `annotation_prefix` | Annotation metnindeki CIDR'ler (mitigasyon prefix'i) | Kurbanı içeren geniş blok |
| `pattern:dest_addr` | Pattern CSV'sindeki `dest_addr` sütunu | Akış bazında hedef |

Pattern CSV'sinde `dest_port` gibi "port" içeren sütunlar dışlanır; aynı satırdaki
`router` sütunu hedefe eşlenir. Böylece "bu IP'yi hangi router gördü" bilgisi çıkar.

Sonuç `destinations.csv`: hedef, kaç alarmda geçtiği, router'lar, managed object'ler,
alarm tipleri, kaynaklar, alarm id'leri.

## Web arayüzü

`app.py` tek seferde bir iş çalıştırır. Form gönderilince `Config` üretilir, yeni bir
`runs/<zaman>_<aralık>/` klasörü açılır ve iş ayrı bir thread'de başlar.

| Uç nokta | İş |
| --- | --- |
| `GET /` | `ui.html` |
| `POST /api/run` | İşi başlatır (tarih, arama, severity, kullanıcı/şifre) |
| `POST /api/cancel` | İptal bayrağını kaldırır; sürmekte olan istek bitince durur |
| `GET /api/status` | Faz, ilerleme, sayaçlar, log satırları, özet |
| `GET /api/runs` | Önceki çalışmalar |
| `GET /api/runs/{run}/destinations` | Sonuç tablosu (JSON) |
| `GET /api/runs/{run}/destinations.xlsx` | Excel (Destinations + Alerts) |
| `GET /api/reference` | Yüklü referans listeleri (IP aralık, IMT) ve tarihleri |
| `POST /api/runs/{run}/match` | Müşteri eşleştirmesini çalıştırır, `musteriler.xlsx` üretir |
| `GET /api/runs/{run}/files/{name}` | Ham dosya indirme |

Arayüz `/api/status`'u çalışırken 1,5 sn'de bir, boştayken 5 sn'de bir sorgular.
İlerleme `Progress` nesnesinden gelir: faz (login → list → patterns → destinations →
done), mevcut/toplam ve sayaçlar.

Sunucu yalnızca `127.0.0.1`'e bağlanır. Kullanıcı adı ve şifre sadece o işin
thread'inde bellekte durur; log dosyasına, çıktılara veya API yanıtlarına yazılmaz,
form gönderildikten sonra sayfadaki alandan da silinir.

## Çıktı dosyaları

Her çalışma `runs/<zaman>_<başlangıç>_<bitiş>/` altına yazar:

| Dosya | İçerik |
| --- | --- |
| `alerts.csv` | Filtreye uyan alarmlar (her sayfadan sonra güncellenir) |
| `patterns/<alert_id>.csv` | Alarm başına indirilen pattern CSV'si |
| `patterns_all.csv` | Hepsinin birleşimi, başta `alert_id` sütunu |
| `destinations.csv` | Benzersiz hedefler, alarm sayısı, router, managed object |
| `destinations.txt` | Sadece adresler, satır satır |
| `destinations.xlsx` | Excel; arayüzdeki butonla üretilir |
| `log.txt`, `summary.json` | Çalışma kaydı ve özeti |
| `musteriler.xlsx` | Müşteri eşleştirme sonucu (eşleştirme çalıştırıldıysa) |
| `debug/detail_<id>.html` | Pattern indirilemeyen alarmın detay sayfası |

## Müşteri eşleştirme (ikinci adım)

`match_customers.py` scraper çıktısını iki kaynakla birleştirir. Arayüzden
(sonuç kartındaki "Müşteri eşleştirme" bölümü) ya da komut satırından çalıştırılır.

```
destinations.xlsx ─┐
                   ├─► match_customers.py ─► ..._musteri.xlsx
Toptan IP Range ───┤                          (Açıklama + Destinations
IMT listesi ───────┘                           + Alerts + Müşteriler)
```

**IP eşleştirme:** hedef adres ile envanterdeki `Arayüz IP` blokları arasında kapsama
ilişkisi aranır (`ipaddress` ile, metin karşılaştırması değil). İki yön de sayılır ama
ayrı etiketlenir:

- `kesin` — hedef, envanter bloğunun içinde
- `aday` — envanter bloğu geniş hedefin içinde; aynı /24'te blok sahibi olmak kanıt değil

Hedef geniş bir prefix ve elde yalnızca "aday" varsa, aynı managed object içinde
±60 dakikadaki host alarmlarına bakılıp gerçek kurban IP'si bulunmaya çalışılır
(`host_hedef` sütunu). Bulunursa eşleştirme o IP üzerinden yapılır.

**Devre bilgisi:** envanterden gelen `Arayüz Tipi` aslında IMT numarasıdır; IMT
listesindeki `IMT_ID` ile eşleştirilip `DEVRE_NO` ve `BANDWIDTH` getirilir. Bu numara
router'da arayüz description'ının başında geçen numaranın aynısıdır, doğrulamada
kullanılır.

**Kırmızı satırlar:** envanterdeki `Cihaz` ile pattern CSV'sinden gelen `pattern_router`
hiç örtüşmüyorsa satır kırmızıya boyanır. İkisi farklı şeyleri ölçtüğü için (devrenin
sonlandığı PE / trafiğin geçtiği router) tek başına hata değil, bakılması gereken satır
demektir.

**Arayüzden:** sonuç kartındaki bölümde iki dosya seçilir (IP aralık listesi zorunlu,
IMT listesi isteğe bağlı) ve "Eşleştir" denir. Yüklenen dosyalar `reference/` altında
saklanır, sonraki çalışmalarda tekrar yüklemek gerekmez. Yeni bir dosya yüklendiğinde
önce sütunları doğrulanır; hatalıysa mevcut referansın üzerine yazılmaz. Sonuç
`runs/<çalışma>/musteriler.xlsx` olarak kaydedilir ve özet tablo ekranda gösterilir.

**Komut satırından:**

```
venv/bin/python scraper/match_customers.py <destinations.xlsx> <ip_range_list.xlsx> \
    [cikti.xlsx] --imt <imt_listesi.xlsx>
```

## Ayarlar

`sightline.py` başındaki sabitler:

| Sabit | Varsayılan | Not |
| --- | --- | --- |
| `BASE` | `https://10.42.2.42` | Sightline adresi |
| `VERIFY_TLS` | `False` | Kendinden imzalı sertifika |
| `PATTERN_WORKERS` | 4 | Paralel pattern indirme; sunucu zorlanırsa düşürün |
| `Config.page_size` | 250 | Sayfa başına alarm |
| `Config.limit` | 10000 | Toplam üst sınır; sonuç bu sayıya dayanırsa aralık daraltılmalı |

Okuma zaman aşımı 10 dakika, alarm listesi isteği 3 kez denenir.

## Bilinen sınırlar

- Sightline sonuçları `search_limit` ile keser. Sonuç tam olarak limite eşitse veri
  kesilmiş olabilir; tarih aralığını daraltın.
- Profiled router alarmlarında hedef host bilgisi yoktur; hedef ancak annotation
  prefix'inden ya da pattern CSV'sinden çıkar.
- Pattern indirme alarm başına iki istek olduğu için yavaştır; detay sayfaları sunucu
  tarafında saniyeler sürer.
- Widget hash'leri veya sayfa yapısı Sightline sürümüyle değişirse `extract_ids`,
  `parse_alerts` ve `pattern_form` güncellenmelidir.
