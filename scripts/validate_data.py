#!/usr/bin/env python3
"""Validate all Macro Dashboard JSON datasets (legacy + Schema v2).

Exit code 0 on pass, non-zero on any schema, UTF-8, NaN/Infinity, sorting,
unit-conversion, or contract violation. Uses Python standard library only.
"""

from __future__ import annotations

import argparse
import glob
import json
import math
import os
import re
import sys
from typing import Any

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT_DIR, "data")

DEFAULT_STRICT_MIN_OK = 65
DEFAULT_STRICT_MIN_OK_RATIO = 0.85
DEFAULT_STRICT_MAX_TOTAL_BYTES = int(3.2 * 1024 * 1024)  # 3.2 MiB ceiling
ALLOWED_FRESHNESS = {"live", "cached", "fallback", "stale"}

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

LEGACY_FILES = [
    "cpi.json",
    "ppi.json",
    "nfp.json",
    "eci.json",
    "gdp.json",
    "pce.json",
    "fomc.json",
    "schedule.json",
]

V2_FILES = [
    "manifest.json",
    "overview.json",
    "markets-liquidity.json",
    "desk-vol-positioning.json",
    "inflation.json",
    "labor.json",
    "growth.json",
    "schedule.json",
    "fed-speakers.json",
]

ALLOWED_SOURCES = {"FRED", "BLS", "BEA", "Treasury", "NYFed", "CBOE", "Fed", "EIA", "Yahoo", "CFTC", "MOF", "Existing"}
ALLOWED_STATUS = {"ok", "partial", "unavailable"}
ALLOWED_DIRECTION = {
    "higher_is_hotter",
    "higher_is_tighter",
    "higher_is_stress",
    "higher_is_stronger",
    "neutral",
}
ALLOWED_TONES = {"target", "warning", "danger", "neutral"}
ALLOWED_THERMO_TONES = {"easing", "neutral", "tightening", "stress", "na"}
ALLOWED_QUADRANTS = {
    "goldilocks",
    "reflation",
    "stagflation",
    "contraction",
    "insufficient_data",
}

SERIES_REQUIRED_KEYS = {
    "id",
    "name",
    "en_name",
    "pillar",
    "tier",
    "priority",
    "unit",
    "frequency",
    "source",
    "source_series",
    "status",
    "latest",
    "thresholds",
    "direction_semantics",
    "description",
    "history",
    "history_mom",
    "history_3m_ann",
}

LATEST_REQUIRED_KEYS = {
    "date",
    "value",
    "previous_date",
    "previous_value",
    "delta",
    "delta_unit",
    "yoy",
    "mom",
    "ann_3m",
    "ann_6m",
    "percentile_3y",
    "percentile_5y",
    "consensus",
    "surprise",
}

PILLAR_SERIES_KEYS = {
    "markets-liquidity.json": {
        "DGS3MO",
        "DGS6MO",
        "DGS1",
        "DGS2",
        "DGS10",
        "T10Y2Y",
        "T10Y3M",
        "DFII10",
        "T5YIFR",
        "WALCL",
        "WTREGEN",
        "RRPONTSYD",
        "NET_LIQUIDITY",
        "NFCI",
        "BAMLH0A0HYM2",
        "VIXCLS",
        "DTWEXBGS",
        "DXY",
        "JP10Y",
        "US10Y_JP10Y_SPREAD",
        "SP500",
        "SOFR",
        "SOFR_P75",
        "SOFR_P99",
        "SOFR_99_MEDIAN_SPREAD",
        "SRF_USAGE",
        "WLCFLPCL",
        "EFFR",
        "SOFR_IORB_SPREAD",
        "WRESBAL",
        "DGS2_EFFR_SPREAD",
        "ACM_TP10",
        "TOTBKCR",
        "RESERVES_BANK_ASSETS_RATIO",
        "RESERVES_GDP_RATIO",
        "CP_TBILL_SPREAD",
    },
    "desk-vol-positioning.json": {
        "VIX9D",
        "VIX3M",
        "VVIX",
        "SKEW",
        "VIX_VIX3M_RATIO",
        "VIX9D_VIX_RATIO",
        "MOVE",
        "IWM_SPY_RATIO",
        "RSP_SPY_RATIO",
        "SMH",
        "SMH_SPY_RATIO",
        "SMH_RV_20D",
        "COPPER_GOLD_RATIO",
        "DEXJPUS",
        "BAMLC0A0CM",
    },
    "inflation.json": {
        "PPI_YOY",
        "PPI_CORE_YOY",
        "CPI_YOY",
        "CPI_CORE_YOY",
        "PCE_YOY",
        "PCE_CORE_YOY",
        "T5YIFR",
        "T5YIE",
        "EXPINF1YR",
        "EXPINF2YR",
        "INFL_EXP_SLOPE_2Y_5Y5Y",
        "MEDIAN_CPI",
        "TRIMMED_PCE",
        "WTI_CRUDE",
    },
    "labor.json": {
        "ICSA",
        "CCSA",
        "JTSJOL",
        "NFP_PAYROLLS",
        "UNRATE",
        "AHE_YOY",
        "SAHMREALTIME",
        "ECI_YOY",
    },
    "growth.json": {
        "GDPNOW",
        "GDP_REAL_QOQ_SAAR",
        "INDPRO",
        "PERMIT",
        "RRSFS",
    },
}


class Validator:
    def __init__(
        self,
        *,
        data_dir: str = DATA_DIR,
        strict_gate: bool = False,
        min_ok: int = DEFAULT_STRICT_MIN_OK,
        min_ok_ratio: float = DEFAULT_STRICT_MIN_OK_RATIO,
        max_total_bytes: int = DEFAULT_STRICT_MAX_TOTAL_BYTES,
    ) -> None:
        self.data_dir = data_dir
        self.strict_gate = strict_gate
        self.min_ok = min_ok
        self.min_ok_ratio = min_ok_ratio
        self.max_total_bytes = max_total_bytes
        self.errors: list[str] = []
        self.warnings: list[str] = []

    def err(self, msg: str) -> None:
        self.errors.append(msg)

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)

    def load_json(self, path: str) -> Any:
        def reject_const(val: str) -> Any:
            raise ValueError(f"Illegal JSON constant: {val}")

        fname = os.path.basename(path)
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw_text = f.read()
        except Exception as exc:
            self.err(f"{fname}: failed UTF-8 read: {exc}")
            return None

        if self.strict_gate and fname in V2_FILES:
            stripped = raw_text.rstrip("\r\n")
            if len(stripped) <= 2:
                self.err(f"[STRICT-GATE] {fname}: core JSON file is empty")
            if "\n" in stripped or "\r" in stripped:
                self.err(f"[STRICT-GATE] {fname}: core JSON must be single-line compact (no multi-line pretty-printing)")

        try:
            data = json.loads(raw_text, parse_constant=reject_const)
        except Exception as exc:
            self.err(f"{fname}: failed JSON parse: {exc}")
            return None

        self._check_finite(data, fname)
        return data

    def _check_finite(self, obj: Any, ctx: str) -> None:
        if isinstance(obj, float):
            if not math.isfinite(obj):
                self.err(f"{ctx}: non-finite float {obj}")
        elif isinstance(obj, dict):
            for k, v in obj.items():
                self._check_finite(v, f"{ctx}.{k}")
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                self._check_finite(v, f"{ctx}[{i}]")

    def validate_history_list(self, items: Any, ctx: str) -> None:
        if not isinstance(items, list):
            self.err(f"{ctx}: expected list, got {type(items).__name__}")
            return
        prev_date: str | None = None
        for idx, pt in enumerate(items):
            if not isinstance(pt, dict):
                self.err(f"{ctx}[{idx}]: expected object")
                continue
            d = pt.get("date")
            v = pt.get("value")
            if not isinstance(d, str) or not DATE_RE.match(d):
                self.err(f"{ctx}[{idx}]: invalid date {d!r}")
                continue
            if prev_date is not None and d <= prev_date:
                self.err(f"{ctx}[{idx}]: date {d} not strictly ascending after {prev_date}")
            prev_date = d
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                self.err(f"{ctx}[{idx}]: non-numeric value {v!r}")

    def validate_series(self, key: str, s: Any, ctx: str) -> None:
        if not isinstance(s, dict):
            self.err(f"{ctx}: SeriesV2 must be object")
            return
        missing = SERIES_REQUIRED_KEYS - set(s.keys())
        if missing:
            self.err(f"{ctx}: missing SeriesV2 keys {sorted(missing)}")
        if s.get("id") != key:
            self.err(f"{ctx}: id {s.get('id')!r} != dict key {key!r}")
        if s.get("source") not in ALLOWED_SOURCES:
            self.err(f"{ctx}: invalid source {s.get('source')!r}")
        status = s.get("status")
        if status not in ALLOWED_STATUS:
            self.err(f"{ctx}: invalid status {status!r}")
        fresh = s.get("freshness")
        if fresh is not None and fresh not in ALLOWED_FRESHNESS:
            self.err(f"{ctx}: invalid freshness {fresh!r}")
        if s.get("direction_semantics") not in ALLOWED_DIRECTION:
            self.err(f"{ctx}: invalid direction_semantics {s.get('direction_semantics')!r}")

        thresholds = s.get("thresholds")
        if not isinstance(thresholds, list):
            self.err(f"{ctx}.thresholds: must be list")
        else:
            for ti, t in enumerate(thresholds):
                if not isinstance(t, dict) or "value" not in t or "label" not in t or t.get("tone") not in ALLOWED_TONES:
                    self.err(f"{ctx}.thresholds[{ti}]: malformed threshold {t!r}")

        latest = s.get("latest")
        if not isinstance(latest, dict):
            self.err(f"{ctx}.latest: must be object")
        else:
            lmissing = LATEST_REQUIRED_KEYS - set(latest.keys())
            if lmissing:
                self.err(f"{ctx}.latest: missing keys {sorted(lmissing)}")
            val = latest.get("value")
            dt = latest.get("date")
            if status == "unavailable":
                if val is not None:
                    self.err(f"{ctx}.latest.value: must be null when status='unavailable', got {val!r}")
            elif status == "ok":
                if not isinstance(val, (int, float)) or isinstance(val, bool):
                    self.err(f"{ctx}.latest.value: must be numeric when status='ok', got {val!r}")
                if not isinstance(dt, str) or not DATE_RE.match(dt):
                    self.err(f"{ctx}.latest.date: must be YYYY-MM-DD when status='ok', got {dt!r}")
            if dt is not None and (not isinstance(dt, str) or not DATE_RE.match(dt)):
                self.err(f"{ctx}.latest.date: invalid format {dt!r}")

            for pkey in ("percentile_3y", "percentile_5y", "percentile_20y"):
                pv = latest.get(pkey)
                if pv is not None:
                    if not isinstance(pv, (int, float)) or isinstance(pv, bool) or not (0.0 <= pv <= 100.0):
                        self.err(f"{ctx}.latest.{pkey}: out of [0,100] range ({pv!r})")
            zv = latest.get("zscore_20y")
            if zv is not None and (not isinstance(zv, (int, float)) or isinstance(zv, bool)):
                self.err(f"{ctx}.latest.zscore_20y: non-numeric ({zv!r})")
            rb = latest.get("regime_basis")
            if rb is not None and rb not in {"20y_structural", "3y_tactical", "5y_cycle"}:
                self.err(f"{ctx}.latest.regime_basis: invalid value ({rb!r})")

        hist_list = s.get("history")
        self.validate_history_list(hist_list, f"{ctx}.history")
        # Anti-bloat guard + Hard Sample-Span Gate for Percentiles (v4.3)
        if isinstance(hist_list, list) and len(hist_list) >= 2:
            d0 = hist_list[0].get("date") if isinstance(hist_list[0], dict) else None
            d1 = hist_list[-1].get("date") if isinstance(hist_list[-1], dict) else None
            if isinstance(d0, str) and isinstance(d1, str) and DATE_RE.match(d0) and DATE_RE.match(d1):
                if int(d1[:4]) - int(d0[:4]) > 7:
                    self.err(f"{ctx}.history: spans >7 years ({d0}..{d1}); must truncate to 5Y to prevent JSON bloat")
                import datetime as _dt
                span_y = (_dt.date.fromisoformat(d1) - _dt.date.fromisoformat(d0)).days / 365.25
                if isinstance(latest, dict):
                    if span_y < 4.4 and latest.get("percentile_5y") is not None:
                        self.err(
                            f"{ctx}.latest.percentile_5y: MUST be null when sample span={span_y:.2f}y < 4.4y "
                            f"(got {latest.get('percentile_5y')!r})"
                        )
                    if span_y < 2.4 and latest.get("percentile_3y") is not None:
                        self.err(
                            f"{ctx}.latest.percentile_3y: MUST be null when sample span={span_y:.2f}y < 2.4y "
                            f"(got {latest.get('percentile_3y')!r})"
                        )
        self.validate_history_list(s.get("history_mom"), f"{ctx}.history_mom")
        self.validate_history_list(s.get("history_3m_ann"), f"{ctx}.history_3m_ann")

    def validate_all(self) -> int:
        # 1. Parse all data/*.json
        all_paths = sorted(glob.glob(os.path.join(self.data_dir, "*.json")))
        if not all_paths:
            self.err(f"No JSON files found in {self.data_dir}")
            return 1

        loaded: dict[str, Any] = {}
        total_bytes = 0
        for p in all_paths:
            name = os.path.basename(p)
            total_bytes += os.path.getsize(p)
            loaded[name] = self.load_json(p)

        # 2. Check legacy + v2 file presence
        for req in sorted(set(LEGACY_FILES) | set(V2_FILES)):
            if req not in loaded or loaded[req] is None:
                self.err(f"Missing or unreadable required file: data/{req}")

        # 3. Validate pillar files & SeriesV2 objects
        unique_series: dict[str, dict[str, Any]] = {}
        for fname, expected_keys in PILLAR_SERIES_KEYS.items():
            doc = loaded.get(fname)
            if not isinstance(doc, dict):
                continue
            if "meta" not in doc or not isinstance(doc["meta"], dict):
                self.err(f"{fname}: missing meta object")
            series_map = doc.get("series")
            if not isinstance(series_map, dict):
                self.err(f"{fname}: missing series object")
                continue
            actual_keys = set(series_map.keys())
            if actual_keys != expected_keys:
                missing = sorted(expected_keys - actual_keys)
                extra = sorted(actual_keys - expected_keys)
                self.err(f"{fname}.series: key mismatch (missing={missing}, extra={extra})")
            for k, s in series_map.items():
                self.validate_series(k, s, f"{fname}.series.{k}")
                if isinstance(s, dict):
                    unique_series[k] = s

        # 4. File-specific contract checks
        self._validate_markets(loaded.get("markets-liquidity.json"))
        self._validate_desk(loaded.get("desk-vol-positioning.json"), loaded.get("markets-liquidity.json"))
        self._validate_inflation(loaded.get("inflation.json"))
        self._validate_labor(loaded.get("labor.json"))
        self._validate_growth(loaded.get("growth.json"))
        self._validate_schedule(loaded.get("schedule.json"))
        self._validate_fed_speakers(loaded.get("fed-speakers.json"))
        self._validate_overview(loaded.get("overview.json"))
        self._validate_manifest(loaded.get("manifest.json"), unique_series)

        # 5. Publish Circuit Breaker (--strict-gate)
        counts = {"ok": 0, "partial": 0, "unavailable": 0}
        fresh_counts = {"live": 0, "cached": 0, "fallback": 0, "stale": 0}
        for s in unique_series.values():
            st = s.get("status", "unavailable")
            counts[st] = counts.get(st, 0) + 1
            fr = s.get("freshness")
            if fr in fresh_counts:
                fresh_counts[fr] += 1
        total_series = len(unique_series)
        ok_ratio = (counts["ok"] / total_series) if total_series > 0 else 0.0

        if self.strict_gate:
            if counts["ok"] < self.min_ok:
                self.err(
                    f"[STRICT-GATE] Available ok series count {counts['ok']} < minimum gate {self.min_ok}"
                )
            if ok_ratio < self.min_ok_ratio:
                self.err(
                    f"[STRICT-GATE] Series availability ratio {ok_ratio:.1%} < minimum gate {self.min_ok_ratio:.1%}"
                )
            if total_bytes > self.max_total_bytes:
                self.err(
                    f"[STRICT-GATE] Total JSON payload {total_bytes / (1024 * 1024):.2f} MiB "
                    f"exceeds ceiling {self.max_total_bytes / (1024 * 1024):.2f} MiB"
                )

        # Report summary
        print(
            f"Validated {len(all_paths)} JSON files in {self.data_dir} "
            f"(total={total_bytes / (1024 * 1024):.2f} MiB, strict_gate={self.strict_gate})."
        )
        print(
            f"Unique v2 series: {total_series} "
            f"(ok={counts['ok']} [{ok_ratio:.1%}], partial={counts['partial']}, unavailable={counts['unavailable']}; "
            f"freshness: live={fresh_counts['live']}, cached={fresh_counts['cached']}, fallback={fresh_counts['fallback']}, stale={fresh_counts['stale']})"
        )
        for w in self.warnings:
            print(f"[WARN] {w}")
        if self.errors:
            print(f"[FAIL] {len(self.errors)} validation error(s):", file=sys.stderr)
            for e in self.errors:
                print(f"  - {e}", file=sys.stderr)
            return 1

        print("JSON & Schema v2 validation OK." + (" [STRICT-GATE PASSED]" if self.strict_gate else ""))
        return 0

    def _validate_markets(self, doc: Any) -> None:
        if not isinstance(doc, dict):
            return
        for key in ("fomc", "market_implied_path", "net_liquidity_formula", "treasury_plumbing", "fed_policy_directives"):
            if key not in doc:
                self.err(f"markets-liquidity.json: missing top-level key '{key}'")

        mip = doc.get("market_implied_path")
        if isinstance(mip, dict):
            if mip.get("source") not in {"CME_ZQ_Futures", "Treasury_Forward_Fallback"}:
                self.err(f"markets-liquidity.json.market_implied_path.source invalid: {mip.get('source')!r}")
            for mk in ("status", "contracts", "meeting_implied", "dotplot_overlay", "methodology_note"):
                if mk not in mip:
                    self.err(f"markets-liquidity.json.market_implied_path: missing '{mk}'")
            if not isinstance(mip.get("contracts"), list):
                self.err("markets-liquidity.json.market_implied_path.contracts: must be list")
            if not isinstance(mip.get("meeting_implied"), list):
                self.err("markets-liquidity.json.market_implied_path.meeting_implied: must be list")
            if not isinstance(mip.get("dotplot_overlay"), list):
                self.err("markets-liquidity.json.market_implied_path.dotplot_overlay: must be list")
            else:
                for oi, ov_pt in enumerate(mip.get("dotplot_overlay") or []):
                    if not isinstance(ov_pt, dict):
                        continue
                    itype = ov_pt.get("instrument_type")
                    lbl = str(ov_pt.get("label") or "")
                    if itype == "Treasury_Forward_Fallback":
                        if ov_pt.get("fallback") is not True:
                            self.err(f"markets-liquidity.json.dotplot_overlay[{oi}]: Treasury fallback must set fallback=true")
                        if "CME ZQ" in lbl or "SOFR" in lbl:
                            self.err(f"markets-liquidity.json.dotplot_overlay[{oi}]: fallback point mislabeled as futures ({lbl!r})")

        # Net liquidity, LCLoR Reserve Ratios & v4.3 DXY/JP10Y/US10Y-JP10Y plausibility checks
        series = doc.get("series", {})
        if isinstance(series, dict):
            dxy_s = series.get("DXY", {})
            if isinstance(dxy_s, dict) and dxy_s.get("status") == "ok":
                dv = dxy_s.get("latest", {}).get("value")
                if not isinstance(dv, (int, float)) or not (50.0 <= dv <= 200.0):
                    self.err(f"markets-liquidity.json: DXY={dv} outside plausible [50, 200]")
            jp10_s = series.get("JP10Y", {})
            if isinstance(jp10_s, dict) and jp10_s.get("status") == "ok":
                jv = jp10_s.get("latest", {}).get("value")
                if not isinstance(jv, (int, float)) or not (-1.0 <= jv <= 10.0):
                    self.err(f"markets-liquidity.json: JP10Y={jv} outside plausible [-1%, 10%]")
            usjp_s = series.get("US10Y_JP10Y_SPREAD", {})
            dgs10_s = series.get("DGS10", {})
            if (
                isinstance(usjp_s, dict) and usjp_s.get("status") == "ok"
                and isinstance(dgs10_s, dict) and isinstance(jp10_s, dict)
            ):
                sp_d = usjp_s.get("latest", {}).get("date")
                sp_v = usjp_s.get("latest", {}).get("value")
                d10_map = {p["date"]: p["value"] for p in dgs10_s.get("history", []) if isinstance(p, dict)}
                jp_map = {p["date"]: p["value"] for p in jp10_s.get("history", []) if isinstance(p, dict)}
                if sp_d not in d10_map or sp_d not in jp_map:
                    self.err(f"markets-liquidity.json: US10Y_JP10Y_SPREAD date {sp_d} not aligned in both DGS10 and JP10Y")
                else:
                    exp_sp = d10_map[sp_d] - jp_map[sp_d]
                    if isinstance(sp_v, (int, float)) and abs(sp_v - exp_sp) > 0.02:
                        self.err(
                            f"markets-liquidity.json: US10Y_JP10Y_SPREAD={sp_v} != DGS10({d10_map[sp_d]}) - JP10Y({jp_map[sp_d]}) = {exp_sp:.3f} on {sp_d}"
                        )
            rba = series.get("RESERVES_BANK_ASSETS_RATIO", {})
            if isinstance(rba, dict) and rba.get("status") == "ok":
                rv = rba.get("latest", {}).get("value")
                if not isinstance(rv, (int, float)) or not (5.0 <= rv <= 30.0):
                    self.err(f"markets-liquidity.json: RESERVES_BANK_ASSETS_RATIO={rv} outside plausible [5%, 30%]")
            rgdp = series.get("RESERVES_GDP_RATIO", {})
            if isinstance(rgdp, dict) and rgdp.get("status") == "ok":
                gv = rgdp.get("latest", {}).get("value")
                if not isinstance(gv, (int, float)) or not (3.0 <= gv <= 25.0):
                    self.err(f"markets-liquidity.json: RESERVES_GDP_RATIO={gv} outside plausible [3%, 25%]")

            # v4.2 Underwater liquidity & emergency facilities unit/bounds checks
            s99 = series.get("SOFR_99_MEDIAN_SPREAD", {})
            if isinstance(s99, dict):
                if s99.get("unit") != "bps":
                    self.err(f"markets-liquidity.json: SOFR_99_MEDIAN_SPREAD unit must be 'bps', got {s99.get('unit')!r}")
                if s99.get("status") == "ok":
                    sv = s99.get("latest", {}).get("value")
                    if not isinstance(sv, (int, float)) or not (-5.0 <= sv <= 500.0):
                        self.err(f"markets-liquidity.json: SOFR_99_MEDIAN_SPREAD={sv} outside plausible [-5, 500] bps")
            sp75 = series.get("SOFR_P75", {})
            sp99 = series.get("SOFR_P99", {})
            if (
                isinstance(sp75, dict) and isinstance(sp99, dict)
                and sp75.get("status") == "ok" and sp99.get("status") == "ok"
                and sp75.get("latest", {}).get("date") == sp99.get("latest", {}).get("date")
            ):
                v75 = sp75.get("latest", {}).get("value")
                v99 = sp99.get("latest", {}).get("value")
                if isinstance(v75, (int, float)) and isinstance(v99, (int, float)) and v99 + 0.01 < v75:
                    self.err(f"markets-liquidity.json: SOFR_P99 ({v99}) < SOFR_P75 ({v75}) on {sp99['latest'].get('date')}")

            srf = series.get("SRF_USAGE", {})
            if isinstance(srf, dict):
                if srf.get("unit") != "B USD":
                    self.err(f"markets-liquidity.json: SRF_USAGE unit must be 'B USD', got {srf.get('unit')!r}")
                if srf.get("status") == "ok":
                    srf_v = srf.get("latest", {}).get("value")
                    if not isinstance(srf_v, (int, float)) or not (0.0 <= srf_v <= 5000.0):
                        self.err(f"markets-liquidity.json: SRF_USAGE={srf_v} outside plausible [0, 5000] B USD")

            pcl = series.get("WLCFLPCL", {})
            if isinstance(pcl, dict):
                if pcl.get("unit") != "B USD":
                    self.err(f"markets-liquidity.json: WLCFLPCL unit must be 'B USD', got {pcl.get('unit')!r}")
                if pcl.get("status") == "ok":
                    pcl_v = pcl.get("latest", {}).get("value")
                    if not isinstance(pcl_v, (int, float)) or not (0.0 <= pcl_v <= 1000.0):
                        self.err(
                            f"markets-liquidity.json: WLCFLPCL={pcl_v} outside plausible [0, 1000] B USD "
                            f"(verify M USD -> B USD /1000 conversion)"
                        )

            walcl = series.get("WALCL", {}).get("latest", {}).get("value")
            tga = series.get("WTREGEN", {}).get("latest", {}).get("value")
            rrp = series.get("RRPONTSYD", {}).get("latest", {}).get("value")
            nl = series.get("NET_LIQUIDITY", {}).get("latest", {}).get("value")
            if all(isinstance(x, (int, float)) for x in (walcl, tga, rrp, nl)):
                # Verify aligned date point in NET_LIQUIDITY history if dates differ slightly
                nl_date = series["NET_LIQUIDITY"]["latest"].get("date")
                w_hist = {p["date"]: p["value"] for p in series["WALCL"].get("history", [])}
                t_hist = {p["date"]: p["value"] for p in series["WTREGEN"].get("history", [])}
                r_hist = series["RRPONTSYD"].get("history", [])
                if nl_date in w_hist and nl_date in t_hist and r_hist:
                    r_val = None
                    for p in r_hist:
                        if p["date"] <= nl_date:
                            r_val = p["value"]
                        else:
                            break
                    if r_val is not None:
                        expected_nl = (w_hist[nl_date] - t_hist[nl_date] - r_val * 1000.0) / 1_000_000.0
                        if abs(nl - expected_nl) > 0.01:
                            self.err(
                                f"markets-liquidity.json: NET_LIQUIDITY mismatch on {nl_date}: "
                                f"got {nl}, expected {expected_nl:.4f} T USD"
                            )
                        if not (1.0 <= nl <= 15.0):
                            self.err(f"markets-liquidity.json: NET_LIQUIDITY {nl} T USD out of plausible range [1, 15]")

        # treasury_plumbing check
        tp = doc.get("treasury_plumbing")
        if isinstance(tp, dict):
            for k in ("source", "status", "tga_daily", "issuance_mix_monthly", "upcoming_auctions", "recent_key_auctions"):
                if k not in tp:
                    self.err(f"markets-liquidity.json.treasury_plumbing: missing '{k}'")
            tga_daily = tp.get("tga_daily")
            if isinstance(tga_daily, dict):
                for k in ("latest_date", "balance_b_usd", "delta_1w_b_usd", "delta_4w_b_usd", "history"):
                    if k not in tga_daily:
                        self.err(f"markets-liquidity.json.treasury_plumbing.tga_daily: missing '{k}'")
                self.validate_history_list(
                    tga_daily.get("history"), "markets-liquidity.json.treasury_plumbing.tga_daily.history"
                )
            if not isinstance(tp.get("issuance_mix_monthly"), list):
                self.err("markets-liquidity.json.treasury_plumbing.issuance_mix_monthly: must be list")
            up_aucs = tp.get("upcoming_auctions")
            if not isinstance(up_aucs, list):
                self.err("markets-liquidity.json.treasury_plumbing.upcoming_auctions: must be list")
            else:
                for idx, ua in enumerate(up_aucs):
                    if not isinstance(ua, dict):
                        self.err(f"treasury_plumbing.upcoming_auctions[{idx}]: must be object")
                        continue
                    for uk in ("announcement_date", "auction_date", "issue_date", "security_type", "security_term", "offering_b_usd"):
                        if uk not in ua:
                            self.err(f"treasury_plumbing.upcoming_auctions[{idx}]: missing '{uk}'")
            rec_aucs = tp.get("recent_key_auctions")
            if not isinstance(rec_aucs, list):
                self.err("markets-liquidity.json.treasury_plumbing.recent_key_auctions: must be list")
            else:
                auc_req = (
                    "primary_dealer_pct",
                    "indirect_bidder_pct",
                    "direct_bidder_pct",
                    "wi_yield",
                    "tail_bps",
                    "tail_status",
                    "tail_note",
                    "median_yield",
                    "high_minus_median_bps",
                )
                for idx, ra in enumerate(rec_aucs):
                    if not isinstance(ra, dict):
                        self.err(f"treasury_plumbing.recent_key_auctions[{idx}]: must be object")
                        continue
                    for ak in auc_req:
                        if ak not in ra:
                            self.err(f"treasury_plumbing.recent_key_auctions[{idx}]: missing '{ak}'")
                    pd_p = ra.get("primary_dealer_pct")
                    ind_p = ra.get("indirect_bidder_pct")
                    dir_p = ra.get("direct_bidder_pct")
                    for pk, pv in (("primary_dealer_pct", pd_p), ("indirect_bidder_pct", ind_p), ("direct_bidder_pct", dir_p)):
                        if pv is not None:
                            if not isinstance(pv, (int, float)) or isinstance(pv, bool) or not (0.0 <= pv <= 100.0):
                                self.err(f"treasury_plumbing.recent_key_auctions[{idx}].{pk} out of [0,100]: {pv!r}")
                    if all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in (pd_p, ind_p, dir_p)):
                        tot_share = pd_p + ind_p + dir_p
                        if not (95.0 <= tot_share <= 105.0):
                            self.err(
                                f"treasury_plumbing.recent_key_auctions[{idx}]: bidder share sum={tot_share:.2f}% outside [95%, 105%]"
                            )
                    t_st = ra.get("tail_status")
                    if t_st not in {"ok", "unavailable"}:
                        self.err(f"treasury_plumbing.recent_key_auctions[{idx}].tail_status invalid: {t_st!r}")
                    elif t_st == "unavailable":
                        if ra.get("tail_bps") is not None or ra.get("wi_yield") is not None:
                            self.err(
                                f"treasury_plumbing.recent_key_auctions[{idx}]: tail_bps & wi_yield must be null when tail_status='unavailable'"
                            )

        # fed_policy_directives check
        fpd = doc.get("fed_policy_directives")
        if isinstance(fpd, dict):
            for k in ("source", "status", "policy_tools", "recent_releases"):
                if k not in fpd:
                    self.err(f"markets-liquidity.json.fed_policy_directives: missing '{k}'")
            pt = fpd.get("policy_tools")
            if isinstance(pt, dict):
                for k in (
                    "fed_funds_target",
                    "iorb_pct",
                    "on_rrp_rate_pct",
                    "qt_treasury_cap_b_usd",
                    "qt_mbs_cap_b_usd",
                    "note",
                ):
                    if k not in pt:
                        self.err(f"markets-liquidity.json.fed_policy_directives.policy_tools: missing '{k}'")
            rels = fpd.get("recent_releases")
            if not isinstance(rels, list):
                self.err("markets-liquidity.json.fed_policy_directives.recent_releases: must be list")
            else:
                for idx, rel in enumerate(rels):
                    if not isinstance(rel, dict):
                        self.err(f"fed_policy_directives.recent_releases[{idx}]: must be object")
                        continue
                    for rk in ("date", "category", "title", "summary", "url"):
                        if rk not in rel:
                            self.err(f"fed_policy_directives.recent_releases[{idx}]: missing '{rk}'")
                    if rel.get("category") not in {"monetary", "regulatory", "liquidity", "legislation"}:
                        self.err(f"fed_policy_directives.recent_releases[{idx}]: invalid category {rel.get('category')!r}")

    def _validate_desk(self, doc: Any, markets_doc: Any = None) -> None:
        if not isinstance(doc, dict):
            return
        for key in ("meta", "vol_curve_snapshot", "cot_positioning", "series"):
            if key not in doc:
                self.err(f"desk-vol-positioning.json: missing top-level key '{key}'")

        snap = doc.get("vol_curve_snapshot")
        expected_tenors = ["9D", "30D", "3M"]
        if not isinstance(snap, list) or len(snap) != 3:
            self.err("desk-vol-positioning.json.vol_curve_snapshot: must be list of 3 tenors (9D, 30D, 3M)")
        else:
            got_tenors = [pt.get("tenor") if isinstance(pt, dict) else None for pt in snap]
            if got_tenors != expected_tenors:
                self.err(f"desk-vol-positioning.json.vol_curve_snapshot: expected tenors {expected_tenors}, got {got_tenors}")
            snap_dates: set[str] = set()
            for idx, pt in enumerate(snap):
                if not isinstance(pt, dict):
                    continue
                val = pt.get("value")
                if val is not None and (not isinstance(val, (int, float)) or isinstance(val, bool)):
                    self.err(f"desk-vol-positioning.json.vol_curve_snapshot[{idx}].value invalid: {val!r}")
                if pt.get("date"):
                    snap_dates.add(str(pt.get("date")))
            if len(snap_dates) > 1:
                self.err(f"desk-vol-positioning.json.vol_curve_snapshot: tenors have mismatched dates {sorted(snap_dates)}")

        cots = doc.get("cot_positioning")
        expected_codes = ["ES", "NQ", "ZN", "6J"]
        cot_req_keys = {
            "code",
            "name",
            "en_name",
            "contract_code",
            "status",
            "latest_date",
            "open_interest",
            "lev_net",
            "lev_net_pct_oi",
            "lev_delta_1w",
            "lev_percentile_3y",
            "asset_mgr_net",
            "asset_mgr_net_pct_oi",
            "asset_mgr_delta_1w",
            "asset_mgr_percentile_3y",
            "history",
        }
        if not isinstance(cots, list) or len(cots) != 4:
            self.err("desk-vol-positioning.json.cot_positioning: must be list of 4 contracts (ES, NQ, ZN, 6J)")
        else:
            got_codes = [c.get("code") if isinstance(c, dict) else None for c in cots]
            if got_codes != expected_codes:
                self.err(f"desk-vol-positioning.json.cot_positioning: expected codes {expected_codes}, got {got_codes}")
            for idx, c in enumerate(cots):
                if not isinstance(c, dict):
                    self.err(f"desk-vol-positioning.json.cot_positioning[{idx}]: must be object")
                    continue
                missing = cot_req_keys - set(c.keys())
                if missing:
                    self.err(f"desk-vol-positioning.json.cot_positioning[{idx}]: missing keys {sorted(missing)}")
                if c.get("status") not in ALLOWED_STATUS:
                    self.err(f"desk-vol-positioning.json.cot_positioning[{idx}]: invalid status {c.get('status')!r}")
                for pk in ("lev_percentile_3y", "asset_mgr_percentile_3y", "lev_pct_oi_percentile_3y", "asset_mgr_pct_oi_percentile_3y"):
                    pv = c.get(pk)
                    if pv is not None:
                        if not isinstance(pv, (int, float)) or isinstance(pv, bool) or not (0.0 <= pv <= 100.0):
                            self.err(f"desk-vol-positioning.json.cot_positioning[{idx}].{pk}: out of [0,100]: {pv!r}")
                hist = c.get("history")
                if not isinstance(hist, list):
                    self.err(f"desk-vol-positioning.json.cot_positioning[{idx}].history: must be list")
                else:
                    prev_d: str | None = None
                    for hi, hp in enumerate(hist):
                        if not isinstance(hp, dict):
                            self.err(f"cot_positioning[{c.get('code')}].history[{hi}]: must be object")
                            continue
                        d = hp.get("date")
                        if not isinstance(d, str) or not DATE_RE.match(d):
                            self.err(f"cot_positioning[{c.get('code')}].history[{hi}]: invalid date {d!r}")
                            continue
                        if prev_d is not None and d <= prev_d:
                            self.err(f"cot_positioning[{c.get('code')}].history[{hi}]: date {d} not strictly ascending after {prev_d}")
                        prev_d = d
                        for fk in ("lev_net", "asset_mgr_net", "lev_net_pct_oi", "asset_mgr_net_pct_oi", "open_interest"):
                            fv = hp.get(fk)
                            if not isinstance(fv, (int, float)) or isinstance(fv, bool):
                                self.err(f"cot_positioning[{c.get('code')}].history[{hi}].{fk}: non-numeric {fv!r}")

        # Optional/v4.1 SPY Volatility Cone check
        vc = doc.get("vol_cone")
        if vc is not None:
            if not isinstance(vc, dict):
                self.err("desk-vol-positioning.json.vol_cone: must be object")
            else:
                if vc.get("status") not in ALLOWED_STATUS:
                    self.err(f"desk-vol-positioning.json.vol_cone.status invalid: {vc.get('status')!r}")
                wins = vc.get("windows")
                if not isinstance(wins, list):
                    self.err("desk-vol-positioning.json.vol_cone.windows: must be list")
                elif vc.get("status") == "ok":
                    got_w = [w.get("window") if isinstance(w, dict) else None for w in wins]
                    if got_w != ["10D", "20D", "60D", "120D"]:
                        self.err(f"desk-vol-positioning.json.vol_cone.windows mismatch: {got_w}")
                    for wi, w in enumerate(wins):
                        for wk in ("min", "p25", "median", "p75", "max", "current_rv", "current_rv_pct"):
                            wv = w.get(wk)
                            if not isinstance(wv, (int, float)) or isinstance(wv, bool):
                                self.err(f"desk-vol-positioning.json.vol_cone.windows[{wi}].{wk} non-numeric: {wv!r}")
                        if not (w["min"] <= w["p25"] <= w["median"] <= w["p75"] <= w["max"]):
                            self.err(f"desk-vol-positioning.json.vol_cone.windows[{wi}]: quantile ordering broken")
                        if w.get("aligned_date") and vc.get("as_of_date") and w.get("aligned_date") != vc.get("as_of_date"):
                            self.err(
                                f"desk-vol-positioning.json.vol_cone.windows[{wi}]: aligned_date {w.get('aligned_date')} != as_of_date {vc.get('as_of_date')}"
                            )

        # v4.3 Same-date alignment verification for VIX surface ratios
        d_series = doc.get("series", {})
        m_series = markets_doc.get("series", {}) if isinstance(markets_doc, dict) else {}
        if isinstance(d_series, dict) and isinstance(m_series, dict):
            vix_s = m_series.get("VIXCLS", {})
            vix9d_s = d_series.get("VIX9D", {})
            vix3m_s = d_series.get("VIX3M", {})
            r3m_s = d_series.get("VIX_VIX3M_RATIO", {})
            r9d_s = d_series.get("VIX9D_VIX_RATIO", {})
            vix_map = {p["date"]: p["value"] for p in (vix_s.get("history") or []) if isinstance(p, dict)}
            v9_map = {p["date"]: p["value"] for p in (vix9d_s.get("history") or []) if isinstance(p, dict)}
            v3_map = {p["date"]: p["value"] for p in (vix3m_s.get("history") or []) if isinstance(p, dict)}
            if r3m_s.get("status") == "ok":
                rd = (r3m_s.get("latest") or {}).get("date")
                rv = (r3m_s.get("latest") or {}).get("value")
                if rd in vix_map and rd in v3_map and v3_map[rd] != 0:
                    exp_r = vix_map[rd] / v3_map[rd]
                    if isinstance(rv, (int, float)) and abs(rv - exp_r) > 0.005:
                        self.err(f"desk-vol-positioning.json: VIX_VIX3M_RATIO={rv} != {vix_map[rd]}/{v3_map[rd]}={exp_r:.4f} on {rd}")
                elif rd:
                    self.err(f"desk-vol-positioning.json: VIX_VIX3M_RATIO latest date {rd} missing from VIXCLS or VIX3M")
            if r9d_s.get("status") == "ok":
                rd = (r9d_s.get("latest") or {}).get("date")
                rv = (r9d_s.get("latest") or {}).get("value")
                if rd in v9_map and rd in vix_map and vix_map[rd] != 0:
                    exp_r = v9_map[rd] / vix_map[rd]
                    if isinstance(rv, (int, float)) and abs(rv - exp_r) > 0.005:
                        self.err(f"desk-vol-positioning.json: VIX9D_VIX_RATIO={rv} != {v9_map[rd]}/{vix_map[rd]}={exp_r:.4f} on {rd}")
                elif rd:
                    self.err(f"desk-vol-positioning.json: VIX9D_VIX_RATIO latest date {rd} missing from VIX9D or VIXCLS")

        # v4.2 SMH Semiconductor Spot Lens bounds & unit checks
        if isinstance(d_series, dict):
            smh_s = d_series.get("SMH", {})
            if isinstance(smh_s, dict):
                if smh_s.get("unit") != "USD":
                    self.err(f"desk-vol-positioning.json: SMH unit must be 'USD', got {smh_s.get('unit')!r}")
                if smh_s.get("status") == "ok":
                    sv = smh_s.get("latest", {}).get("value")
                    if not isinstance(sv, (int, float)) or not (10.0 <= sv <= 10000.0):
                        self.err(f"desk-vol-positioning.json: SMH={sv} outside plausible [10, 10000] USD")
            smh_spy_s = d_series.get("SMH_SPY_RATIO", {})
            if isinstance(smh_spy_s, dict):
                if smh_spy_s.get("unit") != "ratio":
                    self.err(f"desk-vol-positioning.json: SMH_SPY_RATIO unit must be 'ratio', got {smh_spy_s.get('unit')!r}")
                if smh_spy_s.get("status") == "ok":
                    rv = smh_spy_s.get("latest", {}).get("value")
                    if not isinstance(rv, (int, float)) or not (0.05 <= rv <= 5.0):
                        self.err(f"desk-vol-positioning.json: SMH_SPY_RATIO={rv} outside plausible [0.05, 5.0]")
            smh_rv_s = d_series.get("SMH_RV_20D", {})
            if isinstance(smh_rv_s, dict):
                if smh_rv_s.get("unit") != "%":
                    self.err(f"desk-vol-positioning.json: SMH_RV_20D unit must be '%', got {smh_rv_s.get('unit')!r}")
                if smh_rv_s.get("status") == "ok":
                    vv = smh_rv_s.get("latest", {}).get("value")
                    if not isinstance(vv, (int, float)) or not (2.0 <= vv <= 250.0):
                        self.err(f"desk-vol-positioning.json: SMH_RV_20D={vv} outside plausible [2%, 250%]")

        # Optional/v4.1 DTCC CFTC 5Y CDX check
        cdx = doc.get("cdx_credit")
        if cdx is not None:
            if not isinstance(cdx, dict):
                self.err("desk-vol-positioning.json.cdx_credit: must be object")
            else:
                if cdx.get("status") not in ALLOWED_STATUS:
                    self.err(f"desk-vol-positioning.json.cdx_credit.status invalid: {cdx.get('status')!r}")
                indices = cdx.get("indices")
                if not isinstance(indices, dict):
                    self.err("desk-vol-positioning.json.cdx_credit.indices: must be object")
                else:
                    for cid, cobj in indices.items():
                        if not isinstance(cobj, dict):
                            self.err(f"desk-vol-positioning.json.cdx_credit.indices.{cid}: must be object")
                            continue
                        self.validate_history_list(
                            cobj.get("history") or [], f"desk-vol-positioning.json.cdx_credit.indices.{cid}.history"
                        )

    def _validate_inflation(self, doc: Any) -> None:
        if not isinstance(doc, dict):
            return
        for key in ("cpi_breakdown", "pce_breakdown", "ppi_breakdown"):
            if key not in doc or not isinstance(doc[key], dict):
                self.err(f"inflation.json: missing or invalid '{key}'")

        # Optional/v2.3 Cleveland Fed Inflation Nowcasting object
        nowcast = doc.get("nowcast")
        if nowcast is not None:
            if not isinstance(nowcast, dict):
                self.err("inflation.json.nowcast: must be object")
            else:
                for nk in ("source", "status", "updated_date", "monthly"):
                    if nk not in nowcast:
                        self.err(f"inflation.json.nowcast: missing '{nk}'")
                if nowcast.get("status") not in ALLOWED_STATUS:
                    self.err(f"inflation.json.nowcast.status: invalid value {nowcast.get('status')!r}")
                upd = nowcast.get("updated_date")
                if upd is not None and (not isinstance(upd, str) or not DATE_RE.match(upd)):
                    self.err(f"inflation.json.nowcast.updated_date: invalid format {upd!r}")
                monthly = nowcast.get("monthly")
                if not isinstance(monthly, list):
                    self.err("inflation.json.nowcast.monthly: must be list")
                else:
                    ym_re = re.compile(r"^\d{4}-\d{2}$")
                    nc_num_keys = (
                        "cpi_mom", "cpi_yoy", "core_cpi_mom", "core_cpi_yoy",
                        "pce_mom", "pce_yoy", "core_pce_mom", "core_pce_yoy",
                    )
                    for idx, row in enumerate(monthly):
                        if not isinstance(row, dict):
                            self.err(f"inflation.json.nowcast.monthly[{idx}]: must be object")
                            continue
                        per = row.get("period")
                        if not isinstance(per, str) or not ym_re.match(per):
                            self.err(f"inflation.json.nowcast.monthly[{idx}].period invalid: {per!r}")
                        for k in nc_num_keys:
                            if k not in row:
                                self.err(f"inflation.json.nowcast.monthly[{idx}]: missing '{k}'")
                            else:
                                v = row[k]
                                if v is not None and (not isinstance(v, (int, float)) or isinstance(v, bool)):
                                    self.err(f"inflation.json.nowcast.monthly[{idx}].{k}: invalid value {v!r}")

        bd_hist_nodes = 0

        def check_bd_histories(obj: Any, ctx: str) -> None:
            nonlocal bd_hist_nodes
            if not isinstance(obj, dict):
                return
            if isinstance(obj.get("history"), list) and len(obj["history"]) >= 12:
                bd_hist_nodes += 1
            for hk in ("history", "history_mom", "history_3m_ann"):
                if hk in obj:
                    self.validate_history_list(obj.get(hk), f"{ctx}.{hk}")

        cpi_bd = doc.get("cpi_breakdown")
        if isinstance(cpi_bd, dict) and isinstance(cpi_bd.get("tree"), dict):
            def walk_cpi(node: Any, ctx: str) -> None:
                if not isinstance(node, dict):
                    return
                check_bd_histories(node, ctx)
                for idx, ch in enumerate(node.get("children", []) or []):
                    cid = ch.get("id", idx) if isinstance(ch, dict) else idx
                    walk_cpi(ch, f"{ctx}.children[{cid}]")
            walk_cpi(cpi_bd["tree"], "inflation.json.cpi_breakdown.tree")

        pce_bd = doc.get("pce_breakdown")
        if isinstance(pce_bd, dict):
            check_bd_histories(pce_bd.get("supercore"), "inflation.json.pce_breakdown.supercore")
            for idx, it in enumerate(pce_bd.get("items", []) or []):
                iid = it.get("id", idx) if isinstance(it, dict) else idx
                check_bd_histories(it, f"inflation.json.pce_breakdown.items[{iid}]")

        ppi_bd = doc.get("ppi_breakdown")
        if isinstance(ppi_bd, dict):
            check_bd_histories(ppi_bd.get("core_bls"), "inflation.json.ppi_breakdown.core_bls")
            check_bd_histories(ppi_bd.get("core_wallstreet"), "inflation.json.ppi_breakdown.core_wallstreet")
            for idx, it in enumerate(ppi_bd.get("items", []) or []):
                iid = it.get("id", idx) if isinstance(it, dict) else idx
                check_bd_histories(it, f"inflation.json.ppi_breakdown.items[{iid}]")

        if self.strict_gate and bd_hist_nodes < 27:
            self.err(
                f"[STRICT-GATE] inflation.json breakdown nodes with >=12M history = {bd_hist_nodes} < 27"
            )

        # Optional/v4.1 EIA 5Y seasonal energy inventories check
        ei = doc.get("energy_inventories")
        if ei is not None:
            if not isinstance(ei, dict):
                self.err("inflation.json.energy_inventories: must be object")
            else:
                if ei.get("status") not in ALLOWED_STATUS:
                    self.err(f"inflation.json.energy_inventories.status invalid: {ei.get('status')!r}")
                for key_inv in ("crude_commercial", "gasoline_total"):
                    inv_obj = ei.get(key_inv)
                    if not isinstance(inv_obj, dict):
                        self.err(f"inflation.json.energy_inventories.{key_inv}: must be object")
                        continue
                    r52 = inv_obj.get("recent_52w")
                    if not isinstance(r52, list):
                        self.err(f"inflation.json.energy_inventories.{key_inv}.recent_52w: must be list")
                    elif inv_obj.get("status") == "ok" and len(r52) < 26:
                        self.err(f"inflation.json.energy_inventories.{key_inv}.recent_52w too short: {len(r52)}")

    def _validate_labor(self, doc: Any) -> None:
        if not isinstance(doc, dict):
            return
        for key in ("nfp_breakdown", "eci_detail"):
            if key not in doc or not isinstance(doc[key], dict):
                self.err(f"labor.json: missing or invalid '{key}'")
        if isinstance(doc.get("eci_detail"), dict) and doc["eci_detail"].get("priority") != "secondary":
            self.err("labor.json.eci_detail.priority must be 'secondary'")
        eci_series = doc.get("series", {}).get("ECI_YOY", {})
        if isinstance(eci_series, dict) and eci_series.get("priority") != "secondary":
            self.err("labor.json.series.ECI_YOY.priority must be 'secondary'")

    def _validate_growth(self, doc: Any) -> None:
        if not isinstance(doc, dict):
            return
        gc = doc.get("gdp_components")
        if not isinstance(gc, dict):
            self.err("growth.json: missing or invalid 'gdp_components'")
        elif gc.get("priority") != "secondary":
            self.err("growth.json.gdp_components.priority must be 'secondary'")

    def _validate_schedule(self, doc: Any) -> None:
        if not isinstance(doc, dict):
            return
        for key in ("rows", "meta", "events"):
            if key not in doc:
                self.err(f"schedule.json: missing '{key}'")
        events = doc.get("events")
        if isinstance(events, list):
            req = {
                "id",
                "title",
                "indicator",
                "tier",
                "release_utc",
                "release_et",
                "release_bjt",
                "period",
                "source",
                "previous",
                "consensus",
                "actual",
                "status",
            }
            seen_monthly_periods: set[tuple[str, str]] = set()
            monthly_inds = {"NFP", "CPI", "PPI", "PCE"}
            allowed_surprise_tones = {None, "hot", "cool", "inline", "neutral"}
            for idx, ev in enumerate(events):
                if not isinstance(ev, dict):
                    self.err(f"schedule.json.events[{idx}]: must be object")
                    continue
                missing = req - set(ev.keys())
                if missing:
                    self.err(f"schedule.json.events[{idx}]: missing keys {sorted(missing)}")
                ind = str(ev.get("indicator") or "")
                per = str(ev.get("period") or "")
                st = str(ev.get("status") or "")
                if ind in monthly_inds and st != "no_release" and per:
                    pair = (ind, per)
                    if pair in seen_monthly_periods:
                        self.err(
                            f"schedule.json.events[{idx}]: duplicate period {per!r} for monthly indicator {ind!r} (id={ev.get('id')})"
                        )
                    seen_monthly_periods.add(pair)
                if ev.get("surprise_tone") not in allowed_surprise_tones:
                    self.err(
                        f"schedule.json.events[{idx}]: invalid surprise_tone {ev.get('surprise_tone')!r}"
                    )

    def _validate_fed_speakers(self, doc: Any) -> None:
        if not isinstance(doc, dict):
            return
        for k in ("stance_scoring_status", "meta", "methodology", "summary", "officials", "speeches"):
            if k not in doc:
                self.err(f"fed-speakers.json: missing top-level key '{k}'")
        if doc.get("stance_scoring_status") != "deprecated_factual_only":
            self.err(
                f"fed-speakers.json.stance_scoring_status must be 'deprecated_factual_only', got {doc.get('stance_scoring_status')!r}"
            )
        summary = doc.get("summary")
        if isinstance(summary, dict):
            for sk in ("weighted_stance_score", "avg_stance_score", "core_trio_score"):
                if sk not in summary:
                    self.err(f"fed-speakers.json.summary: missing '{sk}'")
                elif summary.get(sk) is not None:
                    self.err(f"fed-speakers.json.summary.{sk}: must be null when stance scoring is deprecated (got {summary.get(sk)!r})")
        officials = doc.get("officials")
        if not isinstance(officials, list):
            self.err("fed-speakers.json.officials: must be list")
        else:
            active_actual = sum(1 for o in officials if isinstance(o, dict) and o.get("is_active_member") is True)
            if isinstance(summary, dict):
                if summary.get("active_officials_count") != active_actual:
                    self.err(
                        f"fed-speakers.json.summary.active_officials_count={summary.get('active_officials_count')} != actual active={active_actual}"
                    )
                if summary.get("officials_count") != active_actual:
                    self.err(
                        f"fed-speakers.json.summary.officials_count={summary.get('officials_count')} must equal active_officials_count={active_actual} (former officials must be excluded)"
                    )
            for idx, off in enumerate(officials):
                if not isinstance(off, dict):
                    self.err(f"fed-speakers.json.officials[{idx}]: must be object")
                    continue
                for ok in (
                    "id",
                    "name_zh",
                    "name_en",
                    "role_zh",
                    "policy_weight",
                    "is_active_member",
                    "latest_date",
                    "latest_policy_date",
                    "days_since_latest_policy",
                    "is_stale_speech",
                    "speeches_last_90d_count",
                    "topic_tags",
                    "latest_score",
                    "stance_score",
                    "trajectory",
                ):
                    if ok not in off:
                        self.err(f"fed-speakers.json.officials[{idx}]: missing '{ok}'")
                pw = off.get("policy_weight")
                if not isinstance(pw, (int, float)) or isinstance(pw, bool) or pw <= 0:
                    self.err(f"fed-speakers.json.officials[{idx}].policy_weight invalid: {pw!r}")
                if off.get("latest_score") is not None or off.get("stance_score") is not None:
                    self.err(f"fed-speakers.json.officials[{idx}]: deprecated stance score must be null")
                if not isinstance(off.get("topic_tags"), list):
                    self.err(f"fed-speakers.json.officials[{idx}].topic_tags: must be list")

        speeches = doc.get("speeches")
        if not isinstance(speeches, list):
            self.err("fed-speakers.json.speeches: must be list")
        else:
            for idx, sp in enumerate(speeches):
                if not isinstance(sp, dict):
                    self.err(f"fed-speakers.json.speeches[{idx}]: must be object")
                    continue
                for sk in (
                    "id",
                    "date",
                    "official_id",
                    "speaker_zh",
                    "title",
                    "url",
                    "is_policy_relevant",
                    "topic_tags",
                    "digest_zh",
                    "stance_score",
                    "quotes",
                ):
                    if sk not in sp:
                        self.err(f"fed-speakers.json.speeches[{idx}]: missing '{sk}'")
                d = sp.get("date")
                if not isinstance(d, str) or not DATE_RE.match(d):
                    self.err(f"fed-speakers.json.speeches[{idx}].date invalid: {d!r}")
                if sp.get("stance_score") is not None:
                    self.err(f"fed-speakers.json.speeches[{idx}].stance_score: must be null when deprecated")
                url = sp.get("url")
                if not isinstance(url, str) or not url.startswith("https://"):
                    self.err(f"fed-speakers.json.speeches[{idx}].url must be https://, got {url!r}")

    def _validate_overview(self, doc: Any) -> None:
        if not isinstance(doc, dict):
            return
        for key in ("as_of_date", "generated_at", "regime", "divergences", "thermometers", "transmission_chain", "next_tier1_events"):
            if key not in doc:
                self.err(f"overview.json: missing '{key}'")

        regime = doc.get("regime")
        if isinstance(regime, dict):
            for k in (
                "growth_score",
                "inflation_score",
                "inflation_momentum_delta",
                "inflation_momentum_label",
                "growth_momentum_delta",
                "growth_momentum_label",
                "quadrant",
                "quadrant_label",
                "basis_note",
                "trajectory",
            ):
                if k not in regime:
                    self.err(f"overview.json.regime: missing '{k}'")
            if regime.get("quadrant") not in ALLOWED_QUADRANTS:
                self.err(f"overview.json.regime.quadrant: invalid value {regime.get('quadrant')!r}")
            ip = regime.get("inflection_pulse")
            if not isinstance(ip, dict):
                self.err("overview.json.regime: missing 'inflection_pulse' object")
            else:
                for ik in (
                    "nfp_latest_k",
                    "nfp_3m_avg_k",
                    "gdpnow_value",
                    "ccsa_yoy",
                    "icsa_latest_k",
                    "iwm_spy_pct_5y",
                    "high_freq_deceleration_warning",
                    "warning_label",
                ):
                    if ik not in ip:
                        self.err(f"overview.json.regime.inflection_pulse: missing '{ik}'")

        divs = doc.get("divergences")
        expected_div_ids = [
            "policy_vs_market",
            "hard_data_vs_credit_breadth",
            "yields_vs_copper_gold",
            "liquidity_vs_vol",
            "sticky_inflation_vs_commodities",
        ]
        allowed_div_status = {"divergence", "mild_split", "aligned", "na"}
        if not isinstance(divs, list) or len(divs) != 5:
            self.err("overview.json.divergences: must be list of exactly 5 items")
        else:
            got_div_ids = [d.get("id") if isinstance(d, dict) else None for d in divs]
            if got_div_ids != expected_div_ids:
                self.err(f"overview.json.divergences: expected ids {expected_div_ids}, got {got_div_ids}")
            for idx, d in enumerate(divs):
                if not isinstance(d, dict):
                    self.err(f"overview.json.divergences[{idx}]: must be object")
                    continue
                for dk in ("id", "title", "status", "status_label", "left_leg", "right_leg", "objective_note", "target_route"):
                    if dk not in d:
                        self.err(f"overview.json.divergences[{idx}]: missing '{dk}'")
                if d.get("status") not in allowed_div_status:
                    self.err(f"overview.json.divergences[{idx}].status invalid: {d.get('status')!r}")
                for leg_k in ("left_leg", "right_leg"):
                    leg = d.get(leg_k)
                    if not isinstance(leg, dict) or not all(k in leg for k in ("label", "value", "tone")):
                        self.err(f"overview.json.divergences[{idx}].{leg_k}: malformed leg object")
                if d.get("id") == "policy_vs_market":
                    lv = str((d.get("left_leg") or {}).get("value") or "")
                    if "加权表态" in lv:
                        self.err("overview.json.divergences[policy_vs_market]: must be decoupled from speaker keyword scores")

        thermos = doc.get("thermometers")
        expected_ids = ["rates_policy", "usd_liquidity", "vol_credit", "growth_inflation"]
        if not isinstance(thermos, list) or len(thermos) != 4:
            self.err("overview.json.thermometers: must be list of exactly 4 items")
        else:
            actual_ids = [t.get("id") if isinstance(t, dict) else None for t in thermos]
            if actual_ids != expected_ids:
                self.err(f"overview.json.thermometers: expected ids {expected_ids}, got {actual_ids}")
            for t in thermos:
                if not isinstance(t, dict):
                    continue
                if t.get("status_tone") not in ALLOWED_THERMO_TONES:
                    self.err(f"overview.json.thermometers.{t.get('id')}: invalid status_tone {t.get('status_tone')!r}")
                if t.get("id") == "usd_liquidity":
                    sec_labels = [m.get("label", "") for m in t.get("secondary_metrics", []) if isinstance(m, dict)]
                    has_tga = any("TGA" in lbl for lbl in sec_labels)
                    if not has_tga:
                        self.err("overview.json.thermometers.usd_liquidity.secondary_metrics must include TGA balance/delta")

        chain = doc.get("transmission_chain")
        expected_stages = [
            (1, "leading_market"),
            (2, "real_activity"),
            (3, "fed_policy"),
            (4, "risk_assets"),
        ]
        if not isinstance(chain, list) or len(chain) != 4:
            self.err("overview.json.transmission_chain: must be list of 4 stages")
        else:
            got_stages = [(c.get("stage"), c.get("id")) if isinstance(c, dict) else None for c in chain]
            if got_stages != expected_stages:
                self.err(f"overview.json.transmission_chain: expected {expected_stages}, got {got_stages}")

        nxt = doc.get("next_tier1_events")
        if not isinstance(nxt, list) or len(nxt) > 6:
            self.err("overview.json.next_tier1_events: must be list of at most 6 items")

    def _validate_manifest(self, doc: Any, unique_series: dict[str, dict[str, Any]]) -> None:
        if not isinstance(doc, dict):
            return
        if doc.get("schema_version") != "2.0":
            self.err(f"manifest.json: schema_version must be '2.0', got {doc.get('schema_version')!r}")
        for k in ("generated_at", "as_of_date", "sources", "files", "coverage_summary"):
            if k not in doc:
                self.err(f"manifest.json: missing '{k}'")
        cs = doc.get("coverage_summary")
        if isinstance(cs, dict):
            ok_n = sum(1 for s in unique_series.values() if s.get("status") == "ok")
            part_n = sum(1 for s in unique_series.values() if s.get("status") == "partial")
            unav_n = sum(1 for s in unique_series.values() if s.get("status") == "unavailable")
            if cs.get("total_series") != len(unique_series):
                self.err(f"manifest.json.coverage_summary.total_series={cs.get('total_series')} != {len(unique_series)}")
            if cs.get("ok") != ok_n or cs.get("partial") != part_n or cs.get("unavailable") != unav_n:
                self.err(
                    f"manifest.json.coverage_summary mismatch: reported ({cs.get('ok')},{cs.get('partial')},{cs.get('unavailable')}) "
                    f"vs actual ({ok_n},{part_n},{unav_n})"
                )
            sub_unav = cs.get("subfields_unavailable")
            if sub_unav is not None:
                if not isinstance(sub_unav, list):
                    self.err("manifest.json.coverage_summary.subfields_unavailable: must be list")
                else:
                    for idx, item in enumerate(sub_unav):
                        if not isinstance(item, dict) or not all(k in item for k in ("path", "status", "reason")):
                            self.err(f"manifest.json.coverage_summary.subfields_unavailable[{idx}]: malformed entry")
        ac = doc.get("api_contract")
        if ac is not None:
            if not isinstance(ac, dict):
                self.err("manifest.json.api_contract: must be object")
            else:
                for ak in ("base_url", "schema_version", "refresh_schedule_summary", "endpoints"):
                    if ak not in ac:
                        self.err(f"manifest.json.api_contract: missing '{ak}'")
                eps = ac.get("endpoints")
                if not isinstance(eps, list) or len(eps) < 9:
                    self.err("manifest.json.api_contract.endpoints: must list all core v2 JSON endpoints")
                else:
                    for idx, ep in enumerate(eps):
                        if not isinstance(ep, dict):
                            self.err(f"manifest.json.api_contract.endpoints[{idx}]: must be object")
                            continue
                        for ek in ("file", "url", "role", "cadence", "read_priority", "bytes", "key_fields"):
                            if ek not in ep:
                                self.err(f"manifest.json.api_contract.endpoints[{idx}]: missing '{ek}'")
        elif self.strict_gate:
            self.err("[STRICT-GATE] manifest.json: missing required 'api_contract' object")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate Macro Dashboard JSON datasets & publish circuit breaker.")
    parser.add_argument(
        "--strict-gate",
        action="store_true",
        help="Enable strict CI publish circuit breaker (coverage floor, compact single-line JSON, <=3.0 MiB, breakdown completeness).",
    )
    parser.add_argument(
        "--min-ok",
        type=int,
        default=DEFAULT_STRICT_MIN_OK,
        help=f"Minimum ok unique series required under --strict-gate (default: {DEFAULT_STRICT_MIN_OK}).",
    )
    parser.add_argument(
        "--min-ok-ratio",
        type=float,
        default=DEFAULT_STRICT_MIN_OK_RATIO,
        help=f"Minimum ok series ratio required under --strict-gate (default: {DEFAULT_STRICT_MIN_OK_RATIO}).",
    )
    parser.add_argument(
        "--max-total-bytes",
        type=int,
        default=DEFAULT_STRICT_MAX_TOTAL_BYTES,
        help=f"Maximum total bytes across data/*.json under --strict-gate (default: {DEFAULT_STRICT_MAX_TOTAL_BYTES}).",
    )
    parser.add_argument(
        "--data-dir",
        type=str,
        default=DATA_DIR,
        help="Directory containing data/*.json (default: repository data/).",
    )
    args = parser.parse_args(argv)
    return Validator(
        data_dir=args.data_dir,
        strict_gate=args.strict_gate,
        min_ok=args.min_ok,
        min_ok_ratio=args.min_ok_ratio,
        max_total_bytes=args.max_total_bytes,
    ).validate_all()


if __name__ == "__main__":
    sys.exit(main())
