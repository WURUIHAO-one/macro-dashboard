#!/usr/bin/env python3
"""Macro Dashboard v2 official data pipeline (Python standard library only).

Fetches official US macroeconomic & market liquidity data from:
  - FRED JSON API (primary when FRED_API_KEY env var is configured)
  - BLS Public API v1 (or v2 when BLS_API_KEY env var is configured)
  - BEA NIPA release tables (NipaDataM.txt / NipaDataQ.txt)
  - US Treasury Daily Nominal & Real Yield Curve CSVs
  - US Treasury FiscalData API (DTS TGA daily balance & Auctions)
  - US TreasuryDirect API (latest completed Treasury auctions)
  - NY Fed Markets API (ON RRP operations)
  - Federal Reserve H.4.1 release & official press RSS feeds
  - Chicago Fed NFCI, Cleveland Fed Median CPI, Dallas Fed Trimmed Mean PCE
  - CBOE VIX historical daily CSV

Produces Schema v2 aggregate datasets in data/ while preserving all 8 legacy
JSON datasets intact. Zero fabricated or interpolated readings.
"""

from __future__ import annotations

import concurrent.futures
import csv
import datetime
import email.utils
import gzip
import html
import io
import json
import math
import os
import re
import statistics
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT_DIR, "data")

USER_AGENT = "Mozilla/5.0 (compatible; MacroDashboard/2.0; +https://github.com)"
BOUNDARY_NOTE = "纯事实口径，不含观点推测或投资建议"
NET_LIQ_FORMULA = "Net Liquidity (T USD) = (WALCL - WTREGEN - RRPONTSYD * 1000) / 1,000,000"

TODAY_UTC = datetime.datetime.now(datetime.timezone.utc).date()
GENERATED_AT = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
HISTORY_CUTOFF_5Y = (TODAY_UTC - datetime.timedelta(days=365 * 5 + 45)).isoformat()
HISTORY_CUTOFF_3Y = (TODAY_UTC - datetime.timedelta(days=365 * 3 + 30)).isoformat()


# ---------------------------------------------------------------------------
# Generic I/O & HTTP helpers
# ---------------------------------------------------------------------------

def http_get(
    url: str,
    timeout: int = 18,
    headers: dict[str, str] | None = None,
    data: bytes | None = None,
    retries: int = 2,
) -> bytes:
    hdrs = {"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"}
    if headers:
        hdrs.update(headers)
    last_err: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, data=data, headers=hdrs)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                if resp.headers.get("Content-Encoding", "").lower() == "gzip":
                    raw = gzip.decompress(raw)
                return raw
        except Exception as exc:
            last_err = exc
            if attempt >= retries:
                break
    raise RuntimeError(f"HTTP request failed for {url}: {last_err}") from last_err


def load_json_file(filename: str) -> dict[str, Any]:
    path = os.path.join(DATA_DIR, filename)
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def write_json_file(filename: str, payload: Any) -> None:
    path = os.path.join(DATA_DIR, filename)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")


def safe_float(val: Any) -> float | None:
    if val is None:
        return None
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return float(val) if math.isfinite(float(val)) else None
    s = str(val).strip().replace(",", "").replace("%", "")
    if not s or s.lower() in {"null", "na", "n/a", "nan", ".", "-", "—", "#nan"}:
        return None
    try:
        num = float(s)
        return num if math.isfinite(num) else None
    except ValueError:
        return None


def rnum(val: float | None, digits: int = 2) -> float | None:
    if val is None or not math.isfinite(val):
        return None
    return round(float(val), digits)


def dedupe_sort_points(
    points: list[tuple[str, float]], min_date: str | None = None
) -> list[dict[str, Any]]:
    by_date: dict[str, float] = {}
    for d, v in points:
        if not d or not math.isfinite(v):
            continue
        if min_date and d < min_date:
            continue
        by_date[d] = v
    return [{"date": d, "value": by_date[d]} for d in sorted(by_date.keys())]


def compute_percentile(history: list[dict[str, Any]], years: int) -> float | None:
    if len(history) < 12:
        return None
    latest_dt = datetime.date.fromisoformat(history[-1]["date"])
    cutoff = (latest_dt - datetime.timedelta(days=int(years * 365.25))).isoformat()
    window = [p["value"] for p in history if p["date"] >= cutoff]
    if len(window) < 12:
        return None
    latest_val = history[-1]["value"]
    rank = sum(1 for v in window if v <= latest_val) / len(window) * 100.0
    return round(rank, 1)


def build_series_v2(
    *,
    series_id: str,
    name: str,
    en_name: str,
    pillar: str,
    tier: str,
    priority: str,
    unit: str,
    delta_unit: str,
    frequency: str,
    source: str,
    source_series: str,
    direction_semantics: str,
    description: str,
    thresholds: list[dict[str, Any]],
    history: list[dict[str, Any]] | None = None,
    history_mom: list[dict[str, Any]] | None = None,
    history_3m_ann: list[dict[str, Any]] | None = None,
    status_override: str | None = None,
    yoy: float | None = None,
    mom: float | None = None,
    ann_3m: float | None = None,
    ann_6m: float | None = None,
    consensus: float | None = None,
    surprise: float | None = None,
    digits: int = 2,
    delta_scale: float = 1.0,
) -> dict[str, Any]:
    hist = history or []
    hist_mom = history_mom or []
    hist_3m = history_3m_ann or []

    # Round values cleanly for serialization
    hist = [{"date": p["date"], "value": round(p["value"], digits)} for p in hist]
    hist_mom = [{"date": p["date"], "value": round(p["value"], 2)} for p in hist_mom]
    hist_3m = [{"date": p["date"], "value": round(p["value"], 2)} for p in hist_3m]

    if status_override:
        status = status_override
    elif len(hist) >= 2:
        status = "ok"
    elif len(hist) == 1:
        status = "partial"
    else:
        status = "unavailable"

    if status == "unavailable" or not hist:
        latest_obj = {
            "date": None,
            "value": None,
            "previous_date": None,
            "previous_value": None,
            "delta": None,
            "delta_unit": delta_unit,
            "yoy": None,
            "mom": None,
            "ann_3m": None,
            "ann_6m": None,
            "percentile_3y": None,
            "percentile_5y": None,
            "consensus": consensus,
            "surprise": None,
        }
    else:
        cur = hist[-1]
        prev = hist[-2] if len(hist) >= 2 else None
        delta_val = (
            round((cur["value"] - prev["value"]) * delta_scale, digits if delta_scale == 1.0 else 1)
            if prev is not None
            else None
        )
        surp = surprise
        if surp is None and consensus is not None:
            surp = round(cur["value"] - consensus, digits)
        latest_obj = {
            "date": cur["date"],
            "value": cur["value"],
            "previous_date": prev["date"] if prev else None,
            "previous_value": prev["value"] if prev else None,
            "delta": delta_val,
            "delta_unit": delta_unit,
            "yoy": rnum(yoy, 2),
            "mom": rnum(mom, 2),
            "ann_3m": rnum(ann_3m, 2),
            "ann_6m": rnum(ann_6m, 2),
            "percentile_3y": compute_percentile(hist, 3),
            "percentile_5y": compute_percentile(hist, 5),
            "consensus": rnum(consensus, digits) if consensus is not None else None,
            "surprise": rnum(surp, digits) if surp is not None else None,
        }

    return {
        "id": series_id,
        "name": name,
        "en_name": en_name,
        "pillar": pillar,
        "tier": tier,
        "priority": priority,
        "unit": unit,
        "frequency": frequency,
        "source": source,
        "source_series": source_series,
        "status": status,
        "latest": latest_obj,
        "thresholds": thresholds,
        "direction_semantics": direction_semantics,
        "description": description,
        "history": hist,
        "history_mom": hist_mom,
        "history_3m_ann": hist_3m,
    }


def unavailable_series(
    *,
    series_id: str,
    name: str,
    en_name: str,
    pillar: str,
    tier: str,
    priority: str,
    unit: str,
    delta_unit: str,
    frequency: str,
    source_series: str,
    direction_semantics: str,
    description: str,
    thresholds: list[dict[str, Any]],
) -> dict[str, Any]:
    return build_series_v2(
        series_id=series_id,
        name=name,
        en_name=en_name,
        pillar=pillar,
        tier=tier,
        priority=priority,
        unit=unit,
        delta_unit=delta_unit,
        frequency=frequency,
        source="FRED",
        source_series=source_series,
        direction_semantics=direction_semantics,
        description=f"{description}（当前未获取到官方数据，需要配置 FRED_API_KEY）",
        thresholds=thresholds,
        history=[],
        status_override="unavailable",
    )


# ---------------------------------------------------------------------------
# Official data fetchers
# ---------------------------------------------------------------------------

def fetch_fred_api_series(series_id: str, api_key: str, start_date: str) -> list[tuple[str, float]]:
    params = urllib.parse.urlencode(
        {
            "series_id": series_id,
            "api_key": api_key,
            "file_type": "json",
            "observation_start": start_date,
        }
    )
    url = f"https://api.stlouisfed.org/fred/series/observations?{params}"
    raw = http_get(url, timeout=15)
    doc = json.loads(raw.decode("utf-8"))
    out: list[tuple[str, float]] = []
    for obs in doc.get("observations", []):
        v = safe_float(obs.get("value"))
        d = obs.get("date")
        if d and v is not None:
            out.append((d, v))
    return out


def fetch_fred_csv_series(series_id: str, start_date: str, timeout: int = 6) -> list[tuple[str, float]]:
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={urllib.parse.quote(series_id)}"
    raw = http_get(url, timeout=timeout, retries=0)
    text = raw.decode("utf-8-sig", errors="ignore")
    out: list[tuple[str, float]] = []
    reader = csv.reader(io.StringIO(text))
    next(reader, None)
    for row in reader:
        if len(row) < 2:
            continue
        d = row[0].strip()
        if d < start_date:
            continue
        v = safe_float(row[1])
        if v is not None:
            out.append((d, v))
    return out


def fetch_bls_batch(
    series_ids: list[str], start_year: int, end_year: int, api_key: str | None = None
) -> dict[str, dict[tuple[int, str], float]]:
    """Fetch up to 25 BLS series per request. Returns {sid: {(year, period): float}}."""
    result: dict[str, dict[tuple[int, str], float]] = {sid: {} for sid in series_ids}
    url = (
        "https://api.bls.gov/publicAPI/v2/timeseries/data/"
        if api_key
        else "https://api.bls.gov/publicAPI/v1/timeseries/data/"
    )
    chunk_size = 25
    for i in range(0, len(series_ids), chunk_size):
        chunk = series_ids[i : i + chunk_size]
        payload: dict[str, Any] = {
            "seriesid": chunk,
            "startyear": str(start_year),
            "endyear": str(end_year),
        }
        if api_key:
            payload["registrationkey"] = api_key
        raw = http_get(
            url,
            timeout=25,
            headers={"Content-Type": "application/json"},
            data=json.dumps(payload).encode("utf-8"),
        )
        doc = json.loads(raw.decode("utf-8"))
        for s in doc.get("Results", {}).get("series", []):
            sid = s.get("seriesID")
            if sid not in result:
                continue
            for item in s.get("data", []):
                yr = int(item["year"])
                per = item["period"]
                val = safe_float(item.get("value"))
                if val is not None:
                    result[sid][(yr, per)] = val
    return result


def fetch_treasury_yield_curves(years: list[int]) -> dict[str, list[tuple[str, float]]]:
    """Fetch nominal & real US Treasury constant maturity curves from home.treasury.gov."""
    nom_cols = {"2 Yr": "DGS2", "5 Yr": "DGS5", "10 Yr": "DGS10", "3 Mo": "DGS3MO"}
    real_cols = {"5 YR": "DFII5", "10 YR": "DFII10"}
    out: dict[str, list[tuple[str, float]]] = {k: [] for k in [*nom_cols.values(), *real_cols.values()]}

    def parse_mmddyyyy(s: str) -> str | None:
        s = s.strip()
        try:
            return datetime.datetime.strptime(s, "%m/%d/%Y").date().isoformat()
        except ValueError:
            return None

    def fetch_one(kind: str, yr: int) -> tuple[str, str]:
        url = (
            f"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
            f"daily-treasury-rates.csv/{yr}/all?type={kind}&field_tdr_date_value={yr}&page&_format=csv"
        )
        raw = http_get(url, timeout=18)
        return kind, raw.decode("utf-8-sig", errors="ignore")

    jobs = [
        ("daily_treasury_yield_curve", y) for y in years
    ] + [
        ("daily_treasury_real_yield_curve", y) for y in years
    ]
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futs = [pool.submit(fetch_one, k, y) for k, y in jobs]
        for fut in concurrent.futures.as_completed(futs):
            try:
                kind, text = fut.result()
            except Exception:
                continue
            reader = csv.DictReader(io.StringIO(text))
            mapping = nom_cols if kind == "daily_treasury_yield_curve" else real_cols
            for row in reader:
                dt = parse_mmddyyyy(row.get("Date", ""))
                if not dt:
                    continue
                for col, target in mapping.items():
                    val = safe_float(row.get(col))
                    if val is not None:
                        out[target].append((dt, val))
    return out


def fetch_nyfed_rrp(start_date: str) -> list[tuple[str, float]]:
    """Fetch daily ON RRP totalAmtAccepted (converted to Billions of USD)."""
    url = f"https://markets.newyorkfed.org/api/rp/reverserepo/propositions/search.json?startDate={start_date}"
    raw = http_get(url, timeout=20)
    doc = json.loads(raw.decode("utf-8"))
    by_date: dict[str, float] = {}
    for op in doc.get("repo", {}).get("operations", []):
        if op.get("operationType") != "Reverse Repo":
            continue
        d = op.get("operationDate")
        amt = safe_float(op.get("totalAmtAccepted"))
        if d and amt is not None:
            # Sum multiple operations on same date if any; convert USD -> Billions USD
            by_date[d] = by_date.get(d, 0.0) + amt / 1_000_000_000.0
    return sorted(by_date.items())


def fetch_cboe_vix(start_date: str) -> list[tuple[str, float]]:
    url = "https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv"
    raw = http_get(url, timeout=20)
    text = raw.decode("utf-8-sig", errors="ignore")
    out: list[tuple[str, float]] = []
    reader = csv.DictReader(io.StringIO(text))
    for row in reader:
        ds = (row.get("DATE") or "").strip()
        try:
            d = datetime.datetime.strptime(ds, "%m/%d/%Y").date().isoformat()
        except ValueError:
            continue
        if d < start_date:
            continue
        v = safe_float(row.get("CLOSE"))
        if v is not None:
            out.append((d, v))
    return out


def fetch_chicago_fed_nfci(start_date: str) -> list[tuple[str, float]]:
    url = "https://www.chicagofed.org/-/media/publications/nfci/nfci-data-series-csv.csv"
    raw = http_get(url, timeout=20)
    text = raw.decode("utf-8-sig", errors="ignore")
    out: list[tuple[str, float]] = []
    reader = csv.DictReader(io.StringIO(text))
    for row in reader:
        ds = (row.get("Friday_of_Week") or "").strip()
        try:
            d = datetime.datetime.strptime(ds, "%m/%d/%Y").date().isoformat()
        except ValueError:
            continue
        if d < start_date:
            continue
        v = safe_float(row.get("NFCI"))
        if v is not None:
            out.append((d, v))
    return out


def fetch_cleveland_median_cpi(start_date: str) -> list[tuple[str, float]]:
    url = "https://www.clevelandfed.org/-/media/files/webcharts/mediancpi/mediancpi_chartdata.csv"
    raw = http_get(url, timeout=20)
    text = raw.decode("utf-8-sig", errors="ignore")
    out: list[tuple[str, float]] = []
    reader = csv.DictReader(io.StringIO(text))
    for row in reader:
        d = (row.get("date") or "").strip()
        if not d or d < start_date:
            continue
        v = safe_float(row.get("mediancpi"))
        if v is not None:
            out.append((d, v))
    return out


def fetch_dallas_trimmed_pce(start_date: str) -> dict[str, list[tuple[str, float]]]:
    """Parse Dallas Fed pcehist.xls (.xlsx) via stdlib zipfile + XML."""
    url = "https://www.dallasfed.org/-/media/documents/research/pce/pcehist.xls"
    raw = http_get(url, timeout=20)
    out = {"yoy": [], "ann_6m": [], "ann_1m": []}
    d0 = datetime.date(1899, 12, 30)
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        root = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    for row in root.findall(".//m:sheetData/m:row", ns):
        cells = row.findall("m:c", ns)
        if len(cells) < 4:
            continue
        # Only numeric date serial rows (col A is numeric, not shared string)
        if cells[0].attrib.get("t") == "s":
            continue
        v0 = cells[0].find("m:v", ns)
        if v0 is None or v0.text is None:
            continue
        serial = safe_float(v0.text)
        if serial is None or serial < 20000:
            continue
        dt = (d0 + datetime.timedelta(days=int(round(serial)))).isoformat()
        if dt < start_date:
            continue
        vals = []
        for idx in (1, 2, 3):
            if idx < len(cells) and cells[idx].attrib.get("t") != "s":
                ve = cells[idx].find("m:v", ns)
                vals.append(safe_float(ve.text if ve is not None else None))
            else:
                vals.append(None)
        if vals[0] is not None:
            out["ann_1m"].append((dt, vals[0]))
        if vals[1] is not None:
            out["ann_6m"].append((dt, vals[1]))
        if vals[2] is not None:
            out["yoy"].append((dt, vals[2]))
    return out


def fetch_bea_nipa(min_year: int) -> dict[str, dict[str, float]]:
    """Fetch BEA FlatFiles.zip (nipadataM.txt + nipadataQ.txt) for PCE / Core PCE / Supercore / Real GDP."""
    targets_m = {"DPCERG", "DPCCRG", "IA001260"}
    targets_q = {"A191RL"}
    result: dict[str, dict[str, float]] = {k: {} for k in targets_m | targets_q}

    def parse_lines(raw_bytes: bytes, targets: set[str]) -> None:
        prefixes = tuple(f"{t},".encode("ascii") for t in targets)
        for bline in raw_bytes.splitlines():
            if not bline.startswith(prefixes):
                continue
            line = bline.decode("utf-8", errors="ignore").strip()
            parts = line.split(",", 2)
            if len(parts) < 3:
                continue
            code = parts[0].strip()
            period = parts[1].strip()
            val_s = parts[2].strip().strip('"')
            try:
                yr = int(period[:4])
            except ValueError:
                continue
            if yr < min_year:
                continue
            v = safe_float(val_s)
            if v is not None:
                result[code][period] = v

    raw_zip = http_get(
        "https://apps.bea.gov/national/Release/TXT/FlatFiles.zip",
        timeout=180,
        retries=1,
    )
    with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
        names = {n.lower(): n for n in zf.namelist()}
        if "nipadatam.txt" in names:
            parse_lines(zf.read(names["nipadatam.txt"]), targets_m)
        if "nipadataq.txt" in names:
            parse_lines(zf.read(names["nipadataq.txt"]), targets_q)
    return result


def fetch_fed_h41_latest() -> dict[str, list[tuple[str, float]]]:
    """Parse current Fed H.4.1 release HTML for latest & prior-week Wednesday WALCL and WTREGEN (M USD)."""
    url = "https://www.federalreserve.gov/releases/h41/current/h41.htm"
    raw = http_get(url, timeout=20)
    text = raw.decode("utf-8", errors="ignore")

    m_date = re.search(r"Wednesday\s+([A-Z][a-z]+\s+\d{1,2},\s+\d{4})", text)
    if not m_date:
        return {"WALCL": [], "WTREGEN": []}
    date_str = m_date.group(1)
    wed_dt: datetime.date | None = None
    for fmt in ("%b %d, %Y", "%B %d, %Y"):
        try:
            wed_dt = datetime.datetime.strptime(date_str, fmt).date()
            break
        except ValueError:
            continue
    if wed_dt is None:
        return {"WALCL": [], "WTREGEN": []}
    prev_wed = wed_dt - datetime.timedelta(days=7)

    def parse_h41_num(cell: str) -> float | None:
        cleaned = html.unescape(cell).replace("\xa0", " ")
        cleaned = re.sub(r"\s+", "", cleaned)
        return safe_float(cleaned)

    walcl_pts: list[tuple[str, float]] = []
    tga_pts: list[tuple[str, float]] = []

    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", text, re.S | re.I)
    for r in rows:
        cells = [
            re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", c))).strip()
            for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", r, re.S | re.I)
        ]
        if len(cells) < 4:
            continue
        label = cells[0]
        # Consolidated Statement table has columns: [Label, Eliminations, Wednesday level, Change 1w, Change 1y]
        if label == "Total assets" and not walcl_pts and cells[1].startswith("("):
            lvl = parse_h41_num(cells[2])
            chg1w = parse_h41_num(cells[3])
            if lvl is not None and lvl > 1_000_000:
                if chg1w is not None:
                    walcl_pts.append((prev_wed.isoformat(), lvl - chg1w))
                walcl_pts.append((wed_dt.isoformat(), lvl))
        if label == "U.S. Treasury, General Account" and not tga_pts and cells[1] in {"", "(0)"}:
            lvl = parse_h41_num(cells[2])
            chg1w = parse_h41_num(cells[3])
            if lvl is not None and lvl > 1_000:
                if chg1w is not None:
                    tga_pts.append((prev_wed.isoformat(), lvl - chg1w))
                tga_pts.append((wed_dt.isoformat(), lvl))
    return {"WALCL": walcl_pts, "WTREGEN": tga_pts}


def fetch_fiscaldata_tga_daily(start_date: str) -> list[tuple[str, float]]:
    """Fetch daily TGA closing balance (Millions USD) from Treasury FiscalData DTS API."""
    base = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/dts/operating_cash_balance"
    by_date: dict[str, float] = {}
    page = 1
    while True:
        params = urllib.parse.urlencode(
            {
                "filter": f"record_date:gte:{start_date}",
                "sort": "record_date",
                "page[size]": "1000",
                "page[number]": str(page),
            }
        )
        raw = http_get(f"{base}?{params}", timeout=25)
        doc = json.loads(raw.decode("utf-8"))
        rows = doc.get("data", [])
        if not rows:
            break
        for row in rows:
            acct = (row.get("account_type") or "").strip()
            if "Treasury General Account (TGA)" not in acct:
                continue
            # Skip opening / deposits / withdrawals rows; keep Closing Balance (new schema) or legacy exact TGA row
            if "Opening" in acct or "Deposits" in acct or "Withdrawals" in acct:
                continue
            d = row.get("record_date")
            # New DTS schema puts closing balance in open_today_bal; legacy puts it in close_today_bal
            val = safe_float(row.get("close_today_bal"))
            if val is None:
                val = safe_float(row.get("open_today_bal"))
            if d and val is not None:
                by_date[d] = val
        total_pages = int(doc.get("meta", {}).get("total-pages", 1) or 1)
        if page >= total_pages or page >= 15:
            break
        page += 1
    return sorted(by_date.items())


def fetch_treasury_auctions(months_back: int = 12) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    """Fetch last 12 months Treasury auctions via FiscalData + TreasuryDirect for real-time coverage."""
    cutoff_date = (TODAY_UTC - datetime.timedelta(days=31 * months_back + 15)).isoformat()
    cutoff_month = (TODAY_UTC.replace(day=1) - datetime.timedelta(days=31 * (months_back - 1))).strftime("%Y-%m")
    records: list[dict[str, Any]] = []
    sources_used: list[str] = []

    # 1. FiscalData od/auctions_query (authoritative historical archive)
    try:
        base = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/od/auctions_query"
        page = 1
        while True:
            params = urllib.parse.urlencode(
                {
                    "filter": f"issue_date:gte:{cutoff_date}",
                    "sort": "-issue_date",
                    "page[size]": "1000",
                    "page[number]": str(page),
                }
            )
            raw = http_get(f"{base}?{params}", timeout=25)
            doc = json.loads(raw.decode("utf-8"))
            rows = doc.get("data", [])
            if not rows:
                break
            for r in rows:
                issue_d = (r.get("issue_date") or "")[:10]
                rec_d = (r.get("record_date") or "")[:10]
                sec_type = (r.get("security_type") or "").strip()
                sec_term = (r.get("security_term") or "").strip()
                off_amt = safe_float(r.get("offering_amt"))
                acc_amt = safe_float(r.get("total_accepted"))
                btc = safe_float(r.get("bid_to_cover_ratio"))
                hy = safe_float(r.get("high_yield"))
                if not issue_d or issue_d > TODAY_UTC.isoformat():
                    continue
                if acc_amt is None and off_amt is None:
                    continue
                is_tips = "TIPS" in sec_type.upper() or (r.get("inflation_index_security") or "").upper() == "YES"
                is_frn = "FRN" in sec_type.upper() or "FLOATING" in sec_type.upper()
                norm_type = "TIPS" if is_tips else ("FRN" if is_frn else sec_type)
                records.append(
                    {
                        "cusip": (r.get("cusip") or "").strip(),
                        "issue_date": issue_d,
                        "record_date": rec_d or issue_d,
                        "security_type": norm_type,
                        "security_term": sec_term,
                        "orig_term": sec_term,
                        "offering_b_usd": round(off_amt / 1e9, 2) if off_amt is not None else None,
                        "accepted_b_usd": round(acc_amt / 1e9, 2) if acc_amt is not None else None,
                        "bid_to_cover": round(btc, 2) if btc is not None else None,
                        "high_yield": round(hy, 3) if hy is not None else None,
                    }
                )
            total_pages = int(doc.get("meta", {}).get("total-pages", 1) or 1)
            if page >= total_pages or page >= 5:
                break
            page += 1
        sources_used.append("FiscalData")
    except Exception as exc:
        print(f"[WARN] FiscalData auctions error: {exc}", file=sys.stderr)

    # 2. Official TreasuryDirect API for real-time recent months (closes FiscalData ~1-2m publication lag)
    try:
        td_start = (TODAY_UTC - datetime.timedelta(days=120)).isoformat()
        for td_type in ("Bill", "Note", "Bond", "TIPS", "FRN"):
            url = (
                f"https://www.treasurydirect.gov/TA_WS/securities/search?"
                f"startDate={td_start}&format=json&type={td_type}"
            )
            raw = http_get(url, timeout=20)
            items = json.loads(raw.decode("utf-8"))
            for r in items:
                issue_d = (r.get("issueDate") or "")[:10]
                rec_d = (r.get("competitiveAuctionCloseDate") or r.get("issueDate") or "")[:10]
                if not issue_d or issue_d > TODAY_UTC.isoformat():
                    continue
                off_amt = safe_float(r.get("offeringAmount"))
                acc_amt = safe_float(r.get("grandTotalParAwarded")) or safe_float(
                    r.get("totalParAwardedInsideOfOfferingAmount")
                )
                btc = safe_float(r.get("bidToCoverRatio"))
                hy = safe_float(r.get("highYield"))
                if acc_amt is None and btc is None:
                    continue
                orig_term = (r.get("originalSecurityTerm") or r.get("securityTerm") or "").strip()
                sec_term = (r.get("securityTerm") or orig_term).strip()
                sec_type = "TIPS" if r.get("inflationProtected") == "Yes" else (
                    "FRN" if r.get("floatingRate") == "Yes" else (r.get("type") or td_type).strip()
                )
                records.append(
                    {
                        "cusip": (r.get("cusip") or "").strip(),
                        "issue_date": issue_d,
                        "record_date": rec_d or issue_d,
                        "security_type": sec_type,
                        "security_term": orig_term or sec_term,
                        "orig_term": orig_term or sec_term,
                        "offering_b_usd": round(off_amt / 1e9, 2) if off_amt is not None else None,
                        "accepted_b_usd": round(acc_amt / 1e9, 2) if acc_amt is not None else None,
                        "bid_to_cover": round(btc, 2) if btc is not None else None,
                        "high_yield": round(hy, 3) if hy is not None else None,
                    }
                )
        sources_used.append("TreasuryDirect")
    except Exception as exc:
        print(f"[WARN] TreasuryDirect auctions error: {exc}", file=sys.stderr)

    # Deduplicate by (issue_date, cusip or term+type+offering), preferring entries with bid_to_cover & accepted
    dedup: dict[tuple[Any, ...], dict[str, Any]] = {}
    for rec in records:
        key = (
            rec["issue_date"],
            rec["cusip"] if rec["cusip"] else f"{rec['security_type']}|{rec['security_term']}|{rec['offering_b_usd']}",
        )
        prev = dedup.get(key)
        if prev is None:
            dedup[key] = rec
        else:
            # Prefer record with richer auction results
            prev_score = sum(x is not None for x in (prev["accepted_b_usd"], prev["bid_to_cover"], prev["high_yield"]))
            cur_score = sum(x is not None for x in (rec["accepted_b_usd"], rec["bid_to_cover"], rec["high_yield"]))
            if cur_score >= prev_score:
                dedup[key] = rec

    all_recs = list(dedup.values())

    # Aggregate issuance_mix_monthly
    monthly: dict[str, dict[str, float]] = {}
    for rec in all_recs:
        amt = rec["accepted_b_usd"] if rec["accepted_b_usd"] is not None else rec["offering_b_usd"]
        if amt is None or amt <= 0:
            continue
        ym = rec["issue_date"][:7]
        if ym < cutoff_month:
            continue
        bucket = monthly.setdefault(ym, {"bills": 0.0, "coupons": 0.0, "tips_frn": 0.0})
        st = rec["security_type"].upper()
        if "BILL" in st or "CMB" in st:
            bucket["bills"] += amt
        elif "TIPS" in st or "FRN" in st:
            bucket["tips_frn"] += amt
        else:
            bucket["coupons"] += amt

    issuance_mix: list[dict[str, Any]] = []
    for ym in sorted(monthly.keys())[-12:]:
        b = monthly[ym]["bills"]
        c = monthly[ym]["coupons"]
        tf = monthly[ym]["tips_frn"]
        tot = b + c + tf
        issuance_mix.append(
            {
                "month": ym,
                "bills_b_usd": round(b, 1),
                "coupons_b_usd": round(c, 1),
                "tips_frn_b_usd": round(tf, 1),
                "total_b_usd": round(tot, 1),
                "bills_share_pct": round(b / tot * 100.0, 1) if tot > 0 else 0.0,
            }
        )

    # Filter recent_key_auctions: 2Y / 5Y / 10Y / 30Y Note / Bond / TIPS with completed results
    def is_key_auction(rec: dict[str, Any]) -> bool:
        st = rec["security_type"]
        if st not in {"Note", "Bond", "TIPS"}:
            return False
        if rec["bid_to_cover"] is None or rec["high_yield"] is None:
            return False
        term = (rec["orig_term"] or rec["security_term"]).lower()
        return any(
            k in term
            for k in (
                "2-year",
                "5-year",
                "10-year",
                "9-year 10-month",
                "9-year 11-month",
                "30-year",
                "29-year 10-month",
                "29-year 11-month",
            )
        )

    key_aucs = [r for r in all_recs if is_key_auction(r)]
    key_aucs.sort(key=lambda r: (r["issue_date"], r["record_date"]), reverse=True)
    recent_key = [
        {
            "issue_date": r["issue_date"],
            "record_date": r["record_date"],
            "security_type": r["security_type"],
            "security_term": r["security_term"],
            "offering_b_usd": r["offering_b_usd"],
            "accepted_b_usd": r["accepted_b_usd"],
            "bid_to_cover": r["bid_to_cover"],
            "high_yield": r["high_yield"],
        }
        for r in key_aucs[:12]
    ]
    status = "ok" if (issuance_mix or recent_key) else "unavailable"
    return issuance_mix, recent_key, status


def fetch_fed_rss_releases(limit: int = 12) -> tuple[list[dict[str, Any]], str]:
    """Fetch official Federal Reserve RSS feeds for monetary, regulatory, liquidity & legislation updates."""
    feeds = [
        ("https://www.federalreserve.gov/feeds/press_monetary.xml", "monetary"),
        ("https://www.federalreserve.gov/feeds/press_bcreg.xml", "regulatory"),
        ("https://www.federalreserve.gov/feeds/press_orders.xml", "regulatory"),
    ]
    items: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    def classify(default_cat: str, title: str, desc: str) -> str:
        blob = f"{title} {desc}".lower()
        if any(
            k in blob
            for k in (
                "liquidity",
                "repurchase",
                "repo ",
                "standing repo",
                "swap line",
                "balance sheet",
                "reserve balance",
                "btfp",
                "discount window",
            )
        ):
            return "liquidity"
        if default_cat == "monetary":
            return "monetary"
        if any(
            k in blob
            for k in (
                "act ",
                "legislation",
                "congress",
                "rulemaking",
                "final rule",
                "proposed rule",
                "basel",
                "capital framework",
            )
        ):
            return "legislation"
        return "regulatory"

    for url, default_cat in feeds:
        try:
            raw = http_get(url, timeout=15).lstrip(b"\xef\xbb\xbf")
            root = ET.fromstring(raw)
        except Exception as exc:
            print(f"[WARN] Fed RSS error ({url}): {exc}", file=sys.stderr)
            continue
        for it in root.findall(".//item")[:10]:
            link = (it.findtext("link") or "").strip()
            if not link or link in seen_urls:
                continue
            seen_urls.add(link)
            title = re.sub(r"\s+", " ", html.unescape(it.findtext("title") or "")).strip()
            desc = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", it.findtext("description") or ""))).strip()
            pub_raw = (it.findtext("pubDate") or "").strip()
            iso_date = TODAY_UTC.isoformat()
            if pub_raw:
                try:
                    dt = email.utils.parsedate_to_datetime(pub_raw)
                    iso_date = dt.date().isoformat()
                except Exception:
                    pass
            summary = desc[:220] if desc else title
            items.append(
                {
                    "date": iso_date,
                    "category": classify(default_cat, title, desc),
                    "title": title,
                    "summary": summary,
                    "url": link,
                }
            )

    items.sort(key=lambda x: (x["date"], x["category"] == "monetary"), reverse=True)
    # Ensure a balanced mix led by monetary releases
    monetary = [x for x in items if x["category"] in {"monetary", "liquidity"}][:7]
    others = [x for x in items if x not in monetary][:5]
    merged = sorted(monetary + others, key=lambda x: x["date"], reverse=True)[:limit]
    return merged, ("ok" if merged else "unavailable")


# ---------------------------------------------------------------------------
# Derived series computation helpers
# ---------------------------------------------------------------------------

def monthly_index_to_rates(
    sa_map: dict[tuple[int, int], float],
    nsa_map: dict[tuple[int, int], float] | None = None,
    min_date: str = HISTORY_CUTOFF_5Y,
) -> dict[str, Any]:
    """Compute YoY (preferring NSA if provided), SA MoM, 3M-ann, and 6M-ann from monthly index levels."""
    yoy_base = nsa_map if nsa_map else sa_map
    yoy_pts: list[tuple[str, float]] = []
    mom_pts: list[tuple[str, float]] = []
    ann3_pts: list[tuple[str, float]] = []
    ann6_pts: list[tuple[str, float]] = []

    def shift_ym(yr: int, mo: int, delta_m: int) -> tuple[int, int]:
        total = yr * 12 + (mo - 1) + delta_m
        return total // 12, total % 12 + 1

    for yr, mo in sorted(yoy_base.keys()):
        d = f"{yr:04d}-{mo:02d}-01"
        if d < min_date:
            continue
        cur = yoy_base[(yr, mo)]
        prev12 = yoy_base.get((yr - 1, mo))
        if prev12 and prev12 > 0:
            yoy_pts.append((d, (cur / prev12 - 1.0) * 100.0))

    for yr, mo in sorted(sa_map.keys()):
        d = f"{yr:04d}-{mo:02d}-01"
        if d < min_date:
            continue
        cur = sa_map[(yr, mo)]
        p1 = sa_map.get(shift_ym(yr, mo, -1))
        if p1 and p1 > 0:
            mom_pts.append((d, (cur / p1 - 1.0) * 100.0))
        p3 = sa_map.get(shift_ym(yr, mo, -3))
        if p3 and p3 > 0:
            ann3_pts.append((d, ((cur / p3) ** 4 - 1.0) * 100.0))
        p6 = sa_map.get(shift_ym(yr, mo, -6))
        if p6 and p6 > 0:
            ann6_pts.append((d, ((cur / p6) ** 2 - 1.0) * 100.0))

    return {
        "history_yoy": dedupe_sort_points(yoy_pts, min_date),
        "history_mom": dedupe_sort_points(mom_pts, min_date),
        "history_3m_ann": dedupe_sort_points(ann3_pts, min_date),
        "history_6m_ann": dedupe_sort_points(ann6_pts, min_date),
    }


def bls_to_ym_map(raw_map: dict[tuple[int, str], float]) -> dict[tuple[int, int], float]:
    out: dict[tuple[int, int], float] = {}
    for (yr, per), val in raw_map.items():
        if per.startswith("M") and per != "M13":
            out[(yr, int(per[1:]))] = val
    return out


def compute_sahm_rule(unrate_ym: dict[tuple[int, int], float], min_date: str) -> list[dict[str, Any]]:
    """Exact Sahm Rule: 3M moving avg of UNRATE minus min of prior 12 months' 3M moving averages."""
    def shift_ym(yr: int, mo: int, delta_m: int) -> tuple[int, int]:
        total = yr * 12 + (mo - 1) + delta_m
        return total // 12, total % 12 + 1

    ma3: dict[tuple[int, int], float] = {}
    for yr, mo in sorted(unrate_ym.keys()):
        vals = [unrate_ym.get(shift_ym(yr, mo, k)) for k in (0, -1, -2)]
        if all(v is not None for v in vals):
            ma3[(yr, mo)] = sum(vals) / 3.0  # type: ignore[arg-type]

    pts: list[tuple[str, float]] = []
    for yr, mo in sorted(ma3.keys()):
        d = f"{yr:04d}-{mo:02d}-01"
        if d < min_date:
            continue
        prev_window = [ma3.get(shift_ym(yr, mo, -k)) for k in range(1, 13)]
        valid = [v for v in prev_window if v is not None]
        # Allow >= 9 valid prior-12m points so a single BLS missing month (e.g. 2025-10 shutdown) does not stall 2026
        if len(valid) >= 9:
            pts.append((d, round(ma3[(yr, mo)] - min(valid), 2)))
    return dedupe_sort_points(pts, min_date)


def compute_net_liquidity_series(
    walcl_hist: list[dict[str, Any]],
    wtregen_hist: list[dict[str, Any]],
    rrp_hist: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Align weekly Wednesday dates: (WALCL - WTREGEN - RRPONTSYD * 1000) / 1,000,000 (T USD)."""
    if not walcl_hist or not wtregen_hist or not rrp_hist:
        return []
    tga_map = {p["date"]: p["value"] for p in wtregen_hist}
    tga_dates = sorted(tga_map.keys())
    rrp_dates = [p["date"] for p in rrp_hist]
    rrp_vals = [p["value"] for p in rrp_hist]

    def latest_on_or_before(dates: list[str], vals_map: dict[str, float] | list[float], target: str, max_gap_days: int = 7) -> float | None:
        idx = -1
        for i, d in enumerate(dates):
            if d <= target:
                idx = i
            else:
                break
        if idx < 0:
            return None
        gap = (datetime.date.fromisoformat(target) - datetime.date.fromisoformat(dates[idx])).days
        if gap > max_gap_days:
            return None
        if isinstance(vals_map, dict):
            return vals_map[dates[idx]]
        return vals_map[idx]

    pts: list[tuple[str, float]] = []
    for pt in walcl_hist:
        d = pt["date"]
        w_val = pt["value"]
        t_val = tga_map.get(d)
        if t_val is None:
            t_val = latest_on_or_before(tga_dates, tga_map, d, max_gap_days=3)
        r_val = latest_on_or_before(rrp_dates, rrp_vals, d, max_gap_days=7)
        if t_val is not None and r_val is not None:
            nl = (w_val - t_val - r_val * 1000.0) / 1_000_000.0
            pts.append((d, round(nl, 4)))
    return dedupe_sort_points(pts)


def compute_t5yifr_from_treasury(
    dgs5_pts: list[tuple[str, float]],
    dgs10_pts: list[tuple[str, float]],
    dfii5_pts: list[tuple[str, float]],
    dfii10_pts: list[tuple[str, float]],
) -> list[dict[str, Any]]:
    m5 = dict(dgs5_pts)
    m10 = dict(dgs10_pts)
    r5 = dict(dfii5_pts)
    r10 = dict(dfii10_pts)
    common = sorted(set(m5) & set(m10) & set(r5) & set(r10))
    pts: list[tuple[str, float]] = []
    for d in common:
        be10 = m10[d] - r10[d]
        be5 = m5[d] - r5[d]
        val = ((((1.0 + be10 / 100.0) ** 10) / ((1.0 + be5 / 100.0) ** 5)) ** (1.0 / 5.0) - 1.0) * 100.0
        if math.isfinite(val):
            pts.append((d, round(val, 2)))
    return dedupe_sort_points(pts, HISTORY_CUTOFF_5Y)


def compute_spread(a_pts: list[tuple[str, float]], b_pts: list[tuple[str, float]]) -> list[dict[str, Any]]:
    ma = dict(a_pts)
    mb = dict(b_pts)
    pts = [(d, round(ma[d] - mb[d], 2)) for d in sorted(set(ma) & set(mb))]
    return dedupe_sort_points(pts, HISTORY_CUTOFF_5Y)


# ---------------------------------------------------------------------------
# Schedule v2 upgrade (preserves legacy rows)
# ---------------------------------------------------------------------------

def upgrade_schedule(legacy_sched: dict[str, Any], ppi_latest_ym: str | None) -> dict[str, Any]:
    """Preserve legacy schedule.json fields and append Schema v2 meta + events."""
    sched = dict(legacy_sched)
    tier1_indicators = {"FOMC", "CPI", "NFP", "非农", "PCE"}
    indicator_norm = {"非农": "NFP"}
    title_map = {
        "NFP": "美国非农就业报告 (NFP)",
        "FOMC": "美联储 FOMC 利率决议",
        "CPI": "美国消费者物价指数 (CPI)",
        "PPI": "美国生产者物价指数 (PPI)",
        "GDP": "美国实际 GDP 增速",
        "PCE": "美国个人消费支出物价指数 (PCE)",
        "ECI": "美国就业成本指数 (ECI)",
    }

    def parse_et_to_utc(et_str: str) -> str | None:
        m = re.match(r"^(\d{4}-\d{2}-\d{2})\s+(\d{2}):(\d{2})\s+(EST|EDT)$", et_str.strip())
        if not m:
            return None
        d_s, hh, mm, tz = m.groups()
        dt = datetime.datetime.strptime(f"{d_s} {hh}:{mm}", "%Y-%m-%d %H:%M")
        offset_h = 5 if tz == "EST" else 4
        utc_dt = dt + datetime.timedelta(hours=offset_h)
        return utc_dt.strftime("%Y-%m-%dT%H:%M:00Z")

    def extract_period(summary: str, month_str: str) -> str:
        m = re.search(r"(\d{4}-\d{2}|\d{4}\s+Q[1-4])", summary)
        return m.group(1) if m else month_str

    events: list[dict[str, Any]] = []
    for row in sched.get("rows", []):
        raw_ind = row.get("indicator", "")
        ind = indicator_norm.get(raw_ind, raw_ind)
        tier = "tier1" if raw_ind in tier1_indicators or ind in tier1_indicators else "tier2"
        et_s = row.get("scheduledEt") or ""
        bj_s = row.get("scheduledBj") or ""
        utc_s = parse_et_to_utc(et_s)
        code = str(row.get("statusCode", ""))
        summary = row.get("dataSummary") or ""
        period = extract_period(summary, row.get("month", ""))

        if not utc_s or code == "—":
            ev_status = "no_release"
            actual_val = None
        elif code == "3":
            ev_status = "released"
            actual_val = summary
        elif code == "4":
            ev_status = "released"
            actual_val = summary
        else:
            # Auto-promote CAL-2026-12-PPI if BLS 2026-11 PPI is already live
            if row.get("id") == "CAL-2026-12-PPI" and ppi_latest_ym and ppi_latest_ym >= "2026-11":
                ev_status = "released"
                actual_val = f"BLS 官方已发布 {ppi_latest_ym} PPI（详见通胀数据面板）"
            elif utc_s and utc_s < GENERATED_AT:
                ev_status = "released"
                actual_val = summary if "待公布" not in summary else None
            else:
                ev_status = "scheduled"
                actual_val = None

        events.append(
            {
                "id": row.get("id", ""),
                "title": f"{title_map.get(ind, ind)} ({period})",
                "indicator": ind,
                "tier": tier,
                "release_utc": utc_s,
                "release_et": et_s if utc_s else None,
                "release_bjt": f"{bj_s} BJT" if bj_s else None,
                "period": period,
                "source": row.get("agency", ""),
                "previous": None,
                "consensus": None,
                "actual": actual_val,
                "status": ev_status,
            }
        )

    sched["meta"] = {
        "schema_version": "2.0",
        "generated_at": GENERATED_AT,
        "as_of_date": TODAY_UTC.isoformat(),
        "sources": ["BLS", "BEA", "Federal Reserve", "Existing"],
        "boundary": BOUNDARY_NOTE,
    }
    sched["events"] = events
    return sched


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------

def main() -> int:
    fred_key = os.environ.get("FRED_API_KEY", "").strip()
    bls_key = os.environ.get("BLS_API_KEY", "").strip() or None
    has_fred = bool(fred_key)

    source_status: dict[str, dict[str, str]] = {}

    # Load legacy 8 datasets (read-only承接, zero loss)
    legacy_cpi = load_json_file("cpi.json")
    legacy_ppi = load_json_file("ppi.json")
    legacy_nfp = load_json_file("nfp.json")
    legacy_eci = load_json_file("eci.json")
    legacy_gdp = load_json_file("gdp.json")
    legacy_pce = load_json_file("pce.json")
    legacy_fomc = load_json_file("fomc.json")
    legacy_schedule = load_json_file("schedule.json")

    # Quick probe for FRED CSV if no FRED_API_KEY (single fast check, no stall)
    fred_csv_ok = False
    if not has_fred:
        try:
            probe = fetch_fred_csv_series("DGS10", HISTORY_CUTOFF_5Y, timeout=5)
            fred_csv_ok = len(probe) > 10
        except Exception:
            fred_csv_ok = False

    # FRED series list (used as primary when FRED_API_KEY is set, or CSV fallback if reachable)
    fred_ids = [
        "DGS2",
        "DGS10",
        "T10Y2Y",
        "T10Y3M",
        "DFII10",
        "T5YIFR",
        "WALCL",
        "WTREGEN",
        "RRPONTSYD",
        "NFCI",
        "BAMLH0A0HYM2",
        "VIXCLS",
        "DTWEXBGS",
        "SP500",
        "ICSA",
        "JTSJOL",
        "SAHMREALTIME",
        "GDPNOW",
        "INDPRO",
        "PERMIT",
        "MEDCPIM158SFRBCLE",
        "PCETRIM12M159SFRBDAL",
        "PCEPI",
        "PCEPILFE",
        "A191RL1Q225SBEA",
    ]
    fred_data: dict[str, list[tuple[str, float]]] = {}
    if has_fred:
        def _get_fred(sid: str) -> tuple[str, list[tuple[str, float]]]:
            try:
                return sid, fetch_fred_api_series(sid, fred_key, HISTORY_CUTOFF_5Y)
            except Exception as exc:
                print(f"[WARN] FRED API {sid} failed: {exc}", file=sys.stderr)
                return sid, []

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            for sid, pts in pool.map(_get_fred, fred_ids):
                if pts:
                    fred_data[sid] = pts
        source_status["FRED"] = {
            "status": "ok" if fred_data else "unavailable",
            "note": f"FRED Official API fetched {len(fred_data)}/{len(fred_ids)} series.",
        }
    elif fred_csv_ok:
        for sid in fred_ids:
            try:
                pts = fetch_fred_csv_series(sid, HISTORY_CUTOFF_5Y, timeout=6)
                if pts:
                    fred_data[sid] = pts
            except Exception:
                pass
        source_status["FRED"] = {
            "status": "partial" if fred_data else "unavailable",
            "note": f"No FRED_API_KEY; FRED public CSV fetched {len(fred_data)}/{len(fred_ids)} series.",
        }
    else:
        source_status["FRED"] = {
            "status": "unavailable",
            "note": "未配置 FRED_API_KEY 且 FRED 免 Key CSV 不可达；已自动启用美国财政部/NYFed/Fed H.4.1/BLS/BEA/CBOE 官方免 Key 源。",
        }

    # Parallel fetch of all official no-key government / central bank / exchange endpoints
    bls_series_needed = [
        # CPI SA & NSA headline + core + breakdown
        "CUSR0000SA0",
        "CUUR0000SA0",
        "CUSR0000SA0L1E",
        "CUUR0000SA0L1E",
        "CUSR0000SAH1",
        "CUUR0000SAH1",
        "CUSR0000SAF1",
        "CUUR0000SAF1",
        "CUSR0000SA0E",
        "CUUR0000SA0E",
        "CUSR0000SETB01",
        "CUUR0000SETB01",
        "CUSR0000SACL1E",
        "CUUR0000SACL1E",
        "CUSR0000SETA02",
        "CUUR0000SETA02",
        "CUSR0000SASLE",
        "CUUR0000SASLE",
        "CUSR0000SAS4",
        "CUUR0000SAS4",
        "CUSR0000SAM2",
        "CUUR0000SAM2",
        # PPI SA & NSA headline + core + components
        "WPSFD4",
        "WPUFD4",
        "WPSFD49116",
        "WPUFD49116",
        "WPSFD49104",
        "WPUFD49104",
        "WPSFD41",
        "WPUFD41",
        "WPSFD411",
        "WPUFD411",
        "WPSFD412",
        "WPUFD412",
        "WPSFD413",
        "WPUFD413",
        "WPSFD42",
        "WPUFD42",
        "WPSFD422",
        "WPUFD422",
        "WPSFD43",
        "WPUFD43",
        # Labor: NFP, UNRATE, AHE, JOLTS, ECI
        "CES0000000001",
        "LNS14000000",
        "CES0500000003",
        "JTS000000000000000JOL",
        "CIS1010000000000I",
        "CIU1010000000000I",
    ]

    treasury_years = list(range(TODAY_UTC.year - 5, TODAY_UTC.year + 1))

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        f_bls = pool.submit(fetch_bls_batch, bls_series_needed, TODAY_UTC.year - 7, TODAY_UTC.year, bls_key)
        f_tr_curve = pool.submit(fetch_treasury_yield_curves, treasury_years)
        f_tga_daily = pool.submit(fetch_fiscaldata_tga_daily, HISTORY_CUTOFF_3Y)
        f_auctions = pool.submit(fetch_treasury_auctions, 12)
        f_rrp = pool.submit(fetch_nyfed_rrp, HISTORY_CUTOFF_5Y)
        f_vix = pool.submit(fetch_cboe_vix, HISTORY_CUTOFF_5Y)
        f_nfci = pool.submit(fetch_chicago_fed_nfci, HISTORY_CUTOFF_5Y)
        f_med_cpi = pool.submit(fetch_cleveland_median_cpi, HISTORY_CUTOFF_5Y)
        f_trim_pce = pool.submit(fetch_dallas_trimmed_pce, HISTORY_CUTOFF_5Y)
        need_bea_zip = not (
            fred_data.get("PCEPI") and fred_data.get("PCEPILFE") and fred_data.get("A191RL1Q225SBEA")
        )
        f_bea = pool.submit(fetch_bea_nipa, TODAY_UTC.year - 7) if need_bea_zip else None
        f_h41 = pool.submit(fetch_fed_h41_latest)
        f_rss = pool.submit(fetch_fed_rss_releases, 12)

        def safe_res(fut: concurrent.futures.Future[Any] | None, default: Any, label: str) -> Any:
            if fut is None:
                source_status[label] = {"status": "ok", "note": "Covered via FRED API (BEA NIPA series)."}
                return default
            try:
                res = fut.result()
                source_status[label] = {"status": "ok", "note": "Fetched live official data."}
                return res
            except Exception as exc:
                print(f"[WARN] {label} fetch failed: {exc}", file=sys.stderr)
                source_status[label] = {"status": "unavailable", "note": str(exc)}
                return default

        bls_raw = safe_res(f_bls, {}, "BLS")
        tr_curves = safe_res(f_tr_curve, {}, "Treasury_YieldCurve")
        tga_daily_pts = safe_res(f_tga_daily, [], "Treasury_FiscalData_TGA")
        issuance_mix, recent_auctions, auc_status = safe_res(f_auctions, ([], [], "unavailable"), "Treasury_Auctions")
        rrp_nyfed_pts = safe_res(f_rrp, [], "NYFed_RRP")
        vix_cboe_pts = safe_res(f_vix, [], "CBOE_VIX")
        nfci_cf_pts = safe_res(f_nfci, [], "ChicagoFed_NFCI")
        med_cpi_pts = safe_res(f_med_cpi, [], "ClevelandFed_MedianCPI")
        trim_pce_raw = safe_res(f_trim_pce, {"yoy": [], "ann_6m": [], "ann_1m": []}, "DallasFed_TrimmedPCE")
        bea_raw = safe_res(f_bea, {}, "BEA_NIPA")
        h41_raw = safe_res(f_h41, {"WALCL": [], "WTREGEN": []}, "Fed_H41")
        fed_releases, fed_rss_status = safe_res(f_rss, ([], "unavailable"), "Fed_RSS")

    # -----------------------------------------------------------------------
    # 1. Build Markets & Liquidity Series (15 exact keys)
    # -----------------------------------------------------------------------
    def pick_source(
        fred_id: str, fallback_pts: list[tuple[str, float]] | list[dict[str, Any]], fallback_source: str, fallback_code: str
    ) -> tuple[list[dict[str, Any]], str, str]:
        if fred_data.get(fred_id):
            return dedupe_sort_points(fred_data[fred_id], HISTORY_CUTOFF_5Y), "FRED", fred_id
        if fallback_pts:
            if isinstance(fallback_pts[0], dict):
                return fallback_pts, fallback_source, fallback_code  # type: ignore[return-value]
            return dedupe_sort_points(fallback_pts, HISTORY_CUTOFF_5Y), fallback_source, fallback_code  # type: ignore[arg-type]
        return [], "FRED", fred_id

    dgs2_h, dgs2_src, dgs2_code = pick_source("DGS2", tr_curves.get("DGS2", []), "Treasury", "BC_2YEAR")
    dgs10_h, dgs10_src, dgs10_code = pick_source("DGS10", tr_curves.get("DGS10", []), "Treasury", "BC_10YEAR")
    t10y2y_fb = compute_spread(tr_curves.get("DGS10", []), tr_curves.get("DGS2", []))
    t10y2y_h, t10y2y_src, t10y2y_code = pick_source("T10Y2Y", t10y2y_fb, "Treasury", "BC_10YEAR-BC_2YEAR")
    t10y3m_fb = compute_spread(tr_curves.get("DGS10", []), tr_curves.get("DGS3MO", []))
    t10y3m_h, t10y3m_src, t10y3m_code = pick_source("T10Y3M", t10y3m_fb, "Treasury", "BC_10YEAR-BC_3MONTH")
    dfii10_h, dfii10_src, dfii10_code = pick_source("DFII10", tr_curves.get("DFII10", []), "Treasury", "TC_10YEAR")
    t5yifr_fb = compute_t5yifr_from_treasury(
        tr_curves.get("DGS5", []),
        tr_curves.get("DGS10", []),
        tr_curves.get("DFII5", []),
        tr_curves.get("DFII10", []),
    )
    t5yifr_h, t5yifr_src, t5yifr_code = pick_source("T5YIFR", t5yifr_fb, "Treasury", "5Y5Y_BE_DERIVED")

    # WALCL (M USD): FRED primary, Fed H.4.1 current release (2 Wednesdays) fallback -> status='partial' if < 12 pts
    walcl_h, walcl_src, walcl_code = pick_source("WALCL", h41_raw.get("WALCL", []), "Fed", "H.4.1_TOTAL_ASSETS")
    walcl_status_ov = "partial" if (0 < len(walcl_h) < 12) else None

    # WTREGEN (M USD): FRED primary, Wednesday-aligned FiscalData TGA + H.4.1 fallback
    tga_wed_pts = [
        (d, v)
        for d, v in tga_daily_pts
        if datetime.date.fromisoformat(d).weekday() == 2
    ]
    for d, v in h41_raw.get("WTREGEN", []):
        tga_wed_pts.append((d, v))
    wtregen_h, wtregen_src, wtregen_code = pick_source(
        "WTREGEN", tga_wed_pts, "Treasury", "DTS_TGA_WED_M_USD"
    )

    # RRPONTSYD (B USD): FRED primary, NY Fed Markets API fallback
    rrp_h, rrp_src, rrp_code = pick_source("RRPONTSYD", rrp_nyfed_pts, "NYFed", "ON_RRP_ACCEPTED_B_USD")

    # NET_LIQUIDITY (T USD): strictly aligned weekly Wednesday
    net_liq_h = compute_net_liquidity_series(walcl_h, wtregen_h, rrp_h)
    net_liq_status_ov = "partial" if (0 < len(net_liq_h) < 12) else None
    net_liq_src = "FRED" if walcl_src == "FRED" else "Fed"

    # NFCI, VIX, HY OAS, DXY, SP500
    nfci_h, nfci_src, nfci_code = pick_source("NFCI", nfci_cf_pts, "Fed", "CHICAGO_FED_NFCI")
    vix_h, vix_src, vix_code = pick_source("VIXCLS", vix_cboe_pts, "CBOE", "VIX_CLOSE")
    hy_h, hy_src, hy_code = pick_source("BAMLH0A0HYM2", [], "FRED", "BAMLH0A0HYM2")
    dxy_h, dxy_src, dxy_code = pick_source("DTWEXBGS", [], "FRED", "DTWEXBGS")
    sp500_h, sp500_src, sp500_code = pick_source("SP500", [], "FRED", "SP500")

    t5yifr_series = build_series_v2(
        series_id="T5YIFR",
        name="5Y5Y 远期通胀预期",
        en_name="5-Year, 5-Year Forward Inflation Expectation Rate",
        pillar="markets",
        tier="market",
        priority="primary",
        unit="%",
        delta_unit="pp",
        frequency="daily",
        source=t5yifr_src,
        source_series=t5yifr_code,
        direction_semantics="higher_is_hotter",
        description="未来第5年至第10年的市场隐含远期通胀预期（由5Y/10Y名义与TIPS真实收益率推导或FRED直出）。",
        thresholds=[
            {"value": 2.0, "label": "Fed 2.0% 锚定目标", "tone": "target"},
            {"value": 2.5, "label": "2.5% 偏热警戒", "tone": "warning"},
        ],
        history=t5yifr_h,
    )

    markets_series = {
        "DGS2": build_series_v2(
            series_id="DGS2",
            name="2年期美债收益率",
            en_name="2-Year Treasury Yield",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="%",
            delta_unit="bps",
            delta_scale=100.0,
            frequency="daily",
            source=dgs2_src,
            source_series=dgs2_code,
            direction_semantics="higher_is_tighter",
            description="2年期美国国债固定期限名义收益率，紧密定价未来2年FOMC政策利率路径。",
            thresholds=[{"value": 4.0, "label": "4.0% 利率关口", "tone": "neutral"}],
            history=dgs2_h,
        ),
        "DGS10": build_series_v2(
            series_id="DGS10",
            name="10年期美债收益率",
            en_name="10-Year Treasury Yield",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="%",
            delta_unit="bps",
            delta_scale=100.0,
            frequency="daily",
            source=dgs10_src,
            source_series=dgs10_code,
            direction_semantics="higher_is_tighter",
            description="10年期美国国债固定期限名义收益率，全球风险资产折现率之锚。",
            thresholds=[
                {"value": 4.5, "label": "4.5% 估值压力带", "tone": "warning"},
                {"value": 5.0, "label": "5.0% 高利率警戒", "tone": "danger"},
            ],
            history=dgs10_h,
        ),
        "T10Y2Y": build_series_v2(
            series_id="T10Y2Y",
            name="10Y-2Y 美债利差",
            en_name="10Y-2Y Treasury Spread",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="pp",
            delta_unit="bps",
            delta_scale=100.0,
            frequency="daily",
            source=t10y2y_src,
            source_series=t10y2y_code,
            direction_semantics="neutral",
            description="10年期减2年期美债收益率曲线斜率（负值为倒挂）。",
            thresholds=[{"value": 0.0, "label": "0.00pp 倒挂线", "tone": "warning"}],
            history=t10y2y_h,
        ),
        "T10Y3M": build_series_v2(
            series_id="T10Y3M",
            name="10Y-3M 美债利差",
            en_name="10Y-3M Treasury Spread",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="pp",
            delta_unit="bps",
            delta_scale=100.0,
            frequency="daily",
            source=t10y3m_src,
            source_series=t10y3m_code,
            direction_semantics="neutral",
            description="10年期减3个月期美债收益率利差，纽约联储衰退模型核心利差。",
            thresholds=[{"value": 0.0, "label": "0.00pp 倒挂线", "tone": "warning"}],
            history=t10y3m_h,
        ),
        "DFII10": build_series_v2(
            series_id="DFII10",
            name="10年期 TIPS 实际利率",
            en_name="10-Year TIPS Real Yield",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="%",
            delta_unit="bps",
            delta_scale=100.0,
            frequency="daily",
            source=dfii10_src,
            source_series=dfii10_code,
            direction_semantics="higher_is_tighter",
            description="10年期通胀保值国债实际收益率，衡量扣除通胀后的真实资金成本。",
            thresholds=[{"value": 2.0, "label": "2.0% 限制性实际利率", "tone": "warning"}],
            history=dfii10_h,
        ),
        "T5YIFR": t5yifr_series,
        "WALCL": build_series_v2(
            series_id="WALCL",
            name="美联储总资产",
            en_name="Federal Reserve Total Assets",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="M USD",
            delta_unit="M USD",
            frequency="weekly",
            source=walcl_src,
            source_series=walcl_code,
            direction_semantics="higher_is_stronger",
            description=(
                "美联储H.4.1资产负债表总资产（百万美元，周三口径）。"
                + (" 完整5年周频历史需配置 FRED_API_KEY。" if walcl_status_ov == "partial" else "")
            ),
            thresholds=[],
            history=walcl_h,
            status_override=walcl_status_ov,
            digits=0,
        ),
        "WTREGEN": build_series_v2(
            series_id="WTREGEN",
            name="财政部一般账户 TGA（周三）",
            en_name="Treasury General Account (Wednesday)",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="M USD",
            delta_unit="M USD",
            frequency="weekly",
            source=wtregen_src,
            source_series=wtregen_code,
            direction_semantics="higher_is_tighter",
            description="美国财政部在美联储的现金账户TGA余额（百万美元，周三口径；上升对应抽离市场流动性）。",
            thresholds=[],
            history=wtregen_h,
            digits=0,
        ),
        "RRPONTSYD": build_series_v2(
            series_id="RRPONTSYD",
            name="美联储隔夜逆回购 ON RRP",
            en_name="Overnight Reverse Repurchase Agreements",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="B USD",
            delta_unit="B USD",
            frequency="daily",
            source=rrp_src,
            source_series=rrp_code,
            direction_semantics="higher_is_tighter",
            description="纽约联储隔夜逆回购操作成交规模（十亿美元；余额下降释放货币市场流动性）。",
            thresholds=[],
            history=rrp_h,
            digits=2,
        ),
        "NET_LIQUIDITY": build_series_v2(
            series_id="NET_LIQUIDITY",
            name="美联储净流动性",
            en_name="Fed Net Liquidity",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="T USD",
            delta_unit="T USD",
            frequency="weekly",
            source=net_liq_src,
            source_series="WALCL-WTREGEN-RRPONTSYD",
            direction_semantics="higher_is_stronger",
            description=(
                "美联储资产负债表净流动性 = (WALCL - WTREGEN - RRPONTSYD×1000) / 1,000,000（万亿美元，周三对齐）。"
                + (" 当前基于H.4.1最新两周数据，完整5年周频曲线需配置 FRED_API_KEY。" if net_liq_status_ov == "partial" else "")
            ),
            thresholds=[],
            history=net_liq_h,
            status_override=net_liq_status_ov,
            digits=3,
        ),
        "NFCI": build_series_v2(
            series_id="NFCI",
            name="芝加哥联储金融条件指数 NFCI",
            en_name="Chicago Fed National Financial Conditions Index",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="pts",
            delta_unit="pts",
            frequency="weekly",
            source=nfci_src,
            source_series=nfci_code,
            direction_semantics="higher_is_stress",
            description="芝加哥联储周度金融条件指数：0为历史均值，负值表示金融环境偏宽松，正值表示偏紧。",
            thresholds=[
                {"value": 0.0, "label": "0.0 历史均值", "tone": "neutral"},
                {"value": 0.5, "label": "+0.5 显著收紧", "tone": "danger"},
            ],
            history=nfci_h,
            digits=3,
        ),
        "BAMLH0A0HYM2": build_series_v2(
            series_id="BAMLH0A0HYM2",
            name="美国高收益债信用利差 (HY OAS)",
            en_name="ICE BofA US High Yield Option-Adjusted Spread",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="%",
            delta_unit="bps",
            delta_scale=100.0,
            frequency="daily",
            source=hy_src,
            source_series=hy_code,
            direction_semantics="higher_is_stress",
            description="美国高收益企业债期权调整利差（OAS）" + ("" if hy_h else "（需要配置 FRED_API_KEY）"),
            thresholds=[
                {"value": 4.0, "label": "400bps 信用压力警示", "tone": "warning"},
                {"value": 5.0, "label": "500bps 风险事件带", "tone": "danger"},
            ],
            history=hy_h,
        ),
        "VIXCLS": build_series_v2(
            series_id="VIXCLS",
            name="CBOE 波动率指数 VIX",
            en_name="CBOE Volatility Index (VIX)",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="pts",
            delta_unit="pts",
            frequency="daily",
            source=vix_src,
            source_series=vix_code,
            direction_semantics="higher_is_stress",
            description="标普500指数未来30天期权隐含波动率（CBOE官方日收盘）。",
            thresholds=[
                {"value": 20.0, "label": "20 波动中枢", "tone": "warning"},
                {"value": 30.0, "label": "30 恐慌区间", "tone": "danger"},
            ],
            history=vix_h,
        ),
        "DTWEXBGS": build_series_v2(
            series_id="DTWEXBGS",
            name="美元广义贸易加权指数",
            en_name="Nominal Broad U.S. Dollar Index",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="index",
            delta_unit="pts",
            frequency="daily",
            source=dxy_src,
            source_series=dxy_code,
            direction_semantics="higher_is_tighter",
            description="美联储编制的名义广义美元指数" + ("" if dxy_h else "（需要配置 FRED_API_KEY）"),
            thresholds=[],
            history=dxy_h,
        ),
        "SP500": build_series_v2(
            series_id="SP500",
            name="标普 500 指数",
            en_name="S&P 500 Index",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="pts",
            delta_unit="pts",
            frequency="daily",
            source=sp500_src,
            source_series=sp500_code,
            direction_semantics="higher_is_stronger",
            description="美国标普500股票指数收盘点位" + ("" if sp500_h else "（需要配置 FRED_API_KEY）"),
            thresholds=[],
            history=sp500_h,
        ),
    }

    # Build treasury_plumbing (TGA daily + issuance mix + recent key auctions)
    tga_daily_hist_b = [
        {"date": d, "value": round(v / 1000.0, 2)}
        for d, v in tga_daily_pts
    ]

    def tga_delta_days(hist: list[dict[str, Any]], days: int) -> float | None:
        if len(hist) < 2:
            return None
        latest_dt = datetime.date.fromisoformat(hist[-1]["date"])
        target = (latest_dt - datetime.timedelta(days=days)).isoformat()
        ref = None
        for pt in hist:
            if pt["date"] <= target:
                ref = pt["value"]
            else:
                break
        return round(hist[-1]["value"] - ref, 2) if ref is not None else None

    tga_daily_obj = {
        "latest_date": tga_daily_hist_b[-1]["date"] if tga_daily_hist_b else None,
        "balance_b_usd": tga_daily_hist_b[-1]["value"] if tga_daily_hist_b else None,
        "delta_1w_b_usd": tga_delta_days(tga_daily_hist_b, 7),
        "delta_4w_b_usd": tga_delta_days(tga_daily_hist_b, 28),
        "history": tga_daily_hist_b,
    }
    treasury_plumbing = {
        "source": "Treasury",
        "status": "ok" if (tga_daily_hist_b and auc_status == "ok") else ("partial" if (tga_daily_hist_b or auc_status == "ok") else "unavailable"),
        "tga_daily": tga_daily_obj,
        "issuance_mix_monthly": issuance_mix,
        "recent_key_auctions": recent_auctions,
    }

    # Structure FOMC & fed_policy_directives from legacy fomc.json + live Fed RSS
    fomc_hl = legacy_fomc.get("headline", {})
    fomc_mid = safe_float(fomc_hl.get("value"))
    fomc_lower = round(fomc_mid - 0.125, 3) if fomc_mid is not None else None
    fomc_upper = round(fomc_mid + 0.125, 3) if fomc_mid is not None else None

    iorb_val = None
    on_rrp_rate_val = None
    for item in legacy_fomc.get("breakdown", []):
        lbl = item.get("label", "")
        if "IORB" in lbl:
            iorb_val = safe_float(item.get("value"))
        elif "ON RRP" in lbl:
            on_rrp_rate_val = safe_float(item.get("value"))

    fomc_structured = {
        "target_lower": fomc_lower,
        "target_upper": fomc_upper,
        "target_midpoint": fomc_mid,
        "range_text": fomc_hl.get("rangeText"),
        "latest_meeting_date": (legacy_fomc.get("releasedAt") or "")[:10] or None,
        "latest_meeting_period": legacy_fomc.get("period"),
        "next_meeting_period": legacy_fomc.get("pendingMeeting", {}).get("period"),
        "action": fomc_hl.get("action"),
        "change_bp": fomc_hl.get("changeBp"),
        "vote": fomc_hl.get("vote"),
        "policy_rates": legacy_fomc.get("breakdown", []),
        "sep_median": legacy_fomc.get("sep", {}).get("median", []),
        "sep_date": legacy_fomc.get("sep", {}).get("date"),
        "sep_by_date": legacy_fomc.get("sepByDate", {}),
        "statement_note": fomc_hl.get("note"),
        "links": legacy_fomc.get("links", []),
    }

    fed_policy_directives = {
        "source": "Fed",
        "status": fed_rss_status,
        "policy_tools": {
            "fed_funds_target": fomc_hl.get("rangeText"),
            "iorb_pct": iorb_val,
            "on_rrp_rate_pct": on_rrp_rate_val,
            "qt_treasury_cap_b_usd": None,
            "qt_mbs_cap_b_usd": None,
            "note": "联邦基金目标区间、IORB 与 ON RRP 利率取自最新 FOMC 实施说明（2026-12-09）；QT 月度减持上限未在最新官方公告结构化字段中核实前保持 null，不杜撰。",
        },
        "recent_releases": fed_releases,
    }

    # -----------------------------------------------------------------------
    # 2. Build Inflation Series (9 exact keys) + Breakdowns
    # -----------------------------------------------------------------------
    def build_bls_inflation_series(
        *,
        series_id: str,
        name: str,
        en_name: str,
        sa_code: str,
        nsa_code: str,
        tier: str,
        description: str,
        consensus_yoy: float | None = None,
    ) -> dict[str, Any]:
        sa_map = bls_to_ym_map(bls_raw.get(sa_code, {}))
        nsa_map = bls_to_ym_map(bls_raw.get(nsa_code, {}))
        rates = monthly_index_to_rates(sa_map, nsa_map, HISTORY_CUTOFF_5Y)
        h_yoy = rates["history_yoy"]
        h_mom = rates["history_mom"]
        h_3m = rates["history_3m_ann"]
        h_6m = rates["history_6m_ann"]
        latest_yoy = h_yoy[-1]["value"] if h_yoy else None
        latest_mom = h_mom[-1]["value"] if h_mom else None
        latest_3m = h_3m[-1]["value"] if h_3m else None
        latest_6m = h_6m[-1]["value"] if h_6m else None
        return build_series_v2(
            series_id=series_id,
            name=name,
            en_name=en_name,
            pillar="inflation",
            tier=tier,
            priority="primary",
            unit="%",
            delta_unit="pp",
            frequency="monthly",
            source="BLS",
            source_series=f"{nsa_code}/{sa_code}",
            direction_semantics="higher_is_hotter",
            description=description,
            thresholds=[
                {"value": 2.0, "label": "Fed 2.0% 目标", "tone": "target"},
                {"value": 3.0, "label": "3.0% 偏高警戒", "tone": "warning"},
            ],
            history=h_yoy,
            history_mom=h_mom,
            history_3m_ann=h_3m,
            yoy=latest_yoy,
            mom=latest_mom,
            ann_3m=latest_3m,
            ann_6m=latest_6m,
            consensus=consensus_yoy,
        )

    def bea_monthly_to_ym(code: str) -> dict[tuple[int, int], float]:
        out: dict[tuple[int, int], float] = {}
        for per, val in bea_raw.get(code, {}).items():
            m = re.match(r"^(\d{4})M(\d{2})$", per)
            if m:
                out[(int(m.group(1)), int(m.group(2)))] = val
        return out

    def fred_monthly_to_ym(fred_id: str) -> dict[tuple[int, int], float]:
        out: dict[tuple[int, int], float] = {}
        for d, v in fred_data.get(fred_id, []):
            out[(int(d[:4]), int(d[5:7]))] = v
        return out

    pce_ym = fred_monthly_to_ym("PCEPI") if fred_data.get("PCEPI") else bea_monthly_to_ym("DPCERG")
    pce_core_ym = fred_monthly_to_ym("PCEPILFE") if fred_data.get("PCEPILFE") else bea_monthly_to_ym("DPCCRG")
    pce_src = "FRED" if fred_data.get("PCEPI") else "BEA"
    pce_code = "PCEPI" if fred_data.get("PCEPI") else "DPCERG"
    pce_core_code = "PCEPILFE" if fred_data.get("PCEPILFE") else "DPCCRG"

    pce_rates = monthly_index_to_rates(pce_ym, None, HISTORY_CUTOFF_5Y)
    pce_core_rates = monthly_index_to_rates(pce_core_ym, None, HISTORY_CUTOFF_5Y)
    supercore_rates = monthly_index_to_rates(bea_monthly_to_ym("IA001260"), None, HISTORY_CUTOFF_5Y)

    # Preserve authoritative consensus only when period matches legacy JSON
    pce_leg_per = legacy_pce.get("period")
    pce_latest_ym = pce_rates["history_yoy"][-1]["date"][:7] if pce_rates["history_yoy"] else None
    pce_cons = legacy_pce.get("headline", {}).get("yoy", {}).get("expected") if pce_latest_ym == pce_leg_per else None
    pce_core_cons = legacy_pce.get("headline", {}).get("core", {}).get("yoyExpected") if pce_latest_ym == pce_leg_per else None

    med_cpi_h, med_cpi_src, med_cpi_code = pick_source(
        "MEDCPIM158SFRBCLE", med_cpi_pts, "Fed", "CLEVELAND_FED_MEDIAN_CPI"
    )
    trim_pce_h, trim_pce_src, trim_pce_code = pick_source(
        "PCETRIM12M159SFRBDAL", trim_pce_raw.get("yoy", []), "Fed", "DALLAS_FED_TRIMMED_PCE"
    )
    trim_pce_6m_val = trim_pce_raw["ann_6m"][-1][1] if trim_pce_raw.get("ann_6m") else None

    ppi_yoy_s = build_bls_inflation_series(
        series_id="PPI_YOY",
        name="最终需求 PPI 同比",
        en_name="Headline PPI Final Demand (YoY)",
        sa_code="WPSFD4",
        nsa_code="WPUFD4",
        tier="tier2",
        description="BLS最终需求生产者物价指数同比（NSA）及季调环比/3M折年动量。",
    )
    ppi_core_yoy_s = build_bls_inflation_series(
        series_id="PPI_CORE_YOY",
        name="核心 PPI 同比（剔除食品、能源与贸易）",
        en_name="Core PPI ex Food, Energy & Trade (YoY)",
        sa_code="WPSFD49116",
        nsa_code="WPUFD49116",
        tier="tier2",
        description="BLS主口径核心PPI（剔除食品、能源及贸易服务）同比及3M折年动量。",
    )
    cpi_yoy_s = build_bls_inflation_series(
        series_id="CPI_YOY",
        name="总体 CPI 同比",
        en_name="Headline CPI-U (YoY)",
        sa_code="CUSR0000SA0",
        nsa_code="CUUR0000SA0",
        tier="tier1",
        description="BLS城市消费者物价指数（CPI-U）官方同比（NSA）与季调环比/3M折年动量。",
    )
    cpi_core_yoy_s = build_bls_inflation_series(
        series_id="CPI_CORE_YOY",
        name="核心 CPI 同比",
        en_name="Core CPI-U ex Food & Energy (YoY)",
        sa_code="CUSR0000SA0L1E",
        nsa_code="CUUR0000SA0L1E",
        tier="tier1",
        description="BLS剔除食品与能源的核心CPI同比（NSA）与季调环比/3M折年动量。",
    )

    inflation_series = {
        "PPI_YOY": ppi_yoy_s,
        "PPI_CORE_YOY": ppi_core_yoy_s,
        "CPI_YOY": cpi_yoy_s,
        "CPI_CORE_YOY": cpi_core_yoy_s,
        "PCE_YOY": build_series_v2(
            series_id="PCE_YOY",
            name="总体 PCE 同比",
            en_name="Headline PCE Price Index (YoY)",
            pillar="inflation",
            tier="tier1",
            priority="primary",
            unit="%",
            delta_unit="pp",
            frequency="monthly",
            source=pce_src,
            source_series=pce_code,
            direction_semantics="higher_is_hotter",
            description="BEA个人消费支出价格指数同比（由NIPA月度官方指数计算）。",
            thresholds=[
                {"value": 2.0, "label": "Fed 2.0% 目标", "tone": "target"},
                {"value": 3.0, "label": "3.0% 偏高警戒", "tone": "warning"},
            ],
            history=pce_rates["history_yoy"],
            history_mom=pce_rates["history_mom"],
            history_3m_ann=pce_rates["history_3m_ann"],
            yoy=pce_rates["history_yoy"][-1]["value"] if pce_rates["history_yoy"] else None,
            mom=pce_rates["history_mom"][-1]["value"] if pce_rates["history_mom"] else None,
            ann_3m=pce_rates["history_3m_ann"][-1]["value"] if pce_rates["history_3m_ann"] else None,
            ann_6m=pce_rates["history_6m_ann"][-1]["value"] if pce_rates["history_6m_ann"] else None,
            consensus=pce_cons,
        ),
        "PCE_CORE_YOY": build_series_v2(
            series_id="PCE_CORE_YOY",
            name="核心 PCE 同比",
            en_name="Core PCE Price Index (YoY)",
            pillar="inflation",
            tier="tier1",
            priority="primary",
            unit="%",
            delta_unit="pp",
            frequency="monthly",
            source=pce_src,
            source_series=pce_core_code,
            direction_semantics="higher_is_hotter",
            description="美联储货币政策首要通胀锚：BEA核心PCE价格指数同比及3M/6M折年动量。",
            thresholds=[
                {"value": 2.0, "label": "Fed 2.0% 目标", "tone": "target"},
                {"value": 3.0, "label": "3.0% 偏高警戒", "tone": "warning"},
            ],
            history=pce_core_rates["history_yoy"],
            history_mom=pce_core_rates["history_mom"],
            history_3m_ann=pce_core_rates["history_3m_ann"],
            yoy=pce_core_rates["history_yoy"][-1]["value"] if pce_core_rates["history_yoy"] else None,
            mom=pce_core_rates["history_mom"][-1]["value"] if pce_core_rates["history_mom"] else None,
            ann_3m=pce_core_rates["history_3m_ann"][-1]["value"] if pce_core_rates["history_3m_ann"] else None,
            ann_6m=pce_core_rates["history_6m_ann"][-1]["value"] if pce_core_rates["history_6m_ann"] else None,
            consensus=pce_core_cons,
        ),
        "T5YIFR": t5yifr_series,
        "MEDIAN_CPI": build_series_v2(
            series_id="MEDIAN_CPI",
            name="克利夫兰联储中位数 CPI",
            en_name="Cleveland Fed Median CPI (YoY)",
            pillar="inflation",
            tier="tier2",
            priority="primary",
            unit="%",
            delta_unit="pp",
            frequency="monthly",
            source=med_cpi_src,
            source_series=med_cpi_code,
            direction_semantics="higher_is_hotter",
            description="克利夫兰联储编制的CPI权重中位数同比，剔除极端分项噪音反映基础通胀趋势。",
            thresholds=[{"value": 2.0, "label": "2.0% 参考线", "tone": "target"}],
            history=med_cpi_h,
            yoy=med_cpi_h[-1]["value"] if med_cpi_h else None,
        ),
        "TRIMMED_PCE": build_series_v2(
            series_id="TRIMMED_PCE",
            name="达拉斯联储截尾均值 PCE",
            en_name="Dallas Fed Trimmed Mean PCE (YoY)",
            pillar="inflation",
            tier="tier2",
            priority="primary",
            unit="%",
            delta_unit="pp",
            frequency="monthly",
            source=trim_pce_src,
            source_series=trim_pce_code,
            direction_semantics="higher_is_hotter",
            description="达拉斯联储编制的12个月截尾均值PCE通胀率，衡量核心趋势通胀。",
            thresholds=[{"value": 2.0, "label": "2.0% 目标", "tone": "target"}],
            history=trim_pce_h,
            yoy=trim_pce_h[-1]["value"] if trim_pce_h else None,
            ann_6m=trim_pce_6m_val,
        ),
    }

    # Build hierarchical cpi_breakdown from live BLS + legacy notes
    legacy_cpi_notes = {
        b.get("seriesId"): b.get("note", "") for b in legacy_cpi.get("breakdown", []) if b.get("seriesId")
    }

    def cpi_node(
        node_id: str,
        label: str,
        en_label: str,
        sa_code: str,
        nsa_code: str,
        children: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        rates = monthly_index_to_rates(
            bls_to_ym_map(bls_raw.get(sa_code, {})),
            bls_to_ym_map(bls_raw.get(nsa_code, {})),
            HISTORY_CUTOFF_3Y,
        )
        yoy_v = rnum(rates["history_yoy"][-1]["value"], 1) if rates["history_yoy"] else None
        mom_v = rnum(rates["history_mom"][-1]["value"], 1) if rates["history_mom"] else None
        ann3_v = rnum(rates["history_3m_ann"][-1]["value"], 1) if rates["history_3m_ann"] else None
        return {
            "id": node_id,
            "label": label,
            "en_label": en_label,
            "series_id": sa_code,
            "nsa_series_id": nsa_code,
            "weight_pct": None,
            "mom": mom_v,
            "yoy": yoy_v,
            "ann_3m": ann3_v,
            "note": legacy_cpi_notes.get(sa_code, ""),
            "children": children or [],
        }

    cpi_latest_date = cpi_yoy_s["latest"]["date"]
    cpi_breakdown = {
        "period": cpi_latest_date[:7] if cpi_latest_date else legacy_cpi.get("period"),
        "released_at": legacy_cpi.get("releasedAt"),
        "source": "BLS",
        "notes": legacy_cpi.get("notes", {}),
        "tree": cpi_node(
            "all_items",
            "总体 CPI (All Items)",
            "All Items",
            "CUSR0000SA0",
            "CUUR0000SA0",
            children=[
                cpi_node("food", "食品 (Food)", "Food", "CUSR0000SAF1", "CUUR0000SAF1"),
                cpi_node(
                    "energy",
                    "能源 (Energy)",
                    "Energy",
                    "CUSR0000SA0E",
                    "CUUR0000SA0E",
                    children=[
                        cpi_node("gasoline", "汽油 (Gasoline)", "Gasoline", "CUSR0000SETB01", "CUUR0000SETB01")
                    ],
                ),
                cpi_node(
                    "core",
                    "核心 CPI (Core)",
                    "All Items Less Food & Energy",
                    "CUSR0000SA0L1E",
                    "CUUR0000SA0L1E",
                    children=[
                        cpi_node(
                            "core_goods",
                            "核心商品 (Core Goods)",
                            "Commodities Less Food & Energy",
                            "CUSR0000SACL1E",
                            "CUUR0000SACL1E",
                            children=[
                                cpi_node(
                                    "used_cars",
                                    "二手车 (Used Cars)",
                                    "Used Cars & Trucks",
                                    "CUSR0000SETA02",
                                    "CUUR0000SETA02",
                                )
                            ],
                        ),
                        cpi_node(
                            "core_services",
                            "核心服务 (Services ex Energy)",
                            "Services Less Energy Services",
                            "CUSR0000SASLE",
                            "CUUR0000SASLE",
                            children=[
                                cpi_node("shelter", "住房 (Shelter)", "Shelter", "CUSR0000SAH1", "CUUR0000SAH1"),
                                cpi_node(
                                    "transport_services",
                                    "交通服务 (Transportation)",
                                    "Transportation Services",
                                    "CUSR0000SAS4",
                                    "CUUR0000SAS4",
                                ),
                                cpi_node(
                                    "medical_services",
                                    "医疗服务 (Medical Care)",
                                    "Medical Care Services",
                                    "CUSR0000SAM2",
                                    "CUUR0000SAM2",
                                ),
                            ],
                        ),
                    ],
                ),
            ],
        ),
    }

    leg_sc = legacy_pce.get("headline", {}).get("supercore", {})
    pce_breakdown = {
        "period": pce_latest_ym or legacy_pce.get("period"),
        "released_at": legacy_pce.get("releasedAt"),
        "source": "BEA",
        "supercore": {
            "label": "核心服务 Supercore（剔除住房与能源）",
            "series_id": "IA001260",
            "mom": rnum(supercore_rates["history_mom"][-1]["value"], 2) if supercore_rates["history_mom"] else leg_sc.get("mom"),
            "yoy": rnum(supercore_rates["history_yoy"][-1]["value"], 2) if supercore_rates["history_yoy"] else leg_sc.get("yoy"),
            "ann_3m": rnum(supercore_rates["history_3m_ann"][-1]["value"], 2) if supercore_rates["history_3m_ann"] else None,
            "note": leg_sc.get("note", ""),
        },
        "savings_rate": legacy_pce.get("headline", {}).get("savings"),
        "items": legacy_pce.get("breakdown", []),
        "notes": legacy_pce.get("notes", {}),
    }

    # PPI breakdown from live BLS components
    def ppi_item(label: str, sa_code: str, nsa_code: str, parent: str | None = None) -> dict[str, Any]:
        rates = monthly_index_to_rates(
            bls_to_ym_map(bls_raw.get(sa_code, {})),
            bls_to_ym_map(bls_raw.get(nsa_code, {})),
            HISTORY_CUTOFF_3Y,
        )
        return {
            "label": label,
            "parent": parent,
            "series_id": f"{nsa_code}/{sa_code}",
            "mom": rnum(rates["history_mom"][-1]["value"], 1) if rates["history_mom"] else None,
            "yoy": rnum(rates["history_yoy"][-1]["value"], 1) if rates["history_yoy"] else None,
            "ann_3m": rnum(rates["history_3m_ann"][-1]["value"], 1) if rates["history_3m_ann"] else None,
            "unit": "%",
        }

    ppi_ws_rates = monthly_index_to_rates(
        bls_to_ym_map(bls_raw.get("WPSFD49104", {})),
        bls_to_ym_map(bls_raw.get("WPUFD49104", {})),
        HISTORY_CUTOFF_3Y,
    )
    ppi_latest_ym = ppi_yoy_s["latest"]["date"][:7] if ppi_yoy_s["latest"]["date"] else legacy_ppi.get("period")
    ppi_breakdown = {
        "period": ppi_latest_ym,
        "released_at": "2026-12-15" if ppi_latest_ym == "2026-11" else legacy_ppi.get("releasedAt"),
        "source": "BLS",
        "core_bls": {
            "label": "BLS 主口径（剔除食品、能源与贸易服务）",
            "series": "WPSFD49116 / WPUFD49116",
            "mom": ppi_core_yoy_s["latest"]["mom"],
            "yoy": ppi_core_yoy_s["latest"]["yoy"],
            "ann_3m": ppi_core_yoy_s["latest"]["ann_3m"],
        },
        "core_wallstreet": {
            "label": "华尔街口径（剔除食品与能源）",
            "series": "WPSFD49104 / WPUFD49104",
            "mom": rnum(ppi_ws_rates["history_mom"][-1]["value"], 2) if ppi_ws_rates["history_mom"] else None,
            "yoy": rnum(ppi_ws_rates["history_yoy"][-1]["value"], 2) if ppi_ws_rates["history_yoy"] else None,
            "ann_3m": rnum(ppi_ws_rates["history_3m_ann"][-1]["value"], 2) if ppi_ws_rates["history_3m_ann"] else None,
        },
        "items": [
            ppi_item("最终需求商品", "WPSFD41", "WPUFD41"),
            ppi_item("食品", "WPSFD411", "WPUFD411", parent="最终需求商品"),
            ppi_item("能源", "WPSFD412", "WPUFD412", parent="最终需求商品"),
            ppi_item("核心商品（剔除食品/能源）", "WPSFD413", "WPUFD413", parent="最终需求商品"),
            ppi_item("最终需求服务", "WPSFD42", "WPUFD42"),
            ppi_item("运输与仓储", "WPSFD422", "WPUFD422", parent="最终需求服务"),
            ppi_item("最终需求建筑", "WPSFD43", "WPUFD43"),
        ],
        "notes": legacy_ppi.get("historyNote", ""),
    }

    # -----------------------------------------------------------------------
    # 3. Build Labor Series (7 exact keys) + Breakdowns
    # -----------------------------------------------------------------------
    # NFP monthly net change (Thousands) from CES0000000001
    nfp_lvl = bls_to_ym_map(bls_raw.get("CES0000000001", {}))
    nfp_chg_pts: list[tuple[str, float]] = []
    for yr, mo in sorted(nfp_lvl.keys()):
        prev_ym = (yr - 1, 12) if mo == 1 else (yr, mo - 1)
        if prev_ym in nfp_lvl:
            d = f"{yr:04d}-{mo:02d}-01"
            nfp_chg_pts.append((d, round(nfp_lvl[(yr, mo)] - nfp_lvl[prev_ym], 1)))
    nfp_hist = dedupe_sort_points(nfp_chg_pts, HISTORY_CUTOFF_5Y)

    # UNRATE from LNS14000000
    unrate_ym = bls_to_ym_map(bls_raw.get("LNS14000000", {}))
    unrate_hist = dedupe_sort_points(
        [(f"{yr:04d}-{mo:02d}-01", v) for (yr, mo), v in unrate_ym.items()], HISTORY_CUTOFF_5Y
    )

    # AHE YoY from CES0500000003
    ahe_rates = monthly_index_to_rates(bls_to_ym_map(bls_raw.get("CES0500000003", {})), None, HISTORY_CUTOFF_5Y)

    # JOLTS from FRED or BLS JTS000000000000000JOL
    jolts_bls_ym = bls_to_ym_map(bls_raw.get("JTS000000000000000JOL", {}))
    jolts_bls_pts = [(f"{yr:04d}-{mo:02d}-01", v) for (yr, mo), v in jolts_bls_ym.items()]
    jolts_h, jolts_src, jolts_code = pick_source("JTSJOL", jolts_bls_pts, "BLS", "JTS000000000000000JOL")

    # SAHMREALTIME: FRED primary, exact derivation from BLS UNRATE fallback
    sahm_fb = compute_sahm_rule(unrate_ym, HISTORY_CUTOFF_5Y)
    sahm_h, sahm_src, sahm_code = pick_source("SAHMREALTIME", sahm_fb, "BLS", "SAHM_FROM_LNS14000000")

    # ICSA: FRED primary
    icsa_h, icsa_src, icsa_code = pick_source("ICSA", [], "FRED", "ICSA")

    # ECI YoY (quarterly) from BLS CIU1010000000000I (NSA) & CIS1010000000000I (SA)
    q_month_map = {"Q01": "03", "Q02": "06", "Q03": "09", "Q04": "12"}
    eci_nsa = bls_raw.get("CIU1010000000000I", {})
    eci_sa = bls_raw.get("CIS1010000000000I", {})
    eci_yoy_pts: list[tuple[str, float]] = []
    eci_qoq_pts: list[tuple[str, float]] = []
    for (yr, q), val in sorted(eci_nsa.items()):
        if q not in q_month_map:
            continue
        prev = eci_nsa.get((yr - 1, q))
        if prev and prev > 0:
            eci_yoy_pts.append((f"{yr:04d}-{q_month_map[q]}-01", round((val / prev - 1.0) * 100.0, 2)))
    q_order = ["Q01", "Q02", "Q03", "Q04"]
    for (yr, q), val in sorted(eci_sa.items()):
        if q not in q_month_map:
            continue
        qi = q_order.index(q)
        p_key = (yr - 1, "Q04") if qi == 0 else (yr, q_order[qi - 1])
        prev = eci_sa.get(p_key)
        if prev and prev > 0:
            eci_qoq_pts.append((f"{yr:04d}-{q_month_map[q]}-01", round((val / prev - 1.0) * 100.0, 2)))
    eci_yoy_hist = dedupe_sort_points(eci_yoy_pts, HISTORY_CUTOFF_5Y)
    eci_qoq_hist = dedupe_sort_points(eci_qoq_pts, HISTORY_CUTOFF_5Y)

    nfp_leg_per = legacy_nfp.get("period")
    nfp_latest_ym = nfp_hist[-1]["date"][:7] if nfp_hist else None
    nfp_cons = legacy_nfp.get("headline", {}).get("expected") if nfp_latest_ym == nfp_leg_per else None

    labor_series = {
        "ICSA": build_series_v2(
            series_id="ICSA",
            name="周度初请失业金人数",
            en_name="Initial Jobless Claims",
            pillar="labor",
            tier="tier1",
            priority="primary",
            unit="K",
            delta_unit="K",
            frequency="weekly",
            source=icsa_src,
            source_series=icsa_code,
            direction_semantics="higher_is_stress",
            description="美国劳工部每周首次申领失业金人数（季调）" + ("" if icsa_h else "（需要配置 FRED_API_KEY）"),
            thresholds=[{"value": 260.0, "label": "260K 裁员升温警戒", "tone": "warning"}],
            history=[{"date": p["date"], "value": round(p["value"] / 1000.0, 1)} for p in icsa_h]
            if (icsa_h and icsa_h[-1]["value"] > 10_000)
            else icsa_h,
            digits=1,
        ),
        "JTSJOL": build_series_v2(
            series_id="JTSJOL",
            name="JOLTS 职位空缺",
            en_name="JOLTS Job Openings",
            pillar="labor",
            tier="tier2",
            priority="primary",
            unit="K",
            delta_unit="K",
            frequency="monthly",
            source=jolts_src,
            source_series=jolts_code,
            direction_semantics="higher_is_stronger",
            description="BLS非农部门季调职位空缺总数（千人），衡量劳动力需求紧俏度。",
            thresholds=[],
            history=jolts_h,
            digits=0,
        ),
        "NFP_PAYROLLS": build_series_v2(
            series_id="NFP_PAYROLLS",
            name="新增非农就业 (NFP)",
            en_name="Nonfarm Payrolls Monthly Change",
            pillar="labor",
            tier="tier1",
            priority="primary",
            unit="K",
            delta_unit="K",
            frequency="monthly",
            source="BLS",
            source_series="CES0000000001",
            direction_semantics="higher_is_stronger",
            description="BLS季调非农就业人数月度净变动（千人）。",
            thresholds=[
                {"value": 100.0, "label": "100K 就业平衡线", "tone": "neutral"},
                {"value": 0.0, "label": "0K 就业收缩线", "tone": "danger"},
            ],
            history=nfp_hist,
            consensus=nfp_cons,
            digits=0,
        ),
        "UNRATE": build_series_v2(
            series_id="UNRATE",
            name="失业率 (U-3)",
            en_name="Unemployment Rate (U-3)",
            pillar="labor",
            tier="tier1",
            priority="primary",
            unit="%",
            delta_unit="pp",
            frequency="monthly",
            source="BLS",
            source_series="LNS14000000",
            direction_semantics="higher_is_stress",
            description="BLS官方季调U-3失业率。",
            thresholds=[{"value": 4.5, "label": "4.5% 就业降温警戒", "tone": "warning"}],
            history=unrate_hist,
            digits=1,
        ),
        "AHE_YOY": build_series_v2(
            series_id="AHE_YOY",
            name="平均时薪同比 (AHE YoY)",
            en_name="Average Hourly Earnings (YoY)",
            pillar="labor",
            tier="tier1",
            priority="primary",
            unit="%",
            delta_unit="pp",
            frequency="monthly",
            source="BLS",
            source_series="CES0500000003",
            direction_semantics="higher_is_hotter",
            description="私营非农员工平均时薪同比及月度环比/3M折年增速，追踪薪资通胀压力。",
            thresholds=[{"value": 3.5, "label": "3.5% 薪资兼容区", "tone": "target"}],
            history=ahe_rates["history_yoy"],
            history_mom=ahe_rates["history_mom"],
            history_3m_ann=ahe_rates["history_3m_ann"],
            yoy=ahe_rates["history_yoy"][-1]["value"] if ahe_rates["history_yoy"] else None,
            mom=ahe_rates["history_mom"][-1]["value"] if ahe_rates["history_mom"] else None,
            ann_3m=ahe_rates["history_3m_ann"][-1]["value"] if ahe_rates["history_3m_ann"] else None,
            ann_6m=ahe_rates["history_6m_ann"][-1]["value"] if ahe_rates["history_6m_ann"] else None,
        ),
        "SAHMREALTIME": build_series_v2(
            series_id="SAHMREALTIME",
            name="萨姆规则衰退指标",
            en_name="Sahm Rule Recession Indicator",
            pillar="labor",
            tier="tier1",
            priority="primary",
            unit="pp",
            delta_unit="pp",
            frequency="monthly",
            source=sahm_src,
            source_series=sahm_code,
            direction_semantics="higher_is_stress",
            description="失业率3个月均值较过去12个月最低点的升幅（>=0.50pp触发历史衰退经验阈值）。",
            thresholds=[{"value": 0.5, "label": "0.50pp 萨姆触发阈值", "tone": "danger"}],
            history=sahm_h,
            digits=2,
        ),
        "ECI_YOY": build_series_v2(
            series_id="ECI_YOY",
            name="就业成本指数同比 (ECI YoY)",
            en_name="Employment Cost Index (YoY)",
            pillar="labor",
            tier="tier2",
            priority="secondary",
            unit="%",
            delta_unit="pp",
            frequency="quarterly",
            source="BLS",
            source_series="CIU1010000000000I",
            direction_semantics="higher_is_hotter",
            description="BLS季度民用部门总报酬就业成本指数同比（次级/滞后验证指标）。",
            thresholds=[{"value": 3.5, "label": "3.5% 薪资压力参考", "tone": "warning"}],
            history=eci_yoy_hist,
            history_mom=eci_qoq_hist,
            yoy=eci_yoy_hist[-1]["value"] if eci_yoy_hist else None,
            mom=eci_qoq_hist[-1]["value"] if eci_qoq_hist else None,
            digits=2,
        ),
    }

    nfp_breakdown = {
        "period": nfp_latest_ym or legacy_nfp.get("period"),
        "released_at": legacy_nfp.get("releasedAt"),
        "source": legacy_nfp.get("source", "BLS"),
        "headline_payrolls_k": labor_series["NFP_PAYROLLS"]["latest"]["value"],
        "revision": legacy_nfp.get("headline", {}).get("revision"),
        "identity": legacy_nfp.get("identity"),
        "metrics": legacy_nfp.get("headline", {}).get("metrics", []),
        "items": legacy_nfp.get("breakdown", []),
    }

    eci_detail = {
        "priority": "secondary",
        "period": legacy_eci.get("period"),
        "released_at": legacy_eci.get("releasedAt"),
        "source": legacy_eci.get("source", "BLS"),
        "measures": legacy_eci.get("measures", []),
        "breakdown": legacy_eci.get("breakdown", []),
        "real_wage": legacy_eci.get("realWage"),
        "caliber_warning": legacy_eci.get("caliberWarning"),
    }

    # -----------------------------------------------------------------------
    # 4. Build Growth Series (4 exact keys) + GDP Components
    # -----------------------------------------------------------------------
    gdp_q_pts: list[tuple[str, float]] = []
    q_to_m = {"Q1": "03", "Q2": "06", "Q3": "09", "Q4": "12"}
    for per, val in bea_raw.get("A191RL", {}).items():
        m = re.match(r"^(\d{4})(Q[1-4])$", per)
        if m:
            gdp_q_pts.append((f"{m.group(1)}-{q_to_m[m.group(2)]}-01", val))
    gdp_hist, gdp_src, gdp_code = pick_source("A191RL1Q225SBEA", gdp_q_pts, "BEA", "A191RL")

    gdpnow_h, gdpnow_src, gdpnow_code = pick_source("GDPNOW", [], "FRED", "GDPNOW")
    indpro_h, indpro_src, indpro_code = pick_source("INDPRO", [], "FRED", "INDPRO")
    permit_h, permit_src, permit_code = pick_source("PERMIT", [], "FRED", "PERMIT")

    growth_series = {
        "GDPNOW": build_series_v2(
            series_id="GDPNOW",
            name="亚特兰大联储 GDPNow 实时跟踪",
            en_name="Atlanta Fed GDPNow Real-Time Estimate",
            pillar="growth",
            tier="tier1",
            priority="primary",
            unit="%",
            delta_unit="pp",
            frequency="weekly",
            source=gdpnow_src,
            source_series=gdpnow_code,
            direction_semantics="higher_is_stronger",
            description="亚特兰大联储当季实际GDP折年增速实时模型跟踪" + ("" if gdpnow_h else "（需要配置 FRED_API_KEY）"),
            thresholds=[{"value": 2.0, "label": "2.0% 潜在增速参考", "tone": "neutral"}],
            history=gdpnow_h,
        ),
        "GDP_REAL_QOQ_SAAR": build_series_v2(
            series_id="GDP_REAL_QOQ_SAAR",
            name="实际 GDP 季调环比折年率 (SAAR)",
            en_name="Real GDP QoQ SAAR",
            pillar="growth",
            tier="tier2",
            priority="secondary",
            unit="%",
            delta_unit="pp",
            frequency="quarterly",
            source=gdp_src,
            source_series=gdp_code,
            direction_semantics="higher_is_stronger",
            description="BEA季度实际GDP季调环比折年率（滞后确认指标，次级优先级）。",
            thresholds=[
                {"value": 2.0, "label": "2.0% 趋势增速", "tone": "neutral"},
                {"value": 0.0, "label": "0.0% 收缩线", "tone": "danger"},
            ],
            history=gdp_hist,
            digits=1,
        ),
        "INDPRO": build_series_v2(
            series_id="INDPRO",
            name="美国工业产出指数",
            en_name="Industrial Production Index",
            pillar="growth",
            tier="tier2",
            priority="primary",
            unit="index",
            delta_unit="pts",
            frequency="monthly",
            source=indpro_src,
            source_series=indpro_code,
            direction_semantics="higher_is_stronger",
            description="美联储G.17工业产出总指数（制造业/采矿/公用事业）" + ("" if indpro_h else "（需要配置 FRED_API_KEY）"),
            thresholds=[],
            history=indpro_h,
        ),
        "PERMIT": build_series_v2(
            series_id="PERMIT",
            name="新屋营建许可 (SAAR)",
            en_name="New Privately-Owned Housing Units Authorized (Permits)",
            pillar="growth",
            tier="tier2",
            priority="primary",
            unit="K",
            delta_unit="K",
            frequency="monthly",
            source=permit_src,
            source_series=permit_code,
            direction_semantics="higher_is_stronger",
            description="美国人口普查局月度新屋营建许可（季调折年，千套），利率敏感型领先指标" + ("" if permit_h else "（需要配置 FRED_API_KEY）"),
            thresholds=[],
            history=permit_h,
            digits=0,
        ),
    }

    gdp_components = {
        "priority": "secondary",
        "period": legacy_gdp.get("period"),
        "released_at": legacy_gdp.get("releasedAt"),
        "source": legacy_gdp.get("source", "BEA"),
        "headline_saar": growth_series["GDP_REAL_QOQ_SAAR"]["latest"]["value"],
        "advance": legacy_gdp.get("headline", {}).get("advance"),
        "previous_quarter": legacy_gdp.get("headline", {}).get("previousQuarter"),
        "extras": legacy_gdp.get("headline", {}).get("extras", []),
        "contributions": legacy_gdp.get("breakdown", []),
        "identity": legacy_gdp.get("identity"),
        "next_release": legacy_gdp.get("nextRelease"),
    }

    # -----------------------------------------------------------------------
    # 5. Upgrade Schedule & Build Overview + Manifest
    # -----------------------------------------------------------------------
    upgraded_schedule = upgrade_schedule(legacy_schedule, ppi_latest_ym)

    # All unique series across 4 pillars
    all_unique_series: dict[str, dict[str, Any]] = {}
    for mp in (markets_series, inflation_series, labor_series, growth_series):
        all_unique_series.update(mp)

    all_dates = [
        s["latest"]["date"]
        for s in all_unique_series.values()
        if s["latest"].get("date")
    ]
    as_of_date = max(all_dates) if all_dates else TODAY_UTC.isoformat()

    # Objective Regime Quadrant & 6-month Trajectory
    def clamp(x: float, lo: float = -100.0, hi: float = 100.0) -> float:
        return round(max(lo, min(hi, x)), 1)

    def calc_regime_at(ym_cutoff: str | None = None) -> tuple[float | None, float | None, list[str]]:
        def latest_val_before(s: dict[str, Any]) -> float | None:
            hist = s.get("history", [])
            if not hist:
                return None
            if ym_cutoff is None:
                return hist[-1]["value"]
            target = f"{ym_cutoff}-31"
            val = None
            for pt in hist:
                if pt["date"] <= target:
                    val = pt["value"]
                else:
                    break
            return val

        # Inflation score: deviation from 2.0% Fed target across core inflation gauges
        inf_inputs: list[tuple[str, float]] = []
        for sid, label in [
            ("PCE_CORE_YOY", "Core PCE YoY"),
            ("CPI_CORE_YOY", "Core CPI YoY"),
            ("TRIMMED_PCE", "Trimmed PCE"),
            ("MEDIAN_CPI", "Median CPI"),
        ]:
            v = latest_val_before(inflation_series[sid])
            if v is not None:
                inf_inputs.append((f"{label}={v:.2f}%", (v - 2.0) / 2.0 * 100.0))

        # Growth score: objective composite of Real GDP SAAR, NFP 3M avg, UNRATE, Sahm Rule
        gr_inputs: list[tuple[str, float]] = []
        gdp_v = latest_val_before(growth_series["GDP_REAL_QOQ_SAAR"])
        if gdp_v is not None:
            gr_inputs.append((f"Real GDP SAAR={gdp_v:.1f}%", (gdp_v - 2.0) / 2.5 * 100.0))
        # 3M avg NFP
        nfp_h = labor_series["NFP_PAYROLLS"]["history"]
        if ym_cutoff:
            nfp_slice = [p["value"] for p in nfp_h if p["date"] <= f"{ym_cutoff}-31"][-3:]
        else:
            nfp_slice = [p["value"] for p in nfp_h][-3:]
        if nfp_slice:
            nfp_3m = statistics.mean(nfp_slice)
            gr_inputs.append((f"NFP 3M均值={nfp_3m:.0f}K", (nfp_3m - 100.0) / 150.0 * 100.0))
        u_v = latest_val_before(labor_series["UNRATE"])
        if u_v is not None:
            gr_inputs.append((f"UNRATE={u_v:.1f}%", (4.5 - u_v) / 1.5 * 100.0))
        sahm_v = latest_val_before(labor_series["SAHMREALTIME"])
        if sahm_v is not None:
            gr_inputs.append((f"Sahm={sahm_v:.2f}pp", (0.25 - sahm_v) / 0.5 * 100.0))

        inf_score = clamp(statistics.mean([x[1] for x in inf_inputs])) if inf_inputs else None
        gr_score = clamp(statistics.mean([x[1] for x in gr_inputs])) if gr_inputs else None
        notes = [x[0] for x in gr_inputs] + [x[0] for x in inf_inputs]
        return gr_score, inf_score, notes

    gr_score, inf_score, basis_items = calc_regime_at(None)
    if gr_score is None or inf_score is None:
        quadrant = "insufficient_data"
        quadrant_label = "数据不足"
    elif gr_score >= 0 and inf_score < 20:
        quadrant = "goldilocks"
        quadrant_label = "金发姑娘（增长稳健 / 通胀温和）"
    elif gr_score >= 0 and inf_score >= 20:
        quadrant = "reflation"
        quadrant_label = "再通胀 / 偏热（增长扩张 / 通胀高于目标）"
    elif gr_score < 0 and inf_score >= 20:
        quadrant = "stagflation"
        quadrant_label = "滞胀风险（增长承压 / 通胀粘性）"
    else:
        quadrant = "contraction"
        quadrant_label = "增长收缩（增长放缓 / 通胀回落）"

    # Build 6-month trajectory
    traj: list[dict[str, Any]] = []
    ref_ym_base = datetime.date.fromisoformat(as_of_date).replace(day=1)
    for back in range(5, -1, -1):
        tot_m = ref_ym_base.year * 12 + (ref_ym_base.month - 1) - back
        ym = f"{tot_m // 12:04d}-{tot_m % 12 + 1:02d}"
        gs, ins, _ = calc_regime_at(ym)
        if gs is not None and ins is not None:
            traj.append({"period": ym, "growth_score": gs, "inflation_score": ins})

    basis_note = (
        f"客观规则：增长分={gr_score}（以实际GDP 2.0%、NFP 3M均值 100K、失业率 4.5%、萨姆 0.25pp 为中性零轴），"
        f"通胀分={inf_score}（以核心PCE/核心CPI/截尾PCE/中位数CPI偏离2.0%目标计算，>=20对应核心通胀>2.4%）。"
        f"最新实测输入：{'；'.join(basis_items)}。"
    )

    # Thermometers (4 fixed IDs, with TGA daily + 4w change in usd_liquidity)
    def sec_metric(label: str, s: dict[str, Any]) -> dict[str, Any]:
        return {
            "label": label,
            "value": s["latest"]["value"],
            "unit": s["unit"],
            "date": s["latest"]["date"],
        }

    dgs2_val = markets_series["DGS2"]["latest"]["value"]
    rates_tone = "na" if dgs2_val is None else ("tightening" if dgs2_val >= 4.25 else ("neutral" if dgs2_val >= 3.0 else "easing"))

    nl_delta = markets_series["NET_LIQUIDITY"]["latest"]["delta"]
    tga_4w = tga_daily_obj["delta_4w_b_usd"]
    if tga_4w is not None:
        liq_tone = "tightening" if tga_4w > 50 else ("easing" if tga_4w < -50 else "neutral")
    elif nl_delta is not None:
        liq_tone = "easing" if nl_delta > 0.05 else ("tightening" if nl_delta < -0.05 else "neutral")
    else:
        liq_tone = "na"

    vix_val = markets_series["VIXCLS"]["latest"]["value"]
    vol_tone = "na" if vix_val is None else ("stress" if vix_val >= 25 else ("tightening" if vix_val >= 18 else "easing"))

    gi_tone = (
        "na"
        if inf_score is None
        else ("stress" if inf_score >= 50 else ("tightening" if inf_score >= 20 else "neutral"))
    )

    thermometers = [
        {
            "id": "rates_policy",
            "title": "利率与政策预期",
            "subtitle": "2Y / 10Y / TIPS 实际利率与 FOMC 目标区间",
            "status_tone": rates_tone,
            "primary_metric": {
                "label": "2年期美债收益率",
                "value": markets_series["DGS2"]["latest"]["value"],
                "unit": "%",
                "date": markets_series["DGS2"]["latest"]["date"],
                "delta": markets_series["DGS2"]["latest"]["delta"],
                "delta_unit": "bps",
                "percentile": markets_series["DGS2"]["latest"]["percentile_5y"],
            },
            "secondary_metrics": [
                sec_metric("10Y 名义收益率", markets_series["DGS10"]),
                sec_metric("10Y TIPS 实际利率", markets_series["DFII10"]),
                sec_metric("10Y-2Y 利差", markets_series["T10Y2Y"]),
                {
                    "label": "FOMC 目标中点",
                    "value": fomc_mid,
                    "unit": "%",
                    "date": fomc_structured["latest_meeting_date"],
                },
            ],
        },
        {
            "id": "usd_liquidity",
            "title": "美元流动性与财政管道",
            "subtitle": "美联储净流动性、财政部每日 TGA 与 ON RRP",
            "status_tone": liq_tone,
            "primary_metric": {
                "label": "美联储净流动性",
                "value": markets_series["NET_LIQUIDITY"]["latest"]["value"],
                "unit": "T USD",
                "date": markets_series["NET_LIQUIDITY"]["latest"]["date"],
                "delta": markets_series["NET_LIQUIDITY"]["latest"]["delta"],
                "delta_unit": "T USD",
                "percentile": markets_series["NET_LIQUIDITY"]["latest"]["percentile_5y"],
            },
            "secondary_metrics": [
                {
                    "label": "TGA 每日余额",
                    "value": tga_daily_obj["balance_b_usd"],
                    "unit": "B USD",
                    "date": tga_daily_obj["latest_date"],
                },
                {
                    "label": "TGA 4周变动",
                    "value": tga_daily_obj["delta_4w_b_usd"],
                    "unit": "B USD",
                    "date": tga_daily_obj["latest_date"],
                },
                sec_metric("ON RRP 规模", markets_series["RRPONTSYD"]),
                sec_metric("美联储总资产", markets_series["WALCL"]),
            ],
        },
        {
            "id": "vol_credit",
            "title": "波动率与信用利差",
            "subtitle": "VIX、金融条件 NFCI、高收益债利差与美元",
            "status_tone": vol_tone,
            "primary_metric": {
                "label": "CBOE VIX 指数",
                "value": markets_series["VIXCLS"]["latest"]["value"],
                "unit": "pts",
                "date": markets_series["VIXCLS"]["latest"]["date"],
                "delta": markets_series["VIXCLS"]["latest"]["delta"],
                "delta_unit": "pts",
                "percentile": markets_series["VIXCLS"]["latest"]["percentile_5y"],
            },
            "secondary_metrics": [
                sec_metric("芝加哥联储 NFCI", markets_series["NFCI"]),
                sec_metric("高收益债利差 HY OAS", markets_series["BAMLH0A0HYM2"]),
                sec_metric("广义美元指数", markets_series["DTWEXBGS"]),
            ],
        },
        {
            "id": "growth_inflation",
            "title": "增长与通胀动量",
            "subtitle": "核心 PCE / CPI、失业率与实际 GDP 增速",
            "status_tone": gi_tone,
            "primary_metric": {
                "label": "核心 PCE 同比",
                "value": inflation_series["PCE_CORE_YOY"]["latest"]["value"],
                "unit": "%",
                "date": inflation_series["PCE_CORE_YOY"]["latest"]["date"],
                "delta": inflation_series["PCE_CORE_YOY"]["latest"]["delta"],
                "delta_unit": "pp",
                "percentile": inflation_series["PCE_CORE_YOY"]["latest"]["percentile_5y"],
            },
            "secondary_metrics": [
                sec_metric("核心 CPI 同比", inflation_series["CPI_CORE_YOY"]),
                sec_metric("失业率 U-3", labor_series["UNRATE"]),
                sec_metric("萨姆规则指标", labor_series["SAHMREALTIME"]),
                sec_metric("实际 GDP SAAR", growth_series["GDP_REAL_QOQ_SAAR"]),
            ],
        },
    ]

    def chain_metric(sid: str, label: str) -> dict[str, Any]:
        s = all_unique_series[sid]
        return {
            "series_id": sid,
            "label": label,
            "value": s["latest"]["value"],
            "unit": s["unit"],
            "date": s["latest"]["date"],
            "delta": s["latest"]["delta"],
            "delta_unit": s["latest"]["delta_unit"],
        }

    transmission_chain = [
        {
            "stage": 1,
            "id": "leading_market",
            "title": "领先信号与市场定价",
            "subtitle": "曲线斜率、金融条件与远期通胀预期",
            "metrics": [
                chain_metric("T10Y2Y", "10Y-2Y 利差"),
                chain_metric("NFCI", "金融条件 NFCI"),
                chain_metric("T5YIFR", "5Y5Y 通胀预期"),
                chain_metric("VIXCLS", "VIX 波动率"),
            ],
        },
        {
            "stage": 2,
            "id": "real_activity",
            "title": "实体经济与通胀读数",
            "subtitle": "就业市场松紧与核心通胀粘性",
            "metrics": [
                chain_metric("NFP_PAYROLLS", "新增非农 NFP"),
                chain_metric("UNRATE", "失业率 U-3"),
                chain_metric("CPI_CORE_YOY", "核心 CPI 同比"),
                chain_metric("PCE_CORE_YOY", "核心 PCE 同比"),
            ],
        },
        {
            "stage": 3,
            "id": "fed_policy",
            "title": "美联储政策与流动性管道",
            "subtitle": "短端利率、实际利率与资产负债表净流动性",
            "metrics": [
                chain_metric("DGS2", "2Y 美债收益率"),
                chain_metric("DFII10", "10Y 实际利率"),
                chain_metric("NET_LIQUIDITY", "美联储净流动性"),
                chain_metric("RRPONTSYD", "隔夜逆回购 ON RRP"),
            ],
        },
        {
            "stage": 4,
            "id": "risk_assets",
            "title": "风险资产与信用定价",
            "subtitle": "长端折现率、信用利差、美元与美股",
            "metrics": [
                chain_metric("DGS10", "10Y 美债收益率"),
                chain_metric("BAMLH0A0HYM2", "高收益债 OAS"),
                chain_metric("DTWEXBGS", "广义美元指数"),
                chain_metric("SP500", "标普 500"),
            ],
        },
    ]

    upcoming_tier1 = [
        ev
        for ev in upgraded_schedule["events"]
        if ev["tier"] == "tier1" and ev["status"] == "scheduled" and ev["release_utc"]
    ]
    upcoming_tier1.sort(key=lambda e: e["release_utc"])
    next_tier1_events = upcoming_tier1[:6]

    # Write all 7 v2 JSON datasets
    overview_doc = {
        "as_of_date": as_of_date,
        "generated_at": GENERATED_AT,
        "regime": {
            "growth_score": gr_score,
            "inflation_score": inf_score,
            "quadrant": quadrant,
            "quadrant_label": quadrant_label,
            "basis_note": basis_note,
            "trajectory": traj,
        },
        "thermometers": thermometers,
        "transmission_chain": transmission_chain,
        "next_tier1_events": next_tier1_events,
    }

    markets_doc = {
        "meta": {
            "schema_version": "2.0",
            "generated_at": GENERATED_AT,
            "as_of_date": as_of_date,
            "sources": ["FRED" if has_fred else "Treasury/NYFed/Fed/CBOE", "Existing"],
            "boundary": BOUNDARY_NOTE,
        },
        "fomc": fomc_structured,
        "net_liquidity_formula": NET_LIQ_FORMULA,
        "treasury_plumbing": treasury_plumbing,
        "fed_policy_directives": fed_policy_directives,
        "series": markets_series,
    }

    inflation_doc = {
        "meta": {
            "schema_version": "2.0",
            "generated_at": GENERATED_AT,
            "as_of_date": as_of_date,
            "sources": ["BLS", "BEA", "Treasury", "Fed", "Existing"],
            "boundary": BOUNDARY_NOTE,
        },
        "cpi_breakdown": cpi_breakdown,
        "pce_breakdown": pce_breakdown,
        "ppi_breakdown": ppi_breakdown,
        "series": inflation_series,
    }

    labor_doc = {
        "meta": {
            "schema_version": "2.0",
            "generated_at": GENERATED_AT,
            "as_of_date": as_of_date,
            "sources": ["BLS", "FRED" if has_fred else "Existing"],
            "boundary": BOUNDARY_NOTE,
        },
        "nfp_breakdown": nfp_breakdown,
        "eci_detail": eci_detail,
        "series": labor_series,
    }

    growth_doc = {
        "meta": {
            "schema_version": "2.0",
            "generated_at": GENERATED_AT,
            "as_of_date": as_of_date,
            "sources": ["BEA", "FRED" if has_fred else "Existing"],
            "boundary": BOUNDARY_NOTE,
        },
        "gdp_components": gdp_components,
        "series": growth_series,
    }

    ok_n = sum(1 for s in all_unique_series.values() if s["status"] == "ok")
    part_n = sum(1 for s in all_unique_series.values() if s["status"] == "partial")
    unav_n = sum(1 for s in all_unique_series.values() if s["status"] == "unavailable")

    manifest_doc = {
        "schema_version": "2.0",
        "generated_at": GENERATED_AT,
        "as_of_date": as_of_date,
        "sources": source_status,
        "files": {
            "v2": [
                "manifest.json",
                "overview.json",
                "markets-liquidity.json",
                "inflation.json",
                "labor.json",
                "growth.json",
                "schedule.json",
            ],
            "legacy": [
                "cpi.json",
                "ppi.json",
                "nfp.json",
                "eci.json",
                "gdp.json",
                "pce.json",
                "fomc.json",
                "schedule.json",
            ],
        },
        "coverage_summary": {
            "total_series": len(all_unique_series),
            "ok": ok_n,
            "partial": part_n,
            "unavailable": unav_n,
            "fred_api_key_configured": has_fred,
        },
    }

    write_json_file("markets-liquidity.json", markets_doc)
    write_json_file("inflation.json", inflation_doc)
    write_json_file("labor.json", labor_doc)
    write_json_file("growth.json", growth_doc)
    write_json_file("schedule.json", upgraded_schedule)
    write_json_file("overview.json", overview_doc)
    write_json_file("manifest.json", manifest_doc)

    # Print clear summary for CLI / CI logs
    print(f"Generated v2 datasets as of {as_of_date} (FRED_API_KEY={has_fred}).")
    print(f"Coverage: total={len(all_unique_series)}, ok={ok_n}, partial={part_n}, unavailable={unav_n}")
    for sid in sorted(all_unique_series.keys()):
        s = all_unique_series[sid]
        lat = s["latest"]
        print(
            f"  {sid:18s} | {s['status']:11s} | {s['source']:8s} | "
            f"date={str(lat['date']):10s} | val={lat['value']} {s['unit']} | n={len(s['history'])}"
        )
    print(
        f"Treasury plumbing: status={treasury_plumbing['status']}, "
        f"TGA={tga_daily_obj['balance_b_usd']}B ({tga_daily_obj['latest_date']}, "
        f"1w={tga_daily_obj['delta_1w_b_usd']}B, 4w={tga_daily_obj['delta_4w_b_usd']}B, n={len(tga_daily_hist_b)}), "
        f"issuance_months={len(issuance_mix)}, key_auctions={len(recent_auctions)}"
    )
    print(
        f"Fed directives: status={fed_policy_directives['status']}, "
        f"releases={len(fed_releases)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
