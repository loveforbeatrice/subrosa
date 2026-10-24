"""Yerel benzerlik testleri: değer ilişkileri, ölçeklenen çift bulma, kayıt hizalama."""

import random
import time

import pytest

from masking import similarity
from masking.similarity import align_records, compare_values, cross_values, similar_pairs


def _relation(entity_type, a, b, **kwargs):
    return compare_values(entity_type, a, b, **kwargs)["relation"]


# ── compare_values ───────────────────────────────────────────────────


def test_ayni_koklu_musteriler_aile_sayilir():
    result = compare_values("CUSTOMER", "ABCDE LTD ŞTİ", "ABCDE Telekom")
    assert result == {"relation": "family", "score": 0.92, "shared": ["abcde"], "delta": None}


def test_yazim_hatali_musteri_benzer_sayilir():
    result = compare_values("CUSTOMER", "ABCDE LTD", "ABCDEE Ltd")
    assert result["relation"] == "similar"
    assert 0.6 <= result["score"] < 0.92


def test_farkli_musteriler_farkli_sayilir():
    result = compare_values("CUSTOMER", "ABCDE Telekom", "Mavi Holding")
    assert result["relation"] == "different"
    assert result["score"] < 0.6 and result["shared"] == []


def test_ayni_hizin_farkli_yazimi_ayni_sayilir():
    assert compare_values("BANDWIDTH", "50M", "50 Mbps") == {
        "relation": "same", "score": 0.97, "shared": [], "delta": None}


def test_farkli_hiz_oran_ve_fark_metni_verir():
    assert compare_values("BANDWIDTH", "50M", "100M") == {
        "relation": "different", "score": 0.5, "shared": [], "delta": "50M → 100M (×2)"}
    assert compare_values("BANDWIDTH", "1G", "100 Mbps")["delta"] == "1G → 100M (×0.1)"


def test_farkli_sayi_artis_metni_verir():
    result = compare_values("NUMBER", "120", "150")
    assert result["relation"] == "different"
    # Adet kimlik değildir: oran skoru kalır.
    assert result["score"] == 0.8 and result["delta"] == "120 → 150 (+30)"
    assert compare_values("NUMBER", "150", "120")["delta"] == "150 → 120 (-30)"


@pytest.mark.parametrize("entity_type, a, b", [
    ("RECORD_ID", "1000123", "1000124"),
    ("PHONE_NUMBER", "0532 123 45 67", "0532 123 45 68"),
    ("CREDIT_CARD", "4111111111111111", "4111111111111112"),
])
def test_bir_hane_farkli_kimlik_skor_almaz(entity_type, a, b):
    # min/max oranı 1.00 çıkıyordu; kimlikte yakınlık anlamsız.
    assert compare_values(entity_type, a, b)["score"] == 0.0


def test_sayi_isareti_ve_ondaligi_korunur():
    assert compare_values("NUMBER", "12,5", "125") == {
        "relation": "different", "score": 0.1, "shared": [], "delta": "12.5 → 125 (+112.5)"}
    result = compare_values("NUMBER", "-40", "40")
    assert (result["score"], result["delta"]) == (0.0, "-40 → 40 (+80)")
    # Negatiflerde oran 1'i aşmasın.
    assert compare_values("NUMBER", "-20", "-40")["score"] == 0.5
    assert _relation("NUMBER", "0,5", "5") == "different"
    assert _relation("NUMBER", "1.250,00", "125000") == "different"
    assert _relation("NUMBER", "1.250,00", "1250") == "same"
    assert _relation("NUMBER", "1,250.00", "1.250") == "same"


def test_noktali_kimlik_ondalik_sayilmaz():
    result = compare_values("RECORD_ID", "2023.10", "2023.1")
    assert (result["relation"], result["score"]) == ("different", 0.0)
    assert _relation("RECORD_ID", "2023.100", "2023.1") == "different"


def test_birimsiz_hiz_metin_olarak_karsilastirilir():
    result = compare_values("BANDWIDTH", "Gigabit", "Gigabit Ethernet")
    assert result["delta"] is None
    assert result["relation"] == "similar"


def test_birebir_ayni_deger_esit():
    assert compare_values("CUSTOMER", "Mavi", "Mavi")["relation"] == "equal"
    assert compare_values("CUSTOMER", "Mavi", "Mavi")["score"] == 1.0


def test_turkce_buyuk_kucuk_harf_farki_ayni_sayilir():
    assert _relation("CUSTOMER", "İSTANBUL ENERJİ", "istanbul enerji") == "same"
    assert _relation("CUSTOMER", "KILIÇ LTD ŞTİ", "Kılıç Ltd Şti") == "same"
    assert _relation("CUSTOMER", "Kılıç Ltd", "KILIÇ Telekom") == "family"


def test_kelime_dizisi_onek_ise_benzer():
    result = compare_values("CUSTOMER", "Mavi Bilişim", "Mavi Bulut Bilişim")
    assert result["relation"] == "similar" and result["score"] >= 0.85
    assert result["shared"] == ["mavi"]


def test_kelime_sirasi_degisse_de_benzer():
    assert _relation("CUSTOMER", "Mavi Abcde", "Abcde Mavi") == "similar"


def test_esik_parametresi_karari_degistirir():
    assert _relation("CUSTOMER", "ABCDE LTD", "ABCDEE Ltd", threshold=0.95) == "different"


def test_bos_degerler_cokmez():
    assert compare_values("CUSTOMER", "", "")["relation"] == "equal"
    assert compare_values("CUSTOMER", "", "Mavi")["relation"] == "different"
    assert compare_values("CUSTOMER", "!!!", "???")["relation"] == "different"
    assert compare_values("BANDWIDTH", "", "50M")["relation"] == "different"


def test_cok_uzun_degerler_cokmez_ve_esit_sayilmaz():
    long_a, long_b = "Mavi " * 2000, "Mavi " * 2000 + "Kuzey"
    result = compare_values("CUSTOMER", long_a, long_b)
    assert result["score"] < 1.0
    digits = compare_values("RECORD_ID", "9" * 5000, "9" * 5000 + "1")
    assert digits["relation"] != "equal" and digits["score"] < 1.0


def test_bilinmeyen_tip_metin_gibi_karsilastirilir():
    assert _relation("BILINMEYEN_TIP", "Kuzey Hat", "Kuzey Hat") == "equal"
    assert _relation("BILINMEYEN_TIP", "Kuzey-Hat-01", "Kuzey-Hat-02") == "similar"


def test_skor_iki_haneli_ve_sinirli():
    for a, b in [("ABCDE", "ABCDF"), ("Mavi", "Kuzey"), ("x", "xy")]:
        score = compare_values("CUSTOMER", a, b)["score"]
        assert 0 <= score <= 1 and round(score, 2) == score


# ── similar_pairs ────────────────────────────────────────────────────


def test_benzer_ciftler_aile_ve_benzeri_bulur():
    values = ["ABCDE LTD ŞTİ", "Mavi Holding", "ABCDE Telekom", "ABCDEE Ltd", "Kuzey Enerji",
              "ABCDE LTD ŞTİ"]
    pairs = similar_pairs("CUSTOMER", values)
    found = {(i, j): info["relation"] for i, j, info in pairs}
    assert found[(0, 2)] == "family"
    assert found[(0, 3)] == "similar"
    assert all(i < j for i, j in found)
    # Birebir aynı değerler (0 ve 5) raporlanmaz, Mavi/Kuzey hiçbir çiftte yok.
    assert (0, 5) not in found
    assert not {1, 4, 5} & {x for pair in found for x in pair}


def test_ciftler_skora_gore_sirali():
    values = ["ABCDE LTD", "ABCDE A.Ş.", "ABCDEE Ltd", "abcde ltd", "Mavi", "Mavi Bulut"]
    pairs = similar_pairs("CUSTOMER", values)
    keys = [(-info["score"], i, j) for i, j, info in pairs]
    assert keys == sorted(keys)
    assert pairs[0][2]["relation"] == "same"


def test_her_deger_en_fazla_top_k_kendi_esini_getirir():
    values = ["ABCDE"] + [f"ABCDE Şube{i} Ltd" for i in range(20)]
    pairs = similar_pairs("CUSTOMER", values, top_k=2)
    partners = {}
    for i, j, _ in pairs:
        partners.setdefault(i, set()).add(j)
        partners.setdefault(j, set()).add(i)
    # Her şube kökünü bulur; kök çok çiftte görünebilir ama hiçbir değer dışarıda kalmaz.
    assert all(i in partners for i in range(len(values)))
    assert len(pairs) <= 2 * len(values)


def test_bos_girdi_ve_bos_degerler():
    assert similar_pairs("CUSTOMER", []) == []
    assert similar_pairs("CUSTOMER", ["", "", " "]) == []
    assert similar_pairs("CUSTOMER", ["Mavi", "Mavi"]) == []
    assert similar_pairs("CUSTOMER", ["Mavi", "Mavi Bulut"], top_k=0) == []


def test_ayni_hiz_yazimlari_eslesir():
    pairs = similar_pairs("BANDWIDTH", ["50M", "100M", "50 Mbps", "0.1G"])
    found = {(i, j): info["relation"] for i, j, info in pairs}
    assert found == {(0, 2): "same", (1, 3): "same"}


def test_buyuk_ayni_kova_kare_patlamasi_yapmaz():
    # 5120 farklı yazım, hepsi aynı eşdeğerlik anahtarında ("abcde"): O(n²) çift olurdu.
    casings = ["".join(c.upper() if mask >> k & 1 else c for k, c in enumerate("abcde"))
               for mask in range(32)]
    values = [f"{word}{mark * n}" for word in casings for mark in "!?.,;:-_/*+#$%&=~^|@" for n in
              range(1, 9)]
    start = time.perf_counter()
    pairs = similar_pairs("CUSTOMER", values, top_k=3)
    assert time.perf_counter() - start < 2
    assert {info["relation"] for _, _, info in pairs} == {"same"}
    assert len(pairs) <= 3 * len(values)
    assert {x for i, j, _ in pairs for x in (i, j)} == set(range(len(values)))


def _company_names(count, seed=42):
    rnd = random.Random(seed)
    letters = "abcdefghijklmnoprstuvyzçğıöşü"
    suffixes = ["Ltd Şti", "A.Ş.", "Telekom", "Bilişim", "Holding", "Enerji A.Ş.", ""]
    names = []
    while len(names) < count:
        if names and rnd.random() < 0.1:
            word = list(rnd.choice(names).split()[0])
            word[rnd.randrange(len(word))] = rnd.choice(letters)
            names.append("".join(word).title() + " " + rnd.choice(suffixes))
            continue
        words = ["".join(rnd.choice(letters) for _ in range(rnd.randint(4, 9))).title()
                 for _ in range(rnd.randint(1, 2))]
        names.append(" ".join(words) + " " + rnd.choice(suffixes))
    return names


def test_aday_uretimi_kaba_kuvvetle_ayni_ciftleri_bulur():
    values = list(dict.fromkeys(_company_names(1500, seed=7)))
    kind = similarity._Kind("CUSTOMER")
    profiles = [similarity._Profile(kind, v) for v in values]
    truth = {(i, j) for i in range(len(values)) for j in range(i + 1, len(values))
             if similarity._relate(profiles[i], profiles[j], 0.6)[0] in similarity._RELATED}
    got = {(i, j) for i, j, _ in similar_pairs("CUSTOMER", values, top_k=50)}
    assert truth
    assert len(truth & got) >= 0.95 * len(truth)
    assert got <= truth


def test_yirmi_bin_musteri_hizla_eslesir():
    values = _company_names(20_000)
    start = time.perf_counter()
    pairs = similar_pairs("CUSTOMER", values)
    assert time.perf_counter() - start < 5
    assert pairs and all(info["relation"] in ("same", "family", "similar") for _, _, info in pairs)


# ── align_records ────────────────────────────────────────────────────


def _record(customer, bandwidth, service, rule="DEVRE"):
    return {"rule": rule, "fields": [
        {"name": "musteri", "type": "CUSTOMER", "action": "mask", "value": customer},
        {"name": "kapasite", "type": "BANDWIDTH", "action": "keep", "value": bandwidth},
        {"name": "tur", "type": "SERVICE_TYPE", "action": "keep", "value": service},
    ]}


def test_kayitlar_eslesir_ve_alan_farklari_gorunur():
    a = [_record("ABCDE LTD ŞTİ", "50M", "METRO_ETHERNET"), _record("Mavi Holding", "1G", "MPLS")]
    b = [_record("Mavi Holding", "1G", "MPLS"), _record("ABCDE Telekom", "100M", "METRO_ETHERNET")]
    result = align_records(a, b)
    assert [(p["a"], p["b"]) for p in result["pairs"]] == [(0, 1), (1, 0)]
    first = {f["name"]: f for f in result["pairs"][0]["fields"]}
    assert first["musteri"]["relation"] == "family"
    assert first["kapasite"]["relation"] == "different"
    assert first["kapasite"]["delta"] == "50M → 100M (×2)"
    assert first["tur"]["relation"] == "equal"
    assert first["musteri"]["action"] == "mask" and first["kapasite"]["type"] == "BANDWIDTH"
    assert result["pairs"][1]["score"] == 1.0
    assert result["only_a"] == [] and result["only_b"] == []


def test_ayni_ozellikli_farkli_musteriler_eslesmez():
    result = align_records([_record("ABCDE", "50M", "MPLS")], [_record("Kuzey Enerji", "50M", "MPLS")])
    assert result == {"pairs": [], "only_a": [0], "only_b": [0]}


def test_farkli_kurallar_eslesmez():
    result = align_records([_record("ABCDE", "50M", "MPLS", rule="A")],
                           [_record("ABCDE", "50M", "MPLS", rule="B")])
    assert result["pairs"] == [] and result["only_a"] == [0] and result["only_b"] == [0]


def test_yinelenen_kayitlar_bire_bir_eslesir():
    a = [_record("ABCDE", "50M", "MPLS") for _ in range(30)]
    b = [_record("ABCDE", "50M", "MPLS") for _ in range(25)]
    result = align_records(a, b)
    assert len(result["pairs"]) == 25
    assert len({p["b"] for p in result["pairs"]}) == 25
    assert len(result["only_a"]) == 5 and result["only_b"] == []


def test_bir_hane_farkli_kimlik_yanlis_kaydi_eslemez():
    def record(record_id, customer, bandwidth):
        return {"rule": "DEVRE", "fields": [
            {"name": "kayit", "type": "RECORD_ID", "action": "mask", "value": record_id},
            {"name": "musteri", "type": "CUSTOMER", "action": "mask", "value": customer},
            {"name": "kapasite", "type": "BANDWIDTH", "action": "keep", "value": bandwidth},
        ]}

    a = [record("1000123", "ABCDE LTD", "50M")]
    b = [record("1000123", "ABCDE Telekom", "100M"), record("1000124", "ABCDE LTD", "50M")]
    result = align_records(a, b)
    assert [(p["a"], p["b"]) for p in result["pairs"]] == [(0, 0)]
    assert result["only_b"] == [1]
    # Kapasitede oran skoru kalır.
    assert {f["name"]: f["score"] for f in result["pairs"][0]["fields"]}["kapasite"] == 0.5


def test_ayni_kimlikli_kayitta_adet_farki_gorunur():
    def record(count, bandwidth=None):
        fields = [{"name": "kayit", "type": "RECORD_ID", "action": "mask", "value": "1000123"},
                  {"name": "adet", "type": "NUMBER", "action": "keep", "value": count}]
        if bandwidth:
            fields.append({"name": "hiz", "type": "BANDWIDTH", "action": "keep", "value": bandwidth})
        return {"rule": "R", "fields": fields}

    result = align_records([record("24")], [record("48")])
    assert [(p["a"], p["b"], p["score"]) for p in result["pairs"]] == [(0, 0, 0.75)]
    adet = {f["name"]: f for f in result["pairs"][0]["fields"]}["adet"]
    assert (adet["relation"], adet["score"], adet["delta"]) == ("different", 0.5, "24 → 48 (+24)")
    result = align_records([record("24", "50M")], [record("25", "100M")])
    assert [(p["a"], p["b"], p["score"]) for p in result["pairs"]] == [(0, 0, 0.82)]


def test_en_iyi_eslesme_once_alinir():
    a = [_record("ABCDE", "50M", "MPLS")]
    b = [_record("ABCDE Telekom", "100M", "VPN"), _record("ABCDE", "50M", "MPLS")]
    result = align_records(a, b)
    assert [(p["a"], p["b"]) for p in result["pairs"]] == [(0, 1)]
    assert result["only_b"] == [0]


def test_eksik_alan_ve_bos_kayit_cokmez():
    a = [{"rule": "R", "fields": [{"name": "musteri", "type": "CUSTOMER", "action": "mask",
                                   "value": "ABCDE"}]}, {"rule": "R"}]
    b = [_record("ABCDE", "50M", "MPLS", rule="R")]
    result = align_records(a, b, threshold=0.3)
    assert [(p["a"], p["b"]) for p in result["pairs"]] == [(0, 0)]
    missing = {f["name"]: f for f in result["pairs"][0]["fields"]}["kapasite"]
    assert missing["a"] == "" and missing["relation"] == "different"
    assert align_records([], []) == {"pairs": [], "only_a": [], "only_b": []}


def _circuits(count, seed):
    rnd = random.Random(seed)
    customers = _company_names(300, seed=3)
    return [{"rule": "DEVRE", "fields": [
        {"name": "devre", "type": "CIRCUIT_ID", "action": "mask", "value": f"IST-{i:06d}"},
        {"name": "musteri", "type": "CUSTOMER", "action": "mask", "value": rnd.choice(customers)},
        {"name": "kapasite", "type": "BANDWIDTH", "action": "keep",
         "value": rnd.choice(["10M", "50M", "100M", "1G"])},
    ]} for i in range(count)]


def test_devre_numarasiyla_buyuk_hizalama_dogru_ve_hizli():
    a = _circuits(20_000, seed=1)
    b = [{"rule": r["rule"], "fields": [dict(f) for f in r["fields"]]} for r in a]
    random.Random(2).shuffle(b)
    for record in b[:2000]:
        record["fields"][2]["value"] = "200M"
    start = time.perf_counter()
    result = align_records(a, b)
    assert time.perf_counter() - start < 10
    assert len(result["pairs"]) == 20_000
    assert all(a[p["a"]]["fields"][0]["value"] == b[p["b"]]["fields"][0]["value"]
               for p in result["pairs"])


def test_hizalama_deterministik():
    a = [_record(n, "50M", "MPLS") for n in _company_names(300, seed=5)]
    b = [_record(n, "50M", "MPLS") for n in _company_names(300, seed=6)]
    assert align_records(a, b) == align_records(a, b)


# ── cross_values ─────────────────────────────────────────────────────


def test_capraz_degerler_en_iyi_esi_bulur():
    result = cross_values(
        {"CUSTOMER": ["ABCDE LTD ŞTİ", "Mavi Holding", "Kuzey"], "BANDWIDTH": ["50M"], "TEXT": ["x"]},
        {"CUSTOMER": ["ABCDE Telekom", "Mavi Holding", "Güney"], "BANDWIDTH": ["50 Mbps", "100M"]},
    )
    assert result == [
        {"type": "BANDWIDTH", "relation": "same", "score": 0.97, "a": "50M", "b": "50 Mbps"},
        {"type": "CUSTOMER", "relation": "equal", "score": 1.0, "a": "Mavi Holding",
         "b": "Mavi Holding"},
        {"type": "CUSTOMER", "relation": "family", "score": 0.92, "a": "ABCDE LTD ŞTİ",
         "b": "ABCDE Telekom"},
    ]


def test_capraz_degerler_yinelenenleri_ve_bosu_tekler():
    result = cross_values({"CUSTOMER": ["Mavi", "Mavi", ""]}, {"CUSTOMER": ["Mavi", ""]})
    assert result == [{"type": "CUSTOMER", "relation": "equal", "score": 1.0, "a": "Mavi",
                       "b": "Mavi"}]


@pytest.mark.parametrize("count", [20_000])
def test_capraz_degerler_olceklenir(count):
    names = _company_names(count)
    start = time.perf_counter()
    result = cross_values({"CUSTOMER": names[: count // 2]}, {"CUSTOMER": names[count // 2:]})
    assert time.perf_counter() - start < 5
    assert all(r["relation"] != "different" for r in result)


def test_eski_number_ayarli_telefon_bir_farkla_baska_kayda_eslenmez(tmp_path, monkeypatch):
    from masking import semantics, similarity

    monkeypatch.setattr(semantics, "TYPES_PATH", tmp_path / "types.json")
    semantics.upsert_type({"type": "PHONE_NUMBER", "slug": "tel", "normalize": "number"})
    assert similarity.compare_values("PHONE_NUMBER", "0532 123 45 67", "0532 123 45 68")["score"] == 0


def test_uzun_bosluklu_deger_kapasite_olarak_cozulmez_ve_takilmaz():
    import time

    from masking import semantics

    start = time.perf_counter()
    assert semantics.bandwidth_kbps("1.000" + " " * 1000 + "Mbps!") is None
    assert time.perf_counter() - start < 0.05
