# 溯（su-brief）· 个人定制热点与破茧早报系统方案

> **一句话定位**：每天一份最多 8 条的个人定制早报（轻量 Web 站 + 飞书免梯推送），每条只回答三件事：**发生了什么、为什么值得看、点哪里核对**。

## 1. 核心目标与边界

- **同时解决两个需求**：
  1. **高度定制化（自用顺手）**：围绕 L 站（Linux.do）极客阅读口味，聚焦 AI Agent、AI 羊毛与降本情报、开源神器与开发调优、游戏与数字生活。
  2. **打破信息茧房（发现盲区）**：固定留出版面给“跨界但可迁移”的高价值内容与“不同声音对照”。
  3. **海投通用（体面展示）**：一键导出纯公开版静态样刊（自动剥离私人摘录与反馈，并将“AI 羊毛与降本情报”切换为公开标签“模型定价与开发者福利”）。
- **三条防失控铁律**：允许线索不完整、允许缺桶/发短刊、允许调查得出“证据不足”。
- **Non-goals（明确不做）**：多用户账户体系、实时热榜、无限滚动、全网开放搜索、登录态爬虫/绕过人机校验、向量数据库、推荐模型训练、多 Agent 角色协作、复杂推送管理后台。

## 2. 技术栈与运行方式

- **后端与工具链**：`Python 3.12 + uv + FastAPI + Pydantic v2 + httpx + OpenAI Python SDK (Responses API) + SQLite (WAL)`
- **前端**：`React 19 + TypeScript + Vite + Tailwind CSS v4 + lucide-react`（参考 `aihot.news` 极简高密度排版，暗/亮双色切换、左侧筛选栏、右侧滑出溯源抽屉、快捷键与快捷投喂弹窗；打包后由 FastAPI 单进程托管，并提供 Jinja2 `?ssr=1` 回退；`su export` 一键导出公开 React 样刊、`feed.json`、`events/*.json` 与 `/llms.txt`）
- **推送（免梯）**：首发 **飞书群机器人 Webhook**（支持可选签名校验与交互卡片 JSON；未配置时自动 `--dry-run` 输出卡片预览）；预留 `send_brief(issue)` 统一边界，v0.2 扩展飞书长连接双向接收。
- **部署**：单机常驻（先本机试用，后续可迁低配 VPS），SQLite 单文件 + WAL 模式；展示用公开静态页导出至 `site/`（可发布 GitHub Pages）。

## 3. 日刊机制：每日最多 8 条（5 核心 + 2 跨界 + 1 视角对照）

- **排刊顺序**：先挑 `视角对照 (1)` → 再挑 `跨界破茧 (2)` → 最后填 `核心定制 (5)`。
  - 每个事件只占 1 个位置；缺席允许顺延回填（对照→跨界→核心）并记录回填原因；候选不足则发短刊。
- **三个版面桶**：
  - `core`（核心定制）：命中显式兴趣，并有可打开来源支持具体事实。
  - `explore`（跨界破茧）：主领域在核心兴趣之外，但命中一条预设**可迁移问题**并能从原文摘出依据（例：游戏团队复盘匹配延迟命中“省钱/提效/避坑”可入选；纯“某游戏很火”不入选）。
  - `contrast`（视角对照）：同一事件至少 2 份独立、有差异的材料（如官方公告指标 vs HN 评论复现条件）；仅对同一可核查命题存在不相容判断时标“分歧”；转载同公告只算 1 份来源。
- **饱和度降权**：
  - 同一事件无新增实质证据，**7 天内不重刊**（重大更正可重入并标注新增内容）。
  - 同一细主题近 3 期每出现 1 次，本期排序 `× 0.8`，单期最多 2 条。
- **个人反馈闭环（防过滤泡）**：
  - `useful (+1)`、`noise (-1)` 调对应桶内细主题权重；`serendipity (+2)`（破茧惊喜）调“外部领域 × 可迁移问题”权重；`bookmark` 独立进收藏。
  - 可撤销、可改选；**修正幅度封顶基础分 ±20%，30 天半衰减**。

## 4. 初始兴趣与破茧配置（`config/profile.toml`）

- **核心兴趣（4 组）**：
  1. `agent_coding`：Agent 与 AI 编程（Claude Code / Codex / Cursor / MCP / Skills / 开源 Agent 框架）
  2. `ai_deals`：AI 羊毛与降本情报（*公开样刊名：模型定价与开发者福利* — 免费额度、API 降价、内测、学生包、云免费层、低价平替）
  3. `open_source_dev`：开源神器与开发调优（GitHub 热门工具、自托管、部署/网络/性能调优）
  4. `gaming_digital`：游戏与数字生活（副兴趣 — 游戏热点、独立游戏、软件限免）
- **跨界破茧问题（4 个）**：
  1. `cost_alternative`：省钱与平替
  2. `pitfall_debunk`：真实避坑与反吹水
  3. `automation_efficiency`：自动化与提效
  4. `new_paradigm`：好玩的新范式

## 5. 信源分层与半自动 Inbox（X / 小红书 / 即刻 / L 站）

- **自动稳定源（首发 3 源，配置可扩展）**：
  - `hf_blog`：Hugging Face Blog RSS（AI / 模型 / 开源生态）
  - `yystv`：游研社 RSS（游戏 / 行业 / 跨界复盘）
  - `hn_top`：Hacker News Firebase API `topstories`（海外工程与社区讨论入口）
  - *(已预留配置位置：OpenAI News RSS、Simon Willison Atom、GitHub Releases Atom、B 站综合热门游戏过滤)*
- **受限平台（X / 小红书 / 即刻 / L 站）**：
  - 存在严格反爬、登录态风控或 Cloudflare 校验，**不做登录态爬虫，不绕过验证码**，统一走 `POST /api/inbox` 收件箱：
  - 契约：`{raw_text, excerpt?, source_url?}` + 写入端鉴权（`X-API-Token`）+ `Idempotency-Key` 幂等去重。
  - **三种输入**：
    - 仅链接 → `needs_context`（**X / 小红书 / 即刻 / L 站链接绝不自动请求、不展开短链**）
    - 平台分享口令 → 原样保存，提取可见 URL 与标题候选（模板文案不当正文）
    - 链接 + 摘录 → `ready`，注明“用户提供的摘录”；默认 `visibility='private'`，**绝不导出到公开样刊**

## 6. 分层 Agent 边界与离线 Eval（v0.2 ~ v0.3）

- **A · 仅采集（v0.1）**：定时抓源、存证、保守归组、配额排刊；关闭/无 LLM Key 也能确定性出刊。
- **B · 固定跟链（v0.2）**：缺一手依据且明确指向 1 条允许域外链时，规则打开 1 跳。
- **C · 受限调查 Agent（v0.3）**：仅可能入刊且 B 后仍缺一手源或存在可核查冲突时触发；工具仅 `search_local`、`fetch_candidate(id)`、`finish`（工具只收服务端登记的候选 ID，HTTPS/443 + 精确域名白名单 + 公网 IP 校验 + 默认禁重定向）；每日 ≤2 件，每件 ≤3 轮模型、≤2 次外抓、≤2000 输出 tokens、≤45s。
- **按需深挖 Agent（v0.3）**：Web 点击写入 SQLite `jobs` 返回 `202 + job_id`，单 worker 租约领取（崩溃可恢复，不用 `BackgroundTasks`），同证据版本复用结果。
- **两层校验**：OpenAI `client.responses.parse(..., text_format=...)`（Pydantic v2）+ 本地代码核对 `evidence_id` 归属与引句存在性。
- **两组 Eval**：
  1. 归组与补证（约 40 冻结事件）：A / B / C 同快照对比，另加“C 同限 1 次外抓”剥离策略与抓取次数贡献。
  2. 破茧与去噪（10 天冻结池：3 天调参 + 7 天留出盲标）。

## 7. SQLite 核心表（`migrations/001_init.sql`）

- `discoveries`：渠道发现记录，唯一键 `(source, external_id)`
- `evidence_versions`：规范原文版本与内容哈希，区分同 URL 修订与多渠道同文发现，含 `visibility`（`public | private`）
- `events` & `event_evidence`：稳定事件 ID 与按时间追加的证据演化关系（`primary | supporting | contrast | revision | inbox`）
- `inbox_items`：个人投喂记录（支持 `idempotency_key`、`needs_context | ready`、可选关联 `event_id`）
- `brief_items`：按 `(issue_date, slot)` 冻结历史刊期与展示快照
- `feedback`：单用户对事件的评价（`useful | noise | serendipity`）与独立 `bookmarked` 状态
- `jobs` & `runs`：可恢复任务队列（含租约/投递状态）与运行追踪（`trace_json` + token usage）

## 8. 里程碑

- **v0.1（当前）**：3 源存证 → 保守归组 + 8 条配额 + 反馈修正 → FastAPI + Jinja2/HTMX 日刊/事件/Inbox 页 → 飞书 Webhook 卡片推送（含 dry-run）→ 公开静态样刊导出 → 单测与真实出刊验证。
- **v0.2（连用 1 周后）**：B 固定跟链、手机快捷指令 / 飞书长连接双向转发、跨圈层对照视图、误归组拆分、破茧留出周 Eval。
- **v0.3（看证据决定 Agent 上线）**：C 受限调查 Agent、按需深挖 Worker、只读 API 与薄 `SKILL.md`、A/B/C 同条件对照。
