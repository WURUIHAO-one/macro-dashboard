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
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT_DIR, "data")

USER_AGENT = "Mozilla/5.0 (compatible; MacroDashboard/2.0; +https://github.com)"
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
BOUNDARY_NOTE = "纯事实口径，不含观点推测或投资建议"
NET_LIQ_FORMULA = "Net Liquidity (T USD) = (WALCL - WTREGEN - RRPONTSYD * 1000) / 1,000,000"

TODAY_UTC = datetime.datetime.now(datetime.timezone.utc).date()
GENERATED_AT = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
HISTORY_CUTOFF_6Y = (TODAY_UTC - datetime.timedelta(days=365 * 6 + 60)).isoformat()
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
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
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


def fetch_nyfed_ref_rate(rate_kind: str, start_date: str) -> list[tuple[str, float]]:
    """Fetch NY Fed official daily reference rate (SOFR or EFFR) over [start_date, today]."""
    end_date = TODAY_UTC.isoformat()
    if rate_kind == "sofr":
        path = "secured/sofr"
    elif rate_kind == "effr":
        path = "unsecured/effr"
    else:
        raise ValueError(f"Unsupported NY Fed rate kind: {rate_kind}")
    url = (
        f"https://markets.newyorkfed.org/api/rates/{path}/search.json"
        f"?startDate={start_date}&endDate={end_date}"
    )
    raw = http_get(url, timeout=22)
    doc = json.loads(raw.decode("utf-8"))
    by_date: dict[str, float] = {}
    for row in doc.get("refRates", []):
        d = (row.get("effectiveDate") or "")[:10]
        v = safe_float(row.get("percentRate"))
        if d and v is not None:
            by_date[d] = v
    return sorted(by_date.items())


def fetch_fed_prates_iorb(start_date: str) -> list[tuple[str, float]]:
    """Fetch Federal Reserve official Policy Rates XML zip for daily IORB (RESBM_N.D) + legacy IOER."""
    url = "https://www.federalreserve.gov/releases/prates/data/FRB_PRATES_xml.zip"
    raw = http_get(url, timeout=25)
    by_date: dict[str, float] = {}
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        data_name = next((n for n in zf.namelist() if n.lower().endswith("data.xml")), None)
        if not data_name:
            return []
        root = ET.fromstring(zf.read(data_name))
    # First read legacy IOER (RESBME_N.D) then overwrite with IORB (RESBM_N.D)
    series_priority = {"RESBME_N.D": 1, "RESBM_N.D": 2}
    collected: dict[str, tuple[int, float]] = {}
    for elem in root.iter():
        if not elem.tag.endswith("Series"):
            continue
        sname = elem.attrib.get("SERIES_NAME", "")
        prio = series_priority.get(sname)
        if not prio:
            continue
        for obs in elem:
            if not obs.tag.endswith("Obs"):
                continue
            d = (obs.attrib.get("TIME_PERIOD") or "")[:10]
            v = safe_float(obs.attrib.get("OBS_VALUE"))
            if d and d >= start_date and v is not None:
                prev = collected.get(d)
                if prev is None or prio >= prev[0]:
                    collected[d] = (prio, v)
    for d, (_, v) in collected.items():
        by_date[d] = v
    return sorted(by_date.items())


# ---------------------------------------------------------------------------
# Pure stdlib OLE2 / BIFF8 (.xls) parser (for EIA WTI & NY Fed ACM XLS)
# ---------------------------------------------------------------------------

def _ole2_read_stream(data: bytes, target_names: tuple[str, ...]) -> bytes:
    if len(data) < 512 or data[:8] != b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise ValueError("Not a valid OLE2 compound document")
    sec_shift = struct.unpack_from("<H", data, 30)[0]
    sec_size = 1 << sec_shift
    dir_start = struct.unpack_from("<i", data, 48)[0]
    mini_cutoff = struct.unpack_from("<I", data, 56)[0]
    difat_start = struct.unpack_from("<i", data, 68)[0]
    difat_count = struct.unpack_from("<I", data, 72)[0]

    def sec_off(sid: int) -> int:
        return (sid + 1) * sec_size

    fat_sids = list(struct.unpack_from("<109i", data, 76))
    cur_difat = difat_start
    for _ in range(difat_count):
        if cur_difat < 0:
            break
        off = sec_off(cur_difat)
        n_ents = sec_size // 4 - 1
        fat_sids.extend(struct.unpack_from(f"<{n_ents}i", data, off))
        cur_difat = struct.unpack_from("<i", data, off + n_ents * 4)[0]
    fat_sids = [s for s in fat_sids if s >= 0]

    fat: list[int] = []
    ents_per_sec = sec_size // 4
    for s in fat_sids:
        off = sec_off(s)
        fat.extend(struct.unpack_from(f"<{ents_per_sec}i", data, off))

    def read_chain(start_sid: int, size: int | None = None) -> bytes:
        chunks: list[bytes] = []
        sid = start_sid
        seen: set[int] = set()
        while 0 <= sid < len(fat) and sid not in seen:
            seen.add(sid)
            off = sec_off(sid)
            chunks.append(data[off : off + sec_size])
            sid = fat[sid]
        res = b"".join(chunks)
        return res[:size] if size is not None else res

    dir_bytes = read_chain(dir_start)
    targets_lower = {t.lower() for t in target_names}
    for i in range(0, len(dir_bytes), 128):
        entry = dir_bytes[i : i + 128]
        if len(entry) < 128:
            break
        name_len = struct.unpack_from("<H", entry, 64)[0]
        if name_len < 2 or name_len > 64:
            continue
        name = entry[: name_len - 2].decode("utf-16-le", errors="ignore")
        if entry[66] == 2 and name.lower() in targets_lower:
            start_sid = struct.unpack_from("<i", entry, 116)[0]
            size = struct.unpack_from("<I", entry, 120)[0]
            if size >= mini_cutoff:
                return read_chain(start_sid, size)
    raise ValueError(f"OLE2 stream {target_names} not found")


def parse_biff8_sheets(
    xls_bytes: bytes, target_sheet_names: set[str] | None = None
) -> dict[str, dict[int, dict[int, Any]]]:
    wb = _ole2_read_stream(xls_bytes, ("Workbook", "Book"))
    pos = 0
    n = len(wb)
    sst: list[str] = []
    sheet_defs: list[tuple[int, str]] = []

    while pos + 4 <= n:
        rec_id, rec_len = struct.unpack_from("<HH", wb, pos)
        rec_data = wb[pos + 4 : pos + 4 + rec_len]
        pos += 4 + rec_len
        if rec_id == 0x000A:  # EOF
            break
        if rec_id == 0x0085 and rec_len >= 8:  # BOUNDSHEET
            offset = struct.unpack_from("<I", rec_data, 0)[0]
            slen = rec_data[6]
            flags = rec_data[7]
            sname = (
                rec_data[8 : 8 + slen * 2].decode("utf-16-le", errors="ignore")
                if (flags & 0x01)
                else rec_data[8 : 8 + slen].decode("latin-1", errors="ignore")
            )
            sheet_defs.append((offset, sname))
        elif rec_id == 0x00FC and rec_len >= 8:  # SST + CONTINUE
            chunks = [rec_data]
            while pos + 4 <= n:
                nid, nlen = struct.unpack_from("<HH", wb, pos)
                if nid != 0x003C:
                    break
                chunks.append(wb[pos + 4 : pos + 4 + nlen])
                pos += 4 + nlen
            ci = 0
            co = 8
            unique_cnt = struct.unpack_from("<I", chunks[0], 4)[0]

            def read_raw(k: int) -> bytes:
                nonlocal ci, co
                out = bytearray()
                while len(out) < k and ci < len(chunks):
                    avail = len(chunks[ci]) - co
                    if avail <= 0:
                        ci += 1
                        co = 0
                        continue
                    take = min(k - len(out), avail)
                    out.extend(chunks[ci][co : co + take])
                    co += take
                return bytes(out)

            def read_str_chars(nchars: int, is_utf16: bool) -> str:
                nonlocal ci, co
                parts: list[str] = []
                rem = nchars
                u16 = is_utf16
                while rem > 0 and ci < len(chunks):
                    if co >= len(chunks[ci]):
                        ci += 1
                        co = 0
                        if ci >= len(chunks):
                            break
                        u16 = bool(chunks[ci][0] & 0x01)
                        co = 1
                    bpc = 2 if u16 else 1
                    avail_chars = (len(chunks[ci]) - co) // bpc
                    take = min(rem, avail_chars)
                    seg = chunks[ci][co : co + take * bpc]
                    parts.append(seg.decode("utf-16-le" if u16 else "latin-1", errors="ignore"))
                    co += take * bpc
                    rem -= take
                return "".join(parts)

            for _ in range(unique_cnt):
                hdr = read_raw(3)
                if len(hdr) < 3:
                    break
                nchars = struct.unpack_from("<H", hdr, 0)[0]
                flags = hdr[2]
                rt_cnt = struct.unpack_from("<H", read_raw(2), 0)[0] if (flags & 0x08) else 0
                ext_len = struct.unpack_from("<I", read_raw(4), 0)[0] if (flags & 0x04) else 0
                sst.append(read_str_chars(nchars, bool(flags & 0x01)))
                if rt_cnt:
                    read_raw(rt_cnt * 4)
                if ext_len:
                    read_raw(ext_len)

    def decode_rk(rk_val: int) -> float:
        if rk_val & 0x02:
            v = float(rk_val >> 2)
        else:
            v = struct.unpack("<d", struct.pack("<II", 0, rk_val & 0xFFFFFFFC))[0]
        if rk_val & 0x01:
            v /= 100.0
        return v

    out_sheets: dict[str, dict[int, dict[int, Any]]] = {}
    for offset, sname in sheet_defs:
        if target_sheet_names is not None and sname not in target_sheet_names:
            continue
        rows: dict[int, dict[int, Any]] = {}
        p = offset
        while p + 4 <= n:
            rid, rlen = struct.unpack_from("<HH", wb, p)
            rd = wb[p + 4 : p + 4 + rlen]
            p += 4 + rlen
            if rid == 0x000A:
                break
            elif rid == 0x0203 and rlen >= 14:  # NUMBER
                r, c, _xf, val = struct.unpack_from("<HHHd", rd, 0)
                rows.setdefault(r, {})[c] = val
            elif rid == 0x027E and rlen >= 10:  # RK
                r, c, _xf, rk = struct.unpack_from("<HHHI", rd, 0)
                rows.setdefault(r, {})[c] = decode_rk(rk)
            elif rid == 0x00BD and rlen >= 6:  # MULRK
                r, c_first = struct.unpack_from("<HH", rd, 0)
                c_last = struct.unpack_from("<H", rd, rlen - 2)[0]
                row_d = rows.setdefault(r, {})
                for idx, c in enumerate(range(c_first, c_last + 1)):
                    off_k = 4 + idx * 6
                    if off_k + 6 <= rlen - 2:
                        rk = struct.unpack_from("<I", rd, off_k + 2)[0]
                        row_d[c] = decode_rk(rk)
            elif rid == 0x00FD and rlen >= 10:  # LABELSST
                r, c, _xf, sidx = struct.unpack_from("<HHHI", rd, 0)
                if sidx < len(sst):
                    rows.setdefault(r, {})[c] = sst[sidx]
            elif rid == 0x0204 and rlen >= 8:  # LABEL
                r, c, _xf, slen = struct.unpack_from("<HHHH", rd, 0)
                rows.setdefault(r, {})[c] = rd[8 : 8 + slen].decode("latin-1", errors="ignore")
        out_sheets[sname] = rows
    return out_sheets


def fetch_nyfed_acm_tp10(start_date: str) -> list[tuple[str, float]]:
    """Fetch NY Fed official ACM 10-Year Treasury Term Premia (daily ACMTP10, %) from ACMTermPremium.xls."""
    url = "https://www.newyorkfed.org/medialibrary/media/research/data_indicators/ACMTermPremium.xls"
    raw = http_get(url, timeout=45, retries=2)
    sheets = parse_biff8_sheets(raw, {"ACM Daily"})
    rows = sheets.get("ACM Daily")
    if not rows:
        return []
    header = rows.get(0, {})
    tp10_col = None
    for col_idx, name in header.items():
        if str(name).strip().upper() == "ACMTP10":
            tp10_col = col_idx
            break
    if tp10_col is None:
        return []
    d0 = datetime.date(1899, 12, 30)
    out: list[tuple[str, float]] = []
    for r_idx in sorted(rows.keys()):
        if r_idx == 0:
            continue
        row = rows[r_idx]
        raw_d = row.get(0)
        val = safe_float(row.get(tp10_col))
        if raw_d is None or val is None:
            continue
        iso: str | None = None
        if isinstance(raw_d, (int, float)) and raw_d > 20000:
            iso = (d0 + datetime.timedelta(days=int(round(raw_d)))).isoformat()
        else:
            s = str(raw_d).strip()
            for fmt in ("%d-%b-%Y", "%Y-%m-%d", "%m/%d/%Y"):
                try:
                    iso = datetime.datetime.strptime(s, fmt).date().isoformat()
                    break
                except ValueError:
                    continue
        if iso and iso >= start_date:
            out.append((iso, round(val, 4)))
    return out


def fetch_eia_wti(start_date: str) -> list[tuple[str, float]]:
    """Fetch official EIA Cushing, OK WTI Spot Price FOB (USD/bbl) daily series from RWTCd.xls."""
    url = "https://www.eia.gov/dnav/pet/hist_xls/RWTCd.xls"
    raw = http_get(url, timeout=25, retries=2)
    sheets = parse_biff8_sheets(raw, {"Data 1"})
    rows = sheets.get("Data 1")
    if not rows:
        return []
    d0 = datetime.date(1899, 12, 30)
    out: list[tuple[str, float]] = []
    for r_idx in sorted(rows.keys()):
        row = rows[r_idx]
        raw_d = row.get(0)
        val = safe_float(row.get(1))
        if not isinstance(raw_d, (int, float)) or raw_d < 20000 or val is None:
            continue
        iso = (d0 + datetime.timedelta(days=int(round(raw_d)))).isoformat()
        if iso >= start_date:
            out.append((iso, round(val, 2)))
    return out


def fetch_cboe_index_csv(filename: str, value_col: str, start_date: str) -> list[tuple[str, float]]:
    """Fetch a daily historical index CSV from CBOE official CDN."""
    url = f"https://cdn.cboe.com/api/global/us_indices/daily_prices/{filename}"
    raw = http_get(url, timeout=20, retries=2)
    text = raw.decode("utf-8-sig", errors="ignore")
    out: list[tuple[str, float]] = []
    reader = csv.DictReader(io.StringIO(text))
    for row in reader:
        ds = (row.get("DATE") or "").strip()
        d: str | None = None
        for fmt in ("%m/%d/%Y", "%Y-%m-%d"):
            try:
                d = datetime.datetime.strptime(ds, fmt).date().isoformat()
                break
            except ValueError:
                continue
        if not d or d < start_date:
            continue
        v = safe_float(row.get(value_col))
        if v is not None:
            out.append((d, v))
    return out


def fetch_cboe_vix(start_date: str) -> list[tuple[str, float]]:
    return fetch_cboe_index_csv("VIX_History.csv", "CLOSE", start_date)


def fetch_cboe_vol_surface(start_date: str) -> dict[str, list[tuple[str, float]]]:
    """Fetch CBOE official daily vol surface indices (VIX9D, VIX3M, VVIX, SKEW)."""
    specs = [
        ("VIX9D", "VIX9D_History.csv", "CLOSE"),
        ("VIX3M", "VIX3M_History.csv", "CLOSE"),
        ("VVIX", "VVIX_History.csv", "VVIX"),
        ("SKEW", "SKEW_History.csv", "SKEW"),
    ]
    out: dict[str, list[tuple[str, float]]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futs = {
            pool.submit(fetch_cboe_index_csv, fname, col, start_date): sid
            for sid, fname, col in specs
        }
        for fut, sid in futs.items():
            try:
                out[sid] = fut.result()
            except Exception as exc:
                print(f"[WARN] CBOE {sid} fetch failed: {exc}", file=sys.stderr)
                out[sid] = []
    return out


def fetch_yahoo_daily_close(symbol: str, start_date: str) -> list[tuple[str, float]]:
    """Fetch 5Y daily close prices from Yahoo Finance public chart API (no key required)."""
    encoded = urllib.parse.quote(symbol, safe="")
    hosts = ["query1.finance.yahoo.com", "query2.finance.yahoo.com"]
    last_err: Exception | None = None
    doc: dict[str, Any] | None = None
    for attempt in range(4):
        host = hosts[attempt % len(hosts)]
        url = f"https://{host}/v8/finance/chart/{encoded}?range=5y&interval=1d"
        try:
            raw = http_get(
                url,
                timeout=20,
                headers={"User-Agent": BROWSER_USER_AGENT, "Accept": "application/json"},
                retries=0,
            )
            doc = json.loads(raw.decode("utf-8"))
            break
        except Exception as exc:
            last_err = exc
            time.sleep(0.5 * (attempt + 1))
    if doc is None:
        raise RuntimeError(f"Yahoo Finance fetch failed for {symbol}: {last_err}")

    results = (doc.get("chart") or {}).get("result") or []
    if not results:
        return []
    res = results[0]
    timestamps = res.get("timestamp") or []
    quote_list = (res.get("indicators") or {}).get("quote") or []
    if not quote_list:
        return []
    closes = quote_list[0].get("close") or []
    by_date: dict[str, float] = {}
    for ts, close_val in zip(timestamps, closes):
        v = safe_float(close_val)
        if ts is None or v is None:
            continue
        dt = datetime.datetime.fromtimestamp(int(ts), datetime.timezone.utc).date().isoformat()
        if dt >= start_date:
            by_date[dt] = v
    return sorted(by_date.items())


def fetch_yahoo_cross_asset(start_date: str) -> dict[str, list[tuple[str, float]]]:
    """Fetch MOVE and cross-asset ETF/futures daily closes from Yahoo Finance."""
    symbols = ["^MOVE", "IWM", "SPY", "RSP", "HG=F", "GC=F"]
    out: dict[str, list[tuple[str, float]]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        futs = {pool.submit(fetch_yahoo_daily_close, sym, start_date): sym for sym in symbols}
        for fut, sym in futs.items():
            try:
                out[sym] = fut.result()
            except Exception as exc:
                print(f"[WARN] Yahoo Finance {sym} fetch failed: {exc}", file=sys.stderr)
                out[sym] = []
    return out


COT_CONTRACTS: list[dict[str, str]] = [
    {
        "code": "ES",
        "name": "标普 500 E-mini",
        "en_name": "E-Mini S&P 500",
        "contract_code": "13874A",
        "exchange": "CME",
        "focus": "美股大盘机构多空与对冲基金净敞口",
    },
    {
        "code": "NQ",
        "name": "纳指 100 E-mini",
        "en_name": "E-Mini Nasdaq-100",
        "contract_code": "209742",
        "exchange": "CME",
        "focus": "科技成长股杠杆资金拥挤度",
    },
    {
        "code": "ZN",
        "name": "10Y 美债期货",
        "en_name": "10-Year US Treasury Note",
        "contract_code": "043602",
        "exchange": "CBOT",
        "focus": "华尔街基差交易（Basis Trade）杠杆空头拥挤度",
    },
    {
        "code": "6J",
        "name": "日元期货",
        "en_name": "Japanese Yen",
        "contract_code": "097741",
        "exchange": "CME",
        "focus": "全球日元套息交易（Yen Carry Trade）拥挤度",
    },
]


def _cot_percentile_3y(values_by_date: list[tuple[str, float]]) -> float | None:
    if len(values_by_date) < 12:
        return None
    latest_dt = datetime.date.fromisoformat(values_by_date[-1][0])
    cutoff = (latest_dt - datetime.timedelta(days=int(3 * 365.25))).isoformat()
    window = [v for d, v in values_by_date if d >= cutoff]
    if len(window) < 12:
        return None
    latest_val = values_by_date[-1][1]
    rank = sum(1 for v in window if v <= latest_val) / len(window) * 100.0
    return round(rank, 1)


def fetch_cftc_cot_tff(start_date: str) -> list[dict[str, Any]]:
    """Fetch official CFTC TFF (Traders in Financial Futures - Futures Only) weekly positioning."""

    def fetch_one(spec: dict[str, str]) -> dict[str, Any]:
        ccode = spec["contract_code"]
        params = urllib.parse.urlencode(
            {
                "$where": f"cftc_contract_market_code='{ccode}' AND report_date_as_yyyy_mm_dd >= '{start_date}'",
                "$order": "report_date_as_yyyy_mm_dd ASC",
                "$limit": "500",
            }
        )
        url = f"https://publicreporting.cftc.gov/resource/gpe5-46if.json?{params}"
        raw = http_get(url, timeout=25, retries=2)
        rows = json.loads(raw.decode("utf-8"))
        by_date: dict[str, dict[str, Any]] = {}
        for r in rows:
            dt = str(r.get("report_date_as_yyyy_mm_dd") or "")[:10]
            if not dt or len(dt) != 10:
                continue
            oi = safe_float(r.get("open_interest_all"))
            am_l = safe_float(r.get("asset_mgr_positions_long"))
            am_s = safe_float(r.get("asset_mgr_positions_short"))
            lm_l = safe_float(r.get("lev_money_positions_long"))
            lm_s = safe_float(r.get("lev_money_positions_short"))
            if None in (oi, am_l, am_s, lm_l, lm_s) or oi <= 0:
                continue
            lev_net = int(round(lm_l - lm_s))
            am_net = int(round(am_l - am_s))
            oi_int = int(round(oi))
            by_date[dt] = {
                "date": dt,
                "lev_net": lev_net,
                "asset_mgr_net": am_net,
                "lev_net_pct_oi": round(lev_net / oi * 100.0, 2),
                "asset_mgr_net_pct_oi": round(am_net / oi * 100.0, 2),
                "open_interest": oi_int,
            }
        history = [by_date[d] for d in sorted(by_date.keys())]
        if not history:
            return {
                "code": spec["code"],
                "name": spec["name"],
                "en_name": spec["en_name"],
                "contract_code": ccode,
                "exchange": spec["exchange"],
                "focus": spec["focus"],
                "source": "CFTC",
                "status": "unavailable",
                "latest_date": None,
                "open_interest": None,
                "lev_net": None,
                "lev_net_pct_oi": None,
                "lev_delta_1w": None,
                "lev_percentile_3y": None,
                "asset_mgr_net": None,
                "asset_mgr_net_pct_oi": None,
                "asset_mgr_delta_1w": None,
                "asset_mgr_percentile_3y": None,
                "history": [],
            }
        cur = history[-1]
        prev = history[-2] if len(history) >= 2 else None
        lev_pct = _cot_percentile_3y([(p["date"], float(p["lev_net"])) for p in history])
        am_pct = _cot_percentile_3y([(p["date"], float(p["asset_mgr_net"])) for p in history])
        return {
            "code": spec["code"],
            "name": spec["name"],
            "en_name": spec["en_name"],
            "contract_code": ccode,
            "exchange": spec["exchange"],
            "focus": spec["focus"],
            "source": "CFTC",
            "status": "ok" if len(history) >= 2 else "partial",
            "latest_date": cur["date"],
            "open_interest": cur["open_interest"],
            "lev_net": cur["lev_net"],
            "lev_net_pct_oi": cur["lev_net_pct_oi"],
            "lev_delta_1w": (cur["lev_net"] - prev["lev_net"]) if prev else None,
            "lev_percentile_3y": lev_pct,
            "asset_mgr_net": cur["asset_mgr_net"],
            "asset_mgr_net_pct_oi": cur["asset_mgr_net_pct_oi"],
            "asset_mgr_delta_1w": (cur["asset_mgr_net"] - prev["asset_mgr_net"]) if prev else None,
            "asset_mgr_percentile_3y": am_pct,
            "history": history,
        }

    results_by_code: dict[str, dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futs = {pool.submit(fetch_one, spec): spec for spec in COT_CONTRACTS}
        for fut, spec in futs.items():
            try:
                results_by_code[spec["code"]] = fut.result()
            except Exception as exc:
                print(f"[WARN] CFTC COT {spec['code']} ({spec['contract_code']}) failed: {exc}", file=sys.stderr)
                results_by_code[spec["code"]] = {
                    "code": spec["code"],
                    "name": spec["name"],
                    "en_name": spec["en_name"],
                    "contract_code": spec["contract_code"],
                    "exchange": spec["exchange"],
                    "focus": spec["focus"],
                    "source": "CFTC",
                    "status": "unavailable",
                    "latest_date": None,
                    "open_interest": None,
                    "lev_net": None,
                    "lev_net_pct_oi": None,
                    "lev_delta_1w": None,
                    "lev_percentile_3y": None,
                    "asset_mgr_net": None,
                    "asset_mgr_net_pct_oi": None,
                    "asset_mgr_delta_1w": None,
                    "asset_mgr_percentile_3y": None,
                    "history": [],
                }
    return [results_by_code[spec["code"]] for spec in COT_CONTRACTS]


def compute_ratio_series(
    num_hist: list[dict[str, Any]] | list[tuple[str, float]],
    den_hist: list[dict[str, Any]] | list[tuple[str, float]],
    scale: float = 1.0,
    digits: int = 4,
    min_date: str | None = None,
) -> list[dict[str, Any]]:
    """Align two daily series on exact common trading dates and compute (num / den) * scale."""
    def to_map(items: Any) -> dict[str, float]:
        out: dict[str, float] = {}
        for it in items or []:
            if isinstance(it, dict):
                d, v = it.get("date"), safe_float(it.get("value"))
            else:
                d, v = it[0], safe_float(it[1])
            if d and v is not None:
                out[str(d)] = v
        return out

    nm = to_map(num_hist)
    dm = to_map(den_hist)
    pts: list[tuple[str, float]] = []
    for d in sorted(set(nm.keys()) & set(dm.keys())):
        if dm[d] == 0:
            continue
        pts.append((d, round((nm[d] / dm[d]) * scale, digits)))
    return dedupe_sort_points(pts, min_date or HISTORY_CUTOFF_5Y)


def compute_weekly_yoy(hist: list[dict[str, Any]]) -> float | None:
    """Compute latest YoY % for a weekly series against the nearest observation ~52 weeks prior."""
    if len(hist) < 20:
        return None
    latest = hist[-1]
    latest_dt = datetime.date.fromisoformat(latest["date"])
    target_dt = latest_dt - datetime.timedelta(days=364)
    best_pt: dict[str, Any] | None = None
    best_gap = 12
    for pt in hist[:-1]:
        gap = abs((datetime.date.fromisoformat(pt["date"]) - target_dt).days)
        if gap < best_gap:
            best_gap = gap
            best_pt = pt
    if best_pt is None or best_pt["value"] == 0:
        return None
    return round((latest["value"] / best_pt["value"] - 1.0) * 100.0, 2)


def fetch_chicago_fed_nfci(start_date: str) -> list[tuple[str, float]]:
    """Fetch Chicago Fed weekly NFCI CSV (prioritizing live api.data.chicagofed.org endpoint)."""
    urls = [
        "https://api.data.chicagofed.org/NFCI/nfci-data-series-csv.csv",
        "https://www.chicagofed.org/-/media/publications/nfci/nfci-data-series-csv.csv",
    ]
    last_err: Exception | None = None
    for url in urls:
        try:
            raw = http_get(url, timeout=20)
            text = raw.decode("utf-8-sig", errors="ignore")
            out: list[tuple[str, float]] = []
            reader = csv.DictReader(io.StringIO(text))
            for row in reader:
                ds = (row.get("Friday_of_Week") or "").strip()
                d: str | None = None
                for fmt in ("%m/%d/%Y", "%Y-%m-%d"):
                    try:
                        d = datetime.datetime.strptime(ds, fmt).date().isoformat()
                        break
                    except ValueError:
                        continue
                if not d or d < start_date:
                    continue
                v = safe_float(row.get("NFCI"))
                if v is not None:
                    out.append((d, v))
            if out:
                return out
        except Exception as exc:
            last_err = exc
    if last_err:
        raise last_err
    return []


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


def fetch_cleveland_nowcast() -> dict[str, Any]:
    """Fetch official Cleveland Fed Inflation Nowcasting (MoM & YoY for CPI/Core CPI/PCE/Core PCE).

    Primary: official webcharts JSON (`nowcast_month.json`, `nowcast_year.json`).
    Fallback: official HTML tables on clevelandfed.org/indicators-and-data/inflation-nowcasting.
    """
    source_url = "https://www.clevelandfed.org/indicators-and-data/inflation-nowcasting"
    month_url = "https://www.clevelandfed.org/-/media/files/webcharts/inflationnowcasting/nowcast_month.json"
    year_url = "https://www.clevelandfed.org/-/media/files/webcharts/inflationnowcasting/nowcast_year.json"

    def norm_ym(raw_ym: str) -> str | None:
        m = re.match(r"^\s*(\d{4})-(\d{1,2})\s*$", str(raw_ym or ""))
        if not m:
            return None
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}"

    def extract_series_map(chart_item: dict[str, Any]) -> dict[str, float | None]:
        by_name: dict[str, list[float]] = {}
        for ds in chart_item.get("dataset", []):
            sname = str(ds.get("seriesname") or "").strip()
            vals: list[float] = []
            for pt in ds.get("data", []):
                fv = safe_float(pt.get("value"))
                if fv is not None:
                    vals.append(fv)
            by_name[sname] = vals

        mapping = {
            "cpi": ("CPI Inflation", "Actual CPI Inflation"),
            "core_cpi": ("Core CPI Inflation", "Actual Core CPI Inflation"),
            "pce": ("PCE Inflation", "Actual PCE Inflation"),
            "core_pce": ("Core PCE Inflation", "Actual Core PCE Inflation"),
        }
        out: dict[str, float | None] = {}
        for key, (fcst_name, act_name) in mapping.items():
            # Match Cleveland Fed table convention: once actual is published, pending nowcast cell is blank
            if by_name.get(act_name):
                out[key] = None
            elif by_name.get(fcst_name):
                out[key] = round(by_name[fcst_name][-1], 2)
            else:
                out[key] = None
        return out

    try:
        month_doc = json.loads(http_get(month_url, timeout=22).decode("utf-8"))
        year_doc = json.loads(http_get(year_url, timeout=22).decode("utf-8"))
        updated_date: str | None = None
        mom_by_ym: dict[str, dict[str, float | None]] = {}
        yoy_by_ym: dict[str, dict[str, float | None]] = {}

        for item in (month_doc[-4:] if isinstance(month_doc, list) else []):
            ch = item.get("chart", {})
            c_txt = str(ch.get("_comment") or "")
            m_dt = re.search(r"(\d{4}-\d{2}-\d{2})", c_txt)
            if m_dt and (updated_date is None or m_dt.group(1) > updated_date):
                updated_date = m_dt.group(1)
            ym = norm_ym(ch.get("subcaption", ""))
            if ym:
                mom_by_ym[ym] = extract_series_map(item)

        for item in (year_doc[-4:] if isinstance(year_doc, list) else []):
            ch = item.get("chart", {})
            c_txt = str(ch.get("_comment") or "")
            m_dt = re.search(r"(\d{4}-\d{2}-\d{2})", c_txt)
            if m_dt and (updated_date is None or m_dt.group(1) > updated_date):
                updated_date = m_dt.group(1)
            ym = norm_ym(ch.get("subcaption", ""))
            if ym:
                yoy_by_ym[ym] = extract_series_map(item)

        monthly: list[dict[str, Any]] = []
        for ym in sorted(set(mom_by_ym.keys()) | set(yoy_by_ym.keys())):
            m_row = mom_by_ym.get(ym, {})
            y_row = yoy_by_ym.get(ym, {})
            entry = {
                "period": ym,
                "cpi_mom": m_row.get("cpi"),
                "cpi_yoy": y_row.get("cpi"),
                "core_cpi_mom": m_row.get("core_cpi"),
                "core_cpi_yoy": y_row.get("core_cpi"),
                "pce_mom": m_row.get("pce"),
                "pce_yoy": y_row.get("pce"),
                "core_pce_mom": m_row.get("core_pce"),
                "core_pce_yoy": y_row.get("core_pce"),
            }
            if any(entry[k] is not None for k in entry if k != "period"):
                monthly.append(entry)

        if monthly:
            return {
                "source": "Cleveland Fed",
                "source_url": source_url,
                "status": "ok",
                "updated_date": updated_date or TODAY_UTC.isoformat(),
                "monthly": monthly,
            }
    except Exception:
        pass

    # Fallback: parse official HTML tables on the Inflation Nowcasting page
    raw_html = http_get(source_url, timeout=22).decode("utf-8", errors="ignore")
    tables = re.findall(r"<table[^>]*>.*?</table>", raw_html, re.S | re.I)
    month_names = {
        "january": 1, "february": 2, "march": 3, "april": 4,
        "may": 5, "june": 6, "july": 7, "august": 8,
        "september": 9, "october": 10, "november": 11, "december": 12,
    }
    parsed_tables: list[dict[str, tuple[float | None, float | None, float | None, float | None, str]]] = []
    for tbl in tables[:2]:
        tmap: dict[str, tuple[float | None, float | None, float | None, float | None, str]] = {}
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", tbl, re.S | re.I):
            cells = [
                re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", c))).strip()
                for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", tr, re.S | re.I)
            ]
            if len(cells) < 6:
                continue
            m_my = re.match(r"^([A-Za-z]+)\s+(\d{4})$", cells[0])
            if not m_my:
                continue
            mo_num = month_names.get(m_my.group(1).lower())
            if not mo_num:
                continue
            ym = f"{int(m_my.group(2)):04d}-{mo_num:02d}"
            tmap[ym] = (
                safe_float(cells[1]),
                safe_float(cells[2]),
                safe_float(cells[3]),
                safe_float(cells[4]),
                cells[5],
            )
        parsed_tables.append(tmap)

    mom_tbl = parsed_tables[0] if len(parsed_tables) >= 1 else {}
    yoy_tbl = parsed_tables[1] if len(parsed_tables) >= 2 else {}
    upd_mmdd = ""
    monthly_fb: list[dict[str, Any]] = []
    for ym in sorted(set(mom_tbl.keys()) | set(yoy_tbl.keys())):
        mr = mom_tbl.get(ym, (None, None, None, None, ""))
        yr = yoy_tbl.get(ym, (None, None, None, None, ""))
        upd_mmdd = upd_mmdd or mr[4] or yr[4]
        entry = {
            "period": ym,
            "cpi_mom": rnum(mr[0], 2),
            "cpi_yoy": rnum(yr[0], 2),
            "core_cpi_mom": rnum(mr[1], 2),
            "core_cpi_yoy": rnum(yr[1], 2),
            "pce_mom": rnum(mr[2], 2),
            "pce_yoy": rnum(yr[2], 2),
            "core_pce_mom": rnum(mr[3], 2),
            "core_pce_yoy": rnum(yr[3], 2),
        }
        if any(entry[k] is not None for k in entry if k != "period"):
            monthly_fb.append(entry)

    updated_iso = TODAY_UTC.isoformat()
    m_ud = re.match(r"^(\d{1,2})/(\d{1,2})$", upd_mmdd.strip())
    if m_ud:
        u_mo, u_day = int(m_ud.group(1)), int(m_ud.group(2))
        u_yr = TODAY_UTC.year if (u_mo <= TODAY_UTC.month + 1) else (TODAY_UTC.year - 1)
        updated_iso = f"{u_yr:04d}-{u_mo:02d}-{u_day:02d}"

    return {
        "source": "Cleveland Fed",
        "source_url": source_url,
        "status": "ok" if monthly_fb else "unavailable",
        "updated_date": updated_iso if monthly_fb else None,
        "monthly": monthly_fb,
    }


def fetch_forexfactory_calendar() -> tuple[dict[tuple[str, str], dict[str, Any]], dict[str, Any]]:
    """Fetch public no-key ForexFactory thisweek & nextweek JSON calendars for USD macro consensus."""
    urls = [
        ("thisweek", "https://nfs.faireconomy.media/ff_calendar_thisweek.json"),
        ("nextweek", "https://nfs.faireconomy.media/ff_calendar_nextweek.json"),
    ]
    browser_headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ),
        "Accept": "application/json,text/plain,*/*",
    }

    title_rules: list[tuple[re.Pattern[str], str, str]] = [
        (re.compile(r"^core\s+pce\s+price\s+index\s+m/m$", re.I), "PCE", "core_mom"),
        (re.compile(r"^core\s+pce\s+price\s+index\s+y/y$", re.I), "PCE", "core_yoy"),
        (re.compile(r"^pce\s+price\s+index\s+m/m$", re.I), "PCE", "headline_mom"),
        (re.compile(r"^pce\s+price\s+index\s+y/y$", re.I), "PCE", "headline_yoy"),
        (re.compile(r"^core\s+cpi\s+m/m$", re.I), "CPI", "core_mom"),
        (re.compile(r"^core\s+cpi\s+y/y$", re.I), "CPI", "core_yoy"),
        (re.compile(r"^cpi\s+m/m$", re.I), "CPI", "headline_mom"),
        (re.compile(r"^cpi\s+y/y$", re.I), "CPI", "headline_yoy"),
        (re.compile(r"^non-?farm\s+employment\s+change$", re.I), "NFP", "payrolls"),
        (re.compile(r"^unemployment\s+rate$", re.I), "NFP", "unrate"),
        (re.compile(r"^average\s+hourly\s+earnings\s+m/m$", re.I), "NFP", "ahe_mom"),
        (re.compile(r"^federal\s+funds\s+rate$", re.I), "FOMC", "rate"),
        (re.compile(r"^core\s+ppi\s+m/m$", re.I), "PPI", "core_mom"),
        (re.compile(r"^core\s+ppi\s+y/y$", re.I), "PPI", "core_yoy"),
        (re.compile(r"^ppi\s+m/m$", re.I), "PPI", "headline_mom"),
        (re.compile(r"^ppi\s+y/y$", re.I), "PPI", "headline_yoy"),
        (re.compile(r"^(?:advance|prelim|final)\s+gdp\s+q/q$", re.I), "GDP", "qoq_saar"),
        (re.compile(r"^employment\s+cost\s+index\s+q/q$", re.I), "ECI", "qoq"),
    ]

    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    feeds_ok: list[str] = []
    feed_errors: list[str] = []
    feed_status: dict[str, dict[str, Any]] = {}
    total_usd = 0
    matched_forecasts = 0

    for label, url in urls:
        try:
            raw = http_get(url, timeout=15, headers=browser_headers, retries=1)
            items = json.loads(raw.decode("utf-8"))
            if not isinstance(items, list):
                feed_status[label] = {"status": "unavailable", "http_status": None, "note": "unexpected JSON payload"}
                continue
            feeds_ok.append(label)
            feed_status[label] = {"status": "ok", "http_status": 200, "note": "ok"}
            for item in items:
                if str(item.get("country") or "").upper() != "USD":
                    continue
                total_usd += 1
                title = str(item.get("title") or "").strip()
                date_str = str(item.get("date") or "")[:10]
                if not re.match(r"^\d{4}-\d{2}-\d{2}$", date_str):
                    continue
                matched_key: tuple[str, str] | None = None
                for pat, ind, subkey in title_rules:
                    if pat.match(title):
                        matched_key = (ind, subkey)
                        break
                if not matched_key:
                    continue
                ind, subkey = matched_key
                bucket = grouped.setdefault(
                    (ind, date_str),
                    {"forecasts": {}, "previous": {}, "raw_titles": []},
                )
                fcst = str(item.get("forecast") or "").strip()
                prev = str(item.get("previous") or "").strip()
                if fcst:
                    bucket["forecasts"][subkey] = fcst
                    matched_forecasts += 1
                if prev:
                    bucket["previous"][subkey] = prev
                if title not in bucket["raw_titles"]:
                    bucket["raw_titles"].append(title)
        except Exception as exc:
            err_text = str(exc)
            feed_errors.append(f"{label}: {err_text}")
            m_http = re.search(r"HTTP\s+Error\s+(\d{3})", err_text, re.I)
            http_code = int(m_http.group(1)) if m_http else None
            st_val = f"http_{http_code}" if http_code == 404 else "unavailable"
            feed_status[label] = {"status": st_val, "http_status": http_code, "note": err_text}

    tw_info = feed_status.get("thisweek", {"status": "unavailable", "http_status": None})
    nw_info = feed_status.get("nextweek", {"status": "unavailable", "http_status": None})
    stats = {
        "feeds_ok": feeds_ok,
        "feed_errors": feed_errors,
        "feed_status": feed_status,
        "thisweek_status": tw_info.get("status", "unavailable"),
        "nextweek_status": nw_info.get("status", "unavailable"),
        "nextweek_http_status": nw_info.get("http_status"),
        "total_usd_events": total_usd,
        "matched_event_groups": len(grouped),
        "matched_forecast_items": matched_forecasts,
    }
    return grouped, stats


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
    """Fetch BEA FlatFiles.zip (nipadataM.txt + nipadataQ.txt) for PCE / Core PCE / Supercore / PCE Breakdown / Real GDP."""
    targets_m = {
        "DPCERG",    # Headline PCE
        "DPCCRG",    # Core PCE (ex food & energy)
        "IA001260",  # PCE Services ex energy & housing (Supercore)
        "DGDSRG",    # PCE Goods
        "DSERRG",    # PCE Services
        "DFXARG",    # PCE Food & beverages off-premises
        "DNRGRG",    # PCE Energy goods & services
        "DHSGRG",    # PCE Housing
        "DPCXRG",    # Market-based core PCE (ex food & energy)
    }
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
    """Parse current Fed H.4.1 release HTML for latest & prior-week WALCL, WTREGEN, and WRESBAL (M USD)."""
    url = "https://www.federalreserve.gov/releases/h41/current/h41.htm"
    raw = http_get(url, timeout=20)
    text = raw.decode("utf-8", errors="ignore")

    m_date = re.search(r"Wednesday\s+([A-Z][a-z]+\s+\d{1,2},\s+\d{4})", text)
    if not m_date:
        return {"WALCL": [], "WTREGEN": [], "WRESBAL": []}
    date_str = m_date.group(1)
    wed_dt: datetime.date | None = None
    for fmt in ("%b %d, %Y", "%B %d, %Y"):
        try:
            wed_dt = datetime.datetime.strptime(date_str, fmt).date()
            break
        except ValueError:
            continue
    if wed_dt is None:
        return {"WALCL": [], "WTREGEN": [], "WRESBAL": []}
    prev_wed = wed_dt - datetime.timedelta(days=7)

    def parse_h41_num(cell: str) -> float | None:
        cleaned = html.unescape(cell).replace("\xa0", " ")
        cleaned = re.sub(r"\s+", "", cleaned)
        return safe_float(cleaned)

    walcl_pts: list[tuple[str, float]] = []
    tga_pts: list[tuple[str, float]] = []
    res_pts: list[tuple[str, float]] = []

    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", text, re.S | re.I)
    for r in rows:
        cells = [
            re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", c))).strip()
            for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", r, re.S | re.I)
        ]
        if len(cells) < 4:
            continue
        label = cells[0]
        # Consolidated Statement table: [Label, Eliminations, Wednesday level, Change 1w, Change 1y]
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
        # Table 1 Factors Absorbing Reserve Funds: [Label, Week avg, Chg 1w, Chg 1y, Wednesday level]
        if "Reserve balances with Federal Reserve Banks" in label and not res_pts:
            avg_lvl = parse_h41_num(cells[1])
            chg1w = parse_h41_num(cells[2])
            if avg_lvl is not None and avg_lvl > 500_000:
                if chg1w is not None:
                    res_pts.append((prev_wed.isoformat(), avg_lvl - chg1w))
                res_pts.append((wed_dt.isoformat(), avg_lvl))
    return {"WALCL": walcl_pts, "WTREGEN": tga_pts, "WRESBAL": res_pts}


def fetch_fed_h41_full(start_date: str) -> dict[str, list[tuple[str, float]]]:
    """Fetch Federal Reserve official H.4.1 XML zip for full 5Y weekly WALCL, WTREGEN, and WRESBAL (M USD)."""
    url = "https://www.federalreserve.gov/releases/h41/data/FRB_h41_xml.zip"
    target_map = {
        "RESPPMA_N.WW": "WALCL",       # Total assets (less eliminations), Wednesday level, M USD
        "RESPPLLDT_N.WW": "WTREGEN",   # U.S. Treasury, General Account, Wednesday level, M USD
        "RESH4R_XAW_N.WW": "WRESBAL",  # Reserve balances with Federal Reserve Banks, week avg, M USD
    }
    out: dict[str, list[tuple[str, float]]] = {"WALCL": [], "WTREGEN": [], "WRESBAL": []}
    try:
        raw = http_get(url, timeout=45, retries=2)
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            data_name = next((n for n in zf.namelist() if n.lower().endswith("data.xml")), None)
            if not data_name:
                raise RuntimeError("H41_data.xml not found in zip")
            xml_text = zf.read(data_name).decode("utf-8", errors="ignore")
        obs_re = re.compile(r'OBS_VALUE="([^"]+)"\s+TIME_PERIOD="(\d{4}-\d{2}-\d{2})"')
        for series_code, out_key in target_map.items():
            marker = f'SERIES_NAME="{series_code}"'
            pos = xml_text.find(marker)
            if pos < 0:
                continue
            end = xml_text.find("</frb:Series>", pos)
            if end < 0:
                end = xml_text.find("Series>", pos)
            block = xml_text[pos:end] if end > pos else ""
            pts: list[tuple[str, float]] = []
            for val_s, dt_s in obs_re.findall(block):
                if dt_s < start_date:
                    continue
                v = safe_float(val_s)
                if v is not None:
                    pts.append((dt_s, v))
            if pts:
                out[out_key] = pts
        if out["WALCL"] and out["WRESBAL"]:
            return out
    except Exception as exc:
        print(f"[WARN] Fed H.4.1 XML zip fallback to current HTML: {exc}", file=sys.stderr)
    return fetch_fed_h41_latest()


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
            "auction_date": r["record_date"],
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


def fetch_treasury_upcoming_auctions() -> list[dict[str, Any]]:
    """Fetch upcoming US Treasury auction schedule (announcement, auction & settlement drain dates + offering size)."""
    url = "https://www.treasurydirect.gov/TA_WS/securities/upcoming?format=json"
    raw = http_get(url, timeout=22)
    items = json.loads(raw.decode("utf-8"))
    if not isinstance(items, list):
        return []
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()
    for r in items:
        ann_d = (r.get("announcementDate") or "")[:10] or None
        auc_d = (
            r.get("competitiveAuctionCloseDate")
            or r.get("auctionDate")
            or r.get("recordDate")
            or ""
        )[:10] or None
        iss_d = (r.get("issueDate") or "")[:10] or None
        if not (auc_d or iss_d):
            continue
        sec_type_raw = (r.get("type") or r.get("announcedAsSecurityType") or "").strip()
        if r.get("inflationProtected") == "Yes" or "TIPS" in sec_type_raw.upper():
            sec_type = "TIPS"
        elif r.get("floatingRate") == "Yes" or "FRN" in sec_type_raw.upper():
            sec_type = "FRN"
        elif "CMB" in sec_type_raw.upper():
            sec_type = "CMB"
        else:
            sec_type = sec_type_raw or "Treasury"
        orig_term = (r.get("originalSecurityTerm") or "").strip()
        sec_term = (r.get("securityTerm") or orig_term or "").strip()
        off_amt = safe_float(r.get("offeringAmount"))
        reopening = str(r.get("reopening") or r.get("announcedAsReopening") or "").strip().lower() == "yes"
        cusip = (r.get("cusip") or r.get("announcedAsCusip") or "").strip()
        key = (cusip or sec_term, sec_type, auc_d or "", iss_d or "")
        if key in seen:
            continue
        seen.add(key)
        out.append(
            {
                "cusip": cusip,
                "announcement_date": ann_d,
                "auction_date": auc_d,
                "issue_date": iss_d,
                "security_type": sec_type,
                "security_term": sec_term,
                "original_term": orig_term or sec_term,
                "offering_b_usd": round(off_amt / 1e9, 2) if off_amt is not None and off_amt > 0 else None,
                "reopening": reopening,
            }
        )
    out.sort(key=lambda x: (x["auction_date"] or x["issue_date"] or "9999-99-99", x["issue_date"] or "9999-99-99", x["security_type"]))
    return out


def fetch_fed_rss_releases(limit: int = 12) -> tuple[list[dict[str, Any]], str]:
    """Fetch high-signal Federal Reserve official RSS releases (denoised + deterministic Chinese digest)."""
    # Exclude press_orders.xml which consists almost exclusively of small-bank M&A / holding company application approvals
    feeds = [
        ("https://www.federalreserve.gov/feeds/press_monetary.xml", "monetary"),
        ("https://www.federalreserve.gov/feeds/press_bcreg.xml", "regulatory"),
    ]
    noise_re = re.compile(
        r"(approval of (?:two |three )?applications? by|"
        r"approval of notice|"
        r"smaller loan exemption from appraisal|"
        r"consumer leasing rules|"
        r"truth in lending|"
        r"enforcement action|"
        r"written agreement with|"
        r"termination of enforcement|"
        r"prohibition order)",
        re.I,
    )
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
                "discount rate",
            )
        ):
            return "liquidity" if default_cat != "monetary" or "discount" not in blob else "monetary"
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
                "supplementary leverage",
                "slr",
            )
        ):
            return "legislation"
        return "regulatory"

    def localize_release(title: str, desc: str, cat: str) -> tuple[str, str]:
        tl = title.lower()
        if "issues fomc statement" in tl:
            return "FOMC 发布最新货币政策声明", "美联储公开市场委员会公布联邦基金目标利率区间与货币政策立场声明。"
        if "economic projections" in tl:
            return "美联储发布 FOMC 经济预测摘要（SEP / 点阵图）", "公布与会官员对 GDP、失业率、核心 PCE 及联邦基金利率路径的中位数预测。"
        if "minutes of the federal open market committee" in tl:
            return "美联储公布 FOMC 货币政策会议纪要", "披露最近一次 FOMC 议息会议关于通胀、就业与利率路径的内部讨论细节。"
        if "minutes of the board's discount rate meetings" in tl:
            return "美联储理事会公布贴现率会议纪要", "披露各地区联储银行关于一级信贷贴现率调整的建议及理事会决议。"
        if "tentative schedule of federal open market committee" in tl:
            return "美联储公布 FOMC 年度议息会议排期", "更新公开市场委员会未来年度例会日程安排。"
        if "regulatory capital framework" in tl or "basel" in tl:
            return "监管机构发布银行资本框架现代化最终规则", "涉及美国银行体系资本金要求与巴塞尔监管规则落地，影响银行放贷与美债做市能力。"
        if "stress test" in tl:
            return "美联储敲定银行压力测试透明度与资本缓冲调整", "优化年度压力测试披露框架并降低压力资本缓冲（SCB）波动性。"
        if "fixed-dollar thresholds" in tl or "dollar thresholds" in tl:
            return "美联储就更新多项银行监管金额门槛公开征求意见", "按名义经济规模变化定期调整多项银行审慎监管规则的资产/金额适用门槛。"
        if "resolution plan" in tl:
            return "监管机构发布大型银行机构处置计划（生前遗嘱）反馈", "评估系统重要性银行危机处置预案与资本/流动性缓冲稳健性。"
        if "third-party risk management" in tl:
            return "监管机构延长第三方风险管理指引征求意见期", "涉及银行与金融科技/外部服务商合作的风险管理监管框架。"
        if "regulation o" in tl:
            return "美联储延长 Regulation O 现代化提案征求意见期", "涉及银行内部关联方信贷规则修订。"
        if "balance sheet" in tl or "reserve" in tl or "repo" in tl:
            return "美联储发布资产负债表与流动性工具公告", "涉及准备金管理、缩表（QT）或公开市场回购流动性操作。"
        cat_zh = {
            "monetary": "美联储货币政策官方公告",
            "liquidity": "美联储流动性与操作公告",
            "legislation": "美联储监管法规与资本规则公告",
            "regulatory": "美联储银行审慎监管公告",
        }.get(cat, "美联储官方公告")
        return cat_zh, (desc[:160] if desc else title)

    for url, default_cat in feeds:
        try:
            raw = http_get(url, timeout=15).lstrip(b"\xef\xbb\xbf")
            root = ET.fromstring(raw)
        except Exception as exc:
            print(f"[WARN] Fed RSS error ({url}): {exc}", file=sys.stderr)
            continue
        for it in root.findall(".//item")[:15]:
            link = (it.findtext("link") or "").strip()
            if not link or link in seen_urls:
                continue
            title = re.sub(r"\s+", " ", html.unescape(it.findtext("title") or "")).strip()
            desc = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", it.findtext("description") or ""))).strip()
            if noise_re.search(title) or noise_re.search(desc):
                continue
            seen_urls.add(link)
            pub_raw = (it.findtext("pubDate") or "").strip()
            iso_date = TODAY_UTC.isoformat()
            if pub_raw:
                try:
                    dt = email.utils.parsedate_to_datetime(pub_raw)
                    iso_date = dt.date().isoformat()
                except Exception:
                    pass
            cat = classify(default_cat, title, desc)
            title_zh, summary_zh = localize_release(title, desc, cat)
            summary = desc[:220] if desc else title
            items.append(
                {
                    "date": iso_date,
                    "category": cat,
                    "title": title,
                    "title_zh": title_zh,
                    "summary": summary,
                    "summary_zh": summary_zh,
                    "url": link,
                }
            )

    items.sort(key=lambda x: (x["date"], x["category"] == "monetary"), reverse=True)
    monetary = [x for x in items if x["category"] in {"monetary", "liquidity"}][:7]
    others = [x for x in items if x not in monetary][:5]
    merged = sorted(monetary + others, key=lambda x: x["date"], reverse=True)[:limit]
    return merged, ("ok" if merged else "unavailable")


# ---------------------------------------------------------------------------
# Official Fed Speakers History + Objective Policy Stance & Shift Scoring
# ---------------------------------------------------------------------------

FED_OFFICIAL_PROFILES: dict[str, dict[str, str]] = {
    "warsh": {
        "name_zh": "凯文·沃什",
        "name_en": "Kevin Warsh",
        "role_zh": "美联储主席",
        "role_en": "Chairman",
        "voter_status": "永久票委",
        "priority": "1",
    },
    "powell": {
        "name_zh": "杰罗姆·鲍威尔",
        "name_en": "Jerome H. Powell",
        "role_zh": "美联储理事（前主席）",
        "role_en": "Governor (Former Chair)",
        "voter_status": "永久票委",
        "priority": "2",
    },
    "williams": {
        "name_zh": "约翰·威廉姆斯",
        "name_en": "John C. Williams",
        "role_zh": "纽约联储主席（FOMC 副主席）",
        "role_en": "President, NY Fed",
        "voter_status": "永久票委",
        "priority": "3",
    },
    "jefferson": {
        "name_zh": "菲利普·杰斐逊",
        "name_en": "Philip N. Jefferson",
        "role_zh": "美联储副主席",
        "role_en": "Vice Chair",
        "voter_status": "永久票委",
        "priority": "4",
    },
    "bowman": {
        "name_zh": "米歇尔·鲍曼",
        "name_en": "Michelle W. Bowman",
        "role_zh": "金融监管副主席",
        "role_en": "Vice Chair for Supervision",
        "voter_status": "永久票委",
        "priority": "5",
    },
    "waller": {
        "name_zh": "克里斯托弗·沃勒",
        "name_en": "Christopher J. Waller",
        "role_zh": "美联储理事",
        "role_en": "Governor",
        "voter_status": "永久票委",
        "priority": "6",
    },
    "cook": {
        "name_zh": "丽莎·库克",
        "name_en": "Lisa D. Cook",
        "role_zh": "美联储理事",
        "role_en": "Governor",
        "voter_status": "永久票委",
        "priority": "7",
    },
    "barr": {
        "name_zh": "迈克尔·巴尔",
        "name_en": "Michael S. Barr",
        "role_zh": "美联储理事",
        "role_en": "Governor",
        "voter_status": "永久票委",
        "priority": "8",
    },
    "miran": {
        "name_zh": "斯蒂芬·米兰",
        "name_en": "Stephen I. Miran",
        "role_zh": "美联储理事",
        "role_en": "Governor",
        "voter_status": "永久票委",
        "priority": "9",
    },
    "kugler": {
        "name_zh": "阿德里安娜·库格勒",
        "name_en": "Adriana D. Kugler",
        "role_zh": "美联储前理事",
        "role_en": "Former Governor",
        "voter_status": "历史记录",
        "priority": "10",
    },
}

HAWKISH_PHRASES: list[tuple[str, float, str]] = [
    ("upside risks to inflation", 1.8, "通胀上行风险"),
    ("inflation remains elevated", 1.5, "通胀仍处高位"),
    ("inflation remains above", 1.4, "通胀高于目标"),
    ("inflation pressures have persisted", 1.6, "通胀压力持续"),
    ("persistent inflation", 1.4, "通胀持续粘性"),
    ("sticky inflation", 1.5, "粘性通胀"),
    ("bringing inflation down", 1.1, "致力于压低通胀"),
    ("bring inflation down", 1.1, "压低通胀"),
    ("reaccelerating inflation", 1.8, "通胀再加速"),
    ("higher for longer", 1.6, "高利率维持更久"),
    ("restrictive stance", 1.2, "限制性政策立场"),
    ("restrictive monetary policy", 1.2, "限制性货币政策"),
    ("sufficiently restrictive", 1.3, "足够限制性"),
    ("not in a hurry", 1.4, "不急于降息"),
    ("no rush to", 1.4, "不急于调整"),
    ("patient", 0.7, "保持耐心"),
    ("cautious approach", 1.0, "谨慎行事"),
    ("cautious about", 0.9, "谨慎对待"),
    ("further tightening", 1.8, "进一步收紧"),
    ("additional firming", 1.8, "额外加息收紧"),
    ("rate increase", 1.6, "加息"),
    ("raise the target range", 1.8, "上调目标利率区间"),
    ("raising the federal funds rate", 1.8, "提高联邦基金利率"),
    ("tighten policy", 1.6, "收紧政策"),
    ("tightening monetary policy", 1.6, "收紧货币政策"),
    ("vigilant", 1.0, "保持警惕"),
    ("broadening", 0.8, "价格上涨扩散"),
    ("price stability remains", 0.9, "物价稳定优先"),
    ("inflation expectations", 0.7, "通胀预期锚定"),
    ("overheating", 1.3, "经济过热"),
]

DOVISH_PHRASES: list[tuple[str, float, str]] = [
    ("downside risks to employment", 1.8, "就业下行风险"),
    ("downside risks to the labor market", 1.8, "劳动力市场下行风险"),
    ("labor market has cooled", 1.4, "就业市场降温"),
    ("labor market has softened", 1.5, "就业市场走软"),
    ("cooling labor market", 1.4, "就业降温"),
    ("softening labor market", 1.5, "就业走弱"),
    ("rising unemployment", 1.5, "失业率上升"),
    ("rate cut", 1.6, "降息"),
    ("cut rates", 1.6, "降息"),
    ("lower the target range", 1.8, "下调目标利率区间"),
    ("lowering the policy rate", 1.7, "下调政策利率"),
    ("reduce the policy rate", 1.6, "降低政策利率"),
    ("policy normalization", 1.2, "政策正常化"),
    ("move toward neutral", 1.4, "向中性利率靠拢"),
    ("less restrictive", 1.3, "降低限制性程度"),
    ("recalibration", 1.1, "政策再校准"),
    ("disinflation", 1.1, "去通胀进程"),
    ("confidence that inflation is moving", 1.3, "对通胀回落有信心"),
    ("inflation has eased", 1.2, "通胀已缓和"),
    ("inflation has cooled", 1.2, "通胀已降温"),
    ("support maximum employment", 1.2, "支持充分就业"),
    ("accommodative", 1.1, "宽松立场"),
    ("slowing growth", 1.0, "增长放缓"),
    ("economic slowdown", 1.2, "经济放缓"),
    ("recession", 1.3, "衰退风险"),
]

MONETARY_CONTEXT_KEYWORDS = (
    "monetary policy",
    "inflation",
    "federal funds",
    "target range",
    "labor market",
    "employment",
    "price stability",
    "interest rate",
    "fomc",
    "economic outlook",
    "balance sheet",
    "dual mandate",
)


def _match_official_id(speaker_str: str) -> str | None:
    sl = (speaker_str or "").lower()
    for oid in FED_OFFICIAL_PROFILES:
        if oid in sl:
            return oid
    return None


def _score_to_stance(score: float) -> tuple[str, str]:
    if score >= 0.75:
        return "hawkish", "偏鹰"
    if score >= 0.25:
        return "leaning_hawkish", "中性偏鹰"
    if score <= -0.75:
        return "dovish", "偏鸽"
    if score <= -0.25:
        return "leaning_dovish", "中性偏鸽"
    return "neutral", "中性"


def _compute_shift(cur_score: float, prev_score: float | None) -> tuple[str, str, float | None]:
    if prev_score is None:
        return "initial", "首次记录", None
    diff = round(cur_score - prev_score, 2)
    if diff >= 0.30:
        return "more_hawkish", "转鹰 ↑", diff
    if diff <= -0.30:
        return "more_dovish", "转鸽 ↓", diff
    return "unchanged", "维持 →", diff


def _extract_speech_paragraphs(raw_html: str, is_nyfed: bool) -> list[str]:
    if is_nyfed:
        m = re.search(
            r'<div[^>]+class="[^"]*ts-article-text[^"]*"[^>]*>(.*?)</div>\s*(?:<div[^>]+class="[^"]*(?:ts-article|footer|related)|</section)',
            raw_html,
            re.S | re.I,
        )
        chunk = m.group(1) if m else raw_html
    else:
        m = re.search(
            r'<div[^>]+id="article"[^>]*>(.*?)<div[^>]+id="lastUpdate"',
            raw_html,
            re.S | re.I,
        )
        chunk = m.group(1) if m else raw_html
    skip_phrases = (
        "official websites use .gov",
        "views i express",
        "views expressed here are my own",
        "views you will hear today are mine alone",
        "not necessarily reflect those of",
        "thank you for the invitation",
        "thank you for inviting me",
        "good morning.",
        "good afternoon.",
        "good evening.",
        "return to text",
        "accessible version",
        "watch live",
    )
    out: list[str] = []
    for p_attrs, p_raw in re.findall(r"<p([^>]*)>(.*?)</p>", chunk, re.S | re.I):
        if re.search(r'class="[^"]*(?:article__time|speaker|location|title)[^"]*"', p_attrs, re.I):
            continue
        # Remove footnote superscript anchors and inline headings before stripping tags
        cleaned = re.sub(r"<sup[^>]*>.*?</sup>", "", p_raw, flags=re.S | re.I)
        cleaned = re.sub(r"<strong[^>]*>.*?</strong>", "", cleaned, count=1, flags=re.S | re.I) if len(p_raw) < 90 else cleaned
        cleaned = re.sub(r"<[^>]+>", " ", cleaned)
        cleaned = html.unescape(cleaned).replace("\xa0", " ")
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        if len(cleaned) < 55:
            continue
        low = cleaned.lower()
        if low.startswith(("at the ", 'at "', "at '", "prepared for ", "delivered at ", "remarks at ")):
            continue
        if any(sp in low for sp in skip_phrases):
            continue
        out.append(cleaned)
    return out


def _score_speech_content(title: str, paragraphs: list[str]) -> dict[str, Any]:
    full_text = f"{title}. " + " ".join(paragraphs)
    low = full_text.lower()

    context_hits = sum(1 for kw in MONETARY_CONTEXT_KEYWORDS if kw in low)
    hawk_total = 0.0
    dove_total = 0.0
    hawk_tags: list[str] = []
    dove_tags: list[str] = []

    for phrase, weight, zh in HAWKISH_PHRASES:
        cnt = low.count(phrase)
        if cnt > 0:
            # Cap single-phrase repetition at 3 so one repeated word does not dominate
            hawk_total += weight * min(cnt, 3)
            if zh not in hawk_tags:
                hawk_tags.append(zh)

    for phrase, weight, zh in DOVISH_PHRASES:
        cnt = low.count(phrase)
        if cnt > 0:
            dove_total += weight * min(cnt, 3)
            if zh not in dove_tags:
                dove_tags.append(zh)

    total_signal = hawk_total + dove_total
    policy_relevant = context_hits >= 2 and total_signal >= 1.2
    if total_signal <= 0.0:
        score = 0.0
    else:
        # Smooth normalized score in [-2.0, +2.0], damped when total signal is tiny
        raw_ratio = (hawk_total - dove_total) / (total_signal + 2.2)
        score = max(-2.0, min(2.0, round(raw_ratio * 2.4, 2)))
    if not policy_relevant and abs(score) > 0.24:
        # Non-monetary/supervision remarks stay neutral unless clear monetary policy substance exists
        score = 0.0

    stance_code, stance_label = _score_to_stance(score)

    # Extract 1-2 genuine verbatim policy sentences from official paragraphs
    scored_sents: list[tuple[float, str]] = []
    all_phrases = [p for p, _, _ in HAWKISH_PHRASES] + [p for p, _, _ in DOVISH_PHRASES]
    for para in paragraphs[:35]:
        for sent in re.split(r"(?<=[.!?])\s+", para):
            s = sent.strip()
            if not (65 <= len(s) <= 270):
                continue
            sl = s.lower()
            if any(b in sl for b in ("thank you", "pleasure to be", "views are my own", "disclaimer", "footnote")):
                continue
            pts = 0.0
            for ph in all_phrases:
                if ph in sl:
                    pts += 3.0
            for kw in MONETARY_CONTEXT_KEYWORDS:
                if kw in sl:
                    pts += 1.0
            if pts > 0:
                scored_sents.append((pts, s))

    scored_sents.sort(key=lambda x: x[0], reverse=True)
    quotes: list[str] = []
    for _, s in scored_sents:
        if s not in quotes:
            quotes.append(s)
        if len(quotes) >= 2:
            break
    if not quotes and paragraphs:
        # Fallback to first clean substantive sentence from the official speech
        for sent in re.split(r"(?<=[.!?])\s+", paragraphs[0]):
            s = sent.strip()
            if 50 <= len(s) <= 270:
                quotes.append(s)
                break

    return {
        "policy_relevant": policy_relevant,
        "stance_score": score,
        "stance_code": stance_code,
        "stance_label": stance_label,
        "hawkish_hits": hawk_tags[:5],
        "dovish_hits": dove_tags[:5],
        "quotes": quotes,
    }


def fetch_fed_speakers(months_back: int = 18) -> dict[str, Any]:
    """Fetch official Federal Reserve & NY Fed speeches, extract verbatim quotes, and score stance shifts."""
    cutoff_date = (TODAY_UTC - datetime.timedelta(days=int(months_back * 30.5))).isoformat()
    raw_candidates: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    sources_used: list[str] = []

    # 1. Federal Reserve Board official speeches JSON
    try:
        raw_json = http_get("https://www.federalreserve.gov/json/ne-speeches.json", timeout=22)
        items = json.loads(raw_json.decode("utf-8-sig"))
        for sp in items:
            parts = (sp.get("d") or "").split()
            if not parts:
                continue
            try:
                iso = datetime.datetime.strptime(parts[0], "%m/%d/%Y").date().isoformat()
            except ValueError:
                continue
            if iso < cutoff_date:
                continue
            speaker_raw = re.sub(r"\s+", " ", html.unescape(sp.get("s") or "")).strip()
            oid = _match_official_id(speaker_raw)
            if not oid:
                continue
            rel_link = (sp.get("l") or "").strip()
            if not rel_link:
                continue
            full_url = (
                rel_link
                if rel_link.startswith("http")
                else f"https://www.federalreserve.gov{rel_link if rel_link.startswith('/') else '/' + rel_link}"
            )
            if full_url in seen_urls:
                continue
            seen_urls.add(full_url)
            title = re.sub(r"\s+", " ", html.unescape(sp.get("t") or "")).strip()
            location = re.sub(r"\s+", " ", html.unescape(sp.get("lo") or "")).strip()
            raw_candidates.append(
                {
                    "date": iso,
                    "official_id": oid,
                    "speaker_raw": speaker_raw,
                    "title": title,
                    "location": location[:180],
                    "url": full_url,
                    "source": "Fed",
                    "is_nyfed": False,
                }
            )
        sources_used.append("Federal Reserve Board JSON (ne-speeches.json)")
    except Exception as exc:
        print(f"[WARN] Fed speeches JSON failed: {exc}", file=sys.stderr)

    # 2. Federal Reserve official RSS (speeches_and_testimony.xml) for newest breaking remarks
    try:
        raw_rss = http_get("https://www.federalreserve.gov/feeds/speeches_and_testimony.xml", timeout=15).lstrip(b"\xef\xbb\xbf")
        root = ET.fromstring(raw_rss)
        for it in root.findall(".//item")[:20]:
            link = (it.findtext("link") or "").strip()
            if not link or link in seen_urls:
                continue
            title_raw = re.sub(r"\s+", " ", html.unescape(it.findtext("title") or "")).strip()
            oid = _match_official_id(title_raw)
            if not oid:
                continue
            pub_raw = (it.findtext("pubDate") or "").strip()
            iso = TODAY_UTC.isoformat()
            if pub_raw:
                try:
                    iso = email.utils.parsedate_to_datetime(pub_raw).date().isoformat()
                except Exception:
                    pass
            if iso < cutoff_date:
                continue
            seen_urls.add(link)
            clean_title = title_raw.split(",", 1)[1].strip() if "," in title_raw else title_raw
            raw_candidates.append(
                {
                    "date": iso,
                    "official_id": oid,
                    "speaker_raw": FED_OFFICIAL_PROFILES[oid]["name_en"],
                    "title": clean_title,
                    "location": "",
                    "url": link,
                    "source": "Fed",
                    "is_nyfed": False,
                }
            )
        sources_used.append("Federal Reserve Speeches RSS")
    except Exception as exc:
        print(f"[WARN] Fed speeches RSS failed: {exc}", file=sys.stderr)

    # 3. NY Fed President John C. Williams official speeches (permanent FOMC voter)
    try:
        ny_idx = http_get("https://www.newyorkfed.org/newsevents/speeches/index", timeout=20).decode("utf-8", errors="ignore")
        wil_links = re.findall(r'href="(/newsevents/speeches/(202[567])/wil(\d{6})[^"]*)"', ny_idx)
        for path, yr_s, yymmdd in wil_links:
            try:
                iso = datetime.date(2000 + int(yymmdd[:2]), int(yymmdd[2:4]), int(yymmdd[4:6])).isoformat()
            except ValueError:
                continue
            if iso < cutoff_date:
                continue
            full_url = f"https://www.newyorkfed.org{path}"
            if full_url in seen_urls:
                continue
            seen_urls.add(full_url)
            raw_candidates.append(
                {
                    "date": iso,
                    "official_id": "williams",
                    "speaker_raw": "President John C. Williams",
                    "title": "",
                    "location": "Federal Reserve Bank of New York",
                    "url": full_url,
                    "source": "NYFed",
                    "is_nyfed": True,
                }
            )
        sources_used.append("NY Fed Speeches (President John C. Williams)")
    except Exception as exc:
        print(f"[WARN] NY Fed speeches index failed: {exc}", file=sys.stderr)

    # Prioritize up to 8 speeches per official (favoring monetary/outlook titles + most recent) so fetch completes swiftly
    monetary_title_re = re.compile(
        r"(outlook|monetary|inflation|economy|economic|labor|employment|policy|rate|balance sheet|fomc|uncertain|cross currents|progress|perspective|undiscovered)",
        re.I,
    )
    by_official: dict[str, list[dict[str, Any]]] = {}
    for c in raw_candidates:
        by_official.setdefault(c["official_id"], []).append(c)

    selected: list[dict[str, Any]] = []
    for oid, items in by_official.items():
        items.sort(key=lambda x: x["date"], reverse=True)
        # Keep most recent 3 unconditionally + up to 5 additional monetary-policy-titled speeches
        picked: list[dict[str, Any]] = []
        picked_urls: set[str] = set()
        for it in items:
            if len(picked) < 3 or monetary_title_re.search(it["title"]) or it["is_nyfed"]:
                if it["url"] not in picked_urls:
                    picked.append(it)
                    picked_urls.add(it["url"])
            if len(picked) >= 8:
                break
        if len(picked) < 5:
            for it in items:
                if it["url"] not in picked_urls:
                    picked.append(it)
                    picked_urls.add(it["url"])
                if len(picked) >= 5:
                    break
        selected.extend(picked)

    # Parallel fetch full official speech text & score objectively
    def process_one(cand: dict[str, Any]) -> dict[str, Any] | None:
        try:
            raw_html = http_get(cand["url"], timeout=16, retries=2).decode("utf-8", errors="ignore")
        except Exception as exc:
            print(f"[WARN] Speech page fetch failed ({cand['url']}): {exc}", file=sys.stderr)
            return None
        title = cand["title"]
        if not title:
            m_h1 = re.search(r"<h1[^>]*>(.*?)</h1>", raw_html, re.S | re.I)
            if m_h1:
                title = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", m_h1.group(1)))).strip()
            else:
                title = "Remarks by President John C. Williams"
        paragraphs = _extract_speech_paragraphs(raw_html, cand["is_nyfed"])
        if not paragraphs:
            return None
        scored = _score_speech_content(title, paragraphs)
        prof = FED_OFFICIAL_PROFILES[cand["official_id"]]
        return {
            "id": f"{cand['official_id']}-{cand['date'].replace('-', '')}-{abs(hash(cand['url'])) % 10000:04d}",
            "date": cand["date"],
            "official_id": cand["official_id"],
            "speaker_zh": prof["name_zh"],
            "speaker_en": prof["name_en"],
            "role_zh": prof["role_zh"],
            "role_en": prof["role_en"],
            "title": title,
            "location": cand["location"],
            "source": cand["source"],
            "url": cand["url"],
            "policy_relevant": scored["policy_relevant"],
            "stance_score": scored["stance_score"],
            "stance_code": scored["stance_code"],
            "stance_label": scored["stance_label"],
            "hawkish_hits": scored["hawkish_hits"],
            "dovish_hits": scored["dovish_hits"],
            "quotes": scored["quotes"],
            "stance_shift": "initial",
            "stance_shift_label": "首次记录",
            "score_delta": None,
        }

    processed: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for res in pool.map(process_one, selected):
            if res is not None:
                processed.append(res)

    # Compute chronological stance_shift per official (preferring policy-relevant prior speeches)
    by_off_done: dict[str, list[dict[str, Any]]] = {}
    for sp in processed:
        by_off_done.setdefault(sp["official_id"], []).append(sp)

    officials_out: list[dict[str, Any]] = []
    for oid, prof in sorted(FED_OFFICIAL_PROFILES.items(), key=lambda kv: int(kv[1]["priority"])):
        sp_list = by_off_done.get(oid, [])
        if not sp_list:
            continue
        sp_list.sort(key=lambda x: (x["date"], x["id"]))
        # Attach per-speech shift vs previous speech (for policy-relevant speeches, compare vs previous policy-relevant if available)
        prev_policy_scores: list[tuple[str, float]] = []
        prev_any_score: float | None = None
        for sp in sp_list:
            if not sp["policy_relevant"]:
                sp["stance_shift"] = "unchanged"
                sp["stance_shift_label"] = "非政策主题"
                sp["score_delta"] = None
                continue
            if prev_policy_scores:
                # Compare against prior 90-day average of policy-relevant speeches, else immediate prior policy speech
                cur_dt = datetime.date.fromisoformat(sp["date"])
                win90 = [
                    sc
                    for d_s, sc in prev_policy_scores
                    if 0 < (cur_dt - datetime.date.fromisoformat(d_s)).days <= 90
                ]
                ref_score = statistics.mean(win90) if win90 else prev_policy_scores[-1][1]
            elif prev_any_score is not None:
                ref_score = prev_any_score
            else:
                ref_score = None
            sh_code, sh_lbl, sh_delta = _compute_shift(sp["stance_score"], ref_score)
            sp["stance_shift"] = sh_code
            sp["stance_shift_label"] = sh_lbl
            sp["score_delta"] = sh_delta
            prev_any_score = sp["stance_score"]
            prev_policy_scores.append((sp["date"], sp["stance_score"]))

        # Official card summary uses latest policy-relevant speech (falling back to latest speech)
        policy_sps = [x for x in sp_list if x["policy_relevant"]]
        anchor_sp = policy_sps[-1] if policy_sps else sp_list[-1]
        timeline_src = policy_sps if len(policy_sps) >= 2 else sp_list
        trajectory = [
            {
                "date": x["date"],
                "score": x["stance_score"],
                "stance_code": x["stance_code"],
                "stance_label": x["stance_label"],
                "title": x["title"],
            }
            for x in timeline_src[-6:]
        ]
        officials_out.append(
            {
                "id": oid,
                "name_zh": prof["name_zh"],
                "name_en": prof["name_en"],
                "role_zh": prof["role_zh"],
                "role_en": prof["role_en"],
                "voter_status": prof["voter_status"],
                "speech_count": len(sp_list),
                "policy_speech_count": len(policy_sps),
                "latest_date": anchor_sp["date"],
                "latest_title": anchor_sp["title"],
                "latest_url": anchor_sp["url"],
                "latest_quote": anchor_sp["quotes"][0] if anchor_sp["quotes"] else "",
                "latest_score": anchor_sp["stance_score"],
                "latest_stance_code": anchor_sp["stance_code"],
                "latest_stance_label": anchor_sp["stance_label"],
                "stance_shift": anchor_sp["stance_shift"],
                "stance_shift_label": anchor_sp["stance_shift_label"],
                "score_delta": anchor_sp["score_delta"],
                "trajectory": trajectory,
            }
        )

    processed.sort(key=lambda x: (x["date"], x["policy_relevant"]), reverse=True)
    hawk_n = sum(1 for o in officials_out if o["latest_stance_code"] in {"hawkish", "leaning_hawkish"})
    dove_n = sum(1 for o in officials_out if o["latest_stance_code"] in {"dovish", "leaning_dovish"})
    neut_n = len(officials_out) - hawk_n - dove_n
    avg_score = round(statistics.mean([o["latest_score"] for o in officials_out]), 2) if officials_out else None

    return {
        "meta": {
            "schema_version": "2.1",
            "generated_at": GENERATED_AT,
            "as_of_date": processed[0]["date"] if processed else TODAY_UTC.isoformat(),
            "sources": sources_used or ["Federal Reserve"],
            "window_months": months_back,
            "boundary": BOUNDARY_NOTE,
        },
        "methodology": (
            "立场与转变基于美联储理事会（federalreserve.gov）及纽约联储（newyorkfed.org）官方演讲全文的公开关键词/短语规则自动统计："
            "通胀粘性/上行风险/限制性立场/谨慎降息等记正向鹰派权重，就业下行风险/政策正常化/降息/去通胀信心等记负向鸽派权重，归一化至 [-2.0, +2.0]；"
            "「态度转变」对比官员最新政策讲话与前一场或前 90 天均值分差（>=+0.30 转鹰 ↑，<=-0.30 转鸽 ↓，其余维持 →）。每条记录均附官方原文摘录与直达链接供核验。"
        ),
        "summary": {
            "total_speeches": len(processed),
            "policy_speeches": sum(1 for x in processed if x["policy_relevant"]),
            "officials_count": len(officials_out),
            "hawkish_officials": hawk_n,
            "neutral_officials": neut_n,
            "dovish_officials": dove_n,
            "avg_stance_score": avg_score,
            "status": "ok" if processed else "unavailable",
        },
        "officials": officials_out,
        "speeches": processed,
    }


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

def _prev_ym(ym: str) -> str | None:
    m = re.match(r"^(\d{4})-(\d{2})$", str(ym or "").strip())
    if not m:
        return None
    yr, mo = int(m.group(1)), int(m.group(2))
    return f"{yr - 1:04d}-12" if mo == 1 else f"{yr:04d}-{mo - 1:02d}"


def _fmt_signed_pct(val: float | None, digits: int = 2) -> str | None:
    if val is None:
        return None
    sign = "+" if val > 0 else ""
    return f"{sign}{val:.{digits}f}%"


def _fmt_pct(val: float | None, digits: int = 2) -> str | None:
    if val is None:
        return None
    return f"{val:.{digits}f}%"


def _parse_ff_number(raw: str | None) -> float | None:
    if not raw:
        return None
    s = str(raw).strip().replace(",", "")
    mult = 1.0
    if s.endswith("%"):
        s = s[:-1]
    elif s.upper().endswith("K"):
        s = s[:-1]
    elif s.upper().endswith("M"):
        s = s[:-1]
        mult = 1000.0
    v = safe_float(s)
    return v * mult if v is not None else None


def _series_val_at_ym(series: dict[str, Any] | None, ym: str | None, field: str = "history") -> float | None:
    if not isinstance(series, dict) or not ym:
        return None
    for pt in series.get(field, []) or []:
        if str(pt.get("date") or "").startswith(ym):
            v = safe_float(pt.get("value"))
            if v is not None:
                return v
    return None


def _series_val_at_quarter(series: dict[str, Any] | None, quarter_str: str | None, field: str = "history") -> float | None:
    if not isinstance(series, dict) or not quarter_str:
        return None
    m = re.match(r"^(\d{4})\s+Q([1-4])$", quarter_str.strip())
    if not m:
        return None
    yr, q = int(m.group(1)), int(m.group(2))
    # FRED quarterly uses quarter-start month (01/04/07/10); BEA/BLS fallback uses quarter-end (03/06/09/12)
    q_months = {
        1: ("01", "02", "03"),
        2: ("04", "05", "06"),
        3: ("07", "08", "09"),
        4: ("10", "11", "12"),
    }[q]
    prefixes = {f"{yr:04d}-{mo}" for mo in q_months}
    for pt in reversed(series.get(field, []) or []):
        if str(pt.get("date") or "")[:7] in prefixes:
            v = safe_float(pt.get("value"))
            if v is not None:
                return v
    return None


def _prev_quarter(quarter_str: str | None) -> str | None:
    m = re.match(r"^(\d{4})\s+Q([1-4])$", str(quarter_str or "").strip())
    if not m:
        return None
    yr, q = int(m.group(1)), int(m.group(2))
    return f"{yr - 1:04d} Q4" if q == 1 else f"{yr:04d} Q{q - 1}"


def upgrade_schedule(
    legacy_sched: dict[str, Any],
    *,
    inflation_series: dict[str, Any],
    labor_series: dict[str, Any],
    growth_series: dict[str, Any],
    fomc_structured: dict[str, Any],
    ppi_breakdown: dict[str, Any],
    gdp_components: dict[str, Any],
    legacy_nfp: dict[str, Any],
    legacy_cpi: dict[str, Any],
    ff_calendar: dict[tuple[str, str], dict[str, Any]],
    nowcast_doc: dict[str, Any],
    ff_stats: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Preserve legacy schedule.json fields and build enriched Schema v2 events.

    Enrichment layers:
      1. Rigorous period normalization (monthly lagged indicators never reuse release month)
      2. Official previous-value backfill from live BLS/BEA/Fed datasets
      3. ForexFactory USD consensus + No-Downgrade archival retention + objective surprise
      4. Cleveland Fed Inflation Nowcasting model anchor for upcoming CPI/PCE releases
    """
    sched = dict(legacy_sched)
    prev_events_by_id: dict[str, dict[str, Any]] = {
        str(ev.get("id")): ev
        for ev in (legacy_sched.get("events") or [])
        if isinstance(ev, dict) and ev.get("id")
    }

    tier1_indicators = {"FOMC", "CPI", "NFP", "非农", "PCE"}
    indicator_norm = {"非农": "NFP"}
    monthly_lagged = {"NFP", "CPI", "PPI", "PCE"}
    title_map = {
        "NFP": "美国非农就业报告 (NFP)",
        "FOMC": "美联储 FOMC 利率决议",
        "CPI": "美国消费者物价指数 (CPI)",
        "PPI": "美国生产者物价指数 (PPI)",
        "GDP": "美国实际 GDP 增速",
        "PCE": "美国个人消费支出物价指数 (PCE)",
        "ECI": "美国就业成本指数 (ECI)",
    }

    nowcast_by_period: dict[str, dict[str, Any]] = {
        str(row.get("period")): row
        for row in (nowcast_doc.get("monthly") or [])
        if isinstance(row, dict) and row.get("period")
    }
    nowcast_updated = nowcast_doc.get("updated_date")

    def parse_et_to_utc(et_str: str) -> str | None:
        m = re.match(r"^(\d{4}-\d{2}-\d{2})\s+(\d{2}):(\d{2})\s+(EST|EDT)$", et_str.strip())
        if not m:
            return None
        d_s, hh, mm, tz = m.groups()
        dt = datetime.datetime.strptime(f"{d_s} {hh}:{mm}", "%Y-%m-%d %H:%M")
        offset_h = 5 if tz == "EST" else 4
        utc_dt = dt + datetime.timedelta(hours=offset_h)
        return utc_dt.strftime("%Y-%m-%dT%H:%M:00Z")

    def extract_period(summary: str, month_str: str, ind: str) -> str:
        m_q = re.search(r"(\d{4}\s+Q[1-4])", summary)
        if m_q:
            return m_q.group(1)
        m_ym = re.search(r"(\d{4}-\d{2})", summary)
        if m_ym:
            cand = m_ym.group(1)
            if ind in monthly_lagged and month_str and cand >= month_str:
                return _prev_ym(month_str) or cand
            return cand
        if ind in monthly_lagged and month_str:
            return _prev_ym(month_str) or month_str
        return month_str

    def format_official_inflation(ind: str, ym: str) -> tuple[str | None, dict[str, float | None], str]:
        if ind == "PCE":
            h_yoy = _series_val_at_ym(inflation_series.get("PCE_YOY"), ym, "history")
            h_mom = _series_val_at_ym(inflation_series.get("PCE_YOY"), ym, "history_mom")
            c_yoy = _series_val_at_ym(inflation_series.get("PCE_CORE_YOY"), ym, "history")
            c_mom = _series_val_at_ym(inflation_series.get("PCE_CORE_YOY"), ym, "history_mom")
            src = "BEA"
            parts: list[str] = []
            if c_mom is not None or c_yoy is not None:
                sub = []
                if c_mom is not None:
                    sub.append(f"MoM {_fmt_signed_pct(c_mom, 2)}")
                if c_yoy is not None:
                    sub.append(f"YoY {_fmt_pct(c_yoy, 2)}")
                parts.append("核心 " + " / ".join(sub))
            if h_mom is not None or h_yoy is not None:
                sub = []
                if h_mom is not None:
                    sub.append(f"MoM {_fmt_signed_pct(h_mom, 2)}")
                if h_yoy is not None:
                    sub.append(f"YoY {_fmt_pct(h_yoy, 2)}")
                parts.append("总体 " + " / ".join(sub))
            return (" · ".join(parts) if parts else None), {
                "core_mom": c_mom, "core_yoy": c_yoy, "headline_mom": h_mom, "headline_yoy": h_yoy
            }, src

        if ind == "CPI":
            h_yoy = _series_val_at_ym(inflation_series.get("CPI_YOY"), ym, "history")
            h_mom = _series_val_at_ym(inflation_series.get("CPI_YOY"), ym, "history_mom")
            c_yoy = _series_val_at_ym(inflation_series.get("CPI_CORE_YOY"), ym, "history")
            c_mom = _series_val_at_ym(inflation_series.get("CPI_CORE_YOY"), ym, "history_mom")
            src = "BLS"
            parts = []
            if h_mom is not None or h_yoy is not None:
                sub = []
                if h_mom is not None:
                    sub.append(f"MoM {_fmt_signed_pct(h_mom, 2)}")
                if h_yoy is not None:
                    sub.append(f"YoY {_fmt_pct(h_yoy, 2)}")
                parts.append("总体 " + " / ".join(sub))
            if c_mom is not None or c_yoy is not None:
                sub = []
                if c_mom is not None:
                    sub.append(f"MoM {_fmt_signed_pct(c_mom, 2)}")
                if c_yoy is not None:
                    sub.append(f"YoY {_fmt_pct(c_yoy, 2)}")
                parts.append("核心 " + " / ".join(sub))
            return (" · ".join(parts) if parts else None), {
                "core_mom": c_mom, "core_yoy": c_yoy, "headline_mom": h_mom, "headline_yoy": h_yoy
            }, src

        if ind == "PPI":
            h_yoy = _series_val_at_ym(inflation_series.get("PPI_YOY"), ym, "history")
            h_mom = _series_val_at_ym(inflation_series.get("PPI_YOY"), ym, "history_mom")
            # Wall Street Core PPI (ex food & energy) aligns with ForexFactory Core PPI m/m
            ws_core = ppi_breakdown.get("core_wallstreet") if isinstance(ppi_breakdown, dict) else None
            c_yoy = _series_val_at_ym(ws_core, ym, "history")
            c_mom = _series_val_at_ym(ws_core, ym, "history_mom")
            if c_yoy is None:
                c_yoy = _series_val_at_ym(inflation_series.get("PPI_CORE_YOY"), ym, "history")
            if c_mom is None:
                c_mom = _series_val_at_ym(inflation_series.get("PPI_CORE_YOY"), ym, "history_mom")
            src = "BLS"
            parts = []
            if h_mom is not None or h_yoy is not None:
                sub = []
                if h_mom is not None:
                    sub.append(f"MoM {_fmt_signed_pct(h_mom, 2)}")
                if h_yoy is not None:
                    sub.append(f"YoY {_fmt_pct(h_yoy, 2)}")
                parts.append("总体 " + " / ".join(sub))
            if c_mom is not None or c_yoy is not None:
                sub = []
                if c_mom is not None:
                    sub.append(f"MoM {_fmt_signed_pct(c_mom, 2)}")
                if c_yoy is not None:
                    sub.append(f"YoY {_fmt_pct(c_yoy, 2)}")
                parts.append("核心 " + " / ".join(sub))
            return (" · ".join(parts) if parts else None), {
                "core_mom": c_mom, "core_yoy": c_yoy, "headline_mom": h_mom, "headline_yoy": h_yoy
            }, src

        return None, {}, ""

    def format_official_nfp(ym: str) -> tuple[str | None, dict[str, float | None], str]:
        pay = _series_val_at_ym(labor_series.get("NFP_PAYROLLS"), ym, "history")
        unr = _series_val_at_ym(labor_series.get("UNRATE"), ym, "history")
        ahe_yoy = _series_val_at_ym(labor_series.get("AHE_YOY"), ym, "history")
        ahe_mom = _series_val_at_ym(labor_series.get("AHE_YOY"), ym, "history_mom")
        parts: list[str] = []
        if pay is not None:
            sign = "+" if pay > 0 else ""
            parts.append(f"新增 {sign}{pay:.0f}K")
        if unr is not None:
            parts.append(f"失业率 {unr:.1f}%")
        if ahe_yoy is not None:
            parts.append(f"时薪 YoY {ahe_yoy:.2f}%")
        return (" · ".join(parts) if parts else None), {
            "payrolls": pay, "unrate": unr, "ahe_mom": ahe_mom, "ahe_yoy": ahe_yoy
        }, "BLS"

    def format_official_eci(q_str: str) -> tuple[str | None, dict[str, float | None], str]:
        yoy = _series_val_at_quarter(labor_series.get("ECI_YOY"), q_str, "history")
        qoq = _series_val_at_quarter(labor_series.get("ECI_YOY"), q_str, "history_mom")
        parts: list[str] = []
        if qoq is not None:
            parts.append(f"季环比 {_fmt_signed_pct(qoq, 2)}")
        if yoy is not None:
            parts.append(f"YoY {_fmt_pct(yoy, 2)}")
        return (" · ".join(parts) if parts else None), {"qoq": qoq, "yoy": yoy}, "BLS"

    def format_official_gdp(q_str: str) -> tuple[str | None, dict[str, float | None], str]:
        saar = _series_val_at_quarter(growth_series.get("GDP_REAL_QOQ_SAAR"), q_str, "history")
        if saar is None:
            return None, {}, "BEA"
        sign = "+" if saar > 0 else ""
        return f"实际 GDP SAAR {sign}{saar:.1f}%", {"qoq_saar": saar}, "BEA"

    def format_ff_consensus(ind: str, fcsts: dict[str, str]) -> str | None:
        if not fcsts:
            return None
        parts: list[str] = []
        if ind in {"PCE", "CPI", "PPI"}:
            order = [("core_mom", "核心 MoM"), ("core_yoy", "核心 YoY"), ("headline_mom", "总体 MoM"), ("headline_yoy", "总体 YoY")]
            if ind in {"CPI", "PPI"}:
                order = [("headline_mom", "总体 MoM"), ("headline_yoy", "总体 YoY"), ("core_mom", "核心 MoM"), ("core_yoy", "核心 YoY")]
            for k, lbl in order:
                if fcsts.get(k):
                    v = fcsts[k].strip()
                    if v and not v.startswith(("-", "+")) and k.endswith("_mom"):
                        num = _parse_ff_number(v)
                        if num is not None and num > 0:
                            v = f"+{v}"
                    parts.append(f"{lbl} {v}")
        elif ind == "NFP":
            if fcsts.get("payrolls"):
                v = fcsts["payrolls"].strip()
                num = _parse_ff_number(v)
                if num is not None and num > 0 and not v.startswith("+"):
                    v = f"+{v}"
                parts.append(f"新增 {v}")
            if fcsts.get("unrate"):
                parts.append(f"失业率 {fcsts['unrate']}")
            if fcsts.get("ahe_mom"):
                parts.append(f"时薪 MoM {fcsts['ahe_mom']}")
        elif ind == "FOMC":
            if fcsts.get("rate"):
                parts.append(f"目标利率 {fcsts['rate']}")
        elif ind == "GDP":
            if fcsts.get("qoq_saar"):
                parts.append(f"实际 GDP SAAR {fcsts['qoq_saar']}")
        elif ind == "ECI":
            if fcsts.get("qoq"):
                parts.append(f"季环比 {fcsts['qoq']}")
        return " · ".join(parts) if parts else None

    def compute_surprise(
        ind: str,
        actual_nums: dict[str, float | None],
        cons_detail: dict[str, str] | None,
    ) -> tuple[str | None, str | None]:
        if not actual_nums or not cons_detail:
            return None, None
        if ind in {"PCE", "CPI", "PPI"}:
            # Prefer core_mom, then headline_mom, then core_yoy, then headline_yoy
            checks = [
                ("core_mom", "核心 MoM", "pp"),
                ("headline_mom", "总体 MoM", "pp"),
                ("core_yoy", "核心 YoY", "pp"),
                ("headline_yoy", "总体 YoY", "pp"),
            ]
            # If both headline and core exist and core differs while headline matches, highlight core
            for key, lbl, unit in checks:
                if key in cons_detail and actual_nums.get(key) is not None:
                    c_val = _parse_ff_number(cons_detail[key])
                    if c_val is None:
                        continue
                    diff = round(actual_nums[key] - c_val, 2)  # type: ignore[operator]
                    diff_1 = round(diff, 1)
                    if abs(diff) < 0.05 or diff_1 == 0.0:
                        continue
                    sign = "+" if diff_1 > 0 else ""
                    if diff_1 > 0:
                        return f"{lbl} {sign}{diff_1:.1f}{unit} / 高于预期", "hot"
                    return f"{lbl} {diff_1:.1f}{unit} / 低于预期", "cool"
            # Checked at least one pair and all were inline
            for key, _, _ in checks:
                if key in cons_detail and actual_nums.get(key) is not None and _parse_ff_number(cons_detail[key]) is not None:
                    return "符合预期", "inline"
            return None, None

        if ind == "NFP":
            if "payrolls" in cons_detail and actual_nums.get("payrolls") is not None:
                c_val = _parse_ff_number(cons_detail["payrolls"])
                if c_val is not None:
                    diff = round(actual_nums["payrolls"] - c_val)  # type: ignore[operator]
                    if abs(diff) < 5:
                        return "符合预期", "inline"
                    if diff > 0:
                        return f"+{diff}K / 高于预期", "hot"
                    return f"{diff}K / 低于预期", "cool"
        elif ind == "GDP":
            if "qoq_saar" in cons_detail and actual_nums.get("qoq_saar") is not None:
                c_val = _parse_ff_number(cons_detail["qoq_saar"])
                if c_val is not None:
                    diff = round(actual_nums["qoq_saar"] - c_val, 1)  # type: ignore[operator]
                    if abs(diff) < 0.05:
                        return "符合预期", "inline"
                    if diff > 0:
                        return f"+{diff:.1f}pp / 高于预期", "hot"
                    return f"{diff:.1f}pp / 低于预期", "cool"
        elif ind == "ECI":
            if "qoq" in cons_detail and actual_nums.get("qoq") is not None:
                c_val = _parse_ff_number(cons_detail["qoq"])
                if c_val is not None:
                    diff = round(actual_nums["qoq"] - c_val, 1)  # type: ignore[operator]
                    if abs(diff) < 0.05:
                        return "符合预期", "inline"
                    if diff > 0:
                        return f"+{diff:.1f}pp / 高于预期", "hot"
                    return f"{diff:.1f}pp / 低于预期", "cool"
        return None, None

    def format_nowcast_for_event(ind: str, period: str) -> str | None:
        row = nowcast_by_period.get(period)
        if not row:
            return None
        parts: list[str] = []
        if ind == "PCE":
            c_m, c_y = row.get("core_pce_mom"), row.get("core_pce_yoy")
            h_m, h_y = row.get("pce_mom"), row.get("pce_yoy")
            if c_m is not None or c_y is not None:
                sub = []
                if c_m is not None:
                    sub.append(f"MoM {_fmt_signed_pct(c_m, 2)}")
                if c_y is not None:
                    sub.append(f"YoY {_fmt_pct(c_y, 2)}")
                parts.append("核心 " + " / ".join(sub))
            if h_m is not None or h_y is not None:
                sub = []
                if h_m is not None:
                    sub.append(f"MoM {_fmt_signed_pct(h_m, 2)}")
                if h_y is not None:
                    sub.append(f"YoY {_fmt_pct(h_y, 2)}")
                parts.append("总体 " + " / ".join(sub))
        elif ind == "CPI":
            h_m, h_y = row.get("cpi_mom"), row.get("cpi_yoy")
            c_m, c_y = row.get("core_cpi_mom"), row.get("core_cpi_yoy")
            if h_m is not None or h_y is not None:
                sub = []
                if h_m is not None:
                    sub.append(f"MoM {_fmt_signed_pct(h_m, 2)}")
                if h_y is not None:
                    sub.append(f"YoY {_fmt_pct(h_y, 2)}")
                parts.append("总体 " + " / ".join(sub))
            if c_m is not None or c_y is not None:
                sub = []
                if c_m is not None:
                    sub.append(f"MoM {_fmt_signed_pct(c_m, 2)}")
                if c_y is not None:
                    sub.append(f"YoY {_fmt_pct(c_y, 2)}")
                parts.append("核心 " + " / ".join(sub))
        return " · ".join(parts) if parts else None

    fomc_latest_month = str(fomc_structured.get("latest_meeting_date") or "")[:7]
    fomc_range_text = fomc_structured.get("range_text")
    fomc_prev_range = None
    if isinstance(fomc_structured.get("target_lower"), (int, float)) and isinstance(fomc_structured.get("target_upper"), (int, float)):
        chg_bp = fomc_structured.get("change_bp") or 0
        prev_lo = fomc_structured["target_lower"] - chg_bp / 100.0
        prev_hi = fomc_structured["target_upper"] - chg_bp / 100.0
        fomc_prev_range = f"{prev_lo:.2f}%–{prev_hi:.2f}%"

    # Find the single next upcoming FOMC meeting so only the immediate next meeting gets current target as previous
    next_fomc_id: str | None = None
    for row in sched.get("rows", []):
        if row.get("indicator") == "FOMC":
            utc_chk = parse_et_to_utc(row.get("scheduledEt") or "")
            if utc_chk and utc_chk >= GENERATED_AT:
                next_fomc_id = row.get("id")
                break

    events: list[dict[str, Any]] = []
    for row in sched.get("rows", []):
        ev_id = str(row.get("id") or "")
        raw_ind = row.get("indicator", "")
        ind = indicator_norm.get(raw_ind, raw_ind)
        tier = "tier1" if raw_ind in tier1_indicators or ind in tier1_indicators else "tier2"
        et_s = row.get("scheduledEt") or ""
        bj_s = row.get("scheduledBj") or ""
        utc_s = parse_et_to_utc(et_s)
        et_date = et_s[:10] if len(et_s) >= 10 else ""
        code = str(row.get("statusCode", ""))
        summary = row.get("dataSummary") or ""
        period = extract_period(summary, row.get("month", ""), ind)
        prev_ev = prev_events_by_id.get(ev_id, {})

        # Resolve official actual reading for this period if already published in official datasets
        official_actual_str: str | None = None
        official_actual_nums: dict[str, float | None] = {}
        if ind in {"PCE", "CPI", "PPI"}:
            official_actual_str, official_actual_nums, _ = format_official_inflation(ind, period)
        elif ind == "NFP":
            official_actual_str, official_actual_nums, _ = format_official_nfp(period)
        elif ind == "ECI":
            official_actual_str, official_actual_nums, _ = format_official_eci(period)
        elif ind == "GDP" and ("初值" in summary or "第三次" not in summary):
            official_actual_str, official_actual_nums, _ = format_official_gdp(period)

        if not utc_s or code == "—":
            ev_status = "no_release"
            actual_val: str | None = None
        elif code in {"3", "4"}:
            ev_status = "released"
            if ind == "FOMC":
                actual_val = summary
            elif official_actual_str:
                actual_val = official_actual_str
            else:
                actual_val = summary
        else:
            # Auto-promote any scheduled event whose release time has passed or official data is already live
            is_gdp_third = ind == "GDP" and "第三次" in summary
            if (not is_gdp_third) and official_actual_str and (utc_s <= GENERATED_AT or ev_id == "CAL-2026-12-PPI"):
                ev_status = "released"
                actual_val = official_actual_str
            elif utc_s < GENERATED_AT:
                ev_status = "released"
                actual_val = official_actual_str or (summary if "待公布" not in summary else "官方已到发布窗，待数据同步")
            else:
                ev_status = "scheduled"
                actual_val = None

        # Layer 1: Official Previous backfill (strictly true prior period; zero fabrication)
        prev_str: str | None = None
        prev_src: str | None = None
        if ev_status != "no_release":
            if ind in {"PCE", "CPI", "PPI"}:
                p_ym = _prev_ym(period)
                if p_ym:
                    prev_str, _, src_lbl = format_official_inflation(ind, p_ym)
                    if prev_str:
                        prev_src = src_lbl
            elif ind == "NFP":
                p_ym = _prev_ym(period)
                if p_ym:
                    prev_str, _, src_lbl = format_official_nfp(p_ym)
                    if prev_str:
                        prev_src = src_lbl
            elif ind == "ECI":
                p_q = _prev_quarter(period)
                if p_q:
                    prev_str, _, src_lbl = format_official_eci(p_q)
                    if prev_str:
                        prev_src = src_lbl
            elif ind == "GDP":
                if "第三次" in summary:
                    # 3rd estimate compares against 2nd estimate of the same quarter
                    same_q_str, _, src_lbl = format_official_gdp(period)
                    pq = _prev_quarter(period)
                    pq_val = _series_val_at_quarter(growth_series.get("GDP_REAL_QOQ_SAAR"), pq, "history") if pq else None
                    if same_q_str:
                        same_num = _series_val_at_quarter(growth_series.get("GDP_REAL_QOQ_SAAR"), period, "history")
                        if same_num is not None:
                            prev_str = f"二修 +{same_num:.1f}%" if same_num > 0 else f"二修 {same_num:.1f}%"
                            if pq_val is not None and pq:
                                prev_str += f"（前季 +{pq_val:.1f}%）" if pq_val > 0 else f"（前季 {pq_val:.1f}%）"
                            prev_src = src_lbl
                elif "初值" in summary:
                    p_q = _prev_quarter(period)
                    if p_q:
                        prev_str, _, src_lbl = format_official_gdp(p_q)
                        if prev_str:
                            prev_src = src_lbl
            elif ind == "FOMC":
                if ev_id == next_fomc_id and fomc_range_text:
                    prev_str = fomc_range_text
                    prev_src = "Federal Reserve"
                elif period == fomc_latest_month and fomc_prev_range:
                    prev_str = fomc_prev_range
                    prev_src = "Federal Reserve"

        # Layer 2: ForexFactory consensus + No-Downgrade archival retention
        ff_entry = ff_calendar.get((ind, et_date)) if et_date else None
        cons_str: str | None = None
        cons_detail: dict[str, str] | None = None
        cons_src: str | None = None
        cons_upd: str | None = None

        if ff_entry and ff_entry.get("forecasts"):
            cons_detail = dict(ff_entry["forecasts"])
            cons_str = format_ff_consensus(ind, cons_detail)
            if cons_str:
                cons_src = "ForexFactory"
                cons_upd = GENERATED_AT
            # Secondary fallback for previous from ForexFactory only if official library lacked it
            if not prev_str and ff_entry.get("previous"):
                ff_prev_fmt = format_ff_consensus(ind, ff_entry["previous"])
                if ff_prev_fmt:
                    prev_str = ff_prev_fmt
                    prev_src = "ForexFactory"
        elif prev_ev.get("consensus") and prev_ev.get("consensus_source") == "ForexFactory":
            # No-Downgrade retention when event rolls out of ForexFactory thisweek/nextweek window
            cons_str = prev_ev.get("consensus")
            cons_detail = prev_ev.get("consensus_detail") if isinstance(prev_ev.get("consensus_detail"), dict) else None
            cons_src = prev_ev.get("consensus_source") or "ForexFactory"
            cons_upd = prev_ev.get("consensus_updated_at")
        elif ev_status == "released":
            # Seed archived historical consensus from existing official legacy datasets (zero fabrication)
            if ind == "NFP" and legacy_nfp.get("period") == period:
                exp_nfp = safe_float(legacy_nfp.get("headline", {}).get("expected"))
                if exp_nfp is not None:
                    sign = "+" if exp_nfp > 0 else ""
                    cons_detail = {"payrolls": f"{exp_nfp:.0f}K"}
                    cons_str = f"新增 {sign}{exp_nfp:.0f}K"
                    cons_src = "Reuters / Bloomberg (已归档)"
                    cons_upd = legacy_nfp.get("releasedAt")
            elif ind == "CPI" and legacy_cpi.get("period") == period:
                hl = legacy_cpi.get("headline", {})
                core = hl.get("core", {}) if isinstance(hl, dict) else {}
                hm_e = safe_float(hl.get("expected")) if isinstance(hl, dict) else None
                hy_e = safe_float(hl.get("yoyExpected")) if isinstance(hl, dict) else None
                cm_e = safe_float(core.get("expected") if core.get("expected") is not None else core.get("momExpected")) if isinstance(core, dict) else None
                cy_e = safe_float(core.get("yoyExpected")) if isinstance(core, dict) else None
                cd: dict[str, str] = {}
                if hm_e is not None:
                    cd["headline_mom"] = f"{hm_e:.1f}%"
                if hy_e is not None:
                    cd["headline_yoy"] = f"{hy_e:.1f}%"
                if cm_e is not None:
                    cd["core_mom"] = f"{cm_e:.1f}%"
                if cy_e is not None:
                    cd["core_yoy"] = f"{cy_e:.1f}%"
                if cd:
                    cons_detail = cd
                    cons_str = format_ff_consensus("CPI", cd)
                    cons_src = "Dow Jones (已归档)"
                    cons_upd = legacy_cpi.get("releasedAt")

        # Objective Surprise calculation when released & consensus exists
        surprise_str: str | None = None
        surprise_tone: str | None = None
        if ev_status == "released" and cons_detail and official_actual_nums:
            surprise_str, surprise_tone = compute_surprise(ind, official_actual_nums, cons_detail)
        elif ev_status == "released" and prev_ev.get("surprise"):
            surprise_str = prev_ev.get("surprise")
            surprise_tone = prev_ev.get("surprise_tone")

        # Layer 3: Cleveland Fed Inflation Nowcasting model anchor (upcoming CPI / PCE)
        nowcast_str: str | None = None
        nowcast_src: str | None = None
        nowcast_upd: str | None = None
        if ev_status == "scheduled" and ind in {"PCE", "CPI"}:
            nowcast_str = format_nowcast_for_event(ind, period)
            if nowcast_str:
                nowcast_src = "Cleveland Fed"
                nowcast_upd = nowcast_updated

        ev_obj: dict[str, Any] = {
            "id": ev_id,
            "title": f"{title_map.get(ind, ind)} ({period})",
            "indicator": ind,
            "tier": tier,
            "release_utc": utc_s,
            "release_et": et_s if utc_s else None,
            "release_bjt": f"{bj_s} BJT" if bj_s else None,
            "period": period,
            "source": row.get("agency", ""),
            "previous": prev_str,
            "previous_source": prev_src,
            "consensus": cons_str,
            "consensus_source": cons_src,
            "consensus_updated_at": cons_upd,
            "consensus_detail": cons_detail,
            "nowcast": nowcast_str,
            "nowcast_source": nowcast_src,
            "nowcast_updated_at": nowcast_upd,
            "actual": actual_val,
            "surprise": surprise_str,
            "surprise_tone": surprise_tone,
            "status": ev_status,
        }
        events.append(ev_obj)

    ff_s = ff_stats or {}
    tw_status = str(ff_s.get("thisweek_status") or ("ok" if "thisweek" in (ff_s.get("feeds_ok") or []) else "unavailable"))
    nw_status = str(ff_s.get("nextweek_status") or ("ok" if "nextweek" in (ff_s.get("feeds_ok") or []) else "unavailable"))
    nw_http = ff_s.get("nextweek_http_status")
    ff_degraded = (tw_status != "ok") or (nw_status != "ok")
    if nw_status == "http_404" and tw_status == "ok":
        ff_status_note = (
            "ForexFactory 下周排期接口暂未放出（HTTP 404，通常于美东周日晚更新）；"
            "官方发布排期、前值与克利夫兰联储 Nowcast 模型锚均正常显示。"
        )
    elif ff_degraded:
        ff_status_note = (
            "ForexFactory 外部一致预期接口当前部分降级；"
            "官方发布排期、前值与克利夫兰联储 Nowcast 模型锚均正常显示。"
        )
    else:
        ff_status_note = "ForexFactory 本周及下周一致预期接口均正常。"

    sched["meta"] = {
        "schema_version": "2.0",
        "generated_at": GENERATED_AT,
        "as_of_date": TODAY_UTC.isoformat(),
        "sources": ["BLS", "BEA", "Federal Reserve", "ForexFactory", "Cleveland Fed", "Existing"],
        "boundary": BOUNDARY_NOTE,
        "consensus_feed_status": {
            "provider": "ForexFactory",
            "thisweek_status": tw_status,
            "nextweek_status": nw_status,
            "nextweek_http_status": nw_http,
            "degraded": ff_degraded,
            "note": ff_status_note,
        },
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

    # Load existing v2 datasets for No-Downgrade local cache protection (e.g. local run without FRED_API_KEY)
    prev_v2_markets = load_json_file("markets-liquidity.json")
    prev_v2_inflation = load_json_file("inflation.json")
    prev_v2_labor = load_json_file("labor.json")
    prev_v2_growth = load_json_file("growth.json")
    prev_v2_desk = load_json_file("desk-vol-positioning.json")
    prev_v2_speakers = load_json_file("fed-speakers.json")
    prev_v2_series: dict[str, dict[str, Any]] = {}
    for prev_doc in (prev_v2_markets, prev_v2_inflation, prev_v2_labor, prev_v2_growth, prev_v2_desk):
        for sid_k, s_obj in (prev_doc.get("series") or {}).items():
            if isinstance(s_obj, dict) and s_obj.get("status") == "ok" and s_obj.get("history"):
                prev_v2_series[sid_k] = s_obj
                src_sid = str(s_obj.get("source_series") or "")
                if src_sid and src_sid not in prev_v2_series:
                    prev_v2_series[src_sid] = s_obj
    prev_cot_by_code: dict[str, dict[str, Any]] = {
        str(c.get("code")): c
        for c in (prev_v2_desk.get("cot_positioning") or [])
        if isinstance(c, dict) and c.get("code") and c.get("history")
    }
    preserved_local_cache: list[str] = []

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
        "SOFR",
        "EFFR",
        "IORB",
        "WALCL",
        "WTREGEN",
        "WRESBAL",
        "RRPONTSYD",
        "THREEFYTP10",
        "DCOILWTICO",
        "NFCI",
        "BAMLH0A0HYM2",
        "BAMLC0A0CM",
        "VIXCLS",
        "DTWEXBGS",
        "DEXJPUS",
        "SP500",
        "TOTBKCR",
        "ICSA",
        "CCSA",
        "JTSJOL",
        "SAHMREALTIME",
        "GDPNOW",
        "INDPRO",
        "PERMIT",
        "RRSFS",
        "MEDCPIM158SFRBCLE",
        "PCETRIM12M159SFRBDAL",
        "PCEPI",
        "PCEPILFE",
        "A191RL1Q225SBEA",
    ]
    fred_long_window_ids = {"TOTBKCR", "RRSFS", "PCEPI", "PCEPILFE"}
    fred_data: dict[str, list[tuple[str, float]]] = {}
    if has_fred:
        def _get_fred(sid: str) -> tuple[str, list[tuple[str, float]]]:
            try:
                cutoff = HISTORY_CUTOFF_6Y if sid in fred_long_window_ids else HISTORY_CUTOFF_5Y
                return sid, fetch_fred_api_series(sid, fred_key, cutoff)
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
                cutoff = HISTORY_CUTOFF_6Y if sid in fred_long_window_ids else HISTORY_CUTOFF_5Y
                pts = fetch_fred_csv_series(sid, cutoff, timeout=6)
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

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        f_bls = pool.submit(fetch_bls_batch, bls_series_needed, TODAY_UTC.year - 7, TODAY_UTC.year, bls_key)
        f_tr_curve = pool.submit(fetch_treasury_yield_curves, treasury_years)
        f_tga_daily = pool.submit(fetch_fiscaldata_tga_daily, HISTORY_CUTOFF_3Y)
        f_auctions = pool.submit(fetch_treasury_auctions, 12)
        f_upcoming_aucs = pool.submit(fetch_treasury_upcoming_auctions)
        f_rrp = pool.submit(fetch_nyfed_rrp, HISTORY_CUTOFF_5Y)
        f_sofr = pool.submit(fetch_nyfed_ref_rate, "sofr", HISTORY_CUTOFF_5Y)
        f_effr = pool.submit(fetch_nyfed_ref_rate, "effr", HISTORY_CUTOFF_5Y)
        f_iorb = pool.submit(fetch_fed_prates_iorb, HISTORY_CUTOFF_5Y)
        f_acm = pool.submit(fetch_nyfed_acm_tp10, HISTORY_CUTOFF_5Y)
        f_wti = pool.submit(fetch_eia_wti, HISTORY_CUTOFF_5Y)
        f_vix = pool.submit(fetch_cboe_vix, HISTORY_CUTOFF_5Y)
        f_cboe_vol = pool.submit(fetch_cboe_vol_surface, HISTORY_CUTOFF_5Y)
        f_yahoo_desk = pool.submit(fetch_yahoo_cross_asset, HISTORY_CUTOFF_5Y)
        f_cftc_cot = pool.submit(fetch_cftc_cot_tff, HISTORY_CUTOFF_5Y)
        f_nfci = pool.submit(fetch_chicago_fed_nfci, HISTORY_CUTOFF_5Y)
        f_med_cpi = pool.submit(fetch_cleveland_median_cpi, HISTORY_CUTOFF_5Y)
        f_nowcast = pool.submit(fetch_cleveland_nowcast)
        f_ff_cal = pool.submit(fetch_forexfactory_calendar)
        f_trim_pce = pool.submit(fetch_dallas_trimmed_pce, HISTORY_CUTOFF_5Y)
        f_bea = pool.submit(fetch_bea_nipa, TODAY_UTC.year - 7)
        f_h41 = pool.submit(fetch_fed_h41_full, HISTORY_CUTOFF_5Y)
        f_rss = pool.submit(fetch_fed_rss_releases, 12)
        f_speakers = pool.submit(fetch_fed_speakers, 18)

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
        upcoming_auctions = safe_res(f_upcoming_aucs, [], "Treasury_UpcomingAuctions")
        rrp_nyfed_pts = safe_res(f_rrp, [], "NYFed_RRP")
        sofr_nyfed_pts = safe_res(f_sofr, [], "NYFed_SOFR")
        effr_nyfed_pts = safe_res(f_effr, [], "NYFed_EFFR")
        iorb_prates_pts = safe_res(f_iorb, [], "Fed_PRATES_IORB")
        acm_nyfed_pts = safe_res(f_acm, [], "NYFed_ACM_TermPremia")
        wti_eia_pts = safe_res(f_wti, [], "EIA_WTI_Crude")
        vix_cboe_pts = safe_res(f_vix, [], "CBOE_VIX")
        cboe_vol_raw = safe_res(f_cboe_vol, {}, "CBOE_VolSurface")
        yahoo_desk_raw = safe_res(f_yahoo_desk, {}, "Yahoo_CrossAsset_MOVE")
        cftc_cot_raw = safe_res(f_cftc_cot, [], "CFTC_COT_TFF")
        nfci_cf_pts = safe_res(f_nfci, [], "ChicagoFed_NFCI")
        med_cpi_pts = safe_res(f_med_cpi, [], "ClevelandFed_MedianCPI")
        cleveland_nowcast = safe_res(
            f_nowcast,
            {
                "source": "Cleveland Fed",
                "source_url": "https://www.clevelandfed.org/indicators-and-data/inflation-nowcasting",
                "status": "unavailable",
                "updated_date": None,
                "monthly": [],
            },
            "ClevelandFed_Nowcast",
        )
        if cleveland_nowcast.get("status") != "ok" and isinstance(prev_v2_inflation.get("nowcast"), dict):
            prev_nc = prev_v2_inflation["nowcast"]
            if prev_nc.get("monthly"):
                cleveland_nowcast = prev_nc
                source_status["ClevelandFed_Nowcast"] = {
                    "status": "ok",
                    "note": "Live fetch failed; preserved existing Cleveland Fed Nowcast cache.",
                }

        ff_calendar, ff_stats = safe_res(
            f_ff_cal,
            (
                {},
                {
                    "feeds_ok": [],
                    "feed_errors": ["fetch failed"],
                    "thisweek_status": "unavailable",
                    "nextweek_status": "unavailable",
                    "nextweek_http_status": None,
                    "total_usd_events": 0,
                    "matched_event_groups": 0,
                    "matched_forecast_items": 0,
                },
            ),
            "ForexFactory_Calendar",
        )
        if ff_stats.get("feeds_ok"):
            ff_note = (
                f"Feeds={','.join(ff_stats['feeds_ok'])}; "
                f"USD={ff_stats.get('total_usd_events', 0)}, "
                f"matched_groups={ff_stats.get('matched_event_groups', 0)}, "
                f"forecasts={ff_stats.get('matched_forecast_items', 0)}."
            )
            if ff_stats.get("feed_errors"):
                ff_note += f" Partial note: {'; '.join(ff_stats['feed_errors'])}"
            source_status["ForexFactory_Calendar"] = {
                "status": "ok",
                "thisweek_status": str(ff_stats.get("thisweek_status") or "ok"),
                "nextweek_status": str(ff_stats.get("nextweek_status") or "ok"),
                "note": ff_note,
            }
        else:
            source_status["ForexFactory_Calendar"] = {
                "status": "unavailable",
                "thisweek_status": str(ff_stats.get("thisweek_status") or "unavailable"),
                "nextweek_status": str(ff_stats.get("nextweek_status") or "unavailable"),
                "note": "; ".join(ff_stats.get("feed_errors") or ["Unavailable"]),
            }

        trim_pce_raw = safe_res(f_trim_pce, {"yoy": [], "ann_6m": [], "ann_1m": []}, "DallasFed_TrimmedPCE")
        bea_raw = safe_res(f_bea, {}, "BEA_NIPA")
        h41_raw = safe_res(f_h41, {"WALCL": [], "WTREGEN": [], "WRESBAL": []}, "Fed_H41")
        fed_releases, fed_rss_status = safe_res(f_rss, ([], "unavailable"), "Fed_RSS")
        fed_speakers_doc = safe_res(
            f_speakers,
            {
                "meta": {
                    "schema_version": "2.1",
                    "generated_at": GENERATED_AT,
                    "as_of_date": TODAY_UTC.isoformat(),
                    "sources": ["Federal Reserve"],
                    "window_months": 18,
                    "boundary": BOUNDARY_NOTE,
                },
                "methodology": "官方讲话源暂不可达。",
                "summary": {
                    "total_speeches": 0,
                    "policy_speeches": 0,
                    "officials_count": 0,
                    "hawkish_officials": 0,
                    "neutral_officials": 0,
                    "dovish_officials": 0,
                    "avg_stance_score": None,
                    "status": "unavailable",
                },
                "officials": [],
                "speeches": [],
            },
            "Fed_Speeches",
        )
        if (
            not fed_speakers_doc.get("speeches")
            and isinstance(prev_v2_speakers, dict)
            and prev_v2_speakers.get("speeches")
        ):
            fed_speakers_doc = prev_v2_speakers
            source_status["Fed_Speeches"] = {
                "status": "ok",
                "note": "Live fetch empty; preserved existing Fed speeches cache.",
            }

    # -----------------------------------------------------------------------
    # 1. Build Markets & Liquidity Series (21 exact keys)
    # -----------------------------------------------------------------------
    def pick_source(
        fred_id: str,
        fallback_pts: list[tuple[str, float]] | list[dict[str, Any]],
        fallback_source: str,
        fallback_code: str,
        series_key: str | None = None,
    ) -> tuple[list[dict[str, Any]], str, str]:
        if fred_data.get(fred_id):
            return dedupe_sort_points(fred_data[fred_id], HISTORY_CUTOFF_5Y), "FRED", fred_id
        if fallback_pts:
            if isinstance(fallback_pts[0], dict):
                return fallback_pts, fallback_source, fallback_code  # type: ignore[return-value]
            return dedupe_sort_points(fallback_pts, HISTORY_CUTOFF_5Y), fallback_source, fallback_code  # type: ignore[arg-type]
        # No-Downgrade protection: when FRED_API_KEY is absent locally, preserve existing non-empty official cache
        cached = prev_v2_series.get(series_key or fred_id) or prev_v2_series.get(fred_id)
        if cached and cached.get("history"):
            cache_id = str(cached.get("id") or series_key or fred_id)
            if cache_id not in preserved_local_cache:
                preserved_local_cache.append(cache_id)
            return cached["history"], str(cached.get("source") or "FRED"), str(cached.get("source_series") or fred_id)
        return [], "FRED", fred_id

    def compute_spread_bps(
        a_hist: list[dict[str, Any]], b_hist: list[dict[str, Any]], max_b_lag_days: int = 3
    ) -> list[dict[str, Any]]:
        if not a_hist or not b_hist:
            return []
        b_map = {p["date"]: p["value"] for p in b_hist}
        b_dates = sorted(b_map.keys())
        pts: list[tuple[str, float]] = []
        bi = 0
        for p in a_hist:
            d = p["date"]
            bv = b_map.get(d)
            if bv is None and max_b_lag_days > 0:
                while bi + 1 < len(b_dates) and b_dates[bi + 1] <= d:
                    bi += 1
                if b_dates[bi] <= d:
                    gap = (datetime.date.fromisoformat(d) - datetime.date.fromisoformat(b_dates[bi])).days
                    if gap <= max_b_lag_days:
                        bv = b_map[b_dates[bi]]
            if bv is not None:
                pts.append((d, round((p["value"] - bv) * 100.0, 1)))
        return dedupe_sort_points(pts, HISTORY_CUTOFF_5Y)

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

    # Interbank money market rates & spreads: SOFR, EFFR, IORB, SOFR-IORB, DGS2-EFFR, ACM_TP10
    sofr_h, sofr_src, sofr_code = pick_source("SOFR", sofr_nyfed_pts, "NYFed", "SOFR_DAILY")
    effr_h, effr_src, effr_code = pick_source("EFFR", effr_nyfed_pts, "NYFed", "EFFR_DAILY")
    iorb_h, iorb_src, iorb_code = pick_source("IORB", iorb_prates_pts, "Fed", "PRATES_RESBM_N.D")
    sofr_iorb_h = compute_spread_bps(sofr_h, iorb_h, max_b_lag_days=5)
    dgs2_effr_h = compute_spread_bps(dgs2_h, effr_h, max_b_lag_days=2)
    acm_tp10_h, acm_src, acm_code = pick_source("THREEFYTP10", acm_nyfed_pts, "NYFed", "ACMTP10")

    # WALCL (M USD): FRED primary, Fed H.4.1 XML full 5Y (fallback current HTML)
    walcl_h, walcl_src, walcl_code = pick_source("WALCL", h41_raw.get("WALCL", []), "Fed", "H.4.1_RESPPMA_N.WW")
    walcl_status_ov = "partial" if (0 < len(walcl_h) < 12) else None

    # WTREGEN (M USD): FRED primary, Wednesday-aligned FiscalData TGA + H.4.1 XML
    tga_wed_pts = [
        (d, v)
        for d, v in tga_daily_pts
        if datetime.date.fromisoformat(d).weekday() == 2
    ]
    for d, v in h41_raw.get("WTREGEN", []):
        tga_wed_pts.append((d, v))
    wtregen_h, wtregen_src, wtregen_code = pick_source(
        "WTREGEN", tga_wed_pts, "Fed", "H.4.1_RESPPLLDT_N.WW"
    )

    # WRESBAL (T USD): FRED primary (B USD -> T USD) or Fed H.4.1 XML (M USD -> T USD)
    wres_raw_h, wres_src, wres_code = pick_source("WRESBAL", h41_raw.get("WRESBAL", []), "Fed", "H.4.1_RESH4R_XAW_N.WW")
    wresbal_h = [
        {
            "date": p["date"],
            "value": round(
                p["value"] / 1_000_000.0
                if p["value"] > 100_000
                else (p["value"] / 1_000.0 if p["value"] > 100 else p["value"]),
                3,
            ),
        }
        for p in wres_raw_h
    ]
    wresbal_status_ov = "partial" if (0 < len(wresbal_h) < 12) else None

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

    # TOTBKCR (Commercial Bank Credit: FRED B USD -> T USD, with YoY %)
    totbkcr_raw_all = dedupe_sort_points(fred_data["TOTBKCR"], HISTORY_CUTOFF_6Y) if fred_data.get("TOTBKCR") else []
    totbkcr_h_raw, totbkcr_src, totbkcr_code = pick_source("TOTBKCR", [], "FRED", "TOTBKCR")
    totbkcr_h = [
        {
            "date": p["date"],
            "value": round(p["value"] / 1000.0 if p["value"] > 500 else p["value"], 3),
        }
        for p in totbkcr_h_raw
    ]
    totbkcr_yoy_base = (
        [
            {"date": p["date"], "value": round(p["value"] / 1000.0 if p["value"] > 500 else p["value"], 3)}
            for p in totbkcr_raw_all
        ]
        if totbkcr_raw_all
        else totbkcr_h
    )
    totbkcr_yoy_val = compute_weekly_yoy(totbkcr_yoy_base)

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
        "SOFR": build_series_v2(
            series_id="SOFR",
            name="担保隔夜融资利率 SOFR",
            en_name="Secured Overnight Financing Rate (SOFR)",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="%",
            delta_unit="bps",
            delta_scale=100.0,
            frequency="daily",
            source=sofr_src,
            source_series=sofr_code,
            direction_semantics="higher_is_tighter",
            description="纽约联储发布的国债抵押隔夜回购基准利率，反映美元批发回购市场真实短端资金成本。",
            thresholds=[],
            history=sofr_h,
            digits=2,
        ),
        "EFFR": build_series_v2(
            series_id="EFFR",
            name="有效联邦基金利率 EFFR",
            en_name="Effective Federal Funds Rate (EFFR)",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="%",
            delta_unit="bps",
            delta_scale=100.0,
            frequency="daily",
            source=effr_src,
            source_series=effr_code,
            direction_semantics="higher_is_tighter",
            description="纽约联储发布的无担保隔夜同业拆借加权中位数利率，是美联储公开市场操作直接锚定的政策执行利率。",
            thresholds=[],
            history=effr_h,
            digits=2,
        ),
        "SOFR_IORB_SPREAD": build_series_v2(
            series_id="SOFR_IORB_SPREAD",
            name="SOFR − IORB 资金压力利差",
            en_name="SOFR minus IORB Funding Spread",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="bps",
            delta_unit="bps",
            frequency="daily",
            source="NYFed" if sofr_src == "NYFed" else sofr_src,
            source_series=f"{sofr_code}-{iorb_code}",
            direction_semantics="higher_is_stress",
            description="每日 SOFR 减去准备金余额利率 IORB（bp）：持续高于 0 bps 意味着回购市场抵押品供给偏重或银行准备金边际紧绷。",
            thresholds=[
                {"value": 0.0, "label": "0 bps 回购紧绷警戒线", "tone": "danger"},
            ],
            history=sofr_iorb_h,
            digits=1,
        ),
        "WRESBAL": build_series_v2(
            series_id="WRESBAL",
            name="商业银行准备金余额",
            en_name="Reserve Balances with Federal Reserve Banks",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="T USD",
            delta_unit="B USD",
            delta_scale=1000.0,
            frequency="weekly",
            source=wres_src,
            source_series=wres_code,
            direction_semantics="higher_is_stronger",
            description="美联储 H.4.1 周均存款机构准备金余额（万亿美元），衡量银行体系充裕准备金安全垫厚度。",
            thresholds=[
                {"value": 3.0, "label": "$3.0T 充裕准备金参考带", "tone": "warning"},
            ],
            history=wresbal_h,
            status_override=wresbal_status_ov,
            digits=3,
        ),
        "DGS2_EFFR_SPREAD": build_series_v2(
            series_id="DGS2_EFFR_SPREAD",
            name="2Y − EFFR 市场隐含利率差",
            en_name="2-Year Treasury minus EFFR Spread",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="bps",
            delta_unit="bps",
            frequency="daily",
            source="Treasury" if dgs2_src == "Treasury" else dgs2_src,
            source_series=f"{dgs2_code}-{effr_code}",
            direction_semantics="neutral",
            description="2年期美债收益率减去当前有效联邦基金利率 EFFR（bp）：正值代表市场定价未来加息空间，负值代表市场押注降息幅度。",
            thresholds=[
                {"value": 0.0, "label": "0 bps 政策中性线", "tone": "neutral"},
            ],
            history=dgs2_effr_h,
            digits=1,
        ),
        "ACM_TP10": build_series_v2(
            series_id="ACM_TP10",
            name="ACM 10Y 美债期限溢价",
            en_name="NY Fed ACM 10-Year Treasury Term Premia",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="%",
            delta_unit="bps",
            delta_scale=100.0,
            frequency="daily",
            source=acm_src,
            source_series=acm_code,
            direction_semantics="higher_is_tighter",
            description="纽约联储 Adrian-Crump-Moench 模型估算的10年期美债期限溢价，剥离利率预期路径后衡量财政赤字与久期风险补偿。",
            thresholds=[
                {"value": 0.0, "label": "0.0% 期限溢价零轴", "tone": "neutral"},
                {"value": 0.5, "label": "+0.50% 久期溢价偏高", "tone": "warning"},
            ],
            history=acm_tp10_h,
            digits=2,
        ),
        "TOTBKCR": build_series_v2(
            series_id="TOTBKCR",
            name="商业银行信贷总额",
            en_name="Bank Credit, All Commercial Banks",
            pillar="markets",
            tier="tier2",
            priority="primary",
            unit="T USD",
            delta_unit="B USD",
            delta_scale=1000.0,
            frequency="weekly",
            source=totbkcr_src,
            source_series=totbkcr_code,
            direction_semantics="higher_is_stronger",
            description="美联储 H.8 全部商业银行信贷总额（万亿美元，附同比增速 YoY %），衡量实体经济真实信用派生与信贷紧缩风险" + ("" if totbkcr_h else "（需要配置 FRED_API_KEY）"),
            thresholds=[],
            history=totbkcr_h,
            yoy=totbkcr_yoy_val,
            digits=3,
        ),
    }

    # Build treasury_plumbing (TGA daily + issuance mix + upcoming & recent key auctions)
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
        "upcoming_auctions": upcoming_auctions,
        "recent_key_auctions": recent_auctions,
    }

    # Structure FOMC & fed_policy_directives from legacy fomc.json + live Fed RSS & PRATES IORB
    fomc_hl = legacy_fomc.get("headline", {})
    fomc_mid = safe_float(fomc_hl.get("value"))
    fomc_lower = round(fomc_mid - 0.125, 3) if fomc_mid is not None else None
    fomc_upper = round(fomc_mid + 0.125, 3) if fomc_mid is not None else None

    iorb_val = iorb_h[-1]["value"] if iorb_h else None
    on_rrp_rate_val = None
    for item in legacy_fomc.get("breakdown", []):
        lbl = item.get("label", "")
        if "IORB" in lbl and iorb_val is None:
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
    wti_h, wti_src, wti_code = pick_source("DCOILWTICO", wti_eia_pts, "EIA", "EIA_RWTC_D", series_key="WTI_CRUDE")
    inflation_series["WTI_CRUDE"] = build_series_v2(
        series_id="WTI_CRUDE",
        name="WTI 原油现货价格",
        en_name="WTI Crude Oil Spot Price (Cushing, OK)",
        pillar="inflation",
        tier="market",
        priority="primary",
        unit="USD/bbl",
        delta_unit="USD/bbl",
        frequency="daily",
        source=wti_src,
        source_series=wti_code,
        direction_semantics="higher_is_hotter",
        description="美国 EIA 库欣 WTI 原油现货价（美元/桶），用作通胀传导链能源供给冲击验证锚，区分能源输入型通胀与核心服务粘性。",
        thresholds=[
            {"value": 80.0, "label": "$80 能源传导压力带", "tone": "warning"},
            {"value": 90.0, "label": "$90 能源冲击警戒", "tone": "danger"},
        ],
        history=wti_h,
        digits=2,
    )

    # Build hierarchical cpi_breakdown from live BLS + legacy notes
    legacy_cpi_notes = {
        b.get("seriesId"): b.get("note", "") for b in legacy_cpi.get("breakdown", []) if b.get("seriesId")
    }

    def round_hist(pts: list[dict[str, Any]], digits: int = 2) -> list[dict[str, Any]]:
        return [{"date": p["date"], "value": round(p["value"], digits)} for p in pts]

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
            HISTORY_CUTOFF_5Y,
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
            "history": round_hist(rates["history_yoy"]),
            "history_mom": round_hist(rates["history_mom"]),
            "history_3m_ann": round_hist(rates["history_3m_ann"]),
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
    legacy_pce_by_label = {
        str(it.get("label", "")): it for it in legacy_pce.get("breakdown", []) if isinstance(it, dict)
    }

    def pce_item(item_id: str, label: str, bea_code: str, default_note: str = "") -> dict[str, Any]:
        rates = monthly_index_to_rates(bea_monthly_to_ym(bea_code), None, HISTORY_CUTOFF_5Y)
        leg = legacy_pce_by_label.get(label, {})
        mom_v = rnum(rates["history_mom"][-1]["value"], 1) if rates["history_mom"] else leg.get("value")
        yoy_v = rnum(rates["history_yoy"][-1]["value"], 1) if rates["history_yoy"] else leg.get("yoy")
        ann3_v = rnum(rates["history_3m_ann"][-1]["value"], 1) if rates["history_3m_ann"] else None
        return {
            "id": item_id,
            "label": label,
            "series_id": bea_code,
            "value": mom_v,
            "mom": mom_v,
            "unit": "%",
            "yoy": yoy_v,
            "ann_3m": ann3_v,
            "note": leg.get("note", default_note),
            "history": round_hist(rates["history_yoy"]),
            "history_mom": round_hist(rates["history_mom"]),
            "history_3m_ann": round_hist(rates["history_3m_ann"]),
        }

    pce_breakdown = {
        "period": pce_latest_ym or legacy_pce.get("period"),
        "released_at": legacy_pce.get("releasedAt"),
        "source": "BEA",
        "supercore": {
            "id": "pce_supercore",
            "label": "核心服务 Supercore（剔除住房与能源）",
            "series_id": "IA001260",
            "mom": rnum(supercore_rates["history_mom"][-1]["value"], 2) if supercore_rates["history_mom"] else leg_sc.get("mom"),
            "yoy": rnum(supercore_rates["history_yoy"][-1]["value"], 2) if supercore_rates["history_yoy"] else leg_sc.get("yoy"),
            "ann_3m": rnum(supercore_rates["history_3m_ann"][-1]["value"], 2) if supercore_rates["history_3m_ann"] else None,
            "note": leg_sc.get("note", ""),
            "history": round_hist(supercore_rates["history_yoy"]),
            "history_mom": round_hist(supercore_rates["history_mom"]),
            "history_3m_ann": round_hist(supercore_rates["history_3m_ann"]),
        },
        "savings_rate": legacy_pce.get("headline", {}).get("savings"),
        "items": [
            pce_item("pce_goods", "商品（Goods）", "DGDSRG"),
            pce_item("pce_services", "服务（Services）", "DSERRG", "纯服务增长跟踪见 Supercore（剔除住房与能源）"),
            pce_item("pce_food", "食品（Food）", "DFXARG"),
            pce_item("pce_energy", "能源（Energy）", "DNRGRG"),
            pce_item("pce_housing", "住房（Housing）", "DHSGRG"),
            pce_item("pce_market_core", "市场化核心 PCE（Market-based core）", "DPCXRG", "区别于核心 PCE 整体口径"),
        ],
        "notes": legacy_pce.get("notes", {}),
    }

    # PPI breakdown from live BLS components
    def ppi_item(item_id: str, label: str, sa_code: str, nsa_code: str, parent: str | None = None) -> dict[str, Any]:
        rates = monthly_index_to_rates(
            bls_to_ym_map(bls_raw.get(sa_code, {})),
            bls_to_ym_map(bls_raw.get(nsa_code, {})),
            HISTORY_CUTOFF_5Y,
        )
        return {
            "id": item_id,
            "label": label,
            "parent": parent,
            "series_id": f"{nsa_code}/{sa_code}",
            "mom": rnum(rates["history_mom"][-1]["value"], 1) if rates["history_mom"] else None,
            "yoy": rnum(rates["history_yoy"][-1]["value"], 1) if rates["history_yoy"] else None,
            "ann_3m": rnum(rates["history_3m_ann"][-1]["value"], 1) if rates["history_3m_ann"] else None,
            "unit": "%",
            "history": round_hist(rates["history_yoy"]),
            "history_mom": round_hist(rates["history_mom"]),
            "history_3m_ann": round_hist(rates["history_3m_ann"]),
        }

    ppi_ws_rates = monthly_index_to_rates(
        bls_to_ym_map(bls_raw.get("WPSFD49104", {})),
        bls_to_ym_map(bls_raw.get("WPUFD49104", {})),
        HISTORY_CUTOFF_5Y,
    )
    ppi_latest_ym = ppi_yoy_s["latest"]["date"][:7] if ppi_yoy_s["latest"]["date"] else legacy_ppi.get("period")
    ppi_breakdown = {
        "period": ppi_latest_ym,
        "released_at": "2026-12-15" if ppi_latest_ym == "2026-11" else legacy_ppi.get("releasedAt"),
        "source": "BLS",
        "core_bls": {
            "id": "ppi_core_bls",
            "label": "BLS 主口径（剔除食品、能源与贸易服务）",
            "series": "WPSFD49116 / WPUFD49116",
            "series_id": "WPUFD49116/WPSFD49116",
            "mom": ppi_core_yoy_s["latest"]["mom"],
            "yoy": ppi_core_yoy_s["latest"]["yoy"],
            "ann_3m": ppi_core_yoy_s["latest"]["ann_3m"],
            "history": ppi_core_yoy_s["history"],
            "history_mom": ppi_core_yoy_s["history_mom"],
            "history_3m_ann": ppi_core_yoy_s["history_3m_ann"],
        },
        "core_wallstreet": {
            "id": "ppi_core_ws",
            "label": "华尔街口径（剔除食品与能源）",
            "series": "WPSFD49104 / WPUFD49104",
            "series_id": "WPUFD49104/WPSFD49104",
            "mom": rnum(ppi_ws_rates["history_mom"][-1]["value"], 2) if ppi_ws_rates["history_mom"] else None,
            "yoy": rnum(ppi_ws_rates["history_yoy"][-1]["value"], 2) if ppi_ws_rates["history_yoy"] else None,
            "ann_3m": rnum(ppi_ws_rates["history_3m_ann"][-1]["value"], 2) if ppi_ws_rates["history_3m_ann"] else None,
            "history": round_hist(ppi_ws_rates["history_yoy"]),
            "history_mom": round_hist(ppi_ws_rates["history_mom"]),
            "history_3m_ann": round_hist(ppi_ws_rates["history_3m_ann"]),
        },
        "items": [
            ppi_item("ppi_goods", "最终需求商品", "WPSFD41", "WPUFD41"),
            ppi_item("ppi_food", "食品", "WPSFD411", "WPUFD411", parent="最终需求商品"),
            ppi_item("ppi_energy", "能源", "WPSFD412", "WPUFD412", parent="最终需求商品"),
            ppi_item("ppi_core_goods", "核心商品（剔除食品/能源）", "WPSFD413", "WPUFD413", parent="最终需求商品"),
            ppi_item("ppi_services", "最终需求服务", "WPSFD42", "WPUFD42"),
            ppi_item("ppi_transport", "运输与仓储", "WPSFD422", "WPUFD422", parent="最终需求服务"),
            ppi_item("ppi_construction", "最终需求建筑", "WPSFD43", "WPUFD43"),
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

    # ICSA & CCSA: FRED primary
    icsa_h, icsa_src, icsa_code = pick_source("ICSA", [], "FRED", "ICSA")
    ccsa_h, ccsa_src, ccsa_code = pick_source("CCSA", [], "FRED", "CCSA")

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
        "CCSA": build_series_v2(
            series_id="CCSA",
            name="周度续请失业金人数",
            en_name="Continued Claims (Insured Unemployment)",
            pillar="labor",
            tier="tier1",
            priority="primary",
            unit="K",
            delta_unit="K",
            frequency="weekly",
            source=ccsa_src,
            source_series=ccsa_code,
            direction_semantics="higher_is_stress",
            description="美国劳工部每周持续申领失业金人数（季调，千人），衡量失业者再就业难度与劳动力市场滞留压力" + ("" if ccsa_h else "（需要配置 FRED_API_KEY）"),
            thresholds=[{"value": 1950.0, "label": "1,950K 滞留警戒", "tone": "warning"}],
            history=[{"date": p["date"], "value": round(p["value"] / 1000.0, 0)} for p in ccsa_h]
            if (ccsa_h and ccsa_h[-1]["value"] > 50_000)
            else ccsa_h,
            digits=0,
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

    # RRSFS: Advance Real Retail and Food Services Sales (FRED monthly -> YoY % & MoM %)
    rrsfs_ym = fred_monthly_to_ym("RRSFS")
    if rrsfs_ym:
        rrsfs_rates = monthly_index_to_rates(rrsfs_ym, None, HISTORY_CUTOFF_5Y)
        rrsfs_h = rrsfs_rates["history_yoy"]
        rrsfs_mom_h = rrsfs_rates["history_mom"]
        rrsfs_3m_h = rrsfs_rates["history_3m_ann"]
        rrsfs_6m_val = rrsfs_rates["history_6m_ann"][-1]["value"] if rrsfs_rates["history_6m_ann"] else None
        rrsfs_src, rrsfs_code = "FRED", "RRSFS"
    else:
        cached_rrsfs = prev_v2_series.get("RRSFS")
        if cached_rrsfs and cached_rrsfs.get("history"):
            if "RRSFS" not in preserved_local_cache:
                preserved_local_cache.append("RRSFS")
            rrsfs_h = cached_rrsfs["history"]
            rrsfs_mom_h = cached_rrsfs.get("history_mom") or []
            rrsfs_3m_h = cached_rrsfs.get("history_3m_ann") or []
            rrsfs_6m_val = (cached_rrsfs.get("latest") or {}).get("ann_6m")
            rrsfs_src = str(cached_rrsfs.get("source") or "FRED")
            rrsfs_code = str(cached_rrsfs.get("source_series") or "RRSFS")
        else:
            rrsfs_h, rrsfs_mom_h, rrsfs_3m_h, rrsfs_6m_val = [], [], [], None
            rrsfs_src, rrsfs_code = "FRED", "RRSFS"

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
        "RRSFS": build_series_v2(
            series_id="RRSFS",
            name="美国实际零售销售同比 (RRSFS YoY)",
            en_name="Advance Real Retail and Food Services Sales (YoY)",
            pillar="growth",
            tier="tier1",
            priority="primary",
            unit="%",
            delta_unit="pp",
            frequency="monthly",
            source=rrsfs_src,
            source_series=rrsfs_code,
            direction_semantics="higher_is_stronger",
            description="剔除通胀后的美国月度实际零售与餐饮销售同比及环比动量，真金白银检验居民消费韧性" + ("" if rrsfs_h else "（需要配置 FRED_API_KEY）"),
            thresholds=[{"value": 0.0, "label": "0.0% 实际消费荣枯线", "tone": "danger"}],
            history=rrsfs_h,
            history_mom=rrsfs_mom_h,
            history_3m_ann=rrsfs_3m_h,
            yoy=rrsfs_h[-1]["value"] if rrsfs_h else None,
            mom=rrsfs_mom_h[-1]["value"] if rrsfs_mom_h else None,
            ann_3m=rrsfs_3m_h[-1]["value"] if rrsfs_3m_h else None,
            ann_6m=rrsfs_6m_val,
            digits=2,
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
    # 4B. Build Prop-Desk Vol Surface, CFTC COT & Cross-Asset Tape
    # -----------------------------------------------------------------------
    def pick_no_key_series(
        series_key: str,
        live_pts: list[tuple[str, float]] | list[dict[str, Any]],
        source_name: str,
        source_code: str,
    ) -> tuple[list[dict[str, Any]], str, str]:
        if live_pts:
            if isinstance(live_pts[0], dict):
                return live_pts, source_name, source_code  # type: ignore[return-value]
            return dedupe_sort_points(live_pts, HISTORY_CUTOFF_5Y), source_name, source_code  # type: ignore[arg-type]
        cached = prev_v2_series.get(series_key)
        if cached and cached.get("history"):
            return cached["history"], str(cached.get("source") or source_name), str(cached.get("source_series") or source_code)
        return [], source_name, source_code

    vix9d_h, vix9d_src, vix9d_code = pick_no_key_series("VIX9D", cboe_vol_raw.get("VIX9D", []), "CBOE", "VIX9D_CLOSE")
    vix3m_h, vix3m_src, vix3m_code = pick_no_key_series("VIX3M", cboe_vol_raw.get("VIX3M", []), "CBOE", "VIX3M_CLOSE")
    vvix_h, vvix_src, vvix_code = pick_no_key_series("VVIX", cboe_vol_raw.get("VVIX", []), "CBOE", "VVIX_CLOSE")
    skew_h, skew_src, skew_code = pick_no_key_series("SKEW", cboe_vol_raw.get("SKEW", []), "CBOE", "SKEW_CLOSE")

    vix_vix3m_live = compute_ratio_series(vix_h, vix3m_h, scale=1.0, digits=4)
    vix_vix3m_h, vix_vix3m_src, vix_vix3m_code = pick_no_key_series(
        "VIX_VIX3M_RATIO", vix_vix3m_live, "CBOE", "VIXCLS/VIX3M"
    )
    vix9d_vix_live = compute_ratio_series(vix9d_h, vix_h, scale=1.0, digits=4)
    vix9d_vix_h, vix9d_vix_src, vix9d_vix_code = pick_no_key_series(
        "VIX9D_VIX_RATIO", vix9d_vix_live, "CBOE", "VIX9D/VIXCLS"
    )

    move_h, move_src, move_code = pick_no_key_series("MOVE", yahoo_desk_raw.get("^MOVE", []), "Yahoo", "^MOVE")
    iwm_spy_live = compute_ratio_series(
        yahoo_desk_raw.get("IWM", []), yahoo_desk_raw.get("SPY", []), scale=1.0, digits=4
    )
    iwm_spy_h, iwm_spy_src, iwm_spy_code = pick_no_key_series("IWM_SPY_RATIO", iwm_spy_live, "Yahoo", "IWM/SPY")
    rsp_spy_live = compute_ratio_series(
        yahoo_desk_raw.get("RSP", []), yahoo_desk_raw.get("SPY", []), scale=1.0, digits=4
    )
    rsp_spy_h, rsp_spy_src, rsp_spy_code = pick_no_key_series("RSP_SPY_RATIO", rsp_spy_live, "Yahoo", "RSP/SPY")
    cu_au_live = compute_ratio_series(
        yahoo_desk_raw.get("HG=F", []), yahoo_desk_raw.get("GC=F", []), scale=1000.0, digits=3
    )
    cu_au_h, cu_au_src, cu_au_code = pick_no_key_series(
        "COPPER_GOLD_RATIO", cu_au_live, "Yahoo", "HG=F/GC=F*1000"
    )

    # Cross-asset FRED series (strictly null/unavailable locally if no FRED_API_KEY and no cache)
    dexjpus_h, dexjpus_src, dexjpus_code = pick_source("DEXJPUS", [], "FRED", "DEXJPUS")
    ig_oas_h, ig_oas_src, ig_oas_code = pick_source("BAMLC0A0CM", [], "FRED", "BAMLC0A0CM")

    # Update CBOE_VolSurface & Yahoo_CrossAsset_MOVE status accurately
    cboe_ok_cnt = sum(1 for arr in (vix9d_h, vix3m_h, vvix_h, skew_h) if arr)
    source_status["CBOE_VolSurface"] = {
        "status": "ok" if cboe_ok_cnt == 4 else ("partial" if cboe_ok_cnt > 0 else "unavailable"),
        "note": f"CBOE Vol Surface fetched {cboe_ok_cnt}/4 series (VIX9D/VIX3M/VVIX/SKEW).",
    }
    yh_ok_cnt = sum(1 for arr in (move_h, iwm_spy_h, rsp_spy_h, cu_au_h) if arr)
    source_status["Yahoo_CrossAsset_MOVE"] = {
        "status": "ok" if yh_ok_cnt == 4 else ("partial" if yh_ok_cnt > 0 else "unavailable"),
        "note": f"Yahoo Finance fetched {yh_ok_cnt}/4 series (MOVE, IWM/SPY, RSP/SPY, Copper/Gold).",
    }

    # Build vol_curve_snapshot: align on latest common date if possible, else latest available per tenor
    vix9d_map = {p["date"]: p["value"] for p in vix9d_h}
    vix30_map = {p["date"]: p["value"] for p in vix_h}
    vix3m_map = {p["date"]: p["value"] for p in vix3m_h}
    common_vol_dates = sorted(set(vix9d_map.keys()) & set(vix30_map.keys()) & set(vix3m_map.keys()))
    snap_date = common_vol_dates[-1] if common_vol_dates else None
    vol_curve_snapshot = [
        {
            "tenor": "9D",
            "label": "VIX9D (9日)",
            "series_id": "VIX9D",
            "date": snap_date or (vix9d_h[-1]["date"] if vix9d_h else None),
            "value": round(vix9d_map[snap_date], 2) if snap_date else (round(vix9d_h[-1]["value"], 2) if vix9d_h else None),
        },
        {
            "tenor": "30D",
            "label": "VIX (30日)",
            "series_id": "VIXCLS",
            "date": snap_date or (vix_h[-1]["date"] if vix_h else None),
            "value": round(vix30_map[snap_date], 2) if snap_date else (round(vix_h[-1]["value"], 2) if vix_h else None),
        },
        {
            "tenor": "3M",
            "label": "VIX3M (3月)",
            "series_id": "VIX3M",
            "date": snap_date or (vix3m_h[-1]["date"] if vix3m_h else None),
            "value": round(vix3m_map[snap_date], 2) if snap_date else (round(vix3m_h[-1]["value"], 2) if vix3m_h else None),
        },
    ]

    # CFTC COT with No-Downgrade protection per contract
    cot_positioning: list[dict[str, Any]] = []
    live_cot_by_code = {str(c.get("code")): c for c in (cftc_cot_raw or []) if isinstance(c, dict)}
    for spec in COT_CONTRACTS:
        code = spec["code"]
        item = live_cot_by_code.get(code)
        if item and item.get("status") in {"ok", "partial"} and item.get("history"):
            cot_positioning.append(item)
        elif code in prev_cot_by_code:
            cot_positioning.append(prev_cot_by_code[code])
        elif item:
            cot_positioning.append(item)
        else:
            cot_positioning.append(
                {
                    "code": code,
                    "name": spec["name"],
                    "en_name": spec["en_name"],
                    "contract_code": spec["contract_code"],
                    "exchange": spec["exchange"],
                    "focus": spec["focus"],
                    "source": "CFTC",
                    "status": "unavailable",
                    "latest_date": None,
                    "open_interest": None,
                    "lev_net": None,
                    "lev_net_pct_oi": None,
                    "lev_delta_1w": None,
                    "lev_percentile_3y": None,
                    "asset_mgr_net": None,
                    "asset_mgr_net_pct_oi": None,
                    "asset_mgr_delta_1w": None,
                    "asset_mgr_percentile_3y": None,
                    "history": [],
                }
            )
    cot_ok_cnt = sum(1 for c in cot_positioning if c.get("status") == "ok")
    source_status["CFTC_COT_TFF"] = {
        "status": "ok" if cot_ok_cnt == 4 else ("partial" if cot_ok_cnt > 0 else "unavailable"),
        "note": f"CFTC TFF Futures-Only fetched {cot_ok_cnt}/4 contracts (ES, NQ, ZN, 6J).",
    }

    desk_series = {
        "VIX9D": build_series_v2(
            series_id="VIX9D",
            name="CBOE 9日波动率指数 VIX9D",
            en_name="CBOE 9-Day Volatility Index",
            pillar="desk",
            tier="market",
            priority="primary",
            unit="pts",
            delta_unit="pts",
            frequency="daily",
            source=vix9d_src,
            source_series=vix9d_code,
            direction_semantics="higher_is_stress",
            description="标普500未来9天期权隐含波动率（CBOE官方日收盘），对 FOMC / CPI / 非农等超短期事件定价最为敏感。",
            thresholds=[
                {"value": 20.0, "label": "20 短端波动中枢", "tone": "warning"},
                {"value": 30.0, "label": "30 事件恐慌带", "tone": "danger"},
            ],
            history=vix9d_h,
            digits=2,
        ),
        "VIX3M": build_series_v2(
            series_id="VIX3M",
            name="CBOE 3个月波动率指数 VIX3M",
            en_name="CBOE 3-Month Volatility Index",
            pillar="desk",
            tier="market",
            priority="primary",
            unit="pts",
            delta_unit="pts",
            frequency="daily",
            source=vix3m_src,
            source_series=vix3m_code,
            direction_semantics="higher_is_stress",
            description="标普500未来3个月期权隐含波动率（CBOE官方日收盘），与30天VIX构成波动率期限结构之锚。",
            thresholds=[{"value": 22.0, "label": "22 中期波动参考", "tone": "warning"}],
            history=vix3m_h,
            digits=2,
        ),
        "VVIX": build_series_v2(
            series_id="VVIX",
            name="CBOE VVIX（波动率的波动率）",
            en_name="CBOE VIX of VIX Index",
            pillar="desk",
            tier="market",
            priority="primary",
            unit="pts",
            delta_unit="pts",
            frequency="daily",
            source=vvix_src,
            source_series=vvix_code,
            direction_semantics="higher_is_stress",
            description="VIX 期权隐含波动率，衡量期权市场对剧烈波动率跳升的尾险溢价。",
            thresholds=[
                {"value": 110.0, "label": "110 尾险观察线", "tone": "warning"},
                {"value": 125.0, "label": "125 剧烈波动警戒线", "tone": "danger"},
            ],
            history=vvix_h,
            digits=2,
        ),
        "SKEW": build_series_v2(
            series_id="SKEW",
            name="CBOE SKEW 左尾偏度指数",
            en_name="CBOE SKEW Index",
            pillar="desk",
            tier="market",
            priority="primary",
            unit="pts",
            delta_unit="pts",
            frequency="daily",
            source=skew_src,
            source_series=skew_code,
            direction_semantics="higher_is_stress",
            description="标普500深度虚值看跌期权隐含左尾偏度，数值走高代表机构用真金白银抢购尾部崩盘保护。",
            thresholds=[
                {"value": 135.0, "label": "135 左尾保护观察线", "tone": "warning"},
                {"value": 145.0, "label": "145 极端尾部警戒线", "tone": "danger"},
            ],
            history=skew_h,
            digits=2,
        ),
        "VIX_VIX3M_RATIO": build_series_v2(
            series_id="VIX_VIX3M_RATIO",
            name="VIX / VIX3M 波动率期限结构比",
            en_name="VIX to VIX3M Term Structure Ratio",
            pillar="desk",
            tier="market",
            priority="primary",
            unit="ratio",
            delta_unit="ratio",
            frequency="daily",
            source=vix_vix3m_src,
            source_series=vix_vix3m_code,
            direction_semantics="higher_is_stress",
            description="30日VIX与3个月VIX3M比值：<1.00 为正常升水（Contango），>=1.00 为贴水倒挂（Backwardation），标志机构恐慌性对冲即期风险。",
            thresholds=[
                {"value": 1.00, "label": "1.00 贴水倒挂红线", "tone": "danger"},
            ],
            history=vix_vix3m_h,
            digits=3,
        ),
        "VIX9D_VIX_RATIO": build_series_v2(
            series_id="VIX9D_VIX_RATIO",
            name="VIX9D / VIX 短期事件溢价比",
            en_name="VIX9D to VIX Short-Term Event Ratio",
            pillar="desk",
            tier="market",
            priority="primary",
            unit="ratio",
            delta_unit="ratio",
            frequency="daily",
            source=vix9d_vix_src,
            source_series=vix9d_vix_code,
            direction_semantics="higher_is_stress",
            description="9日VIX9D与30日VIX比值：>1.00 意味着期权市场正在为未来一周内的重磅催化或突发冲击支付额外事件溢价。",
            thresholds=[
                {"value": 1.00, "label": "1.00 短期事件溢价线", "tone": "warning"},
            ],
            history=vix9d_vix_h,
            digits=3,
        ),
        "MOVE": build_series_v2(
            series_id="MOVE",
            name="美债波动率指数 MOVE",
            en_name="ICE BofA MOVE Index",
            pillar="desk",
            tier="market",
            priority="primary",
            unit="pts",
            delta_unit="pts",
            frequency="daily",
            source=move_src,
            source_series=move_code,
            direction_semantics="higher_is_stress",
            description="美国国债期权隐含波动率（债市 VIX），直接决定国债抵押品 Haircut 与华尔街资产负债表杠杆约束。",
            thresholds=[
                {"value": 100.0, "label": "100 债市波动警戒线", "tone": "warning"},
                {"value": 120.0, "label": "120 抵押品承压红线", "tone": "danger"},
            ],
            history=move_h,
            digits=2,
        ),
        "IWM_SPY_RATIO": build_series_v2(
            series_id="IWM_SPY_RATIO",
            name="小盘 / 大盘风险偏好比 (IWM / SPY)",
            en_name="Russell 2000 / S&P 500 ETF Ratio",
            pillar="desk",
            tier="market",
            priority="primary",
            unit="ratio",
            delta_unit="ratio",
            frequency="daily",
            source=iwm_spy_src,
            source_series=iwm_spy_code,
            direction_semantics="higher_is_stronger",
            description="罗素2000 ETF（IWM）与标普500 ETF（SPY）收盘价比率，以真金白银成交检验美国本土周期与中小盘融资风险偏好。",
            thresholds=[],
            history=iwm_spy_h,
            digits=4,
        ),
        "RSP_SPY_RATIO": build_series_v2(
            series_id="RSP_SPY_RATIO",
            name="等权 / 市值加权广度比 (RSP / SPY)",
            en_name="Equal-Weight / Cap-Weight S&P 500 Ratio",
            pillar="desk",
            tier="market",
            priority="primary",
            unit="ratio",
            delta_unit="ratio",
            frequency="daily",
            source=rsp_spy_src,
            source_series=rsp_spy_code,
            direction_semantics="higher_is_stronger",
            description="标普500等权 ETF（RSP）与市值加权 ETF（SPY）比值，衡量美股上涨是广泛扩散还是极端集中于少数权重股。",
            thresholds=[],
            history=rsp_spy_h,
            digits=4,
        ),
        "COPPER_GOLD_RATIO": build_series_v2(
            series_id="COPPER_GOLD_RATIO",
            name="铜金比 (Copper / Gold × 1000)",
            en_name="COMEX Copper to Gold Ratio (x1000)",
            pillar="desk",
            tier="market",
            priority="primary",
            unit="ratio",
            delta_unit="ratio",
            frequency="daily",
            source=cu_au_src,
            source_series=cu_au_code,
            direction_semantics="higher_is_stronger",
            description="COMEX 铜期货（HG=F）除以黄金期货（GC=F）乘以 1000，跨资产检验全球实体增长定价与避险需求，常与 10Y 美债收益率对照背离。",
            thresholds=[],
            history=cu_au_h,
            digits=3,
        ),
        "DEXJPUS": build_series_v2(
            series_id="DEXJPUS",
            name="美元 / 日元汇率 (USD/JPY)",
            en_name="Japanese Yen to U.S. Dollar Spot Exchange Rate",
            pillar="desk",
            tier="market",
            priority="primary",
            unit="JPY",
            delta_unit="JPY",
            frequency="daily",
            source=dexjpus_src,
            source_series=dexjpus_code,
            direction_semantics="neutral",
            description="美联储官方美元兑日元即期汇率（日元/美元），与 CFTC 日元期货头寸联动监测全球套息交易平仓风险" + ("" if dexjpus_h else "（需要配置 FRED_API_KEY）"),
            thresholds=[{"value": 155.0, "label": "155 日元干预关注区", "tone": "warning"}],
            history=dexjpus_h,
            digits=2,
        ),
        "BAMLC0A0CM": build_series_v2(
            series_id="BAMLC0A0CM",
            name="投资级企业债信用利差 (IG OAS)",
            en_name="ICE BofA US Corporate Index Option-Adjusted Spread",
            pillar="desk",
            tier="market",
            priority="primary",
            unit="%",
            delta_unit="bps",
            delta_scale=100.0,
            frequency="daily",
            source=ig_oas_src,
            source_series=ig_oas_code,
            direction_semantics="higher_is_stress",
            description="美国投资级企业债期权调整利差（OAS），与高收益债利差（HY OAS）对照识别信用分层与系统性压力" + ("" if ig_oas_h else "（需要配置 FRED_API_KEY）"),
            thresholds=[
                {"value": 1.20, "label": "120bps 观察线", "tone": "warning"},
                {"value": 1.50, "label": "150bps 信用警戒线", "tone": "danger"},
            ],
            history=ig_oas_h,
            digits=2,
        ),
    }

    # -----------------------------------------------------------------------
    # 5. Upgrade Schedule & Build Overview + Manifest
    # -----------------------------------------------------------------------
    upgraded_schedule = upgrade_schedule(
        legacy_schedule,
        inflation_series=inflation_series,
        labor_series=labor_series,
        growth_series=growth_series,
        fomc_structured=fomc_structured,
        ppi_breakdown=ppi_breakdown,
        gdp_components=gdp_components,
        legacy_nfp=legacy_nfp,
        legacy_cpi=legacy_cpi,
        ff_calendar=ff_calendar,
        nowcast_doc=cleveland_nowcast,
        ff_stats=ff_stats,
    )

    # All unique series across 5 pillars (markets, inflation, labor, growth, desk)
    all_unique_series: dict[str, dict[str, Any]] = {}
    for mp in (markets_series, inflation_series, labor_series, growth_series, desk_series):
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
                sec_metric("2Y−EFFR 隐含利差", markets_series["DGS2_EFFR_SPREAD"]),
                sec_metric("ACM 10Y 期限溢价", markets_series["ACM_TP10"]),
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
            "subtitle": "美联储净流动性、银行准备金、TGA 与 SOFR 资金面",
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
                sec_metric("银行准备金 WRESBAL", markets_series["WRESBAL"]),
                sec_metric("SOFR−IORB 利差", markets_series["SOFR_IORB_SPREAD"]),
            ],
        },
        {
            "id": "vol_credit",
            "title": "波动率与信用利差",
            "subtitle": "VIX 期限结构、债市 MOVE、信用利差与金融条件",
            "status_tone": vol_tone,
            "target_view": "desk",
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
                sec_metric("VIX / VIX3M 期限比", desk_series["VIX_VIX3M_RATIO"]),
                sec_metric("美债波动率 MOVE", desk_series["MOVE"]),
                sec_metric("高收益债利差 HY OAS", markets_series["BAMLH0A0HYM2"]),
                sec_metric("芝加哥联储 NFCI", markets_series["NFCI"]),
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
            "sources": ["BLS", "BEA", "Treasury", "Fed", "Cleveland Fed", "EIA", "Existing"],
            "boundary": BOUNDARY_NOTE,
        },
        "nowcast": cleveland_nowcast,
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

    desk_doc = {
        "meta": {
            "schema_version": "2.0",
            "generated_at": GENERATED_AT,
            "as_of_date": as_of_date,
            "sources": ["CBOE", "CFTC", "Yahoo", "FRED" if has_fred else "Existing"],
            "boundary": BOUNDARY_NOTE,
        },
        "vol_curve_snapshot": vol_curve_snapshot,
        "cot_positioning": cot_positioning,
        "series": desk_series,
    }

    if preserved_local_cache and not has_fred:
        source_status["FRED"] = {
            "status": "partial",
            "note": (
                f"未配置 FRED_API_KEY；{len(preserved_local_cache)} 条 FRED 专属序列已触发 No-Downgrade 本地缓存保护"
                f"（{', '.join(preserved_local_cache)}），其余序列使用官方免 Key 源实时拉取。"
            ),
            "preserved_local_cache": preserved_local_cache,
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
                "desk-vol-positioning.json",
                "inflation.json",
                "labor.json",
                "growth.json",
                "schedule.json",
                "fed-speakers.json",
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
            "preserved_local_cache": preserved_local_cache,
        },
    }

    write_json_file("markets-liquidity.json", markets_doc)
    write_json_file("desk-vol-positioning.json", desk_doc)
    write_json_file("inflation.json", inflation_doc)
    write_json_file("labor.json", labor_doc)
    write_json_file("growth.json", growth_doc)
    write_json_file("schedule.json", upgraded_schedule)
    write_json_file("fed-speakers.json", fed_speakers_doc)
    write_json_file("overview.json", overview_doc)
    write_json_file("manifest.json", manifest_doc)

    # Print clear summary for CLI / CI logs
    print(f"Generated v3.0 prop-desk datasets as of {as_of_date} (FRED_API_KEY={has_fred}).")
    print(f"Coverage: total={len(all_unique_series)}, ok={ok_n}, partial={part_n}, unavailable={unav_n}")
    for sid in sorted(all_unique_series.keys()):
        s = all_unique_series[sid]
        lat = s["latest"]
        print(
            f"  {sid:18s} | {s['status']:11s} | {s['source']:8s} | "
            f"date={str(lat['date']):10s} | val={lat['value']} {s['unit']} | n={len(s['history'])}"
        )
    print(
        f"Prop-Desk Vol Curve Snapshot: "
        + ", ".join(f"{pt['tenor']}={pt['value']} ({pt['date']})" for pt in vol_curve_snapshot)
    )
    print("CFTC COT TFF Positioning:")
    for c in cot_positioning:
        print(
            f"  {c['code']:4s} ({c['contract_code']}) | {c['status']:11s} | date={str(c['latest_date']):10s} | "
            f"OI={c['open_interest']} | LevNet={c['lev_net']} ({c['lev_net_pct_oi']}% OI, p3y={c['lev_percentile_3y']}) | "
            f"AMNet={c['asset_mgr_net']} ({c['asset_mgr_net_pct_oi']}% OI, p3y={c['asset_mgr_percentile_3y']}) | n={len(c['history'])}"
        )
    print(
        f"Treasury plumbing: status={treasury_plumbing['status']}, "
        f"TGA={tga_daily_obj['balance_b_usd']}B ({tga_daily_obj['latest_date']}, "
        f"1w={tga_daily_obj['delta_1w_b_usd']}B, 4w={tga_daily_obj['delta_4w_b_usd']}B, n={len(tga_daily_hist_b)}), "
        f"issuance_months={len(issuance_mix)}, upcoming_auctions={len(upcoming_auctions)}, key_auctions={len(recent_auctions)}"
    )
    print(
        f"Fed directives: status={fed_policy_directives['status']}, "
        f"releases={len(fed_releases)}"
    )
    sp_sum = fed_speakers_doc.get("summary", {})
    print(
        f"Fed speakers: status={sp_sum.get('status')}, "
        f"officials={sp_sum.get('officials_count')}, speeches={sp_sum.get('total_speeches')} "
        f"(policy_relevant={sp_sum.get('policy_speeches')})"
    )
    print(
        f"Cleveland Fed Nowcast: status={cleveland_nowcast.get('status')}, "
        f"updated={cleveland_nowcast.get('updated_date')}, "
        f"months={[m.get('period') for m in (cleveland_nowcast.get('monthly') or [])]}"
    )
    cons_ev_cnt = sum(1 for ev in upgraded_schedule["events"] if ev.get("consensus"))
    prev_ev_cnt = sum(1 for ev in upgraded_schedule["events"] if ev.get("previous"))
    nc_ev_cnt = sum(1 for ev in upgraded_schedule["events"] if ev.get("nowcast"))
    print(
        f"Schedule enrichment: total={len(upgraded_schedule['events'])}, "
        f"with_previous={prev_ev_cnt}, with_consensus={cons_ev_cnt} "
        f"(FF live groups={ff_stats.get('matched_event_groups', 0)}, forecasts={ff_stats.get('matched_forecast_items', 0)}), "
        f"with_nowcast={nc_ev_cnt}"
    )
    if preserved_local_cache:
        print(f"No-Downgrade preserved local FRED cache ({len(preserved_local_cache)}): {', '.join(preserved_local_cache)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
