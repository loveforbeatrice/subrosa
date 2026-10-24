import json

from masking import store
from masking.cli import main


def _run(argv, capsys):
    code = main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_mask_dosyadan_okur_dosyaya_yazar(tmp_path, capsys):
    source = tmp_path / "in.txt"
    target = tmp_path / "out.txt"
    source.write_text("sunucu 10.10.10.10", encoding="utf-8")

    code, _, _ = _run(["mask", str(source), "-o", str(target)], capsys)
    assert code == 0
    assert "10.10.10.10" not in target.read_text(encoding="utf-8")


def test_mask_ve_unmask_gidis_donusu(tmp_path, capsys):
    source = tmp_path / "in.txt"
    masked = tmp_path / "masked.txt"
    restored = tmp_path / "restored.txt"
    original = "sunucu 10.10.10.10 mail a@b.com"
    source.write_text(original, encoding="utf-8")

    _run(["mask", str(source), "-o", str(masked)], capsys)
    _run(["unmask", str(masked), "-o", str(restored)], capsys)
    assert restored.read_text(encoding="utf-8") == original


def test_json_ciktisi_istatistik_icerir(tmp_path, capsys):
    source = tmp_path / "in.txt"
    source.write_text("sunucu 10.10.10.10", encoding="utf-8")

    _, out, _ = _run(["mask", str(source), "--json"], capsys)
    payload = json.loads(out)
    assert payload["stats"] == {"IP_ADDRESS": 1}
    assert "10.10.10.10" not in payload["masked"]


def test_exclude_ve_include_secenekleri(tmp_path, capsys):
    source = tmp_path / "in.txt"
    source.write_text("sunucu 10.10.10.10 kod ABC-999", encoding="utf-8")

    _, out, _ = _run(
        ["mask", str(source), "--exclude", "10.10.10.10", "--include", "ABC-999"], capsys
    )
    assert "10.10.10.10" in out
    assert "ABC-999" not in out


def test_bos_girdi_hata_verir(tmp_path, capsys):
    source = tmp_path / "empty.txt"
    source.write_text("   ", encoding="utf-8")

    code, _, err = _run(["mask", str(source)], capsys)
    assert code == 1
    assert "boş" in err


def test_cozulemeyen_token_uyarilir(tmp_path, capsys):
    source = tmp_path / "in.txt"
    source.write_text("msk-ip-1111111 bilinmiyor", encoding="utf-8")

    _, out, err = _run(["unmask", str(source)], capsys)
    assert "msk-ip-1111111" in out
    assert "bulunamadı" in err


def test_vault_list_json(capsys):
    store.get_or_create_token("IP_ADDRESS", "10.0.0.1")
    _, out, _ = _run(["vault", "list", "--format", "json"], capsys)
    rows = json.loads(out)
    assert rows[0]["original_value"] == "10.0.0.1"


def test_vault_clear_onay_ister(capsys):
    store.get_or_create_token("IP_ADDRESS", "10.0.0.1")

    code, _, err = _run(["vault", "clear"], capsys)
    assert code == 1
    assert len(store.list_all()) == 1

    code, _, _ = _run(["vault", "clear", "--yes"], capsys)
    assert code == 0
    assert store.list_all() == []


def test_rules_infer(capsys):
    _, out, _ = _run(["rules", "infer", "AC-12345", "AC-67890"], capsys)
    assert out.strip().startswith(r"\b")


# ── akış, benzerlik notu, kural dosyası biçimi ───────────────────────

def test_akis_modu_tek_seferlik_maskelemeyle_ayni_ciktiyi_verir(tmp_path, capsys, monkeypatch):
    from masking import cli

    lines = [f"sunucu 10.0.{i // 250}.{i % 250} mail u{i}@ornek.com" for i in range(130)]
    source = tmp_path / "in.txt"
    source.write_text("\n\n" + "\n".join(lines) + "\n", encoding="utf-8")

    _, whole, _ = _run(["mask", str(source), "--json"], capsys)
    monkeypatch.setattr(cli, "STREAM_LINES", 7)  # çok sayıda küçük blok
    _, streamed, _ = _run(["mask", str(source)], capsys)
    assert streamed == json.loads(whole)["masked"]


def test_bos_girdi_akis_modunda_da_reddedilir(tmp_path, capsys):
    source = tmp_path / "in.txt"
    source.write_text("\n  \n", encoding="utf-8")
    code, _, err = _run(["mask", str(source)], capsys)
    assert code == 1 and "boş" in err


def test_benzerlik_notu_ciktinin_sonuna_eklenir(tmp_path, capsys, rules):
    from tests.test_structured import DEVRE

    rules(DEVRE)
    source = tmp_path / "in.txt"
    source.write_text("ABCDE Teknik LTD | 50M | MPLS\nABCDEF Teknik LTD | 1G | MPLS\n", encoding="utf-8")
    _, out, _ = _run(["mask", str(source), "--relations"], capsys)
    assert "# subrosa" in out and "ABCDE" not in out


def test_kural_listesi_deger_listesi_kurallarini_da_gosterir(capsys, rules):
    from tests.test_structured import DEVRE

    rules({"entity_type": "MUSTERI", "patterns": [], "deny_list": ["ABCDE", "Mavi"]}, DEVRE)
    code, out, _ = _run(["rules", "list"], capsys)
    assert code == 0 and "[2 değer]" in out and "musteri -> CUSTOMER (mask)" in out


def test_kural_disa_aktarimi_ice_aktarilabilir(tmp_path, capsys, rules):
    from tests.test_structured import DEVRE

    rules(DEVRE)
    target = tmp_path / "rules.json"
    _run(["rules", "export", "-o", str(target)], capsys)
    assert json.loads(target.read_text(encoding="utf-8"))["version"] == 2
    rules()
    code, _, err = _run(["rules", "import", str(target)], capsys)
    assert code == 0 and "1 kural" in err


def test_eski_bolen_kural_dosyadan_ice_aktarilabilir(tmp_path, capsys, rules):
    # Hücre bölme denetiminden önce kaydedilmiş kural kişinin kendi dışa aktarımında kalır.
    from tests.test_structured import SABIT

    rules(SABIT)
    target = tmp_path / "rules.json"
    _run(["rules", "export", "-o", str(target)], capsys)
    rules()
    code, _, err = _run(["rules", "import", str(target)], capsys)
    assert code == 0 and "1 kural" in err


def test_bitisik_sayili_token_cozulemedi_sanilmaz(tmp_path, capsys):
    token = store.get_or_create_token("IP_ADDRESS", "10.1.2.3")
    source = tmp_path / "in.txt"
    source.write_text(f"connect {token}-8080 now\n", encoding="utf-8")
    _, out, err = _run(["unmask", str(source)], capsys)
    assert out == "connect 10.1.2.3-8080 now\n" and err == ""

    source.write_text(f"{token}-8080 msk-ip-1111111", encoding="utf-8")
    _, _, err = _run(["unmask", str(source)], capsys)
    assert "1 token kasada bulunamadı: msk-ip-1111111" in err


def test_vault_clear_kasayi_bellege_almaz(capsys, monkeypatch):
    import pytest

    store.get_or_create_token("IP_ADDRESS", "10.0.0.1")
    monkeypatch.setattr(store, "list_all", lambda: pytest.fail("kasa belleğe alındı"))
    code, _, err = _run(["vault", "clear"], capsys)
    assert code == 1 and "1 eşleme silinecek" in err
    code, _, err = _run(["vault", "clear", "--yes"], capsys)
    assert code == 0 and "1 eşleme silindi" in err and store.count() == 0


def test_akis_modu_benzerlik_istenmedikce_token_biriktirmez(rules):
    import io

    from masking import cli

    options = {"include_ner": False, "exclude": [], "include": []}
    source = io.StringIO("sunucu 10.0.0.1\nsunucu 10.0.0.2\n")
    stats, tokens = cli._mask_stream(source, io.StringIO(), options)
    assert stats == {"IP_ADDRESS": 2} and tokens == {}

    source.seek(0)
    _, tokens = cli._mask_stream(source, io.StringIO(), options, relations=True)
    assert set(tokens.values()) == {"IP_ADDRESS"} and len(tokens) == 2
