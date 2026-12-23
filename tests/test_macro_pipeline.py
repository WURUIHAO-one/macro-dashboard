#!/usr/bin/env python3
"""Offline unit tests for Macro Dashboard quantitative, cleansing & circuit-breaker logic.

Zero network dependencies; uses Python standard library unittest + synthetic offline fixtures.
Runnable via:
    python -m unittest discover -s tests -v
    pytest -v
"""

from __future__ import annotations

import datetime
import json
import math
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.join(ROOT_DIR, "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import fetch_macro as fm  # noqa: E402
import stage_pages as sp  # noqa: E402
import validate_data as vd  # noqa: E402


def _make_daily_series(
    series_id: str,
    values: list[float],
    *,
    start_date: str = "2026-01-02",
    unit: str = "%",
    pillar: str = "markets",
    frequency: str = "daily",
    long_history: list[dict] | None = None,
) -> dict:
    d0 = datetime.date.fromisoformat(start_date)
    hist = []
    cur = d0
    for v in values:
        while cur.weekday() >= 5:
            cur += datetime.timedelta(days=1)
        hist.append({"date": cur.isoformat(), "value": v})
        cur += datetime.timedelta(days=1)
    return fm.build_series_v2(
        series_id=series_id,
        name=series_id,
        en_name=series_id,
        pillar=pillar,
        tier="market",
        priority="primary",
        unit=unit,
        delta_unit=unit,
        frequency=frequency,
        source="FRED",
        source_series=series_id,
        direction_semantics="neutral",
        description="synthetic test series",
        thresholds=[],
        history=hist,
        long_history=long_history,
        digits=3,
    )


class TestZQFuturesAndCleanMonth(unittest.TestCase):
    def test_zq_rate_inversion_and_clean_month_skip(self) -> None:
        # 8 synthetic monthly ZQ contracts covering 2027-01..2027-08 (price -> implied = 100 - price)
        prices = {
            "2027-01": 96.250,  # 3.750%
            "2027-02": 96.375,  # 3.625% (clean month after Jan 27 FOMC)
            "2027-03": 96.400,  # 3.600%
            "2027-04": 96.500,  # 3.500% (clean month after Mar 17 FOMC)
            "2027-05": 96.600,  # 3.400% (clean month after Apr 28 FOMC)
            "2027-06": 96.650,  # 3.350%
            "2027-07": 96.750,  # 3.250%
            "2027-12": 96.900,  # 3.100%
            "2028-01": 97.000,  # 3.000%
        }
        zq_raw = []
        for ym, px in prices.items():
            yr, mo = int(ym[:4]), int(ym[5:7])
            sym = f"ZQ{fm.ZQ_MONTH_CODES[mo]}{yr % 100:02d}.CBT"
            implied = round(100.0 - px, 3)
            zq_raw.append(
                {
                    "symbol": sym,
                    "ym": ym,
                    "year": yr,
                    "month": mo,
                    "date": fm.TODAY_UTC.isoformat(),
                    "price": px,
                    "implied_rate": implied,
                    "recent_implied": [(f"2026-12-{10 + i:02d}", implied) for i in range(6)],
                }
            )
        fomc_structured = {"sep_median": [{"year": str(fm.TODAY_UTC.year + 1), "precise": 3.50}]}
        schedule_events = [
            {"indicator": "FOMC", "status": "scheduled", "release_et": "2027-01-27 14:00 ET"},
            {"indicator": "FOMC", "status": "scheduled", "release_et": "2027-03-10 14:00 ET"},
            {"indicator": "FOMC", "status": "scheduled", "release_et": "2027-04-28 14:00 ET"},
        ]
        tr_fwds = {"date": fm.TODAY_UTC.isoformat(), "fwd_3m3m": 3.6, "fwd_6m6m": 3.4, "fwd_1y1y": 3.2}
        doc, streak = fm.build_market_implied_path(zq_raw, tr_fwds, [], fomc_structured, schedule_events, 3.875)

        self.assertEqual(doc["source"], "CME_ZQ_Futures")
        self.assertEqual(doc["freshness"], "live")
        # Check rate inversion 100 - close
        self.assertAlmostEqual(doc["contracts"][0]["implied_rate"], 3.75, places=3)
        by_meeting = {m["meeting_date"]: m for m in doc["meeting_implied"]}
        # Jan 27 (>15th) MUST jump to Feb clean month (ZQG27.CBT, 3.625%)
        self.assertTrue(by_meeting["2027-01-27"]["jumped_clean_month"])
        self.assertEqual(by_meeting["2027-01-27"]["clean_month_ym"], "2027-02")
        self.assertAlmostEqual(by_meeting["2027-01-27"]["implied_rate"], 3.625, places=3)
        # Mar 10 (<=15th) MUST stay on Mar contract (ZQH27.CBT, 3.600%)
        self.assertFalse(by_meeting["2027-03-10"]["jumped_clean_month"])
        self.assertEqual(by_meeting["2027-03-10"]["clean_month_ym"], "2027-03")
        # Apr 28 (>15th) MUST jump to May clean month
        self.assertTrue(by_meeting["2027-04-28"]["jumped_clean_month"])
        self.assertEqual(by_meeting["2027-04-28"]["clean_month_ym"], "2027-05")
        # Market 3.00% vs SEP 3.50% -> -50bp gap across 6 trailing days
        self.assertEqual(doc["market_vs_sep_gap_bps"], -50.0)
        self.assertEqual(streak, 6)

    def test_zq_insufficient_contracts_triggers_treasury_fallback(self) -> None:
        tr_fwds = {"date": fm.TODAY_UTC.isoformat(), "fwd_3m3m": 3.6, "fwd_6m6m": 3.4, "fwd_1y1y": 3.2}
        fomc_structured = {"sep_median": [{"year": str(fm.TODAY_UTC.year + 1), "precise": 3.50}]}
        doc, _ = fm.build_market_implied_path([], tr_fwds, [], fomc_structured, [], 3.85)
        self.assertEqual(doc["source"], "Treasury_Forward_Fallback")
        self.assertEqual(doc["freshness"], "fallback")


class TestReservesNormalizationAndBounds(unittest.TestCase):
    def test_millions_vs_billions_vs_trillions_normalization(self) -> None:
        # Millions USD -> Billions USD (BEA A191RC ~30,000,000 M USD)
        self.assertAlmostEqual(fm.normalize_to_billions_usd(30_000_000.0), 30_000.0, places=3)
        # Billions USD stays Billions USD (FRED GDP ~30,000 B USD, TLAACBW027SBOG ~24,000 B USD)
        self.assertAlmostEqual(fm.normalize_to_billions_usd(24_000.0), 24_000.0, places=3)
        # Trillions USD -> Billions USD
        self.assertAlmostEqual(fm.normalize_to_billions_usd(24.0), 24_000.0, places=3)

    def test_reserves_ratio_unit_plausibility_pass_and_fail(self) -> None:
        wres = [{"date": "2026-12-10", "value": 3.20}]  # 3.20 T USD = 3200 B USD
        bank_assets_b = [{"date": "2026-12-09", "value": 24_000.0}]  # 24,000 B USD -> 13.33%
        res = fm.compute_reserves_ratio_series(
            wres,
            bank_assets_b,
            label="RESERVES_BANK_ASSETS_RATIO",
            min_bound_pct=5.0,
            max_bound_pct=30.0,
            max_denom_lag_days=21,
        )
        self.assertEqual(len(res), 1)
        self.assertAlmostEqual(res[0]["value"], 13.33, places=2)

        # GDP in Millions USD (30,000,000 M USD) normalized -> 3200 / 30000 = 10.67%
        gdp_m = [{"date": "2026-10-01", "value": 30_000_000.0}]
        res_gdp = fm.compute_reserves_ratio_series(
            wres,
            gdp_m,
            label="RESERVES_GDP_RATIO",
            min_bound_pct=3.0,
            max_bound_pct=25.0,
            max_denom_lag_days=180,
        )
        self.assertAlmostEqual(res_gdp[0]["value"], 10.67, places=2)

        # Corrupted denominator (e.g., 10x scale bug -> 133.3% > 30%) MUST raise ValueError
        bad_denom = [{"date": "2026-12-09", "value": 2_400.0}]
        with self.assertRaises(ValueError):
            fm.compute_reserves_ratio_series(
                wres,
                bad_denom,
                label="RESERVES_BANK_ASSETS_RATIO",
                min_bound_pct=5.0,
                max_bound_pct=30.0,
                max_denom_lag_days=21,
            )


class TestFredMissingValuesAndCpSpread(unittest.TestCase):
    def test_fred_dot_and_empty_skipped_without_truncating_cp_tbill(self) -> None:
        self.assertIsNone(fm.safe_float("."))
        self.assertIsNone(fm.safe_float(""))
        self.assertIsNone(fm.safe_float("NaN"))
        self.assertEqual(fm.safe_float("4.35"), 4.35)

        mock_fred_json = json.dumps(
            {
                "observations": [
                    {"date": "2026-12-10", "value": "4.55"},
                    {"date": "2026-12-11", "value": "."},
                    {"date": "2026-12-14", "value": ""},
                    {"date": "2026-12-15", "value": "4.60"},
                    {"date": "2026-12-16", "value": "4.62"},
                ]
            }
        ).encode("utf-8")

        with mock.patch.object(fm, "http_get", return_value=mock_fred_json):
            cp_pts = fm.fetch_fred_api_series("DCPF3M", "fake_key", "2026-01-01")

        # Only valid days kept; "." and "" skipped cleanly
        self.assertEqual([d for d, _ in cp_pts], ["2026-12-10", "2026-12-15", "2026-12-16"])

        tbill_pts = [
            ("2026-12-10", 4.30),
            ("2026-12-11", 4.31),
            ("2026-12-14", 4.32),
            ("2026-12-15", 4.33),
            ("2026-12-16", 4.34),
        ]
        spread = fm.compute_cp_tbill_spread(cp_pts, tbill_pts, max_lag_days=3)
        # Curve continues past missing days (not truncated at 2026-12-11!)
        self.assertEqual([p["date"] for p in spread], ["2026-12-10", "2026-12-15", "2026-12-16"])
        self.assertAlmostEqual(spread[0]["value"], 25.0, places=1)
        self.assertAlmostEqual(spread[-1]["value"], 28.0, places=1)


class Test20YScalarsAnd5YTruncation(unittest.TestCase):
    def test_20y_stats_under_10y_guard_and_5y_history_truncation(self) -> None:
        # Short history (<10y span): MUST return (None, None, None)
        short_hist = [
            {"date": (datetime.date(2020, 1, 1) + datetime.timedelta(days=30 * i)).isoformat(), "value": 2.0 + i * 0.05}
            for i in range(60)
        ]
        self.assertEqual(fm.compute_20y_stats(short_hist), (None, None, None))

        # Full 20Y history (2006..2026): computes scalar p20 & z20, while build_series_v2 truncates history to 5Y
        long_hist = []
        d = datetime.date(2006, 1, 15)
        for i in range(250):
            long_hist.append({"date": d.isoformat(), "value": 2.0 + (i % 20) * 0.1})
            yr = d.year + (d.month // 12)
            mo = (d.month % 12) + 1
            d = datetime.date(yr, mo, 15)
        long_hist[-1]["value"] = 5.0  # Extreme high latest point

        p20, z20, yrs = fm.compute_20y_stats(long_hist)
        self.assertIsNotNone(p20)
        self.assertIsNotNone(z20)
        self.assertGreaterEqual(p20, 99.0)
        self.assertGreater(z20, 2.0)
        self.assertGreaterEqual(yrs, 19.0)

        s = fm.build_series_v2(
            series_id="DFII10",
            name="10Y Real Yield",
            en_name="10Y TIPS",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="%",
            delta_unit="bps",
            frequency="daily",
            source="FRED",
            source_series="DFII10",
            direction_semantics="higher_is_tighter",
            description="test",
            thresholds=[],
            history=long_hist,
            long_history=long_hist,
        )
        # Serialized history MUST be truncated to <= 5Y cutoff (no 2006..2019 leakage)
        self.assertGreaterEqual(s["history"][0]["date"], fm.HISTORY_CUTOFF_5Y)
        self.assertEqual(s["latest"]["percentile_20y"], p20)
        self.assertEqual(s["latest"]["zscore_20y"], z20)
        self.assertEqual(s["latest"]["regime_basis"], "20y_structural")


class TestRegimeAndDivergenceRadar(unittest.TestCase):
    def _build_regime_inputs(
        self,
        *,
        core_pce: float,
        core_pce_3m: float,
        sahm: float,
        unrate: float,
        gdp: float,
        rrsfs_yoy: float,
    ) -> tuple[dict, dict, dict]:
        dates = ["2025-11-01", "2025-12-01"] + [f"2026-{m:02d}-01" for m in range(1, 13)]
        inf_pce = fm.build_series_v2(
            series_id="PCE_CORE_YOY",
            name="Core PCE",
            en_name="Core PCE",
            pillar="inflation",
            tier="coincident",
            priority="primary",
            unit="%",
            delta_unit="pp",
            frequency="monthly",
            source="BEA",
            source_series="PCEPILFE",
            direction_semantics="higher_is_hotter",
            description="test",
            thresholds=[],
            history=[{"date": d, "value": core_pce} for d in dates],
            history_3m_ann=[{"date": d, "value": core_pce_3m} for d in dates],
        )
        inf_cpi = fm.build_series_v2(
            series_id="CPI_CORE_YOY",
            name="Core CPI",
            en_name="Core CPI",
            pillar="inflation",
            tier="coincident",
            priority="primary",
            unit="%",
            delta_unit="pp",
            frequency="monthly",
            source="BLS",
            source_series="CUSR0000SA0L1E",
            direction_semantics="higher_is_hotter",
            description="test",
            thresholds=[],
            history=[{"date": d, "value": core_pce} for d in dates],
            history_3m_ann=[{"date": d, "value": core_pce_3m} for d in dates],
        )
        empty = {"history": [], "latest": {}}
        inflation_series = {
            "PCE_CORE_YOY": inf_pce,
            "CPI_CORE_YOY": inf_cpi,
            "TRIMMED_PCE": empty,
            "MEDIAN_CPI": empty,
        }
        labor_series = {
            "SAHMREALTIME": {"history": [{"date": d, "value": sahm} for d in dates], "latest": {"value": sahm}},
            "UNRATE": {"history": [{"date": d, "value": unrate} for d in dates], "latest": {"value": unrate}},
            "CCSA": {"history": [], "latest": {}},
        }
        growth_series = {
            "GDP_REAL_QOQ_SAAR": {"history": [{"date": d, "value": gdp} for d in dates], "latest": {"value": gdp}},
            "GDPNOW": {"history": [{"date": d, "value": gdp + 0.8} for d in dates], "latest": {"value": gdp + 0.8}},
            "RRSFS": {
                "history": [{"date": d, "value": rrsfs_yoy} for d in dates],
                "latest": {"value": rrsfs_yoy, "yoy": rrsfs_yoy, "ann_3m": rrsfs_yoy + 0.9},
            },
            "INDPRO": {"history": [{"date": d, "value": 100.0 + i * 0.3} for i, d in enumerate(dates)], "latest": {}},
        }
        return inflation_series, labor_series, growth_series

    def test_four_quadrants_and_second_derivative_momentum(self) -> None:
        # Goldilocks: strong growth + tame inflation (2.1%, 3M 1.7% -> falling momentum -0.4pp)
        inf_s, lab_s, gr_s = self._build_regime_inputs(
            core_pce=2.1, core_pce_3m=1.7, sahm=0.10, unrate=3.9, gdp=2.8, rrsfs_yoy=2.0
        )
        reg = fm.compute_regime_model(inf_s, lab_s, gr_s, "2026-12-18")
        self.assertEqual(reg["quadrant"], "goldilocks")
        self.assertGreater(reg["growth_score"], 0)
        self.assertLess(reg["inflation_score"], 20)
        self.assertAlmostEqual(reg["inflation_momentum_delta"], -0.40, places=2)
        self.assertEqual(reg["inflation_momentum_label"], "边际回落")
        self.assertEqual(reg["growth_momentum_label"], "边际加速")
        # Verify INDPRO second-derivative (ind_3m_ann - ind_yoy) rather than raw ind_3m_ann (~+3.54% would push delta > +1.7pp)
        self.assertAlmostEqual(reg["growth_momentum_delta"], 0.55, places=1)

        # Stagflation: contraction growth (Sahm 0.65, UNRATE 5.5, GDP -0.5) + hot sticky inflation (3.4%, 3M 3.9%)
        inf_s2, lab_s2, gr_s2 = self._build_regime_inputs(
            core_pce=3.4, core_pce_3m=3.9, sahm=0.65, unrate=5.5, gdp=-0.5, rrsfs_yoy=-1.5
        )
        reg2 = fm.compute_regime_model(inf_s2, lab_s2, gr_s2, "2026-12-18")
        self.assertEqual(reg2["quadrant"], "stagflation")
        self.assertLess(reg2["growth_score"], 0)
        self.assertGreaterEqual(reg2["inflation_score"], 20)
        self.assertEqual(reg2["inflation_momentum_label"], "加速上行")

    def test_divergence_radar_strict_5d_threshold_and_zero_alert_quiet_state(self) -> None:
        # Build neutral aligned datasets -> MUST produce 0 triggered alerts
        neutral_30 = [1.0 + (i % 5) * 0.05 for i in range(30)]
        markets_series = {
            "BAMLH0A0HYM2": _make_daily_series("BAMLH0A0HYM2", [3.2 + (i % 4) * 0.05 for i in range(30)]),
            "DGS10": _make_daily_series("DGS10", [4.0 + (i % 4) * 0.05 for i in range(30)]),
            "ACM_TP10": _make_daily_series("ACM_TP10", [0.4 + (i % 4) * 0.03 for i in range(30)]),
            "RESERVES_BANK_ASSETS_RATIO": _make_daily_series("RESERVES_BANK_ASSETS_RATIO", [14.0] * 30),
            "RESERVES_GDP_RATIO": _make_daily_series("RESERVES_GDP_RATIO", [11.5] * 30),
            "WRESBAL": _make_daily_series("WRESBAL", [3.3] * 30, unit="T USD"),
            "SOFR_IORB_SPREAD": _make_daily_series("SOFR_IORB_SPREAD", [-4.0] * 30, unit="bps"),
        }
        desk_series = {
            "IWM_SPY_RATIO": _make_daily_series("IWM_SPY_RATIO", neutral_30, unit="ratio", pillar="desk"),
            "RSP_SPY_RATIO": _make_daily_series("RSP_SPY_RATIO", neutral_30, unit="ratio", pillar="desk"),
            "COPPER_GOLD_RATIO": _make_daily_series("COPPER_GOLD_RATIO", neutral_30, unit="ratio", pillar="desk"),
            "VIX_VIX3M_RATIO": _make_daily_series("VIX_VIX3M_RATIO", [0.88] * 30, unit="ratio", pillar="desk"),
            "MOVE": _make_daily_series("MOVE", [85.0] * 30, unit="pts", pillar="desk"),
        }
        inflation_series = {
            "PCE_CORE_YOY": _make_daily_series("PCE_CORE_YOY", [2.4] * 30, pillar="inflation"),
            "CPI_CORE_YOY": _make_daily_series("CPI_CORE_YOY", [2.5] * 30, pillar="inflation"),
            "WTI_CRUDE": _make_daily_series("WTI_CRUDE", [70.0 + (i % 5) for i in range(30)], unit="USD/bbl", pillar="inflation"),
            "PPI_YOY": _make_daily_series("PPI_YOY", [2.2] * 30, pillar="inflation"),
            "T5YIE": _make_daily_series("T5YIE", [2.2] * 30, pillar="inflation"),
            "EXPINF1YR": _make_daily_series("EXPINF1YR", [2.3] * 30, pillar="inflation"),
        }
        growth_series = {
            "GDP_REAL_QOQ_SAAR": {"latest": {"value": 2.4}},
            "RRSFS": {"latest": {"yoy": 1.5}},
        }
        mip_quiet = {
            "sep_compare_horizon": "2027",
            "sep_compare_median": 3.50,
            "market_compare_rate": 3.45,
            "market_compare_contract": "ZQF28.CBT",
            "market_vs_sep_gap_bps": -5.0,
        }
        divs_q, sum_q = fm.compute_divergence_radar(
            markets_series=markets_series,
            desk_series=desk_series,
            inflation_series=inflation_series,
            growth_series=growth_series,
            market_implied_path=mip_quiet,
            mkt_sep_gap_streak=0,
            fed_speakers_doc={"summary": {"weighted_stance_score": 0.1}},
            gr_score=20.0,
        )
        self.assertEqual(len(divs_q), 5)
        self.assertEqual(sum_q["triggered_count"], 0)

        # Pair 1 with >=40bp gap for ONLY 4 days -> MUST stay mild_split (not divergence!)
        mip_4d = {**mip_quiet, "market_compare_rate": 2.95, "market_vs_sep_gap_bps": -55.0}
        divs_4d, sum_4d = fm.compute_divergence_radar(
            markets_series=markets_series,
            desk_series=desk_series,
            inflation_series=inflation_series,
            growth_series=growth_series,
            market_implied_path=mip_4d,
            mkt_sep_gap_streak=4,
            fed_speakers_doc={"summary": {"weighted_stance_score": 0.5}},
            gr_score=20.0,
        )
        self.assertEqual(divs_4d[0]["status"], "mild_split")
        self.assertEqual(sum_4d["triggered_count"], 0)

        # Pair 1 with >=40bp gap for 5 days -> MUST trigger divergence!
        divs_5d, sum_5d = fm.compute_divergence_radar(
            markets_series=markets_series,
            desk_series=desk_series,
            inflation_series=inflation_series,
            growth_series=growth_series,
            market_implied_path=mip_4d,
            mkt_sep_gap_streak=5,
            fed_speakers_doc={"summary": {"weighted_stance_score": 0.5}},
            gr_score=20.0,
        )
        self.assertEqual(divs_5d[0]["status"], "divergence")
        self.assertEqual(sum_5d["triggered_count"], 1)


class TestNegativeZeroFreshnessAndNewModels(unittest.TestCase):
    def test_negative_zero_sanitization(self) -> None:
        v1 = fm.clean_zero(-0.0001, 2)
        v2 = fm.clean_zero(-0.0)
        v3 = fm.rnum(-0.0004, 2)
        for v in (v1, v2, v3):
            self.assertEqual(v, 0.0)
            self.assertGreater(math.copysign(1.0, v), 0.0)

    def test_freshness_sla_classification(self) -> None:
        ref = datetime.date(2026, 12, 22)
        # Weekend/holiday daily lag (<=7d) MUST stay 'live'; >7d -> 'stale'
        self.assertEqual(fm.compute_freshness_meta("2026-12-21", "daily", ref_date=ref)[0], "live")
        self.assertEqual(fm.compute_freshness_meta("2026-12-15", "daily", ref_date=ref)[0], "live")
        self.assertEqual(fm.compute_freshness_meta("2026-12-10", "daily", ref_date=ref)[0], "stale")
        # ACM_TP10 per-series cadence override (<=35d live, >35d stale)
        self.assertEqual(fm.compute_freshness_meta("2026-12-11", "daily", ref_date=ref, series_id="ACM_TP10")[0], "live")
        self.assertEqual(fm.compute_freshness_meta("2026-11-10", "daily", ref_date=ref, series_id="ACM_TP10")[0], "stale")
        # Weekly <= 18d -> live; > 18d -> stale
        self.assertEqual(fm.compute_freshness_meta("2026-12-05", "weekly", ref_date=ref)[0], "live")
        self.assertEqual(fm.compute_freshness_meta("2026-11-28", "weekly", ref_date=ref)[0], "stale")
        # Monthly period-end SLA: Oct 2026 (2026-10-01 -> period_end ~2026-11-01, lag 51d <= 62d) -> live!
        self.assertEqual(fm.compute_freshness_meta("2026-10-01", "monthly", ref_date=ref)[0], "live")
        # Sep 2026 (2026-09-01 -> period_end ~2026-10-02, lag 81d > 62d) -> stale
        self.assertEqual(fm.compute_freshness_meta("2026-09-01", "monthly", ref_date=ref)[0], "stale")
        # Quarterly period-end SLA: 2026 Q3 (2026-07-01 -> period_end ~2026-10-01, lag 82d <= 130d) -> live!
        self.assertEqual(fm.compute_freshness_meta("2026-07-01", "quarterly", ref_date=ref)[0], "live")
        # 2026 Q1 (2026-01-01 -> period_end ~2026-04-03, lag > 130d) -> stale
        self.assertEqual(fm.compute_freshness_meta("2026-01-01", "quarterly", ref_date=ref)[0], "stale")
        # GDPNOW quarterly_nowcast: 2026 Q4 (2026-10-01) during Q4 + 35d grace -> live!
        self.assertEqual(fm.compute_freshness_meta("2026-10-01", "quarterly_nowcast", ref_date=ref)[0], "live")
        self.assertEqual(fm.compute_freshness_meta("2026-04-01", "quarterly_nowcast", ref_date=ref)[0], "stale")
        # Cache & fallback flags
        self.assertEqual(fm.compute_freshness_meta("2026-12-18", "daily", ref_date=ref, used_cache=True)[0], "cached")
        self.assertEqual(fm.compute_freshness_meta("2026-12-18", "daily", ref_date=ref, used_fallback=True)[0], "fallback")

    def test_spy_vol_cone_calculation(self) -> None:
        # 260 synthetic trading days with alternating returns
        pts = []
        px = 500.0
        d = datetime.date(2025, 11, 1)
        for i in range(260):
            while d.weekday() >= 5:
                d += datetime.timedelta(days=1)
            ret = 0.008 if i % 2 == 0 else -0.007
            px *= math.exp(ret)
            pts.append((d.isoformat(), round(px, 2)))
            d += datetime.timedelta(days=1)
        cone = fm.compute_spy_vol_cone(pts, vix9d_val=15.0, vix_val=16.5, vix3m_val=18.0, ref_date=d)
        self.assertEqual(cone["status"], "ok")
        self.assertEqual([w["window"] for w in cone["windows"]], ["10D", "20D", "60D", "120D"])
        for w in cone["windows"]:
            self.assertLessEqual(w["min"], w["p25"])
            self.assertLessEqual(w["p25"], w["median"])
            self.assertLessEqual(w["median"], w["p75"])
            self.assertLessEqual(w["p75"], w["max"])
        self.assertIsNotNone(cone["windows"][1]["iv_minus_rv"])
        self.assertIsNone(cone["windows"][3]["iv"])

    def test_eia_seasonal_inventory_and_dtcc_cdx_parser(self) -> None:
        # 6 years of synthetic weekly crude inventories (2021..2026)
        pts = []
        d = datetime.date(2021, 1, 8)
        while d <= datetime.date(2026, 12, 11):
            base = 440.0 if d.year < 2026 else 420.0
            pts.append((d.isoformat(), base + (d.month * 0.5)))
            d += datetime.timedelta(days=7)
        inv = fm.compute_seasonal_inventory(
            pts,
            code="WCESTUS1",
            name="Crude",
            en_name="Crude",
            source_url="https://www.eia.gov/dnav/pet/hist_xls/WCESTUS1w.xls",
            ref_date=datetime.date(2026, 12, 18),
        )
        self.assertEqual(inv["status"], "ok")
        self.assertEqual(len(inv["recent_52w"]), 52)
        self.assertEqual(inv["baseline_years"], [2021, 2022, 2023, 2024, 2025])
        self.assertLess(inv["vs_5y_avg_mbbl"], 0.0)  # 420 < 440

        # DTCC CFTC CSV parser: notional-weighted mean + outlier filtering + tranche exclusion
        csv_sample = "\n".join(
            [
                "Action type,Event type,Expiration Date,Notional amount-Leg 1,Spread-Leg 1,Spread notation-Leg 1,UPI FISN,UPI Underlier Name",
                "NEWT,TRAD,2031-12-20,\"30,000,000\",0.0060,3,NA/CDS Corp Idx,CDX.NA.IG",
                "NEWT,TRAD,2031-12-20,\"70,000,000+\",0.0062,3,NA/CDS Corp Idx,CDX.NA.IG",
                "NEWT,TRAD,2031-12-20,\"10,000,000\",6.5000,3,NA/CDS Corp Idx,CDX.NA.IG",  # Misreported outlier (65000bp) -> dropped
                "NEWT,TRAD,2031-12-20,\"50,000,000\",0.0105,3,NA/CDS Corp Idx,CDX.NA.HY",
                "NEWT,TRAD,2031-12-20,\"50,000,000\",105.50,1,NA/CDS Corp Idx,CDX.NA.HY",
                "NEWT,TRAD,2031-12-20,\"90,000,000\",0.0500,3,NA/CDS Corp Idx Tra,CDX.NA.HY",  # Tranche -> ignored
            ]
        )
        parsed = fm.parse_dtcc_cdx_csv(csv_sample, "2026-12-17")
        self.assertIn("CDX.NA.IG", parsed)
        self.assertIn("CDX.NA.HY", parsed)
        # (30M * 60 + 70M * 62) / 100M = 61.40 bp
        self.assertAlmostEqual(parsed["CDX.NA.IG"]["value"], 61.4, places=2)
        self.assertEqual(parsed["CDX.NA.IG"]["trades"], 2)
        # (50M * 105.0 + 50M * 105.5) / 100M = 105.25 pts
        self.assertAlmostEqual(parsed["CDX.NA.HY"]["value"], 105.25, places=2)


class TestPublishCircuitBreaker(unittest.TestCase):
    def test_strict_gate_blocks_degraded_series_and_non_compact_json(self) -> None:
        data_src = os.path.join(ROOT_DIR, "data")
        with tempfile.TemporaryDirectory() as tmpdir:
            for fname in os.listdir(data_src):
                if fname.endswith(".json"):
                    shutil.copy2(os.path.join(data_src, fname), os.path.join(tmpdir, fname))

            # 1) Simulate catastrophic series availability crash: mark 20 series unavailable in markets-liquidity.json
            mkt_path = os.path.join(tmpdir, "markets-liquidity.json")
            with open(mkt_path, "r", encoding="utf-8") as f:
                mkt_doc = json.load(f)
            broken = 0
            for k, s in mkt_doc["series"].items():
                if k == "T5YIFR":  # shared with inflation.json
                    continue
                if broken < 20:
                    s["status"] = "unavailable"
                    s["latest"]["value"] = None
                    s["latest"]["date"] = None
                    s["history"] = []
                    broken += 1
            with open(mkt_path, "w", encoding="utf-8") as f:
                json.dump(mkt_doc, f, ensure_ascii=False, separators=(",", ":"))

            # Update manifest coverage_summary so only the circuit breaker trips (not just manifest mismatch)
            man_path = os.path.join(tmpdir, "manifest.json")
            with open(man_path, "r", encoding="utf-8") as f:
                man_doc = json.load(f)
            man_doc["coverage_summary"]["ok"] = max(0, man_doc["coverage_summary"]["ok"] - 20)
            man_doc["coverage_summary"]["unavailable"] += 20
            with open(man_path, "w", encoding="utf-8") as f:
                json.dump(man_doc, f, ensure_ascii=False, separators=(",", ":"))

            v_drop = vd.Validator(data_dir=tmpdir, strict_gate=True, min_ok=55, min_ok_ratio=0.85)
            rc_drop = v_drop.validate_all()
            self.assertNotEqual(rc_drop, 0)
            self.assertTrue(any("[STRICT-GATE]" in e for e in v_drop.errors))

            # 2) Simulate non-compact pretty-printed JSON -> strict gate MUST fail
            shutil.copy2(os.path.join(data_src, "markets-liquidity.json"), mkt_path)
            shutil.copy2(os.path.join(data_src, "manifest.json"), man_path)
            ov_path = os.path.join(tmpdir, "overview.json")
            with open(ov_path, "r", encoding="utf-8") as f:
                ov_doc = json.load(f)
            with open(ov_path, "w", encoding="utf-8") as f:
                json.dump(ov_doc, f, ensure_ascii=False, indent=2)

            v_pretty = vd.Validator(data_dir=tmpdir, strict_gate=True)
            rc_pretty = v_pretty.validate_all()
            self.assertNotEqual(rc_pretty, 0)
            self.assertTrue(any("single-line compact" in e for e in v_pretty.errors))


class TestV42UnderwaterLiquidityAndSmh(unittest.TestCase):
    def test_nyfed_sofr_percentiles_and_99_median_spread_bps(self) -> None:
        payload = {
            "refRates": [
                {
                    "effectiveDate": "2026-12-15",
                    "type": "SOFR",
                    "percentRate": 4.20,
                    "percentPercentile75": 4.25,
                    "percentPercentile99": 4.27,
                },
                {
                    "effectiveDate": "2026-12-16",
                    "type": "SOFR",
                    "percentRate": 4.18,
                    "percentPercentile75": 4.23,
                    "percentPercentile99": 4.30,
                },
                {
                    "effectiveDate": "2026-12-17",
                    "type": "SOFR",
                    "percentRate": 4.17,
                    "percentPercentile75": None,
                    "percentPercentile99": None,
                },
            ]
        }
        parsed = fm.parse_nyfed_sofr_payload(payload, start_date="2026-01-01")
        self.assertEqual(parsed["rate"], [("2026-12-15", 4.20), ("2026-12-16", 4.18), ("2026-12-17", 4.17)])
        self.assertEqual(parsed["p75"], [("2026-12-15", 4.25), ("2026-12-16", 4.23)])
        self.assertEqual(parsed["p99"], [("2026-12-15", 4.27), ("2026-12-16", 4.30)])
        # (4.27 - 4.20)*100 = 7.0 bps, (4.30 - 4.18)*100 = 12.0 bps; missing p99 skipped (no fabrication)
        self.assertEqual(parsed["spread_99_median"], [("2026-12-15", 7.0), ("2026-12-16", 12.0)])

    def test_nyfed_srf_filters_rrp_term_sve_sums_sameday_and_keeps_valid_zero(self) -> None:
        payload = {
            "repo": {
                "operations": [
                    # Valid $0 SRF day -> MUST be kept as 0.0 (status='ok', NOT unavailable!)
                    {
                        "operationDate": "2026-12-17",
                        "operationType": "Repo",
                        "term": "Overnight",
                        "totalAmtSubmitted": 0,
                        "totalAmtAccepted": 0,
                        "note": "",
                    },
                    # Reverse Repo (ON RRP) -> MUST be excluded!
                    {
                        "operationDate": "2026-12-17",
                        "operationType": "Reverse Repo",
                        "term": "Overnight",
                        "totalAmtSubmitted": 500_000_000_000,
                        "totalAmtAccepted": 500_000_000_000,
                        "note": "",
                    },
                    # Two same-day SRF operations (morning + afternoon) -> MUST sum ($1.000B + $0.002B = $1.002B)
                    {
                        "operationDate": "2026-12-18",
                        "operationType": "Repo",
                        "term": "Overnight",
                        "totalAmtSubmitted": 1_000_000_000,
                        "totalAmtAccepted": 1_000_000_000,
                        "note": "",
                    },
                    {
                        "operationDate": "2026-12-18",
                        "operationType": "Repo",
                        "term": "Overnight",
                        "totalAmtSubmitted": 2_000_000,
                        "totalAmtAccepted": 2_000_000,
                        "note": "",
                    },
                    # Small Value Exercise (SVE) test -> MUST be excluded!
                    {
                        "operationDate": "2026-12-18",
                        "operationType": "Repo",
                        "term": "Overnight",
                        "totalAmtSubmitted": 50_000_000,
                        "totalAmtAccepted": 50_000_000,
                        "note": "This operation is a Small Value Exercise (SVE); daily SRF runs separately.",
                    },
                    # Term Repo -> MUST be excluded!
                    {
                        "operationDate": "2026-12-18",
                        "operationType": "Repo",
                        "term": "Term",
                        "totalAmtSubmitted": 67_000_000,
                        "totalAmtAccepted": 67_000_000,
                        "note": "",
                    },
                ]
            }
        }
        pts = fm.parse_nyfed_srf_payload(payload, start_date="2026-01-01")
        self.assertEqual(pts, [("2026-12-17", 0.0), ("2026-12-18", 1.002)])

        # Verify a series whose latest observation is valid $0.000B stays status='ok'
        zero_latest_hist = [{"date": "2026-12-16", "value": 0.005}, {"date": "2026-12-17", "value": 0.0}]
        srf_series = fm.build_series_v2(
            series_id="SRF_USAGE",
            name="SRF",
            en_name="SRF",
            pillar="markets",
            tier="market",
            priority="primary",
            unit="B USD",
            delta_unit="B USD",
            frequency="daily",
            source="NYFed",
            source_series="SRF_OVERNIGHT_REPO_ACCEPTED_B_USD",
            direction_semantics="higher_is_stress",
            description="test",
            thresholds=[],
            history=zero_latest_hist,
            digits=3,
        )
        self.assertEqual(srf_series["status"], "ok")
        self.assertEqual(srf_series["latest"]["value"], 0.0)
        self.assertGreater(math.copysign(1.0, srf_series["latest"]["value"]), 0.0)

    def test_fred_wlcflpcl_missing_dot_and_millions_to_billions_conversion(self) -> None:
        mock_fred = json.dumps(
            {
                "observations": [
                    {"date": "2026-12-02", "value": "9125"},
                    {"date": "2026-12-09", "value": "."},
                    {"date": "2026-12-16", "value": "8921"},
                    {"date": "2026-12-23", "value": ""},
                    {"date": "2026-12-30", "value": "0"},
                ]
            }
        ).encode("utf-8")
        with mock.patch.object(fm, "http_get", return_value=mock_fred):
            raw_pts = fm.fetch_fred_api_series("WLCFLPCL", "fake_key", "2026-01-01")
        self.assertEqual(raw_pts, [("2026-12-02", 9125.0), ("2026-12-16", 8921.0), ("2026-12-30", 0.0)])
        b_pts = fm.convert_millions_to_billions(raw_pts, digits=3)
        self.assertEqual(b_pts, [("2026-12-02", 9.125), ("2026-12-16", 8.921), ("2026-12-30", 0.0)])

    def test_treasury_auction_bidder_shares_and_honest_null_tail_without_wi(self) -> None:
        # 1) Complete official competitive awards without WI -> shares sum to 100%, tail_bps strictly null + unavailable
        micro = fm.compute_auction_microstructure(
            comp_accepted=38_785_052_400,
            primary_dealer_accepted=1_552_000_000,
            indirect_bidder_accepted=28_470_252_400,
            direct_bidder_accepted=8_762_800_000,
            high_yield=4.977,
            median_yield=4.930,
            wi_yield=None,
        )
        self.assertAlmostEqual(micro["primary_dealer_pct"], 4.00, places=2)
        self.assertAlmostEqual(micro["indirect_bidder_pct"], 73.41, places=2)
        self.assertAlmostEqual(micro["direct_bidder_pct"], 22.59, places=2)
        self.assertAlmostEqual(
            micro["primary_dealer_pct"] + micro["indirect_bidder_pct"] + micro["direct_bidder_pct"],
            100.0,
            places=1,
        )
        # Zero-fabrication iron rule: median_yield MUST NOT be used to fabricate tail_bps!
        self.assertIsNone(micro["wi_yield"])
        self.assertIsNone(micro["tail_bps"])
        self.assertEqual(micro["tail_status"], "unavailable")
        self.assertAlmostEqual(micro["high_minus_median_bps"], 4.70, places=2)

        # 2) Missing denominator or numerator -> strictly None
        missing = fm.compute_auction_microstructure(
            comp_accepted=None,
            primary_dealer_accepted=1_552_000_000,
            indirect_bidder_accepted=None,
            direct_bidder_accepted=8_762_800_000,
            high_yield=4.977,
            median_yield=None,
            wi_yield=None,
        )
        self.assertIsNone(missing["primary_dealer_pct"])
        self.assertIsNone(missing["indirect_bidder_pct"])
        self.assertIsNone(missing["direct_bidder_pct"])
        self.assertIsNone(missing["high_minus_median_bps"])
        self.assertIsNone(missing["tail_bps"])

        # 3) When verified official WI yield IS provided -> exact (high - wi)*100 bps
        with_wi = fm.compute_auction_microstructure(
            comp_accepted=100.0,
            primary_dealer_accepted=15.0,
            indirect_bidder_accepted=65.0,
            direct_bidder_accepted=20.0,
            high_yield=4.512,
            median_yield=4.480,
            wi_yield=4.500,
        )
        self.assertEqual(with_wi["tail_status"], "ok")
        self.assertAlmostEqual(with_wi["tail_bps"], 1.20, places=2)

    def test_smh_spy_ratio_alignment_and_smh_20d_rv_matches_vol_cone_formula(self) -> None:
        # Common date alignment for SMH / SPY
        smh_pts = [
            ("2026-12-14", 450.0),
            ("2026-12-15", 460.0),
            ("2026-12-16", 455.0),  # SPY missing this date -> MUST be dropped
            ("2026-12-17", 470.0),
        ]
        spy_pts = [
            ("2026-12-14", 600.0),
            ("2026-12-15", 605.0),
            ("2026-12-17", 610.0),
            ("2026-12-18", 612.0),  # SMH missing this date -> MUST be dropped
        ]
        ratio = fm.compute_ratio_series(smh_pts, spy_pts, scale=1.0, digits=4)
        self.assertEqual([p["date"] for p in ratio], ["2026-12-14", "2026-12-15", "2026-12-17"])
        self.assertAlmostEqual(ratio[0]["value"], round(450.0 / 600.0, 4), places=4)
        self.assertAlmostEqual(ratio[-1]["value"], round(470.0 / 610.0, 4), places=4)

        # Verify compute_rolling_realized_vol(window=20) matches compute_spy_vol_cone 20D RV identically!
        synth_pts = []
        px = 250.0
        d = datetime.date(2025, 11, 1)
        for i in range(160):
            while d.weekday() >= 5:
                d += datetime.timedelta(days=1)
            ret = 0.015 if i % 3 == 0 else (-0.011 if i % 3 == 1 else 0.004)
            px *= math.exp(ret)
            synth_pts.append((d.isoformat(), round(px, 4)))
            d += datetime.timedelta(days=1)

        rv20_series = fm.compute_rolling_realized_vol(synth_pts, window=20, digits=2, min_date="2020-01-01")
        cone = fm.compute_spy_vol_cone(synth_pts, ref_date=d)
        cone_20d = next(w for w in cone["windows"] if w["window"] == "20D")
        self.assertEqual(len(rv20_series), len(synth_pts) - 20)
        self.assertEqual(rv20_series[-1]["date"], synth_pts[-1][0])
        self.assertEqual(rv20_series[-1]["value"], cone_20d["current_rv"])


class TestV43DataIntegrityAndUpgrades(unittest.TestCase):
    def test_percentile_hard_sample_span_gates(self) -> None:
        # 2.99-year daily sample (like FRED-capped BAMLH0A0HYM2) -> percentile_5y MUST be None, percentile_3y valid
        start_3y = datetime.date(2023, 12, 22)
        hist_3y = []
        d = start_3y
        i = 0
        while d <= datetime.date(2026, 12, 18):
            if d.weekday() < 5:
                hist_3y.append({"date": d.isoformat(), "value": 3.0 + (i % 20) * 0.05})
                i += 1
            d += datetime.timedelta(days=1)
        self.assertIsNone(fm.compute_percentile(hist_3y, 5))
        self.assertIsNotNone(fm.compute_percentile(hist_3y, 3))

        # 4.50-year quarterly sample (like GDP_REAL_QOQ_SAAR) -> passes >= 4.4y gate cleanly!
        hist_q = [
            {"date": f"{2022 + (k // 4):04d}-{((k % 4) * 3) + 1:02d}-01", "value": 1.5 + (k % 5) * 0.4}
            for k in range(19)
        ]
        self.assertIsNotNone(fm.compute_percentile(hist_q, 5))
        self.assertIsNotNone(fm.compute_percentile(hist_q, 3))

        # Short 1.5-year sample (< 2.4y) -> BOTH percentile_3y and percentile_5y MUST be None
        hist_short = [
            {"date": (datetime.date(2025, 6, 1) + datetime.timedelta(days=15 * k)).isoformat(), "value": 2.0 + k * 0.1}
            for k in range(36)
        ]
        self.assertIsNone(fm.compute_percentile(hist_short, 3))
        self.assertIsNone(fm.compute_percentile(hist_short, 5))

    def test_vol_cone_and_us10y_jp10y_same_date_alignment(self) -> None:
        # SPY has data through 2026-12-21, VIXCLS lags to 2026-12-18 -> vol_cone MUST align on 2026-12-18!
        spy_pts = []
        px = 500.0
        d = datetime.date(2025, 11, 1)
        while d <= datetime.date(2026, 12, 21):
            if d.weekday() < 5:
                px *= math.exp(0.006 if len(spy_pts) % 2 == 0 else -0.005)
                spy_pts.append((d.isoformat(), round(px, 2)))
            d += datetime.timedelta(days=1)
        vix9d_pts = [(dt, 14.5) for dt, _ in spy_pts]
        vix_pts = [(dt, 17.0) for dt, _ in spy_pts if dt <= "2026-12-18"]
        vix3m_pts = [(dt, 19.5) for dt, _ in spy_pts]
        cone = fm.compute_spy_vol_cone(
            spy_pts, vix9d_pts=vix9d_pts, vix_pts=vix_pts, vix3m_pts=vix3m_pts, ref_date=datetime.date(2026, 12, 22)
        )
        self.assertEqual(cone["aligned_date"], "2026-12-18")
        self.assertEqual(cone["as_of_date"], "2026-12-18")
        for w in cone["windows"]:
            self.assertEqual(w["aligned_date"], "2026-12-18")

        # Japan MOF JGB CSV parser + US10Y - JP10Y exact same-date intersection
        mof_csv = "\n".join(
            [
                "Interest Rate (December 2026),,,,,,,,,,,,,,,(Unit : %)",
                "Date,1Y,2Y,3Y,4Y,5Y,6Y,7Y,8Y,9Y,10Y,15Y,20Y,25Y,30Y,40Y",
                "2026/12/17,1.60,1.80,1.90,2.00,2.10,2.20,2.30,2.40,2.55,2.710,3.30,3.60,3.90,3.95,4.05",
                "2026/12/18,1.61,1.81,1.91,2.01,2.11,2.21,2.31,2.41,2.56,2.730,3.31,3.61,3.91,3.96,4.06",
                "2026/12/21,1.62,1.82,1.92,2.02,2.12,2.22,2.32,2.42,2.57,2.744,3.32,3.62,3.92,3.97,4.07",
            ]
        )
        jp_pts = fm.parse_japan_mof_jgb_csv(mof_csv, start_date="2026-01-01")
        self.assertEqual(jp_pts, [("2026-12-17", 2.71), ("2026-12-18", 2.73), ("2026-12-21", 2.744)])
        us_pts = [("2026-12-17", 4.95), ("2026-12-18", 4.98)]  # 2026-12-21 missing in US -> MUST stop at 2026-12-18!
        spread = fm.compute_spread(us_pts, jp_pts, min_date="2026-01-01")
        self.assertEqual([p["date"] for p in spread], ["2026-12-17", "2026-12-18"])
        self.assertAlmostEqual(spread[-1]["value"], 2.25, places=2)

    def test_dotplot_2028_sofr_futures_honesty_and_multi_horizon_divergence(self) -> None:
        yr1 = fm.TODAY_UTC.year + 1
        yr2 = fm.TODAY_UTC.year + 2
        zq_raw = [
            {
                "symbol": f"ZQ{fm.ZQ_MONTH_CODES[mo]}{yr1 % 100:02d}.CBT",
                "ym": f"{yr1:04d}-{mo:02d}",
                "year": yr1,
                "month": mo,
                "date": fm.TODAY_UTC.isoformat(),
                "price": 95.30,
                "implied_rate": 4.70,
                "recent_implied": [(f"2026-12-{10 + i:02d}", 4.70) for i in range(6)],
            }
            for mo in range(1, 13)
        ]
        sr3_raw = [
            {
                "symbol": f"SR3Z{yr2 % 100:02d}.CME",
                "ym": f"{yr2:04d}-12",
                "year": yr2,
                "month": 12,
                "date": fm.TODAY_UTC.isoformat(),
                "price": 95.505,  # implied = 4.495% vs SEP 4.125% -> +37.0bp!
                "implied_rate": 4.495,
                "recent_implied": [(f"2026-12-{10 + i:02d}", 4.495) for i in range(6)],
            }
        ]
        fomc_s = {
            "range_text": "4.00%–4.25%",
            "sep_median": [
                {"year": str(yr1), "precise": 4.625},
                {"year": str(yr2), "precise": 4.125},
            ],
        }
        tr_fwds = {"date": fm.TODAY_UTC.isoformat(), "fwd_3m3m": 4.8, "fwd_6m6m": 4.85, "fwd_1y1y": 4.88}
        doc, _ = fm.build_market_implied_path(zq_raw, tr_fwds, [], fomc_s, [], 4.14, sr3_raw=sr3_raw)
        ov_2028 = next(o for o in doc["dotplot_overlay"] if o["horizon"] == str(yr2))
        self.assertEqual(ov_2028["instrument_type"], "CME_SOFR_Futures")
        self.assertEqual(ov_2028["contract"], f"SR3Z{yr2 % 100:02d}.CME")
        self.assertFalse(ov_2028["fallback"])
        self.assertAlmostEqual(doc["gap_2027_bps"], 7.5, places=1)
        self.assertAlmostEqual(doc["gap_2028_bps"], 37.0, places=1)
        self.assertAlmostEqual(doc["max_abs_gap_bps"], 37.0, places=1)
        self.assertEqual(doc["dominant_gap_year"], str(yr2))

        # Fallback case (sr3_raw=[]): MUST tag fallback=True and NEVER mislabel as CME ZQ/SOFR
        doc_fb, _ = fm.build_market_implied_path(zq_raw, tr_fwds, [], fomc_s, [], 4.14, sr3_raw=[])
        ov_fb = next(o for o in doc_fb["dotplot_overlay"] if o["horizon"] == str(yr2))
        self.assertEqual(ov_fb["instrument_type"], "Treasury_Forward_Fallback")
        self.assertTrue(ov_fb["fallback"])
        self.assertNotIn("CME ZQ", ov_fb["label"])

        # Divergence radar Pair 1 MUST catch the +37bp 2028 split as mild_split (never aligned!) AND ignore speaker scores
        divs, _ = fm.compute_divergence_radar(
            markets_series={},
            desk_series={},
            inflation_series={},
            growth_series={},
            market_implied_path=doc,
            mkt_sep_gap_streak=0,
            fed_speakers_doc={"summary": {"weighted_stance_score": 1.99}},
            gr_score=None,
            fomc_structured=fomc_s,
        )
        p1 = divs[0]
        self.assertEqual(p1["id"], "policy_vs_market")
        self.assertEqual(p1["status"], "mild_split")
        self.assertNotIn("加权表态", p1["left_leg"]["value"])
        self.assertIn("4.00%–4.25%", p1["left_leg"]["value"])

    def test_speakers_active_only_barr_classifier_and_deprecated_stance(self) -> None:
        # 1) Barr's 'Economic Conditions and Monetary Policy' MUST be classified policy-relevant
        barr_cls = fm.classify_speech_factual(
            "Economic Conditions and Monetary Policy",
            ["The Federal Open Market Committee remains committed to achieving maximum employment and price stability."],
        )
        self.assertTrue(barr_cls["is_policy_relevant"])
        self.assertIn("货币政策", barr_cls["topic_tags"])

        # Non-policy community speech MUST NOT be misclassified as policy-relevant
        comm_cls = fm.classify_speech_factual(
            "Investing in America's Underserved Communities",
            ["Community development supports employment, inflation resilience, labor market access, and economic outlook."],
        )
        self.assertFalse(comm_cls["is_policy_relevant"])

        # 2) Active-only aggregation MUST exclude former officials Powell & Kugler from active counts
        fake_speeches = [
            {
                "id": "williams-20261215-0001",
                "date": "2026-12-15",
                "official_id": "williams",
                "is_active_member": True,
                "speaker_zh": "约翰·威廉姆斯",
                "speaker_en": "John C. Williams",
                "role_zh": "纽约联储主席",
                "role_en": "President, NY Fed",
                "title": "Economic Outlook and Monetary Policy",
                "location": "NY",
                "source": "NYFed",
                "url": "https://www.newyorkfed.org/newsevents/speeches/2026/wil261215",
                "is_policy_relevant": True,
                "policy_relevant": True,
                "topic_tags": ["货币政策", "通胀"],
                "digest_zh": "货币政策主题讲话",
                "quotes": ["Inflation has moderated."],
                "stance_score": None,
                "stance_code": None,
                "stance_label": None,
                "stance_shift": None,
                "stance_shift_label": None,
                "score_delta": None,
                "hawkish_hits": [],
                "dovish_hits": [],
            },
            {
                "id": "powell-20251014-0002",
                "date": "2025-10-14",
                "official_id": "powell",
                "is_active_member": False,
                "speaker_zh": "杰罗姆·鲍威尔",
                "speaker_en": "Jerome H. Powell",
                "role_zh": "前主席",
                "role_en": "Former Chair",
                "title": "Balance Sheet Remarks",
                "location": "DC",
                "source": "Fed",
                "url": "https://www.federalreserve.gov/newsevents/speech/powell20251014a.htm",
                "is_policy_relevant": True,
                "policy_relevant": True,
                "topic_tags": ["流动性"],
                "digest_zh": "流动性主题讲话",
                "quotes": ["Reserves remain ample."],
                "stance_score": None,
                "stance_code": None,
                "stance_label": None,
                "stance_shift": None,
                "stance_shift_label": None,
                "score_delta": None,
                "hawkish_hits": [],
                "dovish_hits": [],
            },
        ]
        arch = fm.build_fed_speakers_archive(fake_speeches, ref_date=datetime.date(2026, 12, 22))
        self.assertEqual(arch["stance_scoring_status"], "deprecated_factual_only")
        self.assertEqual(arch["summary"]["active_officials_count"], 1)
        self.assertEqual(arch["summary"]["officials_count"], 1)
        self.assertEqual(arch["summary"]["former_officials_count"], 1)
        self.assertIsNone(arch["summary"]["weighted_stance_score"])
        self.assertIsNone(arch["summary"]["avg_stance_score"])
        self.assertIsNone(arch["summary"]["core_trio_score"])
        for off in arch["officials"]:
            self.assertIsNone(off["latest_score"])
            self.assertIsNone(off["stance_score"])

    def test_quarter_formatter_and_signed_zero_helper(self) -> None:
        self.assertEqual(fm.format_quarter_label("2026-01-01"), "2026 Q1")
        self.assertEqual(fm.format_quarter_label("2026-04-01"), "2026 Q2")
        self.assertEqual(fm.format_quarter_label("2026-07-01"), "2026 Q3")
        self.assertEqual(fm.format_quarter_label("2026-10-01"), "2026 Q4")
        # Signed zero normalization never emits -0.00
        z = fm.clean_zero(-0.0002, 2)
        self.assertEqual(f"{z:+.2f}", "+0.00")

    def test_sep_rate_and_gap_bp_no_bankers_rounding_conflict(self) -> None:
        # Exact 0.125% Fed SEP increments keep 3dp; integer-cent rates keep 2dp (no 4.625->4.62 banker's rounding)
        self.assertEqual(fm.fmt_sep_rate(4.625), "4.625%")
        self.assertEqual(fm.fmt_sep_rate(4.125), "4.125%")
        self.assertEqual(fm.fmt_sep_rate(3.625), "3.625%")
        self.assertEqual(fm.fmt_sep_rate(4.67), "4.67%")
        self.assertEqual(fm.fmt_sep_rate(4.5), "4.50%")
        # Half-bp gaps keep exact .5bp (never banker-rounded to +4bp / +36bp)
        self.assertEqual(fm.fmt_gap_bp(4.5), "+4.5bp")
        self.assertEqual(fm.fmt_gap_bp(36.5), "+36.5bp")
        self.assertEqual(fm.fmt_gap_bp(-50.0), "-50bp")
        self.assertEqual(fm.fmt_gap_bp(7.0), "+7bp")
        self.assertEqual(fm.fmt_gap_bp(-0.01), "0bp")

        # End-to-end check on Divergence Radar + Market Implied Path with 4.625% / 4.125% SEP medians
        today_yr = fm.TODAY_UTC.year
        yr1 = today_yr + 1
        yr2 = today_yr + 2
        zq_raw = [
            {
                "symbol": f"ZQ{fm.ZQ_MONTH_CODES[mo]}{yr1 % 100:02d}.CBT",
                "ym": f"{yr1:04d}-{mo:02d}",
                "year": yr1,
                "month": mo,
                "date": "2026-12-21",
                "price": 95.33,
                "implied_rate": 4.67,
                "recent_implied": [("2026-12-21", 4.67)],
            }
            for mo in range(1, 13)
        ]
        sr3_raw = [
            {
                "symbol": f"SR3Z{yr2 % 100:02d}.CME",
                "ym": f"{yr2:04d}-12",
                "year": yr2,
                "month": 12,
                "date": "2026-12-21",
                "price": 95.51,
                "implied_rate": 4.49,
                "recent_implied": [("2026-12-21", 4.49)],
            }
        ]
        fomc_s = {
            "range_text": "4.00%–4.25%",
            "sep_median": [
                {"year": str(today_yr), "precise": 4.125},
                {"year": str(yr1), "precise": 4.625},
                {"year": str(yr2), "precise": 4.125},
            ],
        }
        tr_fwds = {"date": "2026-12-21", "fwd_3m3m": 4.8, "fwd_6m6m": 4.85, "fwd_1y1y": 4.88}
        doc, _ = fm.build_market_implied_path(zq_raw, tr_fwds, [], fomc_s, [], 4.14, sr3_raw=sr3_raw)
        self.assertIn("+4.5bp", doc["multi_horizon_gap_label"])
        self.assertIn("+36.5bp", doc["multi_horizon_gap_label"])
        self.assertNotIn("+4bp", doc["multi_horizon_gap_label"])
        self.assertNotIn("+36bp", doc["multi_horizon_gap_label"])

        divs, _ = fm.compute_divergence_radar(
            markets_series={},
            desk_series={},
            inflation_series={},
            growth_series={},
            market_implied_path=doc,
            mkt_sep_gap_streak=0,
            fed_speakers_doc={},
            gr_score=None,
            fomc_structured=fomc_s,
        )
        p1 = divs[0]
        self.assertIn("4.625%", p1["left_leg"]["value"])
        self.assertIn("4.125%", p1["left_leg"]["value"])
        self.assertNotIn("4.62%", p1["left_leg"]["value"])
        self.assertIn("+4.5bp", p1["right_leg"]["value"])
        self.assertIn("+36.5bp", p1["right_leg"]["value"])


class TestStagePagesCacheBusting(unittest.TestCase):
    def test_stage_pages_stamps_html_and_all_relative_js_imports(self) -> None:
        import re

        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = os.path.join(tmpdir, "_site")
            summary = sp.stage_site(ROOT_DIR, out_dir)
            assets_hash = str(summary["assets_hash"])
            self.assertRegex(assets_hash, r"^[0-9a-f]{10}$")

            # Required static files present; repo-only dirs/files excluded
            for req in ("index.html", "CNAME", "llms.txt", ".nojekyll", os.path.join("data", "manifest.json")):
                self.assertTrue(os.path.isfile(os.path.join(out_dir, req)), f"Missing staged file: {req}")
            for excl in (".git", ".github", "scripts", "tests", "README.md", "AGENTS.md"):
                self.assertFalse(os.path.exists(os.path.join(out_dir, excl)), f"Excluded entry leaked: {excl}")

            # index.html stamped with exact ?v=<10-hex> on styles.css and app.js
            with open(os.path.join(out_dir, "index.html"), "r", encoding="utf-8") as fh:
                staged_html = fh.read()
            self.assertIn(f'./assets/styles.css?v={assets_hash}', staged_html)
            self.assertIn(f'./assets/app.js?v={assets_hash}', staged_html)

            # Repo working index.html remains untouched (clean unversioned paths)
            with open(os.path.join(ROOT_DIR, "index.html"), "r", encoding="utf-8") as fh:
                repo_html = fh.read()
            self.assertNotIn("?v=", repo_html)

            # Every staged JS file's static relative `from './...js'` / `from '../...js'` import carries the exact hash
            rel_from_any_re = re.compile(r"""\bfrom\s*(['"])((?:\./|\.\./)[^'"\n]+)\1""")
            expected_suffix = f".js?v={assets_hash}"
            checked_imports = 0
            for root, _dirs, filenames in os.walk(os.path.join(out_dir, "assets")):
                for name in sorted(filenames):
                    if not name.endswith(".js"):
                        continue
                    with open(os.path.join(root, name), "r", encoding="utf-8") as fh:
                        content = fh.read()
                    for match in rel_from_any_re.finditer(content):
                        spec = match.group(2)
                        self.assertTrue(
                            spec.endswith(expected_suffix),
                            f"Unstamped or mismatched import in {name}: {spec!r}",
                        )
                        checked_imports += 1
            self.assertGreaterEqual(checked_imports, 18)

            # Unit test edge cases on stamp_js_imports: quotes, external URLs, already-versioned specifiers
            sample_js = (
                "import a from './charts.js';\n"
                'import b from "../core.js";\n'
                "import ext from 'https://cdn.example.com/lib.js';\n"
                "import pinned from './already.js?v=0123456789';\n"
            )
            rewritten, count = sp.stamp_js_imports(sample_js, "abcdef1234")
            self.assertEqual(count, 2)
            self.assertIn("from './charts.js?v=abcdef1234';", rewritten)
            self.assertIn('from "../core.js?v=abcdef1234";', rewritten)
            self.assertIn("from 'https://cdn.example.com/lib.js';", rewritten)
            self.assertIn("from './already.js?v=0123456789';", rewritten)

            # Deterministic hash: identical assets -> same hash; modified asset -> different hash; modified data -> same hash
            src_copy = os.path.join(tmpdir, "src_copy")
            os.makedirs(src_copy)
            shutil.copy2(os.path.join(ROOT_DIR, "index.html"), os.path.join(src_copy, "index.html"))
            shutil.copy2(os.path.join(ROOT_DIR, "CNAME"), os.path.join(src_copy, "CNAME"))
            shutil.copy2(os.path.join(ROOT_DIR, "llms.txt"), os.path.join(src_copy, "llms.txt"))
            shutil.copytree(os.path.join(ROOT_DIR, "assets"), os.path.join(src_copy, "assets"))
            os.makedirs(os.path.join(src_copy, "data"))
            with open(os.path.join(src_copy, "data", "manifest.json"), "w", encoding="utf-8") as fh:
                fh.write('{"version":1}')

            out_a = os.path.join(tmpdir, "site_a")
            out_b = os.path.join(tmpdir, "site_b")
            out_c = os.path.join(tmpdir, "site_c")

            hash_a = sp.stage_site(src_copy, out_a)["assets_hash"]
            self.assertEqual(hash_a, assets_hash)

            # Mutating data/ MUST NOT change assets_hash (keeps static caches warm on daily data updates)
            with open(os.path.join(src_copy, "data", "manifest.json"), "w", encoding="utf-8") as fh:
                fh.write('{"version":2}')
            hash_b = sp.stage_site(src_copy, out_b)["assets_hash"]
            self.assertEqual(hash_b, hash_a)

            # Mutating any file under assets/ MUST change assets_hash
            with open(os.path.join(src_copy, "assets", "core.js"), "a", encoding="utf-8") as fh:
                fh.write("\n// cache-bust-test\n")
            hash_c = sp.stage_site(src_copy, out_c)["assets_hash"]
            self.assertNotEqual(hash_c, hash_a)


class TestV44FinancialArithmeticClosure(unittest.TestCase):
    def test_median_cpi_uses_12m_yoy_fred_series_159(self) -> None:
        src_path = os.path.join(ROOT_DIR, "scripts", "fetch_macro.py")
        with open(src_path, "r", encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn('"MEDCPIM159SFRBCLE"', src)
        # Ensure MEDCPIM158SFRBCLE is no longer fetched as primary FRED ID
        self.assertNotIn('pick_source(\n        "MEDCPIM158SFRBCLE"', src)
        self.assertNotIn('        "MEDCPIM158SFRBCLE",\n', src)

    def test_cleveland_geometric_5y5y_and_pure_p_measure_slope(self) -> None:
        exp5 = [("2026-11-01", 2.75), ("2026-12-01", 2.7883)]
        exp10 = [("2026-11-01", 2.68), ("2026-12-01", 2.7044)]
        fwd = fm.compute_cleveland_5y5y(exp5, exp10)
        self.assertEqual(len(fwd), 2)
        # Exact geometric 5Y5Y: ((1.027044^10 / 1.027883^5)^(1/5) - 1) * 100 = 2.6205%
        self.assertAlmostEqual(fwd[-1]["value"], 2.6205, places=3)

        exp2 = [{"date": "2026-11-01", "value": 2.95}, {"date": "2026-12-01", "value": 3.02}]
        slope = fm.compute_infl_exp_slope(exp2, fwd)
        self.assertEqual(len(slope), 2)
        # 3.02 - 2.6205 = +0.40pp (pure P-measure slope, without +0.50pp TIPS liquidity spread)
        self.assertAlmostEqual(slope[-1]["value"], 0.40, places=2)

    def test_eia_seasonal_excludes_2021_01_01_iso_2020_w53_from_2021_2025_w52(self) -> None:
        # Build synthetic weekly EIA series starting on Friday 2021-01-01 (ISO 2020-W53) with huge COVID outlier 485.46
        pts: list[tuple[str, float]] = [("2021-01-01", 485.46)]
        d = datetime.date(2021, 1, 8)
        while d <= datetime.date(2026, 12, 18):
            pts.append((d.isoformat(), 425.0))
            d += datetime.timedelta(days=7)
        inv = fm.compute_seasonal_inventory(
            pts,
            code="WCESTUS1",
            name="Crude",
            en_name="Crude",
            source_url="https://www.eia.gov/dnav/pet/hist_xls/WCESTUS1w.xls",
            ref_date=datetime.date(2026, 12, 22),
        )
        self.assertEqual(inv["status"], "ok")
        self.assertEqual(inv["baseline_years"], [2021, 2022, 2023, 2024, 2025])
        w52_rows = [r for r in inv["recent_52w"] if r["week"] == 52]
        self.assertTrue(len(w52_rows) >= 1)
        # 2021-01-01 (ISO 2020-W53) MUST NOT leak into 2021-2025 W52 max/avg!
        for r in w52_rows:
            self.assertAlmostEqual(r["max_5y"], 425.0, places=2)
            self.assertAlmostEqual(r["avg_5y"], 425.0, places=2)

    def test_indpro_second_derivative_momentum_in_regime_model(self) -> None:
        dates = [
            "2025-11-01", "2025-12-01",
            "2026-01-01", "2026-02-01", "2026-03-01", "2026-04-01",
            "2026-05-01", "2026-06-01", "2026-07-01", "2026-08-01",
            "2026-09-01", "2026-10-01", "2026-11-01",
        ]
        # Build INDPRO with YoY = +1.84% (100.44 -> 102.29) and 3M SAAR = +0.20% (102.24 -> 102.29)
        vals = [100.44, 100.6, 100.8, 101.0, 101.2, 101.4, 101.6, 101.8, 102.0, 102.24, 102.30, 102.42, 102.29]
        ind_hist = [{"date": d, "value": v} for d, v in zip(dates, vals)]
        ind_ym = {(int(d[:4]), int(d[5:7])): v for d, v in zip(dates, vals)}
        ind_rates = fm.monthly_index_to_rates(ind_ym, None, "1900-01-01")
        ind_series = fm.build_series_v2(
            series_id="INDPRO",
            name="INDPRO",
            en_name="INDPRO",
            pillar="growth",
            tier="tier2",
            priority="primary",
            unit="index",
            delta_unit="pts",
            frequency="monthly",
            source="FRED",
            source_series="INDPRO",
            direction_semantics="higher_is_stronger",
            description="test",
            thresholds=[],
            history=ind_hist,
            yoy=ind_rates["history_yoy"][-1]["value"],
            ann_3m=ind_rates["history_3m_ann"][-1]["value"],
        )
        # Guardrail #1: unit stays 'index' and value stays raw 102.29, with yoy/ann_3m populated on latest
        self.assertEqual(ind_series["unit"], "index")
        self.assertAlmostEqual(ind_series["latest"]["value"], 102.29, places=2)
        self.assertAlmostEqual(ind_series["latest"]["yoy"], 1.84, places=2)
        self.assertAlmostEqual(ind_series["latest"]["ann_3m"], 0.20, places=2)

        inf_empty = {"history": [], "latest": {}}
        reg = fm.compute_regime_model(
            {"PCE_CORE_YOY": inf_empty, "CPI_CORE_YOY": inf_empty, "TRIMMED_PCE": inf_empty, "MEDIAN_CPI": inf_empty},
            {"SAHMREALTIME": inf_empty, "UNRATE": inf_empty, "CCSA": inf_empty},
            {
                "INDPRO": ind_series,
                "RRSFS": {"history": [], "latest": {"yoy": 1.0, "ann_3m": -0.65}},       # -1.65pp
                "GDPNOW": {"history": [], "latest": {"value": 1.47}},
                "GDP_REAL_QOQ_SAAR": {"history": [], "latest": {"value": 4.30}},         # -2.83pp
            },
            "2026-12-22",
        )
        # (-1.65 + (0.20 - 1.84) + (-2.83)) / 3 = -2.04pp
        self.assertAlmostEqual(reg["growth_momentum_delta"], -2.04, places=2)

    def test_cot_pct_oi_percentile_3y_diverges_from_contracts_when_oi_grows(self) -> None:
        # Simulate 120 weeks where OI doubles from 3M to 6M while lev_net doubles proportionally (-300k -> -600k):
        # Contracts percentile is extreme low (~0.8%), whereas % OI stays constant (-10% -> ~50-100% depending on tie)
        d0 = datetime.date(2024, 1, 2)
        contracts_pts: list[tuple[str, float]] = []
        pct_oi_pts: list[tuple[str, float]] = []
        for i in range(120):
            dt = (d0 + datetime.timedelta(days=7 * i)).isoformat()
            oi = 3_000_000 + i * 25_000
            # Net contracts get progressively more negative, but % OI actually improves from -15% toward -10%
            pct_oi = -15.0 + (i / 119.0) * 5.0
            net = oi * (pct_oi / 100.0)
            contracts_pts.append((dt, net))
            pct_oi_pts.append((dt, round(pct_oi, 2)))
        p_contracts = fm._cot_percentile_3y(contracts_pts)
        p_pct_oi = fm._cot_percentile_3y(pct_oi_pts)
        self.assertIsNotNone(p_contracts)
        self.assertIsNotNone(p_pct_oi)
        self.assertLess(p_contracts, 15.0)
        self.assertGreater(p_pct_oi, 95.0)

    def test_monthly_skipped_month_sets_delta_span_months(self) -> None:
        # Simulate BLS 2025-10 shutdown gap: 2026-09-01 -> 2026-11-01 (61 days > 45 days -> delta_span_months = 2)
        s_gap = fm.build_series_v2(
            series_id="CPI_YOY",
            name="CPI",
            en_name="CPI",
            pillar="inflation",
            tier="tier1",
            priority="primary",
            unit="%",
            delta_unit="pp",
            frequency="monthly",
            source="BLS",
            source_series="CUUR0000SA0",
            direction_semantics="higher_is_hotter",
            description="test",
            thresholds=[],
            history=[
                {"date": "2026-08-01", "value": 3.50},
                {"date": "2026-09-01", "value": 3.74},
                {"date": "2026-11-01", "value": 3.68},
            ],
        )
        self.assertEqual(s_gap["latest"].get("delta_span_months"), 2)
        self.assertAlmostEqual(s_gap["latest"]["delta"], -0.06, places=2)

        # Normal consecutive monthly series (31 days <= 45 days) MUST NOT set delta_span_months
        s_norm = fm.build_series_v2(
            series_id="CPI_YOY",
            name="CPI",
            en_name="CPI",
            pillar="inflation",
            tier="tier1",
            priority="primary",
            unit="%",
            delta_unit="pp",
            frequency="monthly",
            source="BLS",
            source_series="CUUR0000SA0",
            direction_semantics="higher_is_hotter",
            description="test",
            thresholds=[],
            history=[
                {"date": "2026-10-01", "value": 3.70},
                {"date": "2026-11-01", "value": 3.68},
            ],
        )
        self.assertNotIn("delta_span_months", s_norm["latest"])


class TestV441BeaDolZeroLagCalendarAndBanner(unittest.TestCase):
    def test_bea_rss_and_press_release_html_parsers(self) -> None:
        sample_rss = b"""<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel>
          <item>
            <title>Personal Income and Outlays, November 2026</title>
            <link>https://www.bea.gov/news/2026/personal-income-and-outlays-november-2026</link>
            <pubDate>Wed, 23 Dec 2026 08:30:00 EST</pubDate>
            <description>Personal income increased.</description>
          </item>
          <item>
            <title>GDP, (Third Estimate), Industries, Corporate Profits, 3rd Quarter 2026</title>
            <link>https://www.bea.gov/news/2026/gdp-third-estimate-3rd</link>
            <pubDate>Wed, 23 Dec 2026 08:30:00 EST</pubDate>
            <description>Real GDP increased.</description>
          </item>
        </channel></rss>"""
        items = fm.parse_bea_rss_xml(sample_rss)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["kind"], "PCE")
        self.assertEqual(items[0]["period"], "2026-11")
        self.assertEqual(items[0]["pub_utc"], "2026-12-23T13:30:00Z")
        self.assertEqual(items[1]["kind"], "GDP")
        self.assertEqual(items[1]["period"], "2026 Q3")
        self.assertEqual(items[1]["estimate_stage"], "third")

        pce_html = (
            "<p>From the preceding month, the PCE price index for November increased 0.1 percent. "
            "Excluding food and energy, the PCE price index increased 0.2 percent.</p>"
            "<p>From the same month one year ago, the PCE price index for November increased 3.8 percent. "
            "Excluding food and energy, the PCE price index increased 3.4 percent from one year ago.</p>"
        )
        pce_parsed = fm.parse_bea_pce_release_html(pce_html, "2026-11", "2026-12-23T13:30:00Z")
        self.assertIsNotNone(pce_parsed)
        self.assertAlmostEqual(pce_parsed["headline_mom"], 0.1, places=2)
        self.assertAlmostEqual(pce_parsed["core_mom"], 0.2, places=2)
        self.assertAlmostEqual(pce_parsed["headline_yoy"], 3.8, places=2)
        self.assertAlmostEqual(pce_parsed["core_yoy"], 3.4, places=2)

        gdp_html = (
            "<p>Real gross domestic product (GDP) increased at an annual rate of 4.3 percent in the third quarter "
            "of 2026 (July, August, and September), according to the third estimate released today by BEA. "
            "In the second quarter, real GDP increased 2.2 percent. Real GDP increased at the same rate as "
            "in the second estimate.</p>"
        )
        gdp_parsed = fm.parse_bea_gdp_release_html(gdp_html, "2026 Q3", "third", "2026-12-23T13:30:00Z")
        self.assertIsNotNone(gdp_parsed)
        self.assertAlmostEqual(gdp_parsed["qoq_saar"], 4.3, places=2)
        self.assertAlmostEqual(gdp_parsed["prior_estimate_saar"], 4.3, places=2)
        self.assertAlmostEqual(gdp_parsed["prev_quarter_saar"], 2.2, places=2)

    def test_freshest_bea_over_lagging_fred_and_dol_claims_merge(self) -> None:
        # BEA has 2026-11 while FRED lags on 2026-10 -> MUST pick BEA
        bea_ym = {(2026, 10): 131.387, (2026, 11): 131.710}
        fred_ym = {(2026, 10): 131.312}
        chosen, src, code = fm.select_freshest_monthly_ym(bea_ym, fred_ym, "DPCCRG", "PCEPILFE")
        self.assertEqual(src, "BEA")
        self.assertEqual(code, "DPCCRG")
        self.assertIn((2026, 11), chosen)

        # Tie on latest month -> BEA wins for revision alignment
        fred_tie = {(2026, 10): 131.387, (2026, 11): 131.710}
        _, src_tie, _ = fm.select_freshest_monthly_ym(bea_ym, fred_tie, "DPCCRG", "PCEPILFE")
        self.assertEqual(src_tie, "BEA")

        # DOL official weekly claims parser & zero-delay merge over lagging FRED ICSA
        dol_text = (
            "EMBARGOED UNTIL 8:30 A.M. Eastern Wednesday, December 23, 2026 "
            "In the week ending December 19, the advance figure for seasonally adjusted initial claims "
            "was 181,000, unchanged from the previous week's unrevised level of 181,000. "
            "The advance number for seasonally adjusted insured unemployment during the week ending "
            "December 12 was 1,652,000, a decrease of 19,000 from the previous week's revised level."
        )
        parsed_dol = fm.parse_dol_claims_text(dol_text)
        self.assertIsNotNone(parsed_dol)
        self.assertEqual(parsed_dol["release_date"], "2026-12-23")
        self.assertEqual(parsed_dol["initial_week_ending"], "2026-12-19")
        self.assertAlmostEqual(parsed_dol["initial_claims_k"], 181.0, places=1)
        self.assertEqual(parsed_dol["continued_week_ending"], "2026-12-12")
        self.assertAlmostEqual(parsed_dol["continued_claims_k"], 1652.0, places=0)

        fred_icsa_lagging = [{"date": "2026-12-05", "value": 195000.0}, {"date": "2026-12-12", "value": 181000.0}]
        merged_icsa = fm.merge_weekly_dol_point(
            fred_icsa_lagging, parsed_dol["initial_week_ending"], parsed_dol["initial_claims_k"]
        )
        self.assertEqual(merged_icsa[-1], {"date": "2026-12-19", "value": 181.0})
        self.assertEqual(merged_icsa[-2], {"date": "2026-12-12", "value": 181.0})

    def test_schedule_sync_pce_gdp_pending_nowcast_safeguard_and_decimal_surprise(self) -> None:
        # 1) Decimal ROUND_HALF_UP surprise rules (no banker's rounding, no -0.0, no double-rounding)
        # Exact 0.2458% (official BEA 0.2%) vs 0.2% consensus -> inline!
        s_in, t_in = fm.compute_calendar_surprise("PCE", {"core_mom": 0.2458386}, {"core_mom": "0.2%"})
        self.assertEqual((s_in, t_in), ("符合预期", "inline"))
        # Exact 0.2500% (official BEA 0.3%) vs 0.2% consensus -> +0.1pp hot via ROUND_HALF_UP!
        s_hot, t_hot = fm.compute_calendar_surprise("PCE", {"core_mom": 0.25}, {"core_mom": "0.2%"})
        self.assertEqual((s_hot, t_hot), ("核心 MoM +0.1pp / 高于预期", "hot"))
        # ICSA lower than expected -> tighter/hotter labor ('hot'); higher -> cooling ('cool')
        self.assertEqual(
            fm.compute_calendar_surprise("ICSA", {"claims": 181.0}, {"claims": "190K"}),
            ("-9K / 低于预期（就业偏紧）", "hot"),
        )
        self.assertEqual(
            fm.compute_calendar_surprise("ICSA", {"claims": 205.0}, {"claims": "190K"}),
            ("+15K / 高于预期（就业降温）", "cool"),
        )

        # 2) Pending-window UX safeguard: now >= release_utc but NO official actuals yet ->
        #    MUST stay scheduled, actual=None, and MUST NOT wipe nowcast!
        base_sched = {
            "rows": [
                {
                    "id": "CAL-2026-12-GDP",
                    "month": "2026-12",
                    "indicator": "GDP",
                    "agency": "BEA",
                    "scheduledEt": "2026-12-23 08:30 EST",
                    "scheduledBj": "2026-12-23 21:30",
                    "statusCode": "1",
                    "dataSummary": "待公布（2026 Q3 第三次估值）",
                },
                {
                    "id": "CAL-2026-12-PCE",
                    "month": "2026-12",
                    "indicator": "PCE",
                    "agency": "BEA",
                    "scheduledEt": "2026-12-23 08:30 EST",
                    "scheduledBj": "2026-12-23 21:30",
                    "statusCode": "1",
                    "dataSummary": "待公布（2026-11 数据）",
                },
            ],
            "events": [
                {
                    "id": "CAL-2026-12-PCE",
                    "nowcast": "核心 MoM +0.28% / YoY 3.35%",
                    "nowcast_source": "Cleveland Fed",
                    "nowcast_updated_at": "2026-12-22",
                }
            ],
        }
        lagging_inf = {
            "PCE_YOY": {"history": [{"date": "2026-10-01", "value": 3.84}], "history_mom": [{"date": "2026-10-01", "value": 0.32}]},
            "PCE_CORE_YOY": {"history": [{"date": "2026-10-01", "value": 3.26}], "history_mom": [{"date": "2026-10-01", "value": 0.29}]},
        }
        lagging_growth = {
            "GDP_REAL_QOQ_SAAR": {"history": [{"date": "2026-04-01", "value": 2.2}, {"date": "2026-07-01", "value": 4.3}]}
        }
        ff_cal = {
            ("PCE", "2026-12-23"): {"forecasts": {"core_mom": "0.2%"}, "previous": {"core_mom": "0.3%"}, "raw_date": "2026-12-23T08:30:00-05:00"},
            ("GDP", "2026-12-23"): {"forecasts": {"qoq_saar": "4.3%"}, "previous": {"qoq_saar": "4.3%"}, "raw_date": "2026-12-23T08:30:00-05:00"},
            ("ICSA", "2026-12-23"): {"forecasts": {"claims": "190K"}, "previous": {"claims": "181K"}, "raw_date": "2026-12-23T08:30:00-05:00"},
        }
        nowcast_doc = {
            "updated_date": "2026-12-22",
            "monthly": [{"period": "2026-11", "core_pce_mom": 0.28, "core_pce_yoy": 3.35, "pce_mom": 0.14, "pce_yoy": 3.79}],
        }
        pending_res = fm.upgrade_schedule(
            base_sched,
            inflation_series=lagging_inf,
            labor_series={"ICSA": {"history": [{"date": "2026-12-12", "value": 181.0}]}},
            growth_series=lagging_growth,
            fomc_structured={},
            ppi_breakdown={},
            gdp_components={},
            legacy_nfp={},
            legacy_cpi={},
            ff_calendar=ff_cal,
            nowcast_doc=nowcast_doc,
            bea_releases={"pce": {}, "gdp": {}},
            dol_claims=None,
            now_utc_iso="2026-12-23T13:38:00Z",
            ref_date=datetime.date(2026, 12, 23),
        )
        by_id_p = {e["id"]: e for e in pending_res["events"]}
        self.assertEqual(by_id_p["CAL-2026-12-PCE"]["status"], "scheduled")
        self.assertIsNone(by_id_p["CAL-2026-12-PCE"]["actual"])
        self.assertIsNotNone(by_id_p["CAL-2026-12-PCE"]["nowcast"])  # Nowcast NOT prematurely wiped!
        self.assertEqual(by_id_p["CAL-2026-12-GDP"]["status"], "scheduled")
        self.assertIsNone(by_id_p["CAL-2026-12-GDP"]["actual"])

        # 3) Zero-delay BEA + DOL arrival -> PCE, GDP Third Estimate, AND holiday-shifted 2026-12-23 ICSA all sync!
        synced_inf = {
            "PCE_YOY": {
                "history": [{"date": "2026-10-01", "value": 3.90}, {"date": "2026-11-01", "value": 3.75}],
                "history_mom": [{"date": "2026-10-01", "value": 0.34}, {"date": "2026-11-01", "value": 0.06}],
            },
            "PCE_CORE_YOY": {
                "history": [{"date": "2026-10-01", "value": 3.32}, {"date": "2026-11-01", "value": 3.41}],
                "history_mom": [{"date": "2026-10-01", "value": 0.31}, {"date": "2026-11-01", "value": 0.25}],
            },
        }
        bea_rels = {
            "pce": {"2026-11": {"headline_mom": 0.1, "core_mom": 0.2, "headline_yoy": 3.8, "core_yoy": 3.4}},
            "gdp": {("2026 Q3", "third"): {"qoq_saar": 4.3, "prior_estimate_saar": 4.3, "prev_quarter_saar": 2.2}},
        }
        dol_live = {
            "release_date": "2026-12-23",
            "initial_week_ending": "2026-12-19",
            "initial_claims_k": 181.0,
            "previous_initial_claims_k": 181.0,
        }
        synced_res = fm.upgrade_schedule(
            base_sched,
            inflation_series=synced_inf,
            labor_series={"ICSA": {"history": [{"date": "2026-12-12", "value": 181.0}, {"date": "2026-12-19", "value": 181.0}]}},
            growth_series=lagging_growth,
            fomc_structured={},
            ppi_breakdown={},
            gdp_components={},
            legacy_nfp={},
            legacy_cpi={},
            ff_calendar=ff_cal,
            nowcast_doc=nowcast_doc,
            bea_releases=bea_rels,
            dol_claims=dol_live,
            pce_exact_by_ym={"2026-11": {"core_mom": 0.2458386, "core_yoy": 3.413079, "headline_mom": 0.055734, "headline_yoy": 3.750244}},
            now_utc_iso="2026-12-23T13:38:00Z",
            ref_date=datetime.date(2026, 12, 23),
        )
        by_id = {e["id"]: e for e in synced_res["events"]}
        pce_ev = by_id["CAL-2026-12-PCE"]
        self.assertEqual(pce_ev["status"], "released")
        self.assertIn("+0.25%", pce_ev["actual"])
        self.assertIn("3.41%", pce_ev["actual"])
        self.assertEqual(pce_ev["surprise"], "符合预期")
        self.assertEqual(pce_ev["surprise_tone"], "inline")
        self.assertIsNone(pce_ev["nowcast"])

        gdp_ev = by_id["CAL-2026-12-GDP"]
        self.assertEqual(gdp_ev["status"], "released")
        self.assertEqual(gdp_ev["actual"], "实际 GDP SAAR 终值 +4.3%")
        self.assertEqual(gdp_ev["previous"], "二修 +4.3%（前季 +2.2%）")
        self.assertEqual(gdp_ev["surprise"], "符合预期")
        self.assertEqual(gdp_ev["surprise_tone"], "inline")

        # Weekly ICSA Christmas Eve shift (Thu Dec 24 -> Wed Dec 23) + FF alignment + hot tone on lower claims
        self.assertIn("CAL-2026-12-23-ICSA", by_id)
        icsa_ev = by_id["CAL-2026-12-23-ICSA"]
        self.assertEqual(icsa_ev["tier"], "tier2")
        self.assertEqual(icsa_ev["source"], "DOL")
        self.assertEqual(icsa_ev["period"], "2026-12-19 当周")
        self.assertEqual(icsa_ev["release_utc"], "2026-12-23T13:30:00Z")
        self.assertEqual(icsa_ev["status"], "released")
        self.assertEqual(icsa_ev["actual"], "初请 181K")
        self.assertEqual(icsa_ev["consensus"], "初请 190K")
        self.assertEqual(icsa_ev["surprise"], "-9K / 低于预期（就业偏紧）")
        self.assertEqual(icsa_ev["surprise_tone"], "hot")

    def test_frontend_calendar_reverse_sort_and_7d_banner_priority_via_node(self) -> None:
        import subprocess
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node not installed")
        core_path = os.path.join(ROOT_DIR, "assets", "core.js").replace("\\", "/")
        js_code = f"""
import {{ compareCalendarEvents, getGlobalSevenDayEvents }} from 'file:///{core_path}';

const released = [
  {{ id: 'CAL-2026-12-NFP', indicator: 'NFP', tier: 1, release_utc: '2026-12-04T13:30:00Z', status: 'released' }},
  {{ id: 'CAL-2026-12-FOMC', indicator: 'FOMC', tier: 1, release_utc: '2026-12-09T19:00:00Z', status: 'released' }},
  {{ id: 'CAL-2026-12-CPI', indicator: 'CPI', tier: 1, release_utc: '2026-12-10T13:30:00Z', status: 'released' }},
  {{ id: 'CAL-2026-12-PPI', indicator: 'PPI', tier: 2, release_utc: '2026-12-15T13:30:00Z', status: 'released' }},
  {{ id: 'CAL-2026-12-23-ICSA', indicator: 'ICSA', tier: 2, release_utc: '2026-12-23T13:30:00Z', status: 'released' }},
  {{ id: 'CAL-2026-12-GDP', indicator: 'GDP', tier: 2, release_utc: '2026-12-23T13:30:00Z', status: 'released' }},
  {{ id: 'CAL-2026-12-PCE', indicator: 'PCE', tier: 1, release_utc: '2026-12-23T13:30:00Z', status: 'released' }}
];
const relDesc = [...released].sort((a, b) => compareCalendarEvents(a, b, 'desc')).map(e => e.id);
const expRel = ['CAL-2026-12-PCE', 'CAL-2026-12-GDP', 'CAL-2026-12-23-ICSA', 'CAL-2026-12-PPI', 'CAL-2026-12-CPI', 'CAL-2026-12-FOMC', 'CAL-2026-12-NFP'];
if (JSON.stringify(relDesc) !== JSON.stringify(expRel)) {{
  console.error('Released DESC mismatch:', relDesc, expRel);
  process.exit(1);
}}

// Mock now = 2026-12-23T08:00:00Z (5.5h before PCE + GDP + ICSA release!)
const mockNow = Date.parse('2026-12-23T08:00:00Z');
const upcomingMix = [
  {{ id: 'CAL-2027-01-NFP', indicator: 'NFP', tier: 1, release_utc: '2027-01-08T13:30:00Z', status: 'upcoming' }},
  {{ id: 'CAL-2026-12-23-ICSA', indicator: 'ICSA', tier: 2, release_utc: '2026-12-23T13:30:00Z', status: 'upcoming' }},
  {{ id: 'CAL-2026-12-GDP', indicator: 'GDP', tier: 2, release_utc: '2026-12-23T13:30:00Z', status: 'upcoming' }},
  {{ id: 'CAL-2026-12-PCE', indicator: 'PCE', tier: 1, release_utc: '2026-12-23T13:30:00Z', status: 'upcoming' }},
  {{ id: 'CAL-2026-12-31-ICSA', indicator: 'ICSA', tier: 2, release_utc: '2026-12-31T13:30:00Z', status: 'upcoming' }}
];
const win7d = getGlobalSevenDayEvents(upcomingMix, mockNow);
const ids7d = win7d.events.map(e => e.id);
if (win7d.isFallback || JSON.stringify(ids7d) !== JSON.stringify(['CAL-2026-12-PCE', 'CAL-2026-12-GDP', 'CAL-2026-12-23-ICSA'])) {{
  console.error('7D banner mismatch:', win7d);
  process.exit(1);
}}

// Zero-event 7-day fallback -> returns nearest upcoming event with isFallback=true
const farFuture = [
  {{ id: 'CAL-2027-01-NFP', indicator: 'NFP', tier: 1, release_utc: '2027-01-08T13:30:00Z', status: 'upcoming' }},
  {{ id: 'CAL-2027-01-CPI', indicator: 'CPI', tier: 1, release_utc: '2027-01-13T13:30:00Z', status: 'upcoming' }}
];
const fb = getGlobalSevenDayEvents(farFuture, mockNow);
if (!fb.isFallback || fb.events.length !== 1 || fb.events[0].id !== 'CAL-2027-01-NFP') {{
  console.error('Fallback mismatch:', fb);
  process.exit(1);
}}
console.log('JS_UNIT_OK');
"""
        proc = subprocess.run(
            [node_bin, "--input-type=module", "-e", js_code],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, msg=f"stderr={proc.stderr}\nstdout={proc.stdout}")
        self.assertIn("JS_UNIT_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
