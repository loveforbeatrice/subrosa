from __future__ import annotations

import csv
import io
import json
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from masking import store
from masking.engine import (
    NER_ENTITIES,
    RELIABLE_ENTITIES,
    analyze_spans,
    mask_with_stats,
    reload_custom_recognizers,
    unmask,
)
from masking.recognizers import (
    CONFIG_PATH,
    delete_rule_definition,
    import_rule_definitions,
    infer_pattern_from_examples,
    load_rule_definitions,
    upsert_rule_definition,
)

WEB_DIR = Path(__file__).resolve().parent / "web"

app = FastAPI(title="Mask", docs_url=None, redoc_url=None)


class ManualSpan(BaseModel):
    text: str
    entity_type: str = "MANUAL"


class MaskRequest(BaseModel):
    text: str
    include_ner: bool = False
    # Kullanıcının elle yaptığı düzeltmeler: hariç tutulacak değerler ve
    # otomatik yakalanmadığı hâlde maskelenmesi istenen değerler.
    exclude: list[str] = []
    include: list[ManualSpan] = []


class TextRequest(BaseModel):
    text: str


class InferRequest(BaseModel):
    examples: list[str]


class RuleRequest(BaseModel):
    entity_type: str
    # Desen ya da deny_list'ten en az biri gerekir; doğrulama motorda yapılır.
    regex: str = ""
    score: float = 0.8
    context: list[str] = []
    # Regex yazmadan düz değer listesiyle maskeleme (müşteri adları, kod adları).
    deny_list: list[str] = []
    enabled: bool = True
    # Desenin satır sınırını aşmasına izin verir; metin bölmeyi de kapatır.
    multiline: bool = False
    # Açıklama dile gömülmez; boş bırakıldığında arayüz yerelleştirilmiş bir
    # etiket gösterir. Paylaşılan kurallarda kullanıcı kendi metnini yazabilir.
    description: str = ""


class ImportRequest(BaseModel):
    definitions: list[dict]
    mode: str = "merge"


def _overrides(req: MaskRequest) -> dict:
    """Önizleme ve maskeleme aynı seçenekleri alsın diye tek yerden üretilir."""
    return {
        "include_ner": req.include_ner,
        "exclude": req.exclude,
        "include": [span.model_dump() for span in req.include],
    }


@app.post("/api/mask")
def api_mask(req: MaskRequest):
    if not req.text.strip():
        raise HTTPException(400, "err.emptyText")
    masked, stats = mask_with_stats(req.text, **_overrides(req))
    return {"masked": masked, "stats": stats}


@app.post("/api/preview")
def api_preview(req: MaskRequest):
    if not req.text.strip():
        return {"spans": []}
    return {"spans": analyze_spans(req.text, **_overrides(req))}


@app.post("/api/unmask")
def api_unmask(req: TextRequest):
    if not req.text.strip():
        raise HTTPException(400, "err.emptyText")
    return {"text": unmask(req.text)}


@app.get("/api/lookup")
def api_lookup():
    return {"rows": store.list_all()}


@app.delete("/api/lookup/entry/{token}")
def api_lookup_delete(token: str):
    if not store.delete_token(token):
        raise HTTPException(404, "err.tokenNotFound")
    return {"ok": True}


@app.delete("/api/lookup")
def api_lookup_clear():
    store.clear_all()
    return {"ok": True}


@app.get("/api/lookup/export")
def api_lookup_export(format: str = "json"):
    rows = store.list_all()
    if format == "csv":
        buffer = io.StringIO()
        writer = csv.DictWriter(
            buffer, fieldnames=["token", "entity_type", "original_value", "created_at"]
        )
        writer.writeheader()
        writer.writerows(rows)
        return Response(
            content=buffer.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="lookup_table.csv"'},
        )
    return Response(
        content=json.dumps(rows, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="lookup_table.json"'},
    )


@app.get("/api/entities")
def api_entities():
    return {
        "reliable": RELIABLE_ENTITIES,
        "ner": NER_ENTITIES,
        "custom": [d["entity_type"] for d in load_rule_definitions()],
    }


@app.get("/api/rules")
def api_rules():
    return {"rules": load_rule_definitions()}


@app.post("/api/rules/infer")
def api_rules_infer(req: InferRequest):
    examples = [e.strip() for e in req.examples if e.strip()]
    if not examples:
        raise HTTPException(400, "err.needExample")
    try:
        return {"regex": infer_pattern_from_examples(examples)}
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/api/rules")
def api_rules_upsert(req: RuleRequest):
    entity_type = req.entity_type.strip().upper().replace(" ", "_")
    if not entity_type:
        raise HTTPException(400, "err.needName")

    patterns = (
        [{"name": f"{entity_type.lower()}_pattern", "regex": req.regex, "score": req.score}]
        if req.regex.strip()
        else []
    )
    try:
        upsert_rule_definition(
            {
                "entity_type": entity_type,
                "description": req.description,
                "patterns": patterns,
                "deny_list": [term.strip() for term in req.deny_list if term.strip()],
                "context": req.context,
                "enabled": req.enabled,
                "multiline": req.multiline,
            }
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    reload_custom_recognizers()
    return {"ok": True, "entity_type": entity_type}


@app.delete("/api/rules/{entity_type}")
def api_rules_delete(entity_type: str):
    delete_rule_definition(entity_type)
    reload_custom_recognizers()
    return {"ok": True}


@app.get("/api/rules/export")
def api_rules_export():
    content = CONFIG_PATH.read_text(encoding="utf-8") if CONFIG_PATH.exists() else "[]"
    return Response(
        content=content,
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="subrosa_rules.json"'},
    )


@app.post("/api/rules/import")
def api_rules_import(req: ImportRequest):
    if req.mode not in ("merge", "replace"):
        raise HTTPException(400, "err.badMode")
    try:
        count = import_rule_definitions(req.definitions, mode=req.mode)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    reload_custom_recognizers()
    return {"ok": True, "count": count}


@app.get("/")
def index():
    return FileResponse(WEB_DIR / "index.html")


app.mount("/", StaticFiles(directory=WEB_DIR), name="static")
