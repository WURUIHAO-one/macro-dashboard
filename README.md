# Macro Dashboard（宏观数据看板）

美国核心宏观经济数据静态看板，采用**模板与数据彻底分离**架构：

- `index.html`：前端页面外壳与卡片渲染引擎（改排版/UI 只动此文件，绝不影响数据）
- `data/*.json`：8 个独立指标与排期数据包（`cpi.json`、`ppi.json`、`nfp.json`、`eci.json`、`gdp.json`、`pce.json`、`fomc.json`、`schedule.json`），后续由「宏观数据哨兵」按需更新对应小文件

## 本地预览

由于页面通过 `fetch('./data/*.json')` 动态加载数据，请用本地静态服务器打开（不要直接双击 `file://`）：

```powershell
python -m http.server 8765
```

然后在浏览器（或 Orca 内置浏览器 Design Mode）访问：`http://127.0.0.1:8765`

## 线上部署

纯静态站点，直接推送至 GitHub 后关联 **Cloudflare Pages** 或 **Vercel**（根目录直接发布，无需构建命令），每次更新 `data/*.json` 并 `git push` 后自动上线。
