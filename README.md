# 溯（su-brief）· v0.1

[![CI](https://github.com/X1a0hu/su-brief/actions/workflows/ci.yml/badge.svg)](https://github.com/X1a0hu/su-brief/actions/workflows/ci.yml)
[![Daily Pages](https://github.com/X1a0hu/su-brief/actions/workflows/pages.yml/badge.svg)](https://github.com/X1a0hu/su-brief/actions/workflows/pages.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-teal.svg)](LICENSE)

> **定制热点 · 破茧视角 · 原文可溯**

个人定制热点发现与破茧早报系统：每天自动抓取公开信源，结合个人兴趣与跨界问题筛出**最多 8 条**早报，通过**轻量 Web 站 + 飞书免梯推送**呈现。每条只回答三件事：**发生了什么、为什么值得看、点哪里核对**。

- **在线公开样刊（GitHub Pages 每日 08:00 自动更新）**：https://x1a0hu.github.io/su-brief/ （同时提供 `feed.json` 与 `llms.txt`）
- **本地公开静态样刊（执行 `su export` 后生成，离线可开）**：`site/index.html` 与 `site/feed.json`
- **飞书卡片预览（执行 `su push --dry-run` 后生成）**：`data/feishu_preview.json`
- **完整设计方案**：[docs/design.md](docs/design.md)

---

## 核心特性（v0.1）

1. **每日 8 条配额 + 打破信息茧房**
   - 默认 **`5 核心 + 2 跨界 + 1 视角对照`**，按 `对照 → 跨界 → 核心` 顺序填位；缺席自动顺延回填并记录原因，候选不足则发短刊。
   - **跨界破茧**：不是随机塞热搜，而是 **「外部领域 × 可迁移问题」**（`省钱与平替 / 真实避坑与反吹水 / 自动化与提效 / 好玩的新范式`），必须带原文摘录依据。
   - **防刷屏与温和反馈**：同事件无实质新增 7 天不重刊；同细主题近 3 期每出现一次 `× 0.8`、单期最多 2 条；反馈（`有用 / 噪声 / 破茧惊喜 / 收藏`）可撤销，对下期排序影响**封顶 ±20% 且 30 天半衰减**。
2. **渠道发现与证据版本解耦（SQLite + WAL）**
   - 同一 URL 内容修订保留新 `evidence_versions`（标记 `revision`）；同一内容跨渠道发现共享版本并保留全部 `discoveries`；`independent_source_count` 按上游出处去重，不被同稿转载虚高。
   - 无法解析发布时间时严格保留 `NULL`，不拿抓取时间冒充；支持 `stale_days`（默认 14 天）过滤陈旧缓存。
3. **低摩擦私人收件箱（Inbox · 零封号风险）**
   - 针对 **X / 小红书 / 即刻 / L 站** 等反爬或登录态站点，**绝不自动发起 HTTP 请求、也不展开短链**。
   - 统一 `POST /api/inbox`（支持 `Idempotency-Key` 幂等与 Token 鉴权），兼容三种投喂：仅链接（`needs_context`）、平台分享口令（提取 URL 与标题候选）、链接 + 摘录（`ready`）。支持事后补充摘录与关联/拆开事件。
4. **现代 React 前端（参考 `aihot.news`）+ Agent 友好接口**
   - **`React 19 + TypeScript + Vite + Tailwind CSS v4 + lucide-react`**：暗/亮双主题切换、左侧刊期/版面桶/主题筛选栏、即时搜索（快捷键 `/`）、右侧滑出溯源抽屉、快捷投喂弹窗（快捷键 `n`）与 Toast 反馈。
   - **单进程托管 + 公开静态导出**：`npm run build` 后由 FastAPI 直接托管（`uv run su serve`）；`su export` 自动导出纯公开 React 样刊（内联脱敏 JSON，双击 `file://` 或挂 GitHub Pages 均可离线打开）、`feed.json`、`events/*.json` 与 **`llms.txt`**，自动剥离私人摘录、反馈与写入口，并将 `AI 羊毛与降本情报` 切换为公开名 `模型定价与开发者福利`。（也保留 `?ssr=1` / `--format html` 纯 HTML 回退。）
5. **飞书免梯推送与防盲重**
   - 支持交互式卡片 JSON 与可选 HMAC-SHA256 签名；未配置 Webhook 或带 `--dry-run` 时输出预览 JSON。
   - 基于 SQLite `jobs` 幂等键防同日重复推送；遇到网络超时标记为 `uncertain` 提示人工核对，避免盲重试刷屏。
6. **可选 OpenAI Responses API 润色**
   - 关闭或未配置 `OPENAI_API_KEY` 时纯规则确定性出刊；开启时使用 `responses.parse(..., text_format=LLMCardSummary)` + 本地第二层校验（核对 `evidence_ids` 归属与原文引句存在性），失败自动回退规则摘要。

---

## 技术栈与目录结构

- 后端：`Python 3.12 + uv + FastAPI + Pydantic v2 + httpx + OpenAI SDK + SQLite (WAL)`
- 前端：`React 19 + TypeScript + Vite + Tailwind CSS v4 + lucide-react`（打包由 FastAPI 托管；保留 Jinja2 回退）

```text
config/
  sources.toml            # 数据源与 no_fetch_domains（首发 3 源：HF Blog、游研社、HN）
  profile.toml            # 兴趣（4 组）、跨界问题（4 个）、配额、饱和度与反馈参数
migrations/
  001_init.sql            # 8 张核心 SQLite 表
frontend/                 # React 19 + TS + Vite + Tailwind v4 SPA（dist/ 由 FastAPI 托管）
  src/
    App.tsx / api.ts / types.ts / index.css
    components/           # TopBar / Sidebar / BriefCardItem / EventDrawer / InboxView / InboxModal...
src/su_brief/
  models.py               # 共享 Pydantic v2 数据模型与 TOML/.env 配置加载
  db.py                   # SQLite WAL、渠道/版本/事件/收件箱/刊期/反馈/任务存储
  sources/
    rss.py                # RSS 2.0 + Atom（清洗 HTML 前先提正文外链）
    hn.py                 # Hacker News Firebase API
  pipeline.py             # 采集/回放、归组、三桶排刊、反馈衰减、可选 LLM 两层校验
  delivery.py             # 飞书 Webhook 卡片与签名、超时 uncertain 防盲重
  web.py                  # FastAPI JSON API、/llms.txt 与 SPA 托管（?ssr=1 回退 Jinja2）
  export.py               # 公开静态样刊（spa/html）、feed.json、events/*.json 与 llms.txt 导出
  cli.py                  # su 命令行入口
  templates/ & static/    # Jinja2 回退模板
tests/
  test_su_brief.py        # 核心引擎、排刊、Inbox、飞书、隐私隔离测试
  test_api_spa.py         # REST JSON API、/llms.txt、SPA 托管与导出测试
```

---

## 快速上手

```bash
# 1) 安装后端依赖并构建 React 前端
uv sync
cd frontend && npm install && npm run build && cd ..

# 2) （可选）复制环境变量模板，填入飞书 Webhook / API Token / OpenAI Key
cp .env.example .env

# 3) 跑一次实时抓取并生成今日 8 条早报（--no-llm 表示不调大模型）
uv run su run --no-llm

# 4) 单进程启动本地早报 Web 站（默认 http://127.0.0.1:8000）
uv run su serve
# 若需前端热更新开发：另开终端在 frontend/ 下执行 npm run dev（访问 http://127.0.0.1:5173）

# 5) 飞书推送试发（不填 FEISHU_WEBHOOK_URL 时自动 dry-run）
uv run su push --dry-run --out data/feishu_preview.json

# 6) 导出纯公开静态样刊（自动打包 React SPA + feed.json + events/*.json + llms.txt）
uv run su export --out-dir site
# 如需纯 HTML 版本：uv run su export --format html --out-dir site

# 7) 查看数据库计数与最近运行记录
uv run su status

# 8) 运行离线单元测试
uv run pytest -q
```

### 常用参数
- 强制重排今日刊期：`uv run su run --no-llm --force`
- 离线回放快照：`uv run su run --replay data/snapshots/<file>.json --no-llm --force`
- 手机/脚本投喂 Inbox：
  ```bash
  curl -X POST http://127.0.0.1:8000/api/inbox \
    -H "Content-Type: application/json" \
    -H "Idempotency-Key: share-001" \
    -d '{"raw_text":"https://x.com/user/status/123 很有意思的 Agent 评测","excerpt":"核心结论：先跑固定规则再决定是否加 Agent"}'
  ```

---

## 个人私有源配置（L 站邮件摘要 / X API v2）

开源仓库的 `config/sources.toml` 仅保留免登录公开源；个人账号相关信源统一放在本地 **`config/sources.local.toml`**（已写入 `.gitignore`，绝不会上传 GitHub），密码与 Token 仅保存在 `.env`。`imap` 与 `x` 源默认 `visibility = "private"`，**只出现在本机 Web 早报与飞书推送**，`su export`、`/feed.json` 与 `/llms.txt` 会自动剔除纯私有卡片。

```bash
cp config/sources.local.example.toml config/sources.local.toml
```

- **L 站（`linux.do`）邮箱 IMAP（免梯、不撞 Cloudflare）**：在 L 站「偏好设置 → 电子邮件」开启活动摘要或对关注板块设 Watching/Tracking，可在 QQ 邮箱建收信规则归档到独立文件夹；在 `.env` 填写 `IMAP_USERNAME` 与 16 位 IMAP 授权码 `IMAP_PASSWORD`，并将 `sources.local.toml` 中的 `linuxdo_mail` 改为 `enabled = true`（`readonly=True` 只读打开，不改邮件已读状态；`split_digest_links = true` 自动拆分 Discourse 多话题摘要）。
- **X 官方 API v2（`since_id` 增量拉取）**：支持 `list`（建 20–30 个核心博主 List 控成本）、`timeline`（全量关注倒序流）与 `bookmarks`（书签）。
  - **公开 List（Bearer Token）**：在 `.env` 填入 `X_BEARER_TOKEN` 并启用 `x_ai_list`。
  - **关注主页 / 书签（OAuth 2.0 PKCE + 自动刷新）**：在 X Developer Console 开启 OAuth 2.0 并把 Callback URI 设为 `http://127.0.0.1:8765/callback`，在 `.env` 填入 `X_CLIENT_ID`（Web App 另填 `X_CLIENT_SECRET`），执行 `uv run su x-auth`（远程/无回调环境加 `--manual`）完成登录；令牌与轮换后的 `refresh_token` 会原子保存在本地 `data/x_oauth.json`（已写入 `.gitignore`），在 `sources.local.toml` 中配置 `auth = "oauth2"` 即可自动沿用当前账号 `user_id` 并在过期或收到 `401` 时自动刷新。
  - 每次仅发单页请求，并将 `list` / `timeline` 的最大 ID 存入 SQLite `source_cursors` 表避免重复扣费（建议同时在 X Developer Console 设置消费上限）。

## 路线图

- **v0.1（当前已完成）**：3 源存证 → 保守归组 + 8 条配额 + 反馈修正 → FastAPI + Jinja2/HTMX 动态站 → 飞书卡片推送（含 dry-run）→ 公开静态样刊导出 → 18 项离线 pytest。
- **v0.2（连用 1 周后）**：固定 1 跳一手跟链、手机快捷指令 / 飞书长连接双向转发、跨圈层视角对照增强、破茧留出周盲标 Eval。
- **v0.3（按评测决定上线）**：受限调查 Agent（`search_local` / `fetch_candidate(id)` / `finish`）、SQLite Worker 异步按需深挖、A/B/C 同条件离线对照与薄 `SKILL.md`。
