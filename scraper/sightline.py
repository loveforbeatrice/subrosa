"""NETSCOUT Arbor Sightline (10.42.2.42) alarm listesi ve pattern CSV'lerini çeker.

Kütüphane: web arayüzü (app.py) ve komut satırı (scrape.py) bunu kullanır.
Hiçbir kimlik bilgisi diske yazılmaz; şifre yalnızca login isteğinde kullanılır.
"""
from __future__ import annotations

import csv
import json
import re
import threading
from dataclasses import dataclass, field, asdict
from datetime import date, datetime
from pathlib import Path
from typing import Callable
from urllib.parse import unquote

import httpx
from bs4 import BeautifulSoup

HERE = Path(__file__).resolve().parent
RUNS_DIR = HERE / "runs"

BASE = "https://10.42.2.42"
VERIFY_TLS = False          # kendinden imzalı sertifika
LOGIN_PATH = "/index"
LOGIN_FORM_MARKER = 'name="password"'
PATTERN_WORKERS = 4         # aynı anda kaç alarmın detay/pattern isteği atılsın

# alerts_all sayfasındaki widget hash'leri; sayfada bulunursa oradakiler kullanılır.
DEFAULT_WIDGETS = {
    "search": "cb602aee0baafe0bb676a818d887bd77",
    "listing": "f236dd0cbc80e5a8eae3dfab537f7639",
    "popin": "63176063afc589a39b359784afa7c413",
}

IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
CIDR_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}/\d{1,2}\b")


class ScrapeError(Exception):
    """Kullanıcıya gösterilecek, beklenen türden hata (login, parse, bağlantı)."""


class Cancelled(Exception):
    """Kullanıcı iptal etti."""


@dataclass
class Config:
    username: str
    password: str
    start: date
    end: date
    search: str = "1111111"
    severity: str = "high"          # high | medium | low | "" (hepsi)
    with_patterns: bool = True
    page_size: int = 250
    limit: int = 10000

    def label(self) -> str:
        return f"{self.start.isoformat()}_{self.end.isoformat()}"


@dataclass
class Progress:
    phase: str = "idle"             # login | list | patterns | destinations | done | error | cancelled
    current: int = 0
    total: int = 0
    message: str = ""
    alerts: int = 0
    patterns_ok: int = 0
    patterns_failed: int = 0
    destinations: int = 0

    def as_dict(self) -> dict:
        return asdict(self)


LogFn = Callable[[str], None]


class Scraper:
    def __init__(self, cfg: Config, run_dir: Path, log: LogFn | None = None,
                 on_progress: Callable[[Progress], None] | None = None,
                 cancel: threading.Event | None = None):
        self.cfg = cfg
        self.run_dir = run_dir
        self._log = log or (lambda m: None)
        self._on_progress = on_progress or (lambda p: None)
        self._cancel = cancel or threading.Event()
        self.progress = Progress()
        self.client = httpx.Client(follow_redirects=True, verify=VERIFY_TLS,
                                   timeout=httpx.Timeout(30, read=600))

    # ---- yardımcılar -------------------------------------------------------

    def log(self, msg: str) -> None:
        self._log(msg)

    def set_progress(self, **kw) -> None:
        for k, v in kw.items():
            setattr(self.progress, k, v)
        self._on_progress(self.progress)

    def check_cancel(self) -> None:
        if self._cancel.is_set():
            raise Cancelled()

    def close(self) -> None:
        self.client.close()

    # ---- login -------------------------------------------------------------

    def login(self) -> None:
        self.set_progress(phase="login", message="Giriş yapılıyor")
        try:
            self.client.get(BASE + LOGIN_PATH)
            resp = self.client.post(BASE + LOGIN_PATH, data={
                "username": self.cfg.username, "password": self.cfg.password, "Submit": "Log In"})
        except httpx.ConnectError as e:
            raise ScrapeError(f"{BASE} adresine bağlanılamadı ({e}). VPN/ağ bağlantısını kontrol et.")
        except httpx.TimeoutException:
            raise ScrapeError(f"{BASE} adresine bağlanırken zaman aşımı. VPN/ağ bağlantısını kontrol et.")
        if "Login incorrect" in resp.text or LOGIN_FORM_MARKER in resp.text:
            raise ScrapeError("Login başarısız: kullanıcı adı/şifre hatalı.")
        self.log(f"login OK -> {resp.url}")

    def fetch(self, path: str) -> BeautifulSoup:
        resp = self.client.get(BASE + path)
        resp.raise_for_status()
        if LOGIN_FORM_MARKER in resp.text:
            raise ScrapeError("Oturum düştü: sayfa login formuna geri döndü.")
        return BeautifulSoup(resp.text, "html.parser")

    # ---- alarm listesi -----------------------------------------------------

    @staticmethod
    def extract_ids(html: str) -> tuple[str | None, dict]:
        m = re.search(r'cache_id["\']?\s*[=:]\s*["\']?([0-9a-f]+)', html)
        w = dict(DEFAULT_WIDGETS)
        for key, prefix in (("search", "AlertSearchWidget_"),
                            ("listing", "AlertListingWidget_"),
                            ("popin", "AlertSearchPopIn_")):
            mm = re.search(prefix + r"([0-9a-f]{32})", html)
            if mm:
                w[key] = mm.group(1)
        return (m.group(1) if m else None), w

    def build_payload(self, cache_id: str | None, w: dict, page: int) -> dict:
        c = self.cfg
        S = f"AlertSearchWidget_{w['search']}_"
        L = f"AlertListingWidget_{w['listing']}_"
        P = f"AlertSearchPopIn_{w['popin']}_"
        search_string = " ".join(x for x in (c.search.strip(), f"sev:{c.severity}" if c.severity else "") if x)
        d: dict = {"id": "alerts_all"}
        if cache_id:
            d["cache_id"] = cache_id
        d.update({
            S + "search_string": search_string,
            S + "search_button": "Search",
            S + "use_start": "on",
            S + "start_dir": "between",
            S + "start_month1": c.start.month, S + "start_day1": c.start.day, S + "start_year1": c.start.year,
            S + "start_hour1": "00:00",
            S + "start_month2": c.end.month, S + "start_day2": c.end.day, S + "start_year2": c.end.year,
            S + "start_hour2": "00:00",
            L + "nav_sort_field": L + "alert_id_col",
            L + "nav_sort_direction": "descending",
            L + "currpage": page,
            P + "alert_class_saved": "all",
            P + "alert_type_saved": "all_types",
            P + "start_wiz_dir_saved": "between",
            P + "stop_wiz_dir_saved": "",
            P + "alert_class": "all",
            P + "alert_type": "all_types",
            P + "alert_classification": "all",
            P + "search_limit": c.limit,
            P + "page_size": c.page_size,
            P + "ongoing": "on",
            P + "recent": "on",
            P + "use_start_wiz": "on",
            P + "start_wiz_dir": "between",
            P + "start_wiz_month1": c.start.month, P + "start_wiz_day1": c.start.day, P + "start_wiz_year1": c.start.year,
            P + "start_wiz_hour1": "00:00",
            P + "start_wiz_month2": c.end.month, P + "start_wiz_day2": c.end.day, P + "start_wiz_year2": c.end.year,
            P + "start_wiz_hour2": "00:00",
            P + "stop_wiz_dir": "before",
            P + "stop_wiz_month1": 1, P + "stop_wiz_day1": "", P + "stop_wiz_year1": c.end.year,
            P + "stop_wiz_hour1": "",
        })
        # Wizard severity kutuları: seçili seviye; boşsa üçü de.
        for lvl in ("high", "medium", "low"):
            if not c.severity or c.severity == lvl:
                d[P + f"importance_{lvl}"] = "on"
        return d

    def search_page(self, payload: dict) -> BeautifulSoup:
        url = BASE + "/page?id=alerts_all&rpc=search_wizard"
        for attempt in range(1, 4):
            self.check_cancel()
            try:
                resp = self.client.post(url, data=payload)
                break
            except httpx.TimeoutException:
                self.log(f"zaman aşımı (deneme {attempt}/3)")
                if attempt == 3:
                    raise ScrapeError("Alarm listesi isteği 3 kez zaman aşımına uğradı.")
        resp.raise_for_status()
        # Yanıt JS; HTML parçaları decodeURIComponent('...') içinde.
        chunks = re.findall(r"decodeURIComponent\('([^']*)'\)", resp.text)
        text = "\n".join(unquote(c) for c in chunks) if chunks else resp.text
        return BeautifulSoup(text, "html.parser")

    @staticmethod
    def total_pages(soup: BeautifulSoup) -> int:
        nav = soup.find("div", class_="paging")
        m = re.search(r"of\s+(\d+)", nav.get_text(" ", strip=True)) if nav else None
        return int(m.group(1)) if m else 1

    @staticmethod
    def _clean(t: str) -> str:
        return re.sub(r"[ \xa0]+", " ", t).strip()

    @classmethod
    def _lines(cls, cell) -> list[str]:
        return [t for t in (cls._clean(x) for x in cell.get_text("\n").split("\n")) if t]

    @classmethod
    def parse_alerts(cls, soup: BeautifulSoup) -> list[dict]:
        table = soup.find("table", class_="compact_listing_table")
        if table is None:
            return []
        out = []
        for tr in table.find_all("tr"):
            if "tableheader" in (tr.get("class") or []):
                continue
            td = tr.find_all("td")
            if len(td) < 6:
                continue
            id_, imp, alert, time_, cl = td[0], td[2], td[3], td[4], td[5]
            sev = imp.find("span", class_="alert_importance")
            fast = imp.find("dt", class_="fast_flood") is not None
            rest = [l for l in cls._lines(imp) if l not in ("High", "Medium", "Low", "Fast Flood")]
            al = cls._lines(alert)
            atype = alert.find("span", class_="alert_info_strong")
            mo = alert.find("a", href=re.compile(r"/administration/blobs/edit"))
            misuse = ""
            if "Misuse Types from All Sources:" in al:
                i = al.index("Misuse Types from All Sources:")
                misuse = al[i + 1] if i + 1 < len(al) else ""
            dur = time_.find("span", class_="alert_duration")
            span = dur.get_text(strip=True) if dur else ""
            m = re.search(r"\(([^)]*)\)", time_.get_text(" ", strip=True))
            start_t, _, end_t = span.partition(" - ")
            c = cl.find("span", class_="alert_classification")
            note = cl.find("span", class_="annotation_comment")
            link = id_.find("a", href=True)
            row = {
                "id": id_.get_text(strip=True),
                "detail_path": link["href"].replace("&amp;", "&") if link else "",
                "severity": sev.get_text(strip=True) if sev else "",
                "fast_flood": "yes" if fast else "",
                "severity_pct": rest[0] if len(rest) > 0 else "",
                "max_impact": rest[1] if len(rest) > 1 else "",
                "alert_type": atype.get_text(strip=True) if atype else "",
                "alert_detail": al[1] if len(al) > 1 else "",
                "managed_object": mo.get_text(strip=True) if mo else "",
                "misuse_types": misuse,
                "start": start_t,
                "end": end_t,
                "duration": m.group(1) if m else "",
                "classification": c.get_text(strip=True) if c else "",
                "annotation": note.get_text(" ") if note else "",
            }
            out.append({k: cls._clean(v) for k, v in row.items()})
        return out

    def fetch_alerts(self) -> list[dict]:
        self.set_progress(phase="list", message="Alarm listesi çekiliyor", current=0, total=0)
        page_soup = self.fetch("/page?id=alerts_all")
        cache_id, widgets = self.extract_ids(str(page_soup))
        self.log(f"cache_id={cache_id} widgets={widgets}")

        rows: list[dict] = []
        seen: set[str] = set()
        page, pages = 1, 1
        out = self.run_dir / "alerts.csv"
        while page <= pages:
            soup = self.search_page(self.build_payload(cache_id, widgets, page))
            if page == 1:
                pages = self.total_pages(soup)
                self.log(f"toplam sayfa: {pages}")
                self.set_progress(total=pages)
            got = [r for r in self.parse_alerts(soup) if r["id"] not in seen]
            seen.update(r["id"] for r in got)
            self.log(f"sayfa {page}/{pages}: {len(got)} yeni alarm")
            if not got:
                break
            rows.extend(got)
            write_csv(rows, out)
            self.set_progress(current=page, alerts=len(rows), message=f"Alarm listesi: sayfa {page}/{pages}")
            page += 1
        self.log(f"toplam {len(rows)} alarm -> {out}")
        return rows

    # ---- pattern CSV'leri --------------------------------------------------

    @staticmethod
    def pattern_form(page: BeautifulSoup) -> tuple[dict | None, str]:
        """Detay sayfasından download_patterns POST alanlarını (widget_id/start/end/unit) çıkarır.

        host_alert ve profiled_router_alert sayfaları farklı kurulmuş; birkaç yol denenir.
        Bulunamazsa (None, açıklama) döner.
        """
        html = str(page)
        hex32 = r"[0-9a-f]{32}"

        # widget_id: önce Download butonunu kapsayan, id'si <Ad>_<hash> olan eleman
        widget = None
        btn = page.find("button", class_="download_patterns")
        if btn is None:
            return None, "Download butonu yok"
        wid_re = r"(?:[A-Za-z]*Alert|Widget)_" + hex32
        for parent in btn.parents:
            pid = parent.get("id") if hasattr(parent, "get") else None
            if pid and re.fullmatch(wid_re, pid):
                widget = pid
                break
        if widget is None:
            m = re.search(r"\b" + wid_re + r"\b", html)
            if m:
                widget = m.group(0)
        if widget is None:
            return None, "widget_id bulunamadı"

        # zaman aralığı: data-time_start/stop özniteliği olan eleman, yoksa gömülü JSON
        el = page.find(attrs={"data-time_start": True})
        if el is not None:
            start, stop = el.get("data-time_start", ""), el.get("data-time_stop", "")
            unit = el.get("data-unit", "")
        else:
            ms = re.search(r'"start"\s*:\s*"?(\d{9,11})"?', html)
            me = re.search(r'"stop"\s*:\s*"?(\d{9,11})"?', html)
            start, stop = (ms.group(1) if ms else ""), (me.group(1) if me else "")
            unit = ""
        if not unit:
            mu = re.search(r'"rate_unit"\s*:\s*"(bps|pps)"', html)
            unit = mu.group(1) if mu else "bps"
        if not start or not stop:
            return None, f"zaman aralığı bulunamadı (widget={widget})"
        return {"widget_id": widget, "start": start, "end": stop, "unit": unit}, ""

    def download_patterns(self, alert_id: str, path: str | None, out: Path) -> None:
        base = path or f"/page?id=host_alert&alert_id={alert_id}"
        page = self.fetch(base)
        data, why = self.pattern_form(page)
        if data is None:
            dbg = self.run_dir / "debug"
            dbg.mkdir(exist_ok=True)
            (dbg / f"detail_{alert_id}.html").write_text(str(page), encoding="utf-8")
            raise ScrapeError(f"{why}; sayfa debug/detail_{alert_id}.html")
        resp = self.client.post(BASE + base + "&rpc=download_patterns", data=data)
        resp.raise_for_status()
        ctype = resp.headers.get("content-type", "")
        if LOGIN_FORM_MARKER in resp.text[:5000]:
            raise ScrapeError("oturum düştü")
        if "javascript" in ctype or resp.text.lstrip().startswith("var txt"):
            dbg = self.run_dir / "debug"
            dbg.mkdir(exist_ok=True)
            (dbg / f"detail_{alert_id}.html").write_text(str(page), encoding="utf-8")
            raise ScrapeError(f"CSV yerine sayfa JavaScript'i döndü (form={data}); sayfa debug/detail_{alert_id}.html")
        out.write_bytes(resp.content)

    def fetch_all_patterns(self, alerts: list[dict]) -> Path:
        pdir = self.run_dir / "patterns"
        pdir.mkdir(exist_ok=True)
        n = len(alerts)
        self.set_progress(phase="patterns", message="Pattern CSV'leri indiriliyor", current=0, total=n,
                          patterns_ok=0, patterns_failed=0)
        lock = threading.Lock()
        done = ok = failed = 0

        def one(a: dict) -> None:
            nonlocal done, ok, failed
            aid = a["id"]
            target = pdir / f"{aid}.csv"
            err = None
            if not (target.exists() and target.stat().st_size > 0):
                if self._cancel.is_set():
                    return
                try:
                    self.download_patterns(aid, a.get("detail_path") or None, target)
                except (ScrapeError, httpx.HTTPError) as e:
                    err = e
            with lock:
                done += 1
                if err is None:
                    ok += 1
                else:
                    failed += 1
                    self.log(f"alarm {aid}: pattern indirilemedi ({err})")
                self.set_progress(current=done, patterns_ok=ok, patterns_failed=failed,
                                  message=f"Pattern {done}/{n}")

        # Detay sayfaları sunucuda yavaş üretiliyor; birkaçını aynı anda istemek toplam süreyi kısaltır.
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=PATTERN_WORKERS) as ex:
            list(ex.map(one, alerts))
        self.check_cancel()
        self.log(f"pattern: {ok} tamam, {failed} başarısız")

        merged = self.run_dir / "patterns_all.csv"
        header = None
        rows_n = 0
        with merged.open("w", newline="", encoding="utf-8") as fo:
            w = csv.writer(fo)
            for a in alerts:
                fp = pdir / f"{a['id']}.csv"
                if not fp.exists():
                    continue
                with fp.open(encoding="utf-8", errors="replace") as fi:
                    rows = [r for r in csv.reader(fi) if r]
                if not rows:
                    continue
                if header is None:
                    header = rows[0]
                    w.writerow(["alert_id"] + header)
                for r in rows[1:]:
                    w.writerow([a["id"]] + r)
                    rows_n += 1
        self.log(f"birleşik pattern dosyası: {merged} ({rows_n} satır)")
        return merged

    # ---- destination adresleri ---------------------------------------------

    def extract_destinations(self, alerts: list[dict]) -> list[dict]:
        """Alarm listesi + pattern CSV'lerinden hedef (destination) adresleri toplar."""
        self.set_progress(phase="destinations", message="Destination adresleri çıkarılıyor")
        dests: dict[str, dict] = {}

        def add(addr: str, source: str, aid: str, router: str = "") -> None:
            d = dests.setdefault(addr, {"destination": addr, "sources": set(), "alert_ids": set(), "routers": set()})
            d["sources"].add(source)
            d["alert_ids"].add(aid)
            if router:
                d["routers"].add(router)

        for a in alerts:
            m = re.search(r"\bto\s+(" + IP_RE.pattern + r")", a.get("alert_detail", ""))
            if m:
                add(m.group(1), "alert_detail", a["id"])
            for cidr in CIDR_RE.findall(a.get("annotation", "")):
                add(cidr, "annotation_prefix", a["id"])

        pdir = self.run_dir / "patterns"
        dest_cols_seen: set[str] = set()
        if pdir.exists():
            for fp in sorted(pdir.glob("*.csv")):
                aid = fp.stem
                with fp.open(encoding="utf-8", errors="replace") as f:
                    rd = csv.reader(f)
                    header = next(rd, None)
                    if not header:
                        continue
                    idx = [i for i, h in enumerate(header)
                           if re.search(r"dest|dst", h, re.I) and not re.search(r"port", h, re.I)]
                    ridx = next((i for i, h in enumerate(header) if h.strip().lower() == "router"), None)
                    dest_cols_seen.update(header[i] for i in idx)
                    for r in rd:
                        router = r[ridx].strip() if ridx is not None and ridx < len(r) else ""
                        for i in idx:
                            if i < len(r):
                                for ip in CIDR_RE.findall(r[i]) or IP_RE.findall(r[i]):
                                    add(ip, f"pattern:{header[i]}", aid, router)
        if dest_cols_seen:
            self.log(f"pattern CSV destination sütunları: {sorted(dest_cols_seen)}")
        elif pdir.exists() and any(pdir.iterdir()):
            self.log("UYARI: pattern CSV'lerinde 'dest/dst' içeren sütun bulunamadı")

        by_id = {a["id"]: a for a in alerts}
        rows = []
        for d in sorted(dests.values(), key=lambda x: (-len(x["alert_ids"]), x["destination"])):
            mos = sorted({by_id[i]["managed_object"] for i in d["alert_ids"] if i in by_id and by_id[i].get("managed_object")})
            types = sorted({by_id[i]["alert_type"] for i in d["alert_ids"] if i in by_id and by_id[i].get("alert_type")})
            rows.append({
                "destination": d["destination"],
                "alert_count": len(d["alert_ids"]),
                "routers": ";".join(sorted(d["routers"])),
                "managed_objects": ";".join(mos),
                "alert_types": ";".join(types),
                "sources": ";".join(sorted(d["sources"])),
                "alert_ids": ";".join(sorted(d["alert_ids"])),
            })
        write_csv(rows, self.run_dir / "destinations.csv")
        (self.run_dir / "destinations.txt").write_text(
            "\n".join(r["destination"] for r in rows) + ("\n" if rows else ""), encoding="utf-8")
        self.log(f"{len(rows)} benzersiz destination -> destinations.csv")
        self.set_progress(destinations=len(rows))
        return rows

    # ---- tüm akış ----------------------------------------------------------

    def run(self) -> dict:
        self.run_dir.mkdir(parents=True, exist_ok=True)
        try:
            self.login()
            alerts = self.fetch_alerts()
            if not alerts:
                raise ScrapeError("Filtreye uyan alarm bulunamadı.")
            if self.cfg.with_patterns:
                self.fetch_all_patterns(alerts)
            dests = self.extract_destinations(alerts)
            summary = {
                "status": "done",
                "run": self.run_dir.name,
                "start": self.cfg.start.isoformat(),
                "end": self.cfg.end.isoformat(),
                "search": self.cfg.search,
                "severity": self.cfg.severity,
                "with_patterns": self.cfg.with_patterns,
                "alerts": len(alerts),
                "patterns_ok": self.progress.patterns_ok,
                "patterns_failed": self.progress.patterns_failed,
                "destinations": len(dests),
                "finished": datetime.now().isoformat(timespec="seconds"),
            }
            self.set_progress(phase="done", message="Tamamlandı")
        except Cancelled:
            summary = {"status": "cancelled", "run": self.run_dir.name,
                       "finished": datetime.now().isoformat(timespec="seconds")}
            self.set_progress(phase="cancelled", message="İptal edildi")
        except ScrapeError as e:
            summary = {"status": "error", "run": self.run_dir.name, "error": str(e),
                       "finished": datetime.now().isoformat(timespec="seconds")}
            self.set_progress(phase="error", message=str(e))
        except httpx.HTTPError as e:
            summary = {"status": "error", "run": self.run_dir.name, "error": f"HTTP hatası: {e}",
                       "finished": datetime.now().isoformat(timespec="seconds")}
            self.set_progress(phase="error", message=f"HTTP hatası: {e}")
        finally:
            self.close()
        (self.run_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                                   encoding="utf-8")
        return summary


def write_csv(rows: list[dict], out: Path) -> None:
    with out.open("w", newline="", encoding="utf-8") as f:
        if not rows:
            return
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def new_run_dir(cfg: Config) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return RUNS_DIR / f"{stamp}_{cfg.label()}"


def list_runs() -> list[dict]:
    out = []
    if not RUNS_DIR.exists():
        return out
    for d in sorted(RUNS_DIR.iterdir(), reverse=True):
        if not d.is_dir():
            continue
        sp = d / "summary.json"
        s = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {"status": "unknown", "run": d.name}
        s["files"] = sorted(p.name for p in d.iterdir() if p.is_file() and p.suffix in (".csv", ".txt", ".json"))
        out.append(s)
    return out
