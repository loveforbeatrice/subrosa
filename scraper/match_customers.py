"""Arbor Alert Scraper çıktısındaki hedef adresleri IP aralığı listesiyle eşleştirir.

    venv/bin/python scraper/match_customers.py <destinations.xlsx> <ip_range_list.xlsx> [cikti.xlsx]
                                               [--imt <imt_listesi.xlsx>]

--imt verilirse IMT_ID üzerinden devre numarası da eklenir (bizdeki "Arayüz Tipi" = IMT_ID).

Girdi dosyasındaki sayfalar korunur, sonuna "Müşteriler" sayfası eklenir:
her alarm için hedef adres, eşleşen IP bloğu ve o bloğun devre açıklaması (CI Adı),
müşteri adı/numarası, cihaz ve arayüz bilgisi. Envanterdeki cihaz ile pattern CSV'sinden
gelen router hiç örtüşmüyorsa o satır kırmızıya boyanır (şüpheli eşleşme).

Eşleştirme en uzun ön ek (longest prefix) mantığıyla yapılır. "eşleşme_tipi" sütunu
sonucun ne kadar güvenilir olduğunu söyler:

    kesin               hedef, envanter bloğunun içinde
    aday                envanter bloğu geniş hedefin içinde — aynı /24'te olmak
                        saldırının o müşteriye olduğunu göstermez
    kesin (host alarmı) geniş prefix için gerçek kurban IP'si, aynı olaya ait host
                        alarmından bulundu ve envanterde eşleşti ("host_hedef" sütunu)
    host IP envanterde yok   kurban bulundu ama envanterde kaydı yok
"""
from __future__ import annotations

import ipaddress as ipa
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

# Aralık listesindeki sütun başlıkları (tam eşleşme aranır, bulunamazsa sıra kullanılır).
RANGE_COLS = {
    "network": "Arayüz IP",
    "ci": "CI Adı",
    "servis": "CI Servis",
    "musteri_no": "Müşteri No",
    "musteri": "Müşteri Adı",
    "cihaz": "Cihaz",
    "arayuz": "Arayüz",
    "arayuz_tipi": "Arayüz Tipi",      # devre numarası
}

OUT_SHEET = "Müşteriler"
INFO_SHEET = "Açıklama"
OUT_COLS = ["alert_id", "start", "alert_type", "destination", "host_hedef", "kaynak",
            "eşleşme_tipi", "eşleşen_blok", "CI Adı", "Müşteri Adı", "Müşteri No", "CI Servis",
            "Cihaz", "Arayüz", "Arayüz Tipi", "Devre No", "Bandwidth", "pattern_router",
            "eşleşme_sayısı"]

# IMT listesi (isteğe bağlı): IMT_ID -> DEVRE_NO eşlemesi. Bizdeki "Arayüz Tipi" = IMT_ID.
IMT_COLS = {"imt": "IMT_ID", "devre": "DEVRE_NO", "devre2": "DEVRE_NO_2", "bw": "BANDWIDTH"}

# Profiled-router alarmında gerçek kurbanı bulurken aynı managed object içinde
# bu kadar zaman farkındaki host alarmları dikkate alınır.
HOST_WINDOW = timedelta(minutes=60)

# Envanterdeki cihaz ile pattern CSV'sinden gelen router uyuşmuyorsa satır kırmızıya boyanır.
RED = PatternFill("solid", fgColor="FFC7CE")


def read_ranges(path: Path) -> list[tuple[ipa.IPv4Network | ipa.IPv6Network, dict]]:
    wb = load_workbook(path, read_only=True, data_only=True)
    ws = wb[wb.sheetnames[0]]
    rows = ws.iter_rows(values_only=True)
    header = [str(c).strip() if c is not None else "" for c in next(rows)]
    idx = {key: header.index(name) for key, name in RANGE_COLS.items() if name in header}
    if "network" not in idx:
        wb.close()
        sys.exit(f"Aralık listesinde '{RANGE_COLS['network']}' sütunu yok. Bulunanlar: {header}")

    out = []
    for r in rows:
        raw = str(r[idx["network"]] or "").strip()
        if not raw:
            continue
        try:
            net = ipa.ip_network(raw, strict=False)
        except ValueError:
            continue
        out.append((net, {k: (str(r[i]).strip() if i < len(r) and r[i] is not None else "")
                          for k, i in idx.items()}))
    wb.close()
    return out


def read_imt(path: Path) -> dict[str, dict[str, list[str]]]:
    """IMT listesinden IMT_ID -> {devre numaraları, bant genişlikleri} sözlüğü çıkarır."""
    wb = load_workbook(path, read_only=True, data_only=True)
    ws = wb[wb.sheetnames[0]]
    rows = ws.iter_rows(values_only=True)
    header = [str(c).strip() if c is not None else "" for c in next(rows)]
    idx = {k: header.index(v) for k, v in IMT_COLS.items() if v in header}
    if "imt" not in idx or "devre" not in idx:
        wb.close()
        sys.exit(f"IMT listesinde IMT_ID / DEVRE_NO sütunu yok. Bulunanlar: {header}")

    out: dict[str, dict[str, list[str]]] = {}
    for r in rows:
        key = str(r[idx["imt"]] or "").strip()
        if not key:
            continue
        rec = out.setdefault(key, {"devre": [], "bw": []})
        for col, bucket in (("devre", "devre"), ("devre2", "devre"), ("bw", "bw")):
            if col not in idx:
                continue
            v = str(r[idx[col]] or "").strip()
            if v and v not in rec[bucket]:
                rec[bucket].append(v)
    wb.close()
    return out


def read_sheet(wb, title: str) -> tuple[list[str], list[tuple]]:
    ws = wb[title]
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return [], []
    header = [str(c).strip() if c is not None else "" for c in rows[0]]
    return header, rows[1:]


def match(net_str: str, ranges) -> list[dict]:
    """Hedefle kesişen blokları, en spesifik önce olacak şekilde döner.

    tip = "kesin": hedef, envanter bloğunun içinde — blok gerçekten bu hedefi kapsıyor.
    tip = "aday" : envanter bloğu hedefin içinde — hedef geniş bir duyuru/mitigasyon
                   prefix'i olduğu için blok yalnızca aynı /24'te bulunuyor olabilir.
    """
    try:
        dn = ipa.ip_network(net_str, strict=False)
    except ValueError:
        return []
    hits = []
    for n, info in ranges:
        if dn.subnet_of(n):
            hits.append((n, info, "kesin"))
        elif n.subnet_of(dn):
            hits.append((n, info, "aday"))
    hits.sort(key=lambda x: (x[2] != "kesin", -x[0].prefixlen))
    return [{"net": str(n), "tip": t, **info} for n, info, t in hits]


def parse_start(v: str) -> datetime | None:
    try:
        return datetime.strptime(str(v).strip(), "%b %d %H:%M")
    except ValueError:
        return None


def host_index(alerts: dict) -> list[tuple[str, datetime | None, ipa.IPv4Address]]:
    """Host alarmlarından (managed object, zaman, kurban IP) listesi çıkarır."""
    out = []
    for a in alerts.values():
        m = re.search(r"Host Alert to\s+((?:\d{1,3}\.){3}\d{1,3})", a.get("alert_detail", ""))
        if not m:
            continue
        try:
            out.append((a.get("managed_object", ""), parse_start(a.get("start", "")),
                        ipa.ip_address(m.group(1))))
        except ValueError:
            continue
    return out


def resolve_victim(dest_net, mo: str, when: datetime | None, hosts) -> list[str]:
    """Geniş bir prefix için gerçek kurbanı, aynı MO'daki yakın zamanlı host alarmlarından bulur."""
    out = []
    for h_mo, h_t, h_ip in hosts:
        if h_ip not in dest_net:
            continue
        if mo and h_mo and h_mo != mo:
            continue
        if when and h_t and abs(h_t - when) > HOST_WINDOW:
            continue
        out.append(str(h_ip))
    return sorted(dict.fromkeys(out))


def write_info_sheet(wb, stats: dict) -> None:
    """Dosyayı ilk kez görecek biri için sütun ve eşleşme tipi sözlüğü."""
    if INFO_SHEET in wb.sheetnames:
        del wb[INFO_SHEET]
    ws = wb.create_sheet(INFO_SHEET, 0)

    title = Font(bold=True, size=13)
    head = Font(bold=True, color="FFFFFF")
    head_fill = PatternFill("solid", fgColor="374151")
    sub = Font(bold=True, size=11)
    wrap = Alignment(wrap_text=True, vertical="top")

    def row(*vals, font=None, fill=None):
        ws.append(list(vals))
        for c in ws[ws.max_row]:
            c.alignment = wrap
            if font:
                c.font = font
            if fill:
                c.fill = fill

    row("DDoS alarmları - müşteri eşleştirme", font=title)
    row("")
    row("Arbor Alert Scraper ile çekilen alarmlardaki hedef IP'ler, Toptan Public IP Range")
    row("listesiyle karşılaştırıldı. Amaç: hangi alarmın hangi müşteriye ait olduğunu görmek.")
    row("Karşılaştırma IP bloğu bazında yapılıyor, isim/metin eşleştirmesi yok.")
    row("")

    row("Sayfalar", "", font=sub)
    row("Sayfa", "İçerik", font=head, fill=head_fill)
    row("Destinations", "Saldırıya uğrayan adresler, her birinin kaç alarmda geçtiği")
    row("Alerts", "Alarm listesinin ham hali")
    row("Müşteriler", "Sonuç tablosu: alarm - hedef - müşteri")
    row("")

    row("Müşteriler sayfasındaki sütunlar", "", font=sub)
    row("Sütun", "Açıklama", font=head, fill=head_fill)
    for name, desc in [
        ("alert_id", "Arbor'daki alarm numarası"),
        ("start", "Alarmın başladığı zaman"),
        ("alert_type", "DoS Host Alert ise hedef host bellidir. DoS Alert profiled router alarmıdır, "
                       "hedef host bilgisi taşımaz."),
        ("destination", "Alarmdan çıkan hedef adres veya blok"),
        ("host_hedef", "Hedef geniş bir blok olduğunda, aynı olayın host alarmından bulunan asıl kurban IP'si"),
        ("kaynak", "Hedefin nereden geldiği. alert_detail: host alarmındaki IP. "
                   "annotation_prefix: mitigasyon kaydındaki blok. pattern:dest_addr: pattern CSV'si."),
        ("eşleşme_tipi", "Eşleşmeye ne kadar güvenilebileceği. Alttaki tabloya bakın."),
        ("eşleşen_blok", "Listede denk gelen IP bloğu. Birden fazlaysa en dar olanı üstte."),
        ("CI Adı", "Devre açıklaması"),
        ("Müşteri Adı", "Bloğun müşterisi"),
        ("Müşteri No", "Müşteri numarası"),
        ("CI Servis", "Servis numarası"),
        ("Cihaz", "Devrenin sonlandığı router"),
        ("Arayüz", "Devrenin bağlı olduğu arayüz"),
        ("Arayüz Tipi", "IMT numarası. Router'da arayüz description'ının başında geçen numaranın aynısı."),
        ("Devre No", "IMT listesinden, Arayüz Tipi (IMT_ID) eşleştirilerek getirilen devre numarası."),
        ("Bandwidth", "Devrenin bant genişliği (IMT listesinden)."),
        ("pattern_router", "Saldırı trafiğini gören router"),
        ("eşleşme_sayısı", "Kaç blokla eşleştiği"),
    ]:
        row(name, desc)
    row("")

    row("Eşleşme tipleri", "", font=sub)
    row("Değer", "Ne demek", "Güven", "Ne yapmalı", "Adet", font=head, fill=head_fill)
    for v, mean, conf, todo in [
        ("kesin", "Hedef adres, listedeki bloğun içinde.",
         "Yüksek", "Müşteri bilgisi kullanılabilir."),
        ("kesin (host alarmı)", "Hedef geniş bir bloktu. Asıl kurban IP'si aynı olayın host "
         "alarmından bulundu ve listede karşılığı çıktı.",
         "Yüksek", "Kullanılabilir. Dayanağı host_hedef sütunu."),
        ("aday", "Blok, geniş hedefin içinde kalıyor. Aynı /24'te blok sahibi olmak "
         "saldırının o müşteriye olduğu anlamına gelmez.",
         "Düşük", "Kanıt değil. Host alarmına veya pattern verisine bakın."),
        ("kesin; aday", "Aynı hedefe hem kapsayan hem içeride kalan bloklar denk geldi.",
         "Karışık", "Üstteki 'kesin' satırı dikkate alın."),
        ("host IP envanterde yok", "Asıl kurban bulundu ama listede hiçbir bloğa girmiyor.",
         "-", "Müşteri belirlenemedi. IP listede eksik olabilir."),
        ("(boş)", "Hedef hiçbir blokla kesişmiyor.",
         "-", "Müşteri belirlenemedi."),
    ]:
        row(v, mean, conf, todo, stats["tip"].get(v if v != "(boş)" else None, 0))
    row("")

    row("Kırmızı satırlar", "", font=sub)
    row("Kırmızı", "Cihaz ile pattern_router hiç tutmuyor. Bunlar farklı şeyler: Cihaz devrenin "
        "sonlandığı router, pattern_router ise trafiğin geçtiği router. Farklı olmaları tek "
        "başına hata sayılmaz, bakılması gereken satır demektir. Eşleşme tipi 'aday' olup da "
        "kırmızı olanlar şüphelidir.")
    ws.cell(row=ws.max_row, column=1).fill = RED
    row("Renksiz", "İki sütundan biri boş olduğu için karşılaştırılamadı. pattern_router yalnızca "
        "pattern CSV'si inen alarmlarda dolu oluyor.")
    row("", f"{stats['red']} satır kırmızı, toplam {stats['rows']} satır")
    row("")

    row("Sayılar", "", font=sub)
    for k, v in [("Listedeki blok", stats["ranges"]),
                 ("Hedef adres", stats["dest_total"]),
                 ("Eşleşen", stats["dest_matched"]),
                 ("Eşleşmeyen", stats["dest_unmatched"]),
                 ("Tablo satırı", stats["rows"]),
                 ("Kurbanı bilinen host alarmı", stats["hosts"])]:
        row(k, v)

    ws.column_dimensions["A"].width = 30
    ws.column_dimensions["B"].width = 86
    ws.column_dimensions["C"].width = 14
    ws.column_dimensions["D"].width = 52
    ws.column_dimensions["E"].width = 12


def build(dest_path: Path, ranges_path: Path, out_path: Path,
          imt_path: Path | None = None) -> dict:
    ranges = read_ranges(ranges_path)
    print(f"aralık listesi: {len(ranges)} blok")

    imt = read_imt(imt_path) if imt_path else {}
    if imt:
        print(f"IMT listesi: {len(imt)} IMT_ID")

    wb = load_workbook(dest_path)
    if "Destinations" not in wb.sheetnames:
        sys.exit(f"'{dest_path.name}' içinde 'Destinations' sayfası yok: {wb.sheetnames}")

    dh, drows = read_sheet(wb, "Destinations")
    di = {name: i for i, name in enumerate(dh)}

    # Alarm bilgisi (varsa) — zaman ve tip için.
    alerts: dict[str, dict] = {}
    if "Alerts" in wb.sheetnames:
        ah, arows = read_sheet(wb, "Alerts")
        ai = {name: i for i, name in enumerate(ah)}
        for r in arows:
            aid = str(r[ai["id"]] or "").strip()
            if aid:
                alerts[aid] = {k: (str(r[i]) if i < len(r) and r[i] is not None else "")
                               for k, i in ai.items()}

    hosts = host_index(alerts)
    print(f"host alarmı (kurban IP'si bilinen): {len(hosts)}")

    out_rows: list[list] = []
    matched = unmatched = 0
    for r in drows:
        dest = str(r[di["destination"]] or "").strip()
        if not dest:
            continue
        source = str(r[di["sources"]] or "").replace("\n", ", ") if "sources" in di else ""
        routers = [x.strip() for x in str(r[di["routers"]] or "").replace(";", "\n").split("\n")
                   if x.strip()] if "routers" in di else []
        hits = match(dest, ranges)
        if hits:
            matched += 1
        else:
            unmatched += 1
        ids = [x.strip() for x in str(r[di["alert_ids"]] or "").replace(";", "\n").split("\n") if x.strip()]

        def fields(hs):
            j = lambda k: "\n".join(dict.fromkeys(h.get(k, "") for h in hs if h.get(k)))
            return ("\n".join(h["net"] for h in hs), j("ci"), j("musteri"), j("musteri_no"),
                    j("servis"), j("cihaz"), j("arayuz"), j("arayuz_tipi"))

        dn = None
        try:
            dn = ipa.ip_network(dest, strict=False)
        except ValueError:
            pass

        for aid in ids or [""]:
            a = alerts.get(aid, {})
            hs, host_ip = hits, ""
            tip = "; ".join(dict.fromkeys(h["tip"] for h in hs)) if hs else ""

            # Hedef geniş bir prefix ve elde yalnızca "aday" eşleşme varsa (ya da hiç yoksa),
            # aynı olaya ait host alarmından gerçek kurban IP'sini bulmayı dene.
            if dn is not None and dn.prefixlen < dn.max_prefixlen and \
               all(h["tip"] == "aday" for h in hs):
                vics = resolve_victim(dn, a.get("managed_object", ""), parse_start(a.get("start", "")), hosts)
                if vics:
                    host_ip = "\n".join(vics)
                    vhits = [h for v in vics for h in match(v, ranges)]
                    seen_n = set()
                    vhits = [h for h in vhits if not (h["net"] in seen_n or seen_n.add(h["net"]))]
                    hs = vhits
                    tip = ("kesin (host alarmı)" if vhits else "host IP envanterde yok")

            nets, cis, mus, nos, srv, dev, itf, itip = fields(hs)
            # Arayüz Tipi = IMT_ID; her biri için devre numarası ve bant genişliğini getir.
            tips = [t.strip() for t in itip.split("\n") if t.strip()]
            devre = "\n".join(dict.fromkeys(
                d for t in tips for d in imt.get(t, {}).get("devre", [])))
            bw = "\n".join(dict.fromkeys(
                b for t in tips for b in imt.get(t, {}).get("bw", [])))
            inv_dev = {x.strip() for x in dev.split("\n") if x.strip()}
            mismatch = bool(hs and routers and inv_dev and not (inv_dev & set(routers)))

            out_rows.append([aid, a.get("start", ""), a.get("alert_type", ""), dest, host_ip,
                             source, tip, nets, cis, mus, nos, srv, dev, itf, itip, devre, bw,
                             "\n".join(routers), len(hs), mismatch])

    print(f"destination: {matched} eşleşti, {unmatched} eşleşmedi")
    print(f"satır (alarm x hedef): {len(out_rows)}")

    if OUT_SHEET in wb.sheetnames:
        del wb[OUT_SHEET]
    ws = wb.create_sheet(OUT_SHEET)
    ws.append(OUT_COLS)
    red_n = 0
    for row in out_rows:
        ws.append(row[:-1])                      # son eleman işaret; sayfaya yazılmaz
        if row[-1]:
            red_n += 1
            for cell in ws[ws.max_row]:
                cell.fill = RED
    print(f"cihaz/router uyuşmayan (kırmızı) satır: {red_n}")

    for c in ws[1]:
        c.font = Font(bold=True)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    widths = {"alert_id": 11, "start": 14, "alert_type": 20, "destination": 20, "host_hedef": 17,
              "kaynak": 20, "eşleşme_tipi": 20, "eşleşen_blok": 20, "CI Adı": 46,
              "Müşteri Adı": 42, "Müşteri No": 12, "CI Servis": 12, "Cihaz": 26, "Arayüz": 22,
              "Arayüz Tipi": 16, "Devre No": 18, "Bandwidth": 12, "pattern_router": 28,
              "eşleşme_sayısı": 8}
    for i, name in enumerate(OUT_COLS, 1):
        ws.column_dimensions[get_column_letter(i)].width = widths.get(name, 16)
    wrap = {OUT_COLS.index(n) + 1 for n in ("host_hedef", "eşleşen_blok", "CI Adı", "Müşteri Adı",
                                            "Müşteri No", "CI Servis", "Cihaz", "Arayüz",
                                            "Arayüz Tipi", "Devre No", "Bandwidth", "pattern_router")}
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            if cell.column in wrap and cell.value and "\n" in str(cell.value):
                cell.alignment = Alignment(wrap_text=True, vertical="top")

    from collections import Counter
    tip_col = OUT_COLS.index("eşleşme_tipi")
    stats = {
        "tip": Counter(r[tip_col] or None for r in out_rows),
        "red": red_n, "rows": len(out_rows), "ranges": len(ranges), "hosts": len(hosts),
        "dest_total": matched + unmatched, "dest_matched": matched, "dest_unmatched": unmatched,
    }
    write_info_sheet(wb, stats)

    wb.save(out_path)
    print(f"yazıldı: {out_path}")
    return {**stats, "tip": dict(stats["tip"]), "out": str(out_path)}


def main() -> None:
    args = sys.argv[1:]
    imt = None
    if "--imt" in args:
        k = args.index("--imt")
        if k + 1 >= len(args):
            sys.exit("--imt için dosya yolu verilmedi.")
        imt = Path(args[k + 1])
        del args[k:k + 2]
    if len(args) < 2:
        sys.exit(__doc__)
    dest = Path(args[0])
    ranges = Path(args[1])
    out = Path(args[2]) if len(args) > 2 else dest.with_name(dest.stem + "_musteri.xlsx")
    build(dest, ranges, out, imt)


if __name__ == "__main__":
    main()
