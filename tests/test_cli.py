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
