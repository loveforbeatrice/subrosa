# Sub Rosa

[English](README.md) · **Türkçe**

Yapay zekâ araçlarına metin göndermeden önce içindeki hassas verileri geri döndürülebilir
şekilde maskeleyen, tamamen yerel çalışan bir araç.

Hassas değerler anlamsız token'larla değiştirilir, metin yapay zekâya bu hâliyle gönderilir,
gelen cevap araca geri yapıştırıldığında token'lar orijinal değerlerine çevrilir. Böylece
veriler dışarı çıkmadan yapay zekânın cevabı kullanılabilir kalır.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/flow-dark.svg">
  <img alt="Maskeleme ve geri dönüştürme akışı" src="docs/flow-light.svg" width="820">
</picture>

Aynı değer her zaman aynı token'a karşılık gelir. Bu sayede bir metinde tekrar eden değerler
arasındaki ilişki korunur ve yapay zekâ neyin neyle bağlantılı olduğunu kaybetmez.

Ağ bağlantısı gerektirmez, hiçbir veriyi dışarı göndermez ve tespit için dil modeli kullanmaz.

---

## Kurulum

Tek gereksinim Python 3.9 veya üzeridir. Yönetici yetkisi gerekmez; bağımlılıklar proje
içindeki sanal ortama kurulur ve sisteme dokunulmaz. Windows, macOS ve Linux üzerinde
çalışır.

Kurulum betiği sanal ortamı oluşturur, bağımlılıkları ve dil modelini indirir, ardından bir
maskeleme–geri dönüştürme turu çalıştırarak kurulumun doğru tamamlandığını denetler.

### Windows

Python kurulu değilse [python.org](https://www.python.org/downloads/) adresinden indirin ve
kurulum sırasında **Add python.exe to PATH** seçeneğini işaretleyin.

Repoyu indirdikten sonra klasördeki dosyalara sırayla çift tıklamak yeterlidir:

| Dosya | İşlevi |
|---|---|
| `setup.bat` | Kurulumu yapar, bir kez çalıştırılır |
| `run.bat` | Uygulamayı başlatır ve arayüzü tarayıcıda açar |
| `install-shortcut.bat` | Masaüstüne kısayol ekler |

### macOS ve Linux

```bash
git clone https://github.com/loveforbeatrice/subrosa.git
cd subrosa
./setup.sh
./run.sh
```

Masaüstü kısayolu için `./install-shortcut.sh` çalıştırılır; macOS'ta `.command`, Linux'ta
`.desktop` dosyası oluşturulur.

### Çalıştırma sonrası

Sunucu `127.0.0.1:8600` adresinde başlar ve arayüz tarayıcıda açılır. Port kullanımdaysa
`SUBROSA_PORT` değişkeniyle değiştirilebilir:

```bash
SUBROSA_PORT=8700 ./run.sh          # macOS, Linux
```

```bat
set SUBROSA_PORT=8700 && run.bat     :: Windows
```

---

## Arayüz

Arayüz Türkçe ve İngilizce kullanılabilir; dil tarayıcıdan algılanır ve kenar çubuğunun
altındaki seçiciden değiştirilebilir.

| Sekme | İşlevi |
|---|---|
| **Maskele** | Metin girilir, tespit edilen alanlar token'larla değiştirilir. |
| **Geri dönüştür** | Token içeren metin girilir, orijinal değerler geri getirilir. |
| **Karşılaştır** | İki kaynak (maskeli veya ham) kayıt kayıt, alan alan karşılaştırılır. |
| **Kasa** | Token ile orijinal değer eşlemeleri; arama, filtreleme ve dışa aktarma. |
| **Kurallar** | Maskeleme türleri etkileşimli olarak kurulur, düzenlenir, dışa ve içe aktarılır. |

Her iki sekme de butonsuz çalışır: metni yapıştırdığınızda sonuç kendiliğinden gelir.

Geri dönüştürme metin değişir değişmez çalışır, çünkü yalnızca kasayı okur. Maskeleme ise
yazma durana kadar bekler: token üretip kasaya kalıcı kayıt yazdığı için her tuşta çalışsaydı
yarım yazılmış değerleri de saklardı — `10.10.10.100` yazarken `10.10.10.1` ve `10.10.10.10`
kayıtları geride kalırdı. Yapıştırılan metin tamamlanmış geldiği için hemen maskelenir.

Yazarken tespit edilen alanlar vurgulanır. Bu önizleme metni yalnızca analiz eder; maskeleme
çalışana kadar token üretilmez ve kasaya kayıt yazılmaz.

Kısayollar: `Ctrl`+`Enter` beklemeden hemen çalıştırır, `Ctrl`+`K` kasada aramayı açar.
macOS'ta `Ctrl` yerine `⌘` kullanılır.

### Tespitleri düzeltme

Tespit her zaman isabetli olmayacağı için maskelemeden önce düzeltilebilir. Bulunan her
değer girdinin altında bir etiket olarak görünür:

- **Etikete tıklayarak** o değeri maskeleme dışında bırakırsınız; üstü çizili kalır ve atlanır.
- **Metinden bir parça seçip "Seçileni maskele"** diyerek tespit edilmemiş bir değeri
  eklersiniz. Etiketine yeniden tıklamak bu eklemeyi geri alır.

Düzeltmeler konuma değil değere uygulanır: bir adresi hariç tuttuğunuzda metindeki tüm
geçişleri atlanır. Önizleme ile maskeleme aynı tespit yolunu kullandığından, vurgulanmış
olarak gördüğünüz alanlar birebir maskelenen alanlardır.

---

## Komut satırı

Aynı motor ve aynı kasa terminalden de kullanılabilir; arayüzde maskelenmiş bir değer
komut satırında da aynı token'a sahiptir.

```bash
cat app.log | ./subrosa mask > masked.log     # dosyayı maskele
./subrosa unmask < cevap.txt                  # yapay zekâ cevabını geri çevir
./subrosa mask --stats < app.log              # özeti stderr'e yaz
./subrosa mask --json < app.log               # maskeli metin ve istatistik JSON olarak
./subrosa mask --relations < envanter.txt     # benzerlik notunu ekle (yalnızca token)
./subrosa mask --workers 4 < buyuk.log        # analiz süreci sayısı
```

Büyük dosyalar okundukça bloklar hâlinde maskelenir, bellek kullanımı dosya boyutuyla
büyümez; çıktı dosyayı tek seferde maskelemekle aynıdır.

Arayüzdeki elle düzeltmeler burada da geçerlidir:

```bash
./subrosa mask --exclude 10.0.0.1 --include SIPARIS-4821 < app.log
```

Kasa ve kurallar da aynı şekilde yönetilir:

```bash
./subrosa vault list --format csv
./subrosa vault clear --yes
./subrosa rules list
./subrosa rules infer AC-12345 AC-67890      # türetilen deseni yazdırır
./subrosa rules import ekip-kurallari.json
```

Sarmalayıcı betik olmadan `venv/bin/python -m masking …` (Windows'ta
`venv\Scripts\python -m masking …`) kullanılabilir.

---

## Tespit kapsamı

Varsayılan olarak biçim tabanlı ve dilden bağımsız şu tipler taranır:

`IP_ADDRESS` · `EMAIL_ADDRESS` · `CREDIT_CARD` · `IBAN_CODE` · `PHONE_NUMBER` · `URL` · `CRYPTO`

Tespitler yalnızca desen eşleşmesine dayanmaz, biçim doğrulamasından da geçer:

- **Kart numaraları** Luhn sağlaması yapılarak doğrulanır. `4111 1111 1111 1111` tespit
  edilir, `1234 5678 9012 3456` edilmez.
- **Telefon numaraları** [phonenumbers](https://github.com/daviddrysdale/python-phonenumbers)
  ile ülkenin numara planına göre doğrulanır. Öntanımlı bölgeler `TR`, `US`, `GB`, `DE`
  olup `masking/engine.py` içindeki `PHONE_REGIONS` sabitiyle değiştirilebilir.

Kişi, kurum ve yer adı tespiti isteğe bağlıdır ve arayüzden açılır. Bu tespit istatistiksel
bir modele dayandığı için biçim tabanlı tiplere göre daha az kesindir; model İngilizce
metin üzerine eğitildiğinden Türkçe metinde yanlış tespit oranı yüksektir.

---

## Özel kurallar

Öntanımlı tiplerin kapsamadığı bir biçim varsa — API anahtarı, erişim token'ı, müşteri
numarası, iç sunucu adı gibi — Kurallar sekmesine birkaç örnek değer girilir. Araç
örneklerdeki ortak yapıyı çözerek genelleştirilmiş bir kural üretir.

Örneğin `10.20.30.40:8080` biçimindeki adreslerde IP bölümü öntanımlı olarak tespit edilir
ancak port bölümü açıkta kalır. İkisini tek parça olarak maskelemek için verilen örnekler:

```
10.20.30.40:8080
192.168.1.55:9090
172.16.4.2:5432
```

Üretilen kural:

```regex
\b\d+\.\d+\.\d+\.\d+:\d+\b
```

Örnekler ne kadar çeşitliyse kural o kadar geniş genelleşir. Tüm örnekler aynı uzunluk ve
yapıdaysa araç bunu sabit kabul eder; uzunluğu veya kelime sayısı değişen örnekler
verildiğinde ilgili alanlar esnek bırakılır.

### Eşleşmenin yalnızca bir kısmını maskeleme

Bir kural normalde deseninin yakaladığı her şeyi maskeler. Desen bir değeri tanımak için
çevresindeki bağlama ihtiyaç duyuyor ama o bağlam görünür kalmalıysa, maskelenecek kısma
`value` adını verin:

```regex
\|[ \t]*(?P<value>[^|\s][^|\n]*?)[ \t]*(?=\||$)
```

Bu desen pipe ile ayrılmış her alanı ayraçlarıyla birlikte yakalar ama yalnızca alan metnini
maskeler; pipe'lar ve boşluklar yerinde kalır. `a 4821|Acme AS|ME_150M_P` satırı
`a msk-id-…|msk-desc-…|msk-desc-…` hâline gelir. Bu biçimdeki kayıtlar için iki kural öntanımlı
gelir (`RECORD_ID` ilk pipe'tan önceki sayı, `DESCRIPTION` sonraki her alan); veriniz pipe
kullanmıyorsa `config/patterns.json` içinden kaldırabilirsiniz.

### Yapılandırılmış kayıtlar: anlam yüklenmiş alanlar

Bazı değerler tek bir değer değil, bir kayıttır — örneğin bir devre envanteri satırı:

```
ABCDE LTD ŞTİ | 50M | METRO_ETHERNET
```

Satırın tamamını tek token'la maskelemek her şeyi gizler; analizde hâlâ gereken bilgi de
gider (kapasite aynı mı? hizmet türü aynı mı?). *Kayıt kuralı* eşleşmeyi alanlara ayırır;
her alana bir **anlam** (tip) ve bir **eylem** verilir:

| Alan | Anlam | Eylem | Sonuç |
|---|---|---|---|
| `musteri` | Müşteri | maskele | `msk-cust-4821930-1` |
| `kapasite` | Bant genişliği | koru | `50M` |
| `tur` | Hizmet türü | koru | `METRO_ETHERNET` |

Kurallar sekmesinde **Yeni kural** regex yazmadan, adım adım kurar: örnek satırları yapıştırın,
biçim (basit değer / kayıt / regex) kendiliğinden önerilir; kayıtta alanlar otomatik ayrılır
(örneğin herhangi bir kısmı fareyle seçilip **Alan yap** ile de alan olur), her alana anlam ve
eylem verilir, desen sizin için oluşturulur. İsimli gruplar içeren bir regex'ten de başlanabilir —
**Örnek üret** eşleşen bir örnek çıkarır — ve kural kaydedilmeden önce istenen sayıda satır
üzerinde canlı denenir. Kurallar sonradan düzenlenebilir.

Bir alanın token'ı yalnızca anlamına ve değerine bağlı olduğundan, alanı *Müşteri* olarak
eşleyen her kural ve her kaynakta aynı müşteri aynı token'ı alır: envanter dökümünden ve
alarm kaydından gelen maskeli veri karşılaştırılabilir kalır.

*Koru* olarak işaretlenen alanlar görünür kalır ve diğer özel kurallardan (pipe alanı kuralı
gibi) korunur. Öntanımlı tespitler (e-posta, IP, kart, …) içlerinde yine çalışır; gevşek bir
desen kişisel veri sızdıramaz. Eşleşmenin alan olmayan kısımları normal taranır. Kural satır
sınırını aşabilir olarak işaretlenmedikçe bir kayıt tek satırda eşleşir; böylece sonuç büyük bir
dosyanın bloklara nasıl bölündüğüne bağlı olmaz.

### Anlamlar: eşdeğerlik ve aile

Bir anlam, değerlerin nasıl karşılaştırılacağını belirler. İki ayarı vardır:

- **Eşdeğerlik** — aynı şeyin farklı yazımları: `50M`, `50 Mbps`, `0.05G`; `ABCDE Ltd. Şti.` ile
  `abcde ltd sti`.
- **Aile** — kökü aynı, değeri farklı olanlar. Gruplanan bir anlamın değerleri aynı token
  gövdesini paylaşır, yalnızca üye numarası farklıdır:

  ```
  ABCDE LTD ŞTİ   → msk-cust-4821930-1
  ABCDE Telekom   → msk-cust-4821930-2      kök "abcde"
  Mavi Holding    → msk-cust-7710042-1
  ```

  Maskeli metni okuyan — siz ya da bir yapay zekâ — ilk ikisinin birbirine ait olduğunu, iki
  adı da görmeden anlar. Şirket kökü yasal biçimleri (Ltd, Şti, A.Ş., GmbH …) ve genel sektör
  kelimelerini (Telekom, Bilişim, Holding …) atar, Türkçe büyük-küçük harf farkını yok sayar.

Öntanımlı anlamlar: Müşteri (köke göre gruplanır), Bant genişliği (kanonik kapasiteye göre
gruplanır), Hizmet türü, Devre no, Lokasyon, Metin, Sayı. Tespit tipleri de anlamlar
panelinden gruplanabilir — IP adresleri /24 ağına, e-posta adresleri alan adına göre. Yeni
anlamlar `config/types.json` dosyasında tutulur. Kasadaki token'lar hiç değişmez; yeni bir
ayar bundan sonra maskelenen değerlere uygulanır.

### Benzerlik notu

**Benzerlik notu** açıkken (komut satırında `--relations`), maskeleme sonuna ilişkili
token'ları — değerleri asla — listeleyen kısa bir blok ekler; yalnızca ad benzeri anlamlar için:

```
# subrosa · benzerlikler (yalnızca token, orijinal değer yok)
msk-cust-4821930-1 ~ msk-cust-5530118-1  similar 0.86
```

Bu, token gövdesinin yakalayamadığını kapsar: yazımı yakın ama farklı ailelere düşen değerler
(`ABCDE` / `ABCDEE`). Devre numarası gibi kodlar hariç tutulur; yazım benzerliği
tanımlayıcılar hakkında bir şey söylemez.

### İki kaynağı karşılaştırma

**Karşılaştır** sekmesi iki metin alır (maskeli, ham veya karışık), token'ları yerelde geri
çevirir, kayıt kurallarıyla kayıtları çıkarır ve iki kaynak arasında eşleştirir. Her alan için
bir ilişki verilir: aynı, eşdeğer (`50M` = `50 Mbps`), aynı kök, benzer (puanla) ya da farklı
(sayılarda farkla birlikte, `50M → 100M (×2)`). Kayıt dışında bulunan değerler de aynı şekilde
ilişkilendirilir. Karşılaştırma kasaya hiçbir şey yazmaz.

### Kuralların taşınması

Kurallar `config/patterns.json` dosyasında tutulur ve arayüzden JSON olarak dışa
aktarılabilir. Dışa aktarılan dosya anlamlarınızı da (`config/types.json`) taşır; böylece
*Müşteri* alanı karşı tarafta da aynı şekilde gruplanır. Eski dışa aktarımlar (düz kural
listesi) de içe aktarılabilir. İçe aktarma iki biçimde çalışır: *birleştirme* mevcut kuralları
korur ve aynı adlı olanları günceller, *üzerine yazma* mevcut kuralların tamamını değiştirir.
Hiçbir şey yazılmadan önce her kural doğrulanır.

Bu dosya yalnızca desen tanımlarını içerir, maskelenmiş hiçbir veri taşımaz.

---

## Performans

Maskeleme büyük kayıt ve döküm dosyalarına ölçeklenir:

- Satırlar birbirinden bağımsız analiz edilir; tekrar eden satırlar bir kez analiz edilir,
  büyük girdiler çalışan süreçlere dağıtılır (`SUBROSA_WORKERS`, öntanımlı: CPU sayısı − 1, en
  fazla 6; `1` kapatır). Süreçler gerektiğinde başlar, iki dakika boşta kalınca kapanır.
- Telefon tanıyıcısı, hiçbir numara planında geçerli numara olamayacak kadar kısa rakam
  gruplarını ayrıştırmadan atlar; sınır numara planı verisinden gelir, sonuç değişmez.
- Bir belgenin tüm token'ları tek kasa işleminde okunur ve oluşturulur.
- Komut satırında, satırlar arası kural içermeyen girdi bloklar hâlinde maskelenir; bellek
  kullanımı dosya boyutuyla büyümez.
- Arayüz kasayı sunucuda sayfalar ve her çalıştırmadan sonra yeniden yüklemez.

Apple M1 Pro üzerinde 50.000 satırlık karışık bir kayıt (IP, e-posta, telefon, kart, IBAN)
saniyede yaklaşık 7.800 satır hızla maskelenir (öncesinde yaklaşık 2.000); 20.000 kaydı
20.000 kayıtla karşılaştırmak 3 saniyenin altında sürer.

---

## Mimari

```
server.py              HTTP API ve arayüz sunumu (FastAPI)
masking/
  engine.py            analiz, kayıt alanları, maskeleme, geri dönüştürme, karşılaştırma
  recognizers.py       kural yükleme, doğrulama ve örneklerden desen türetme
  semantics.py         anlamlar: token etiketi, eşdeğerlik ve aile normalleştiricileri
  builder.py           kural kurucu: örnek üretme, alanlara ayırma, regex oluşturma
  similarity.py        değer ve kayıt benzerliği
  store.py             token–değer kasası (SQLite)
web/                   arayüz; harici bağımlılık içermeyen HTML, CSS ve JavaScript
config/patterns.json   özel kural tanımları
config/types.json      özel anlamlar (isteğe bağlı)
```

Tespit katmanı [Microsoft Presidio](https://github.com/microsoft/presidio) üzerine kuruludur.
Presidio değiştirilmemiş, üzerine token üretimi, kasa, kural türetme ve arayüz katmanı
eklenmiştir.

### HTTP API

Arayüzün kullandığı uç noktalar dışarıdan da çağrılabilir.

| Uç nokta | İşlevi |
|---|---|
| `POST /api/preview` | Metni analiz eder, token üretmez ve kasaya yazmaz |
| `POST /api/mask` | Metni maskeler, eşlemeleri kasaya yazar (`relations: true` benzerlik notu ekler) |
| `POST /api/unmask` | Token'ları orijinal değerlerine çevirir |
| `POST /api/compare` | İki metni kayıt kayıt, alan alan karşılaştırır |
| `GET /api/lookup` | Kasada arar, filtreler, sayfalar (`q`, `type`, `family`, `limit`, `offset`) |
| `GET /api/stats` | Kasa ve kural sayıları |
| `GET /api/lookup/export` | Kasayı CSV veya JSON olarak dışa aktarır |
| `DELETE /api/lookup` | Kasayı temizler |
| `GET /api/rules` | Tanımlı kuralları listeler |
| `POST /api/rules/infer` | Verilen örneklerden kural türetir |
| `POST /api/rules/segment` · `compose` · `sample` · `test` | Kural kurucu; hiçbir şey yazmaz |
| `POST /api/rules` | Kural ekler veya günceller |
| `GET /api/types` · `POST /api/types` · `DELETE /api/types/{type}` | Anlamlar |
| `GET /api/rules/export` · `POST /api/rules/import` | Kuralları taşır |

---

## Sınırlar

- Kişi ve kurum adı tespiti yalnızca İngilizce metinde güvenilirdir.
- İçe aktarılan kural dosyalarındaki düzenli ifadeler güvenlik açısından denetlenmez; sorunlu
  bir desen maskelemeyi yavaşlatabilir.
- Şirket kökü kurala dayalıdır: ayırt edici kelimesi aynı genel kelime olan iki şirket
  ("Türk Telekom", "Türk Bilişim" → "turk") aynı aileye düşer. Benzerlik puanları yine de
  ikisini ayırır.

---

## Geliştirme

```bash
venv/bin/python -m pip install -r requirements-dev.txt
venv/bin/python -m pytest
```

Testler geçici bir kasa üzerinde çalışır, kendi verinize dokunmaz.

## Katkı

Hata bildirimleri ve öneriler için issue açabilir, değişiklikler için pull request
gönderebilirsiniz. Özellikle yeni veri tiplerine ait kural tanımları ve farklı ülkelerin
biçim doğrulamaları katkıya açıktır.

---

## Lisans

MIT. Ayrıntılar için [LICENSE](LICENSE) dosyasına bakınız.
