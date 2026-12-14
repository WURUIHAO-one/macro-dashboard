# Macro Dashboard — Agent 研发指南

## 项目定位
美国核心宏观经济数据纯静态看板，采用**模板与数据彻底分离**架构，推送至 GitHub 后由 Cloudflare Pages / Vercel 根目录直接发布（无需构建步骤）。

## 核心目录结构
- `index.html`：前端页面外壳与卡片渲染引擎（修改 UI/排版仅动此文件，不影响数据）。
- `data/*.json`：8 个独立宏观指标与排期数据包（`cpi.json`、`ppi.json`、`nfp.json`、`eci.json`、`gdp.json`、`pce.json`、`fomc.json`、`schedule.json`）。
- `README.md`：本地预览与线上部署说明。

## 安全与仓库红线
- **严禁提交凭据**：任何 `.env`、API Key、Token、Cookie、私钥或本地数据库文件一律不入库。
- **严禁提交大体积依赖或产物**：不引入无必要的重型依赖目录（如 `node_modules/`、`.venv/`）进 Git。
- **严禁破坏模板/数据分离**：更新宏观指标只改 `data/*.json`，不把数据硬编码回 `index.html`；不擅自删除已有指标 JSON 文件。

## 开发与验收约定
- **Worktree 隔离开发**：所有代码与数据改动均在独立 Git Worktree 中完成，验收通过后再合并回 `main`。
- **改动后必做检查**：
  1. 校验 `data/*.json` 全部为合法 UTF-8 JSON：
     `python -c "import glob, json; [json.load(open(f, encoding='utf-8')) for f in glob.glob('data/*.json')]; print('JSON OK')"`
  2. 本地静态预览验证（禁止直接 `file://` 打开）：
     `python -m http.server 8765` → 访问 `http://127.0.0.1:8765`
