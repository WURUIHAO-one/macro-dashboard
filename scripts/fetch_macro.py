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

import calendar
import concurrent.futures
import csv
import datetime
from decimal import Decimal, ROUND_HALF_UP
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
import zlib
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
HISTORY_CUTOFF_20Y = "2006-01-01"
HISTORY_CUTOFF_6Y = (TODAY_UTC - datetime.timedelta(days=365 * 6 + 60)).isoformat()
HISTORY_CUTOFF_5Y = (TODAY_UTC - datetime.timedelta(days=365 * 5 + 45)).isoformat()
HISTORY_CUTOFF_3Y = (TODAY_UTC - datetime.timedelta(days=365 * 3 + 30)).isoformat()

STRUCTURAL_20Y_IDS = {
    "BAMLH0A0HYM2",
    "BAMLC0A0CM",
    "NFCI",
    "DFII10",
    "ACM_TP10",
    "T10Y2Y",
    "UNRATE",
}

TACTICAL_3Y_IDS = {
    "VIXCLS",
    "VIX9D",
    "VIX3M",
    "VVIX",
    "SKEW",
    "VIX_VIX3M_RATIO",
    "VIX9D_VIX_RATIO",
    "MOVE",
    "SOFR_IORB_SPREAD",
    "SOFR_99_MEDIAN_SPREAD",
    "SRF_USAGE",
    "WLCFLPCL",
    "WTREGEN",
    "RRPONTSYD",
    "WRESBAL",
    "CP_TBILL_SPREAD",
    "DGS2_EFFR_SPREAD",
    "IWM_SPY_RATIO",
    "RSP_SPY_RATIO",
    "SMH",
    "SMH_SPY_RATIO",
    "SMH_RV_20D",
    "COPPER_GOLD_RATIO",
    "DEXJPUS",
}

ZQ_MONTH_CODES = {
    1: "F",
    2: "G",
    3: "H",
    4: "J",
    5: "K",
    6: "M",
    7: "N",
    8: "Q",
    9: "U",
    10: "V",
    11: "X",
    12: "Z",
}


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


FRESHNESS_MAX_AGE_DAYS: dict[str, int] = {
    "daily": 7,
    "weekly": 18,
    "monthly": 62,
    "quarterly": 130,
    "quarterly_nowcast": 35,
}

SERIES_FRESHNESS_OVERRIDES: dict[str, tuple[int, str]] = {
    # NY Fed ACM Term Premia updates on a monthly/irregular publication cadence
    "ACM_TP10": (35, "NY Fed ACM 期限溢价按月度/不定期批次发布（35天 SLA）"),
}


def format_quarter_label(iso_date: str | None) -> str | None:
    """Convert quarter-start ISO date (e.g. '2026-07-01') to '2026 Q3'."""
    if not iso_date or len(str(iso_date)) < 7:
        return None
    try:
        dt = datetime.date.fromisoformat(str(iso_date)[:10])
    except ValueError:
        return None
    q = (dt.month - 1) // 3 + 1
    return f"{dt.year} Q{q}"


def clean_zero(val: float, digits: int | None = None) -> float:
    """Round (optional) and normalize negative zero (-0.0 / -0.00) strictly to 0.0."""
    num = float(val)
    if digits is not None:
        num = round(num, digits)
    if abs(num) < 1e-12 or num == 0.0:
        return 0.0
    return num


def fmt_sep_rate(val: float | None) -> str:
    """Format Fed policy / SEP rate with exact 0.125% precision (3dp if non-zero thousandths, else 2dp; half-up)."""
    if val is None or not math.isfinite(float(val)):
        return "N/A"
    d3 = Decimal(str(float(val))).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
    if d3 == 0:
        d3 = Decimal("0.000")
    thousandths = int((abs(d3) * Decimal("1000")) % Decimal("10"))
    if thousandths != 0:
        return f"{d3:.3f}%"
    d2 = d3.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{d2:.2f}%"


def fmt_gap_bp(val: float | None, suffix: str = "bp") -> str:
    """Format market-vs-SEP bps gap with exact 0.5bp/0.1bp half-up precision (no Python banker's rounding)."""
    if val is None or not math.isfinite(float(val)):
        return "N/A"
    d1 = Decimal(str(float(val))).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    if d1 == 0:
        return f"0{suffix}"
    sign = "+" if d1 > 0 else "-"
    abs_d1 = abs(d1)
    tenths = int((abs_d1 * Decimal("10")) % Decimal("10"))
    if tenths == 0:
        return f"{sign}{int(abs_d1)}{suffix}"
    return f"{sign}{abs_d1:.1f}{suffix}"


def rnum(val: float | None, digits: int = 2) -> float | None:
    if val is None or not math.isfinite(val):
        return None
    return clean_zero(val, digits)


def compute_freshness_meta(
    latest_date: str | None,
    frequency: str,
    ref_date: datetime.date | None = None,
    *,
    series_id: str | None = None,
    used_cache: bool = False,
    used_fallback: bool = False,
    fallback_reason: str | None = None,
    status: str = "ok",
) -> tuple[str, str]:
    """Classify provenance freshness strictly by period-end frequency SLA without false alarms.

    Returns (freshness, freshness_note) where freshness in {'live', 'cached', 'fallback', 'stale'}.
    """
    ref = ref_date or TODAY_UTC
    freq_key = str(frequency or "daily").lower()
    override = SERIES_FRESHNESS_OVERRIDES.get(str(series_id or ""))
    max_age = override[0] if override else FRESHNESS_MAX_AGE_DAYS.get(freq_key, 35)
    cadence_note = override[1] if override else None

    if status == "unavailable" or not latest_date:
        return "stale", "官方数据源暂未返回有效读数"

    try:
        dt = datetime.date.fromisoformat(str(latest_date)[:10])
    except ValueError:
        return "stale", f"最新日期格式异常（{latest_date}）"

    # Compute lag from observation period end (NOT period start) for monthly/quarterly/nowcast series
    if freq_key == "monthly":
        period_end = dt + datetime.timedelta(days=31)
        age_days = max(0, (ref - period_end).days)
    elif freq_key == "quarterly":
        period_end = dt + datetime.timedelta(days=92)
        age_days = max(0, (ref - period_end).days)
    elif freq_key == "quarterly_nowcast":
        period_end = dt + datetime.timedelta(days=92)
        age_days = max(0, (ref - period_end).days)
    else:
        age_days = max(0, (ref - dt).days)

    if used_cache:
        if age_days > max_age:
            return (
                "cached",
                f"No-Downgrade 本地缓存（截至 {latest_date}，期末已滞后 {age_days} 天；配置主源或恢复连通后自动刷新）",
            )
        return (
            "cached",
            f"No-Downgrade 本地缓存快照（截至 {latest_date}，保留最近一次官方健康读数）",
        )
    if age_days > max_age:
        return (
            "stale",
            f"数据滞后 {age_days} 天（最新 {latest_date}，{freq_key} 期末 SLA 阈值 {max_age} 天）",
        )
    if used_fallback:
        return (
            "fallback",
            fallback_reason or f"已启用官方备用源降级直连（截至 {latest_date}）",
        )
    if cadence_note:
        return "live", f"{cadence_note}（截至 {latest_date}）"
    if freq_key == "quarterly_nowcast":
        q_lbl = format_quarter_label(latest_date) or latest_date
        return "live", f"官方当季实时预测（{q_lbl} 实时更新）"
    return "live", f"官方实时直连新鲜数据（截至 {latest_date}）"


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
    first_dt = datetime.date.fromisoformat(history[0]["date"])
    latest_dt = datetime.date.fromisoformat(history[-1]["date"])
    span_years = (latest_dt - first_dt).days / 365.25
    # Hard sample-span gate: never emit a fake 5Y/3Y percentile on truncated samples (e.g. FRED 3Y-capped OAS)
    if years >= 5 and span_years < 4.4:
        return None
    if years >= 3 and span_years < 2.4:
        return None
    cutoff = (latest_dt - datetime.timedelta(days=int(years * 365.25))).isoformat()
    window = [p["value"] for p in history if p["date"] >= cutoff]
    if len(window) < 12:
        return None
    latest_val = history[-1]["value"]
    rank = sum(1 for v in window if v <= latest_val) / len(window) * 100.0
    return round(rank, 1)


def compute_20y_stats(
    long_history: list[dict[str, Any]] | None,
) -> tuple[float | None, float | None, float | None]:
    """Compute scalar (percentile_20y, zscore_20y, sample_years) from full 20Y history.
    Returns (None, None, None) if effective span < 10.0 years or < 40 observations.
    Never leaks 20Y array into serialized JSON.
    """
    if not long_history or len(long_history) < 40:
        return None, None, None
    first_dt = datetime.date.fromisoformat(long_history[0]["date"])
    last_dt = datetime.date.fromisoformat(long_history[-1]["date"])
    span_years = round((last_dt - first_dt).days / 365.25, 1)
    if span_years < 10.0:
        return None, None, None
    cutoff_20y = (last_dt - datetime.timedelta(days=int(20 * 365.25))).isoformat()
    vals = [p["value"] for p in long_history if p["date"] >= cutoff_20y]
    if len(vals) < 40:
        return None, None, None
    latest_v = vals[-1]
    pct = round(sum(1 for v in vals if v <= latest_v) / len(vals) * 100.0, 1)
    mean_v = statistics.mean(vals)
    std_v = statistics.stdev(vals) if len(vals) >= 2 else 0.0
    zscore = clean_zero((latest_v - mean_v) / std_v, 2) if std_v > 1e-12 else 0.0
    return pct, zscore, min(20.0, span_years)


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
    long_history: list[dict[str, Any]] | None = None,
    cached_20y: tuple[float | None, float | None, float | None] | None = None,
    regime_basis: str | None = None,
    status_override: str | None = None,
    freshness: str | None = None,
    freshness_note: str | None = None,
    used_cache: bool = False,
    used_fallback: bool = False,
    fallback_reason: str | None = None,
    yoy: float | None = None,
    mom: float | None = None,
    ann_3m: float | None = None,
    ann_6m: float | None = None,
    consensus: float | None = None,
    surprise: float | None = None,
    period_label: str | None = None,
    digits: int = 2,
    delta_scale: float = 1.0,
) -> dict[str, Any]:
    raw_hist = history or []
    # Iron Rule: always truncate serialized history to 5Y window (anti-bloat)
    hist = [
        {"date": p["date"], "value": clean_zero(p["value"], digits)}
        for p in raw_hist
        if p["date"] >= HISTORY_CUTOFF_5Y
    ]
    if not hist and raw_hist:
        hist = [{"date": p["date"], "value": clean_zero(p["value"], digits)} for p in raw_hist]
    hist_mom = [{"date": p["date"], "value": clean_zero(p["value"], 2)} for p in (history_mom or [])]
    hist_3m = [{"date": p["date"], "value": clean_zero(p["value"], 2)} for p in (history_3m_ann or [])]

    resolved_basis = regime_basis
    if resolved_basis is None:
        if series_id in STRUCTURAL_20Y_IDS:
            resolved_basis = "20y_structural"
        elif series_id in TACTICAL_3Y_IDS:
            resolved_basis = "3y_tactical"
        else:
            resolved_basis = "5y_cycle"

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
            "percentile_20y": None,
            "zscore_20y": None,
            "regime_basis": resolved_basis,
            "regime_sample_years": None,
            "consensus": consensus,
            "surprise": None,
        }
    else:
        cur = hist[-1]
        prev = hist[-2] if len(hist) >= 2 else None
        delta_val = (
            clean_zero((cur["value"] - prev["value"]) * delta_scale, digits if delta_scale == 1.0 else 1)
            if prev is not None
            else None
        )
        surp = surprise
        if surp is None and consensus is not None:
            surp = clean_zero(cur["value"] - consensus, digits)
        p20, z20, yrs20 = (None, None, None)
        if series_id in STRUCTURAL_20Y_IDS or long_history:
            p20, z20, yrs20 = compute_20y_stats(long_history or raw_hist)
            if p20 is None and cached_20y and cached_20y[0] is not None:
                p20, z20, yrs20 = cached_20y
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
            "percentile_20y": p20,
            "zscore_20y": rnum(z20, 2) if z20 is not None else None,
            "regime_basis": resolved_basis,
            "regime_sample_years": yrs20,
            "consensus": rnum(consensus, digits) if consensus is not None else None,
            "surprise": rnum(surp, digits) if surp is not None else None,
        }
        if period_label:
            latest_obj["period_label"] = period_label
        if frequency == "monthly" and prev is not None:
            gap_days = (
                datetime.date.fromisoformat(cur["date"]) - datetime.date.fromisoformat(prev["date"])
            ).days
            if gap_days > 45:
                latest_obj["delta_span_months"] = int(round(gap_days / 30.0))

    auto_fresh, auto_note = compute_freshness_meta(
        latest_obj["date"],
        frequency,
        series_id=series_id,
        used_cache=used_cache,
        used_fallback=used_fallback,
        fallback_reason=fallback_reason,
        status=status,
    )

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
        "freshness": freshness or auto_fresh,
        "freshness_note": freshness_note or auto_note,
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
        if i > 0:
            time.sleep(0.35)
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
    nom_cols = {
        "3 mo": "DGS3MO",
        "6 mo": "DGS6MO",
        "1 yr": "DGS1",
        "2 yr": "DGS2",
        "5 yr": "DGS5",
        "10 yr": "DGS10",
    }
    real_cols = {"5 yr": "DFII5", "10 yr": "DFII10"}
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
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        futs = [pool.submit(fetch_one, k, y) for k, y in jobs]
        for fut in concurrent.futures.as_completed(futs):
            try:
                kind, text = fut.result()
            except Exception:
                continue
            reader = csv.DictReader(io.StringIO(text))
            mapping = nom_cols if kind == "daily_treasury_yield_curve" else real_cols
            for row in reader:
                dt = parse_mmddyyyy(row.get("Date", "") or row.get("DATE", ""))
                if not dt:
                    continue
                lower_row = {str(k).strip().lower(): v for k, v in row.items() if k}
                for col_low, target in mapping.items():
                    val = safe_float(lower_row.get(col_low))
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


def parse_nyfed_srf_payload(doc: dict[str, Any], start_date: str = "") -> list[tuple[str, float]]:
    """Parse NY Fed Repo Operations JSON for Standing Repo Facility (SRF) daily accepted volume (B USD).

    Rules:
    - Strictly filter operationType == 'Repo' and term == 'Overnight' (excludes Reverse Repo / ON RRP and Term Repos).
    - Exclude operational readiness Small Value Exercises (SVE) identified in 'note'.
    - Aggregate multiple same-day operations (morning + afternoon SRF) by summing totalAmtAccepted.
    - Preserve valid $0.000B accepted volume days (liquidity ample != unavailable).
    - Convert raw USD dollars to Billions of USD (B USD, 3 decimal places).
    """
    ops = doc.get("repo", {}).get("operations", [])
    if not isinstance(ops, list):
        return []
    by_date_usd: dict[str, float] = {}
    for op in ops:
        if not isinstance(op, dict):
            continue
        if str(op.get("operationType") or "").strip() != "Repo":
            continue
        if str(op.get("term") or "").strip() != "Overnight":
            continue
        note_low = str(op.get("note") or "").lower()
        if "small value exercise" in note_low:
            continue
        d = (op.get("operationDate") or "")[:10]
        if not d or (start_date and d < start_date):
            continue
        amt = safe_float(op.get("totalAmtAccepted"))
        if amt is None or amt < 0:
            continue
        by_date_usd[d] = by_date_usd.get(d, 0.0) + amt
    return [(d, clean_zero(total_usd / 1_000_000_000.0, 3)) for d, total_usd in sorted(by_date_usd.items())]


def fetch_nyfed_srf(start_date: str) -> list[tuple[str, float]]:
    """Fetch daily NY Fed Standing Repo Facility (SRF) accepted volume (Billions of USD)."""
    url = f"https://markets.newyorkfed.org/api/rp/results/search.json?startDate={start_date}&operationTypes=Repo"
    raw = http_get(url, timeout=25)
    doc = json.loads(raw.decode("utf-8"))
    return parse_nyfed_srf_payload(doc, start_date=start_date)


def parse_nyfed_sofr_payload(
    doc: dict[str, Any], start_date: str = ""
) -> dict[str, list[tuple[str, float]]]:
    """Parse NY Fed SOFR JSON into rate (median), p75, p99 (%) and 99th-median spread (bps)."""
    rate_by_date: dict[str, float] = {}
    p75_by_date: dict[str, float] = {}
    p99_by_date: dict[str, float] = {}
    spread_by_date: dict[str, float] = {}
    for row in doc.get("refRates", []):
        if not isinstance(row, dict):
            continue
        d = (row.get("effectiveDate") or "")[:10]
        if not d or (start_date and d < start_date):
            continue
        rate = safe_float(row.get("percentRate"))
        p75 = safe_float(row.get("percentPercentile75"))
        p99 = safe_float(row.get("percentPercentile99"))
        if rate is not None:
            rate_by_date[d] = rate
        if p75 is not None:
            p75_by_date[d] = p75
        if p99 is not None:
            p99_by_date[d] = p99
        if rate is not None and p99 is not None:
            spread_by_date[d] = clean_zero((p99 - rate) * 100.0, 1)
    return {
        "rate": sorted(rate_by_date.items()),
        "p75": sorted(p75_by_date.items()),
        "p99": sorted(p99_by_date.items()),
        "spread_99_median": sorted(spread_by_date.items()),
    }


def fetch_nyfed_sofr_full(start_date: str) -> dict[str, list[tuple[str, float]]]:
    """Fetch NY Fed official daily SOFR rate + 75th/99th percentiles + 99th-median spread (bps)."""
    end_date = TODAY_UTC.isoformat()
    url = (
        f"https://markets.newyorkfed.org/api/rates/secured/sofr/search.json"
        f"?startDate={start_date}&endDate={end_date}"
    )
    raw = http_get(url, timeout=22)
    doc = json.loads(raw.decode("utf-8"))
    return parse_nyfed_sofr_payload(doc, start_date=start_date)


def convert_millions_to_billions(
    pts: list[tuple[str, float]], digits: int = 3
) -> list[tuple[str, float]]:
    """Convert raw Millions of USD observations (e.g., FRED WLCFLPCL / H.4.1) to Billions of USD."""
    out: list[tuple[str, float]] = []
    for d, v in pts:
        fv = safe_float(v)
        if d and fv is not None:
            out.append((d, clean_zero(fv / 1000.0, digits)))
    return out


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


EIA_INVENTORY_SOURCES: dict[str, dict[str, str]] = {
    "crude_commercial": {
        "code": "WCESTUS1",
        "name": "美国商业原油库存（不含 SPR）",
        "en_name": "US Commercial Crude Oil Ending Stocks (ex-SPR)",
        "url": "https://www.eia.gov/dnav/pet/hist_xls/WCESTUS1w.xls",
    },
    "gasoline_total": {
        "code": "WGTSTUS1",
        "name": "美国汽油总库存",
        "en_name": "US Total Motor Gasoline Ending Stocks",
        "url": "https://www.eia.gov/dnav/pet/hist_xls/WGTSTUS1w.xls",
    },
}


def fetch_eia_weekly_inventory(url: str, start_date: str) -> list[tuple[str, float]]:
    """Fetch official EIA weekly petroleum stocks XLS (Thousand Barrels -> Million Barrels)."""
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
        val_kbbl = safe_float(row.get(1))
        if not isinstance(raw_d, (int, float)) or raw_d < 20000 or val_kbbl is None or val_kbbl <= 0:
            continue
        iso = (d0 + datetime.timedelta(days=int(round(raw_d)))).isoformat()
        if iso >= start_date:
            out.append((iso, clean_zero(val_kbbl / 1000.0, 2)))
    return out


def compute_seasonal_inventory(
    pts: list[tuple[str, float]],
    *,
    code: str,
    name: str,
    en_name: str,
    source_url: str,
    ref_date: datetime.date | None = None,
) -> dict[str, Any]:
    """Precompute 5-year seasonal band (min/avg/max excluding current year) and latest 52W deviation."""
    clean = sorted({d: float(v) for d, v in pts if d and math.isfinite(v) and v > 0}.items())
    if len(clean) < 52:
        fr, fn = compute_freshness_meta(None, "weekly", ref_date=ref_date, status="unavailable")
        return {
            "code": code,
            "name": name,
            "en_name": en_name,
            "unit": "M bbl",
            "source": "EIA",
            "source_url": source_url,
            "status": "unavailable",
            "freshness": fr,
            "freshness_note": fn,
            "latest_date": None,
            "latest_week": None,
            "latest_mbbl": None,
            "delta_1w_mbbl": None,
            "avg_5y_mbbl": None,
            "min_5y_mbbl": None,
            "max_5y_mbbl": None,
            "vs_5y_avg_mbbl": None,
            "vs_5y_avg_pct": None,
            "baseline_years": [],
            "recent_52w": [],
        }

    latest_date, latest_val = clean[-1]
    prev_val = clean[-2][1] if len(clean) >= 2 else None
    latest_dt = datetime.date.fromisoformat(latest_date)
    cur_iso_year = latest_dt.isocalendar().year
    baseline_years = list(range(cur_iso_year - 5, cur_iso_year))
    baseline_set = set(baseline_years)

    def _iso_year_week(iso_d: str) -> tuple[int, int]:
        iso = datetime.date.fromisoformat(iso_d).isocalendar()
        wk = 52 if iso.week > 52 else iso.week
        return iso.year, wk

    by_week_year: dict[int, dict[int, list[float]]] = {w: {} for w in range(1, 53)}
    for d, v in clean:
        iyr, iwk = _iso_year_week(d)
        if iyr in baseline_set:
            by_week_year[iwk].setdefault(iyr, []).append(v)

    week_stats: dict[int, tuple[float | None, float | None, float | None]] = {}
    for w in range(1, 53):
        yr_map = by_week_year[w]
        arr = [statistics.mean(vals) for vals in yr_map.values() if vals]
        if not arr:
            # Neighbor week fallback if week 52 had sparse prints
            fb_map = by_week_year.get(max(1, w - 1), {}) or by_week_year.get(min(52, w + 1), {})
            arr = [statistics.mean(vals) for vals in fb_map.values() if vals]
        if arr:
            week_stats[w] = (
                clean_zero(min(arr), 2),
                clean_zero(statistics.mean(arr), 2),
                clean_zero(max(arr), 2),
            )
        else:
            week_stats[w] = (None, None, None)

    recent_52w: list[dict[str, Any]] = []
    for d, v in clean[-52:]:
        _, w = _iso_year_week(d)
        lo_5, avg_5, hi_5 = week_stats[w]
        recent_52w.append(
            {
                "date": d,
                "week": w,
                "value": clean_zero(v, 2),
                "min_5y": lo_5,
                "avg_5y": avg_5,
                "max_5y": hi_5,
            }
        )

    _, cur_w = _iso_year_week(latest_date)
    lo_cur, avg_cur, hi_cur = week_stats[cur_w]
    vs_mbbl = clean_zero(latest_val - avg_cur, 2) if avg_cur is not None else None
    vs_pct = clean_zero((latest_val / avg_cur - 1.0) * 100.0, 2) if (avg_cur and avg_cur > 0) else None
    d1w = clean_zero(latest_val - prev_val, 2) if prev_val is not None else None
    fr, fn = compute_freshness_meta(latest_date, "weekly", ref_date=ref_date, status="ok")

    return {
        "code": code,
        "name": name,
        "en_name": en_name,
        "unit": "M bbl",
        "source": "EIA",
        "source_url": source_url,
        "status": "ok",
        "freshness": fr,
        "freshness_note": fn,
        "latest_date": latest_date,
        "latest_week": cur_w,
        "latest_mbbl": clean_zero(latest_val, 2),
        "delta_1w_mbbl": d1w,
        "avg_5y_mbbl": avg_cur,
        "min_5y_mbbl": lo_cur,
        "max_5y_mbbl": hi_cur,
        "vs_5y_avg_mbbl": vs_mbbl,
        "vs_5y_avg_pct": vs_pct,
        "baseline_years": baseline_years,
        "recent_52w": recent_52w,
    }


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
    """Fetch MOVE, DXY and cross-asset ETF/futures daily closes (incl. SMH) from Yahoo Finance."""
    symbols = ["^MOVE", "DX-Y.NYB", "IWM", "SPY", "RSP", "SMH", "HG=F", "GC=F"]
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


def parse_japan_mof_jgb_csv(csv_text: str, start_date: str = "") -> list[tuple[str, float]]:
    """Parse Japan Ministry of Finance official daily JGB yield curve CSV and extract 10Y (%) series."""
    lines = csv_text.splitlines()
    header_idx: int | None = None
    for idx, line in enumerate(lines[:10]):
        if line.strip().lower().startswith("date,"):
            header_idx = idx
            break
    if header_idx is None:
        return []
    reader = csv.DictReader(io.StringIO("\n".join(lines[header_idx:])))
    by_date: dict[str, float] = {}
    for row in reader:
        raw_d = (row.get("Date") or row.get("DATE") or "").strip()
        if not raw_d:
            continue
        m = re.match(r"^(\d{4})[/-](\d{1,2})[/-](\d{1,2})$", raw_d)
        if not m:
            continue
        iso = f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
        if start_date and iso < start_date:
            continue
        v10 = safe_float(row.get("10Y"))
        if v10 is not None:
            by_date[iso] = clean_zero(v10, 3)
    return sorted(by_date.items())


def fetch_japan_mof_jgb_10y(start_date: str) -> list[tuple[str, float]]:
    """Fetch official daily Japan 10Y JGB yield from Japan Ministry of Finance (historical + current month)."""
    urls = [
        "https://www.mof.go.jp/english/policy/jgbs/reference/interest_rate/historical/jgbcme_all.csv",
        "https://www.mof.go.jp/english/policy/jgbs/reference/interest_rate/jgbcme.csv",
    ]
    merged: dict[str, float] = {}
    for url in urls:
        try:
            raw = http_get(url, timeout=22, headers={"User-Agent": BROWSER_USER_AGENT}, retries=2)
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = raw.decode("cp932", errors="replace")
            for d, v in parse_japan_mof_jgb_csv(text, start_date=start_date):
                merged[d] = v
        except Exception as exc:
            print(f"[WARN] Japan MOF JGB CSV failed ({url}): {exc}", file=sys.stderr)
    return sorted(merged.items())


def compute_rolling_realized_vol(
    pts: list[tuple[str, float]],
    *,
    window: int = 20,
    digits: int = 2,
    min_date: str = HISTORY_CUTOFF_5Y,
) -> list[dict[str, Any]]:
    """Compute rolling N-trading-day annualized realized volatility (%).

    Formula matches compute_spy_vol_cone identically:
        std(ln(P_t / P_{t-1}), ddof=1) * sqrt(252) * 100
    """
    clean = sorted({d: float(v) for d, v in pts if d and math.isfinite(v) and v > 0}.items())
    if len(clean) < window + 1:
        return []
    log_rets: list[float] = []
    ret_dates: list[str] = []
    for i in range(1, len(clean)):
        p0 = clean[i - 1][1]
        p1 = clean[i][1]
        if p0 > 0 and p1 > 0:
            log_rets.append(math.log(p1 / p0))
            ret_dates.append(clean[i][0])
    if len(log_rets) < window:
        return []
    ann_factor = math.sqrt(252.0) * 100.0
    out: list[dict[str, Any]] = []
    for end_i in range(window, len(log_rets) + 1):
        d = ret_dates[end_i - 1]
        if min_date and d < min_date:
            continue
        seg = log_rets[end_i - window : end_i]
        rv = statistics.stdev(seg) * ann_factor
        out.append({"date": d, "value": clean_zero(rv, digits)})
    return out


def _linear_quantile(sorted_vals: list[float], q: float) -> float:
    """Compute linear-interpolated quantile q in [0, 1] from non-empty sorted list."""
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = max(0.0, min(1.0, q)) * (len(sorted_vals) - 1)
    lo = int(math.floor(pos))
    hi = min(len(sorted_vals) - 1, lo + 1)
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def compute_spy_vol_cone(
    spy_pts: list[tuple[str, float]],
    *,
    vix9d_val: float | None = None,
    vix_val: float | None = None,
    vix3m_val: float | None = None,
    vix9d_pts: list[dict[str, Any]] | list[tuple[str, float]] | None = None,
    vix_pts: list[dict[str, Any]] | list[tuple[str, float]] | None = None,
    vix3m_pts: list[dict[str, Any]] | list[tuple[str, float]] | None = None,
    ref_date: datetime.date | None = None,
) -> dict[str, Any]:
    """Precompute compact 5Y SPY Realized Volatility Cone (10D/20D/60D/120D) vs Current IV & VRP.

    When daily IV histories (vix9d_pts / vix_pts / vix3m_pts) are supplied, strictly align SPY RV
    and all IV readings on the exact latest common trading date (eliminating T-1 / T-2 VRP skew).
    """
    clean = sorted({d: float(v) for d, v in spy_pts if d and math.isfinite(v) and v > 0}.items())
    if len(clean) < 130:
        fr, fn = compute_freshness_meta(None, "daily", ref_date=ref_date, status="unavailable")
        return {
            "status": "unavailable",
            "underlying": "SPY",
            "source": "Yahoo SPY + CBOE VIX Surface",
            "as_of_date": None,
            "aligned_date": None,
            "sample_days": len(clean),
            "freshness": fr,
            "freshness_note": fn,
            "windows": [],
        }

    def _to_date_map(pts: list[dict[str, Any]] | list[tuple[str, float]] | None) -> dict[str, float]:
        out_m: dict[str, float] = {}
        for it in pts or []:
            if isinstance(it, dict):
                d_s, v_s = it.get("date"), safe_float(it.get("value"))
            else:
                d_s, v_s = it[0], safe_float(it[1])
            if d_s and v_s is not None:
                out_m[str(d_s)] = v_s
        return out_m

    m9 = _to_date_map(vix9d_pts)
    m30 = _to_date_map(vix_pts)
    m3m = _to_date_map(vix3m_pts)
    spy_dates = {d for d, _ in clean}

    aligned_date: str | None = None
    if m9 or m30 or m3m:
        common = set(spy_dates)
        for mp in (m9, m30, m3m):
            if mp:
                common &= set(mp.keys())
        if common:
            aligned_date = max(common)
            clean = [(d, v) for d, v in clean if d <= aligned_date]
            if aligned_date in m9:
                vix9d_val = m9[aligned_date]
            if aligned_date in m30:
                vix_val = m30[aligned_date]
            if aligned_date in m3m:
                vix3m_val = m3m[aligned_date]

    as_of = aligned_date or clean[-1][0]
    log_rets: list[float] = []
    for i in range(1, len(clean)):
        p0 = clean[i - 1][1]
        p1 = clean[i][1]
        if p0 > 0 and p1 > 0:
            log_rets.append(math.log(p1 / p0))

    ann_factor = math.sqrt(252.0) * 100.0
    window_specs = [
        (10, "10D", "VIX9D", vix9d_val),
        (20, "20D", "VIXCLS", vix_val),
        (60, "60D", "VIX3M", vix3m_val),
        (120, "120D", None, None),
    ]
    windows_out: list[dict[str, Any]] = []
    for w_days, w_label, iv_src, iv_raw in window_specs:
        if len(log_rets) < w_days + 5:
            continue
        rvs: list[float] = []
        for end_i in range(w_days, len(log_rets) + 1):
            seg = log_rets[end_i - w_days : end_i]
            rvs.append(statistics.stdev(seg) * ann_factor)
        if not rvs:
            continue
        cur_rv = rvs[-1]
        s_rvs = sorted(rvs)
        cur_pct = round(sum(1 for x in s_rvs if x <= cur_rv) / len(s_rvs) * 100.0, 1)
        iv_clean = clean_zero(iv_raw, 2) if (iv_raw is not None and math.isfinite(iv_raw)) else None
        vrp = clean_zero(iv_clean - cur_rv, 2) if iv_clean is not None else None
        windows_out.append(
            {
                "window": w_label,
                "days": w_days,
                "as_of": as_of,
                "aligned_date": as_of,
                "min": clean_zero(s_rvs[0], 2),
                "p25": clean_zero(_linear_quantile(s_rvs, 0.25), 2),
                "median": clean_zero(_linear_quantile(s_rvs, 0.50), 2),
                "p75": clean_zero(_linear_quantile(s_rvs, 0.75), 2),
                "max": clean_zero(s_rvs[-1], 2),
                "current_rv": clean_zero(cur_rv, 2),
                "current_rv_pct": cur_pct,
                "iv": iv_clean,
                "iv_source": iv_src,
                "iv_minus_rv": vrp,
            }
        )

    fr, fn = compute_freshness_meta(as_of, "daily", ref_date=ref_date, status="ok" if windows_out else "unavailable")
    return {
        "status": "ok" if len(windows_out) == 4 else ("partial" if windows_out else "unavailable"),
        "underlying": "SPY",
        "source": "Yahoo SPY + CBOE VIX Surface",
        "as_of_date": as_of,
        "aligned_date": as_of,
        "sample_days": len(clean),
        "freshness": fr,
        "freshness_note": fn,
        "windows": windows_out,
    }


def fetch_zq_fed_funds_futures(ref_date: datetime.date, months: int = 13) -> list[dict[str, Any]]:
    """Fetch next 12-13 months of CME 30-Day Fed Funds Futures (ZQ<M><YY>.CBT) via Yahoo Finance."""
    targets: list[tuple[int, int, str]] = []
    base_ym_idx = ref_date.year * 12 + (ref_date.month - 1) + 1
    for offset in range(months):
        idx = base_ym_idx + offset
        yr = idx // 12
        mo = idx % 12 + 1
        sym = f"ZQ{ZQ_MONTH_CODES[mo]}{yr % 100:02d}.CBT"
        targets.append((yr, mo, sym))

    def fetch_one(item: tuple[int, int, str]) -> dict[str, Any] | None:
        yr, mo, sym = item
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?range=1mo&interval=1d"
        try:
            raw = http_get(
                url,
                timeout=14,
                headers={"User-Agent": BROWSER_USER_AGENT, "Accept": "application/json"},
                retries=2,
            )
            doc = json.loads(raw.decode("utf-8"))
            res = (doc.get("chart", {}).get("result") or [None])[0]
            if not res:
                return None
            meta = res.get("meta") or {}
            ts_list = res.get("timestamp") or []
            quote_list = (res.get("indicators") or {}).get("quote") or []
            closes = quote_list[0].get("close") or [] if quote_list else []
            by_date: dict[str, float] = {}
            for ts, cl in zip(ts_list, closes):
                v = safe_float(cl)
                if ts is None or v is None or not (80.0 <= v <= 100.5):
                    continue
                d_iso = datetime.datetime.fromtimestamp(int(ts), tz=datetime.timezone.utc).date().isoformat()
                by_date[d_iso] = round(v, 4)
            if not by_date:
                reg = safe_float(meta.get("regularMarketPrice"))
                if reg is not None and 80.0 <= reg <= 100.5:
                    by_date[ref_date.isoformat()] = round(reg, 4)
            if not by_date:
                return None
            sorted_pts = sorted(by_date.items())
            last_d, last_price = sorted_pts[-1]
            implied = round(100.0 - last_price, 3)
            return {
                "symbol": sym,
                "ym": f"{yr:04d}-{mo:02d}",
                "year": yr,
                "month": mo,
                "date": last_d,
                "price": round(last_price, 4),
                "implied_rate": implied,
                "recent_implied": [(d, round(100.0 - p, 3)) for d, p in sorted_pts[-15:]],
            }
        except Exception as exc:
            print(f"[WARN] Yahoo ZQ futures {sym} failed: {exc}", file=sys.stderr)
            return None

    out: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        for r in pool.map(fetch_one, targets):
            if r is not None:
                out.append(r)
    out.sort(key=lambda x: x["ym"])
    return out


def fetch_sofr_3m_futures(ref_date: datetime.date) -> list[dict[str, Any]]:
    """Fetch CME 3-Month SOFR Futures (SR3*.CME) covering yr+1 Dec and yr+2 quarterly IMM contracts."""
    yr1 = ref_date.year + 1
    yr2 = ref_date.year + 2
    targets: list[tuple[int, int, str]] = [
        (yr1, 12, f"SR3Z{yr1 % 100:02d}.CME"),
        (yr2, 3, f"SR3H{yr2 % 100:02d}.CME"),
        (yr2, 6, f"SR3M{yr2 % 100:02d}.CME"),
        (yr2, 9, f"SR3U{yr2 % 100:02d}.CME"),
        (yr2, 12, f"SR3Z{yr2 % 100:02d}.CME"),
    ]

    def fetch_one(item: tuple[int, int, str]) -> dict[str, Any] | None:
        yr, mo, sym = item
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?range=1mo&interval=1d"
        try:
            raw = http_get(
                url,
                timeout=14,
                headers={"User-Agent": BROWSER_USER_AGENT, "Accept": "application/json"},
                retries=2,
            )
            doc = json.loads(raw.decode("utf-8"))
            res = (doc.get("chart", {}).get("result") or [None])[0]
            if not res:
                return None
            meta = res.get("meta") or {}
            ts_list = res.get("timestamp") or []
            quote_list = (res.get("indicators") or {}).get("quote") or []
            closes = quote_list[0].get("close") or [] if quote_list else []
            by_date: dict[str, float] = {}
            for ts, cl in zip(ts_list, closes):
                v = safe_float(cl)
                if ts is None or v is None or not (80.0 <= v <= 100.5):
                    continue
                d_iso = datetime.datetime.fromtimestamp(int(ts), tz=datetime.timezone.utc).date().isoformat()
                by_date[d_iso] = round(v, 4)
            if not by_date:
                reg = safe_float(meta.get("regularMarketPrice"))
                if reg is not None and 80.0 <= reg <= 100.5:
                    by_date[ref_date.isoformat()] = round(reg, 4)
            if not by_date:
                return None
            sorted_pts = sorted(by_date.items())
            last_d, last_price = sorted_pts[-1]
            implied = clean_zero(100.0 - last_price, 3)
            return {
                "symbol": sym,
                "ym": f"{yr:04d}-{mo:02d}",
                "year": yr,
                "month": mo,
                "date": last_d,
                "price": round(last_price, 4),
                "implied_rate": implied,
                "recent_implied": [(d, clean_zero(100.0 - p, 3)) for d, p in sorted_pts[-15:]],
            }
        except Exception as exc:
            print(f"[WARN] Yahoo SR3 SOFR futures {sym} failed: {exc}", file=sys.stderr)
            return None

    out: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        for r in pool.map(fetch_one, targets):
            if r is not None:
                out.append(r)
    out.sort(key=lambda x: x["ym"])
    return out


def compute_treasury_implied_forwards(
    dgs3mo_h: list[dict[str, Any]],
    dgs6mo_h: list[dict[str, Any]],
    dgs1_h: list[dict[str, Any]],
    dgs2_h: list[dict[str, Any]],
    effr_h: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[tuple[str, float]]]:
    """Compute standard no-arbitrage Treasury forward rates (3m3m, 6m6m, 1y1y) and trailing 6m6m history."""
    m3 = {p["date"]: p["value"] for p in dgs3mo_h}
    m6 = {p["date"]: p["value"] for p in dgs6mo_h}
    m1 = {p["date"]: p["value"] for p in dgs1_h}
    m2 = {p["date"]: p["value"] for p in dgs2_h}
    common = sorted(set(m3) & set(m6) & set(m1) & set(m2))
    spot_effr = effr_h[-1]["value"] if effr_h else None
    fwd_6m6m_hist: list[tuple[str, float]] = []
    latest_snap: dict[str, Any] = {
        "date": common[-1] if common else None,
        "spot_effr": spot_effr,
        "dgs3mo": m3[common[-1]] if common else None,
        "dgs6mo": m6[common[-1]] if common else None,
        "dgs1": m1[common[-1]] if common else None,
        "dgs2": m2[common[-1]] if common else None,
        "fwd_3m3m": None,
        "fwd_6m6m": None,
        "fwd_1y1y": None,
    }
    for d in common[-20:]:
        r3, r6, r1, r2 = m3[d] / 100.0, m6[d] / 100.0, m1[d] / 100.0, m2[d] / 100.0
        try:
            f3m3m = (((1.0 + r6) ** 0.5 / (1.0 + r3) ** 0.25) ** 4 - 1.0) * 100.0
            f6m6m = (((1.0 + r1) / (1.0 + r6) ** 0.5) ** 2 - 1.0) * 100.0
            f1y1y = (((1.0 + r2) ** 2 / (1.0 + r1)) - 1.0) * 100.0
            if math.isfinite(f6m6m):
                fwd_6m6m_hist.append((d, round(f6m6m, 3)))
            if d == common[-1]:
                latest_snap["fwd_3m3m"] = round(f3m3m, 3) if math.isfinite(f3m3m) else None
                latest_snap["fwd_6m6m"] = round(f6m6m, 3) if math.isfinite(f6m6m) else None
                latest_snap["fwd_1y1y"] = round(f1y1y, 3) if math.isfinite(f1y1y) else None
        except (ZeroDivisionError, ValueError):
            continue
    return latest_snap, fwd_6m6m_hist


def build_market_implied_path(
    zq_raw: list[dict[str, Any]],
    treasury_fwds: dict[str, Any],
    fwd_6m6m_hist: list[tuple[str, float]],
    fomc_structured: dict[str, Any],
    schedule_events: list[dict[str, Any]],
    spot_effr: float | None,
    sr3_raw: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], int]:
    """Build market_implied_path with CME ZQ*.CBT (yr+1) + CME SR3*.CME SOFR (yr+2) primary and Treasury forward fallback.
    Returns (market_implied_path_doc, max_gap_streak_days_ge_40bp).
    """
    # Collect future FOMC dates from schedule.json + official 2027 FOMC calendar
    fomc_dates_by_ym: dict[str, str] = {
        "2027-01": "2027-01-27",
        "2027-03": "2027-03-17",
        "2027-04": "2027-04-28",
        "2027-06": "2027-06-16",
        "2027-07": "2027-07-28",
        "2027-09": "2027-09-22",
        "2027-11": "2027-11-03",
        "2027-12": "2027-12-15",
    }
    for ev in schedule_events:
        if ev.get("indicator") == "FOMC" and ev.get("status") == "scheduled":
            et_s = str(ev.get("release_et") or ev.get("release_utc") or "")[:10]
            if re.match(r"^\d{4}-\d{2}-\d{2}$", et_s):
                fomc_dates_by_ym[et_s[:7]] = et_s

    today_iso = TODAY_UTC.isoformat()
    upcoming_fomc_dates = sorted(d for d in fomc_dates_by_ym.values() if d >= today_iso)

    # Extract SEP median lookup by year string
    sep_by_horizon: dict[str, float] = {}
    for pt in fomc_structured.get("sep_median") or []:
        h = str(pt.get("year") or pt.get("horizon") or "")
        v = safe_float(pt.get("precise"))
        if v is None:
            v = safe_float(pt.get("median"))
        if v is None:
            v = safe_float(pt.get("display"))
        if h and v is not None:
            sep_by_horizon[h] = v

    cur_yr_str = str(TODAY_UTC.year)
    next_yr_str = str(TODAY_UTC.year + 1)
    yr2_str = str(TODAY_UTC.year + 2)
    sep_next_yr = sep_by_horizon.get(next_yr_str)
    sep_yr2 = sep_by_horizon.get(yr2_str)

    use_zq = len(zq_raw) >= 6
    by_ym = {c["ym"]: c for c in zq_raw}
    contracts_clean: list[dict[str, Any]] = []
    for c in zq_raw[:12]:
        contracts_clean.append(
            {
                "symbol": c["symbol"],
                "ym": c["ym"],
                "date": c["date"],
                "price": c["price"],
                "implied_rate": c["implied_rate"],
                "has_fomc": c["ym"] in fomc_dates_by_ym,
                "fomc_date": fomc_dates_by_ym.get(c["ym"]),
            }
        )

    sofr_list = sr3_raw or []
    sofr_by_ym = {c["ym"]: c for c in sofr_list}
    sofr_contracts_clean: list[dict[str, Any]] = [
        {
            "symbol": c["symbol"],
            "ym": c["ym"],
            "date": c["date"],
            "price": c["price"],
            "implied_rate": c["implied_rate"],
        }
        for c in sofr_list
    ]

    def _next_ym_str(ym: str) -> str:
        y_i, m_i = int(ym[:4]), int(ym[5:7])
        return f"{y_i + 1:04d}-01" if m_i == 12 else f"{y_i:04d}-{m_i + 1:02d}"

    meeting_implied: list[dict[str, Any]] = []
    if use_zq:
        for m_date in upcoming_fomc_dates[:4]:
            m_ym = m_date[:7]
            m_day = int(m_date[8:10])
            nxt_ym = _next_ym_str(m_ym)
            jumped = False
            chosen = None
            reason = ""
            if m_day > 15 and nxt_ym in by_ym:
                chosen = by_ym[nxt_ym]
                jumped = True
                if nxt_ym not in fomc_dates_by_ym:
                    reason = "下旬会议跳取次月无会议 Clean Month"
                else:
                    nxt_day = int(fomc_dates_by_ym[nxt_ym][8:10])
                    reason = (
                        f"下旬会议跳取次月合约（次月会议在 {nxt_day} 日，绝大部分天数反映本次会后纯净利率）"
                        if nxt_day >= 20
                        else "下旬会议跳取次月合约"
                    )
            elif m_ym in by_ym:
                chosen = by_ym[m_ym]
                reason = "上旬会议直接取当月合约"
            elif nxt_ym in by_ym:
                chosen = by_ym[nxt_ym]
                jumped = True
                reason = "当月合约缺失，取次月合约"
            if chosen is not None:
                cum_bps = (
                    round((chosen["implied_rate"] - spot_effr) * 100.0, 1)
                    if spot_effr is not None
                    else None
                )
                meeting_implied.append(
                    {
                        "meeting_date": m_date,
                        "period": m_ym,
                        "clean_month_symbol": chosen["symbol"],
                        "clean_month_ym": chosen["ym"],
                        "clean_month_price": chosen["price"],
                        "implied_rate": chosen["implied_rate"],
                        "cumulative_change_bps": cum_bps,
                        "jumped_clean_month": jumped,
                        "is_no_meeting_month": chosen["ym"] not in fomc_dates_by_ym,
                        "note": reason,
                    }
                )

    # Determine next-year (e.g. end-2027) & yr+2 (e.g. end-2028) implied rates & dotplot overlay
    dotplot_overlay: list[dict[str, Any]] = []
    if spot_effr is not None and cur_yr_str in sep_by_horizon:
        dotplot_overlay.append(
            {
                "horizon": cur_yr_str,
                "rate": round(spot_effr, 3),
                "label": "当前 EFFR",
                "contract": "EFFR",
                "instrument_type": "Spot_EFFR",
                "fallback": False,
            }
        )

    mkt_next_yr_rate: float | None = None
    mkt_next_yr_contract: str | None = None
    mkt_next_yr_trail: list[tuple[str, float]] = []

    if use_zq:
        # Prefer Clean Month after Dec next_yr FOMC (Jan yr+2, e.g. ZQF28.CBT), else Dec next_yr (ZQZ27.CBT)
        dec_ym = f"{next_yr_str}-12"
        jan_after_ym = f"{yr2_str}-01"
        dec_fomc = fomc_dates_by_ym.get(dec_ym)
        dec_day = int(dec_fomc[8:10]) if dec_fomc else 15
        if dec_day >= 15 and jan_after_ym in by_ym:
            anchor_c = by_ym[jan_after_ym]
            mkt_next_yr_rate = anchor_c["implied_rate"]
            mkt_next_yr_contract = f"{anchor_c['symbol']} (Clean Month)"
            mkt_next_yr_trail = anchor_c.get("recent_implied") or []
        elif dec_ym in by_ym:
            anchor_c = by_ym[dec_ym]
            mkt_next_yr_rate = anchor_c["implied_rate"]
            mkt_next_yr_contract = anchor_c["symbol"]
            mkt_next_yr_trail = anchor_c.get("recent_implied") or []
        else:
            anchor_c = zq_raw[-1]
            mkt_next_yr_rate = anchor_c["implied_rate"]
            mkt_next_yr_contract = anchor_c["symbol"]
            mkt_next_yr_trail = anchor_c.get("recent_implied") or []

        if mkt_next_yr_rate is not None and next_yr_str in sep_by_horizon:
            dotplot_overlay.append(
                {
                    "horizon": next_yr_str,
                    "rate": round(mkt_next_yr_rate, 3),
                    "label": f"CME ZQ 期货 ({mkt_next_yr_contract})",
                    "contract": mkt_next_yr_contract,
                    "instrument_type": "CME_ZQ_Futures",
                    "fallback": False,
                }
            )
    else:
        mkt_next_yr_rate = treasury_fwds.get("fwd_6m6m")
        mkt_next_yr_contract = "Treasury 6m6m Forward"
        mkt_next_yr_trail = fwd_6m6m_hist
        if mkt_next_yr_rate is not None and next_yr_str in sep_by_horizon:
            dotplot_overlay.append(
                {
                    "horizon": next_yr_str,
                    "rate": round(mkt_next_yr_rate, 3),
                    "label": "美债远期 6m6m (兜底)",
                    "contract": "DGS1/DGS6MO",
                    "instrument_type": "Treasury_Forward_Fallback",
                    "fallback": True,
                }
            )

    # yr+2 (e.g. 2028) point: strictly prefer real CME 3M SOFR futures SR3Z<yr+2>.CME; Treasury 1y1y ONLY as fallback
    yr2_dec_ym = f"{yr2_str}-12"
    sr3_yr2_c = sofr_by_ym.get(yr2_dec_ym)
    if sr3_yr2_c is None and sofr_list:
        yr2_candidates = [c for c in sofr_list if str(c.get("year")) == yr2_str]
        if yr2_candidates:
            sr3_yr2_c = yr2_candidates[-1]

    mkt_yr2_rate: float | None = None
    mkt_yr2_contract: str | None = None
    mkt_yr2_inst_type: str | None = None
    mkt_yr2_trail: list[tuple[str, float]] = []
    if sr3_yr2_c is not None and yr2_str in sep_by_horizon:
        sym_full = sr3_yr2_c["symbol"]
        sym_short = sym_full.split(".")[0]
        mkt_yr2_rate = round(float(sr3_yr2_c["implied_rate"]), 3)
        mkt_yr2_contract = sym_full
        mkt_yr2_inst_type = "CME_SOFR_Futures"
        mkt_yr2_trail = sr3_yr2_c.get("recent_implied") or []
        dotplot_overlay.append(
            {
                "horizon": yr2_str,
                "rate": mkt_yr2_rate,
                "label": f"CME 3M SOFR 期货 ({sym_short})",
                "contract": sym_full,
                "instrument_type": "CME_SOFR_Futures",
                "fallback": False,
            }
        )
    elif treasury_fwds.get("fwd_1y1y") is not None and yr2_str in sep_by_horizon:
        mkt_yr2_rate = round(float(treasury_fwds["fwd_1y1y"]), 3)
        mkt_yr2_contract = "DGS2/DGS1"
        mkt_yr2_inst_type = "Treasury_Forward_Fallback"
        dotplot_overlay.append(
            {
                "horizon": yr2_str,
                "rate": mkt_yr2_rate,
                "label": "美债隐含远期 1y1y (兜底)",
                "contract": "DGS2/DGS1",
                "instrument_type": "Treasury_Forward_Fallback",
                "fallback": True,
            }
        )

    def _calc_gap_and_streak(
        mkt_r: float | None, sep_r: float | None, trail: list[tuple[str, float]]
    ) -> tuple[float | None, int]:
        if mkt_r is None or sep_r is None:
            return None, 0
        g_bp = clean_zero((mkt_r - sep_r) * 100.0, 1)
        st = 0
        for _, hist_r in reversed(trail):
            if abs((hist_r - sep_r) * 100.0) >= 40.0:
                st += 1
            else:
                break
        return g_bp, st

    gap_next_yr_bps, gap_next_yr_streak = _calc_gap_and_streak(mkt_next_yr_rate, sep_next_yr, mkt_next_yr_trail)
    gap_yr2_bps, gap_yr2_streak = _calc_gap_and_streak(mkt_yr2_rate, sep_yr2, mkt_yr2_trail)

    # Backwards-compatible primary gap_bps (yr+1) + multi-horizon max gap across yr+1 & yr+2
    gap_bps = gap_next_yr_bps
    gap_streak_days = gap_next_yr_streak

    horizon_gaps: list[tuple[str, float, int]] = []
    if gap_next_yr_bps is not None:
        horizon_gaps.append((next_yr_str, gap_next_yr_bps, gap_next_yr_streak))
    if gap_yr2_bps is not None:
        horizon_gaps.append((yr2_str, gap_yr2_bps, gap_yr2_streak))

    max_abs_gap_bps: float | None = None
    dominant_gap_year: str | None = None
    dominant_gap_bps: float | None = None
    dominant_gap_streak: int = 0
    if horizon_gaps:
        dom = max(horizon_gaps, key=lambda x: abs(x[1]))
        dominant_gap_year = dom[0]
        dominant_gap_bps = dom[1]
        max_abs_gap_bps = clean_zero(abs(dom[1]), 1)
        # If any horizon sustained >=40bp, pick the highest streak among >=40bp horizons
        ge40_streaks = [x[2] for x in horizon_gaps if abs(x[1]) >= 40.0]
        dominant_gap_streak = max(ge40_streaks) if ge40_streaks else dom[2]

    multi_parts: list[str] = []
    if gap_next_yr_bps is not None:
        multi_parts.append(f"{next_yr_str} {fmt_gap_bp(gap_next_yr_bps, 'bp')}")
    if gap_yr2_bps is not None:
        multi_parts.append(f"{yr2_str} {fmt_gap_bp(gap_yr2_bps, 'bp')}")
    multi_horizon_gap_label = " · ".join(multi_parts) if multi_parts else "暂缺"

    gap_label = "暂缺"
    if dominant_gap_bps is not None:
        if abs(dominant_gap_bps) >= 25.0:
            dir_txt = "市场较点阵图偏鹰" if dominant_gap_bps > 0 else "市场较点阵图偏鸽"
            gap_label = f"{multi_horizon_gap_label} / {dir_txt}"
        elif abs(dominant_gap_bps) >= 15.0:
            dir_txt = "市场小幅偏鹰" if dominant_gap_bps > 0 else "市场小幅偏鸽"
            gap_label = f"{multi_horizon_gap_label} / {dir_txt}"
        else:
            gap_label = f"{multi_horizon_gap_label} / 市场与点阵图基本一致"
    elif gap_bps is not None:
        gap_label = fmt_gap_bp(gap_bps, " bps")

    src_code = "CME_ZQ_Futures" if use_zq else "Treasury_Forward_Fallback"
    has_sr3 = mkt_yr2_inst_type == "CME_SOFR_Futures"
    src_label = (
        f"CME 联邦基金期货 (ZQ*.CBT, {len(contracts_clean)} 合约)"
        + (f" + CME 3M SOFR 期货 ({mkt_yr2_contract})" if has_sr3 else "")
        if use_zq
        else "美国财政部短端收益率曲线隐含远期 (DGS3MO/6MO/1Y/2Y 兜底)"
    )
    all_dates_mip = [c["date"] for c in contracts_clean if c.get("date")] + [
        c["date"] for c in sofr_contracts_clean if c.get("date")
    ]
    as_of = max(all_dates_mip) if (use_zq and all_dates_mip) else treasury_fwds.get("date")
    mip_status = "ok" if (use_zq or treasury_fwds.get("fwd_6m6m") is not None) else "unavailable"
    mip_fresh, mip_fresh_note = compute_freshness_meta(
        as_of,
        "daily",
        used_fallback=not use_zq,
        fallback_reason="CME ZQ 期货合约不足 6 个月，自动降级为美债短端远期曲线兜底",
        status=mip_status,
    )

    doc = {
        "source": src_code,
        "source_label": src_label,
        "status": mip_status,
        "freshness": mip_fresh,
        "freshness_note": mip_fresh_note,
        "as_of_date": as_of,
        "spot_effr": spot_effr,
        "fwd_3m3m": treasury_fwds.get("fwd_3m3m"),
        "fwd_6m6m": treasury_fwds.get("fwd_6m6m"),
        "fwd_1y1y": treasury_fwds.get("fwd_1y1y"),
        "sep_compare_horizon": next_yr_str,
        "sep_compare_median": sep_next_yr,
        "market_compare_rate": round(mkt_next_yr_rate, 3) if mkt_next_yr_rate is not None else None,
        "market_compare_contract": mkt_next_yr_contract,
        "market_vs_sep_gap_bps": gap_bps,
        "market_vs_sep_label": gap_label,
        "gap_streak_days": gap_streak_days,
        "gap_2027_bps": gap_next_yr_bps,
        "gap_2028_bps": gap_yr2_bps,
        "gap_2027_streak_days": gap_next_yr_streak,
        "gap_2028_streak_days": gap_yr2_streak,
        "sep_2028_median": sep_yr2,
        "market_2028_rate": mkt_yr2_rate,
        "market_2028_contract": mkt_yr2_contract,
        "market_2028_instrument_type": mkt_yr2_inst_type,
        "max_abs_gap_bps": max_abs_gap_bps,
        "dominant_gap_year": dominant_gap_year,
        "dominant_gap_bps": dominant_gap_bps,
        "dominant_gap_streak_days": dominant_gap_streak,
        "multi_horizon_gap_label": multi_horizon_gap_label,
        "contracts": contracts_clean,
        "sofr_contracts": sofr_contracts_clean,
        "meeting_implied": meeting_implied,
        "dotplot_overlay": dotplot_overlay,
        "methodology_note": (
            "近端（yr+1）采用 CME 30天联邦基金期货（ZQ<月><年>.CBT，隐含利率 = 100 − 收盘价），"
            "若 FOMC 会议落于下旬（>15日）自动跳取次月 Clean Month 合约剥离会前天数混杂；"
            "远端（yr+2）优先采用真实 CME 3个月 SOFR 期货（SR3Z<yr+2>.CME，隐含利率 = 100 − 收盘价），"
            "仅在期货接口不可用时以无套利美债远期（1y1y）作为兜底并显式标注 fallback。"
        ),
    }
    return doc, max(gap_streak_days, dominant_gap_streak)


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
                "lev_pct_oi_percentile_3y": None,
                "asset_mgr_net": None,
                "asset_mgr_net_pct_oi": None,
                "asset_mgr_delta_1w": None,
                "asset_mgr_percentile_3y": None,
                "asset_mgr_pct_oi_percentile_3y": None,
                "history": [],
            }
        cur = history[-1]
        prev = history[-2] if len(history) >= 2 else None
        lev_pct = _cot_percentile_3y([(p["date"], float(p["lev_net"])) for p in history])
        am_pct = _cot_percentile_3y([(p["date"], float(p["asset_mgr_net"])) for p in history])
        lev_pct_oi_pct = _cot_percentile_3y([(p["date"], float(p["lev_net_pct_oi"])) for p in history])
        am_pct_oi_pct = _cot_percentile_3y([(p["date"], float(p["asset_mgr_net_pct_oi"])) for p in history])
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
            "lev_pct_oi_percentile_3y": lev_pct_oi_pct,
            "asset_mgr_net": cur["asset_mgr_net"],
            "asset_mgr_net_pct_oi": cur["asset_mgr_net_pct_oi"],
            "asset_mgr_delta_1w": (cur["asset_mgr_net"] - prev["asset_mgr_net"]) if prev else None,
            "asset_mgr_percentile_3y": am_pct,
            "asset_mgr_pct_oi_percentile_3y": am_pct_oi_pct,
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
                    "lev_pct_oi_percentile_3y": None,
                    "asset_mgr_net": None,
                    "asset_mgr_net_pct_oi": None,
                    "asset_mgr_delta_1w": None,
                    "asset_mgr_percentile_3y": None,
                    "asset_mgr_pct_oi_percentile_3y": None,
                    "history": [],
                }
    return [results_by_code[spec["code"]] for spec in COT_CONTRACTS]


DTCC_CDX_FAMILIES: dict[str, dict[str, Any]] = {
    "CDX.NA.IG": {
        "code": "CDX_IG_5Y",
        "name": "CDX 北美投资级 5Y",
        "en_name": "CDX.NA.IG 5Y On-The-Run",
        "convention": "spread",
        "unit": "bp",
        "band": 0.50,
    },
    "CDX.NA.HY": {
        "code": "CDX_HY_5Y",
        "name": "CDX 北美高收益 5Y",
        "en_name": "CDX.NA.HY 5Y On-The-Run",
        "convention": "price",
        "unit": "pts",
        "band": 0.20,
    },
}


def _weighted_median(pairs: list[tuple[float, float]]) -> float:
    ordered = sorted(pairs, key=lambda x: x[0])
    half = sum(w for _, w in ordered) / 2.0
    cum = 0.0
    for val, weight in ordered:
        cum += weight
        if cum >= half:
            return val
    return ordered[-1][0]


def parse_dtcc_cdx_csv(csv_text: str, trade_date: str) -> dict[str, dict[str, Any]]:
    """Parse one day's DTCC CFTC Cumulative Credits CSV for 5Y on-the-run CDX.NA.IG (bp) & CDX.NA.HY (pts)."""
    trade_dt = datetime.date.fromisoformat(trade_date)
    acc: dict[str, dict[str, list[tuple[float, float]]]] = {}
    reader = csv.DictReader(io.StringIO(csv_text))
    for row in reader:
        fam = str(row.get("UPI Underlier Name") or "").strip().upper()
        if fam not in DTCC_CDX_FAMILIES:
            continue
        if (row.get("Action type") or "").strip().upper() != "NEWT":
            continue
        if (row.get("Event type") or "").strip().upper() != "TRAD":
            continue
        fisn = str(row.get("UPI FISN") or "").upper()
        if "TRA" in fisn or "OPT" in fisn or "SWP" in fisn:
            continue
        mat = str(row.get("Expiration Date") or "").strip()[:10]
        if len(mat) != 10 or mat[4:] not in {"-06-20", "-12-20"}:
            continue
        try:
            mat_dt = datetime.date.fromisoformat(mat)
        except ValueError:
            continue
        tenor_yr = (mat_dt - trade_dt).days / 365.25
        if not (3.5 <= tenor_yr <= 6.0):
            continue
        sp_raw = safe_float(row.get("Spread-Leg 1"))
        notation = str(row.get("Spread notation-Leg 1") or "").strip()
        if sp_raw is None or sp_raw <= 0:
            continue
        conv = DTCC_CDX_FAMILIES[fam]["convention"]
        if conv == "spread":
            level = sp_raw * 10000.0 if notation == "3" else (sp_raw if notation == "4" else None)
        else:
            level = sp_raw if notation == "1" else (sp_raw * 10000.0 if notation == "3" else None)
        if level is None or level <= 0:
            continue
        not_raw = str(row.get("Notional amount-Leg 1") or "").replace(",", "").replace("+", "").strip()
        notional = safe_float(not_raw)
        if notional is None or notional <= 0:
            continue
        acc.setdefault(fam, {}).setdefault(mat, []).append((level, notional))

    out: dict[str, dict[str, Any]] = {}
    for fam, mats in acc.items():
        band = DTCC_CDX_FAMILIES[fam]["band"]
        best_mat: str | None = None
        best_summary: dict[str, Any] | None = None
        for mat, prints in mats.items():
            med = _weighted_median(prints)
            kept = [(v, n) for v, n in prints if abs(v - med) <= band * med]
            if not kept:
                continue
            tot_n = sum(n for _, n in kept)
            if tot_n <= 0:
                continue
            w_mean = sum(v * n for v, n in kept) / tot_n
            cand = {
                "date": trade_date,
                "maturity": mat,
                "value": clean_zero(w_mean, 2),
                "low": clean_zero(min(v for v, _ in kept), 2),
                "high": clean_zero(max(v for v, _ in kept), 2),
                "trades": len(kept),
                "notional_m_usd": clean_zero(tot_n / 1_000_000.0, 1),
            }
            if best_summary is None or (tot_n, mat) > (best_summary["_tot_n"], best_mat or ""):
                best_mat = mat
                best_summary = {**cand, "_tot_n": tot_n}
        if best_summary is not None:
            best_summary.pop("_tot_n", None)
            out[fam] = best_summary
    return out


def fetch_dtcc_cftc_cdx(
    ref_date: datetime.date,
    prev_cdx: dict[str, Any] | None = None,
    lookback_weekdays: int = 16,
) -> dict[str, Any]:
    """Fetch 5Y CDX.NA.IG (bp) & CDX.NA.HY (pts) from official DTCC CFTC SDR daily zips with incremental cache."""
    # Seed immutable historical daily summaries from previous desk JSON (days >2d old never change)
    cached_by_fam: dict[str, dict[str, dict[str, Any]]] = {fam: {} for fam in DTCC_CDX_FAMILIES}
    if isinstance(prev_cdx, dict):
        for fam, spec in DTCC_CDX_FAMILIES.items():
            prev_item = (prev_cdx.get("indices") or {}).get(spec["code"])
            if isinstance(prev_item, dict):
                for pt in prev_item.get("history") or []:
                    d = pt.get("date")
                    if isinstance(d, str) and pt.get("value") is not None:
                        cached_by_fam[fam][d] = dict(pt)

    # Build target weekday dates (ref_date down to lookback_weekdays)
    target_dates: list[str] = []
    cur_d = ref_date
    while len(target_dates) < lookback_weekdays:
        if cur_d.weekday() < 5:
            target_dates.append(cur_d.isoformat())
        cur_d -= datetime.timedelta(days=1)

    dates_to_fetch: list[str] = []
    for iso in target_dates:
        age = (ref_date - datetime.date.fromisoformat(iso)).days
        have_both = all(iso in cached_by_fam[fam] for fam in DTCC_CDX_FAMILIES)
        if age <= 2 or not have_both:
            dates_to_fetch.append(iso)

    def _fetch_one_day(iso: str) -> tuple[str, dict[str, dict[str, Any]]]:
        ds = iso.replace("-", "_")
        url = f"https://pddata.dtcc.com/ppd/api/report/cumulative/cftc/CFTC_CUMULATIVE_CREDITS_{ds}.zip"
        try:
            raw = http_get(url, timeout=16, headers={"User-Agent": BROWSER_USER_AGENT}, retries=1)
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                csv_name = next((n for n in zf.namelist() if n.lower().endswith(".csv")), None)
                if not csv_name:
                    return iso, {}
                text = zf.read(csv_name).decode("utf-8", errors="replace")
            return iso, parse_dtcc_cdx_csv(text, iso)
        except Exception:
            return iso, {}

    live_days_ok = 0
    if dates_to_fetch:
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            for iso, parsed in pool.map(_fetch_one_day, dates_to_fetch):
                if parsed:
                    live_days_ok += 1
                    for fam, summary in parsed.items():
                        cached_by_fam[fam][iso] = summary

    indices_out: dict[str, Any] = {}
    all_latest_dates: list[str] = []
    for fam, spec in DTCC_CDX_FAMILIES.items():
        hist = [cached_by_fam[fam][d] for d in sorted(cached_by_fam[fam].keys())[-60:]]
        if not hist:
            fr, fn = compute_freshness_meta(None, "daily", ref_date=ref_date, status="unavailable")
            indices_out[spec["code"]] = {
                "code": spec["code"],
                "family": fam,
                "name": spec["name"],
                "en_name": spec["en_name"],
                "convention": spec["convention"],
                "unit": spec["unit"],
                "status": "unavailable",
                "freshness": fr,
                "freshness_note": fn,
                "latest_date": None,
                "maturity": None,
                "value": None,
                "delta_1d": None,
                "delta_5d": None,
                "low": None,
                "high": None,
                "trades": None,
                "notional_m_usd": None,
                "history": [],
            }
            continue
        cur = hist[-1]
        all_latest_dates.append(cur["date"])
        # Same-maturity delta to prevent false jumps on semi-annual index roll
        prev_1d = next((p for p in reversed(hist[:-1]) if p.get("maturity") == cur.get("maturity")), None)
        prev_5d = hist[-6] if len(hist) >= 6 and hist[-6].get("maturity") == cur.get("maturity") else None
        d1 = clean_zero(cur["value"] - prev_1d["value"], 2) if prev_1d else None
        d5 = clean_zero(cur["value"] - prev_5d["value"], 2) if prev_5d else None
        used_cache = live_days_ok == 0 and bool(prev_cdx)
        fr, fn = compute_freshness_meta(cur["date"], "daily", ref_date=ref_date, used_cache=used_cache, status="ok")
        indices_out[spec["code"]] = {
            "code": spec["code"],
            "family": fam,
            "name": spec["name"],
            "en_name": spec["en_name"],
            "convention": spec["convention"],
            "unit": spec["unit"],
            "status": "ok",
            "freshness": fr,
            "freshness_note": fn,
            "latest_date": cur["date"],
            "maturity": cur.get("maturity"),
            "value": cur["value"],
            "delta_1d": d1,
            "delta_5d": d5,
            "low": cur.get("low"),
            "high": cur.get("high"),
            "trades": cur.get("trades"),
            "notional_m_usd": cur.get("notional_m_usd"),
            "history": hist,
        }

    ok_cnt = sum(1 for x in indices_out.values() if x["status"] == "ok")
    as_of = max(all_latest_dates) if all_latest_dates else None
    all_hist_dates = sorted(
        {pt["date"] for x in indices_out.values() for pt in (x.get("history") or []) if pt.get("date")}
    )
    sample_trading_days = len(all_hist_dates)
    sample_start_date = all_hist_dates[0] if all_hist_dates else None
    sample_disclosure = (
        f"样本积累期 · 仅 {sample_trading_days} 个交易日（自 {sample_start_date} 起，暂不计跨周期分位）"
        if sample_trading_days > 0 and sample_start_date
        else "样本积累期 · 暂不计跨周期分位"
    )
    used_cache_overall = live_days_ok == 0 and ok_cnt > 0
    fr_top, fn_top = compute_freshness_meta(
        as_of,
        "daily",
        ref_date=ref_date,
        used_cache=used_cache_overall,
        status="ok" if ok_cnt > 0 else "unavailable",
    )
    return {
        "source": "CFTC / DTCC SDR",
        "source_url": "https://pddata.dtcc.com/ppd/cftcdashboard",
        "status": "ok" if ok_cnt == len(DTCC_CDX_FAMILIES) else ("partial" if ok_cnt > 0 else "unavailable"),
        "freshness": fr_top,
        "freshness_note": fn_top,
        "as_of_date": as_of,
        "live_days_fetched": live_days_ok,
        "sample_trading_days": sample_trading_days,
        "sample_start_date": sample_start_date,
        "sample_disclosure": sample_disclosure,
        "methodology_note": "CFTC 强制披露 DTCC 互换数据仓库（SDR）5Y 主力合约（On-The-Run）新成交加权均价，剔除偏离中位数异常错报；CDX IG 按利差（bp）报价，CDX HY 按价格（pts）报价。",
        "indices": indices_out,
    }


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
        (re.compile(r"^unemployment\s+claims$", re.I), "ICSA", "claims"),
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
                    {"forecasts": {}, "previous": {}, "raw_titles": [], "raw_date": ""},
                )
                raw_date = str(item.get("date") or "").strip()
                if raw_date and not bucket.get("raw_date"):
                    bucket["raw_date"] = raw_date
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
    targets_q = {"A191RL", "A191RC"}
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


def fetch_bea_api_nipa(api_key: str, min_year: int) -> dict[str, dict[str, float]]:
    """Fetch official BEA NIPA JSON API (T20804 monthly PCE & T10101 quarterly Real GDP) when BEA_API_KEY is set."""
    if not api_key:
        return {}
    years = ",".join(str(y) for y in range(min_year, TODAY_UTC.year + 1))
    result: dict[str, dict[str, float]] = {}
    queries = [
        ("T20804", "M", {"DPCERG", "DPCCRG", "IA001260", "DGDSRG", "DSERRG", "DFXARG", "DNRGRG", "DHSGRG", "DPCXRG"}),
        ("T10101", "Q", {"A191RL"}),
    ]
    for table_name, freq, wanted in queries:
        params = urllib.parse.urlencode(
            {
                "UserID": api_key,
                "method": "GetData",
                "DataSetName": "NIPA",
                "TableName": table_name,
                "Frequency": freq,
                "Year": years,
                "ResultFormat": "JSON",
            }
        )
        raw = http_get(f"https://apps.bea.gov/api/data/?{params}", timeout=25, retries=1)
        doc = json.loads(raw.decode("utf-8"))
        rows = (((doc.get("BEAAPI") or {}).get("Results") or {}).get("Data")) or []
        for row in rows:
            if not isinstance(row, dict):
                continue
            code = str(row.get("SeriesCode") or "").strip()
            if code not in wanted:
                continue
            period = str(row.get("TimePeriod") or "").strip()
            val = safe_float(row.get("DataValue"))
            if period and val is not None:
                result.setdefault(code, {})[period] = val
    return result


_BEA_MONTH_MAP = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8,
    "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
}


def _strip_html_text(raw_html: str) -> str:
    txt = re.sub(r"<script[^>]*>.*?</script>", " ", raw_html, flags=re.S | re.I)
    txt = re.sub(r"<style[^>]*>.*?</style>", " ", txt, flags=re.S | re.I)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = html.unescape(txt)
    txt = txt.replace("\u2013", "-").replace("\u2014", "-").replace("\u2212", "-")
    return re.sub(r"\s+", " ", txt).strip()


def _parse_direction_pct(direction: str | None, num_s: str | None) -> float | None:
    if direction and re.search(r"unchanged|flat|no\s+change", direction, re.I):
        return 0.0
    v = safe_float(num_s)
    if v is None:
        return None
    if direction and re.search(r"decreas|declin|fell|drop|contract", direction, re.I):
        return clean_zero(-abs(v))
    return clean_zero(v)


def parse_bea_pce_release_html(
    raw_html: str,
    period: str,
    pub_utc: str | None = None,
    url: str | None = None,
) -> dict[str, Any] | None:
    """Parse official BEA Personal Income and Outlays press release HTML for headline/core PCE MoM & YoY."""
    text = _strip_html_text(raw_html)
    if not text:
        return None

    def _extract_pair(section_pat: str) -> tuple[float | None, float | None]:
        m_sec = re.search(section_pat, text, re.I)
        if not m_sec:
            return None, None
        window = text[m_sec.start() : m_sec.start() + 520]
        m_hl = re.search(
            r"PCE\s+price\s+index(?:\s+for\s+[A-Za-z]+)?\s+(?:(was\s+unchanged)|(?:(increased|decreased|rose|fell|declined)\s+(?:by\s+)?([+-]?\d+(?:\.\d+)?)\s*percent))",
            window,
            re.I,
        )
        m_core = re.search(
            r"Excluding\s+food\s+and\s+energy,\s+the\s+PCE\s+price\s+index\s+(?:(was\s+unchanged)|(?:(increased|decreased|rose|fell|declined)\s+(?:by\s+)?([+-]?\d+(?:\.\d+)?)\s*percent))",
            window,
            re.I,
        )
        hl_v = _parse_direction_pct(m_hl.group(1) or m_hl.group(2), m_hl.group(3)) if m_hl else None
        core_v = _parse_direction_pct(m_core.group(1) or m_core.group(2), m_core.group(3)) if m_core else None
        return hl_v, core_v

    h_mom, c_mom = _extract_pair(r"From\s+the\s+preceding\s+month")
    h_yoy, c_yoy = _extract_pair(r"From\s+the\s+same\s+month\s+one\s+year\s+ago")

    if all(v is None for v in (h_mom, c_mom, h_yoy, c_yoy)):
        return None
    return {
        "period": period,
        "headline_mom": h_mom,
        "core_mom": c_mom,
        "headline_yoy": h_yoy,
        "core_yoy": c_yoy,
        "pub_utc": pub_utc,
        "url": url,
        "source": "BEA",
    }


def parse_bea_gdp_release_html(
    raw_html: str,
    period: str,
    estimate_stage: str,
    pub_utc: str | None = None,
    url: str | None = None,
) -> dict[str, Any] | None:
    """Parse official BEA GDP press release HTML for Real GDP QoQ SAAR, prior estimate, and prior quarter."""
    text = _strip_html_text(raw_html)
    if not text:
        return None

    m_cur = re.search(
        r"Real\s+gross\s+domestic\s+product\s*\(GDP\)\s+(?:(was\s+unchanged)|(?:(increased|decreased|declined|contracted)\s+at\s+an\s+annual\s+rate\s+of\s+([+-]?\d+(?:\.\d+)?)\s*percent))",
        text,
        re.I,
    )
    if not m_cur:
        return None
    saar = _parse_direction_pct(m_cur.group(1) or m_cur.group(2), m_cur.group(3))
    if saar is None:
        return None

    prev_q_saar: float | None = None
    m_pq = re.search(
        r"In\s+the\s+(?:first|second|third|fourth)\s+quarter,\s+real\s+GDP\s+(?:(was\s+unchanged)|(?:(increased|decreased|declined|contracted)\s+([+-]?\d+(?:\.\d+)?)\s*percent))",
        text,
        re.I,
    )
    if m_pq:
        prev_q_saar = _parse_direction_pct(m_pq.group(1) or m_pq.group(2), m_pq.group(3))

    prior_est_saar: float | None = None
    if estimate_stage in {"second", "third"}:
        prior_word = "second" if estimate_stage == "third" else "advance"
        if re.search(rf"same\s+rate\s+as\s+in\s+the\s+{prior_word}\s+estimate", text, re.I):
            prior_est_saar = saar
        else:
            m_pe = re.search(
                rf"In\s+the\s+{prior_word}\s+estimate,\s+(?:the\s+(?:increase|decrease)\s+in\s+real\s+GDP\s+was|real\s+GDP\s+(?:increased|decreased))\s+([+-]?\d+(?:\.\d+)?)\s*percent",
                text,
                re.I,
            )
            if m_pe:
                prior_est_saar = _parse_direction_pct(m_pe.group(0), m_pe.group(1))

    return {
        "period": period,
        "estimate_stage": estimate_stage,
        "qoq_saar": saar,
        "prior_estimate_saar": prior_est_saar,
        "prev_quarter_saar": prev_q_saar,
        "pub_utc": pub_utc,
        "url": url,
        "source": "BEA",
    }


def parse_bea_rss_xml(raw_xml: bytes) -> list[dict[str, Any]]:
    """Parse official BEA RSS XML (https://apps.bea.gov/rss/rss.xml) for PCE and GDP release items."""
    root = ET.fromstring(raw_xml)
    out: list[dict[str, Any]] = []
    q_ord_map = {"1st": 1, "first": 1, "2nd": 2, "second": 2, "3rd": 3, "third": 3, "4th": 4, "fourth": 4}
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub_raw = (item.findtext("pubDate") or "").strip()
        desc = (item.findtext("description") or "").strip()
        pub_utc: str | None = None
        if pub_raw:
            try:
                dt = email.utils.parsedate_to_datetime(pub_raw)
                if dt.tzinfo is not None:
                    pub_utc = dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                else:
                    pub_utc = dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            except Exception:
                pub_utc = None

        m_pce = re.search(r"Personal\s+Income\s+and\s+Outlays,\s+([A-Za-z]+)\s+(\d{4})", title, re.I)
        if m_pce:
            mo = _BEA_MONTH_MAP.get(m_pce.group(1).lower())
            yr = int(m_pce.group(2))
            if mo:
                out.append(
                    {
                        "kind": "PCE",
                        "period": f"{yr:04d}-{mo:02d}",
                        "estimate_stage": "monthly",
                        "title": title,
                        "link": link,
                        "pub_utc": pub_utc,
                        "description": desc,
                    }
                )
            continue

        m_gdp = re.search(
            r"(?:Gross\s+Domestic\s+Product|GDP)\b.*?\((Advance|Second|Third)\s+Estimate\).*?(1st|2nd|3rd|4th|First|Second|Third|Fourth)\s+Quarter\s+(\d{4})",
            title,
            re.I,
        )
        if m_gdp:
            stage = m_gdp.group(1).lower()
            q_num = q_ord_map.get(m_gdp.group(2).lower())
            yr = int(m_gdp.group(3))
            if q_num:
                out.append(
                    {
                        "kind": "GDP",
                        "period": f"{yr:04d} Q{q_num}",
                        "estimate_stage": stage,
                        "title": title,
                        "link": link,
                        "pub_utc": pub_utc,
                        "description": desc,
                    }
                )
    return out


def fetch_bea_official_releases() -> dict[str, Any]:
    """Fetch keyless official BEA RSS + press release HTML for zero-delay PCE & GDP release confirmation."""
    res: dict[str, Any] = {"pce": {}, "gdp": {}, "rss_ok": False}
    raw_rss = http_get("https://apps.bea.gov/rss/rss.xml", timeout=20, retries=1)
    items = parse_bea_rss_xml(raw_rss)
    res["rss_ok"] = True
    pce_seen = 0
    gdp_seen = 0
    for it in items:
        kind = it["kind"]
        link = it.get("link") or ""
        if kind == "PCE" and pce_seen < 2 and it["period"] not in res["pce"]:
            pce_seen += 1
            parsed = None
            if link.startswith("https://"):
                try:
                    raw_html = http_get(link, timeout=20, retries=1).decode("utf-8", errors="ignore")
                    parsed = parse_bea_pce_release_html(raw_html, it["period"], it.get("pub_utc"), link)
                except Exception:
                    parsed = None
            if parsed is None and it.get("description"):
                parsed = parse_bea_pce_release_html(it["description"], it["period"], it.get("pub_utc"), link)
            if parsed:
                res["pce"][it["period"]] = parsed
        elif kind == "GDP" and gdp_seen < 3:
            key = (it["period"], it["estimate_stage"])
            if key in res["gdp"]:
                continue
            gdp_seen += 1
            parsed = None
            if link.startswith("https://"):
                try:
                    raw_html = http_get(link, timeout=20, retries=1).decode("utf-8", errors="ignore")
                    parsed = parse_bea_gdp_release_html(raw_html, it["period"], it["estimate_stage"], it.get("pub_utc"), link)
                except Exception:
                    parsed = None
            if parsed is None and it.get("description"):
                parsed = parse_bea_gdp_release_html(it["description"], it["period"], it["estimate_stage"], it.get("pub_utc"), link)
            if parsed:
                res["gdp"][key] = parsed
    return res


def parse_dol_claims_text(text: str, default_year: int | None = None) -> dict[str, Any] | None:
    """Parse official DOL Weekly Unemployment Insurance Claims text (data.pdf or RSS) into structured K figures."""
    clean = re.sub(r"\s+", " ", text or "").strip()
    if not clean:
        return None

    rel_date: datetime.date | None = None
    m_rel = re.search(
        r"(?:Monday|Tuesday|Wednesday|Thursday|Friday),\s+([A-Za-z]+)\s+(\d{1,2}),\s+(\d{4})",
        clean,
        re.I,
    )
    if m_rel:
        mo = _BEA_MONTH_MAP.get(m_rel.group(1).lower())
        if mo:
            try:
                rel_date = datetime.date(int(m_rel.group(3)), mo, int(m_rel.group(2)))
            except ValueError:
                rel_date = None

    ref_year = rel_date.year if rel_date else (default_year or TODAY_UTC.year)

    def _infer_week_date(month_name: str, day_str: str) -> str | None:
        mo = _BEA_MONTH_MAP.get(month_name.lower())
        if not mo:
            return None
        dy = int(day_str)
        yr = ref_year
        if rel_date and mo == 12 and rel_date.month == 1:
            yr = rel_date.year - 1
        try:
            return datetime.date(yr, mo, dy).isoformat()
        except ValueError:
            return None

    m_ic = re.search(
        r"week\s+ending\s+([A-Za-z]+)\s+(\d{1,2}),\s+the\s+advance\s+figure\s+for\s+seasonally\s+adjusted\s+initial\s+claims\s+was\s+([\d,]+)",
        clean,
        re.I,
    )
    if not m_ic:
        return None
    ic_week = _infer_week_date(m_ic.group(1), m_ic.group(2))
    ic_raw = safe_float(m_ic.group(3))
    if not ic_week or ic_raw is None:
        return None
    ic_k = clean_zero(ic_raw / 1000.0, 1)

    prev_ic_k: float | None = None
    m_prev_unrev = re.search(r"previous\s+week(?:'s|’s)\s+unrevised\s+level\s+of\s+([\d,]+)", clean, re.I)
    m_prev_rev = re.search(
        r"previous\s+week(?:'s|’s)\s+level\s+was\s+revised\s+(?:up|down)\s+by\s+[\d,]+\s+from\s+[\d,]+\s+to\s+([\d,]+)",
        clean,
        re.I,
    )
    if m_prev_rev:
        pv = safe_float(m_prev_rev.group(1))
        if pv is not None:
            prev_ic_k = clean_zero(pv / 1000.0, 1)
    elif m_prev_unrev:
        pv = safe_float(m_prev_unrev.group(1))
        if pv is not None:
            prev_ic_k = clean_zero(pv / 1000.0, 1)

    cc_week: str | None = None
    cc_k: float | None = None
    m_cc = re.search(
        r"seasonally\s+adjusted\s+insured\s+unemployment\s+during\s+the\s+week\s+ending\s+([A-Za-z]+)\s+(\d{1,2})\s+was\s+([\d,]+)",
        clean,
        re.I,
    )
    if m_cc:
        cc_week = _infer_week_date(m_cc.group(1), m_cc.group(2))
        cc_raw = safe_float(m_cc.group(3))
        if cc_week and cc_raw is not None:
            cc_k = clean_zero(cc_raw / 1000.0, 0)

    return {
        "release_date": rel_date.isoformat() if rel_date else None,
        "initial_week_ending": ic_week,
        "initial_claims_k": ic_k,
        "previous_initial_claims_k": prev_ic_k,
        "continued_week_ending": cc_week,
        "continued_claims_k": cc_k,
        "source": "DOL",
    }


def parse_dol_claims_pdf(raw_pdf: bytes, default_year: int | None = None) -> dict[str, Any] | None:
    """Extract official weekly claims from DOL data.pdf using stdlib zlib only."""
    for st in re.findall(rb"stream\r?\n(.*?)\r?\nendstream", raw_pdf, re.S)[:8]:
        try:
            dec = zlib.decompress(st).decode("latin1", errors="ignore")
        except Exception:
            continue
        joined = "".join(re.findall(r"\(([^()]*)\)", dec))
        if "seasonally adjusted initial claims" in joined.lower():
            parsed = parse_dol_claims_text(joined, default_year=default_year)
            if parsed:
                return parsed
    return None


def fetch_dol_weekly_claims() -> dict[str, Any] | None:
    """Fetch zero-delay official DOL Weekly Initial & Continued Claims (data.pdf primary, RSS fallback)."""
    try:
        raw_pdf = http_get("https://www.dol.gov/ui/data.pdf", timeout=20, retries=1)
        parsed = parse_dol_claims_pdf(raw_pdf)
        if parsed:
            return parsed
    except Exception:
        pass
    try:
        raw_rss = http_get("https://www.dol.gov/rss/releases.xml", timeout=20, retries=1)
        root = ET.fromstring(raw_rss)
        for item in root.findall(".//item"):
            title = (item.findtext("title") or "").strip()
            if "unemployment insurance weekly claims" in title.lower():
                pub_raw = (item.findtext("pubDate") or "").strip()
                def_yr = TODAY_UTC.year
                if pub_raw:
                    try:
                        def_yr = email.utils.parsedate_to_datetime(pub_raw).year
                    except Exception:
                        pass
                desc = _strip_html_text(item.findtext("description") or "")
                parsed = parse_dol_claims_text(desc, default_year=def_yr)
                if parsed:
                    return parsed
    except Exception:
        pass
    return None


def select_freshest_monthly_ym(
    bea_ym: dict[tuple[int, int], float],
    fred_ym: dict[tuple[int, int], float],
    bea_code: str,
    fred_code: str,
) -> tuple[dict[tuple[int, int], float], str, str]:
    """Choose the fresher official monthly source; BEA NIPA wins ties for zero-lag & revision consistency."""
    bea_max = max(bea_ym.keys()) if bea_ym else None
    fred_max = max(fred_ym.keys()) if fred_ym else None
    if bea_max is not None and (fred_max is None or bea_max >= fred_max):
        return bea_ym, "BEA", bea_code
    if fred_max is not None:
        return fred_ym, "FRED", fred_code
    return {}, "BEA", bea_code


def select_freshest_quarterly_pts(
    bea_q_pts: list[tuple[str, float]],
    fred_q_pts: list[tuple[str, float]],
    bea_gdp_releases: dict[tuple[str, str], dict[str, Any]] | None = None,
    cutoff: str = HISTORY_CUTOFF_5Y,
) -> tuple[list[dict[str, Any]], str, str]:
    """Choose fresher quarterly GDP source (BEA NIPA wins ties) and apply any newer official BEA press release."""
    bea_hist = dedupe_sort_points(bea_q_pts, cutoff) if bea_q_pts else []
    fred_hist = dedupe_sort_points(fred_q_pts, cutoff) if fred_q_pts else []
    bea_max = bea_hist[-1]["date"] if bea_hist else ""
    fred_max = fred_hist[-1]["date"] if fred_hist else ""
    if bea_hist and bea_max >= fred_max:
        chosen, src, code = list(bea_hist), "BEA", "A191RL"
    elif fred_hist:
        chosen, src, code = list(fred_hist), "FRED", "A191RL1Q225SBEA"
    else:
        chosen, src, code = [], "BEA", "A191RL"

    if bea_gdp_releases:
        q_to_m = {"1": "01", "2": "04", "3": "07", "4": "10"}
        stage_rank = {"advance": 1, "second": 2, "third": 3}
        best_by_q: dict[str, tuple[int, float]] = {}
        for (per, stage), info in bea_gdp_releases.items():
            m_q = re.match(r"^(\d{4})\s+Q([1-4])$", str(per or "").strip())
            saar = safe_float((info or {}).get("qoq_saar"))
            if not m_q or saar is None:
                continue
            q_iso = f"{m_q.group(1)}-{q_to_m[m_q.group(2)]}-01"
            rk = stage_rank.get(str(stage).lower(), 0)
            if q_iso not in best_by_q or rk >= best_by_q[q_iso][0]:
                best_by_q[q_iso] = (rk, clean_zero(saar, 1))
        if best_by_q:
            by_date = {p["date"]: float(p["value"]) for p in chosen}
            changed = False
            for q_iso, (_, saar_v) in best_by_q.items():
                if q_iso not in by_date or abs(by_date[q_iso] - saar_v) >= 0.05:
                    by_date[q_iso] = saar_v
                    changed = True
            if changed:
                chosen = dedupe_sort_points(list(by_date.items()), cutoff)
                src, code = "BEA", "A191RL"
    return chosen, src, code


def merge_weekly_dol_point(
    hist_list: list[dict[str, Any]],
    week_ending_iso: str | None,
    val_k: float | None,
    *,
    raw_threshold: float = 10_000.0,
    digits: int = 1,
) -> list[dict[str, Any]]:
    """Normalize weekly claims history to K and merge a newer official DOL reading if fresher than FRED."""
    norm: list[dict[str, Any]] = []
    if hist_list:
        scale = 1000.0 if (hist_list[-1].get("value") is not None and float(hist_list[-1]["value"]) > raw_threshold) else 1.0
        for p in hist_list:
            d = str(p.get("date") or "")
            v = safe_float(p.get("value"))
            if d and v is not None:
                norm.append({"date": d, "value": clean_zero(v / scale, digits)})
    if week_ending_iso and val_k is not None:
        by_d = {p["date"]: p["value"] for p in norm}
        if not norm or week_ending_iso >= norm[-1]["date"]:
            by_d[week_ending_iso] = clean_zero(val_k, digits)
            norm = [{"date": d, "value": by_d[d]} for d in sorted(by_d.keys())]
    return norm


def fetch_fed_h41_latest() -> dict[str, list[tuple[str, float]]]:
    """Parse current Fed H.4.1 release HTML for latest & prior-week WALCL, WTREGEN, and WRESBAL (M USD)."""
    url = "https://www.federalreserve.gov/releases/h41/current/h41.htm"
    raw = http_get(url, timeout=20)
    text = raw.decode("utf-8", errors="ignore")

    m_date = re.search(r"Wednesday\s+([A-Z][a-z]+\s+\d{1,2},\s+\d{4})", text)
    if not m_date:
        return {"WALCL": [], "WTREGEN": [], "WRESBAL": [], "WLCFLPCL": []}
    date_str = m_date.group(1)
    wed_dt: datetime.date | None = None
    for fmt in ("%b %d, %Y", "%B %d, %Y"):
        try:
            wed_dt = datetime.datetime.strptime(date_str, fmt).date()
            break
        except ValueError:
            continue
    if wed_dt is None:
        return {"WALCL": [], "WTREGEN": [], "WRESBAL": [], "WLCFLPCL": []}
    prev_wed = wed_dt - datetime.timedelta(days=7)

    def parse_h41_num(cell: str) -> float | None:
        cleaned = html.unescape(cell).replace("\xa0", " ")
        cleaned = re.sub(r"\s+", "", cleaned)
        return safe_float(cleaned)

    walcl_pts: list[tuple[str, float]] = []
    tga_pts: list[tuple[str, float]] = []
    res_pts: list[tuple[str, float]] = []
    pcl_pts: list[tuple[str, float]] = []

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
        # Table 1 Loans -> Primary credit: [Label, Week avg, Chg 1w, Chg 1y, Wednesday level]
        if label == "Primary credit" and not pcl_pts and len(cells) >= 5:
            wed_lvl = parse_h41_num(cells[4])
            if wed_lvl is not None and wed_lvl >= 0:
                pcl_pts.append((wed_dt.isoformat(), wed_lvl))
    return {"WALCL": walcl_pts, "WTREGEN": tga_pts, "WRESBAL": res_pts, "WLCFLPCL": pcl_pts}


def fetch_fed_h41_full(start_date: str) -> dict[str, list[tuple[str, float]]]:
    """Fetch Federal Reserve official H.4.1 XML zip for full 5Y weekly WALCL, WTREGEN, WRESBAL, WLCFLPCL (M USD)."""
    url = "https://www.federalreserve.gov/releases/h41/data/FRB_h41_xml.zip"
    target_map = {
        "RESPPMA_N.WW": "WALCL",       # Total assets (less eliminations), Wednesday level, M USD
        "RESPPLLDT_N.WW": "WTREGEN",   # U.S. Treasury, General Account, Wednesday level, M USD
        "RESH4R_XAW_N.WW": "WRESBAL",  # Reserve balances with Federal Reserve Banks, week avg, M USD
        "RESPPALDP_N.WW": "WLCFLPCL",  # Loans: Primary credit (Discount Window), Wednesday level, M USD
    }
    out: dict[str, list[tuple[str, float]]] = {"WALCL": [], "WTREGEN": [], "WRESBAL": [], "WLCFLPCL": []}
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


AUCTION_TAIL_UNAVAILABLE_NOTE = (
    "官方 TreasuryDirect / FiscalData 拍卖库未公开 1:00 PM ET 盘中 OTC 发行前（WI）收益率；"
    "严禁以 median_yield 或前日 CMT 利率冒充 WI 计算 tail_bps。"
)


def compute_auction_microstructure(
    *,
    comp_accepted: float | None,
    primary_dealer_accepted: float | None,
    indirect_bidder_accepted: float | None,
    direct_bidder_accepted: float | None,
    high_yield: float | None,
    median_yield: float | None = None,
    wi_yield: float | None = None,
) -> dict[str, Any]:
    """Compute Treasury auction bidder allocation shares (% of comp_accepted) and honest WI tail fields.

    Zero-fabrication rule: tail_bps is ONLY computed when a verified official WI yield is provided;
    median_yield is NEVER substituted for WI (it is exposed separately as high_minus_median_bps).
    """
    denom = safe_float(comp_accepted)
    pd_val = safe_float(primary_dealer_accepted)
    ind_val = safe_float(indirect_bidder_accepted)
    dir_val = safe_float(direct_bidder_accepted)

    def _share(num: float | None) -> float | None:
        if denom is None or denom <= 0 or num is None or num < 0:
            return None
        return clean_zero(num / denom * 100.0, 2)

    hy = safe_float(high_yield)
    med = safe_float(median_yield)
    wi = safe_float(wi_yield)

    high_minus_median_bps = (
        clean_zero((hy - med) * 100.0, 2) if (hy is not None and med is not None) else None
    )
    if wi is not None and hy is not None:
        tail_bps: float | None = clean_zero((hy - wi) * 100.0, 2)
        tail_status = "ok"
        tail_note = "官方 WI 收益率直算：(high_yield - wi_yield) * 100 bps。"
    else:
        tail_bps = None
        wi = None
        tail_status = "unavailable"
        tail_note = AUCTION_TAIL_UNAVAILABLE_NOTE

    return {
        "primary_dealer_pct": _share(pd_val),
        "indirect_bidder_pct": _share(ind_val),
        "direct_bidder_pct": _share(dir_val),
        "wi_yield": clean_zero(wi, 3) if wi is not None else None,
        "tail_bps": tail_bps,
        "tail_status": tail_status,
        "tail_note": tail_note,
        "median_yield": clean_zero(med, 3) if med is not None else None,
        "high_minus_median_bps": high_minus_median_bps,
    }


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
                rec_d = (r.get("auction_date") or r.get("record_date") or "")[:10]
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
                micro = compute_auction_microstructure(
                    comp_accepted=safe_float(r.get("comp_accepted")),
                    primary_dealer_accepted=safe_float(r.get("primary_dealer_accepted")),
                    indirect_bidder_accepted=safe_float(r.get("indirect_bidder_accepted")),
                    direct_bidder_accepted=safe_float(r.get("direct_bidder_accepted")),
                    high_yield=hy,
                    median_yield=safe_float(r.get("avg_med_yield")),
                    wi_yield=None,
                )
                records.append(
                    {
                        "cusip": (r.get("cusip") or "").strip(),
                        "issue_date": issue_d,
                        "record_date": rec_d or issue_d,
                        "security_type": norm_type,
                        "security_term": sec_term,
                        "orig_term": (r.get("original_security_term") or sec_term).strip(),
                        "offering_b_usd": round(off_amt / 1e9, 2) if off_amt is not None else None,
                        "accepted_b_usd": round(acc_amt / 1e9, 2) if acc_amt is not None else None,
                        "bid_to_cover": round(btc, 2) if btc is not None else None,
                        "high_yield": round(hy, 3) if hy is not None else None,
                        **micro,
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
                comp_in = safe_float(r.get("subtotalCompetitiveParAwardedInsideOfOfferingAmount"))
                comp_out = safe_float(r.get("subtotalCompetitiveParAwardedOutsideOfOfferingAmount")) or 0.0
                comp_tot = (comp_in + comp_out) if comp_in is not None else None
                micro = compute_auction_microstructure(
                    comp_accepted=comp_tot,
                    primary_dealer_accepted=safe_float(r.get("primaryDealersCompetitiveParAwarded")),
                    indirect_bidder_accepted=safe_float(r.get("indirectBiddersCompetitiveParAwarded")),
                    direct_bidder_accepted=safe_float(r.get("directBiddersCompetitiveParAwarded")),
                    high_yield=hy,
                    median_yield=safe_float(r.get("medianYield")),
                    wi_yield=None,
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
                        **micro,
                    }
                )
        sources_used.append("TreasuryDirect")
    except Exception as exc:
        print(f"[WARN] TreasuryDirect auctions error: {exc}", file=sys.stderr)

    # Deduplicate by (issue_date, cusip or term+type+offering), preferring entries with richer auction microstructure
    dedup: dict[tuple[Any, ...], dict[str, Any]] = {}
    score_fields = (
        "accepted_b_usd",
        "bid_to_cover",
        "high_yield",
        "primary_dealer_pct",
        "indirect_bidder_pct",
        "direct_bidder_pct",
        "median_yield",
    )
    for rec in records:
        key = (
            rec["issue_date"],
            rec["cusip"] if rec["cusip"] else f"{rec['security_type']}|{rec['security_term']}|{rec['offering_b_usd']}",
        )
        prev = dedup.get(key)
        if prev is None:
            dedup[key] = rec
        else:
            prev_score = sum(prev.get(fk) is not None for fk in score_fields)
            cur_score = sum(rec.get(fk) is not None for fk in score_fields)
            if cur_score >= prev_score:
                merged = dict(rec)
                for fk in score_fields:
                    if merged.get(fk) is None and prev.get(fk) is not None:
                        merged[fk] = prev[fk]
                dedup[key] = merged
            else:
                merged = dict(prev)
                for fk in score_fields:
                    if merged.get(fk) is None and rec.get(fk) is not None:
                        merged[fk] = rec[fk]
                dedup[key] = merged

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
        y_int, m_int = int(ym[:4]), int(ym[5:7])
        month_end = datetime.date(y_int, m_int, calendar.monthrange(y_int, m_int)[1])
        mix_row: dict[str, Any] = {
            "month": ym,
            "bills_b_usd": round(b, 1),
            "coupons_b_usd": round(c, 1),
            "tips_frn_b_usd": round(tf, 1),
            "total_b_usd": round(tot, 1),
            "bills_share_pct": round(b / tot * 100.0, 1) if tot > 0 else 0.0,
        }
        if TODAY_UTC < month_end:
            mix_row["is_mtd"] = True
            mix_row["as_of_date"] = TODAY_UTC.isoformat()
        issuance_mix.append(mix_row)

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
            "primary_dealer_pct": r.get("primary_dealer_pct"),
            "indirect_bidder_pct": r.get("indirect_bidder_pct"),
            "direct_bidder_pct": r.get("direct_bidder_pct"),
            "wi_yield": r.get("wi_yield"),
            "tail_bps": r.get("tail_bps"),
            "tail_status": r.get("tail_status", "unavailable"),
            "tail_note": r.get("tail_note", AUCTION_TAIL_UNAVAILABLE_NOTE),
            "median_yield": r.get("median_yield"),
            "high_minus_median_bps": r.get("high_minus_median_bps"),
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

FED_OFFICIAL_PROFILES: dict[str, dict[str, Any]] = {
    "warsh": {
        "name_zh": "凯文·沃什",
        "name_en": "Kevin Warsh",
        "role_zh": "美联储主席",
        "role_en": "Chairman",
        "voter_status": "永久票委",
        "priority": "1",
        "policy_weight": 3.0,
        "is_active_member": True,
        "is_core_trio": True,
    },
    "williams": {
        "name_zh": "约翰·威廉姆斯",
        "name_en": "John C. Williams",
        "role_zh": "纽约联储主席（FOMC 副主席）",
        "role_en": "President, NY Fed",
        "voter_status": "永久票委",
        "priority": "2",
        "policy_weight": 2.0,
        "is_active_member": True,
        "is_core_trio": True,
    },
    "jefferson": {
        "name_zh": "菲利普·杰斐逊",
        "name_en": "Philip N. Jefferson",
        "role_zh": "美联储副主席",
        "role_en": "Vice Chair",
        "voter_status": "永久票委",
        "priority": "3",
        "policy_weight": 2.0,
        "is_active_member": True,
        "is_core_trio": True,
    },
    "bowman": {
        "name_zh": "米歇尔·鲍曼",
        "name_en": "Michelle W. Bowman",
        "role_zh": "金融监管副主席",
        "role_en": "Vice Chair for Supervision",
        "voter_status": "永久票委",
        "priority": "4",
        "policy_weight": 2.0,
        "is_active_member": True,
        "is_core_trio": False,
    },
    "waller": {
        "name_zh": "克里斯托弗·沃勒",
        "name_en": "Christopher J. Waller",
        "role_zh": "美联储理事",
        "role_en": "Governor",
        "voter_status": "永久票委",
        "priority": "5",
        "policy_weight": 1.5,
        "is_active_member": True,
        "is_core_trio": False,
    },
    "cook": {
        "name_zh": "丽莎·库克",
        "name_en": "Lisa D. Cook",
        "role_zh": "美联储理事",
        "role_en": "Governor",
        "voter_status": "永久票委",
        "priority": "6",
        "policy_weight": 1.5,
        "is_active_member": True,
        "is_core_trio": False,
    },
    "barr": {
        "name_zh": "迈克尔·巴尔",
        "name_en": "Michael S. Barr",
        "role_zh": "美联储理事",
        "role_en": "Governor",
        "voter_status": "永久票委",
        "priority": "7",
        "policy_weight": 1.5,
        "is_active_member": True,
        "is_core_trio": False,
    },
    "miran": {
        "name_zh": "斯蒂芬·米兰",
        "name_en": "Stephen I. Miran",
        "role_zh": "美联储理事",
        "role_en": "Governor",
        "voter_status": "永久票委",
        "priority": "8",
        "policy_weight": 1.5,
        "is_active_member": True,
        "is_core_trio": False,
    },
    "powell": {
        "name_zh": "杰罗姆·鲍威尔",
        "name_en": "Jerome H. Powell",
        "role_zh": "前主席（卸任/历史降权）",
        "role_en": "Former Chair",
        "voter_status": "历史记录",
        "priority": "9",
        "policy_weight": 0.5,
        "is_active_member": False,
        "is_core_trio": False,
    },
    "kugler": {
        "name_zh": "阿德里安娜·库格勒",
        "name_en": "Adriana D. Kugler",
        "role_zh": "美联储前理事（历史降权）",
        "role_en": "Former Governor",
        "voter_status": "历史记录",
        "priority": "10",
        "policy_weight": 0.5,
        "is_active_member": False,
        "is_core_trio": False,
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


NEGATION_TOKENS = {
    "not",
    "no",
    "never",
    "unlikely",
    "cannot",
    "can't",
    "don't",
    "doesn't",
    "didn't",
    "won't",
    "isn't",
    "aren't",
    "hardly",
    "rarely",
    "without",
}
CONCESSION_LEAD_RE = re.compile(r"^\s*(?:although|though|even though|while|despite|whereas)\b", re.I)
FLIP_HAWK_PHRASES = {
    "further tightening",
    "additional firming",
    "rate increase",
    "raise the target range",
    "raising the federal funds rate",
    "tighten policy",
    "tightening monetary policy",
    "upside risks to inflation",
}
FLIP_DOVE_PHRASES = {
    "rate cut",
    "cut rates",
    "lower the target range",
    "lowering the policy rate",
    "reduce the policy rate",
    "recession",
    "downside risks to employment",
    "downside risks to the labor market",
}


POLICY_TITLE_RE = re.compile(
    r"(monetary\s+policy|economic\s+(?:outlook|conditions|update|perspectives|activity)|"
    r"inflation|price\s+stability|labor\s+market|employment|interest\s+rate|federal\s+funds|"
    r"balance\s+sheet|fomc|dual\s+mandate|u\.s\.\s+economy|cross\s+currents|undiscovered\s+country)",
    re.I,
)

NON_POLICY_TITLE_RE = re.compile(
    r"(community\s+(?:reinvestment|development|banking)|underserved\s+communities|"
    r"financial\s+literacy|payment\s+system|fednow|cybersecurity|climate|supervision\s+of\s+banks|"
    r"inequality\s+and\s+the\s+future|financial\s+stability\s+implications)",
    re.I,
)

SPEECH_TOPIC_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("货币政策", ("monetary policy", "federal funds", "target range", "fomc", "policy rate", "interest rate", "dual mandate")),
    ("通胀", ("inflation", "price stability", "pce", "cpi", "disinflation", "tariff", "price pressures")),
    ("就业", ("labor market", "employment", "unemployment", "payroll", "hiring", "layoff", "wages", "job market")),
    ("流动性", ("balance sheet", "liquidity", "reserves", "quantitative tightening", "repo", "treasury market", "discount window", "standing repo")),
    ("监管", ("supervision", "bank regulation", "capital requirement", "basel", "stress test", "community bank", "financial stability", "banking system")),
    ("经济前景", ("economic outlook", "economic conditions", "gdp", "productivity", "consumer spending", "growth", "supply side")),
    ("人工智能", ("artificial intelligence", "generative ai", "ai adoption", "automation")),
]


def classify_speech_factual(title: str, paragraphs: list[str]) -> dict[str, Any]:
    """Pure factual classifier for official Fed speeches (zero bag-of-words hawk/dove sentiment scoring).

    Returns policy relevance, factual Chinese topic tags, verbatim quotes, and a concise factual Chinese digest.
    """
    title_clean = (title or "").strip()
    title_low = title_clean.lower()
    body_text = " ".join(paragraphs)
    full_low = f"{title_clean}. {body_text}".lower()

    context_hits = sum(1 for kw in MONETARY_CONTEXT_KEYWORDS if kw in full_low)
    title_is_policy = bool(POLICY_TITLE_RE.search(title_low))
    title_is_non_policy = bool(NON_POLICY_TITLE_RE.search(title_low))

    # Fix: explicitly honor monetary-policy / economic-conditions titles (e.g. Barr "Economic Conditions and Monetary Policy")
    # as well as speeches with >=3 substantive monetary context keywords in body.
    if title_is_policy:
        is_policy_relevant = True
    elif title_is_non_policy:
        is_policy_relevant = False
    else:
        is_policy_relevant = context_hits >= 3

    topic_tags: list[str] = []
    for tag_zh, keywords in SPEECH_TOPIC_RULES:
        if any(kw in title_low for kw in keywords):
            topic_tags.append(tag_zh)
        elif sum(1 for kw in keywords if kw in full_low) >= 2:
            topic_tags.append(tag_zh)
    if not topic_tags:
        topic_tags.append("货币政策" if is_policy_relevant else "监管与机构致辞")
    topic_tags = topic_tags[:4]

    # Extract 1-2 genuine verbatim substantive sentences from official paragraphs
    scored_sents: list[tuple[float, str]] = []
    quote_anchors = (
        "monetary policy",
        "inflation",
        "labor market",
        "employment",
        "target range",
        "federal funds",
        "balance sheet",
        "economic outlook",
        "dual mandate",
        "price stability",
        "fomc",
        "reserves",
        "interest rate",
        "gdp",
        "growth",
    )
    for para in paragraphs[:35]:
        for sent in re.split(r"(?<=[.!?])\s+", para):
            s = sent.strip()
            if not (65 <= len(s) <= 270):
                continue
            sl = s.lower()
            if any(b in sl for b in ("thank you", "pleasure to be", "views are my own", "disclaimer", "footnote")):
                continue
            pts = sum(2.0 for kw in quote_anchors if kw in sl)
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
        for sent in re.split(r"(?<=[.!?])\s+", paragraphs[0]):
            s = sent.strip()
            if 50 <= len(s) <= 270:
                quotes.append(s)
                break

    kind_zh = "货币政策 / 宏观前景主题讲话" if is_policy_relevant else "监管 / 专题或开幕致辞"
    digest_zh = f"{kind_zh}，议题涉及{'、'.join(topic_tags)}（详见官方英文原句与原文链接）。"

    return {
        "is_policy_relevant": is_policy_relevant,
        "policy_relevant": is_policy_relevant,
        "topic_tags": topic_tags,
        "digest_zh": digest_zh,
        "quotes": quotes,
    }


def build_fed_speakers_archive(
    processed: list[dict[str, Any]],
    *,
    sources_used: list[str] | None = None,
    months_back: int = 18,
    ref_date: datetime.date | None = None,
) -> dict[str, Any]:
    """Assemble pure-fact Fed speakers archive with strict active-only aggregation & deprecated stance fields."""
    ref = ref_date or TODAY_UTC
    cutoff_90d = (ref - datetime.timedelta(days=90)).isoformat()

    by_off_done: dict[str, list[dict[str, Any]]] = {}
    for sp in processed:
        by_off_done.setdefault(sp["official_id"], []).append(sp)

    officials_out: list[dict[str, Any]] = []
    for oid, prof in sorted(FED_OFFICIAL_PROFILES.items(), key=lambda kv: int(kv[1]["priority"])):
        sp_list = by_off_done.get(oid, [])
        if not sp_list:
            continue
        sp_list.sort(key=lambda x: (x["date"], x["id"]))
        is_active = bool(prof.get("is_active_member", True))
        policy_sps = [x for x in sp_list if x.get("is_policy_relevant", x.get("policy_relevant", False))]
        latest_policy_sp = policy_sps[-1] if policy_sps else None
        anchor_sp = latest_policy_sp or sp_list[-1]

        latest_policy_date = latest_policy_sp["date"] if latest_policy_sp else None
        days_since_policy: int | None = None
        if latest_policy_date:
            try:
                days_since_policy = max(0, (ref - datetime.date.fromisoformat(latest_policy_date)).days)
            except ValueError:
                days_since_policy = None
        is_stale_speech = bool(days_since_policy is None or days_since_policy > 90)

        speeches_90d = sum(1 for x in sp_list if x["date"] >= cutoff_90d)
        policy_speeches_90d = sum(1 for x in policy_sps if x["date"] >= cutoff_90d)

        # Deduplicated factual topic tags from latest policy speech (or recent 3 speeches)
        off_tags: list[str] = []
        for sp_item in ([anchor_sp] + list(reversed(sp_list[-3:]))):
            for t in sp_item.get("topic_tags") or []:
                if t not in off_tags:
                    off_tags.append(t)
            if len(off_tags) >= 4:
                break

        timeline_src = policy_sps if len(policy_sps) >= 2 else sp_list
        trajectory = [
            {
                "date": x["date"],
                "title": x["title"],
                "is_policy_relevant": bool(x.get("is_policy_relevant", x.get("policy_relevant", False))),
                "topic_tags": list(x.get("topic_tags") or []),
                "score": None,
                "stance_code": None,
                "stance_label": None,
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
                "policy_weight": float(prof.get("policy_weight", 1.0)),
                "is_active_member": is_active,
                "is_core_trio": bool(prof.get("is_core_trio", False)),
                "speech_count": len(sp_list),
                "policy_speech_count": len(policy_sps),
                "speeches_last_90d_count": speeches_90d,
                "policy_speeches_last_90d_count": policy_speeches_90d,
                "latest_date": anchor_sp["date"],
                "latest_policy_date": latest_policy_date,
                "days_since_latest_policy": days_since_policy,
                "is_stale_speech": is_stale_speech,
                "latest_title": anchor_sp["title"],
                "latest_url": anchor_sp["url"],
                "latest_quote": anchor_sp["quotes"][0] if anchor_sp.get("quotes") else "",
                "latest_digest_zh": anchor_sp.get("digest_zh") or "",
                "topic_tags": off_tags,
                # Deprecated pseudo-quant stance keys preserved as null for backwards JSON compatibility
                "stance_score": None,
                "latest_score": None,
                "latest_stance_code": None,
                "latest_stance_label": None,
                "stance_shift": None,
                "stance_shift_label": None,
                "score_delta": None,
                "trajectory": trajectory,
            }
        )

    processed_sorted = sorted(
        processed,
        key=lambda x: (x["date"], bool(x.get("is_policy_relevant", x.get("policy_relevant", False)))),
        reverse=True,
    )

    # STRICT active-only aggregation (NEVER include former officials Powell/Kugler in active counts!)
    active_offs = [o for o in officials_out if o.get("is_active_member") is True]
    former_offs = [o for o in officials_out if o.get("is_active_member") is not True]
    active_ids = {o["id"] for o in active_offs}
    active_speeches = [x for x in processed_sorted if x.get("official_id") in active_ids]
    active_policy_speeches = [
        x for x in active_speeches if x.get("is_policy_relevant", x.get("policy_relevant", False))
    ]
    active_speeches_90d = sum(1 for x in active_speeches if x["date"] >= cutoff_90d)
    active_policy_speeches_90d = sum(1 for x in active_policy_speeches if x["date"] >= cutoff_90d)
    latest_active_date = active_speeches[0]["date"] if active_speeches else None
    stale_active_count = sum(1 for o in active_offs if o.get("is_stale_speech"))

    return {
        "stance_scoring_status": "deprecated_factual_only",
        "meta": {
            "schema_version": "2.2",
            "generated_at": GENERATED_AT,
            "as_of_date": latest_active_date or (processed_sorted[0]["date"] if processed_sorted else ref.isoformat()),
            "sources": sources_used or ["Federal Reserve"],
            "window_months": months_back,
            "boundary": BOUNDARY_NOTE,
        },
        "methodology": (
            "纯事实官方讲话档案（已彻底废止词袋伪量化鹰鸽打分）：直连美联储理事会（federalreserve.gov）与纽约联储（newyorkfed.org）"
            "官方演讲全文，仅提取政策相关性分类、事实议题标签（货币政策/通胀/就业/流动性/监管等）、英文原句摘录、中文事实摘要及距今天数（>90天标示陈旧）；"
            "在任统计严格仅计入现任 FOMC 核心/理事（8人），卸任官员独立存档不混入在任汇总。"
        ),
        "summary": {
            "stance_scoring_status": "deprecated_factual_only",
            "total_speeches": len(processed_sorted),
            "active_total_speeches": len(active_speeches),
            "policy_speeches": len(active_policy_speeches),
            "active_speeches_last_90d": active_speeches_90d,
            "active_policy_speeches_last_90d": active_policy_speeches_90d,
            "latest_active_speech_date": latest_active_date,
            "officials_count": len(active_offs),
            "total_archived_officials_count": len(officials_out),
            "active_officials_count": len(active_offs),
            "former_officials_count": len(former_offs),
            "stale_active_officials_count": stale_active_count,
            # Deprecated bag-of-words pseudo-quant keys preserved as null
            "hawkish_officials": None,
            "neutral_officials": None,
            "dovish_officials": None,
            "avg_stance_score": None,
            "weighted_stance_score": None,
            "core_trio_score": None,
            "status": "ok" if processed_sorted else "unavailable",
        },
        "officials": officials_out,
        "speeches": processed_sorted,
    }


def fetch_fed_speakers(months_back: int = 18) -> dict[str, Any]:
    """Fetch official Federal Reserve & NY Fed speeches, extract factual tags, digests & verbatim quotes."""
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

    # Parallel fetch full official speech text & classify factually (zero pseudo-quant sentiment scores)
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
        classified = classify_speech_factual(title, paragraphs)
        prof = FED_OFFICIAL_PROFILES[cand["official_id"]]
        return {
            "id": f"{cand['official_id']}-{cand['date'].replace('-', '')}-{abs(hash(cand['url'])) % 10000:04d}",
            "date": cand["date"],
            "official_id": cand["official_id"],
            "is_active_member": bool(prof.get("is_active_member", True)),
            "speaker_zh": prof["name_zh"],
            "speaker_en": prof["name_en"],
            "role_zh": prof["role_zh"],
            "role_en": prof["role_en"],
            "title": title,
            "location": cand["location"],
            "source": cand["source"],
            "url": cand["url"],
            "is_policy_relevant": classified["is_policy_relevant"],
            "policy_relevant": classified["policy_relevant"],
            "topic_tags": classified["topic_tags"],
            "digest_zh": classified["digest_zh"],
            "quotes": classified["quotes"],
            # Deprecated pseudo-quant keys preserved as null / empty list for backwards compatibility
            "stance_score": None,
            "stance_code": None,
            "stance_label": None,
            "stance_shift": None,
            "stance_shift_label": None,
            "score_delta": None,
            "hawkish_hits": [],
            "dovish_hits": [],
        }

    processed: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for res in pool.map(process_one, selected):
            if res is not None:
                processed.append(res)

    return build_fed_speakers_archive(
        processed,
        sources_used=sources_used,
        months_back=months_back,
        ref_date=TODAY_UTC,
    )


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


def compute_spread(
    a_pts: list[tuple[str, float]], b_pts: list[tuple[str, float]], min_date: str | None = HISTORY_CUTOFF_5Y
) -> list[dict[str, Any]]:
    ma = dict(a_pts)
    mb = dict(b_pts)
    pts = [(d, round(ma[d] - mb[d], 2)) for d in sorted(set(ma) & set(mb))]
    return dedupe_sort_points(pts, min_date)


def compute_t5yie_from_treasury(
    dgs5_pts: list[tuple[str, float]], dfii5_pts: list[tuple[str, float]]
) -> list[dict[str, Any]]:
    """Derive daily 5Y Breakeven Inflation (T5YIE = DGS5 - DFII5) from official US Treasury curves."""
    return compute_spread(dgs5_pts, dfii5_pts, HISTORY_CUTOFF_5Y)


def compute_cleveland_5y5y(
    exp5y_pts: list[tuple[str, float]] | list[dict[str, Any]],
    exp10y_pts: list[tuple[str, float]] | list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Derive Cleveland Fed same-measure (P-measure) 5Y5Y forward expected inflation (%)
    geometrically from EXPINF5YR and EXPINF10YR:
        ((1 + e10/100)^10 / (1 + e5/100)^5)^(1/5) - 1
    """
    def _to_map(items: list[tuple[str, float]] | list[dict[str, Any]]) -> dict[str, float]:
        out: dict[str, float] = {}
        for it in items or []:
            if isinstance(it, dict):
                d, v = it.get("date"), it.get("value")
            else:
                d, v = it[0], it[1]
            if isinstance(d, str) and isinstance(v, (int, float)) and math.isfinite(v):
                out[d] = float(v)
        return out

    m5 = _to_map(exp5y_pts)
    m10 = _to_map(exp10y_pts)
    pts: list[tuple[str, float]] = []
    for d in sorted(set(m5) & set(m10)):
        e5 = m5[d] / 100.0
        e10 = m10[d] / 100.0
        if 1.0 + e5 <= 0.0 or 1.0 + e10 <= 0.0:
            continue
        fwd = (((1.0 + e10) ** 10 / (1.0 + e5) ** 5) ** (1.0 / 5.0) - 1.0) * 100.0
        if math.isfinite(fwd):
            pts.append((d, round(fwd, 4)))
    return dedupe_sort_points(pts, HISTORY_CUTOFF_5Y)


def compute_infl_exp_slope(
    exp2y_h: list[dict[str, Any]], ref_5y5y_h: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Compute monthly INFL_EXP_SLOPE_2Y_5Y5Y = EXPINF2YR - 5Y5Y_anchor (pp), aligning each month by monthly mean."""
    if not exp2y_h or not ref_5y5y_h:
        return []
    t_dates = [p["date"] for p in ref_5y5y_h]
    t_vals = [p["value"] for p in ref_5y5y_h]
    pts: list[tuple[str, float]] = []
    for p in exp2y_h:
        d = p["date"]
        ym = d[:7]
        # Prefer average of anchor observations within the same YYYY-MM, else latest on or before month-end
        same_m = [v for td, v in zip(t_dates, t_vals) if td[:7] == ym]
        if same_m:
            ref_v = statistics.mean(same_m)
        else:
            ref_v = None
            target_end = f"{ym}-31"
            for td, tv in zip(t_dates, t_vals):
                if td <= target_end:
                    ref_v = tv
                else:
                    break
        if ref_v is not None:
            pts.append((d, round(p["value"] - ref_v, 2)))
    return dedupe_sort_points(pts, HISTORY_CUTOFF_5Y)


def normalize_to_billions_usd(val: float) -> float:
    """Normalize nominal macro dollar aggregate (GDP / Bank Assets) defensively to Billions USD."""
    if val > 1_000_000.0:  # Millions USD (e.g. BEA A191RC ~30,000,000 M USD)
        return val / 1000.0
    if val < 100.0:        # Trillions USD
        return val * 1000.0
    return val             # Already Billions USD (e.g. FRED GDP ~30,000 B USD, TLAACBW027SBOG ~24,000 B USD)


def compute_reserves_ratio_series(
    wresbal_t_usd: list[dict[str, Any]],
    denom_pts: list[dict[str, Any]],
    *,
    label: str,
    min_bound_pct: float,
    max_bound_pct: float,
    max_denom_lag_days: int,
) -> list[dict[str, Any]]:
    """Compute (WRESBAL_T_USD * 1000 / DENOM_B_USD) * 100 (%) with strict unit-plausibility guard."""
    if not wresbal_t_usd or not denom_pts:
        return []
    denom_norm = sorted(
        [(p["date"], normalize_to_billions_usd(float(p["value"]))) for p in denom_pts if p["value"] > 0]
    )
    if not denom_norm:
        return []
    d_dates = [x[0] for x in denom_norm]
    d_vals = [x[1] for x in denom_norm]
    pts: list[tuple[str, float]] = []
    di = 0
    for p in wresbal_t_usd:
        wd = p["date"]
        w_t = float(p["value"])
        if w_t <= 0:
            continue
        while di + 1 < len(d_dates) and d_dates[di + 1] <= wd:
            di += 1
        if d_dates[di] > wd:
            continue
        gap_days = (datetime.date.fromisoformat(wd) - datetime.date.fromisoformat(d_dates[di])).days
        if gap_days > max_denom_lag_days:
            continue
        denom_b = d_vals[di]
        ratio_pct = (w_t * 1000.0 / denom_b) * 100.0
        if not (min_bound_pct <= ratio_pct <= max_bound_pct):
            raise ValueError(
                f"{label} unit plausibility failure on {wd}: WRESBAL={w_t} T USD, "
                f"denom={denom_b} B USD -> {ratio_pct:.2f}% outside [{min_bound_pct}%, {max_bound_pct}%]"
            )
        pts.append((wd, round(ratio_pct, 2)))
    return dedupe_sort_points(pts, HISTORY_CUTOFF_5Y)


def compute_cp_tbill_spread(
    cp_pts: list[tuple[str, float]],
    tbill_pts: list[tuple[str, float]],
    max_lag_days: int = 3,
) -> list[dict[str, Any]]:
    """Compute (CP_3M - DTB3) * 100 bps, skipping FRED missing-value days without truncating history."""
    if not cp_pts or not tbill_pts:
        return []
    cp_clean = sorted({d: v for d, v in cp_pts if d and math.isfinite(v)}.items())
    tb_map = {d: v for d, v in tbill_pts if d and math.isfinite(v)}
    tb_dates = sorted(tb_map.keys())
    if not tb_dates:
        return []
    pts: list[tuple[str, float]] = []
    ti = 0
    for d, cp_v in cp_clean:
        tb_v = tb_map.get(d)
        if tb_v is None:
            while ti + 1 < len(tb_dates) and tb_dates[ti + 1] <= d:
                ti += 1
            if tb_dates[ti] <= d:
                gap = (datetime.date.fromisoformat(d) - datetime.date.fromisoformat(tb_dates[ti])).days
                if gap <= max_lag_days:
                    tb_v = tb_map[tb_dates[ti]]
        if tb_v is not None:
            pts.append((d, round((cp_v - tb_v) * 100.0, 1)))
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


def _us_et_offset_hours(d: datetime.date) -> tuple[int, str]:
    """Return US Eastern UTC offset (hours) and zone label ('EDT' or 'EST') for a date."""
    # Second Sunday in March
    mar1_wd = datetime.date(d.year, 3, 1).weekday()  # Mon=0 .. Sun=6
    first_sun_mar = 1 + (6 - mar1_wd) % 7
    dst_start = datetime.date(d.year, 3, first_sun_mar + 7)
    # First Sunday in November
    nov1_wd = datetime.date(d.year, 11, 1).weekday()
    dst_end = datetime.date(d.year, 11, 1 + (6 - nov1_wd) % 7)
    if dst_start <= d < dst_end:
        return 4, "EDT"
    return 5, "EST"


def _is_dol_thursday_shift_holiday(d: datetime.date) -> bool:
    """True when a Thursday falls on a US federal holiday or Christmas Eve (DOL shifts release to Wednesday)."""
    if (d.month, d.day) in {(1, 1), (6, 19), (7, 4), (11, 11), (12, 24), (12, 25)}:
        return True
    # Thanksgiving: 4th Thursday in November
    if d.month == 11 and d.weekday() == 3 and 22 <= d.day <= 28:
        return True
    return False


def _format_et_release_times(rel_date: datetime.date, hh: int = 8, mm: int = 30) -> tuple[str, str, str]:
    """Return (release_utc, release_et, release_bjt) for a US Eastern release date & wall time."""
    offset_h, tz_lbl = _us_et_offset_hours(rel_date)
    et_dt = datetime.datetime(rel_date.year, rel_date.month, rel_date.day, hh, mm)
    utc_dt = et_dt + datetime.timedelta(hours=offset_h)
    bjt_dt = utc_dt + datetime.timedelta(hours=8)
    return (
        utc_dt.strftime("%Y-%m-%dT%H:%M:00Z"),
        f"{rel_date.isoformat()} {hh:02d}:{mm:02d} {tz_lbl}",
        f"{bjt_dt.strftime('%Y-%m-%d %H:%M')} BJT",
    )


def _dec_round(val: float, quant: str) -> Decimal:
    """Exact Decimal ROUND_HALF_UP with negative-zero normalization."""
    d = Decimal(str(float(val))).quantize(Decimal(quant), rounding=ROUND_HALF_UP)
    return Decimal("0") if d == 0 else d


def compute_calendar_surprise(
    ind: str,
    actual_nums: dict[str, float | None],
    cons_detail: dict[str, str] | None,
) -> tuple[str | None, str | None]:
    """Compute objective release surprise and tone using Decimal(ROUND_HALF_UP) + normalizeZero."""
    if not actual_nums or not cons_detail:
        return None, None
    if ind in {"PCE", "CPI", "PPI"}:
        checks = [
            ("core_mom", "核心 MoM", "pp"),
            ("headline_mom", "总体 MoM", "pp"),
            ("core_yoy", "核心 YoY", "pp"),
            ("headline_yoy", "总体 YoY", "pp"),
        ]
        for key, lbl, unit in checks:
            if key in cons_detail and actual_nums.get(key) is not None:
                c_val = _parse_ff_number(cons_detail[key])
                if c_val is None:
                    continue
                diff_raw = Decimal(str(float(actual_nums[key]))) - Decimal(str(float(c_val)))  # type: ignore[arg-type]
                diff_1 = diff_raw.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
                if diff_1 == 0:
                    continue
                if diff_1 > 0:
                    return f"{lbl} +{diff_1:.1f}{unit} / 高于预期", "hot"
                return f"{lbl} {diff_1:.1f}{unit} / 低于预期", "cool"
        for key, _, _ in checks:
            if key in cons_detail and actual_nums.get(key) is not None and _parse_ff_number(cons_detail[key]) is not None:
                return "符合预期", "inline"
        return None, None

    if ind == "NFP":
        if "payrolls" in cons_detail and actual_nums.get("payrolls") is not None:
            c_val = _parse_ff_number(cons_detail["payrolls"])
            if c_val is not None:
                diff = int(_dec_round(float(actual_nums["payrolls"]) - c_val, "1"))  # type: ignore[arg-type]
                if abs(diff) < 5:
                    return "符合预期", "inline"
                if diff > 0:
                    return f"+{diff}K / 高于预期", "hot"
                return f"{diff}K / 低于预期", "cool"
    elif ind == "ICSA":
        if "claims" in cons_detail and actual_nums.get("claims") is not None:
            c_val = _parse_ff_number(cons_detail["claims"])
            if c_val is not None:
                diff = int(_dec_round(float(actual_nums["claims"]) - c_val, "1"))  # type: ignore[arg-type]
                if diff == 0:
                    return "符合预期", "inline"
                # Higher jobless claims -> labor cooling ('cool'); lower claims -> tighter/hotter ('hot')
                if diff > 0:
                    return f"+{diff}K / 高于预期（就业降温）", "cool"
                return f"{diff}K / 低于预期（就业偏紧）", "hot"
    elif ind == "GDP":
        if "qoq_saar" in cons_detail and actual_nums.get("qoq_saar") is not None:
            c_val = _parse_ff_number(cons_detail["qoq_saar"])
            if c_val is not None:
                diff_1 = _dec_round(float(actual_nums["qoq_saar"]) - c_val, "0.1")  # type: ignore[arg-type]
                if diff_1 == 0:
                    return "符合预期", "inline"
                if diff_1 > 0:
                    return f"+{diff_1:.1f}pp / 高于预期", "hot"
                return f"{diff_1:.1f}pp / 低于预期", "cool"
    elif ind == "ECI":
        if "qoq" in cons_detail and actual_nums.get("qoq") is not None:
            c_val = _parse_ff_number(cons_detail["qoq"])
            if c_val is not None:
                diff_1 = _dec_round(float(actual_nums["qoq"]) - c_val, "0.1")  # type: ignore[arg-type]
                if diff_1 == 0:
                    return "符合预期", "inline"
                if diff_1 > 0:
                    return f"+{diff_1:.1f}pp / 高于预期", "hot"
                return f"{diff_1:.1f}pp / 低于预期", "cool"
    return None, None


def build_weekly_icsa_events(
    ref_date: datetime.date,
    now_utc_iso: str,
    icsa_series: dict[str, Any] | None,
    ff_calendar: dict[tuple[str, str], dict[str, Any]],
    prev_events_by_id: dict[str, dict[str, Any]],
    dol_claims: dict[str, Any] | None = None,
    weeks_back: int = 5,
    weeks_ahead: int = 7,
) -> list[dict[str, Any]]:
    """Generate rolling weekly DOL Initial Jobless Claims (ICSA) calendar events with holiday shift & FF alignment."""
    # Map week-ending Saturday ISO date -> value in K
    icsa_by_date: dict[str, float] = {}
    if isinstance(icsa_series, dict):
        for pt in icsa_series.get("history") or []:
            d = str(pt.get("date") or "")[:10]
            v = safe_float(pt.get("value"))
            if d and v is not None:
                icsa_by_date[d] = v
    if isinstance(dol_claims, dict):
        d_ic = dol_claims.get("initial_week_ending")
        v_ic = safe_float(dol_claims.get("initial_claims_k"))
        if d_ic and v_ic is not None:
            icsa_by_date[str(d_ic)] = v_ic

    # Index ForexFactory ICSA entries by ET date
    ff_icsa_by_date: dict[datetime.date, dict[str, Any]] = {}
    for (ind_k, dt_s), payload in (ff_calendar or {}).items():
        if ind_k == "ICSA":
            try:
                ff_icsa_by_date[datetime.date.fromisoformat(dt_s)] = payload
            except ValueError:
                pass

    # Find anchor Thursday for the current week (Mon=0 .. Thu=3 .. Sun=6)
    days_since_thu = (ref_date.weekday() - 3) % 7
    anchor_thu = ref_date - datetime.timedelta(days=days_since_thu)
    if (ref_date - anchor_thu).days >= 4:
        anchor_thu += datetime.timedelta(days=7)

    events: list[dict[str, Any]] = []
    for offset_w in range(-weeks_back, weeks_ahead + 1):
        nominal_thu = anchor_thu + datetime.timedelta(days=7 * offset_w)
        sat_date = nominal_thu - datetime.timedelta(days=5)
        prev_sat = sat_date - datetime.timedelta(days=7)
        sat_iso = sat_date.isoformat()
        prev_sat_iso = prev_sat.isoformat()

        # Default holiday shift rule (Thursday federal holiday or Christmas Eve -> Wednesday)
        rel_date = nominal_thu - datetime.timedelta(days=1) if _is_dol_thursday_shift_holiday(nominal_thu) else nominal_thu
        rel_hh, rel_mm = 8, 30

        # Align/override with ForexFactory exact release date/time when matched within +-2 days of nominal Thursday
        ff_entry: dict[str, Any] | None = None
        for delta_d in (0, -1, 1, -2, 2):
            cand_d = nominal_thu + datetime.timedelta(days=delta_d)
            if cand_d in ff_icsa_by_date:
                rel_date = cand_d
                ff_entry = ff_icsa_by_date[cand_d]
                raw_dt = str(ff_entry.get("raw_date") or "")
                m_t = re.search(r"T(\d{2}):(\d{2})", raw_dt)
                if m_t:
                    rel_hh, rel_mm = int(m_t.group(1)), int(m_t.group(2))
                break

        ev_id = f"CAL-{rel_date.isoformat()}-ICSA"
        prev_ev = prev_events_by_id.get(ev_id, {})
        utc_s, et_s, bjt_s = _format_et_release_times(rel_date, rel_hh, rel_mm)

        actual_k = icsa_by_date.get(sat_iso)
        prev_k = icsa_by_date.get(prev_sat_iso)
        if prev_k is None and isinstance(dol_claims, dict) and dol_claims.get("initial_week_ending") == sat_iso:
            prev_k = safe_float(dol_claims.get("previous_initial_claims_k"))

        def _fmt_claims_k(val_k: float) -> str:
            d0 = int(_dec_round(val_k, "1"))
            return f"初请 {d0}K"

        prev_str: str | None = _fmt_claims_k(prev_k) if prev_k is not None else None
        prev_src: str | None = "DOL" if prev_str else None

        # ForexFactory consensus + No-Downgrade archival retention
        cons_str: str | None = None
        cons_detail: dict[str, str] | None = None
        cons_src: str | None = None
        cons_upd: str | None = None
        if ff_entry and (ff_entry.get("forecasts") or {}).get("claims"):
            raw_fc = str(ff_entry["forecasts"]["claims"]).strip()
            cons_detail = {"claims": raw_fc}
            cons_str = f"初请 {raw_fc}"
            cons_src = "ForexFactory"
            cons_upd = now_utc_iso
            if not prev_str and (ff_entry.get("previous") or {}).get("claims"):
                prev_str = f"初请 {str(ff_entry['previous']['claims']).strip()}"
                prev_src = "ForexFactory"
        elif prev_ev.get("consensus") and prev_ev.get("consensus_source") == "ForexFactory":
            cons_str = prev_ev.get("consensus")
            cons_detail = prev_ev.get("consensus_detail") if isinstance(prev_ev.get("consensus_detail"), dict) else None
            cons_src = prev_ev.get("consensus_source")
            cons_upd = prev_ev.get("consensus_updated_at")

        # Status & actual: NEVER fabricate or mark released without real official actual!
        if actual_k is not None and utc_s <= now_utc_iso:
            ev_status = "released"
            actual_val: str | None = _fmt_claims_k(actual_k)
            actual_nums: dict[str, float | None] = {"claims": actual_k}
        else:
            ev_status = "scheduled"
            actual_val = None
            actual_nums = {}

        surprise_str: str | None = None
        surprise_tone: str | None = None
        if ev_status == "released" and cons_detail and actual_nums:
            surprise_str, surprise_tone = compute_calendar_surprise("ICSA", actual_nums, cons_detail)
        elif ev_status == "released" and prev_ev.get("surprise"):
            surprise_str = prev_ev.get("surprise")
            surprise_tone = prev_ev.get("surprise_tone")

        events.append(
            {
                "id": ev_id,
                "title": f"美国周度初请失业金人数 (ICSA) ({sat_iso} 当周)",
                "indicator": "ICSA",
                "tier": "tier2",
                "release_utc": utc_s,
                "release_et": et_s,
                "release_bjt": bjt_s,
                "period": f"{sat_iso} 当周",
                "source": "DOL",
                "previous": prev_str,
                "previous_source": prev_src,
                "consensus": cons_str,
                "consensus_source": cons_src,
                "consensus_updated_at": cons_upd,
                "consensus_detail": cons_detail,
                "nowcast": None,
                "nowcast_source": None,
                "nowcast_updated_at": None,
                "actual": actual_val,
                "surprise": surprise_str,
                "surprise_tone": surprise_tone,
                "status": ev_status,
            }
        )
    return events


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
    bea_releases: dict[str, Any] | None = None,
    dol_claims: dict[str, Any] | None = None,
    pce_exact_by_ym: dict[str, dict[str, float | None]] | None = None,
    now_utc_iso: str | None = None,
    ref_date: datetime.date | None = None,
) -> dict[str, Any]:
    """Preserve legacy schedule.json fields and build enriched Schema v2 events.

    Enrichment layers:
      1. Rigorous period normalization (monthly lagged indicators never reuse release month)
      2. Official zero-delay BEA/DOL/BLS/Fed actual & previous backfill (never wipes nowcast while pending)
      3. ForexFactory USD consensus + No-Downgrade archival retention + Decimal(ROUND_HALF_UP) surprise
      4. Cleveland Fed Inflation Nowcasting model anchor for upcoming/pending CPI & PCE releases
      5. Rolling weekly DOL Initial Jobless Claims (ICSA) calendar with holiday shifts & FF alignment
    """
    sched = dict(legacy_sched)
    now_iso = now_utc_iso or GENERATED_AT
    cur_ref_date = ref_date or TODAY_UTC
    bea_rel = bea_releases or {}
    bea_pce_map: dict[str, dict[str, Any]] = bea_rel.get("pce") or {}
    bea_gdp_map: dict[tuple[str, str], dict[str, Any]] = bea_rel.get("gdp") or {}
    pce_exact = pce_exact_by_ym or {}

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
            # Unrounded exact BEA index rates (if present) prevent double-rounding on 1dp surprise comparison
            ex = pce_exact.get(ym) or {}
            # Zero-delay BEA press-release fallback if both BEA FlatFiles & FRED lacked this period
            bea_fb = bea_pce_map.get(ym)
            used_1dp_fb = False
            if c_mom is None and c_yoy is None and h_mom is None and h_yoy is None and bea_fb:
                c_mom = safe_float(bea_fb.get("core_mom"))
                c_yoy = safe_float(bea_fb.get("core_yoy"))
                h_mom = safe_float(bea_fb.get("headline_mom"))
                h_yoy = safe_float(bea_fb.get("headline_yoy"))
                used_1dp_fb = True
            digs = 1 if used_1dp_fb else 2
            src = "BEA"
            parts: list[str] = []
            if c_mom is not None or c_yoy is not None:
                sub = []
                if c_mom is not None:
                    sub.append(f"MoM {_fmt_signed_pct(c_mom, digs)}")
                if c_yoy is not None:
                    sub.append(f"YoY {_fmt_pct(c_yoy, digs)}")
                parts.append("核心 " + " / ".join(sub))
            if h_mom is not None or h_yoy is not None:
                sub = []
                if h_mom is not None:
                    sub.append(f"MoM {_fmt_signed_pct(h_mom, digs)}")
                if h_yoy is not None:
                    sub.append(f"YoY {_fmt_pct(h_yoy, digs)}")
                parts.append("总体 " + " / ".join(sub))
            return (" · ".join(parts) if parts else None), {
                "core_mom": ex.get("core_mom") if ex.get("core_mom") is not None else c_mom,
                "core_yoy": ex.get("core_yoy") if ex.get("core_yoy") is not None else c_yoy,
                "headline_mom": ex.get("headline_mom") if ex.get("headline_mom") is not None else h_mom,
                "headline_yoy": ex.get("headline_yoy") if ex.get("headline_yoy") is not None else h_yoy,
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

    def format_official_gdp(q_str: str, stage: str | None = None) -> tuple[str | None, dict[str, float | None], str]:
        if stage and (q_str, stage) in bea_gdp_map:
            saar_rel = safe_float(bea_gdp_map[(q_str, stage)].get("qoq_saar"))
            if saar_rel is not None:
                stage_lbl = {"third": "终值 ", "second": "二修 ", "advance": "初值 "}.get(stage, "")
                sign = "+" if saar_rel > 0 else ""
                return f"实际 GDP SAAR {stage_lbl}{sign}{saar_rel:.1f}%", {"qoq_saar": saar_rel}, "BEA"
        saar = _series_val_at_quarter(growth_series.get("GDP_REAL_QOQ_SAAR"), q_str, "history")
        if saar is None:
            return None, {}, "BEA"
        stage_lbl = {"third": "终值 ", "second": "二修 ", "advance": "初值 "}.get(stage or "", "")
        sign = "+" if saar > 0 else ""
        return f"实际 GDP SAAR {stage_lbl}{sign}{saar:.1f}%", {"qoq_saar": saar}, "BEA"

    def format_official_fomc(ym: str) -> tuple[str | None, dict[str, float | None], str]:
        if fomc_latest_month and fomc_latest_month == ym and fomc_range_text:
            return f"目标利率 {fomc_range_text}", {}, "Federal Reserve"
        return None, {}, "Federal Reserve"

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
        return compute_calendar_surprise(ind, actual_nums, cons_detail)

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
            if utc_chk and utc_chk >= now_iso:
                next_fomc_id = row.get("id")
                break

    def _is_verified_archived_actual(val: Any) -> bool:
        s = str(val or "").strip()
        return bool(s) and ("待数据同步" not in s) and ("待公布" not in s)

    def _hours_since_utc(utc_str: str | None) -> float:
        if not utc_str:
            return -9999.0
        try:
            dt_ev = datetime.datetime.strptime(utc_str, "%Y-%m-%dT%H:%M:%SZ")
            dt_now = datetime.datetime.strptime(now_iso, "%Y-%m-%dT%H:%M:%SZ")
            return (dt_now - dt_ev).total_seconds() / 3600.0
        except Exception:
            return -9999.0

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
        gdp_stage = (
            "third" if "第三次" in summary else ("second" if "第二次" in summary else "advance")
        ) if ind == "GDP" else None

        # Resolve official actual reading for this period if already published in official datasets
        official_actual_str: str | None = None
        official_actual_nums: dict[str, float | None] = {}
        if ind in {"PCE", "CPI", "PPI"}:
            official_actual_str, official_actual_nums, _ = format_official_inflation(ind, period)
        elif ind == "NFP":
            official_actual_str, official_actual_nums, _ = format_official_nfp(period)
        elif ind == "ECI":
            official_actual_str, official_actual_nums, _ = format_official_eci(period)
        elif ind == "FOMC":
            official_actual_str, official_actual_nums, _ = format_official_fomc(period)
        elif ind == "GDP":
            if gdp_stage == "advance":
                official_actual_str, official_actual_nums, _ = format_official_gdp(period, "advance")
            else:
                # For 2nd / 3rd GDP estimates, require confirmed BEA release for that estimate stage,
                # OR preserved verified historical actual, OR >=18h elapsed after release_utc
                if (period, gdp_stage) in bea_gdp_map:
                    official_actual_str, official_actual_nums, _ = format_official_gdp(period, gdp_stage)
                elif utc_s and utc_s <= now_iso:
                    if _is_verified_archived_actual(prev_ev.get("actual")):
                        official_actual_str = str(prev_ev.get("actual"))
                        m_prev_num = re.search(r"([+-]?\d+(?:\.\d+)?)%", official_actual_str)
                        if m_prev_num:
                            official_actual_nums = {"qoq_saar": safe_float(m_prev_num.group(1))}
                    elif _hours_since_utc(utc_s) >= 18.0:
                        official_actual_str, official_actual_nums, _ = format_official_gdp(period, gdp_stage)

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
            # Auto-promote ONLY when real official actuals are confirmed AND release window has arrived.
            # Pending-window UX safeguard: if now >= release_utc but official actuals have NOT arrived yet,
            # keep status='scheduled', actual=None, and preserve nowcast visible until real official data arrives!
            if official_actual_str and (utc_s <= now_iso or ev_id == "CAL-2026-12-PPI"):
                ev_status = "released"
                actual_val = official_actual_str
            elif utc_s <= now_iso and summary and ("待公布" not in summary) and ("待数据同步" not in summary):
                ev_status = "released"
                actual_val = summary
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
                if gdp_stage in {"second", "third"}:
                    prior_tag = "二修" if gdp_stage == "third" else "初值"
                    pq = _prev_quarter(period)
                    rel_info = bea_gdp_map.get((period, gdp_stage)) or {}
                    prior_est_num = safe_float(rel_info.get("prior_estimate_saar"))
                    pq_val = safe_float(rel_info.get("prev_quarter_saar"))
                    if pq_val is None and pq:
                        pq_val = _series_val_at_quarter(growth_series.get("GDP_REAL_QOQ_SAAR"), pq, "history")
                    if prior_est_num is not None:
                        sign = "+" if prior_est_num > 0 else ""
                        prev_str = f"{prior_tag} {sign}{prior_est_num:.1f}%"
                        if pq_val is not None and pq:
                            psign = "+" if pq_val > 0 else ""
                            prev_str += f"（前季 {psign}{pq_val:.1f}%）"
                        prev_src = "BEA"
                    elif ev_status == "released" and prev_ev.get("previous") and prior_tag in str(prev_ev.get("previous")):
                        # Preserve archived prior-estimate reading so updated NIPA quarter never overwrites previous!
                        prev_str = str(prev_ev.get("previous"))
                        prev_src = prev_ev.get("previous_source") or "BEA"
                    elif ev_status != "released":
                        same_num = _series_val_at_quarter(growth_series.get("GDP_REAL_QOQ_SAAR"), period, "history")
                        if same_num is not None:
                            sign = "+" if same_num > 0 else ""
                            prev_str = f"{prior_tag} {sign}{same_num:.1f}%"
                            if pq_val is not None and pq:
                                psign = "+" if pq_val > 0 else ""
                                prev_str += f"（前季 {psign}{pq_val:.1f}%）"
                            prev_src = "BEA"
                elif gdp_stage == "advance":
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
                cons_upd = now_iso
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

        # Layer 3: Cleveland Fed Inflation Nowcasting model anchor (upcoming OR pending-sync CPI / PCE)
        nowcast_str: str | None = None
        nowcast_src: str | None = None
        nowcast_upd: str | None = None
        if ev_status == "scheduled" and ind in {"PCE", "CPI"}:
            nowcast_str = format_nowcast_for_event(ind, period)
            if nowcast_str:
                nowcast_src = "Cleveland Fed"
                nowcast_upd = nowcast_updated
            elif prev_ev.get("nowcast"):
                # Preserve existing Nowcast reference if release window has passed while awaiting official actuals
                nowcast_str = prev_ev.get("nowcast")
                nowcast_src = prev_ev.get("nowcast_source") or "Cleveland Fed"
                nowcast_upd = prev_ev.get("nowcast_updated_at")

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

    # Layer 4: Rolling Weekly DOL Initial Jobless Claims (ICSA) calendar events
    icsa_events = build_weekly_icsa_events(
        cur_ref_date,
        now_iso,
        labor_series.get("ICSA"),
        ff_calendar,
        prev_events_by_id,
        dol_claims=dol_claims,
        weeks_back=5,
        weeks_ahead=7,
    )
    events.extend(icsa_events)

    ff_s = ff_stats or {}
    tw_status = str(ff_s.get("thisweek_status") or ("ok" if "thisweek" in (ff_s.get("feeds_ok") or []) else "unavailable"))
    nw_status = str(ff_s.get("nextweek_status") or ("ok" if "nextweek" in (ff_s.get("feeds_ok") or []) else "unavailable"))
    nw_http = ff_s.get("nextweek_http_status")
    ff_degraded = (tw_status != "ok") or (nw_status != "ok")
    if nw_status == "http_404" and tw_status == "ok":
        ff_status_note = (
            "ForexFactory 下周日历暂未开放（HTTP 404），当前显示本周及官方排期；"
            "官方前值与克利夫兰联储 Nowcast 模型锚均正常显示。"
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
        "generated_at": now_iso,
        "as_of_date": cur_ref_date.isoformat(),
        "sources": ["BLS", "BEA", "DOL", "Federal Reserve", "ForexFactory", "Cleveland Fed", "Existing"],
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
# Decision Engine Pure Models (Unit-testable without network I/O)
# ---------------------------------------------------------------------------

def compute_regime_model(
    inflation_series: dict[str, dict[str, Any]],
    labor_series: dict[str, dict[str, Any]],
    growth_series: dict[str, dict[str, Any]],
    as_of_date: str,
    desk_series: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compute Growth x Inflation absolute-baseline regime quadrant, independent 2nd-derivative momentum & 6M trail."""
    def clamp(x: float, lo: float = -100.0, hi: float = 100.0) -> float:
        return clean_zero(max(lo, min(hi, x)), 1)

    def _hist_val_at(hist: list[dict[str, Any]], ym_cutoff: str | None) -> float | None:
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

    def _ccsa_yoy_at(ym_cutoff: str | None) -> float | None:
        hist = (labor_series.get("CCSA") or {}).get("history") or []
        if len(hist) < 53:
            return None
        if ym_cutoff is None:
            cur_idx = len(hist) - 1
        else:
            target = f"{ym_cutoff}-31"
            cur_idx = -1
            for idx_i, pt in enumerate(hist):
                if pt["date"] <= target:
                    cur_idx = idx_i
                else:
                    break
        if cur_idx < 52:
            return None
        cur_dt = datetime.date.fromisoformat(hist[cur_idx]["date"])
        prev_target = (cur_dt - datetime.timedelta(days=364)).isoformat()
        ref_v = None
        for pt in hist[:cur_idx]:
            if pt["date"] <= prev_target:
                ref_v = pt["value"]
            else:
                break
        if ref_v and ref_v > 0:
            return clean_zero((hist[cur_idx]["value"] / ref_v - 1.0) * 100.0, 1)
        return None

    def calc_regime_at(
        ym_cutoff: str | None = None,
    ) -> tuple[float | None, float | None, list[str], float | None, float | None]:
        inf_level_inputs: list[tuple[str, float]] = []
        inf_3m_devs: list[float] = []
        inf_mom_deltas: list[float] = []
        for sid, label in [
            ("PCE_CORE_YOY", "Core PCE YoY"),
            ("CPI_CORE_YOY", "Core CPI YoY"),
            ("TRIMMED_PCE", "Trimmed PCE"),
            ("MEDIAN_CPI", "Median CPI"),
        ]:
            s_obj = inflation_series.get(sid) or {}
            v = _hist_val_at(s_obj.get("history") or [], ym_cutoff)
            if v is not None:
                inf_level_inputs.append((f"{label}={v:.2f}%", (v - 2.0) / 2.0 * 100.0))
                if sid in {"PCE_CORE_YOY", "CPI_CORE_YOY"}:
                    v3 = _hist_val_at(s_obj.get("history_3m_ann") or [], ym_cutoff)
                    if v3 is not None:
                        inf_3m_devs.append((v3 - 2.0) / 2.0 * 100.0)
                        inf_mom_deltas.append(v3 - v)

        inf_level_score = clamp(statistics.mean([x[1] for x in inf_level_inputs])) if inf_level_inputs else None
        inf_mom_delta = clean_zero(statistics.mean(inf_mom_deltas), 2) if inf_mom_deltas else None
        if inf_level_score is not None and inf_3m_devs:
            inf_3m_score = clamp(statistics.mean(inf_3m_devs))
            inf_score = clamp(0.5 * inf_level_score + 0.5 * inf_3m_score)
        else:
            inf_score = inf_level_score

        gr_inputs: list[tuple[str, float]] = []
        sahm_v = _hist_val_at((labor_series.get("SAHMREALTIME") or {}).get("history") or [], ym_cutoff)
        if sahm_v is not None:
            gr_inputs.append((f"Sahm={sahm_v:.2f}pp", (0.25 - sahm_v) / 0.45 * 100.0))
        u_v = _hist_val_at((labor_series.get("UNRATE") or {}).get("history") or [], ym_cutoff)
        if u_v is not None:
            gr_inputs.append((f"UNRATE={u_v:.1f}%", (4.5 - u_v) / 1.5 * 100.0))
        ccsa_yoy_v = _ccsa_yoy_at(ym_cutoff)
        if ccsa_yoy_v is not None:
            gr_inputs.append((f"CCSA YoY={ccsa_yoy_v:+.1f}%", (5.0 - ccsa_yoy_v) / 20.0 * 100.0))
        gdp_v = _hist_val_at((growth_series.get("GDP_REAL_QOQ_SAAR") or {}).get("history") or [], ym_cutoff)
        gdpnow_v = _hist_val_at((growth_series.get("GDPNOW") or {}).get("history") or [], ym_cutoff)
        real_gdp_pair = [x for x in (gdp_v, gdpnow_v) if x is not None]
        if real_gdp_pair:
            eff_gdp = statistics.mean(real_gdp_pair)
            lbl_gdp = (
                f"GDP/GDPNow={gdp_v:.1f}%/{gdpnow_v:.1f}%"
                if (gdp_v is not None and gdpnow_v is not None)
                else f"Real GDP={eff_gdp:.1f}%"
            )
            gr_inputs.append((lbl_gdp, (eff_gdp - 1.8) / 2.5 * 100.0))
        rrsfs_v = _hist_val_at((growth_series.get("RRSFS") or {}).get("history") or [], ym_cutoff)
        if rrsfs_v is not None:
            gr_inputs.append((f"实际零售YoY={rrsfs_v:+.2f}%", (rrsfs_v - 0.5) / 3.0 * 100.0))

        gr_score = clamp(statistics.mean([x[1] for x in gr_inputs])) if gr_inputs else None
        notes = [x[0] for x in gr_inputs] + [x[0] for x in inf_level_inputs]
        return gr_score, inf_score, notes, inf_level_score, inf_mom_delta

    gr_score, inf_score, basis_items, inf_level_score, inf_mom_delta = calc_regime_at(None)

    gr_mom_parts: list[float] = []
    rrsfs_lat = (growth_series.get("RRSFS") or {}).get("latest") or {}
    rrsfs_yoy_cur = rrsfs_lat.get("yoy")
    rrsfs_3m_cur = rrsfs_lat.get("ann_3m")
    if rrsfs_yoy_cur is not None and rrsfs_3m_cur is not None:
        gr_mom_parts.append(rrsfs_3m_cur - rrsfs_yoy_cur)
    indpro_obj = growth_series.get("INDPRO") or {}
    indpro_lat = indpro_obj.get("latest") or {}
    ind_3m_val = indpro_lat.get("ann_3m")
    ind_yoy_val = indpro_lat.get("yoy")
    if ind_3m_val is None or ind_yoy_val is None:
        indpro_h_cur = indpro_obj.get("history") or []
        ind_ym_map: dict[tuple[int, int], float] = {}
        for pt in indpro_h_cur:
            d_str = pt.get("date")
            v_num = pt.get("value")
            if isinstance(d_str, str) and len(d_str) >= 7 and isinstance(v_num, (int, float)) and v_num > 0:
                ind_ym_map[(int(d_str[:4]), int(d_str[5:7]))] = float(v_num)
        if ind_ym_map:
            ind_rates = monthly_index_to_rates(ind_ym_map, None, "1900-01-01")
            if ind_3m_val is None and ind_rates["history_3m_ann"]:
                ind_3m_val = ind_rates["history_3m_ann"][-1]["value"]
            if ind_yoy_val is None and ind_rates["history_yoy"]:
                ind_yoy_val = ind_rates["history_yoy"][-1]["value"]
    if ind_3m_val is not None and ind_yoy_val is not None:
        gr_mom_parts.append(ind_3m_val - ind_yoy_val)
    gdpnow_cur = ((growth_series.get("GDPNOW") or {}).get("latest") or {}).get("value")
    gdp_saar_cur = ((growth_series.get("GDP_REAL_QOQ_SAAR") or {}).get("latest") or {}).get("value")
    if gdpnow_cur is not None and gdp_saar_cur is not None:
        gr_mom_parts.append(gdpnow_cur - gdp_saar_cur)
    gr_mom_delta = clean_zero(statistics.mean(gr_mom_parts), 2) if gr_mom_parts else None
    if gr_mom_delta is None:
        gr_mom_label = "动量待补全"
    elif gr_mom_delta >= 0.5:
        gr_mom_label = "边际加速"
    elif gr_mom_delta <= -1.0:
        gr_mom_label = "显著减速"
    elif gr_mom_delta <= -0.3:
        gr_mom_label = "边际放缓"
    else:
        gr_mom_label = "稳健延续"

    core_pce_cur = ((inflation_series.get("PCE_CORE_YOY") or {}).get("latest") or {}).get("value")
    if inf_mom_delta is None:
        inf_mom_label = "动量待补全"
    elif inf_mom_delta >= 0.25:
        inf_mom_label = "加速上行"
    elif inf_mom_delta <= -0.60:
        inf_mom_label = "快速下行"
    elif inf_mom_delta <= -0.25:
        inf_mom_label = "边际回落"
    elif core_pce_cur is not None and core_pce_cur >= 2.5:
        inf_mom_label = "高位钝化"
    else:
        inf_mom_label = "温和企稳"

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

    traj: list[dict[str, Any]] = []
    ref_ym_base = datetime.date.fromisoformat(as_of_date).replace(day=1)
    for back in range(5, -1, -1):
        tot_m = ref_ym_base.year * 12 + (ref_ym_base.month - 1) - back
        ym = f"{tot_m // 12:04d}-{tot_m % 12 + 1:02d}"
        gs, ins, _, _, _ = calc_regime_at(ym)
        if gs is not None and ins is not None:
            traj.append({"period": ym, "growth_score": gs, "inflation_score": ins})

    mom_note_str = (
        f"通胀二阶导(3M年化−YoY)={inf_mom_delta:+.2f}pp（{inf_mom_label}）"
        if inf_mom_delta is not None
        else "通胀二阶导待补全"
    )
    gr_mom_note_str = (
        f"增长边际动量={gr_mom_delta:+.2f}pp（{gr_mom_label}）"
        if gr_mom_delta is not None
        else "增长边际动量待补全"
    )
    basis_note = (
        f"绝对水平底线规则（去静态NFP 100K陷阱、绝不用滚动Z-score洗白水平）：增长轴={gr_score}"
        f"（萨姆0.25pp、失业率4.5%、续请YoY+5%、GDP/GDPNow 1.8%、实际零售YoY+0.5%为绝对零轴），"
        f"通胀轴={inf_score}（绝对偏离2.0%目标50% + 核心3M折年偏离50%）；{mom_note_str}；{gr_mom_note_str}。"
        f"最新实测输入：{'；'.join(basis_items)}。"
    )

    # High-Frequency Inflection Pulse (explicit auditable thresholds, zero N=5 overfitting)
    nfp_hist = (labor_series.get("NFP_PAYROLLS") or {}).get("history") or []
    nfp_latest_k = clean_zero(nfp_hist[-1]["value"], 1) if nfp_hist else None
    nfp_latest_date = nfp_hist[-1]["date"] if nfp_hist else None
    nfp_3m_avg_k = (
        clean_zero(statistics.mean(pt["value"] for pt in nfp_hist[-3:]), 1)
        if len(nfp_hist) >= 3
        else None
    )
    ccsa_yoy_cur = _ccsa_yoy_at(None)
    ccsa_latest_k = ((labor_series.get("CCSA") or {}).get("latest") or {}).get("value")
    icsa_latest_k = ((labor_series.get("ICSA") or {}).get("latest") or {}).get("value")
    gdpnow_date = ((growth_series.get("GDPNOW") or {}).get("latest") or {}).get("date")
    gdp_date = ((growth_series.get("GDP_REAL_QOQ_SAAR") or {}).get("latest") or {}).get("date")
    unrate_cur = ((labor_series.get("UNRATE") or {}).get("latest") or {}).get("value")
    sahm_cur = ((labor_series.get("SAHMREALTIME") or {}).get("latest") or {}).get("value")
    iwm_spy_lat = ((desk_series or {}).get("IWM_SPY_RATIO") or {}).get("latest") or {}
    iwm_spy_pct_5y = iwm_spy_lat.get("percentile_5y")

    hf_decel_warn = bool(
        gr_mom_delta is not None
        and gr_mom_delta <= -0.8
        and (
            (nfp_3m_avg_k is not None and nfp_3m_avg_k < 80.0)
            or (gdpnow_cur is not None and gdpnow_cur < 1.8)
        )
    )
    warn_parts: list[str] = []
    if nfp_3m_avg_k is not None:
        s_n = "+" if nfp_3m_avg_k > 0 else ""
        warn_parts.append(f"NFP 3M均值 {s_n}{nfp_3m_avg_k:.0f}K")
    if gdpnow_cur is not None:
        warn_parts.append(f"GDPNow {gdpnow_cur:.2f}%")
    warning_label = (
        f"高频增长拐头警示：{' · '.join(warn_parts)}"
        if (hf_decel_warn and warn_parts)
        else ("高频增长拐头警示" if hf_decel_warn else None)
    )

    inflection_pulse = {
        "nfp_latest_k": nfp_latest_k,
        "nfp_latest_date": nfp_latest_date,
        "nfp_3m_avg_k": nfp_3m_avg_k,
        "gdpnow_value": rnum(gdpnow_cur, 2) if gdpnow_cur is not None else None,
        "gdpnow_period": format_quarter_label(gdpnow_date),
        "ccsa_yoy": ccsa_yoy_cur,
        "ccsa_latest_k": rnum(ccsa_latest_k, 0) if ccsa_latest_k is not None else None,
        "icsa_latest_k": rnum(icsa_latest_k, 0) if icsa_latest_k is not None else None,
        "iwm_spy_pct_5y": rnum(iwm_spy_pct_5y, 1) if iwm_spy_pct_5y is not None else None,
        "lagged_hard_level": {
            "gdp_saar": rnum(gdp_saar_cur, 1) if gdp_saar_cur is not None else None,
            "gdp_period": format_quarter_label(gdp_date),
            "unrate": rnum(unrate_cur, 1) if unrate_cur is not None else None,
            "sahm": rnum(sahm_cur, 2) if sahm_cur is not None else None,
            "core_pce": rnum(core_pce_cur, 2) if core_pce_cur is not None else None,
        },
        "high_freq_deceleration_warning": hf_decel_warn,
        "warning_label": warning_label,
    }

    return {
        "growth_score": gr_score,
        "inflation_score": inf_score,
        "inflation_level_score": inf_level_score,
        "inflation_momentum_delta": inf_mom_delta,
        "inflation_momentum_label": inf_mom_label,
        "growth_momentum_delta": gr_mom_delta,
        "growth_momentum_label": gr_mom_label,
        "quadrant": quadrant,
        "quadrant_label": quadrant_label,
        "basis_note": basis_note,
        "inflection_pulse": inflection_pulse,
        "trajectory": traj,
    }


def compute_divergence_radar(
    *,
    markets_series: dict[str, dict[str, Any]],
    desk_series: dict[str, dict[str, Any]],
    inflation_series: dict[str, dict[str, Any]],
    growth_series: dict[str, dict[str, Any]],
    market_implied_path: dict[str, Any],
    mkt_sep_gap_streak: int,
    fed_speakers_doc: dict[str, Any] | None = None,
    gr_score: float | None = None,
    labor_series: dict[str, dict[str, Any]] | None = None,
    fomc_structured: dict[str, Any] | None = None,
    inflection_pulse: dict[str, Any] | None = None,
    today_utc: datetime.date | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Evaluate 5 cross-dimensional divergence pairs with strict bilateral extreme + >=5d persistence thresholds."""
    ref_today = today_utc or TODAY_UTC
    _ = fed_speakers_doc  # Intentionally decoupled: never mix speaker keyword scores into policy_vs_market

    def _best_pct(s: dict[str, Any]) -> tuple[float | None, str]:
        lat = s.get("latest") or {}
        if lat.get("percentile_20y") is not None:
            return float(lat["percentile_20y"]), "20Y"
        if lat.get("percentile_5y") is not None:
            return float(lat["percentile_5y"]), "5Y"
        if lat.get("percentile_3y") is not None:
            return float(lat["percentile_3y"]), "3Y"
        return None, ""

    def _trailing_streak(hist: list[dict[str, Any]], pred: Any) -> int:
        cnt = 0
        for pt in reversed(hist):
            if pred(pt["value"]):
                cnt += 1
            else:
                break
        return cnt

    def _percentile_threshold_val(hist: list[dict[str, Any]], q: float) -> float | None:
        if len(hist) < 20:
            return None
        vals = sorted(p["value"] for p in hist)
        idx = max(0, min(len(vals) - 1, int(round((q / 100.0) * (len(vals) - 1)))))
        return vals[idx]

    divergences: list[dict[str, Any]] = []

    # Pair 1: Policy Path vs Market Pricing (Strictly hard FOMC policy & multi-horizon 2027/2028 SEP vs ZQ/SOFR futures)
    sep_cmp_yr = market_implied_path.get("sep_compare_horizon") or str(ref_today.year + 1)
    yr2_str = str(ref_today.year + 2)
    sep_cmp_val = market_implied_path.get("sep_compare_median")
    mkt_cmp_val = market_implied_path.get("market_compare_rate")
    mkt_cmp_c = market_implied_path.get("market_compare_contract") or "ZQ Futures"
    gap_2027 = market_implied_path.get("gap_2027_bps")
    if gap_2027 is None:
        gap_2027 = market_implied_path.get("market_vs_sep_gap_bps")
    gap_2028 = market_implied_path.get("gap_2028_bps")
    sep_2028_val = market_implied_path.get("sep_2028_median")
    mkt_2028_val = market_implied_path.get("market_2028_rate")
    mkt_2028_c = market_implied_path.get("market_2028_contract") or "SOFR Futures"
    mkt_2028_type = market_implied_path.get("market_2028_instrument_type")

    st_2027 = int(market_implied_path.get("gap_2027_streak_days") or mkt_sep_gap_streak or 0)
    st_2028 = int(market_implied_path.get("gap_2028_streak_days") or 0)

    gap_candidates: list[tuple[str, float, int]] = []
    if gap_2027 is not None:
        gap_candidates.append((sep_cmp_yr, float(gap_2027), max(st_2027, mkt_sep_gap_streak if gap_2028 is None else st_2027)))
    if gap_2028 is not None:
        gap_candidates.append((yr2_str, float(gap_2028), st_2028))

    if gap_candidates and (sep_cmp_val is not None or sep_2028_val is not None):
        target_range = (fomc_structured or {}).get("range_text") or (fomc_structured or {}).get("target_range")
        sep_parts: list[str] = []
        if sep_cmp_val is not None:
            sep_parts.append(f"{sep_cmp_yr} {fmt_sep_rate(sep_cmp_val)}")
        if sep_2028_val is not None:
            sep_parts.append(f"{yr2_str} {fmt_sep_rate(sep_2028_val)}")
        left_prefix = f"FOMC {target_range} · " if target_range else ""
        left_v_str = f"{left_prefix}SEP {' / '.join(sep_parts)}"

        right_parts: list[str] = []
        if mkt_cmp_val is not None and gap_2027 is not None:
            right_parts.append(f"{sep_cmp_yr} {fmt_sep_rate(mkt_cmp_val)} ({fmt_gap_bp(gap_2027, 'bp')})")
        if mkt_2028_val is not None and gap_2028 is not None:
            right_parts.append(f"{yr2_str} {fmt_sep_rate(mkt_2028_val)} ({fmt_gap_bp(gap_2028, 'bp')})")
        right_v_str = " · ".join(right_parts)

        dom_yr, dom_gap, dom_streak = max(gap_candidates, key=lambda x: abs(x[1]))
        max_abs_gap = abs(dom_gap)
        has_sustained_div = any(abs(g) >= 40.0 and st >= 5 for _, g, st in gap_candidates)

        if has_sustained_div:
            div_yr, div_gap, div_st = max(
                [x for x in gap_candidates if abs(x[1]) >= 40.0 and x[2] >= 5],
                key=lambda x: abs(x[1]),
            )
            p1_st, p1_lbl = "divergence", "显著背离"
            p1_note = (
                f"期货隐含路径与 FOMC {div_yr} 点阵图中位数偏离 {fmt_gap_bp(div_gap, ' bps')}，"
                f"已连续 {div_st} 个交易日突破 40 bps 硬阈值。"
            )
        elif max_abs_gap >= 25.0:
            p1_st, p1_lbl = "mild_split", "轻度分化"
            p1_note = (
                f"多期限核验显示 {dom_yr} 期货定价与 FOMC 点阵图存在 {fmt_gap_bp(dom_gap, ' bps')} 预期差"
                f"（{sep_cmp_yr}: {fmt_gap_bp(gap_2027, 'bp')}"
                + (f"，{yr2_str}: {fmt_gap_bp(gap_2028, 'bp')}" if gap_2028 is not None else "")
                + "），尚未触发 >=40 bps 且持续 >=5 日的显著背离红灯。"
            )
        else:
            p1_st, p1_lbl = "aligned", "同向共振"
            p1_note = (
                f"市场期货隐含路径（{mkt_cmp_c}"
                + (f" / {mkt_2028_c}" if mkt_2028_val is not None else "")
                + f"）与 FOMC 点阵图最大偏离仅 {fmt_gap_bp(dom_gap, ' bps')}（{dom_yr}），政策锚与市场定价基本对齐。"
            )
        p1_left_tone = "anchor"
        p1_right_tone = "hot" if dom_gap >= 25.0 else ("cool" if dom_gap <= -25.0 else "anchor")
        right_leg_lbl = (
            "期货隐含路径 (2027 ZQ / 2028 SOFR)"
            if mkt_2028_type == "CME_SOFR_Futures"
            else "期货隐含路径 (ZQ / 美债远期)"
        )
    else:
        p1_st, p1_lbl = "na", "待补全"
        left_v_str, right_v_str = "N/A", "N/A"
        p1_note = "FOMC 点阵图或市场隐含路径数据待同步。"
        p1_left_tone, p1_right_tone = "neutral", "neutral"
        right_leg_lbl = "期货隐含路径"
    divergences.append(
        {
            "id": "policy_vs_market",
            "title": "政策路径 vs 市场定价",
            "status": p1_st,
            "status_label": p1_lbl,
            "left_leg": {"label": "FOMC 官方政策与 SEP 点阵", "value": left_v_str, "tone": p1_left_tone},
            "right_leg": {"label": right_leg_lbl, "value": right_v_str, "tone": p1_right_tone},
            "objective_note": p1_note,
            "trigger_rule": "max(|2027|, |2028|) >= 40 bps 且持续 >= 5 交易日；>= 25 bps 轻度分化",
            "target_route": "#markets",
        }
    )

    # Pair 2: Hard Data (Lagged + High-Freq Pulse) vs Credit & Breadth
    gdp_saar_cur = ((growth_series.get("GDP_REAL_QOQ_SAAR") or {}).get("latest") or {}).get("value")
    gdp_date_cur = ((growth_series.get("GDP_REAL_QOQ_SAAR") or {}).get("latest") or {}).get("date")
    gdp_q_short = (format_quarter_label(gdp_date_cur) or "").split()[-1] if format_quarter_label(gdp_date_cur) else ""
    gdpnow_cur = ((growth_series.get("GDPNOW") or {}).get("latest") or {}).get("value")
    rrsfs_yoy_cur = ((growth_series.get("RRSFS") or {}).get("latest") or {}).get("yoy")
    nfp_3m_val = (inflection_pulse or {}).get("nfp_3m_avg_k")
    if nfp_3m_val is None and labor_series:
        nfp_h_l = (labor_series.get("NFP_PAYROLLS") or {}).get("history") or []
        if len(nfp_h_l) >= 3:
            nfp_3m_val = clean_zero(statistics.mean(pt["value"] for pt in nfp_h_l[-3:]), 1)

    hy_s = markets_series.get("BAMLH0A0HYM2") or {}
    iwm_s = desk_series.get("IWM_SPY_RATIO") or {}
    rsp_s = desk_series.get("RSP_SPY_RATIO") or {}
    hy_v = (hy_s.get("latest") or {}).get("value")
    hy_pct, hy_win = _best_pct(hy_s)
    iwm_pct, _ = _best_pct(iwm_s)
    if gr_score is not None and hy_v is not None and hy_pct is not None:
        lagged_parts: list[str] = []
        if gdp_saar_cur is not None:
            lagged_parts.append(f"{gdp_q_short + ' ' if gdp_q_short else ''}GDP {gdp_saar_cur:.1f}%")
        elif rrsfs_yoy_cur is not None:
            lagged_parts.append(f"零售 {rrsfs_yoy_cur:+.1f}%")
        hf_parts: list[str] = []
        if nfp_3m_val is not None:
            s_n = "+" if nfp_3m_val > 0 else ""
            hf_parts.append(f"NFP 3M {s_n}{nfp_3m_val:.0f}K")
        if gdpnow_cur is not None:
            hf_parts.append(f"GDPNow {gdpnow_cur:.1f}%")
        if lagged_parts and hf_parts:
            hard_str = f"滞后 {' · '.join(lagged_parts)} ｜ 高频 {' · '.join(hf_parts)}"
        elif lagged_parts:
            hard_str = " · ".join(lagged_parts)
        else:
            hard_str = f"增长分 {gr_score:+.1f}"

        breadth_str = (
            f"HY {hy_v:.2f}% ({hy_win} {hy_pct:.0f}%)"
            + (f" · IWM/SPY {iwm_pct:.0f}%" if iwm_pct is not None else "")
        )
        hard_strong = gr_score >= 25.0
        hard_weak = gr_score <= -20.0
        iwm_q25 = _percentile_threshold_val(iwm_s.get("history") or [], 25.0)
        rsp_q25 = _percentile_threshold_val(rsp_s.get("history") or [], 25.0)
        iwm_low_5d = _trailing_streak(iwm_s.get("history") or [], lambda x: iwm_q25 is not None and x <= iwm_q25) >= 5
        rsp_low_5d = _trailing_streak(rsp_s.get("history") or [], lambda x: rsp_q25 is not None and x <= rsp_q25) >= 5
        # Structural credit stress gate: NEVER let a 3Y-only HY OAS percentile alone count as structural stress!
        hy_has_structural_pct = hy_win in {"20Y", "5Y"} and hy_pct is not None
        hy_structural_stress = (hy_v >= 4.5) or (hy_has_structural_pct and hy_pct >= 80.0)
        hy_high_5d = _trailing_streak(hy_s.get("history") or [], lambda x: x >= 4.5) >= 5
        hy_low_5d = _trailing_streak(hy_s.get("history") or [], lambda x: x <= 3.1) >= 5
        credit_breadth_stress = (hy_high_5d and (iwm_low_5d or rsp_low_5d)) or (hy_structural_stress and iwm_low_5d and rsp_low_5d)
        credit_breadth_euphoric = hy_low_5d and (iwm_pct is not None and iwm_pct >= 75.0)
        if (hard_strong and credit_breadth_stress) or (hard_weak and credit_breadth_euphoric):
            p2_st, p2_lbl = "divergence", "显著背离"
            p2_note = (
                f"实体硬数据（{hard_str}）与信用/广度定价（{breadth_str}）连续 >=5 个交易日呈双边极端反向打架。"
            )
        elif (hard_strong and ((iwm_pct is not None and iwm_pct <= 25.0) or hy_structural_stress)) or (
            hard_weak and hy_has_structural_pct and hy_pct <= 25.0
        ):
            p2_st, p2_lbl = "mild_split", "轻度分化"
            p2_note = (
                f"滞后硬数据仍有韧性，但高频脉冲与市场广度局部走弱（{breadth_str}）；"
                + ("HY OAS 仅具 3Y 样本分位（仅作参考，绝对利差未破 4.5% 结构压力线）。" if not hy_has_structural_pct else "尚未触发双边全面信用恶化阈值。")
            )
        else:
            p2_st, p2_lbl = "aligned", "同向共振"
            p2_note = f"实体硬数据（{hard_str}）与信用利差及市场广度（{breadth_str}）方向一致，未见极端背离。"
        p2_left_tone = "warn" if (inflection_pulse or {}).get("high_freq_deceleration_warning") else ("cool" if hard_strong else ("hot" if hard_weak else "anchor"))
        p2_right_tone = "hot" if credit_breadth_stress else ("warn" if (iwm_pct is not None and iwm_pct <= 25.0) else "cool")
    else:
        p2_st, p2_lbl = "na", "待补全"
        hard_str, breadth_str = "N/A", "N/A"
        p2_note = "实体硬数据或信用/广度序列待同步。"
        p2_left_tone, p2_right_tone = "neutral", "neutral"
    divergences.append(
        {
            "id": "hard_data_vs_credit_breadth",
            "title": "硬数据 vs 信用与广度",
            "status": p2_st,
            "status_label": p2_lbl,
            "left_leg": {"label": "滞后硬数据 ｜ 高频脉冲", "value": hard_str, "tone": p2_left_tone},
            "right_leg": {"label": "HY OAS & IWM/RSP 广度", "value": breadth_str, "tone": p2_right_tone},
            "objective_note": p2_note,
            "trigger_rule": "硬数据极端 + (HY >= 4.5% 或 5Y/20Y >= 80% + 小盘/等权广度极端 >= 5 日)",
            "target_route": "#desk",
        }
    )

    # Pair 3: Long-End Yields & Term Premium vs Copper/Gold Ratio
    dgs10_s = markets_series.get("DGS10") or {}
    acm_s = markets_series.get("ACM_TP10") or {}
    cu_s = desk_series.get("COPPER_GOLD_RATIO") or {}
    dgs10_v = (dgs10_s.get("latest") or {}).get("value")
    acm_v = (acm_s.get("latest") or {}).get("value")
    cu_v = (cu_s.get("latest") or {}).get("value")
    dgs10_pct, _ = _best_pct(dgs10_s)
    acm_pct, acm_win = _best_pct(acm_s)
    cu_pct, cu_win = _best_pct(cu_s)
    if dgs10_v is not None and acm_v is not None and cu_v is not None and dgs10_pct is not None and cu_pct is not None:
        y_str = f"10Y {dgs10_v:.2f}% · ACM {acm_v:+.2f}% ({acm_win} {acm_pct:.0f}%)"
        cu_str = f"铜金比 {cu_v:.3f} ({cu_win} {cu_pct:.0f}%)"
        d10_q75 = _percentile_threshold_val(dgs10_s.get("history") or [], 75.0)
        d10_q25 = _percentile_threshold_val(dgs10_s.get("history") or [], 25.0)
        cu_q25 = _percentile_threshold_val(cu_s.get("history") or [], 25.0)
        cu_q75 = _percentile_threshold_val(cu_s.get("history") or [], 75.0)
        y_high_5d = _trailing_streak(dgs10_s.get("history") or [], lambda x: d10_q75 is not None and x >= d10_q75) >= 5
        y_low_5d = _trailing_streak(dgs10_s.get("history") or [], lambda x: d10_q25 is not None and x <= d10_q25) >= 5
        cu_low_5d = _trailing_streak(cu_s.get("history") or [], lambda x: cu_q25 is not None and x <= cu_q25) >= 5
        cu_high_5d = _trailing_streak(cu_s.get("history") or [], lambda x: cu_q75 is not None and x >= cu_q75) >= 5
        if (y_high_5d and cu_low_5d and (acm_pct is None or acm_pct >= 70.0)) or (y_low_5d and cu_high_5d):
            p3_st, p3_lbl = "divergence", "显著背离"
            p3_note = (
                f"10Y 美债（{dgs10_v:.2f}%）与 ACM 期限溢价（{acm_v:+.2f}%）持续处于高位分位，但铜金比连续 >=5 日落于 {cu_win} {cu_pct:.0f}% 低位，"
                f"反映长端利率上行由期限溢价/财政供给而非纯周期景气主导。"
                if y_high_5d
                else f"长端美债处于低位分位而铜金比持续走强（{cu_pct:.0f}%），呈现跨资产反向定价。"
            )
        elif (dgs10_pct >= 75.0 and cu_pct < 50.0) or (dgs10_pct <= 25.0 and cu_pct > 50.0):
            p3_st, p3_lbl = "mild_split", "轻度分化"
            p3_note = f"10Y 美债（{dgs10_v:.2f}%）与铜金比（{cu_win} {cu_pct:.0f}%）存在轻度方向分化，尚未连续 5 日触发双边极端分位。"
        else:
            p3_st, p3_lbl = "aligned", "同向共振"
            p3_note = f"长端美债收益率（{dgs10_v:.2f}%）与铜金比（{cu_v:.3f}）走势同向，未出现显著背离。"
        p3_left_tone = "hot" if dgs10_pct >= 75.0 else ("cool" if dgs10_pct <= 25.0 else "anchor")
        p3_right_tone = "hot" if cu_pct <= 25.0 else ("cool" if cu_pct >= 75.0 else "anchor")
    else:
        p3_st, p3_lbl = "na", "待补全"
        y_str, cu_str = "N/A", "N/A"
        p3_note = "10Y 美债、ACM 期限溢价或铜金比数据待同步。"
        p3_left_tone, p3_right_tone = "neutral", "neutral"
    divergences.append(
        {
            "id": "yields_vs_copper_gold",
            "title": "长端利率 vs 铜金比",
            "status": p3_st,
            "status_label": p3_lbl,
            "left_leg": {"label": "10Y 美债 & ACM 期限溢价", "value": y_str, "tone": p3_left_tone},
            "right_leg": {"label": "铜金比 (Copper / Gold)", "value": cu_str, "tone": p3_right_tone},
            "objective_note": p3_note,
            "trigger_rule": "10Y/期限溢价 >= 75% 分位 且 铜金比 <= 25% 分位连续 >= 5 日",
            "target_route": "#desk",
        }
    )

    # Pair 4: Liquidity Plumbing (LCLoR Reserves + SOFR-IORB) vs Volatility (VIX/VIX3M + MOVE)
    rba_s = markets_series.get("RESERVES_BANK_ASSETS_RATIO") or {}
    rgdp_s = markets_series.get("RESERVES_GDP_RATIO") or {}
    si_s = markets_series.get("SOFR_IORB_SPREAD") or {}
    r3m_s = desk_series.get("VIX_VIX3M_RATIO") or {}
    move_s = desk_series.get("MOVE") or {}
    rba_v = (rba_s.get("latest") or {}).get("value")
    rgdp_v = (rgdp_s.get("latest") or {}).get("value")
    wres_v = ((markets_series.get("WRESBAL") or {}).get("latest") or {}).get("value")
    si_v = (si_s.get("latest") or {}).get("value")
    r3m_v = (r3m_s.get("latest") or {}).get("value")
    move_v = (move_s.get("latest") or {}).get("value")
    if (wres_v is not None or rba_v is not None or rgdp_v is not None) and si_v is not None and r3m_v is not None and move_v is not None:
        if rba_v is not None:
            liq_head = f"准备金/银行资产 {rba_v:.1f}%"
            res_tight = rba_v < 12.0
            res_warn = rba_v < 13.0
        elif rgdp_v is not None:
            liq_head = f"准备金/GDP {rgdp_v:.1f}%"
            res_tight = rgdp_v < 10.0
            res_warn = rgdp_v < 11.0
        else:
            liq_head = f"准备金 ${wres_v:.2f}T"
            res_tight = wres_v < 2.90
            res_warn = wres_v < 3.05
        liq_str = f"{liq_head} · SOFR−IORB {si_v:+.1f}bp"
        vol_str = f"VIX/3M {r3m_v:.3f} · MOVE {move_v:.1f}"
        si_pos_5d = _trailing_streak(si_s.get("history") or [], lambda x: x > 0.0) >= 5
        vol_calm_5d = (
            _trailing_streak(r3m_s.get("history") or [], lambda x: x < 0.92) >= 5
            and _trailing_streak(move_s.get("history") or [], lambda x: x < 95.0) >= 5
        )
        vol_stress_5d = (
            _trailing_streak(r3m_s.get("history") or [], lambda x: x >= 1.0) >= 5
            or _trailing_streak(move_s.get("history") or [], lambda x: x >= 115.0) >= 5
        )
        liq_ample = (not res_warn) and si_v <= -3.0
        if (res_tight and si_pos_5d and vol_calm_5d) or (liq_ample and vol_stress_5d):
            p4_st, p4_lbl = "divergence", "显著背离"
            p4_note = (
                f"准备金与回购资金面（{liq_str}）已连续 >=5 日触及紧绷条件，而股债波动率（{vol_str}）仍维持低波升水定价。"
                if res_tight
                else f"银行体系流动性充裕（{liq_str}），但期权波动率持续处于恐慌贴水高位（{vol_str}）。"
            )
        elif (res_warn and si_v > 0.0 and r3m_v < 0.95 and move_v < 95.0) or (liq_ample and (r3m_v >= 0.98 or move_v >= 105.0)):
            p4_st, p4_lbl = "mild_split", "轻度分化"
            p4_note = f"准备金接近警戒带且 SOFR−IORB 为 {si_v:+.1f} bps，而波动率曲面保持平稳（{vol_str}），呈轻度分化。"
        else:
            p4_st, p4_lbl = "aligned", "同向共振"
            p4_note = f"银行准备金/回购资金面（{liq_str}）与股债波动率曲面（{vol_str}）未出现双边极端背离。"
        p4_left_tone = "hot" if (res_tight or si_v > 0) else ("warn" if res_warn else "cool")
        p4_right_tone = "hot" if (r3m_v >= 1.0 or move_v >= 115) else ("cool" if (r3m_v < 0.92 and move_v < 95) else "anchor")
    else:
        p4_st, p4_lbl = "na", "待补全"
        liq_str, vol_str = "N/A", "N/A"
        p4_note = "流动性或波动率曲面数据待同步。"
        p4_left_tone, p4_right_tone = "neutral", "neutral"
    divergences.append(
        {
            "id": "liquidity_vs_vol",
            "title": "流动性水龙头 vs 波动率",
            "status": p4_st,
            "status_label": p4_lbl,
            "left_leg": {"label": "LCLoR 准备金 & SOFR−IORB", "value": liq_str, "tone": p4_left_tone},
            "right_leg": {"label": "VIX/VIX3M & MOVE", "value": vol_str, "tone": p4_right_tone},
            "objective_note": p4_note,
            "trigger_rule": "准备金破 LCLoR 红线 + SOFR>IORB >= 5 日 与 低波升水反向极端",
            "target_route": "#markets",
        }
    )

    # Pair 5: Sticky Inflation vs Upstream Commodities & Short-End Expectations
    pce_c_v = ((inflation_series.get("PCE_CORE_YOY") or {}).get("latest") or {}).get("value")
    cpi_c_v = ((inflation_series.get("CPI_CORE_YOY") or {}).get("latest") or {}).get("value")
    wti_s = inflation_series.get("WTI_CRUDE") or {}
    wti_v = (wti_s.get("latest") or {}).get("value")
    wti_pct, _ = _best_pct(wti_s)
    ppi_v = ((inflation_series.get("PPI_YOY") or {}).get("latest") or {}).get("value")
    t5yie_v = ((inflation_series.get("T5YIE") or {}).get("latest") or {}).get("value")
    exp1y_v = ((inflation_series.get("EXPINF1YR") or {}).get("latest") or {}).get("value")
    if pce_c_v is not None and cpi_c_v is not None and wti_v is not None and wti_pct is not None:
        sticky_str = f"核心PCE {pce_c_v:.2f}% · 核心CPI {cpi_c_v:.2f}%"
        up_parts = [f"WTI ${wti_v:.1f} ({wti_pct:.0f}%)"]
        if ppi_v is not None:
            up_parts.append(f"PPI {ppi_v:.1f}%")
        if exp1y_v is not None:
            up_parts.append(f"1Y预期 {exp1y_v:.2f}%")
        elif t5yie_v is not None:
            up_parts.append(f"5Y BE {t5yie_v:.2f}%")
        up_str = " · ".join(up_parts)
        core_hot = pce_c_v >= 2.8 and cpi_c_v >= 2.7
        core_cool = pce_c_v <= 2.2 and cpi_c_v <= 2.2
        wti_q25 = _percentile_threshold_val(wti_s.get("history") or [], 25.0)
        wti_q75 = _percentile_threshold_val(wti_s.get("history") or [], 75.0)
        wti_low_5d = _trailing_streak(wti_s.get("history") or [], lambda x: wti_q25 is not None and x <= wti_q25) >= 5
        wti_high_5d = _trailing_streak(wti_s.get("history") or [], lambda x: wti_q75 is not None and x >= wti_q75) >= 5
        up_cool = wti_low_5d and (ppi_v is None or ppi_v <= 2.0)
        up_hot = wti_high_5d and (ppi_v is not None and ppi_v >= 3.5)
        if (core_hot and up_cool) or (core_cool and up_hot):
            p5_st, p5_lbl = "divergence", "显著背离"
            p5_note = (
                f"核心粘性通胀处于高位（{sticky_str}），但上游原油与 PPI 连续 >=5 日处于低位降温区（{up_str}），呈现服务粘性与商品通缩剪刀差。"
                if core_hot
                else f"核心通胀已回落至目标附近（{sticky_str}），但上游油价与 PPI 连续 >=5 日飙升（{up_str}），输入型再通胀压力抬头。"
            )
        elif (core_hot and wti_pct <= 30.0) or (core_cool and (wti_pct >= 75.0 or (ppi_v is not None and ppi_v >= 4.0))):
            p5_st, p5_lbl = "mild_split", "轻度分化"
            p5_note = f"下游核心通胀（{sticky_str}）与上游商品/PPI（{up_str}）存在节奏差，但未达双边极端背离。"
        else:
            p5_st, p5_lbl = "aligned", "同向共振"
            p5_note = f"下游核心粘性通胀（{sticky_str}）与上游商品及短端通胀预期（{up_str}）方向一致。"
        p5_left_tone = "hot" if core_hot else ("cool" if core_cool else "warn")
        p5_right_tone = "hot" if (ppi_v is not None and ppi_v >= 3.5) else ("cool" if wti_pct <= 25.0 else "anchor")
    else:
        p5_st, p5_lbl = "na", "待补全"
        sticky_str, up_str = "N/A", "N/A"
        p5_note = "核心通胀或上游能源数据待同步。"
        p5_left_tone, p5_right_tone = "neutral", "neutral"
    divergences.append(
        {
            "id": "sticky_inflation_vs_commodities",
            "title": "粘性通胀 vs 上游商品与短端预期",
            "status": p5_st,
            "status_label": p5_lbl,
            "left_leg": {"label": "核心 PCE / 核心 CPI", "value": sticky_str, "tone": p5_left_tone},
            "right_leg": {"label": "WTI / PPI / 短端预期", "value": up_str, "tone": p5_right_tone},
            "objective_note": p5_note,
            "trigger_rule": "核心通胀高/低极端 与 WTI/PPI 反向极端连续 >= 5 交易日",
            "target_route": "#inflation",
        }
    )

    divergence_summary = {
        "triggered_count": sum(1 for d in divergences if d["status"] == "divergence"),
        "mild_count": sum(1 for d in divergences if d["status"] == "mild_split"),
        "aligned_count": sum(1 for d in divergences if d["status"] == "aligned"),
        "total": len(divergences),
    }
    return divergences, divergence_summary


# Custom domain primary endpoint (legacy https://wuruihao-one.github.io/macro-dashboard/ auto-301 redirects via GitHub Pages)
API_CONTRACT_BASE_URL = "https://macro.willer.top/data/"


def build_api_contract(data_dir: str, manifest_bytes: int = 0) -> dict[str, Any]:
    """Build static read-only AI Agent API contract metadata for manifest.json."""
    specs = [
        ("manifest.json", "Discovery manifest, source health, coverage summary & static API contract", "6x/weekday (UTC)", 1, ["schema_version", "as_of_date", "coverage_summary", "sources", "api_contract"]),
        ("overview.json", "Executive macro pulse: 4-quadrant regime, 5-pair divergence radar, 4 thermometers & causal chain", "6x/weekday (UTC)", 1, ["regime", "divergences", "divergence_summary", "thermometers", "transmission_chain", "next_tier1_events"]),
        ("schedule.json", "Upcoming & released US macro event calendar with previous, consensus, nowcast & surprises", "6x/weekday (UTC)", 1, ["meta.consensus_feed_status", "events", "rows"]),
        ("markets-liquidity.json", "FOMC policy anchor, CME ZQ/SR3 implied path, Fed net liquidity, LCLoR reserves, SOFR dispersion, SRF & Discount Window, TGA/auctions, rates, DXY & US10Y-JP10Y spread", "6x/weekday (UTC)", 2, ["fomc", "market_implied_path", "treasury_plumbing", "fed_policy_directives", "series"]),
        ("desk-vol-positioning.json", "Prop-desk vol surface (same-date aligned), 5Y SPY vol cone vs IV/VRP, CFTC COT TFF, DTCC CFTC 5Y CDX, SMH spot/ratio/20D RV & cross-asset tape", "6x/weekday (UTC)", 2, ["vol_curve_snapshot", "vol_curve_as_of", "vol_cone", "cot_positioning", "cdx_credit", "series"]),
        ("inflation.json", "PPI/CPI/PCE/5Y5Y chain, short-end expectations, Cleveland Nowcast, 27-node breakdowns & EIA 5Y seasonal stocks", "6x/weekday (UTC)", 2, ["nowcast", "energy_inventories", "cpi_breakdown", "pce_breakdown", "ppi_breakdown", "series"]),
        ("labor.json", "Weekly ICSA/CCSA, JOLTS, NFP/UNRATE/AHE, Sahm Rule & quarterly ECI", "6x/weekday (UTC)", 2, ["nfp_breakdown", "eci_detail", "series"]),
        ("growth.json", "Atlanta Fed GDPNow (quarterly_nowcast), Real GDP QoQ SAAR, INDPRO, PERMIT, RRSFS & GDP components", "6x/weekday (UTC)", 2, ["gdp_components", "series"]),
        ("fed-speakers.json", "Pure-fact Federal Reserve & NY Fed officials speech archive (active-only stats, topic tags, verbatim quotes; stance scoring deprecated)", "6x/weekday (UTC)", 3, ["stance_scoring_status", "summary", "officials", "speeches"]),
    ]
    endpoints: list[dict[str, Any]] = []
    for fname, role, cadence, prio, keys in specs:
        fpath = os.path.join(data_dir, fname)
        sz = manifest_bytes if fname == "manifest.json" and manifest_bytes > 0 else (os.path.getsize(fpath) if os.path.exists(fpath) else 0)
        endpoints.append(
            {
                "file": fname,
                "url": f"{API_CONTRACT_BASE_URL}{fname}",
                "role": role,
                "cadence": cadence,
                "read_priority": prio,
                "bytes": sz,
                "key_fields": keys,
            }
        )
    return {
        "base_url": API_CONTRACT_BASE_URL,
        "schema_version": "2.0",
        "refresh_schedule_summary": (
            "GitHub Actions weekdays at 12:40, 13:40, 14:40, 19:15, 22:30 UTC (+ Wed 18:15 UTC FOMC); "
            "guarded by offline unit tests and --strict-gate publish circuit breaker."
        ),
        "null_semantics": "Missing or unpublished readings are strictly null with status='unavailable'; never fabricated or interpolated.",
        "freshness_sla_days": FRESHNESS_MAX_AGE_DAYS,
        "endpoints": endpoints,
    }


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------

def main() -> int:
    fred_key = os.environ.get("FRED_API_KEY", "").strip()
    bls_key = os.environ.get("BLS_API_KEY", "").strip() or None
    bea_key = os.environ.get("BEA_API_KEY", "").strip() or None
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
        "DGS3MO",
        "DGS6MO",
        "DGS1",
        "DGS2",
        "DGS10",
        "T10Y2Y",
        "T10Y3M",
        "DFII10",
        "T5YIE",
        "T5YIFR",
        "EXPINF1YR",
        "EXPINF2YR",
        "EXPINF5YR",
        "EXPINF10YR",
        "SOFR",
        "EFFR",
        "IORB",
        "WALCL",
        "WTREGEN",
        "WRESBAL",
        "WLCFLPCL",
        "RRPONTSYD",
        "GDP",
        "TLAACBW027SBOG",
        "DCPF3M",
        "DCPN3M",
        "DTB3",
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
        "UNRATE",
        "SAHMREALTIME",
        "GDPNOW",
        "INDPRO",
        "PERMIT",
        "RRSFS",
        "MEDCPIM159SFRBCLE",
        "PCETRIM12M159SFRBDAL",
        "PCEPI",
        "PCEPILFE",
        "A191RL1Q225SBEA",
    ]
    fred_20y_ids = {
        "BAMLH0A0HYM2",
        "BAMLC0A0CM",
        "NFCI",
        "DFII10",
        "THREEFYTP10",
        "T10Y2Y",
        "UNRATE",
    }
    fred_long_window_ids = {"TOTBKCR", "RRSFS", "PCEPI", "PCEPILFE", "GDP", "TLAACBW027SBOG"}
    fred_data: dict[str, list[tuple[str, float]]] = {}
    if has_fred:
        def _get_fred(sid: str) -> tuple[str, list[tuple[str, float]]]:
            try:
                if sid in fred_20y_ids:
                    cutoff = HISTORY_CUTOFF_20Y
                elif sid in fred_long_window_ids:
                    cutoff = HISTORY_CUTOFF_6Y
                else:
                    cutoff = HISTORY_CUTOFF_5Y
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
                if sid in fred_20y_ids:
                    cutoff = HISTORY_CUTOFF_20Y
                elif sid in fred_long_window_ids:
                    cutoff = HISTORY_CUTOFF_6Y
                else:
                    cutoff = HISTORY_CUTOFF_5Y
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
            "note": "未配置 FRED_API_KEY 且 FRED 免 Key CSV 不可达；已自动启用美国财政部/NYFed/Fed H.4.1/BLS/BEA/CBOE/Yahoo ZQ 官方免 Key 源。",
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

    # Fetch 20Y Treasury curves (2006..current) for 20Y scalar percentile/Z-score on DFII10 & T10Y2Y
    treasury_years = list(range(2006, TODAY_UTC.year + 1))

    def fetch_bls_all() -> tuple[dict[str, dict[tuple[int, str], float]], dict[tuple[int, str], float]]:
        main_res = fetch_bls_batch(bls_series_needed, TODAY_UTC.year - 7, TODAY_UTC.year, bls_key)
        u_extra: dict[tuple[int, str], float] = {}
        if not fred_data.get("UNRATE") and main_res.get("LNS14000000"):
            for sy, ey in ((2006, 2015), (2016, TODAY_UTC.year - 8)):
                if sy <= ey:
                    time.sleep(0.35)
                    try:
                        chunk_u = fetch_bls_batch(["LNS14000000"], sy, ey, bls_key).get("LNS14000000", {})
                        u_extra.update(chunk_u)
                    except Exception:
                        pass
        return main_res, u_extra

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        f_bls = pool.submit(fetch_bls_all)
        f_tr_curve = pool.submit(fetch_treasury_yield_curves, treasury_years)
        f_tga_daily = pool.submit(fetch_fiscaldata_tga_daily, HISTORY_CUTOFF_3Y)
        f_auctions = pool.submit(fetch_treasury_auctions, 12)
        f_upcoming_aucs = pool.submit(fetch_treasury_upcoming_auctions)
        f_rrp = pool.submit(fetch_nyfed_rrp, HISTORY_CUTOFF_5Y)
        f_srf = pool.submit(fetch_nyfed_srf, HISTORY_CUTOFF_5Y)
        f_sofr = pool.submit(fetch_nyfed_sofr_full, HISTORY_CUTOFF_5Y)
        f_effr = pool.submit(fetch_nyfed_ref_rate, "effr", HISTORY_CUTOFF_5Y)
        f_iorb = pool.submit(fetch_fed_prates_iorb, HISTORY_CUTOFF_5Y)
        f_acm = pool.submit(fetch_nyfed_acm_tp10, HISTORY_CUTOFF_20Y)
        f_wti = pool.submit(fetch_eia_wti, HISTORY_CUTOFF_5Y)
        eia_inv_cutoff = (TODAY_UTC - datetime.timedelta(days=365 * 7 + 30)).isoformat()
        f_eia_crude = pool.submit(
            fetch_eia_weekly_inventory, EIA_INVENTORY_SOURCES["crude_commercial"]["url"], eia_inv_cutoff
        )
        f_eia_gas = pool.submit(
            fetch_eia_weekly_inventory, EIA_INVENTORY_SOURCES["gasoline_total"]["url"], eia_inv_cutoff
        )
        f_vix = pool.submit(fetch_cboe_vix, HISTORY_CUTOFF_5Y)
        f_cboe_vol = pool.submit(fetch_cboe_vol_surface, HISTORY_CUTOFF_5Y)
        f_yahoo_desk = pool.submit(fetch_yahoo_cross_asset, HISTORY_CUTOFF_5Y)
        f_yahoo_zq = pool.submit(fetch_zq_fed_funds_futures, TODAY_UTC, 13)
        f_yahoo_sr3 = pool.submit(fetch_sofr_3m_futures, TODAY_UTC)
        f_mof_jgb = pool.submit(fetch_japan_mof_jgb_10y, HISTORY_CUTOFF_5Y)
        f_cftc_cot = pool.submit(fetch_cftc_cot_tff, HISTORY_CUTOFF_5Y)
        f_dtcc_cdx = pool.submit(fetch_dtcc_cftc_cdx, TODAY_UTC, prev_v2_desk.get("cdx_credit"), 16)
        f_nfci = pool.submit(fetch_chicago_fed_nfci, HISTORY_CUTOFF_20Y)
        f_med_cpi = pool.submit(fetch_cleveland_median_cpi, HISTORY_CUTOFF_5Y)
        f_nowcast = pool.submit(fetch_cleveland_nowcast)
        f_ff_cal = pool.submit(fetch_forexfactory_calendar)
        f_trim_pce = pool.submit(fetch_dallas_trimmed_pce, HISTORY_CUTOFF_5Y)
        f_bea = pool.submit(fetch_bea_nipa, TODAY_UTC.year - 7)
        f_bea_api = pool.submit(fetch_bea_api_nipa, bea_key, TODAY_UTC.year - 7) if bea_key else None
        f_bea_rel = pool.submit(fetch_bea_official_releases)
        f_dol_claims = pool.submit(fetch_dol_weekly_claims)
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

        bls_raw, bls_u_extra = safe_res(f_bls, ({}, {}), "BLS")
        tr_curves = safe_res(f_tr_curve, {}, "Treasury_YieldCurve")
        tga_daily_pts = safe_res(f_tga_daily, [], "Treasury_FiscalData_TGA")
        issuance_mix, recent_auctions, auc_status = safe_res(f_auctions, ([], [], "unavailable"), "Treasury_Auctions")
        if source_status.get("Treasury_Auctions", {}).get("status") == "ok":
            bidder_ok = sum(
                1
                for a in recent_auctions
                if a.get("primary_dealer_pct") is not None
                and a.get("indirect_bidder_pct") is not None
                and a.get("direct_bidder_pct") is not None
            )
            source_status["Treasury_Auctions"]["note"] = (
                f"Fetched live official auctions ({len(recent_auctions)} key auctions, bidder shares {bidder_ok}/{len(recent_auctions)}); "
                f"tail_bps intentionally unavailable (no free official intraday OTC WI feed)."
            )
        upcoming_auctions = safe_res(f_upcoming_aucs, [], "Treasury_UpcomingAuctions")
        rrp_nyfed_pts = safe_res(f_rrp, [], "NYFed_RRP")
        srf_nyfed_pts = safe_res(f_srf, [], "NYFed_SRF")
        if srf_nyfed_pts:
            source_status["NYFed_SRF"] = {
                "status": "ok",
                "note": f"NY Fed Overnight Repo (SRF, excl. Reverse Repo & SVE) fetched {len(srf_nyfed_pts)} days (latest={srf_nyfed_pts[-1][0]}, val={srf_nyfed_pts[-1][1]:.3f} B USD).",
            }
        sofr_full_raw = safe_res(
            f_sofr,
            {"rate": [], "p75": [], "p99": [], "spread_99_median": []},
            "NYFed_SOFR",
        )
        sofr_nyfed_pts = sofr_full_raw.get("rate", [])
        sofr_p75_pts = sofr_full_raw.get("p75", [])
        sofr_p99_pts = sofr_full_raw.get("p99", [])
        sofr_99_med_pts = sofr_full_raw.get("spread_99_median", [])
        if sofr_nyfed_pts:
            source_status["NYFed_SOFR"] = {
                "status": "ok",
                "note": f"NY Fed SOFR fetched {len(sofr_nyfed_pts)} days (incl. P75/P99 & 99th-Median dispersion).",
            }
        effr_nyfed_pts = safe_res(f_effr, [], "NYFed_EFFR")
        iorb_prates_pts = safe_res(f_iorb, [], "Fed_PRATES_IORB")
        acm_nyfed_pts = safe_res(f_acm, [], "NYFed_ACM_TermPremia")
        wti_eia_pts = safe_res(f_wti, [], "EIA_WTI_Crude")
        eia_crude_pts = safe_res(f_eia_crude, [], "EIA_Crude_Stocks")
        eia_gas_pts = safe_res(f_eia_gas, [], "EIA_Gasoline_Stocks")
        vix_cboe_pts = safe_res(f_vix, [], "CBOE_VIX")
        cboe_vol_raw = safe_res(f_cboe_vol, {}, "CBOE_VolSurface")
        yahoo_desk_raw = safe_res(f_yahoo_desk, {}, "Yahoo_CrossAsset_MOVE")
        yahoo_zq_raw = safe_res(f_yahoo_zq, [], "Yahoo_ZQ_FedFundsFutures")
        source_status["Yahoo_ZQ_FedFundsFutures"] = {
            "status": "ok" if len(yahoo_zq_raw) >= 6 else ("partial" if yahoo_zq_raw else "unavailable"),
            "note": f"CME 30-Day Fed Funds Futures (ZQ*.CBT) fetched {len(yahoo_zq_raw)}/13 monthly contracts.",
        }
        yahoo_sr3_raw = safe_res(f_yahoo_sr3, [], "Yahoo_SR3_SOFRFutures")
        source_status["Yahoo_SR3_SOFRFutures"] = {
            "status": "ok" if len(yahoo_sr3_raw) >= 1 else "unavailable",
            "note": f"CME 3M SOFR Futures (SR3*.CME) fetched {len(yahoo_sr3_raw)}/5 IMM contracts.",
        }
        mof_jp10y_pts = safe_res(f_mof_jgb, [], "Japan_MOF_JGB")
        if mof_jp10y_pts:
            source_status["Japan_MOF_JGB"] = {
                "status": "ok",
                "note": f"Japan Ministry of Finance official daily 10Y JGB CSV fetched {len(mof_jp10y_pts)} days (latest={mof_jp10y_pts[-1][0]}, val={mof_jp10y_pts[-1][1]:.3f}%).",
            }
        cftc_cot_raw = safe_res(f_cftc_cot, [], "CFTC_COT_TFF")
        cdx_credit_doc = safe_res(
            f_dtcc_cdx,
            {
                "source": "CFTC / DTCC SDR",
                "source_url": "https://pddata.dtcc.com/ppd/cftcdashboard",
                "status": "unavailable",
                "freshness": "stale",
                "freshness_note": "DTCC CFTC 互换数据仓库暂不可达",
                "as_of_date": None,
                "live_days_fetched": 0,
                "methodology_note": "CFTC 强制披露 DTCC 5Y CDX 互换成交数据。",
                "indices": {},
            },
            "DTCC_CFTC_CDX",
        )
        cdx_ok_cnt = sum(
            1 for x in (cdx_credit_doc.get("indices") or {}).values() if isinstance(x, dict) and x.get("status") == "ok"
        )
        source_status["DTCC_CFTC_CDX"] = {
            "status": "ok" if cdx_ok_cnt == 2 else ("partial" if cdx_ok_cnt > 0 else "unavailable"),
            "note": (
                f"DTCC CFTC SDR 5Y CDX fetched {cdx_ok_cnt}/2 indices (CDX.NA.IG, CDX.NA.HY), "
                f"as_of={cdx_credit_doc.get('as_of_date')}, live_days={cdx_credit_doc.get('live_days_fetched', 0)}."
            ),
        }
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
                cleveland_nowcast = dict(prev_nc)
                nc_fr, nc_fn = compute_freshness_meta(
                    cleveland_nowcast.get("updated_date"), "daily", used_cache=True, status="ok"
                )
                cleveland_nowcast["freshness"] = nc_fr
                cleveland_nowcast["freshness_note"] = nc_fn
                source_status["ClevelandFed_Nowcast"] = {
                    "status": "ok",
                    "note": "Live fetch failed; preserved existing Cleveland Fed Nowcast cache.",
                }
        else:
            nc_fr, nc_fn = compute_freshness_meta(
                cleveland_nowcast.get("updated_date"),
                "daily",
                status=str(cleveland_nowcast.get("status") or "unavailable"),
            )
            cleveland_nowcast["freshness"] = nc_fr
            cleveland_nowcast["freshness_note"] = nc_fn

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
        if f_bea_api is not None:
            bea_api_raw = safe_res(f_bea_api, {}, "BEA_API_NIPA")
            for k_code, per_map in (bea_api_raw or {}).items():
                bea_raw.setdefault(k_code, {}).update(per_map)
        bea_releases = safe_res(f_bea_rel, {"pce": {}, "gdp": {}, "rss_ok": False}, "BEA_Official_Releases")
        if bea_releases.get("rss_ok"):
            source_status["BEA_Official_Releases"] = {
                "status": "ok",
                "note": (
                    f"BEA RSS & press releases fetched (PCE={sorted(bea_releases.get('pce', {}).keys())}, "
                    f"GDP={len(bea_releases.get('gdp', {}))} release(s))."
                ),
            }
        dol_claims = safe_res(f_dol_claims, None, "DOL_Weekly_Claims")
        if isinstance(dol_claims, dict) and dol_claims.get("initial_week_ending"):
            source_status["DOL_Weekly_Claims"] = {
                "status": "ok",
                "note": (
                    f"DOL official weekly claims fetched (week={dol_claims['initial_week_ending']}, "
                    f"ICSA={dol_claims['initial_claims_k']:.1f}K)."
                ),
            }
        h41_raw = safe_res(f_h41, {"WALCL": [], "WTREGEN": [], "WRESBAL": [], "WLCFLPCL": []}, "Fed_H41")
        fed_releases, fed_rss_status = safe_res(f_rss, ([], "unavailable"), "Fed_RSS")
        fed_speakers_doc = safe_res(
            f_speakers,
            {
                "stance_scoring_status": "deprecated_factual_only",
                "meta": {
                    "schema_version": "2.2",
                    "generated_at": GENERATED_AT,
                    "as_of_date": TODAY_UTC.isoformat(),
                    "sources": ["Federal Reserve"],
                    "window_months": 18,
                    "boundary": BOUNDARY_NOTE,
                },
                "methodology": "官方讲话源暂不可达。",
                "summary": {
                    "stance_scoring_status": "deprecated_factual_only",
                    "total_speeches": 0,
                    "active_total_speeches": 0,
                    "policy_speeches": 0,
                    "active_speeches_last_90d": 0,
                    "active_policy_speeches_last_90d": 0,
                    "latest_active_speech_date": None,
                    "officials_count": 0,
                    "total_archived_officials_count": 0,
                    "active_officials_count": 0,
                    "former_officials_count": 0,
                    "stale_active_officials_count": 0,
                    "hawkish_officials": None,
                    "neutral_officials": None,
                    "dovish_officials": None,
                    "avg_stance_score": None,
                    "weighted_stance_score": None,
                    "core_trio_score": None,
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
    fallback_series_reasons: dict[str, str] = {}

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
            if has_fred:
                fallback_series_reasons[series_key or fred_id] = f"FRED {fred_id} 暂未返回，自动切换官方备用源 {fallback_source}"
            if isinstance(fallback_pts[0], dict):
                return fallback_pts, fallback_source, fallback_code  # type: ignore[return-value]
            return dedupe_sort_points(fallback_pts, HISTORY_CUTOFF_5Y), fallback_source, fallback_code  # type: ignore[arg-type]
        # No-Downgrade protection: when FRED_API_KEY is absent locally, preserve existing non-empty official cache
        cached = prev_v2_series.get(series_key or fred_id) or prev_v2_series.get(fred_id)
        if cached and cached.get("history"):
            # Guard against reusing obsolete MEDCPIM158SFRBCLE (1M SAAR) cache when switched to MEDCPIM159SFRBCLE (12M YoY)
            if fred_id == "MEDCPIM159SFRBCLE" and cached.get("source_series") == "MEDCPIM158SFRBCLE":
                cached = None
        if cached and cached.get("history"):
            cache_id = str(cached.get("id") or series_key or fred_id)
            if cache_id not in preserved_local_cache:
                preserved_local_cache.append(cache_id)
            return cached["history"], str(cached.get("source") or "FRED"), str(cached.get("source_series") or fred_id)
        return [], "FRED", fred_id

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
            if series_key not in preserved_local_cache:
                preserved_local_cache.append(series_key)
            return cached["history"], str(cached.get("source") or source_name), str(cached.get("source_series") or source_code)
        return [], source_name, source_code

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

    def pick_source_long(
        fred_id: str,
        fallback_pts: list[tuple[str, float]] | list[dict[str, Any]],
        fallback_source: str,
        fallback_code: str,
        series_key: str | None = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str, str, tuple[float | None, float | None, float | None]]:
        """Return (history_5y, history_20y, source, code, cached_20y_scalars)."""
        cached = prev_v2_series.get(series_key or fred_id) or prev_v2_series.get(fred_id)
        cached_20y: tuple[float | None, float | None, float | None] = (None, None, None)
        if cached and isinstance(cached.get("latest"), dict):
            clat = cached["latest"]
            if clat.get("percentile_20y") is not None:
                cached_20y = (
                    safe_float(clat.get("percentile_20y")),
                    safe_float(clat.get("zscore_20y")),
                    safe_float(clat.get("regime_sample_years")),
                )
        if fred_data.get(fred_id):
            h20 = dedupe_sort_points(fred_data[fred_id], HISTORY_CUTOFF_20Y)
            h5 = [p for p in h20 if p["date"] >= HISTORY_CUTOFF_5Y]
            if h5:
                return h5, h20, "FRED", fred_id, cached_20y
        if fallback_pts:
            if isinstance(fallback_pts[0], dict):
                h20 = fallback_pts  # type: ignore[assignment]
            else:
                h20 = dedupe_sort_points(fallback_pts, HISTORY_CUTOFF_20Y)  # type: ignore[arg-type]
            h5 = [p for p in h20 if p["date"] >= HISTORY_CUTOFF_5Y]
            if h5:
                return h5, h20, fallback_source, fallback_code, cached_20y
        if cached and cached.get("history"):
            cache_id = str(cached.get("id") or series_key or fred_id)
            if cache_id not in preserved_local_cache:
                preserved_local_cache.append(cache_id)
            return (
                cached["history"],
                cached["history"],
                str(cached.get("source") or "FRED"),
                str(cached.get("source_series") or fred_id),
                cached_20y,
            )
        return [], [], "FRED", fred_id, (None, None, None)

    dgs3mo_h, dgs3mo_src, dgs3mo_code = pick_source("DGS3MO", tr_curves.get("DGS3MO", []), "Treasury", "BC_3MONTH")
    dgs6mo_h, dgs6mo_src, dgs6mo_code = pick_source("DGS6MO", tr_curves.get("DGS6MO", []), "Treasury", "BC_6MONTH")
    dgs1_h, dgs1_src, dgs1_code = pick_source("DGS1", tr_curves.get("DGS1", []), "Treasury", "BC_1YEAR")
    dgs2_h, dgs2_src, dgs2_code = pick_source("DGS2", tr_curves.get("DGS2", []), "Treasury", "BC_2YEAR")
    dgs10_h, dgs10_src, dgs10_code = pick_source("DGS10", tr_curves.get("DGS10", []), "Treasury", "BC_10YEAR")
    t10y2y_fb_20y = compute_spread(tr_curves.get("DGS10", []), tr_curves.get("DGS2", []), HISTORY_CUTOFF_20Y)
    t10y2y_h, t10y2y_20y, t10y2y_src, t10y2y_code, t10y2y_c20 = pick_source_long(
        "T10Y2Y", t10y2y_fb_20y, "Treasury", "BC_10YEAR-BC_2YEAR"
    )
    t10y3m_fb = compute_spread(tr_curves.get("DGS10", []), tr_curves.get("DGS3MO", []))
    t10y3m_h, t10y3m_src, t10y3m_code = pick_source("T10Y3M", t10y3m_fb, "Treasury", "BC_10YEAR-BC_3MONTH")
    dfii10_h, dfii10_20y, dfii10_src, dfii10_code, dfii10_c20 = pick_source_long(
        "DFII10", tr_curves.get("DFII10", []), "Treasury", "TC_10YEAR"
    )
    t5yifr_fb = compute_t5yifr_from_treasury(
        tr_curves.get("DGS5", []),
        tr_curves.get("DGS10", []),
        tr_curves.get("DFII5", []),
        tr_curves.get("DFII10", []),
    )
    t5yifr_h, t5yifr_src, t5yifr_code = pick_source("T5YIFR", t5yifr_fb, "Treasury", "5Y5Y_BE_DERIVED")

    # Interbank money market rates & spreads: SOFR, SOFR P75/P99 dispersion, EFFR, IORB, SOFR-IORB, DGS2-EFFR, ACM_TP10
    sofr_h, sofr_src, sofr_code = pick_source("SOFR", sofr_nyfed_pts, "NYFed", "SOFR_DAILY")
    sofr_p75_h, sofr_p75_src, sofr_p75_code = pick_no_key_series("SOFR_P75", sofr_p75_pts, "NYFed", "SOFR_P75")
    sofr_p99_h, sofr_p99_src, sofr_p99_code = pick_no_key_series("SOFR_P99", sofr_p99_pts, "NYFed", "SOFR_P99")
    sofr_99_med_h, sofr_99_med_src, sofr_99_med_code = pick_no_key_series(
        "SOFR_99_MEDIAN_SPREAD", sofr_99_med_pts, "NYFed", "SOFR_P99-SOFR"
    )
    effr_h, effr_src, effr_code = pick_source("EFFR", effr_nyfed_pts, "NYFed", "EFFR_DAILY")
    iorb_h, iorb_src, iorb_code = pick_source("IORB", iorb_prates_pts, "Fed", "PRATES_RESBM_N.D")
    sofr_iorb_h = compute_spread_bps(sofr_h, iorb_h, max_b_lag_days=5)
    dgs2_effr_h = compute_spread_bps(dgs2_h, effr_h, max_b_lag_days=2)
    acm_tp10_h, acm_20y, acm_src, acm_code, acm_c20 = pick_source_long(
        "THREEFYTP10", acm_nyfed_pts, "NYFed", "ACMTP10", series_key="ACM_TP10"
    )

    # Emergency Fed liquidity facilities: NY Fed SRF daily accepted (B USD) & Discount Window Primary Credit (B USD)
    srf_h, srf_src, srf_code = pick_no_key_series(
        "SRF_USAGE", srf_nyfed_pts, "NYFed", "SRF_OVERNIGHT_REPO_ACCEPTED_B_USD"
    )
    if fred_data.get("WLCFLPCL"):
        wlcflpcl_h = dedupe_sort_points(
            convert_millions_to_billions(fred_data["WLCFLPCL"], digits=3), HISTORY_CUTOFF_5Y
        )
        wlcflpcl_src, wlcflpcl_code = "FRED", "WLCFLPCL"
    elif h41_raw.get("WLCFLPCL"):
        if has_fred:
            fallback_series_reasons["WLCFLPCL"] = "FRED WLCFLPCL 暂未返回，自动切换官方 Fed H.4.1 XML (RESPPALDP_N.WW)"
        wlcflpcl_h = dedupe_sort_points(
            convert_millions_to_billions(h41_raw["WLCFLPCL"], digits=3), HISTORY_CUTOFF_5Y
        )
        wlcflpcl_src, wlcflpcl_code = "Fed", "H.4.1_RESPPALDP_N.WW"
    else:
        cached_pcl = prev_v2_series.get("WLCFLPCL")
        if cached_pcl and cached_pcl.get("history"):
            if "WLCFLPCL" not in preserved_local_cache:
                preserved_local_cache.append("WLCFLPCL")
            wlcflpcl_h = cached_pcl["history"]
            wlcflpcl_src = str(cached_pcl.get("source") or "FRED")
            wlcflpcl_code = str(cached_pcl.get("source_series") or "WLCFLPCL")
        else:
            wlcflpcl_h, wlcflpcl_src, wlcflpcl_code = [], "FRED", "WLCFLPCL"
    wlcflpcl_status_ov = "partial" if (0 < len(wlcflpcl_h) < 12) else None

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

    # NFCI, VIX (CBOE T-1 primary, FRED fallback), HY OAS, DTWEXBGS, DXY, JP10Y, US10Y-JP10Y, SP500
    nfci_h, nfci_20y, nfci_src, nfci_code, nfci_c20 = pick_source_long("NFCI", nfci_cf_pts, "Fed", "CHICAGO_FED_NFCI")
    if vix_cboe_pts:
        vix_h = dedupe_sort_points(vix_cboe_pts, HISTORY_CUTOFF_5Y)
        vix_src, vix_code = "CBOE", "VIX_CLOSE"
    else:
        vix_h, vix_src, vix_code = pick_source("VIXCLS", [], "FRED", "VIXCLS")
        if vix_h and vix_src == "FRED":
            fallback_series_reasons["VIXCLS"] = "CBOE VIX_History.csv 暂未返回，自动降级使用 FRED VIXCLS"
    hy_h, hy_20y, hy_src, hy_code, hy_c20 = pick_source_long("BAMLH0A0HYM2", [], "FRED", "BAMLH0A0HYM2")
    dxy_h, dxy_src, dxy_code = pick_source("DTWEXBGS", [], "FRED", "DTWEXBGS")
    dxy_ice_h, dxy_ice_src, dxy_ice_code = pick_no_key_series(
        "DXY", yahoo_desk_raw.get("DX-Y.NYB", []), "Yahoo", "DX-Y.NYB"
    )
    jp10y_h, jp10y_src, jp10y_code = pick_no_key_series("JP10Y", mof_jp10y_pts, "MOF", "JGB_10Y")
    us10y_pts_for_jp = [(p["date"], p["value"]) for p in dgs10_h]
    jp10y_pts_for_sp = [(p["date"], p["value"]) for p in jp10y_h]
    us10_jp10_live = compute_spread(us10y_pts_for_jp, jp10y_pts_for_sp, HISTORY_CUTOFF_5Y)
    us10_jp10_h, us10_jp10_src, us10_jp10_code = pick_no_key_series(
        "US10Y_JP10Y_SPREAD", us10_jp10_live, "MOF", "DGS10-JP10Y"
    )
    sp500_h, sp500_src, sp500_code = pick_source("SP500", [], "FRED", "SP500")

    # Post-RRP LCLoR Reserve Ratios (Primary: WRESBAL / TLAACBW027SBOG; Secondary: WRESBAL / Nominal GDP)
    bank_assets_pts = (
        dedupe_sort_points(fred_data["TLAACBW027SBOG"], HISTORY_CUTOFF_6Y)
        if fred_data.get("TLAACBW027SBOG")
        else []
    )
    res_bank_assets_h = compute_reserves_ratio_series(
        wresbal_h,
        bank_assets_pts,
        label="RESERVES_BANK_ASSETS_RATIO",
        min_bound_pct=5.0,
        max_bound_pct=30.0,
        max_denom_lag_days=21,
    )
    if not res_bank_assets_h:
        cached_rba = prev_v2_series.get("RESERVES_BANK_ASSETS_RATIO")
        if cached_rba and cached_rba.get("history"):
            if "RESERVES_BANK_ASSETS_RATIO" not in preserved_local_cache:
                preserved_local_cache.append("RESERVES_BANK_ASSETS_RATIO")
            res_bank_assets_h = cached_rba["history"]
            rba_src = str(cached_rba.get("source") or "FRED")
            rba_code = str(cached_rba.get("source_series") or "WRESBAL/TLAACBW027SBOG")
        else:
            rba_src, rba_code = "FRED", "WRESBAL/TLAACBW027SBOG"
    else:
        rba_src, rba_code = ("FRED" if wres_src == "FRED" else "Fed"), "WRESBAL/TLAACBW027SBOG"

    # Nominal GDP (FRED GDP in B USD, or BEA NIPA A191RC in M USD -> normalized to B USD)
    q_end_map = {"Q1": "03-31", "Q2": "06-30", "Q3": "09-30", "Q4": "12-31"}
    bea_nom_gdp_pts: list[tuple[str, float]] = []
    for per, val in bea_raw.get("A191RC", {}).items():
        m_q = re.match(r"^(\d{4})(Q[1-4])$", per)
        if m_q and val > 0:
            bea_nom_gdp_pts.append((f"{m_q.group(1)}-{q_end_map[m_q.group(2)]}", val))
    if fred_data.get("GDP"):
        nom_gdp_h = dedupe_sort_points(fred_data["GDP"], HISTORY_CUTOFF_6Y)
        rgdp_src, rgdp_code = ("FRED" if wres_src == "FRED" else "Fed"), "WRESBAL/GDP"
    elif bea_nom_gdp_pts:
        nom_gdp_h = dedupe_sort_points(bea_nom_gdp_pts, HISTORY_CUTOFF_6Y)
        rgdp_src, rgdp_code = ("Fed" if wres_src != "FRED" else "FRED"), "WRESBAL/BEA_A191RC"
    else:
        nom_gdp_h = []
        rgdp_src, rgdp_code = "FRED", "WRESBAL/GDP"
    res_gdp_h = compute_reserves_ratio_series(
        wresbal_h,
        nom_gdp_h,
        label="RESERVES_GDP_RATIO",
        min_bound_pct=3.0,
        max_bound_pct=25.0,
        max_denom_lag_days=240,
    )
    if not res_gdp_h:
        cached_rgdp = prev_v2_series.get("RESERVES_GDP_RATIO")
        if cached_rgdp and cached_rgdp.get("history"):
            if "RESERVES_GDP_RATIO" not in preserved_local_cache:
                preserved_local_cache.append("RESERVES_GDP_RATIO")
            res_gdp_h = cached_rgdp["history"]
            rgdp_src = str(cached_rgdp.get("source") or "FRED")
            rgdp_code = str(cached_rgdp.get("source_series") or "WRESBAL/GDP")

    # 3M AA Commercial Paper - 3M T-Bill Spread (Primary: DCPF3M; Fallback: DCPN3M; skip missing days '.')
    cp_pts_live: list[tuple[str, float]] = []
    cp_matched_id = "DCPF3M"
    if fred_data.get("DCPF3M"):
        cp_pts_live = fred_data["DCPF3M"]
        cp_matched_id = "DCPF3M"
    elif fred_data.get("DCPN3M"):
        cp_pts_live = fred_data["DCPN3M"]
        cp_matched_id = "DCPN3M"
        fallback_series_reasons["CP_TBILL_SPREAD"] = "DCPF3M 缺失，自动降级为非金融商票 DCPN3M 计算利差"
    tbill_pts_live = fred_data.get("DTB3") or tr_curves.get("DGS3MO", [])
    tbill_matched_id = "DTB3" if fred_data.get("DTB3") else "DGS3MO"
    cp_tbill_h = compute_cp_tbill_spread(cp_pts_live, tbill_pts_live, max_lag_days=3)
    cp_tbill_src = "FRED"
    cp_tbill_code = f"{cp_matched_id}-{tbill_matched_id}"
    if not cp_tbill_h:
        cached_cp = prev_v2_series.get("CP_TBILL_SPREAD")
        if cached_cp and cached_cp.get("history"):
            if "CP_TBILL_SPREAD" not in preserved_local_cache:
                preserved_local_cache.append("CP_TBILL_SPREAD")
            cp_tbill_h = cached_cp["history"]
            cp_tbill_src = str(cached_cp.get("source") or "FRED")
            cp_tbill_code = str(cached_cp.get("source_series") or "DCPF3M-DTB3")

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
            long_history=t10y2y_20y,
            cached_20y=t10y2y_c20,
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
            long_history=dfii10_20y,
            cached_20y=dfii10_c20,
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
            long_history=nfci_20y,
            cached_20y=nfci_c20,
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
            long_history=hy_20y,
            cached_20y=hy_c20,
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
        "DXY": build_series_v2(
            series_id="DXY",
            name="ICE 美元指数 (DXY)",
            en_name="ICE U.S. Dollar Index (DXY)",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="pts",
            delta_unit="pts",
            frequency="daily",
            source=dxy_ice_src,
            source_series=dxy_ice_code,
            direction_semantics="higher_is_tighter",
            description="ICE 美元指数日频收盘（对欧元/日元/英镑等六大主要货币一篮子加权，免 Key 实时追踪全球美元金融条件）。",
            thresholds=[
                {"value": 100.0, "label": "100 强弱分水岭", "tone": "neutral"},
                {"value": 105.0, "label": "105 强美元压力带", "tone": "warning"},
            ],
            history=dxy_ice_h,
            digits=2,
        ),
        "JP10Y": build_series_v2(
            series_id="JP10Y",
            name="日本 10Y 国债收益率 (JP10Y)",
            en_name="Japan 10-Year JGB Yield (MOF Official)",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="%",
            delta_unit="bps",
            delta_scale=100.0,
            frequency="daily",
            source=jp10y_src,
            source_series=jp10y_code,
            direction_semantics="higher_is_tighter",
            description="日本财务省（MOF）官方日频 10 年期日本国债（JGB）收益率，监测全球日元融资锚与套息平仓压力。",
            thresholds=[
                {"value": 1.0, "label": "1.0% 利率正常化关口", "tone": "warning"},
                {"value": 2.0, "label": "2.0% 高利率警戒", "tone": "danger"},
            ],
            history=jp10y_h,
            digits=3,
        ),
        "US10Y_JP10Y_SPREAD": build_series_v2(
            series_id="US10Y_JP10Y_SPREAD",
            name="美日 10Y 利差 (US10Y − JP10Y)",
            en_name="US 10Y minus Japan 10Y Sovereign Yield Spread",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="%",
            delta_unit="bps",
            delta_scale=100.0,
            frequency="daily",
            source=us10_jp10_src,
            source_series=us10_jp10_code,
            direction_semantics="neutral",
            description="美国 10Y 国债收益率（DGS10）减日本财务省官方 10Y 日债收益率（JP10Y），按完全相同的共同交易日严格对齐计算，监测美日套息利差与 USD/JPY 汇率传导。",
            thresholds=[
                {"value": 2.0, "label": "2.0% 套息压缩观察线", "tone": "warning"},
            ],
            history=us10_jp10_h,
            digits=2,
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
        "SOFR_P75": build_series_v2(
            series_id="SOFR_P75",
            name="SOFR 75分位利率",
            en_name="SOFR 75th Percentile Rate",
            pillar="markets",
            tier="market",
            priority="secondary",
            unit="%",
            delta_unit="bps",
            delta_scale=100.0,
            frequency="daily",
            source=sofr_p75_src,
            source_series=sofr_p75_code,
            direction_semantics="higher_is_tighter",
            description="纽约联储 SOFR 成交量加权第 75 百分位利率（percentPercentile75，%），用于观察回购市场高分位边际融资成本。",
            thresholds=[],
            history=sofr_p75_h,
            digits=2,
        ),
        "SOFR_P99": build_series_v2(
            series_id="SOFR_P99",
            name="SOFR 99分位利率",
            en_name="SOFR 99th Percentile Rate",
            pillar="markets",
            tier="market",
            priority="secondary",
            unit="%",
            delta_unit="bps",
            delta_scale=100.0,
            frequency="daily",
            source=sofr_p99_src,
            source_series=sofr_p99_code,
            direction_semantics="higher_is_stress",
            description="纽约联储 SOFR 成交量加权第 99 百分位利率（percentPercentile99，%），直接反映回购市场极端尾部高价抢钱成本。",
            thresholds=[],
            history=sofr_p99_h,
            digits=2,
        ),
        "SOFR_99_MEDIAN_SPREAD": build_series_v2(
            series_id="SOFR_99_MEDIAN_SPREAD",
            name="SOFR 99th − 中位数离散度",
            en_name="SOFR 99th Percentile minus Median Spread",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="bps",
            delta_unit="bps",
            frequency="daily",
            source=sofr_99_med_src,
            source_series=sofr_99_med_code,
            direction_semantics="higher_is_stress",
            description="纽约联储 SOFR 尾部离散度 = (percentPercentile99 - percentRate) * 100（bps）：走阔意味着季末/税期/抵押品拥堵下出现水下尾部抢钱压力。",
            thresholds=[
                {"value": 10.0, "label": "10 bps 尾部抢钱观察线", "tone": "warning"},
                {"value": 20.0, "label": "20 bps 尾部紧绷警戒线", "tone": "danger"},
            ],
            history=sofr_99_med_h,
            digits=1,
        ),
        "SRF_USAGE": build_series_v2(
            series_id="SRF_USAGE",
            name="常备回购便利 SRF 每日用量",
            en_name="NY Fed Standing Repo Facility (SRF) Daily Usage",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="B USD",
            delta_unit="B USD",
            frequency="daily",
            source=srf_src,
            source_series=srf_code,
            direction_semantics="higher_is_stress",
            description="纽约联储常备回购便利（SRF）每日注水方向隔夜回购操作实际成交总额（十亿美元，B USD）。严格过滤 operationType=='Repo' 且 term=='Overnight'（排除 Reverse Repo 逆回购与 Small Value Exercise 演练），同日多笔求和；流动性充裕日 0.000 B USD 为真实有效零成交（status='ok'）。",
            thresholds=[
                {"value": 1.0, "label": "$1B SRF 启用观察线", "tone": "warning"},
                {"value": 10.0, "label": "$10B 紧急注水警戒线", "tone": "danger"},
            ],
            history=srf_h,
            digits=3,
        ),
        "WLCFLPCL": build_series_v2(
            series_id="WLCFLPCL",
            name="贴现窗口一级信贷余额 (Primary Credit)",
            en_name="Fed Discount Window Primary Credit (WLCFLPCL)",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="B USD",
            delta_unit="B USD",
            frequency="weekly",
            source=wlcflpcl_src,
            source_series=wlcflpcl_code,
            direction_semantics="higher_is_stress",
            description="美联储 H.4.1 贴现窗口一级信贷（Loans: Primary Credit，FRED WLCFLPCL / H.4.1 RESPPALDP_N.WW）周三余额，由官方原始百万美元（M USD）除以 1000 换算为十亿美元（B USD）；飙升标志存款机构紧迫流动性求助。",
            thresholds=[
                {"value": 10.0, "label": "$10B 贴现窗口观察线", "tone": "warning"},
                {"value": 25.0, "label": "$25B 银行流动性压力警戒线", "tone": "danger"},
            ],
            history=wlcflpcl_h,
            status_override=wlcflpcl_status_ov,
            digits=3,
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
            long_history=acm_20y,
            cached_20y=acm_c20,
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
        "DGS3MO": build_series_v2(
            series_id="DGS3MO",
            name="3个月美债收益率",
            en_name="3-Month Treasury Yield",
            pillar="markets",
            tier="market",
            priority="secondary",
            unit="%",
            delta_unit="bps",
            delta_scale=100.0,
            frequency="daily",
            source=dgs3mo_src,
            source_series=dgs3mo_code,
            direction_semantics="higher_is_tighter",
            description="3个月美国国债固定期限名义收益率，用于短端远期政策路径推演与商业票据利差参照。",
            thresholds=[],
            history=dgs3mo_h,
            digits=2,
        ),
        "DGS6MO": build_series_v2(
            series_id="DGS6MO",
            name="6个月美债收益率",
            en_name="6-Month Treasury Yield",
            pillar="markets",
            tier="market",
            priority="secondary",
            unit="%",
            delta_unit="bps",
            delta_scale=100.0,
            frequency="daily",
            source=dgs6mo_src,
            source_series=dgs6mo_code,
            direction_semantics="higher_is_tighter",
            description="6个月美国国债固定期限名义收益率，用于无套利隐含远期利率 3m3m 与 6m6m 兜底计算。",
            thresholds=[],
            history=dgs6mo_h,
            digits=2,
        ),
        "DGS1": build_series_v2(
            series_id="DGS1",
            name="1年期美债收益率",
            en_name="1-Year Treasury Yield",
            pillar="markets",
            tier="market",
            priority="secondary",
            unit="%",
            delta_unit="bps",
            delta_scale=100.0,
            frequency="daily",
            source=dgs1_src,
            source_series=dgs1_code,
            direction_semantics="higher_is_tighter",
            description="1年期美国国债固定期限名义收益率，用于计算市场隐含远期利率 6m6m 与 1y1y。",
            thresholds=[],
            history=dgs1_h,
            digits=2,
        ),
        "RESERVES_BANK_ASSETS_RATIO": build_series_v2(
            series_id="RESERVES_BANK_ASSETS_RATIO",
            name="银行准备金 / 商业银行总资产 (LCLoR 主比率)",
            en_name="Bank Reserves to Commercial Bank Total Assets Ratio",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="%",
            delta_unit="pp",
            frequency="weekly",
            source=rba_src,
            source_series=rba_code,
            direction_semantics="higher_is_stronger",
            description="周频商业银行准备金（WRESBAL）除以全部商业银行总资产（TLAACBW027SBOG），衡量后 RRP 时代银行资产负债表充裕准备金安全垫（12% 下限红线 / 13% 警戒带）" + ("" if res_bank_assets_h else "（需要配置 FRED_API_KEY）"),
            thresholds=[
                {"value": 13.0, "label": "13.0% 充裕准备金警戒带", "tone": "warning"},
                {"value": 12.0, "label": "12.0% LCLoR 下限红线", "tone": "danger"},
            ],
            history=res_bank_assets_h,
            digits=2,
        ),
        "RESERVES_GDP_RATIO": build_series_v2(
            series_id="RESERVES_GDP_RATIO",
            name="银行准备金 / 名义 GDP (LCLoR 宏观参考)",
            en_name="Bank Reserves to Nominal GDP Ratio",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="%",
            delta_unit="pp",
            frequency="weekly",
            source=rgdp_src,
            source_series=rgdp_code,
            direction_semantics="higher_is_stronger",
            description="周频商业银行准备金（WRESBAL）相对季频名义 GDP 前向对齐比率（10% 纽约联储 LCLoR 下限红线 / 11% 警戒带）。",
            thresholds=[
                {"value": 11.0, "label": "11.0% LCLoR 警戒带", "tone": "warning"},
                {"value": 10.0, "label": "10.0% LCLoR 下限红线", "tone": "danger"},
            ],
            history=res_gdp_h,
            digits=2,
        ),
        "CP_TBILL_SPREAD": build_series_v2(
            series_id="CP_TBILL_SPREAD",
            name="3M AA 商票 − 国库券融资利差",
            en_name="3-Month AA Commercial Paper minus 3-Month T-Bill Spread",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="bps",
            delta_unit="bps",
            frequency="daily",
            source=cp_tbill_src,
            source_series=cp_tbill_code,
            direction_semantics="higher_is_stress",
            description="3个月 AA 金融商业票据（DCPF3M，兜底非金融 DCPN3M）减 3 个月国库券（DTB3）利差（bps），跳过官方缺失日对齐，监测企业短期美元批发融资压力" + ("" if cp_tbill_h else "（需要配置 FRED_API_KEY）"),
            thresholds=[
                {"value": 25.0, "label": "25 bps 融资观察线", "tone": "warning"},
                {"value": 50.0, "label": "50 bps 商票紧绷红线", "tone": "danger"},
            ],
            history=cp_tbill_h,
            digits=1,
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
        "auction_tail_wi_status": "unavailable",
        "auction_tail_wi_note": AUCTION_TAIL_UNAVAILABLE_NOTE,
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
        if not h_yoy and prev_v2_series.get(series_id):
            c_inf = prev_v2_series[series_id]
            h_yoy = c_inf.get("history") or []
            h_mom = c_inf.get("history_mom") or []
            h_3m = c_inf.get("history_3m_ann") or []
            c_6m = (c_inf.get("latest") or {}).get("ann_6m")
            if c_6m is not None and h_yoy:
                h_6m = [{"date": h_yoy[-1]["date"], "value": c_6m}]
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

    pce_ym, pce_src, pce_code = select_freshest_monthly_ym(
        bea_monthly_to_ym("DPCERG"), fred_monthly_to_ym("PCEPI"), "DPCERG", "PCEPI"
    )
    pce_core_ym, pce_core_src, pce_core_code = select_freshest_monthly_ym(
        bea_monthly_to_ym("DPCCRG"), fred_monthly_to_ym("PCEPILFE"), "DPCCRG", "PCEPILFE"
    )

    pce_rates = monthly_index_to_rates(pce_ym, None, HISTORY_CUTOFF_5Y)
    pce_core_rates = monthly_index_to_rates(pce_core_ym, None, HISTORY_CUTOFF_5Y)
    supercore_rates = monthly_index_to_rates(bea_monthly_to_ym("IA001260"), None, HISTORY_CUTOFF_5Y)

    # Preserve unrounded official BEA rates per YYYY-MM for exact Decimal(ROUND_HALF_UP) surprise calculation
    pce_exact_by_ym: dict[str, dict[str, float | None]] = {}
    for pt in pce_rates.get("history_yoy") or []:
        pce_exact_by_ym.setdefault(pt["date"][:7], {})["headline_yoy"] = pt["value"]
    for pt in pce_rates.get("history_mom") or []:
        pce_exact_by_ym.setdefault(pt["date"][:7], {})["headline_mom"] = pt["value"]
    for pt in pce_core_rates.get("history_yoy") or []:
        pce_exact_by_ym.setdefault(pt["date"][:7], {})["core_yoy"] = pt["value"]
    for pt in pce_core_rates.get("history_mom") or []:
        pce_exact_by_ym.setdefault(pt["date"][:7], {})["core_mom"] = pt["value"]

    # Preserve authoritative consensus only when period matches legacy JSON
    pce_leg_per = legacy_pce.get("period")
    pce_latest_ym = pce_rates["history_yoy"][-1]["date"][:7] if pce_rates["history_yoy"] else None
    pce_cons = legacy_pce.get("headline", {}).get("yoy", {}).get("expected") if pce_latest_ym == pce_leg_per else None
    pce_core_cons = legacy_pce.get("headline", {}).get("core", {}).get("yoyExpected") if pce_latest_ym == pce_leg_per else None

    med_cpi_h, med_cpi_src, med_cpi_code = pick_source(
        "MEDCPIM159SFRBCLE", med_cpi_pts, "Fed", "CLEVELAND_FED_MEDIAN_CPI", series_key="MEDIAN_CPI"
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
            source=pce_core_src,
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

    # Short-term vs Long-term Inflation Expectations Slope (v4.4: same-measure P-measure Cleveland 2Y - 5Y5Y)
    expinf1_h, expinf1_src, expinf1_code = pick_source("EXPINF1YR", [], "FRED", "EXPINF1YR")
    expinf2_h, expinf2_src, expinf2_code = pick_source("EXPINF2YR", [], "FRED", "EXPINF2YR")
    t5yie_fb = compute_t5yie_from_treasury(tr_curves.get("DGS5", []), tr_curves.get("DFII5", []))
    t5yie_h, t5yie_src, t5yie_code = pick_source("T5YIE", t5yie_fb, "Treasury", "BC_5YEAR-TC_5YEAR")

    # Fetch EXPINF5YR & EXPINF10YR strictly as in-memory intermediate inputs (never exposed in inflation.json.series)
    expinf5_pts = fred_data.get("EXPINF5YR") or []
    expinf10_pts = fred_data.get("EXPINF10YR") or []
    if not expinf5_pts:
        try:
            expinf5_pts = fetch_fred_csv_series("EXPINF5YR", HISTORY_CUTOFF_5Y, timeout=8)
        except Exception:
            expinf5_pts = []
    if not expinf10_pts:
        try:
            expinf10_pts = fetch_fred_csv_series("EXPINF10YR", HISTORY_CUTOFF_5Y, timeout=8)
        except Exception:
            expinf10_pts = []
    expinf_5y5y_h = compute_cleveland_5y5y(expinf5_pts, expinf10_pts)
    infl_slope_h = compute_infl_exp_slope(expinf2_h, expinf_5y5y_h) if expinf_5y5y_h else []
    infl_slope_src = "FRED" if (expinf2_src == "FRED" or expinf_5y5y_h) else expinf2_src
    if not infl_slope_h:
        cached_slope = prev_v2_series.get("INFL_EXP_SLOPE_2Y_5Y5Y")
        if (
            cached_slope
            and cached_slope.get("history")
            and cached_slope.get("source_series") == "EXPINF2YR-EXPINF5Y5Y"
        ):
            if "INFL_EXP_SLOPE_2Y_5Y5Y" not in preserved_local_cache:
                preserved_local_cache.append("INFL_EXP_SLOPE_2Y_5Y5Y")
            infl_slope_h = cached_slope["history"]
            infl_slope_src = str(cached_slope.get("source") or "FRED")

    inflation_series["EXPINF1YR"] = build_series_v2(
        series_id="EXPINF1YR",
        name="克利夫兰联储 1Y 预期通胀",
        en_name="Cleveland Fed 1-Year Expected Inflation",
        pillar="inflation",
        tier="market",
        priority="primary",
        unit="%",
        delta_unit="pp",
        frequency="monthly",
        source=expinf1_src,
        source_series=expinf1_code,
        direction_semantics="higher_is_hotter",
        description="克利夫兰联储综合国债收益率、通胀掉期与调查数据估算的未来 1 年预期通胀率" + ("" if expinf1_h else "（需要配置 FRED_API_KEY）"),
        thresholds=[
            {"value": 2.0, "label": "2.0% 目标锚", "tone": "target"},
            {"value": 3.0, "label": "3.0% 短期通胀冲击带", "tone": "warning"},
        ],
        history=expinf1_h,
        digits=2,
    )
    inflation_series["EXPINF2YR"] = build_series_v2(
        series_id="EXPINF2YR",
        name="克利夫兰联储 2Y 预期通胀",
        en_name="Cleveland Fed 2-Year Expected Inflation",
        pillar="inflation",
        tier="market",
        priority="primary",
        unit="%",
        delta_unit="pp",
        frequency="monthly",
        source=expinf2_src,
        source_series=expinf2_code,
        direction_semantics="higher_is_hotter",
        description="克利夫兰联储模型估算的未来 2 年预期通胀率，用于与 5Y5Y 远期锚对比测算短端冲击斜率" + ("" if expinf2_h else "（需要配置 FRED_API_KEY）"),
        thresholds=[{"value": 2.0, "label": "2.0% 目标锚", "tone": "target"}],
        history=expinf2_h,
        digits=2,
    )
    inflation_series["T5YIE"] = build_series_v2(
        series_id="T5YIE",
        name="5年期盈亏平衡通胀预期 (5Y Breakeven)",
        en_name="5-Year Breakeven Inflation Rate",
        pillar="inflation",
        tier="market",
        priority="primary",
        unit="%",
        delta_unit="pp",
        frequency="daily",
        source=t5yie_src,
        source_series=t5yie_code,
        direction_semantics="higher_is_hotter",
        description="5年期名义美债减 5年期 TIPS 实际收益率（5Y Breakeven），日频实时定价中期通胀预期。",
        thresholds=[
            {"value": 2.0, "label": "2.0% 目标锚", "tone": "target"},
            {"value": 2.5, "label": "2.5% 偏热警戒", "tone": "warning"},
        ],
        history=t5yie_h,
        digits=2,
    )
    inflation_series["INFL_EXP_SLOPE_2Y_5Y5Y"] = build_series_v2(
        series_id="INFL_EXP_SLOPE_2Y_5Y5Y",
        name="短端 vs 远端通胀预期斜率 (2Y − 5Y5Y)",
        en_name="Short-End vs Forward Inflation Expectation Slope (2Y - 5Y5Y)",
        pillar="inflation",
        tier="market",
        priority="primary",
        unit="pp",
        delta_unit="pp",
        frequency="monthly",
        source=infl_slope_src,
        source_series="EXPINF2YR-EXPINF5Y5Y",
        direction_semantics="neutral",
        description="同源克利夫兰联储模型 2Y 预期通胀减去推导的 5Y5Y 远期预期通胀（pp，物理测度，已剔除 TIPS 流动性溢价差）：正值代表短期油价/关税冲击高于长期锚，负值代表长期锚偏高" + ("" if infl_slope_h else "（需要配置 FRED_API_KEY）"),
        thresholds=[{"value": 0.0, "label": "0.00pp 期限平水线", "tone": "neutral"}],
        history=infl_slope_h,
        digits=2,
    )

    # Build hierarchical cpi_breakdown from live BLS + legacy notes
    legacy_cpi_notes = {
        b.get("seriesId"): b.get("note", "") for b in legacy_cpi.get("breakdown", []) if b.get("seriesId")
    }

    def round_hist(pts: list[dict[str, Any]], digits: int = 2) -> list[dict[str, Any]]:
        return [{"date": p["date"], "value": clean_zero(p["value"], digits)} for p in pts]

    # Index previous breakdown nodes by id for per-node No-Downgrade preservation (e.g. BLS v1 chunk throttling)
    prev_bd_nodes: dict[str, dict[str, Any]] = {}

    def _index_prev_nodes(obj: Any) -> None:
        if isinstance(obj, dict):
            nid = obj.get("id")
            if isinstance(nid, str) and obj.get("history"):
                prev_bd_nodes[nid] = obj
            for ch in obj.get("children") or []:
                _index_prev_nodes(ch)

    if isinstance(prev_v2_inflation.get("cpi_breakdown"), dict):
        _index_prev_nodes(prev_v2_inflation["cpi_breakdown"].get("tree"))
    if isinstance(prev_v2_inflation.get("pce_breakdown"), dict):
        _index_prev_nodes(prev_v2_inflation["pce_breakdown"].get("supercore"))
        for it in prev_v2_inflation["pce_breakdown"].get("items") or []:
            _index_prev_nodes(it)
    if isinstance(prev_v2_inflation.get("ppi_breakdown"), dict):
        _index_prev_nodes(prev_v2_inflation["ppi_breakdown"].get("core_bls"))
        _index_prev_nodes(prev_v2_inflation["ppi_breakdown"].get("core_wallstreet"))
        for it in prev_v2_inflation["ppi_breakdown"].get("items") or []:
            _index_prev_nodes(it)

    def _preserve_bd_node(node: dict[str, Any]) -> dict[str, Any]:
        if node.get("history"):
            return node
        prev_n = prev_bd_nodes.get(str(node.get("id") or ""))
        if not prev_n:
            return node
        for k in ("mom", "yoy", "ann_3m", "value", "history", "history_mom", "history_3m_ann"):
            if k in prev_n and (node.get(k) is None or node.get(k) == []):
                node[k] = prev_n[k]
        return node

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
        return _preserve_bd_node(
            {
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
        )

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

    if not cpi_breakdown["tree"].get("history") and isinstance(prev_v2_inflation.get("cpi_breakdown"), dict):
        if (prev_v2_inflation["cpi_breakdown"].get("tree") or {}).get("history"):
            cpi_breakdown = prev_v2_inflation["cpi_breakdown"]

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
        return _preserve_bd_node(
            {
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
        )

    pce_rel_date_live = (
        str((bea_releases.get("pce") or {}).get(pce_latest_ym, {}).get("pub_utc") or "")[:10]
        if pce_latest_ym
        else ""
    )
    pce_breakdown = {
        "period": pce_latest_ym or legacy_pce.get("period"),
        "released_at": pce_rel_date_live or legacy_pce.get("releasedAt"),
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
        return _preserve_bd_node(
            {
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
        )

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
        "core_wallstreet": _preserve_bd_node(
            {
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
            }
        ),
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

    if not ppi_breakdown["core_bls"].get("history") and isinstance(prev_v2_inflation.get("ppi_breakdown"), dict):
        if (prev_v2_inflation["ppi_breakdown"].get("core_bls") or {}).get("history"):
            ppi_breakdown = prev_v2_inflation["ppi_breakdown"]

    # -----------------------------------------------------------------------
    # 3. Build Labor Series (7 exact keys) + Breakdowns
    # -----------------------------------------------------------------------
    # NFP monthly net change (Thousands) from CES0000000001 (with No-Downgrade cache if BLS throttles)
    nfp_lvl = bls_to_ym_map(bls_raw.get("CES0000000001", {}))
    nfp_chg_pts: list[tuple[str, float]] = []
    for yr, mo in sorted(nfp_lvl.keys()):
        prev_ym = (yr - 1, 12) if mo == 1 else (yr, mo - 1)
        if prev_ym in nfp_lvl:
            d = f"{yr:04d}-{mo:02d}-01"
            nfp_chg_pts.append((d, round(nfp_lvl[(yr, mo)] - nfp_lvl[prev_ym], 1)))
    nfp_hist = dedupe_sort_points(nfp_chg_pts, HISTORY_CUTOFF_5Y)
    if not nfp_hist and prev_v2_series.get("NFP_PAYROLLS"):
        nfp_hist = prev_v2_series["NFP_PAYROLLS"].get("history") or []

    # UNRATE from LNS14000000 (merge 2006..current BLS + FRED UNRATE for 20Y structural stats)
    unrate_ym_20y: dict[tuple[int, int], float] = {}
    for raw_u in (bls_u_extra, bls_raw.get("LNS14000000", {})):
        unrate_ym_20y.update(bls_to_ym_map(raw_u))
    unrate_ym = bls_to_ym_map(bls_raw.get("LNS14000000", {}))
    unrate_bls_pts_20y = [(f"{yr:04d}-{mo:02d}-01", v) for (yr, mo), v in unrate_ym_20y.items()]
    unrate_hist, unrate_20y, unrate_src, unrate_code, unrate_c20 = pick_source_long(
        "UNRATE", unrate_bls_pts_20y, "BLS", "LNS14000000"
    )

    # AHE YoY from CES0500000003 (with No-Downgrade cache if BLS throttles)
    ahe_rates = monthly_index_to_rates(bls_to_ym_map(bls_raw.get("CES0500000003", {})), None, HISTORY_CUTOFF_5Y)
    if not ahe_rates["history_yoy"] and prev_v2_series.get("AHE_YOY"):
        c_ahe = prev_v2_series["AHE_YOY"]
        ahe_rates["history_yoy"] = c_ahe.get("history") or []
        ahe_rates["history_mom"] = c_ahe.get("history_mom") or []
        ahe_rates["history_3m_ann"] = c_ahe.get("history_3m_ann") or []
        c_ahe_6m = (c_ahe.get("latest") or {}).get("ann_6m")
        if c_ahe_6m is not None and ahe_rates["history_yoy"]:
            ahe_rates["history_6m_ann"] = [{"date": ahe_rates["history_yoy"][-1]["date"], "value": c_ahe_6m}]

    # JOLTS from FRED or BLS JTS000000000000000JOL
    jolts_bls_ym = bls_to_ym_map(bls_raw.get("JTS000000000000000JOL", {}))
    jolts_bls_pts = [(f"{yr:04d}-{mo:02d}-01", v) for (yr, mo), v in jolts_bls_ym.items()]
    jolts_h, jolts_src, jolts_code = pick_source("JTSJOL", jolts_bls_pts, "BLS", "JTS000000000000000JOL")

    # SAHMREALTIME: FRED primary, exact derivation from BLS UNRATE fallback
    sahm_fb = compute_sahm_rule(unrate_ym, HISTORY_CUTOFF_5Y)
    sahm_h, sahm_src, sahm_code = pick_source("SAHMREALTIME", sahm_fb, "BLS", "SAHM_FROM_LNS14000000")

    # ICSA & CCSA: FRED 5Y base + official DOL zero-delay weekly release merge
    icsa_h_raw, icsa_src, icsa_code = pick_source("ICSA", [], "FRED", "ICSA")
    ccsa_h_raw, ccsa_src, ccsa_code = pick_source("CCSA", [], "FRED", "CCSA")
    icsa_h = merge_weekly_dol_point(
        icsa_h_raw,
        (dol_claims or {}).get("initial_week_ending"),
        (dol_claims or {}).get("initial_claims_k"),
        raw_threshold=10_000.0,
        digits=1,
    )
    ccsa_h = merge_weekly_dol_point(
        ccsa_h_raw,
        (dol_claims or {}).get("continued_week_ending"),
        (dol_claims or {}).get("continued_claims_k"),
        raw_threshold=50_000.0,
        digits=0,
    )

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
    if not eci_yoy_hist and prev_v2_series.get("ECI_YOY"):
        c_eci = prev_v2_series["ECI_YOY"]
        eci_yoy_hist = c_eci.get("history") or []
        eci_qoq_hist = c_eci.get("history_mom") or []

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
            source=unrate_src,
            source_series=unrate_code,
            direction_semantics="higher_is_stress",
            description="BLS官方季调U-3失业率。",
            thresholds=[{"value": 4.5, "label": "4.5% 就业降温警戒", "tone": "warning"}],
            history=unrate_hist,
            long_history=unrate_20y,
            cached_20y=unrate_c20,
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
    q_to_m = {"Q1": "01", "Q2": "04", "Q3": "07", "Q4": "10"}
    for per, val in bea_raw.get("A191RL", {}).items():
        m = re.match(r"^(\d{4})(Q[1-4])$", per)
        if m:
            gdp_q_pts.append((f"{m.group(1)}-{q_to_m[m.group(2)]}-01", val))
    gdp_hist, gdp_src, gdp_code = select_freshest_quarterly_pts(
        gdp_q_pts,
        fred_data.get("A191RL1Q225SBEA") or [],
        bea_gdp_releases=bea_releases.get("gdp") or {},
        cutoff=HISTORY_CUTOFF_5Y,
    )
    if not gdp_hist:
        gdp_hist, gdp_src, gdp_code = pick_source("A191RL1Q225SBEA", gdp_q_pts, "BEA", "A191RL")

    gdpnow_h, gdpnow_src, gdpnow_code = pick_source("GDPNOW", [], "FRED", "GDPNOW")
    indpro_h, indpro_src, indpro_code = pick_source("INDPRO", [], "FRED", "INDPRO")
    indpro_ym_src = fred_monthly_to_ym("INDPRO") or {
        (int(p["date"][:4]), int(p["date"][5:7])): float(p["value"])
        for p in indpro_h
        if p.get("date") and isinstance(p.get("value"), (int, float))
    }
    indpro_rates = monthly_index_to_rates(indpro_ym_src, None, HISTORY_CUTOFF_5Y) if indpro_ym_src else {
        "history_yoy": [], "history_3m_ann": []
    }
    indpro_yoy_val = indpro_rates["history_yoy"][-1]["value"] if indpro_rates["history_yoy"] else None
    indpro_3m_val = indpro_rates["history_3m_ann"][-1]["value"] if indpro_rates["history_3m_ann"] else None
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

    gdpnow_q_lbl = (
        f"{format_quarter_label(gdpnow_h[-1]['date'])} 实时预测"
        if gdpnow_h and format_quarter_label(gdpnow_h[-1]["date"])
        else None
    )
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
            frequency="quarterly_nowcast",
            source=gdpnow_src,
            source_series=gdpnow_code,
            direction_semantics="higher_is_stronger",
            description="亚特兰大联储当季实际GDP折年增速实时模型跟踪" + ("" if gdpnow_h else "（需要配置 FRED_API_KEY）"),
            thresholds=[{"value": 2.0, "label": "2.0% 潜在增速参考", "tone": "neutral"}],
            history=gdpnow_h,
            period_label=gdpnow_q_lbl,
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
            yoy=indpro_yoy_val,
            ann_3m=indpro_3m_val,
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

    gdp_latest_q = format_quarter_label(growth_series["GDP_REAL_QOQ_SAAR"]["latest"]["date"])
    gdp_live_rel_date = ""
    if gdp_latest_q:
        for stg in ("third", "second", "advance"):
            rel_d = str(((bea_releases.get("gdp") or {}).get((gdp_latest_q, stg)) or {}).get("pub_utc") or "")[:10]
            if rel_d:
                gdp_live_rel_date = rel_d
                break
    gdp_components = {
        "priority": "secondary",
        "period": gdp_latest_q or legacy_gdp.get("period"),
        "released_at": gdp_live_rel_date or legacy_gdp.get("releasedAt"),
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
    smh_pts_live = yahoo_desk_raw.get("SMH", [])
    smh_h, smh_src, smh_code = pick_no_key_series("SMH", smh_pts_live, "Yahoo", "SMH")
    smh_spy_live = compute_ratio_series(
        smh_pts_live, yahoo_desk_raw.get("SPY", []), scale=1.0, digits=4
    )
    smh_spy_h, smh_spy_src, smh_spy_code = pick_no_key_series("SMH_SPY_RATIO", smh_spy_live, "Yahoo", "SMH/SPY")
    smh_rv20_live = compute_rolling_realized_vol(smh_pts_live, window=20, digits=2, min_date=HISTORY_CUTOFF_5Y)
    smh_rv20_h, smh_rv20_src, smh_rv20_code = pick_no_key_series("SMH_RV_20D", smh_rv20_live, "Yahoo", "SMH_RV_20D")

    # Cross-asset FRED series (with 20Y structural stats on BAMLC0A0CM)
    dexjpus_h, dexjpus_src, dexjpus_code = pick_source("DEXJPUS", [], "FRED", "DEXJPUS")
    ig_oas_h, ig_oas_20y, ig_oas_src, ig_oas_code, ig_oas_c20 = pick_source_long("BAMLC0A0CM", [], "FRED", "BAMLC0A0CM")

    # Update CBOE_VolSurface & Yahoo_CrossAsset_MOVE status accurately
    cboe_ok_cnt = sum(1 for arr in (vix9d_h, vix3m_h, vvix_h, skew_h) if arr)
    source_status["CBOE_VolSurface"] = {
        "status": "ok" if cboe_ok_cnt == 4 else ("partial" if cboe_ok_cnt > 0 else "unavailable"),
        "note": f"CBOE Vol Surface fetched {cboe_ok_cnt}/4 series (VIX9D/VIX3M/VVIX/SKEW).",
    }
    yh_ok_cnt = sum(1 for arr in (move_h, dxy_ice_h, iwm_spy_h, rsp_spy_h, cu_au_h, smh_h, smh_spy_h, smh_rv20_h) if arr)
    source_status["Yahoo_CrossAsset_MOVE"] = {
        "status": "ok" if yh_ok_cnt == 8 else ("partial" if yh_ok_cnt > 0 else "unavailable"),
        "note": f"Yahoo Finance fetched {yh_ok_cnt}/8 series (MOVE, DXY, IWM/SPY, RSP/SPY, Copper/Gold, SMH, SMH/SPY, SMH 20D RV).",
    }

    # Build vol_curve_snapshot: strictly align on latest exact common trading date across VIX9D, VIXCLS, VIX3M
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
            "aligned_date": snap_date,
            "value": round(vix9d_map[snap_date], 2) if snap_date else (round(vix9d_h[-1]["value"], 2) if vix9d_h else None),
        },
        {
            "tenor": "30D",
            "label": "VIX (30日)",
            "series_id": "VIXCLS",
            "date": snap_date or (vix_h[-1]["date"] if vix_h else None),
            "aligned_date": snap_date,
            "value": round(vix30_map[snap_date], 2) if snap_date else (round(vix_h[-1]["value"], 2) if vix_h else None),
        },
        {
            "tenor": "3M",
            "label": "VIX3M (3月)",
            "series_id": "VIX3M",
            "date": snap_date or (vix3m_h[-1]["date"] if vix3m_h else None),
            "aligned_date": snap_date,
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
            cached_cot = dict(prev_cot_by_code[code])
            c_hist = cached_cot.get("history") or []
            if c_hist:
                if cached_cot.get("lev_pct_oi_percentile_3y") is None:
                    cached_cot["lev_pct_oi_percentile_3y"] = _cot_percentile_3y(
                        [(p["date"], float(p["lev_net_pct_oi"])) for p in c_hist if p.get("lev_net_pct_oi") is not None]
                    )
                if cached_cot.get("asset_mgr_pct_oi_percentile_3y") is None:
                    cached_cot["asset_mgr_pct_oi_percentile_3y"] = _cot_percentile_3y(
                        [(p["date"], float(p["asset_mgr_net_pct_oi"])) for p in c_hist if p.get("asset_mgr_net_pct_oi") is not None]
                    )
            cot_positioning.append(cached_cot)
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
                    "lev_pct_oi_percentile_3y": None,
                    "asset_mgr_net": None,
                    "asset_mgr_net_pct_oi": None,
                    "asset_mgr_delta_1w": None,
                    "asset_mgr_percentile_3y": None,
                    "asset_mgr_pct_oi_percentile_3y": None,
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
        "SMH": build_series_v2(
            series_id="SMH",
            name="半导体 ETF 现货收盘价 (SMH)",
            en_name="VanEck Semiconductor ETF Daily Close (SMH)",
            pillar="desk",
            tier="market",
            priority="secondary",
            unit="USD",
            delta_unit="USD",
            frequency="daily",
            source=smh_src,
            source_series=smh_code,
            direction_semantics="higher_is_stronger",
            description="VanEck 半导体行业 ETF（SMH）日频收盘价（USD），5Y 日频序列，作为 AI 算力与全球科技资本开支景气度的现货真钱透镜。",
            thresholds=[],
            history=smh_h,
            digits=2,
        ),
        "SMH_SPY_RATIO": build_series_v2(
            series_id="SMH_SPY_RATIO",
            name="半导体 / 大盘相对强弱比 (SMH / SPY)",
            en_name="Semiconductor / S&P 500 ETF Ratio (SMH / SPY)",
            pillar="desk",
            tier="market",
            priority="primary",
            unit="ratio",
            delta_unit="ratio",
            frequency="daily",
            source=smh_spy_src,
            source_series=smh_spy_code,
            direction_semantics="higher_is_stronger",
            description="VanEck 半导体 ETF（SMH）除以标普 500 ETF（SPY）按共同交易日严格对齐的相对强弱比，监测 AI 与半导体周期相对大盘的超额动量。",
            thresholds=[],
            history=smh_spy_h,
            digits=4,
        ),
        "SMH_RV_20D": build_series_v2(
            series_id="SMH_RV_20D",
            name="SMH 20日年化实现波动率 (20D RV)",
            en_name="SMH 20-Day Annualized Realized Volatility",
            pillar="desk",
            tier="market",
            priority="primary",
            unit="%",
            delta_unit="pp",
            frequency="daily",
            source=smh_rv20_src,
            source_series=smh_rv20_code,
            direction_semantics="higher_is_stress",
            description="SMH 滚动 20 个交易日对数收益率年化实现波动率：std(ln(P_t / P_{t-1}), ddof=1) * sqrt(252) * 100（%），与 SPY 波动率锥 20D RV 公式完全一致。",
            thresholds=[
                {"value": 30.0, "label": "30% 波动偏高观察线", "tone": "warning"},
                {"value": 45.0, "label": "45% 高波动警戒线", "tone": "danger"},
            ],
            history=smh_rv20_h,
            digits=2,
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
            long_history=ig_oas_20y,
            cached_20y=ig_oas_c20,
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
        bea_releases=bea_releases,
        dol_claims=dol_claims,
        pce_exact_by_ym=pce_exact_by_ym,
    )

    # Build Market Implied Policy Path (CME ZQ*.CBT primary w/ Clean Month rule + Treasury forward fallback)
    tr_fwds_snap, fwd_6m6m_trail = compute_treasury_implied_forwards(
        dgs3mo_h, dgs6mo_h, dgs1_h, dgs2_h, effr_h
    )
    spot_effr_val = effr_h[-1]["value"] if effr_h else fomc_mid
    market_implied_path, mkt_sep_gap_streak = build_market_implied_path(
        yahoo_zq_raw,
        tr_fwds_snap,
        fwd_6m6m_trail,
        fomc_structured,
        upgraded_schedule.get("events") or [],
        spot_effr_val,
        sr3_raw=yahoo_sr3_raw,
    )

    # All unique series across 5 pillars (markets, inflation, labor, growth, desk)
    all_unique_series: dict[str, dict[str, Any]] = {}
    for mp in (markets_series, inflation_series, labor_series, growth_series, desk_series):
        all_unique_series.update(mp)

    # Stamp accurate Per-Card Provenance Freshness across all SeriesV2 (live / cached / fallback / stale)
    cached_id_set = set(preserved_local_cache)
    for sid, s_obj in all_unique_series.items():
        lat_d = (s_obj.get("latest") or {}).get("date")
        used_cache = sid in cached_id_set
        fb_reason = fallback_series_reasons.get(sid)
        fr, fn = compute_freshness_meta(
            lat_d,
            str(s_obj.get("frequency") or "daily"),
            series_id=sid,
            used_cache=used_cache,
            used_fallback=bool(fb_reason),
            fallback_reason=fb_reason,
            status=str(s_obj.get("status") or "unavailable"),
        )
        s_obj["freshness"] = fr
        s_obj["freshness_note"] = fn

    # Build SPY 5Y Realized Volatility Cone vs Current Implied Vol (strictly same-date aligned)
    vix9d_cur_v = (desk_series["VIX9D"]["latest"] or {}).get("value")
    vix_cur_v = (markets_series["VIXCLS"]["latest"] or {}).get("value")
    vix3m_cur_v = (desk_series["VIX3M"]["latest"] or {}).get("value")
    spy_pts_live = yahoo_desk_raw.get("SPY", [])
    vol_cone_doc = compute_spy_vol_cone(
        spy_pts_live,
        vix9d_val=vix9d_cur_v,
        vix_val=vix_cur_v,
        vix3m_val=vix3m_cur_v,
        vix9d_pts=desk_series["VIX9D"].get("history") or [],
        vix_pts=markets_series["VIXCLS"].get("history") or [],
        vix3m_pts=desk_series["VIX3M"].get("history") or [],
    )
    if vol_cone_doc.get("status") != "ok" and isinstance(prev_v2_desk.get("vol_cone"), dict):
        prev_vc = prev_v2_desk["vol_cone"]
        if prev_vc.get("windows"):
            vol_cone_doc = dict(prev_vc)
            vc_fr, vc_fn = compute_freshness_meta(vol_cone_doc.get("as_of_date"), "daily", used_cache=True, status="ok")
            vol_cone_doc["freshness"] = vc_fr
            vol_cone_doc["freshness_note"] = vc_fn

    # Build EIA 5Y Seasonal Energy Inventories (Commercial Crude ex-SPR & Total Gasoline)
    prev_ei = prev_v2_inflation.get("energy_inventories") if isinstance(prev_v2_inflation.get("energy_inventories"), dict) else {}
    crude_spec = EIA_INVENTORY_SOURCES["crude_commercial"]
    gas_spec = EIA_INVENTORY_SOURCES["gasoline_total"]
    crude_inv = compute_seasonal_inventory(
        eia_crude_pts,
        code=crude_spec["code"],
        name=crude_spec["name"],
        en_name=crude_spec["en_name"],
        source_url=crude_spec["url"],
    )
    if crude_inv.get("status") != "ok" and isinstance(prev_ei.get("crude_commercial"), dict) and prev_ei["crude_commercial"].get("recent_52w"):
        crude_inv = dict(prev_ei["crude_commercial"])
        c_fr, c_fn = compute_freshness_meta(crude_inv.get("latest_date"), "weekly", used_cache=True, status="ok")
        crude_inv["freshness"] = c_fr
        crude_inv["freshness_note"] = c_fn
    gas_inv = compute_seasonal_inventory(
        eia_gas_pts,
        code=gas_spec["code"],
        name=gas_spec["name"],
        en_name=gas_spec["en_name"],
        source_url=gas_spec["url"],
    )
    if gas_inv.get("status") != "ok" and isinstance(prev_ei.get("gasoline_total"), dict) and prev_ei["gasoline_total"].get("recent_52w"):
        gas_inv = dict(prev_ei["gasoline_total"])
        g_fr, g_fn = compute_freshness_meta(gas_inv.get("latest_date"), "weekly", used_cache=True, status="ok")
        gas_inv["freshness"] = g_fr
        gas_inv["freshness_note"] = g_fn
    inv_dates = [x.get("latest_date") for x in (crude_inv, gas_inv) if x.get("latest_date")]
    inv_ok_cnt = sum(1 for x in (crude_inv, gas_inv) if x.get("status") == "ok")
    energy_inventories_doc = {
        "source": "EIA",
        "status": "ok" if inv_ok_cnt == 2 else ("partial" if inv_ok_cnt > 0 else "unavailable"),
        "updated_date": max(inv_dates) if inv_dates else None,
        "crude_commercial": crude_inv,
        "gasoline_total": gas_inv,
    }
    source_status["EIA_Crude_Stocks"] = {
        "status": "ok" if crude_inv.get("status") == "ok" else "unavailable",
        "note": f"EIA WCESTUS1 ex-SPR crude stocks latest={crude_inv.get('latest_date')} ({crude_inv.get('latest_mbbl')}M bbl, vs 5Y={crude_inv.get('vs_5y_avg_pct')}%).",
    }
    source_status["EIA_Gasoline_Stocks"] = {
        "status": "ok" if gas_inv.get("status") == "ok" else "unavailable",
        "note": f"EIA WGTSTUS1 gasoline stocks latest={gas_inv.get('latest_date')} ({gas_inv.get('latest_mbbl')}M bbl, vs 5Y={gas_inv.get('vs_5y_avg_pct')}%).",
    }

    all_dates = [
        s["latest"]["date"]
        for s in all_unique_series.values()
        if s["latest"].get("date")
    ]
    as_of_date = max(all_dates) if all_dates else TODAY_UTC.isoformat()

    # Objective Regime Quadrant, High-Frequency Inflection Pulse & 6-month Trajectory
    regime_doc = compute_regime_model(
        inflation_series, labor_series, growth_series, as_of_date, desk_series=desk_series
    )
    gr_score = regime_doc["growth_score"]
    inf_score = regime_doc["inflation_score"]

    # Cross-Dimensional Divergence Radar (5 pairs, strict bilateral extreme + >=5d persistence)
    divergences, divergence_summary = compute_divergence_radar(
        markets_series=markets_series,
        desk_series=desk_series,
        inflation_series=inflation_series,
        growth_series=growth_series,
        market_implied_path=market_implied_path,
        mkt_sep_gap_streak=mkt_sep_gap_streak,
        fed_speakers_doc=fed_speakers_doc,
        gr_score=gr_score,
        labor_series=labor_series,
        fomc_structured=fomc_structured,
        inflection_pulse=regime_doc.get("inflection_pulse"),
        today_utc=TODAY_UTC,
    )

    # Thermometers (4 fixed IDs, with TGA daily + 4w change in usd_liquidity)
    def sec_metric(label: str, s: dict[str, Any], *, signed: bool = False) -> dict[str, Any]:
        obj: dict[str, Any] = {
            "label": label,
            "value": s["latest"]["value"],
            "unit": s["unit"],
            "date": s["latest"]["date"],
        }
        if signed:
            obj["signed"] = True
        return obj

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
                sec_metric("2Y−EFFR 隐含利差", markets_series["DGS2_EFFR_SPREAD"], signed=True),
                sec_metric("ACM 10Y 期限溢价", markets_series["ACM_TP10"], signed=True),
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
                    "signed": True,
                },
                sec_metric("银行准备金 WRESBAL", markets_series["WRESBAL"]),
                sec_metric("SOFR−IORB 利差", markets_series["SOFR_IORB_SPREAD"], signed=True),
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
                sec_metric("萨姆规则指标", labor_series["SAHMREALTIME"], signed=True),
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

    # Write all v2/v4.1 JSON datasets
    overview_doc = {
        "as_of_date": as_of_date,
        "generated_at": GENERATED_AT,
        "regime": regime_doc,
        "divergences": divergences,
        "divergence_summary": divergence_summary,
        "thermometers": thermometers,
        "transmission_chain": transmission_chain,
        "next_tier1_events": next_tier1_events,
    }

    markets_doc = {
        "meta": {
            "schema_version": "2.0",
            "generated_at": GENERATED_AT,
            "as_of_date": as_of_date,
            "sources": ["FRED" if has_fred else "Treasury/NYFed/Fed/CBOE/Yahoo", "Existing"],
            "boundary": BOUNDARY_NOTE,
        },
        "fomc": fomc_structured,
        "market_implied_path": market_implied_path,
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
        "energy_inventories": energy_inventories_doc,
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
            "sources": ["CBOE", "CFTC", "DTCC", "Yahoo", "FRED" if has_fred else "Existing"],
            "boundary": BOUNDARY_NOTE,
        },
        "vol_curve_as_of": snap_date,
        "vol_curve_snapshot": vol_curve_snapshot,
        "vol_cone": vol_cone_doc,
        "cot_positioning": cot_positioning,
        "cdx_credit": cdx_credit_doc,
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

    write_json_file("markets-liquidity.json", markets_doc)
    write_json_file("desk-vol-positioning.json", desk_doc)
    write_json_file("inflation.json", inflation_doc)
    write_json_file("labor.json", labor_doc)
    write_json_file("growth.json", growth_doc)
    write_json_file("schedule.json", upgraded_schedule)
    write_json_file("fed-speakers.json", fed_speakers_doc)
    write_json_file("overview.json", overview_doc)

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
            "subfields_unavailable": [
                {
                    "path": "markets-liquidity.json#treasury_plumbing.recent_key_auctions[].tail_bps",
                    "status": "unavailable",
                    "reason": AUCTION_TAIL_UNAVAILABLE_NOTE,
                }
            ],
        },
        "api_contract": build_api_contract(DATA_DIR),
    }
    write_json_file("manifest.json", manifest_doc)
    # 2nd pass so manifest.json's own bytes field in api_contract is exact
    m_size = os.path.getsize(os.path.join(DATA_DIR, "manifest.json"))
    manifest_doc["api_contract"] = build_api_contract(DATA_DIR, manifest_bytes=m_size)
    write_json_file("manifest.json", manifest_doc)

    # Print clear summary for CLI / CI logs
    print(f"Generated v4.3 data-integrity, inflection-pulse & DXY/US-JP datasets as of {as_of_date} (FRED_API_KEY={has_fred}).")
    print(f"Coverage: total={len(all_unique_series)}, ok={ok_n}, partial={part_n}, unavailable={unav_n}")
    for sid in sorted(all_unique_series.keys()):
        s = all_unique_series[sid]
        lat = s["latest"]
        p20_s = f" | p20y={lat['percentile_20y']}% z20y={lat['zscore_20y']}" if lat.get("percentile_20y") is not None else ""
        print(
            f"  {sid:26s} | {s['status']:11s} | {s['source']:8s} | "
            f"date={str(lat['date']):10s} | val={lat['value']} {s['unit']} | n={len(s['history'])}{p20_s}"
        )
    print(
        f"Market Implied Path ({market_implied_path['source']}): "
        f"contracts={len(market_implied_path['contracts'])}, "
        f"cmp={market_implied_path['market_compare_contract']}={market_implied_path['market_compare_rate']}% "
        f"vs SEP {market_implied_path['sep_compare_horizon']}={market_implied_path['sep_compare_median']}% "
        f"-> gap={market_implied_path['market_vs_sep_gap_bps']} bps (streak>=40bp={market_implied_path['gap_streak_days']}d)"
    )
    print(
        f"Divergence Radar: triggered={divergence_summary['triggered_count']}, "
        f"mild={divergence_summary['mild_count']}, aligned={divergence_summary['aligned_count']} "
        f"-> " + ", ".join(f"{d['id']}={d['status']}" for d in divergences)
    )
    print(
        f"Prop-Desk Vol Curve Snapshot: "
        + ", ".join(f"{pt['tenor']}={pt['value']} ({pt['date']})" for pt in vol_curve_snapshot)
    )
    print(
        f"SPY Vol Cone ({vol_cone_doc.get('status')}, as_of={vol_cone_doc.get('as_of_date')}): "
        + ", ".join(
            f"{w['window']} RV={w['current_rv']} (p{w['current_rv_pct']}%, IV={w['iv']}, VRP={w['iv_minus_rv']})"
            for w in (vol_cone_doc.get("windows") or [])
        )
    )
    print(
        f"EIA 5Y Seasonal Inventories ({energy_inventories_doc.get('status')}): "
        f"Crude ex-SPR={crude_inv.get('latest_mbbl')}M bbl (vs 5Y={crude_inv.get('vs_5y_avg_pct')}% on {crude_inv.get('latest_date')}), "
        f"Gasoline={gas_inv.get('latest_mbbl')}M bbl (vs 5Y={gas_inv.get('vs_5y_avg_pct')}% on {gas_inv.get('latest_date')})"
    )
    cdx_idx = cdx_credit_doc.get("indices") or {}
    ig_c = cdx_idx.get("CDX_IG_5Y") or {}
    hy_c = cdx_idx.get("CDX_HY_5Y") or {}
    print(
        f"DTCC CFTC 5Y CDX ({cdx_credit_doc.get('status')}, as_of={cdx_credit_doc.get('as_of_date')}): "
        f"IG={ig_c.get('value')}bp (mat={ig_c.get('maturity')}, n={len(ig_c.get('history') or [])}), "
        f"HY={hy_c.get('value')}pts (mat={hy_c.get('maturity')}, n={len(hy_c.get('history') or [])})"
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
