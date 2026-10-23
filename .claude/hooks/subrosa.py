#!/usr/bin/env python3
"""Sub Rosa'yı Claude Code'un tool akışına bağlayan hook.

Üç iş yapar, hangi olayla çağrıldığına bakarak:

  PostToolUse / Bash   -> komutun çıktısını maskeler (disk -> model yolu)
  PreToolUse  / Bash   -> maskeleme servisi ayakta değilse izlenen yoldaki
                          komutu reddeder (sessizce ham veri geçmesin)
  PreToolUse  / Write|Edit -> modelin yazdığı token'ları gerçek değere çevirir
                          (model -> disk yolu)
  PreToolUse  / Read|Grep|Glob -> izlenen dosyalarda reddeder; bu tool'ların
                          çıktı şekli değiştirilemediğinden maskeleme sessizce
                          atlanırdı. Model yerine 'cat' kullanır, o maskelenir.

Bağımlılığı yoktur; maskelemeyi ayakta duran Sub Rosa sunucusuna HTTP ile
sorar, böylece her tool çağrısında Presidio'yu yeniden kurma maliyeti çıkmaz.

Ayarlar: .claude/subrosa-hooks.json
  {"server": "http://127.0.0.1:8600", "watch": ["data/**", "*.xlsx"]}
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from fnmatch import fnmatch
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
CONFIG_PATH = PROJECT / "subrosa-hooks.json"

DEFAULTS = {
    "server": "http://127.0.0.1:8600",
    # data/ kasanın kendisini de barındırır: lookup.db tüm gerçek değerleri tutar.
    "watch": ["data/**", "*.xlsx", "*.xls", "*.csv"],
}

UNMASKED_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
BLOCKED_READERS = ("Read", "Grep", "Glob")
# Bu tool girdilerinde model metin yazar; token'lar burada çözülür.
TEXT_FIELDS = ("content", "new_string", "old_string", "new_source")


def config() -> dict:
    settings = dict(DEFAULTS)
    try:
        settings.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    # Testler ve farklı portta çalışan kurulumlar için; dosyadan da önce gelir.
    if os.environ.get("SUBROSA_SERVER"):
        settings["server"] = os.environ["SUBROSA_SERVER"]
    return settings


def call(settings: dict, endpoint: str, text: str) -> str | None:
    """Sunucudan maskeleme/çözme ister. Ulaşılamazsa None döner."""
    request = urllib.request.Request(
        f"{settings['server'].rstrip('/')}/api/{endpoint}",
        data=json.dumps({"text": text}).encode("utf-8"),
        headers={"content-type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = json.load(response)
    except (urllib.error.URLError, OSError, ValueError):
        return None
    return payload.get("masked" if endpoint == "mask" else "text")


def watched(settings: dict, text: str) -> bool:
    """Metin izlenen bir yola değiniyor mu?

    shortcut: komut metninde yolu arar, komutun gerçekte ne okuduğunu bilmez —
    `cat $VAR` veya bir script üzerinden dolaylı okuma yakalanmaz. Kapsamı
    garanti etmek gerekirse watch yerine tüm Bash çıktısını maskelemeye geçilir.
    """
    patterns = settings.get("watch") or []
    if not patterns:
        return False

    words = text.replace("'", " ").replace('"', " ").replace("=", " ").split()
    for word in words:
        candidate = word.lstrip("./")
        for pattern in patterns:
            if fnmatch(candidate, pattern) or fnmatch(os.path.basename(candidate), pattern):
                return True
    return False


def emit(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False))


def deny(event: str, reason: str) -> None:
    emit({"hookSpecificOutput": {
        "hookEventName": event,
        "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }})


def handle_post_tool_use(event: dict, settings: dict) -> None:
    response = event.get("tool_response")
    if event.get("tool_name") != "Bash" or not isinstance(response, dict):
        return
    if not watched(settings, event.get("tool_input", {}).get("command", "")):
        return

    stdout = response.get("stdout") or ""
    if not stdout.strip():
        return

    masked = call(settings, "mask", stdout)
    if masked is None:
        # Çıktı bu noktada zaten üretildi ve PostToolUse'da engellemek onu modelden
        # saklamıyor; bu yüzden gerçek koruma PreToolUse tarafındaki ret.
        return

    updated = dict(response)
    updated["stdout"] = masked
    emit({"hookSpecificOutput": {
        "hookEventName": "PostToolUse",
        "updatedToolOutput": updated,
        "additionalContext": (
            "Bu çıktıdaki hassas değerler msk-* token'larıyla maskelendi. "
            "Token'ları aynen koru, çözmeye çalışma; dosyaya yazarken de token "
            "kullan, gerçek değere Sub Rosa kendisi çevirir."
        ),
    }})


def handle_pre_tool_use(event: dict, settings: dict) -> None:
    tool = event.get("tool_name", "")
    tool_input = event.get("tool_input", {}) or {}

    if tool == "Bash":
        command = tool_input.get("command", "")
        if watched(settings, command) and call(settings, "mask", "ping") is None:
            deny("PreToolUse",
                 "Sub Rosa maskeleme servisi yanıt vermiyor, bu komutun çıktısı "
                 "maskelenemez. Sunucuyu başlat: venv/bin/uvicorn server:app --port 8600")
        return

    if tool in BLOCKED_READERS:
        target = " ".join(
            str(tool_input.get(key, "")) for key in ("file_path", "path", "pattern", "glob")
        )
        if watched(settings, target):
            deny("PreToolUse",
                 f"{tool} çıktısı maskelenemiyor. Bu dosyayı 'cat' ile Bash üzerinden "
                 "oku; o yolda içerik maskelenerek gelir.")
        return

    if tool in UNMASKED_TOOLS:
        present = [key for key in TEXT_FIELDS if isinstance(tool_input.get(key), str)]
        if not any("msk-" in tool_input[key] for key in present):
            return  # çözülecek token yok, girdiye hiç dokunma

        updated = dict(tool_input)
        for key in present:
            restored = call(settings, "unmask", tool_input[key])
            if restored is None:
                deny("PreToolUse",
                     "Sub Rosa servisi yanıt vermiyor, token'lar gerçek değere "
                     "çevrilemiyor; dosya token'larla yazılmasın diye durduruldu.")
                return
            updated[key] = restored

        emit({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "updatedInput": updated,
        }})


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0

    settings = config()
    name = event.get("hook_event_name")
    if name == "PostToolUse":
        handle_post_tool_use(event, settings)
    elif name == "PreToolUse":
        handle_pre_tool_use(event, settings)
    return 0


if __name__ == "__main__":
    sys.exit(main())
