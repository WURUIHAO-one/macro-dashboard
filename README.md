# Macro Dashboard（宏观数据看板）

美国核心宏观经济数据纯静态看板，采用**模板与数据彻底分离**架构，支持 **GitHub Actions 云端定时拉取官方数据 + GitHub Pages 自动发布**（无需前端构建步骤）。

## 在线访问

- **主访问地址**：`https://macro.willer.top/`（原 `https://wuruihao-one.github.io/macro-dashboard/` 由 GitHub Pages 自动 301 重定向）
- **AI Agent 一键发现入口（llms.txt）**：`https://macro.willer.top/llms.txt`（面向外部 LLM / AI Agent 的标准只读接入协议）
- **静态只读数据清单（AI Agent API 入口）**：`https://macro.willer.top/data/manifest.json`（详见 [docs/api-contract.md](docs/api-contract.md)）

## 核心结构

- `index.html`：前端页面外壳与渲染引擎（改排版/UI 只动前端文件，绝不影响数据）
- `data/*.json`：
  - **Schema v2 聚合数据**（供新版看板消费）：`manifest.json`、`overview.json`、`markets-liquidity.json`、`inflation.json`、`labor.json`、`growth.json`、`schedule.json`
  - **原有单指标数据包**（完整保留历史事实并同步维护）：`cpi.json`、`ppi.json`、`nfp.json`、`eci.json`、`gdp.json`、`pce.json`、`fomc.json`、`schedule.json`
- `scripts/fetch_macro.py`：仅使用 Python 标准库的官方数据拉取与派生计算管道（BLS、BEA、FRED、美国财政部、纽约联储、美联储 H.4.1/RSS、CBOE 等）
- `scripts/validate_data.py`：全量 UTF-8、Schema v2 契约、无 `NaN`/`Infinity`、时间升序与单位换算自动校验脚本
- `docs/data-schema.md`：Schema v2 字段契约与数学换算说明
- `.github/workflows/update-macro.yml`：工作日定时拉取官方数据、校验并自动提交 `data/*.json`
- `.github/workflows/deploy-pages.yml`：主分支推送或数据更新成功后自动发布至 GitHub Pages

## 本地更新与预览

### 1. 拉取官方数据并校验

```powershell
# 可选：如拥有免费 FRED API Key，可通过环境变量注入以获取全量 FRED 序列（绝不写入代码库）
# $env:FRED_API_KEY = "your_fred_api_key"

python scripts/fetch_macro.py
python scripts/validate_data.py
```

无 `FRED_API_KEY` 时，脚本会自动走官方免 Key 接口（BLS Public API v1、BEA NIPA、美国财政部每日收益率曲线/FiscalData/TreasuryDirect、纽约联储 ON RRP、美联储 H.4.1 与官方 RSS、芝加哥/达拉斯联储公开数据、CBOE VIX）最大化获取最新真实官方数据；无法通过免 Key 源获取的序列将如实标记为 `"unavailable"` 且值为 `null`，绝不编造或插值。

### 2. 本地静态预览

由于页面通过 `fetch('./data/*.json')` 动态加载数据，请使用本地静态服务器预览（不要直接双击 `file://`）：

```powershell
python -m http.server 8765
```

然后在浏览器访问：`http://127.0.0.1:8765`

## 云端自动化配置（GitHub Actions + GitHub Pages）

1. **配置 `FRED_API_KEY` Secret（推荐）**
   - 在 [FRED API Keys](https://fred.stlouisfed.org/docs/api/api_key.html) 免费申请 API Key。
   - 打开 GitHub 仓库 → **Settings → Secrets and variables → Actions → New repository secret**：
     - Name：`FRED_API_KEY`
     - Secret：粘贴你的 FRED API Key（严禁提交到任何仓库文件）
   - （可选）若持有 BLS v2 Key，可同样添加 `BLS_API_KEY` Secret；不配置时自动使用 BLS Public API v1。
2. **开启 GitHub Pages**
   - 打开 GitHub 仓库 → **Settings → Pages → Build and deployment → Source**，选择 **GitHub Actions**。
3. **自动运行机制**
   - `.github/workflows/update-macro.yml` 在每个工作日美股/美 macro 发布与收盘窗口（13:45 / 19:15 / 22:30 UTC）自动运行，也可在 Actions 页面点击 **Run workflow** 手动触发。
   - 数据通过 `scripts/validate_data.py` 校验且有变动时，自动提交至 `main`，并触发 `.github/workflows/deploy-pages.yml` 重新发布 GitHub Pages。
   - 本站仍完全兼容 **Cloudflare Pages** 或 **Vercel** 根目录直出部署。

## 口径边界

全部数据均为**纯事实口径**（官方公布值与透明规则派生值），不含任何主观观点、预测猜测或买卖/投资建议。
