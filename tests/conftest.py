"""Testler gerçek kasaya dokunmasın diye her oturum için geçici bir veritabanı kullanılır."""

import shutil
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture(scope="session", autouse=True)
def temporary_vault():
    from masking import store

    with tempfile.TemporaryDirectory() as tmp:
        store.DB_PATH = Path(tmp) / "test-lookup.db"
        store.init_db()
        yield


@pytest.fixture(autouse=True)
def clean_vault():
    from masking import store

    store.clear_all()
    yield
    store.clear_all()


FIXTURES = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture(autouse=True)
def default_rules(tmp_path_factory, monkeypatch):
    """Her test depodaki sabit varsayılan kurallarla (IP_PORT, RECORD_ID, DESCRIPTION) çalışır.

    Kullanıcının config/ altındaki kuralları (ör. her sayıyı yakalayan bir kural)
    testlerin sonucunu değiştirmesin. Kopya geçici klasördedir; testin yazdığı
    kural da bir sonrakine sızmaz. 'rules' fixture'ı bunu ayrıca ezer.
    """
    from masking import engine, recognizers, semantics

    # Testin kendi tmp_path'i boş kalsın (bazı testler orada dosya yokluğunu sınar).
    folder = tmp_path_factory.mktemp("kurallar")
    for name in ("patterns.json", "types.json"):
        shutil.copy(FIXTURES / name, folder / name)
    monkeypatch.setattr(recognizers, "CONFIG_PATH", folder / "patterns.json")
    monkeypatch.setattr(semantics, "TYPES_PATH", folder / "types.json")
    engine.reload_custom_recognizers()
    yield
    engine.reload_custom_recognizers()


@pytest.fixture
def rules(tmp_path, monkeypatch):
    """Kural ve tip dosyalarını geçici klasöre yöneltir; yazıcı fonksiyonu döner.

    Gerçek config/ dosyalarına hiçbir test yazmasın diye.
    """
    from masking import engine, recognizers, semantics

    monkeypatch.setattr(recognizers, "CONFIG_PATH", tmp_path / "patterns.json")
    monkeypatch.setattr(semantics, "TYPES_PATH", tmp_path / "types.json")

    def write(*definitions):
        recognizers.save_rule_definitions(list(definitions))
        engine.reload_custom_recognizers()

    write()
    return write
