from __future__ import annotations

import csv
import io
import json
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from masking import builder, semantics, store
from masking.engine import (
    NER_ENTITIES,
    RELIABLE_ENTITIES,
    analyze_spans,
    compare_texts,
    mask_document,
    reload_custom_recognizers,
)
from masking.recognizers import (
    _rule_flags,
    delete_rule_definition,
    import_rule_definitions,
    infer_pattern_from_examples,
    load_rule_definitions,
    upsert_rule_definition,
    validate_rule_definition,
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
    # Maskeli değerler arasındaki benzerlikleri (yalnızca token) de döndür.
    relations: bool = False


class TextRequest(BaseModel):
    text: str


class InferRequest(BaseModel):
    examples: list[str]


class Field(BaseModel):
    group: str
    type: str
    action: str = "mask"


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
    ignorecase: bool = True
    # Açıklama dile gömülmez; boş bırakıldığında arayüz yerelleştirilmiş bir
    # etiket gösterir. Paylaşılan kurallarda kullanıcı kendi metnini yazabilir.
    description: str = ""
    # Doluysa kural yapılandırılmıştır: her adlandırılmış grup kendi tipini alır.
    fields: list[Field] = []
    examples: list[str] = []
    # Düzenlenirken ad değiştiyse eski kural yerinde yenilenir.
    original_name: str = ""


class ImportRequest(BaseModel):
    # Eski dışa aktarımlar düz kural listesidir; yenileri {rules, types}.
    definitions: list[dict] | dict
    mode: str = "merge"


class SampleRequest(BaseModel):
    regex: str
    ignorecase: bool = True
    multiline: bool = False


class SegmentRequest(BaseModel):
    example: str


class Selection(BaseModel):
    start: int
    end: int
    name: str = ""
    type: str = "TEXT"
    action: str = "mask"
    shape: str = "auto"  # auto | strict | loose (bkz. builder._field_regex)


class ComposeRequest(BaseModel):
    example: str
    fields: list[Selection]
    examples: list[str] = []
    anchor_line: bool = True
    fixed_width: bool = False


class TestRequest(BaseModel):
    regex: str
    fields: list[Field] = []
    lines: list[str] = []
    ignorecase: bool = True
    multiline: bool = False


class TypeRequest(BaseModel):
    type: str
    label: str = ""
    slug: str = ""
    normalize: str = "exact"
    group: str = ""


class CompareRequest(BaseModel):
    a: str
    b: str
    threshold: float = 0.6


def _overrides(req: MaskRequest) -> dict:
    """Önizleme ve maskeleme aynı seçenekleri alsın diye tek yerden üretilir."""
    return {
        "include_ner": req.include_ner,
        "exclude": req.exclude,
        "include": [span.model_dump() for span in req.include],
    }


def _flags(ignorecase: bool, multiline: bool) -> int:
    return _rule_flags({"ignorecase": ignorecase, "multiline": multiline})


@app.post("/api/mask")
def api_mask(req: MaskRequest):
    if not req.text.strip():
        raise HTTPException(400, "err.emptyText")
    return mask_document(req.text, relations=req.relations, **_overrides(req))


@app.post("/api/preview")
def api_preview(req: MaskRequest):
    if not req.text.strip():
        return {"spans": []}
    return {"spans": analyze_spans(req.text, **_overrides(req))}


@app.post("/api/unmask")
def api_unmask(req: TextRequest):
    if not req.text.strip():
        raise HTTPException(400, "err.emptyText")
    text, restored, unresolved = store.unmask_with_spans(req.text)
    return {"text": text, "restored": restored, "unresolved": unresolved}


COMPARE_LIMIT = 500


@app.post("/api/compare")
def api_compare(req: CompareRequest):
    if not req.a.strip() or not req.b.strip():
        raise HTTPException(400, "err.emptyText")
    if not 0 < req.threshold <= 1:
        raise HTTPException(400, "err.badThreshold")
    # Arayüz her bölümde birkaç yüz satır gösterir; büyük dökümlerde yanıt megabaytlarca
    # büyümesin. Sayılar summary'de tam kalır.
    return compare_texts(req.a, req.b, threshold=req.threshold, limit=COMPARE_LIMIT)


@app.get("/api/lookup")
def api_lookup(
    q: str = "",
    type: list[str] = Query(default=[]),
    family: str = "",
    limit: int = 200,
    offset: int = 0,
):
    return store.lookup_page(q=q.strip(), types=type, family=family, limit=limit, offset=offset)


@app.get("/api/stats")
def api_stats():
    return {"vault": store.count(), "rules": len(load_rule_definitions())}


@app.delete("/api/lookup/entry/{token}")
def api_lookup_delete(token: str):
    if not store.delete_token(token):
        raise HTTPException(404, "err.tokenNotFound")
    return {"ok": True}


@app.delete("/api/lookup")
def api_lookup_clear():
    store.clear_all()
    return {"ok": True}


def _export_csv():
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=store._EXPORT_FIELDS)
    writer.writeheader()
    for rows in store.iter_all():
        writer.writerows(rows)
        yield buffer.getvalue()
        buffer.seek(0)
        buffer.truncate()
    if buffer.getvalue():  # boş kasada yalnızca başlık
        yield buffer.getvalue()


def _export_json():
    # json.dumps(tüm_kayıtlar, indent=2) ile birebir aynı metin: her parça kendi
    # listesi olarak yazılıp "[\n" ve "\n]" kabuğu atılır.
    opening = "[\n"
    for rows in store.iter_all():
        yield opening + json.dumps(rows, ensure_ascii=False, indent=2)[2:-2]
        opening = ",\n"
    yield "[]" if opening == "[\n" else "\n]"


@app.get("/api/lookup/export")
def api_lookup_export(format: str = "json"):
    # Akışlı: milyonlarca kayıt ne listeye ne tek bir JSON metnine toplanır.
    if format == "csv":
        return StreamingResponse(
            _export_csv(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="lookup_table.csv"'},
        )
    return StreamingResponse(
        _export_json(),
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


# ── anlamlar (tipler) ────────────────────────────────────────────────

@app.get("/api/types")
def api_types():
    return {
        "types": sorted(semantics.registry().values(), key=lambda t: (not t["builtin"], t["type"])),
        "normalizers": list(semantics.NORMALIZERS),
    }


@app.post("/api/types")
def api_types_upsert(req: TypeRequest):
    definition = req.model_dump()
    definition["type"] = definition["type"].strip().upper().replace(" ", "_")
    if not definition["slug"]:
        definition.pop("slug")
    try:
        saved = semantics.upsert_type(definition)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True, "type": saved["type"]}


@app.delete("/api/types/{entity_type}")
def api_types_delete(entity_type: str):
    if not semantics.delete_type(entity_type):
        raise HTTPException(404, "err.typeNotFound")
    return {"ok": True}


# ── kurallar ─────────────────────────────────────────────────────────

@app.get("/api/rules")
def api_rules():
    return {"rules": load_rule_definitions()}


@app.post("/api/rules/infer")
def api_rules_infer(req: InferRequest):
    examples = [e.strip() for e in req.examples if e.strip()]
    if not examples:
        raise HTTPException(400, "err.needExample")
    try:
        regex = infer_pattern_from_examples(examples)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    # Tek örnekten ("1234") çıkan \b\d+\b gibi her şeye uyan kural arayüzde işaretlensin.
    return {"regex": regex, "warnings": builder.breadth_warnings(regex)}


# Kural oluşturucunun canlı uç noktaları: kullanıcı yazarken çağrılır, kasaya ve
# kural dosyasına hiçbir şey yazmaz. Hatalı bir regex 400 değil "error" alanıyla
# döner; arayüz hatayı yazılırken satır içinde gösterebilsin.

@app.post("/api/rules/sample")
def api_rules_sample(req: SampleRequest):
    return builder.sample_from_regex(req.regex, _flags(req.ignorecase, req.multiline))


@app.post("/api/rules/segment")
def api_rules_segment(req: SegmentRequest):
    if not req.example.strip():
        raise HTTPException(400, "err.needExample")
    return builder.segment_example(req.example)


@app.post("/api/rules/compose")
def api_rules_compose(req: ComposeRequest):
    if not req.example.strip():
        raise HTTPException(400, "err.needExample")
    try:
        return builder.compose_regex(
            req.example,
            [f.model_dump() for f in req.fields],
            examples=[e for e in req.examples if e.strip()],
            anchor_line=req.anchor_line,
            fixed_width=req.fixed_width,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/api/rules/test")
def api_rules_test(req: TestRequest):
    return builder.test_rule(
        req.regex,
        [f.model_dump() for f in req.fields],
        req.lines,
        _flags(req.ignorecase, req.multiline),
    )


@app.post("/api/rules")
def api_rules_upsert(req: RuleRequest):
    entity_type = req.entity_type.strip().upper().replace(" ", "_")
    if not entity_type:
        raise HTTPException(400, "err.needName")
    # Kurma, deneme ve örnek uç noktalarıyla aynı sınır: denenemeyen kural kaydedilmesin.
    if len(req.regex) > builder.MAX_REGEX:
        raise HTTPException(400, "err.regexTooLong")

    patterns = (
        [{"name": f"{entity_type.lower()}_pattern", "regex": req.regex, "score": req.score}]
        if req.regex.strip()
        else []
    )
    # Arayüz yalnızca ilk deseni gönderir; içe aktarılmış kuralın ek desenleri
    # ilk desen değişmediği sürece korunur (aç/kapa anahtarı onları silmesin).
    previous = next(
        (d for d in load_rule_definitions()
         if d.get("entity_type") == (req.original_name.strip().upper() or entity_type)),
        None,
    )
    extra = (previous or {}).get("patterns") or []
    if patterns and len(extra) > 1 and extra[0].get("regex") == req.regex:
        patterns += extra[1:]
    definition = {
        "entity_type": entity_type,
        "description": req.description,
        "patterns": patterns,
        "deny_list": [term.strip() for term in req.deny_list if term.strip()],
        "context": req.context,
        "enabled": req.enabled,
        "multiline": req.multiline,
    }
    # Yeni alanlar yalnızca kullanıldığında yazılır; eski kurallar dosyada aynı kalsın.
    if not req.ignorecase:
        definition["ignorecase"] = False
    if req.fields:
        definition["fields"] = [f.model_dump() for f in req.fields]
    examples = [e for e in req.examples if e.strip()]
    if examples:
        definition["examples"] = examples
    try:
        upsert_rule_definition(definition, replaces=req.original_name.strip())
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
    # Kurallar kullandıkları anlamlarla birlikte taşınır; alıcı tarafta "Müşteri"
    # alanı aynı gruplamayla çalışsın.
    content = {
        "version": 2,
        "rules": load_rule_definitions(),
        "types": semantics.load_user_types(),
    }
    return Response(
        content=json.dumps(content, ensure_ascii=False, indent=2) + "\n",
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="subrosa_rules.json"'},
    )


@app.post("/api/rules/import")
def api_rules_import(req: ImportRequest):
    if req.mode not in ("merge", "replace"):
        raise HTTPException(400, "err.badMode")
    payload = req.definitions
    rules = payload if isinstance(payload, list) else payload.get("rules")
    types = [] if isinstance(payload, list) else payload.get("types") or []
    if not isinstance(rules, list) or not isinstance(types, list):
        raise HTTPException(400, "err.badRuleFile")
    try:
        # Önce her şey denetlenir, sonra yazılır: dosyanın yarısı içe aktarılmasın.
        # Eski bir bölen kural da içe aktarılabilsin; bkz. recognizers.import_rule_definitions.
        for definition in rules:
            validate_rule_definition(definition, check_split=False)
        semantics.import_types(types)
        count = import_rule_definitions(rules, mode=req.mode)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise HTTPException(400, str(exc) if isinstance(exc, ValueError) else "err.badRuleFile")
    reload_custom_recognizers()
    return {"ok": True, "count": count}


@app.middleware("http")
async def revalidate_interface(request, call_next):
    response = await call_next(request)
    # Güncellemeden sonra tarayıcı eski HTML ile yeni JS'i karıştırmasın; 304 ucuz.
    if not request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


@app.get("/")
def index():
    return FileResponse(WEB_DIR / "index.html")


app.mount("/", StaticFiles(directory=WEB_DIR), name="static")
