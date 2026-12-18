# Macro Dashboard — Agent 研发指南

## 项目定位
美国核心宏观经济数据纯静态看板，采用**模板与数据彻底分离**架构，通过 **GitHub Actions 云端定时拉取官方数据 + GitHub Pages 自动发布**（同样兼容 Cloudflare Pages / Vercel 根目录直出，无需构建步骤）。

## 核心目录结构
- `index.html`：前端页面外壳与渲染引擎（修改 UI/排版仅动前端文件，不影响数据）。
- `data/*.json`：
  - 原有 8 个单指标与排期数据包：`cpi.json`、`ppi.json`、`nfp.json`、`eci.json`、`gdp.json`、`pce.json`、`fomc.json`、`schedule.json`。
  - Schema v2 聚合数据包：`manifest.json`、`overview.json`、`markets-liquidity.json`、`inflation.json`、`labor.json`、`growth.json`（及升级兼容的 `schedule.json`）。
- `scripts/fetch_macro.py`：官方宏观数据拉取与派生计算脚本（仅使用 Python 标准库）。
- `scripts/validate_data.py`：全量 UTF-8、Schema v2 完整性、无 `NaN`/`Infinity`、时间升序与单位换算校验脚本。
- `docs/data-schema.md`：Schema v2 完整数据契约与换算规范。
- `.github/workflows/update-macro.yml` & `.github/workflows/deploy-pages.yml`：云端定时拉数与 Pages 自动发布工作流。
- `README.md`：本地预览、GitHub Actions Secret 配置与线上部署说明。

## 安全、纯事实与仓库红线
- **严禁提交凭据**：任何 `.env`、API Key（如 `FRED_API_KEY`、`BLS_API_KEY`）、Token、Cookie、私钥或本地数据库文件一律不入库；脚本只能通过 `os.environ.get(...)` 读取。
- **严禁提交本地工具目录与大体积依赖**：`.gemini/`、`.claude/`、`.codex/`、`node_modules/`、`.venv/` 等一律被 `.gitignore` 忽略。
- **严禁破坏模板/数据分离**：更新宏观指标只改 `data/*.json` 或运行 `scripts/fetch_macro.py`，不把数据硬编码回 `index.html`；不擅自删除已有 8 个指标 JSON 文件。
- **纯事实与零编造原则**：严禁生成主观观点、预测猜测或投资建议；官方源缺失、未发布或未配置 `FRED_API_KEY` 时一律写 `null` 并标 `"unavailable"`，绝不插值或用预期值冒充公布值。

## 开发与验收约定
- **Worktree 隔离开发**：所有代码与数据改动均在独立 Git Worktree 中完成，验收通过后再合并回 `main`。
- **改动后必做检查**：
  1. 运行官方数据管道与 Schema v2 全量校验：
     ```powershell
     python scripts/fetch_macro.py
     python scripts/validate_data.py
     ```
  2. 本地静态预览验证（禁止直接 `file://` 打开）：
     `python -m http.server 8765` → 访问 `http://127.0.0.1:8765`
- **云端自动化配置要点**：
  - 仓库 Actions Secret 需配置 `FRED_API_KEY`（免费申请），Pages Source 设为 `GitHub Actions`。
  - `update-macro.yml` 仅在 `validate_data.py` 通过且 `data/` 确有变更时提交，完成后通过 `workflow_run` 自动触发 `deploy-pages.yml`。
