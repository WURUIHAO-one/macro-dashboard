# Macro Dashboard Data Schema v2 (`docs/data-schema.md`)

本文档定义 `macro-dashboard` 数据层 v2 契约，供数据管道（`scripts/fetch_macro.py`）、自动校验器（`scripts/validate_data.py`）与静态前端零冲突对接。

## 1. 核心设计原则

1. **模板与数据彻底分离**：所有数据存于 `data/*.json`，前端只读 JSON，严禁硬编码数据。
2. **纯事实口径**：仅记录官方原始读数及基于透明数学规则派生的指标（同比、环比、3M/6M 折年、分位数、净流动性等），**严禁**输出主观观点、预测猜测或投资/买卖建议。
3. **严禁编造或插值**：任何官方源未返回、接口受限（如未配置 `FRED_API_KEY`）或当期尚未发布的指标，一律输出 JSON `null`（前端显示 `N/A`），并将 `status` 标为 `"unavailable"` 或 `"partial"`，绝不以预期值或估算值冒充官方公布值。
4. **向后兼容**：完整保留并维护原有 8 个数据包（`cpi.json`、`ppi.json`、`nfp.json`、`eci.json`、`gdp.json`、`pce.json`、`fomc.json`、`schedule.json`），其中 `schedule.json` 在兼容原 `rows` 结构的同时补齐 v2 `meta` 与 `events`。
5. **数值合法性**：所有 JSON 必须为合法 UTF-8，严禁出现 `NaN`、`Infinity`、`-Infinity`；所有历史数组按日期升序排列且日期不重复。

---

## 2. 通用序列对象：`SeriesV2`

所有 v2 聚合数据文件的 `series` 字典中的每个条目均严格遵循 `SeriesV2` 结构：

```json
{
  "id": "DGS10",
  "name": "10年期美债收益率",
  "en_name": "10-Year Treasury Yield",
  "pillar": "markets",
  "tier": "market",
  "priority": "primary",
  "unit": "%",
  "frequency": "daily",
  "source": "FRED|BLS|BEA|Treasury|NYFed|CBOE|Fed|Existing",
  "source_series": "DGS10",
  "status": "ok|partial|unavailable",
  "latest": {
    "date": "2026-12-17",
    "value": 4.25,
    "previous_date": "2026-12-16",
    "previous_value": 4.21,
    "delta": 0.04,
    "delta_unit": "pp",
    "yoy": null,
    "mom": null,
    "ann_3m": null,
    "ann_6m": null,
    "percentile_3y": 74.2,
    "percentile_5y": 81.0,
    "consensus": null,
    "surprise": null
  },
  "thresholds": [
    { "value": 2.0, "label": "Fed 目标 2.0%", "tone": "target" }
  ],
  "direction_semantics": "higher_is_tighter",
  "description": "美国财政部10年期固定期限名义国债收益率（日频收盘）。",
  "history": [{ "date": "2026-12-17", "value": 4.25 }],
  "history_mom": [],
  "history_3m_ann": []
}
```

### 字段规范

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | `string` | 序列唯一键（与外层 `series` 字典键名一致） |
| `name` / `en_name` | `string` | 中文名 / 英文名 |
| `pillar` | `string` | 所属支柱：`markets` / `desk` / `inflation` / `labor` / `growth` |
| `tier` | `string` | 数据层级：`market` / `tier1` / `tier2` |
| `priority` | `string` | 展示优先级：`primary` / `secondary` |
| `unit` | `string` | 单位：`%`、`pp`、`T USD`、`M USD`、`B USD`、`K`、`pts`、`index`、`ratio`、`JPY` 等 |
| `frequency` | `string` | `daily` / `weekly` / `monthly` / `quarterly` |
| `source` | `string` | 枚举：`FRED` \| `BLS` \| `BEA` \| `Treasury` \| `NYFed` \| `CBOE` \| `Fed` \| `EIA` \| `Yahoo` \| `CFTC` \| `MOF` \| `Existing` |
| `source_series` | `string` | 官方原始序列编码或接口标识 |
| `status` | `string` | 枚举：`ok`（有效数据且覆盖达标）\| `partial`（部分历史或仅最新值可用）\| `unavailable`（当前不可达/缺 API Key） |
| `latest` | `object` | 最新读数对象，所有数值缺省为 `null`；`delta_unit` 枚举 `pp`/`bps`/`%`/`K`/`T USD`/`B USD`/`M USD`/`pts`/`index` |
| `latest.percentile_3y` / `percentile_5y` | `number \| null` | 基于近 3 年 / 近 5 年历史窗口计算的客观百分位（0–100，保留 1 位小数）；执行硬样本跨度门控：`percentile_5y` 要求自然年跨度 `>= 4.4` 年，`percentile_3y` 要求 `>= 2.4` 年，且窗口至少 12 个有效点，不足严格置 `null` |
| `latest.percentile_20y` / `zscore_20y` / `regime_basis` / `regime_sample_years` | `number \| string \| null` | v4.0 跨周期结构标量：对 7 条结构性指标（`BAMLH0A0HYM2`/`BAMLC0A0CM`/`NFCI`/`DFII10`/`ACM_TP10`/`T10Y2Y`/`UNRATE`）在后端基于 20 年历史（2006 至今）预计算标量写入 `latest`，**绝不将 20 年日频历史塞入 `history` 数组**；`regime_basis` 区分 `"20y_structural"` / `"3y_tactical"` / `"5y_cycle"` |
| `latest.consensus` / `latest.surprise` | `number \| null` | 市场一致预期与预期差；首版纯官方 API 默认 `null`，若既有 `data/*.json` 已记录权威一致预期则原样透传 |
| `thresholds` | `array` | 参考阈值线：`{ value, label, tone: "target" \| "warning" \| "danger" \| "neutral" }` |
| `direction_semantics` | `string` | 枚举：`higher_is_hotter` \| `higher_is_tighter` \| `higher_is_stress` \| `higher_is_stronger` \| `neutral` |
| `history` | `array` | 升序 `[{ "date": "YYYY-MM-DD", "value": number }]`；对通胀 YoY 序列为主同比序列 |
| `history_mom` | `array` | 月度环比序列（非月频通胀序列可为空数组 `[]`） |
| `history_3m_ann` | `array` | 3 个月折年率序列（`(I_t / I_{t-3})^4 - 1`，单位 `%`；无原始指数时为空数组 `[]`） |

---

## 3. 核心数学与单位换算约定

1. **美联储净流动性（`NET_LIQUIDITY`）**：
   - FRED 原始单位：`WALCL`（Millions of USD）、`WTREGEN`（Millions of USD）、`RRPONTSYD`（Billions of USD）。
   - 精确换算公式（结果单位 `T USD`，即万亿美元）：
     $$\text{Net Liquidity (T USD)} = \frac{\text{WALCL} - \text{WTREGEN} - \text{RRPONTSYD} \times 1000}{1{,}000{,}000}$$
   - 周频对齐：以 `WALCL` / `WTREGEN` 的周三报告日为基准，匹配当日或最近前一个有效交易日的 `RRPONTSYD`。
2. **通胀动量（月频指数序列）**：
   - 同比（YoY %）：`(I_t / I_{t-12} - 1) * 100`
   - 环比（MoM %）：`(I_t / I_{t-1} - 1) * 100`
   - 3M 折年率（3M Ann %）：`((I_t / I_{t-3})^4 - 1) * 100`
   - 6M 折年率（6M Ann %）：`((I_t / I_{t-6})^2 - 1) * 100`
3. **财政部每日 TGA 余额（`treasury_plumbing.tga_daily`）**：
   - FiscalData `dts/operating_cash_balance` 原始单位为 Millions of USD，统一换算为 **Billions of USD**（除以 `1000`，保留 2 位小数）。
   - `delta_1w_b_usd` / `delta_4w_b_usd` 为最新交易日相对 7 个自然日前 / 28 个自然日前最近有效交易日的差值（正值 = 财政抽水，负值 = 财政放水）。
4. **5Y5Y 远期通胀预期（`T5YIFR`）**：
   - 当配置 `FRED_API_KEY` 时直接取 FRED `T5YIFR`；无 Key 时由美国财政部官方 5Y/10Y 名义与 TIPS 真实收益率曲线按标准复利公式派生：
     `T10YIE = DGS10 - DFII10`，`T5YIE = DGS5 - DFII5`，`T5YIFR = (((1 + T10YIE/100)^10 / (1 + T5YIE/100)^5)^(1/5) - 1) * 100`。
5. **萨姆规则（`SAHMREALTIME`）**：
   - 当配置 `FRED_API_KEY` 时直接取 FRED `SAHMREALTIME`；无 Key 时由 BLS 官方季调失业率 `LNS14000000` 按标准定义计算：最近 3 个月失业率均值减去过去 12 个月（含前 12 期）3 个月失业率均值的最小值（单位 `pp`）。
6. **银行间短期资金面与隐含利率差（v2.1 / v4.0）**：
   - `SOFR_IORB_SPREAD`（单位 `bps`）：`(SOFR - IORB) * 100`，`SOFR` 取自 NY Fed 官方接口，`IORB` 优先取 FRED `IORB` 或美联储官方 `FRB_PRATES_xml.zip`（`RESBM_N.D`），`0 bps` 为回购市场紧绷警戒红线。
   - `DGS2_EFFR_SPREAD`（单位 `bps`）：`(DGS2 - EFFR) * 100`，正值反映市场定价加息预期，负值反映市场押注降息空间，`0 bps` 为政策中性线。
   - `WRESBAL`（单位 `T USD`）：商业银行准备金余额（美联储 H.4.1 `RESH4R_XAW_N.WW` 周均值百万美元 ÷ 1,000,000，或 FRED `WRESBAL` 十亿美元 ÷ 1,000）。
   - `RESERVES_BANK_ASSETS_RATIO`（v4.0 主比率，单位 `%`）：`(WRESBAL_T_USD * 1000 / TLAACBW027SBOG_B_USD) * 100`，周频对齐，强制量纲自检 `[5%, 30%]`；`12.0%` 下限红线 / `13.0%` 警戒带。
   - `RESERVES_GDP_RATIO`（v4.0 宏观辅比率，单位 `%`）：`(WRESBAL_T_USD * 1000 / GDP_B_USD) * 100`，周频准备金前向对齐季频名义 GDP（FRED `GDP` 或 BEA `A191RC`），强制量纲自检 `[3%, 25%]`；`10.0%` LCLoR 下限红线 / `11.0%` 警戒带。
   - `CP_TBILL_SPREAD`（v4.0，单位 `bps`）：`(DCPF3M - DTB3) * 100`（`DCPF3M` 3M AA 金融商票为主，不可用时自动降级 `DCPN3M` 3M AA 非金融商票）；遇 FRED 缺失值 `"."` 单日跳过不截断历史，按最近有效 `DTB3`（≤3 日）对齐；`25 bps` 观察线 / `50 bps` 红线。
   - `market_implied_path`（v4.0）：主源为 Yahoo Finance 未来 12–13 个月 CME 30-Day Fed Funds Futures（`ZQ<M><YY>.CBT`，`implied_rate = 100 - close`），对下旬（>15 日）FOMC 会议自动跳取次月 Clean Month 合约；仅在期货不足时自动降级使用 `DGS3MO/DGS6MO/DGS1/DGS2` 无套利远期公式（`fwd_3m3m` / `fwd_6m6m` / `fwd_1y1y`）。
   - `ACM_TP10`（单位 `%`）：纽约联储 ACM 10Y 美债期限溢价（优先 FRED `THREEFYTP10`，免 Key 直解析官方 `ACMTermPremium.xls` 的 `ACM Daily` 工作表 `ACMTP10` 列）。
   - `WTI_CRUDE`（单位 `USD/bbl`）：WTI 原油现货价（优先 FRED `DCOILWTICO`，免 Key 直解析 EIA 官方 `RWTCd.xls`），归属 `inflation.json` 作为能源供给验证锚。
   - `INFL_EXP_SLOPE_2Y_5Y5Y`（v4.0，单位 `pp`）：`EXPINF2YR - T5YIFR`（克利夫兰 2Y 预期通胀减 5Y5Y 远期预期，`0.00 pp` 期限平水线），归属 `inflation.json`。

---

## 4. 七个核心 v2 数据文件契约

### 4.1 `data/manifest.json`
```json
{
  "schema_version": "2.0",
  "generated_at": "2026-12-18T15:00:00Z",
  "as_of_date": "2026-12-17",
  "sources": { "...": { "status": "ok|partial|unavailable", "note": "..." } },
  "files": {
    "v2": ["manifest.json", "overview.json", "markets-liquidity.json", "inflation.json", "labor.json", "growth.json", "schedule.json", "fed-speakers.json"],
    "legacy": ["cpi.json", "ppi.json", "nfp.json", "eci.json", "gdp.json", "pce.json", "fomc.json", "schedule.json"]
  },
  "coverage_summary": {
    "total_series": 35,
    "ok": 25,
    "partial": 0,
    "unavailable": 10,
    "fred_api_key_configured": false
  }
}
```

### 4.2 `data/overview.json`
- `as_of_date`, `generated_at`
- `regime`:
  - `growth_score` (`number | null`, 绝对底线客观分值，-100 至 +100；采用萨姆规则、失业率/续请同比、实际 GDP/GDPNow、实际零售绝对增速，去静态 NFP 100K 陷阱且绝不用滚动 Z-score 洗白绝对水平)
  - `inflation_score` (`number | null`, 标准化客观分值，-100 至 +100；50% 绝对水平偏离 2.0% + 50% 核心 3M 折年偏离 2.0%)
  - `inflation_level_score`, `inflation_momentum_delta`, `inflation_momentum_label`（独立二阶导 `3M年化 − YoY` 徽章）
  - `growth_momentum_delta`, `growth_momentum_label`（独立增长边际加速/减速徽章）
  - `quadrant`: `"goldilocks" | "reflation" | "stagflation" | "contraction" | "insufficient_data"`
  - `quadrant_label`: 中文象限名
  - `basis_note`: 完整公开象限判定规则与参与计算的客观数值
  - `trajectory`: `[{ "period": "YYYY-MM", "growth_score": number, "inflation_score": number }]`
- `divergences`（v4.0 跨维度背离雷达）：恰好 5 项，固定 `id` 顺序为 `policy_vs_market`, `hard_data_vs_credit_breadth`, `yields_vs_copper_gold`, `liquidity_vs_vol`, `sticky_inflation_vs_commodities`；采用双边极端分位/硬阈值且持续 `>= 5` 交易日防噪音规则，100% 由实时数据动态生成。
- `divergence_summary`: `{ triggered_count, mild_count, aligned_count, total }`
- `thermometers`: 恰好 4 项，顺序与 `id` 固定为：
  1. `rates_policy`（利率与政策预期）
  2. `usd_liquidity`（美元流动性与财政管道，`secondary_metrics` 必含最新每日 `TGA 余额` 与 `TGA 4周变动`）
  3. `vol_credit`（波动率与信用利差）
  4. `growth_inflation`（增长与通胀动量）
  每项字段：`{ id, title, subtitle, status_tone: "easing|neutral|tightening|stress|na", primary_metric: { label, value, unit, date, delta, delta_unit, percentile }, secondary_metrics: [{ label, value, unit, date }] }`
- `transmission_chain`: 4 阶段（`stage`: `1..4`），`id` 固定为 `leading_market`, `real_activity`, `fed_policy`, `risk_assets`，每项含 `{ stage, id, title, subtitle, metrics: [{ series_id, label, value, unit, date, delta, delta_unit }] }`
- `next_tier1_events`: 从 `data/schedule.json` 的 `events` 筛选未来最近的 Tier 1 事件（`FOMC`/`CPI`/`NFP`/`PCE`），按发布时间升序，最多 6 条。

### 4.3 `data/markets-liquidity.json`
- `meta`: `{ generated_at, as_of_date, sources, boundary }`
- `fomc`: 承接自 `data/fomc.json`，结构化包含 `target_lower`, `target_upper`, `target_midpoint`, `range_text`, `latest_meeting_date`, `next_meeting_date`, `action`, `change_bp`, `vote`, `policy_rates`, `sep_median`, `sep_by_date`, `statement_notes`, `links`
- `market_implied_path`（v4.0 新增）：CME 30天联邦基金期货 `ZQ*.CBT` 主源（含 Clean Month 跳月规则、`contracts` 12 月曲线、`meeting_implied` 未来 4 次会议、`dotplot_overlay` 点阵图叠加曲线、`market_vs_sep_gap_bps` 与 `gap_streak_days`）及美债远期兜底。
- `net_liquidity_formula`: `"Net Liquidity (T USD) = (WALCL - WTREGEN - RRPONTSYD * 1000) / 1,000,000"`
- `treasury_plumbing`:
  ```json
  {
    "source": "Treasury",
    "status": "ok|partial|unavailable",
    "tga_daily": {
      "latest_date": "YYYY-MM-DD|null",
      "balance_b_usd": 935.71,
      "delta_1w_b_usd": 12.40,
      "delta_4w_b_usd": -45.20,
      "history": [{ "date": "YYYY-MM-DD", "value": 935.71 }]
    },
    "issuance_mix_monthly": [
      {
        "month": "2026-12",
        "bills_b_usd": 1820.5,
        "coupons_b_usd": 360.2,
        "tips_frn_b_usd": 52.0,
        "total_b_usd": 2232.7,
        "bills_share_pct": 81.5
      }
    ],
    "upcoming_auctions": [
      {
        "cusip": "912810UZ9",
        "announcement_date": "2026-12-17",
        "auction_date": "2026-12-22",
        "issue_date": "2026-12-28",
        "security_type": "Bond",
        "security_term": "19-Year 11-Month",
        "original_term": "20-Year",
        "offering_b_usd": 13.0,
        "reopening": true
      }
    ],
    "recent_key_auctions": [
      {
        "issue_date": "YYYY-MM-DD",
        "auction_date": "YYYY-MM-DD",
        "record_date": "YYYY-MM-DD",
        "security_type": "Note|Bond|TIPS",
        "security_term": "10-Year",
        "offering_b_usd": 39.0,
        "accepted_b_usd": 39.0,
        "bid_to_cover": 2.52,
        "high_yield": 4.415
      }
    ]
  }
  ```
- `fed_policy_directives`:
  ```json
  {
    "source": "Fed",
    "status": "ok|partial|unavailable",
    "policy_tools": {
      "fed_funds_target": "4.00%–4.25%",
      "iorb_pct": 4.15,
      "on_rrp_rate_pct": 4.0,
      "qt_treasury_cap_b_usd": null,
      "qt_mbs_cap_b_usd": null,
      "note": "官方工具利率取自最新 FOMC 实施说明；未在最新官方公告中核实的 QT 月度减持上限保持 null，不杜撰。"
    },
    "recent_releases": [
      {
        "date": "YYYY-MM-DD",
        "category": "monetary|regulatory|liquidity|legislation",
        "title": "Official release title",
        "title_zh": "规则映射中文标题",
        "summary": "Official English digest",
        "summary_zh": "规则映射中文简述",
        "url": "https://www.federalreserve.gov/..."
      }
    ]
  }
  ```
- `series`: 精确包含 36 个键：`DGS3MO`, `DGS6MO`, `DGS1`, `DGS2`, `DGS10`, `T10Y2Y`, `T10Y3M`, `DFII10`, `T5YIFR`, `WALCL`, `WTREGEN`, `RRPONTSYD`, `NET_LIQUIDITY`, `NFCI`, `BAMLH0A0HYM2`, `VIXCLS`, `DTWEXBGS`, `DXY`, `JP10Y`, `US10Y_JP10Y_SPREAD`, `SP500`, `SOFR`, `SOFR_P75`, `SOFR_P99`, `SOFR_99_MEDIAN_SPREAD`, `SRF_USAGE`, `WLCFLPCL`, `EFFR`, `SOFR_IORB_SPREAD`, `WRESBAL`, `DGS2_EFFR_SPREAD`, `ACM_TP10`, `TOTBKCR`, `RESERVES_BANK_ASSETS_RATIO`, `RESERVES_GDP_RATIO`, `CP_TBILL_SPREAD`

### 4.3B `data/desk-vol-positioning.json`（v3.0–v4.3 纯真钱交易台）
- `meta`: `{ schema_version: "2.0", generated_at, as_of_date, sources, boundary }`
- `vol_curve_as_of`: `YYYY-MM-DD`，严格共同交易日对齐日期。
- `vol_curve_snapshot`: 恰好 3 项数组 `[{ tenor: "9D"|"30D"|"3M", label, series_id, date, aligned_date, value }]`，基于最近共同交易日展示期权隐含波动率曲线形态。
- `vol_cone`: SPY 5Y 滚动实现波动率锥（10D/20D/60D/120D）对照同日对齐 CBOE VIX9D / VIX / VIX3M（`as_of_date == aligned_date`）。
- `cot_positioning`: 恰好 4 张核心金融期货合约（`ES` / `13874A`、`NQ` / `209742`、`ZN` / `043602`、`6J` / `097741`），源自美国政府 CFTC TFF（Traders in Financial Futures - Futures Only）免 Key Open Data API：
  - 每项包含 `code`, `name`, `en_name`, `contract_code`, `exchange`, `focus`, `source`, `status`, `latest_date`, `open_interest`, `lev_net`, `lev_net_pct_oi`, `lev_delta_1w`, `lev_percentile_3y`, `asset_mgr_net`, `asset_mgr_net_pct_oi`, `asset_mgr_delta_1w`, `asset_mgr_percentile_3y`, `history: [{ date, lev_net, asset_mgr_net, lev_net_pct_oi, asset_mgr_net_pct_oi, open_interest }]`。
- `cdx_credit`: DTCC CFTC SDR 5Y CDX 信用指数掉期（含 `sample_trading_days`, `sample_start_date`, `sample_disclosure` 样本积累期提示）。
- `series`: 精确包含 15 个键：`VIX9D`, `VIX3M`, `VVIX`, `SKEW`, `VIX_VIX3M_RATIO`, `VIX9D_VIX_RATIO`, `MOVE`, `IWM_SPY_RATIO`, `RSP_SPY_RATIO`, `SMH`, `SMH_SPY_RATIO`, `SMH_RV_20D`, `COPPER_GOLD_RATIO`, `DEXJPUS`, `BAMLC0A0CM`

### 4.4 `data/inflation.json`
- `meta`
- `nowcast`（v2.3 新增）：克利夫兰联储官方实时通胀预测模型锚（`https://www.clevelandfed.org/indicators-and-data/inflation-nowcasting`）：
  - `source` (`"Cleveland Fed"`), `source_url`, `status` (`"ok"|"unavailable"`), `updated_date` (`YYYY-MM-DD`)
  - `monthly`: `[{ period: "YYYY-MM", cpi_mom, cpi_yoy, core_cpi_mom, core_cpi_yoy, pce_mom, pce_yoy, core_pce_mom, core_pce_yoy }]`（已公布官方读数的分项严格保持 `null`，仅展示尚未公布的实时模型预测）
- `cpi_breakdown`: 层级树结构（`period`, `released_at`, `source`, `notes`, `tree` 节点含 `id`, `label`, `en_label`, `series_id`, `nsa_series_id`, `weight_pct`, `mom`, `yoy`, `ann_3m`, `note`, `history`, `history_mom`, `history_3m_ann`, `children`），各节点三口径 5 年月度历史序列均由 BLS Public API 原始指数计算
- `pce_breakdown`: 承接自 `data/pce.json` 与 BEA NIPA `T20804` 月度官方表（`period`, `released_at`, `source`, `supercore`, `savings_rate`, `items`, `notes`）；`supercore`（`IA001260`）与 `items`（`DGDSRG`/`DSERRG`/`DFXARG`/`DNRGRG`/`DHSGRG`/`DPCXRG`）均附带真实 `history`、`history_mom`、`history_3m_ann` 三口径历史序列
- `ppi_breakdown`: 承接自 `data/ppi.json` 与 BLS 最新 PPI（`period`, `released_at`, `source`, `core_bls`, `core_wallstreet`, `items`, `notes`）；`core_bls`、`core_wallstreet` 与各分项均附带真实 `history`、`history_mom`、`history_3m_ann` 三口径 5 年历史序列
- `series`: 精确包含 14 个键：`PPI_YOY`, `PPI_CORE_YOY`, `CPI_YOY`, `CPI_CORE_YOY`, `PCE_YOY`, `PCE_CORE_YOY`, `T5YIFR`, `T5YIE`, `EXPINF1YR`, `EXPINF2YR`, `INFL_EXP_SLOPE_2Y_5Y5Y`, `MEDIAN_CPI`, `TRIMMED_PCE`, `WTI_CRUDE`

### 4.5 `data/labor.json`
- `meta`
- `nfp_breakdown`: 承接自 `data/nfp.json` 与 BLS 数据（`period`, `released_at`, `source`, `headline_payrolls_k`, `revision`, `identity`, `metrics`, `items`）
- `eci_detail`: 承接自 `data/eci.json`，标记 `priority: "secondary"`（`period`, `released_at`, `source`, `measures`, `breakdown`, `real_wage`, `caliber_warning`）
- `series`: 精确包含 8 个键：`ICSA`, `CCSA`, `JTSJOL`, `NFP_PAYROLLS`, `UNRATE`, `AHE_YOY`, `SAHMREALTIME`, `ECI_YOY`（`ECI_YOY.priority = "secondary"`）

### 4.6 `data/growth.json`
- `meta`
- `gdp_components`: 承接自 `data/gdp.json` 与 BEA 数据，标记 `priority: "secondary"`（`period`, `released_at`, `source`, `headline_saar`, `advance`, `previous_quarter`, `extras`, `contributions`, `identity`, `next_release`）
- `series`: 精确包含 5 个键：`GDPNOW`, `GDP_REAL_QOQ_SAAR`, `INDPRO`, `PERMIT`, `RRSFS`

### 4.7 `data/schedule.json`
保留既有顶层字段（`id`, `title`, `window`, `updatedAt`, `lastSchedulerNote`, `rows`, `links`, `boundary`）以确保旧版页面兼容，并新增 v2 顶层字段：
- `meta`: `{ generated_at, as_of_date, sources, boundary }`
- `events`: 列表，每项包含：
  `{ id, title, indicator, tier, release_utc, release_et, release_bjt, period, source, previous, previous_source, consensus, consensus_source, consensus_updated_at, consensus_detail, nowcast, nowcast_source, nowcast_updated_at, actual, surprise, surprise_tone, status }`
  - `tier`: `"tier1"`（FOMC / CPI / NFP / PCE）或 `"tier2"`（PPI / GDP / ECI）
  - `status`: `"released"` | `"scheduled"` | `"no_release"` | `"missed"`
  - `previous` / `previous_source`: 严格按真实上一统计期从官方 `data/*.json` 自动回填，绝不拿滞后两期冒充；远期尚未公布前月的排期保持 `null`。
  - `consensus` / `consensus_source` / `consensus_updated_at` / `consensus_detail`: 由 ForexFactory 公开日历 JSON（`thisweek` / `nextweek`）免 Key 自动拉取；支持 **No-Downgrade 归档保留**（事件滚出两周窗后不清空已抓取预期），尚未出预期时严格为 `null`。
  - `nowcast` / `nowcast_source` / `nowcast_updated_at`: 针对即将发布的 CPI / PCE 事件自动挂接克利夫兰联储对应统计期的官方模型实时预测摘要。
  - `surprise` / `surprise_tone`: 官方 `actual` 落地后与 `consensus_detail` 自动计算客观预期差（`surprise_tone` 枚举：`null` | `"hot"` | `"cool"` | `"inline"` | `"neutral"`）。
  - 月频滞后指标（`NFP` / `CPI` / `PPI` / `PCE`）由校验器强制保证 `(indicator, period)` 唯一无重复。

### 4.8 `data/fed-speakers.json`（v4.3 纯事实官方讲话档案）
- `stance_scoring_status`: `"deprecated_factual_only"`（已彻底废止词袋伪量化打分，旧打分键保留但置为 `null` 以保证下游 JSON 兼容）。
- `meta`: `{ schema_version: "2.2", generated_at, as_of_date, sources, window_months, boundary }`
- `methodology`: 纯事实官方演讲归档与在任严格统计口径说明。
- `summary`: 严格仅统计在任成员（`active_officials_count == officials_count == 8`，卸任存档 `former_officials_count == 2` 独立记录），含 `active_speeches_last_90d`, `active_policy_speeches_last_90d`, `latest_active_speech_date`, `stale_active_officials_count`；旧键 `weighted_stance_score`, `avg_stance_score`, `core_trio_score`, `hawkish_officials`, `neutral_officials`, `dovish_officials` 均为 `null`。
- `officials`: 每项包含 `id`, `name_zh`, `name_en`, `role_zh`, `role_en`, `voter_status`, `policy_weight`, `is_active_member`, `is_core_trio`, `speech_count`, `policy_speech_count`, `speeches_last_90d_count`, `policy_speeches_last_90d_count`, `latest_date`, `latest_policy_date`, `days_since_latest_policy`, `is_stale_speech`（`> 90` 天）, `topic_tags`, `latest_title`, `latest_url`, `latest_quote`, `latest_digest_zh`, `latest_score: null`, `stance_score: null`, `trajectory`。
- `speeches`: 近 18 个月真实历史讲话流（按日期降序），每项含 `id`, `date`, `official_id`, `is_active_member`, `speaker_zh`, `speaker_en`, `role_zh`, `title`, `location`, `source`, `url`, `is_policy_relevant`, `policy_relevant`, `topic_tags`, `digest_zh`, `quotes`, `stance_score: null`。

---

## 5. 校验标准（`scripts/validate_data.py`）

每次拉取后必须通过以下自动化校验：
1. `data/*.json` 全部为合法 UTF-8 JSON，且不含 `NaN` / `Infinity`。
2. 8 个原有数据包存在且可解析；7 个 v2 核心文件存在且顶层字段完整。
3. 每个聚合文件的 `series` 键名与契约 100% 精确匹配，每条 `SeriesV2` 均包含必需字段且枚举合法。
4. 所有 `history` / `history_mom` / `history_3m_ann` 日期严格升序无重复，且数值非 NaN。
5. 当 `WALCL`、`WTREGEN`、`RRPONTSYD` 均可用时，校验 `NET_LIQUIDITY` 的单位换算精度（误差 `< 0.01 T USD`）。
6. 校验 `overview.json` 恰好包含 4 个指定 `id` 的 `thermometers`（含 `usd_liquidity` 的 TGA 联动字段）及 4 阶段 `transmission_chain`。
7. 校验 `markets-liquidity.json` 的 `treasury_plumbing` 与 `fed_policy_directives` 结构完整。
