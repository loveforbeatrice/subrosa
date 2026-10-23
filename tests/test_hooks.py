"""Claude Code hook'unun testleri.

Hook, gerçek motoru HTTP üzerinden çağırır; bu testler de gerçek motoru ayağa
kaldırıp hook'u ayrı bir süreç olarak çalıştırır — yani zincirin tamamını
(hook -> HTTP -> Presidio -> kasa) sınar.

Korunan garanti: izlenen bir dosyanın içeriği modele maskelenmemiş ulaşmamalı,
servis kapalıyken de sessizce geçmemeli.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / ".claude" / "hooks" / "subrosa.py"

# Kasada bulunmayan, yalnızca "bu metinde token var" demek için kullanılan değer.
ABSENT_TOKEN = "msk-mail-1234567"


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        from masking.engine import mask, unmask

        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        if self.path == "/api/mask":
            payload = {"masked": mask(body["text"])}
        elif self.path == "/api/unmask":
            payload = {"text": unmask(body["text"])}
        else:
            self.send_response(404)
            self.end_headers()
            return

        encoded = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, *args):
        pass


@pytest.fixture
def engine_server():
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def run_hook(event: dict, server: str) -> dict:
    """Hook'u ayrı süreçte çalıştırır ve verdiği JSON kararını döndürür."""
    result = subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(ROOT), "SUBROSA_SERVER": server},
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout) if result.stdout.strip() else {}


# Ulaşılamayan adres: servis kapalıyken davranışı sınamak için.
DOWN = "http://127.0.0.1:1"


# ── disk -> model: maskeleme ──────────────────────────────────────────

def test_izlenen_dosyanin_ciktisi_maskelenir(engine_server):
    event = {
        "hook_event_name": "PostToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": "cat data/musteriler.csv"},
        "tool_response": {
            "stdout": "Ahmet Yilmaz, ahmet@firma.com, 10.0.0.7",
            "stderr": "",
            "interrupted": False,
            "isImage": False,
        },
    }
    output = run_hook(event, engine_server)["hookSpecificOutput"]

    assert output["hookEventName"] == "PostToolUse"
    masked = output["updatedToolOutput"]["stdout"]
    assert "ahmet@firma.com" not in masked
    assert "10.0.0.7" not in masked
    assert "msk-" in masked
    # Bash çıktı şekli korunmalı; uymayan bir değeri Claude Code sessizce yutar.
    assert set(output["updatedToolOutput"]) == {"stdout", "stderr", "interrupted", "isImage"}


def test_izlenmeyen_dosyanin_ciktisina_dokunulmaz(engine_server):
    event = {
        "hook_event_name": "PostToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": "cat README.md"},
        "tool_response": {"stdout": "mail: ahmet@firma.com", "stderr": "",
                          "interrupted": False, "isImage": False},
    }
    assert run_hook(event, engine_server) == {}


# ── model -> disk: çözme ──────────────────────────────────────────────

def test_modelin_yazdigi_token_gercek_degere_cevrilir(engine_server):
    from masking import store

    token = store.get_or_create_token("EMAIL_ADDRESS", "ahmet@firma.com")
    event = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Write",
        "tool_input": {"file_path": "rapor.md", "content": f"ilgili kisi: {token}"},
    }
    output = run_hook(event, engine_server)["hookSpecificOutput"]

    assert output["updatedInput"]["content"] == "ilgili kisi: ahmet@firma.com"
    assert output["updatedInput"]["file_path"] == "rapor.md"


def test_tokensiz_yazma_islemine_dokunulmaz(engine_server):
    event = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Write",
        "tool_input": {"file_path": "a.py", "content": "print('selam')"},
    }
    assert run_hook(event, engine_server) == {}


# ── servis kapalıyken sessizce geçmemeli ──────────────────────────────

def test_servis_kapaliyken_izlenen_komut_reddedilir():
    event = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": "cat data/musteriler.csv"},
    }
    assert run_hook(event, DOWN)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_servis_kapaliyken_token_iceren_yazma_reddedilir():
    event = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Write",
        "tool_input": {"file_path": "r.md", "content": f"kisi: {ABSENT_TOKEN}"},
    }
    assert run_hook(event, DOWN)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_servis_kapaliyken_izlenmeyen_komut_engellenmez():
    event = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": "ls -la"},
    }
    assert run_hook(event, DOWN) == {}


# ── çıktısı değiştirilemeyen okuyucular ───────────────────────────────

def test_izlenen_dosyada_read_reddedilir(engine_server):
    event = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Read",
        "tool_input": {"file_path": "data/musteriler.xlsx"},
    }
    output = run_hook(event, engine_server)["hookSpecificOutput"]
    assert output["permissionDecision"] == "deny"
    assert "cat" in output["permissionDecisionReason"]


def test_izlenmeyen_dosyada_read_serbest(engine_server):
    event = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Read",
        "tool_input": {"file_path": "masking/engine.py"},
    }
    assert run_hook(event, engine_server) == {}
