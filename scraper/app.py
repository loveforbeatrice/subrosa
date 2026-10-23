"""Sightline scraper web arayüzü.

    ./scraper/run.sh            # http://127.0.0.1:8610

Tek seferde bir iş çalışır. Kimlik bilgileri yalnızca o işin thread'inde bellekte tutulur;
loglara, dosyalara veya yanıtlara yazılmaz.
"""
from __future__ import annotations

import threading
from collections import deque
from datetime import date, datetime
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from sightline import Config, Scraper, list_runs, new_run_dir, RUNS_DIR

HERE = Path(__file__).resolve().parent
REF_DIR = HERE / "reference"          # bir kez yüklenen referans listeleri burada durur
REFERENCE = {"ranges": "ip_range_list.xlsx", "imt": "imt_list.xlsx"}
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

app = FastAPI(title="Arbor Alert Scraper")


class RunRequest(BaseModel):
    username: str = Field(min_length=1)
    password: str = Field(min_length=1)
    start: date
    end: date
    search: str = "1111111"
    severity: str = "high"
    with_patterns: bool = True


class JobState:
    """Çalışan/son işin durumu; /api/status bunu döner."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.thread: threading.Thread | None = None
        self.cancel = threading.Event()
        self.run_name: str | None = None
        self.progress: dict = {"phase": "idle", "message": ""}
        self.logs: deque[str] = deque(maxlen=2000)
        self.summary: dict | None = None

    def running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def log(self, msg: str) -> None:
        line = f"{datetime.now().strftime('%H:%M:%S')}  {msg}"
        with self.lock:
            self.logs.append(line)
        if self.run_name:
            with (RUNS_DIR / self.run_name / "log.txt").open("a", encoding="utf-8") as f:
                f.write(line + "\n")

    def snapshot(self) -> dict:
        with self.lock:
            return {
                "running": self.running(),
                "run": self.run_name,
                "progress": dict(self.progress),
                "logs": list(self.logs),
                "summary": self.summary,
            }


job = JobState()


def _work(cfg: Config, run_dir: Path) -> None:
    def on_progress(p):
        with job.lock:
            job.progress = p.as_dict()
    scraper = Scraper(cfg, run_dir, log=job.log, on_progress=on_progress, cancel=job.cancel)
    try:
        summary = scraper.run()
    except Exception as e:  # beklenmeyen hata da arayüze düşsün
        job.log(f"BEKLENMEYEN HATA: {e!r}")
        summary = {"status": "error", "run": run_dir.name, "error": repr(e)}
        with job.lock:
            job.progress = {**job.progress, "phase": "error", "message": repr(e)}
    with job.lock:
        job.summary = summary
    job.log(f"iş bitti: {summary.get('status')}")


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return (HERE / "ui.html").read_text(encoding="utf-8")


@app.post("/api/run")
def start_run(req: RunRequest):
    if job.running():
        raise HTTPException(409, "Zaten çalışan bir iş var.")
    if req.end <= req.start:
        raise HTTPException(400, "Bitiş tarihi başlangıçtan sonra olmalı.")
    if req.severity not in ("", "high", "medium", "low"):
        raise HTTPException(400, "severity: high, medium, low veya boş olmalı.")
    cfg = Config(username=req.username, password=req.password, start=req.start, end=req.end,
                 search=req.search.strip(), severity=req.severity, with_patterns=req.with_patterns)
    run_dir = new_run_dir(cfg)
    run_dir.mkdir(parents=True, exist_ok=True)
    with job.lock:
        job.cancel = threading.Event()
        job.run_name = run_dir.name
        job.progress = {"phase": "starting", "message": "Başlatılıyor"}
        job.logs.clear()
        job.summary = None
    job.log(f"iş başladı: {req.start} – {req.end}, arama='{cfg.search}', severity='{cfg.severity}', "
            f"patterns={cfg.with_patterns}")
    job.thread = threading.Thread(target=_work, args=(cfg, run_dir), daemon=True)
    job.thread.start()
    return {"run": run_dir.name}


@app.post("/api/cancel")
def cancel_run():
    if not job.running():
        raise HTTPException(409, "Çalışan iş yok.")
    job.cancel.set()
    job.log("iptal istendi; mevcut istek bitince duracak")
    return {"ok": True}


@app.get("/api/status")
def status():
    return job.snapshot()


@app.get("/api/runs")
def runs():
    return list_runs()


@app.get("/api/runs/{run}/destinations")
def run_destinations(run: str, limit: int = 500):
    import csv
    fp = _run_file(run, "destinations.csv")
    with fp.open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    return {"total": len(rows), "rows": rows[:limit]}


def _make_xlsx(run: str) -> Path:
    """destinations.csv + alerts.csv'yi iki sayfalık Excel dosyasına çevirir."""
    import csv
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment
    from openpyxl.utils import get_column_letter

    dest_fp = _run_file(run, "destinations.csv")
    wb = Workbook()

    def sheet(ws, fp: Path, title: str, multiline: tuple[str, ...] = ()):
        ws.title = title
        with fp.open(encoding="utf-8") as f:
            rows = list(csv.reader(f))
        if not rows:
            return
        for r in rows:
            ws.append(r)
        header = rows[0]
        for c in ws[1]:
            c.font = Font(bold=True)
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        widths = {}
        for i, h in enumerate(header, 1):
            col = get_column_letter(i)
            longest = max((len(str(r[i - 1])) for r in rows if i - 1 < len(r)), default=10)
            widths[col] = min(max(len(h), longest) + 2, 60)
            ws.column_dimensions[col].width = widths[col]
        # ';' ile ayrılmış çoklu alanları satır satır göster
        for i, h in enumerate(header, 1):
            if h in multiline:
                for row in ws.iter_rows(min_row=2, min_col=i, max_col=i):
                    cell = row[0]
                    if cell.value and ";" in str(cell.value):
                        cell.value = str(cell.value).replace(";", "\n")
                        cell.alignment = Alignment(wrap_text=True, vertical="top")

    sheet(wb.active, dest_fp, "Destinations", multiline=("routers", "managed_objects", "alert_types", "sources", "alert_ids"))
    alerts_fp = RUNS_DIR / run / "alerts.csv"
    if alerts_fp.exists():
        sheet(wb.create_sheet(), alerts_fp, "Alerts")

    out = RUNS_DIR / run / "destinations.xlsx"
    wb.save(out)
    return out


@app.get("/api/runs/{run}/destinations.xlsx")
def run_destinations_xlsx(run: str):
    return FileResponse(_make_xlsx(run), filename=f"{run}_destinations.xlsx",
                        media_type=XLSX_MIME)


@app.get("/api/reference")
def reference_status():
    """Daha önce yüklenmiş referans dosyaları (IP aralık listesi, IMT listesi)."""
    out = {}
    for key, name in REFERENCE.items():
        fp = REF_DIR / name
        out[key] = {"var": fp.is_file(),
                    "tarih": (datetime.fromtimestamp(fp.stat().st_mtime).strftime("%d.%m.%Y %H:%M")
                              if fp.is_file() else None)}
    return out


@app.post("/api/runs/{run}/match")
async def run_match(run: str,
                    ranges: Optional[UploadFile] = File(None),
                    imt: Optional[UploadFile] = File(None)):
    """Hedefleri IP aralık listesi (ve varsa IMT listesi) ile eşleştirip Excel üretir.

    Yüklenen dosyalar reference/ altında saklanır; sonraki çalışmalarda tekrar
    yüklemeye gerek kalmaz.
    """
    import match_customers

    REF_DIR.mkdir(parents=True, exist_ok=True)
    # Yüklenen dosya önce geçici ada yazılır; doğru sütunları taşıdığı
    # doğrulanmadan mevcut referansın üzerine geçmez.
    checks = {"ranges": match_customers.read_ranges, "imt": match_customers.read_imt}
    for up, key in ((ranges, "ranges"), (imt, "imt")):
        if up is None or not up.filename:
            continue
        data = await up.read()
        if not data:
            raise HTTPException(400, f"{up.filename} boş.")
        tmp = REF_DIR / ("yeni_" + REFERENCE[key])
        tmp.write_bytes(data)
        try:
            checks[key](tmp)
        except SystemExit as e:
            tmp.unlink(missing_ok=True)
            raise HTTPException(400, f"{up.filename}: {e}")
        except Exception as e:
            tmp.unlink(missing_ok=True)
            raise HTTPException(400, f"{up.filename} okunamadı: {e}")
        tmp.replace(REF_DIR / REFERENCE[key])

    ranges_fp = REF_DIR / REFERENCE["ranges"]
    if not ranges_fp.is_file():
        raise HTTPException(400, "IP aralık listesi gerekli (daha önce yüklenmemiş).")
    imt_fp = REF_DIR / REFERENCE["imt"]

    dest_xlsx = _make_xlsx(run)
    out = RUNS_DIR / run / "musteriler.xlsx"
    try:
        stats = match_customers.build(dest_xlsx, ranges_fp, out,
                                      imt_fp if imt_fp.is_file() else None)
    except SystemExit as e:                      # eksik sütun vb.
        raise HTTPException(400, str(e))
    stats["imt_kullanildi"] = imt_fp.is_file()
    stats["dosya"] = out.name
    return stats


@app.get("/api/runs/{run}/files/{name}")
def run_file(run: str, name: str):
    fp = _run_file(run, name)
    return FileResponse(fp, filename=f"{run}_{name}")


def _run_file(run: str, name: str) -> Path:
    if "/" in run or "\\" in run or "/" in name or "\\" in name or name.startswith("."):
        raise HTTPException(400, "geçersiz ad")
    fp = RUNS_DIR / run / name
    if not fp.is_file():
        raise HTTPException(404, "dosya yok")
    return fp
