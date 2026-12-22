# US Macro Desk — Static Read-Only AI Agent API Contract

US Macro Desk 发布一组**纯静态、零鉴权、只读、单行紧凑（UTF-8）**的官方美国宏观经济与跨资产交易台 JSON 数据集，供外部 AI Agent、轻量 MCP 工具与本地复盘脚本直接消费。

- **主站访问地址**：`https://macro.willer.top/`（原 `https://wuruihao-one.github.io/macro-dashboard/` 由 GitHub Pages 自动 301 重定向）
- **AI 一键发现入口（llms.txt）**：`https://macro.willer.top/llms.txt`（面向外部 LLM / AI Agent 的精简只读接入说明）
- **Base URL**：`https://macro.willer.top/data/`（入口清单：`https://macro.willer.top/data/manifest.json`）
- **Schema Version**：`2.0`（v4.3 数据严谨性、高频拐点脉冲与 DXY / 美日利差升级版；共 77 条唯一序列）
- **纯事实红线**：所有字段均为官方公开源客观读数与确定性派生指标；不含主观预测或投资建议。官方源缺失、未公布或暂不可达时一律输出 `null` 并标示 `"status": "unavailable"`，绝不插值或伪造。

---

## 1. 推荐读取顺序（Discovery Flow）

外部 Agent 应严格采用**按需分层读取**，避免无意义拉取全量历史曲线浪费上下文窗口：

1. **先读 `manifest.json`**（~4 KB）：检查 `as_of_date`、`coverage_summary`、`sources` 健康状态与 `api_contract.endpoints` 字节大小及路径。
2. **再读 `overview.json`**（~14 KB）：15 秒掌握四象限坐标（`regime`）、独立增长/通胀二阶导动量、5 组跨维度背离雷达（`divergences`）、四维温度计（`thermometers`）与近期 Tier 1 催化事件（`next_tier1_events`）。
3. **按需读 `schedule.json` 或各支柱 JSON**：仅当需要深入查验利率/流动性/期权波动率锥/CFTC 持仓/CDX 掉期/通胀 27 分项/EIA 季节性库存/联储讲话原文时再拉取对应文件。

---

## 2. 静态 JSON 端点清单

| 优先级 | 文件 | URL | 定位与职责 | 更新频率 | 核心顶层字段 |
| :---: | :--- | :--- | :--- | :--- | :--- |
| **P1** | `manifest.json` | `.../data/manifest.json` | 入口清单、数据源健康、覆盖率统计与只读 API 契约 | 工作日 6 次（UTC） | `schema_version`, `as_of_date`, `coverage_summary`, `sources`, `api_contract` |
| **P1** | `overview.json` | `.../data/overview.json` | 宏观主线总览：四象限、背离雷达、四维温度计、四阶段传导链 | 工作日 6 次（UTC） | `regime`, `divergences`, `divergence_summary`, `thermometers`, `transmission_chain`, `next_tier1_events` |
| **P1** | `schedule.json` | `.../data/schedule.json` | 美国宏观事件排期（含前值、一致预期、克利夫兰 Nowcast 与 Surprise） | 工作日 6 次（UTC） | `meta.consensus_feed_status`, `events`, `rows` |
| **P2** | `markets-liquidity.json` | `.../data/markets-liquidity.json` | FOMC 政策锚、CME ZQ 隐含利率路径、净流动性、LCLoR 准备金、SOFR 离散度、SRF/贴现窗口、财政 TGA/拍卖微观质量与美债曲线 | 工作日 6 次（UTC） | `fomc`, `market_implied_path`, `treasury_plumbing`, `fed_policy_directives`, `series` |
| **P2** | `desk-vol-positioning.json` | `.../data/desk-vol-positioning.json` | CBOE 波动率曲面、SPY 5Y 波动率锥 vs IV/VRP、CFTC COT TFF 持仓、DTCC CFTC 5Y CDX 掉期、SMH 半导体透镜与跨资产比率 | 工作日 6 次（UTC） | `vol_curve_snapshot`, `vol_cone`, `cot_positioning`, `cdx_credit`, `series` |
| **P2** | `inflation.json` | `.../data/inflation.json` | PPI/CPI/PCE/5Y5Y 传导链、短端预期斜率、克利夫兰 Nowcast、27 节点层级拆解与 EIA 5Y 季节性库存 | 工作日 6 次（UTC） | `nowcast`, `energy_inventories`, `cpi_breakdown`, `pce_breakdown`, `ppi_breakdown`, `series` |
| **P2** | `labor.json` | `.../data/labor.json` | 周度初请/续请（ICSA/CCSA）、JOLTS、非农/失业率/时薪、萨姆规则与季度 ECI | 工作日 6 次（UTC） | `nfp_breakdown`, `eci_detail`, `series` |
| **P2** | `growth.json` | `.../data/growth.json` | 亚特兰大联储 GDPNow、实际 GDP QoQ SAAR、INDPRO、PERMIT、RRSFS 与 GDP 分项贡献 | 工作日 6 次（UTC） | `gdp_components`, `series` |
| **P3** | `fed-speakers.json` | `.../data/fed-speakers.json` | 美联储与纽约联储官员近期讲话库、确定性鹰鸽打分与立场轨迹 | 工作日 6 次（UTC） | `summary`, `officials`, `speeches` |

> 兼容保留：仓库同时保留 `cpi.json`、`ppi.json`、`nfp.json`、`eci.json`、`gdp.json`、`pce.json`、`fomc.json` 等 8 个单指标兼容包，但 AI Agent 应统一消费上方 9 个 Schema v2 端点。

---

## 3. 数据纪律、单位与缺失值规范

### 3.1 `SeriesV2` 通用字段与体积纪律
- 每条序列包含 `id`, `name`, `en_name`, `pillar`, `unit`, `frequency`, `source`, `source_series`, `status`, `freshness`, `freshness_note`, `latest`, `thresholds`, `direction_semantics`, `history`（以及通胀/消费类的 `history_mom`、`history_3m_ann`）。
- **5Y 序列化截断 + 硬跨度门控分位**：为控制静态体积（全库 16 个 JSON 严格 `< 3.2 MiB`），`history` 数组仅保留近 5 年升序点位；`percentile_5y` 强制要求样本自然年跨度 `>= 4.4` 年（FRED 3Y 截断的 `BAMLH0A0HYM2` / `BAMLC0A0CM` 严格置 `null`），`percentile_3y` 要求 `>= 2.4` 年；长周期结构指标的 20 年分位与 Z-score 仅在样本 `>= 10` 年时写入 `latest.percentile_20y` / `latest.zscore_20y`。
- **零负零与有限数**：全库严禁 `NaN`、`Infinity` 或 `-0.0`。

### 3.2 关键单位约定
- 收益率 / 同比 / 环比：`%`（变动 `delta_unit` 常用 `pp` 或 `bps`）。
- 美联储净流动性 `NET_LIQUIDITY` / 准备金 `WRESBAL` / 商业银行信贷 `TOTBKCR`：`T USD`（万亿美元）。
- 资产负债表分项 `WALCL` / `WTREGEN`：`M USD`（百万美元）；`RRPONTSYD` / TGA 日频 `tga_daily`：`B USD`（十亿美元）。
- 准备金占比 `RESERVES_BANK_ASSETS_RATIO`（`5%–30%`）与 `RESERVES_GDP_RATIO`（`3%–25%`）：`%`。
- EIA 原油/汽油季节性库存 `energy_inventories`：`M bbl`（百万桶，由 EIA 官方千桶换算）。
- DTCC CFTC 5Y CDX `cdx_credit`：`CDX_IG_5Y` 为利差 `bp`，`CDX_HY_5Y` 为价格 `pts`（严禁混用单位）。
- 水下资金与紧急流动性（v4.2）：`SOFR_P75` / `SOFR_P99` 为 `%`，`SOFR_99_MEDIAN_SPREAD` 为 `bps`；`SRF_USAGE` 与 `WLCFLPCL` 统一为 `B USD`（十亿美元，保留 3 位小数）。
- SMH 半导体现货透镜（v4.2）：`SMH` 为 `USD`，`SMH_SPY_RATIO` 为 `ratio`，`SMH_RV_20D` 为 `%`（年化实现波动率）。
- DXY 与美日 10Y 利差（v4.3）：`DXY`（ICE 美元指数，`DX-Y.NYB`）为 `pts`；`JP10Y`（日本财务省 MOF 官方 10Y JGB CSV）为 `%`；`US10Y_JP10Y_SPREAD`（同日严格对齐 `DGS10 - JP10Y`）为 `%`（`delta_unit: "bps"`）。
- `fed-speakers.json`（v4.3）：已彻底废止词袋伪量化打分（`stance_scoring_status: "deprecated_factual_only"`，`weighted_stance_score`/`avg_stance_score`/`core_trio_score`/`stance_score` 均为 `null`），改为纯事实官方讲话档案与在任严格统计。

### 3.3 v4.2 新增字段精确路径与消费语义（宏观读数分析师对接规范）

| 模块 | 精确 JSON 路径 | 字段名 / Key | 单位 | 数据源 | 计算公式 / 过滤与零值语义 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **SOFR 离散度** | `markets-liquidity.json` → `series.SOFR_P75` | `SOFR_P75` | `%` | NY Fed `rates/secured/sofr/search.json` | 原始 `percentPercentile75`（5Y 日频） |
| **SOFR 离散度** | `markets-liquidity.json` → `series.SOFR_P99` | `SOFR_P99` | `%` | NY Fed `rates/secured/sofr/search.json` | 原始 `percentPercentile99`（5Y 日频） |
| **SOFR 离散度** | `markets-liquidity.json` → `series.SOFR_99_MEDIAN_SPREAD` | `SOFR_99_MEDIAN_SPREAD` | `bps` | NY Fed `rates/secured/sofr/search.json` | `(percentPercentile99 - percentRate) * 100`，与 `SOFR_IORB_SPREAD` 同口径（`bps`）；任一分位缺失时跳过不编造 |
| **SRF 氧气瓶** | `markets-liquidity.json` → `series.SRF_USAGE` | `SRF_USAGE` | `B USD` | NY Fed `rp/results/search.json?operationTypes=Repo` | **严格过滤** `operationType == "Repo"` 且 `term == "Overnight"`，排除 `Reverse Repo`（ON RRP）、`Term` 回购与 `Small Value Exercise (SVE)` 演练；同日早午多笔按 `operationDate` 求和后 `/ 1e9` 转 `B USD`。**零值语义**：流动性充裕日成交 `0.000 B USD` 为**真实有效数据（`status: "ok"`）**，绝非缺失或 `unavailable` |
| **贴现窗口** | `markets-liquidity.json` → `series.WLCFLPCL` | `WLCFLPCL` | `B USD` | FRED `WLCFLPCL`（主） / Fed H.4.1 XML `RESPPALDP_N.WW`（免 Key 官方同源备） | 美联储 H.4.1 周三余额 `Loans: Primary Credit`，原始 `M USD` 严格 `/ 1000.0` 转 `B USD`（3 位小数）；FRED `.` 缺失值跳过不插值 |
| **美债拍卖微观** | `markets-liquidity.json` → `treasury_plumbing.recent_key_auctions[]` | `primary_dealer_pct` / `indirect_bidder_pct` / `direct_bidder_pct` | `%` | TreasuryDirect `TA_WS` + FiscalData `od/auctions_query` | 分别以一级交易商 / 间接投标人 / 直接投标人竞争性获配额除以 `comp_accepted`（`subtotalCompetitiveParAwardedInsideOfOfferingAmount`）乘 `100`，三者之和约 `100%`；任一分子或分母缺失置 `null` |
| **美债拍卖尾差** | `markets-liquidity.json` → `treasury_plumbing.recent_key_auctions[]` | `tail_bps`, `wi_yield`, `tail_status`, `tail_note`, `median_yield`, `high_minus_median_bps` | `bps` / `%` | TreasuryDirect + FiscalData | **零伪造声明**：经实盘核查，免费官方拍卖源（TreasuryDirect / FiscalData）均**不含** 1:00 PM ET 盘中 OTC When-Issued（WI）报价；故 `wi_yield` 与 `tail_bps` 严格保持 `null` 且 `tail_status: "unavailable"`（同时记录在 `treasury_plumbing.auction_tail_wi_status` 与 `manifest.json#coverage_summary.subfields_unavailable`）。绝不拿 `median_yield` 或前日 CMT 冒充 WI；官方 `median_yield` 仅通过独立语义字段 `high_minus_median_bps = (high_yield - median_yield) * 100` 另行透传 |
| **SMH 半导体** | `desk-vol-positioning.json` → `series.SMH` | `SMH` | `USD` | Yahoo Finance (`SMH`) | VanEck 半导体 ETF 5Y 日频收盘价（`latest` 含最新价/日期/日涨跌/3Y&5Y 分位） |
| **SMH 相对强弱** | `desk-vol-positioning.json` → `series.SMH_SPY_RATIO` | `SMH_SPY_RATIO` | `ratio` | Yahoo Finance (`SMH` / `SPY`) | `SMH / SPY` 按共同交易日严格对齐，结构与 `IWM_SPY_RATIO` / `RSP_SPY_RATIO` 完全一致 |
| **SMH 实现波动** | `desk-vol-positioning.json` → `series.SMH_RV_20D` | `SMH_RV_20D` | `%` | Yahoo Finance (`SMH`) | 20 交易日年化实现波动率：`std(ln(P_t / P_{t-1}), ddof=1) * sqrt(252) * 100`，与 `vol_cone` 中 SPY 20D RV 公式完全一致 |

---

## 4. 更新节奏、发布熔断与降级字段语义

### 4.1 云端更新节奏与发布熔断（Publish Circuit Breaker）
- **定时调度**：GitHub Actions 在每个工作日 `12:40`、`13:40`、`14:40`、`19:15`、`22:30 UTC`（及周三 FOMC `18:15 UTC`）自动执行：
  1. `python -m unittest discover -s tests -v`（零外网离线单测）
  2. `python scripts/fetch_macro.py`（官方源抓取 + No-Downgrade 本地保护）
  3. `python scripts/validate_data.py --strict-gate`（发布熔断门禁）
- **熔断红线**：任一核心检查不通过（如 `ok_count < 62` 或可用率 `< 85%`、存在非紧凑/空/损坏 JSON、总 JSON 体积 `> 3.0 MiB`、LCLoR 比率或 `WLCFLPCL`/`SRF_USAGE`/`SMH_RV_20D` 量纲异常、美债拍卖获配三项占比之和偏离 `[95%, 105%]` 或 `tail_status="unavailable"` 时夹带伪造 `tail_bps`、通胀分项历史节点 `< 27`）即以非零状态码阻断 `git commit` 与 GitHub Pages 部署，死保线上最后一版健康快照。

### 4.2 卡片级新鲜度与降级标注（`freshness`）
每条 `SeriesV2` 及主要结构块（`market_implied_path`, `vol_cone`, `energy_inventories`, `cdx_credit`, `nowcast`）均携带 `freshness` 与 `freshness_note`：

| `freshness` | 含义 | 判定规则 |
| :--- | :--- | :--- |
| `live` | 正常新鲜 | 官方实时源直连，且最新日期处于对应频率 SLA 窗口内 |
| `cached` | 缓存保护 | 触发 No-Downgrade 本地缓存保护（保留最近一次官方健康读数） |
| `fallback` | 官方备用源降级 | 主源暂缺时切换至官方备用计算/序列（如 ZQ 期货不足 6 个月切美债远期，或 `DCPF3M` 切 `DCPN3M`） |
| `stale` | 滞后/不可用 | 数据不可用，或最新观测日期超出期末频率 SLA 阈值：`daily > 7d`（`ACM_TP10 > 35d`）、`weekly > 18d`、`monthly` 期末后 `> 62d`、`quarterly` 季末后 `> 130d`、`quarterly_nowcast` 季末后 `> 35d` |

---

## 5. 快速消费示例

### 5.1 `curl` + `jq` 一键巡检宏观状态
```bash
BASE="https://macro.willer.top/data"

# 1) 检查数据覆盖率与更新时间
curl -fsSL "$BASE/manifest.json" | jq '{as_of_date, coverage: .coverage_summary, endpoints: (.api_contract.endpoints | length)}'

# 2) 读取四象限 + 跨维度背离雷达 + 近期 Tier 1 事件
curl -fsSL "$BASE/overview.json" | jq '{
  as_of_date,
  quadrant: .regime.quadrant_label,
  growth: .regime.growth_score,
  inflation: .regime.inflation_score,
  divergences: [.divergences[] | {id, status, left: .left_leg.value, right: .right_leg.value}],
  next_events: [.next_tier1_events[:3][] | {title, release_bjt, previous, consensus, nowcast}]
}'
```

### 5.2 Python 标准库复盘脚本（零第三方依赖）
```python
import json
import urllib.request

BASE = "https://macro.willer.top/data/"

def get_json(name: str) -> dict:
    with urllib.request.urlopen(BASE + name, timeout=15) as r:
        return json.loads(r.read().decode("utf-8"))

manifest = get_json("manifest.json")
overview = get_json("overview.json")
desk = get_json("desk-vol-positioning.json")

print("As of:", manifest["as_of_date"], "| Coverage:", manifest["coverage_summary"])
print("Regime:", overview["regime"]["quadrant_label"],
      f"(G={overview['regime']['growth_score']}, I={overview['regime']['inflation_score']})")
print("Active Divergences:", overview["divergence_summary"])

for w in desk.get("vol_cone", {}).get("windows", []):
    print(f"SPY {w['window']}: RV={w['current_rv']} (p{w['current_rv_pct']}%), IV={w['iv']}, VRP={w['iv_minus_rv']}")

cdx = desk.get("cdx_credit", {}).get("indices", {})
for code, item in cdx.items():
    print(f"{code}: {item.get('value')} {item.get('unit')} (as of {item.get('latest_date')}, freshness={item.get('freshness')})")
```
