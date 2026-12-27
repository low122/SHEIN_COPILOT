# O1 附加题 · AI 选品助手 Copilot —— 24 小时 Hackathon 计划

> 方向：**后端 + LLM Agent**，不做模型训练。
> 比赛已截止，这是个人项目，目标是写进简历。

## 0. 一句话目标

给审核运营做一个"能解释、能被推翻、能追溯"的选品助手后端：
输入一件商品 → 给出 放行/驳回 建议 + 有证据的理由；运营可以追问、可以推翻，每一步都留记录。

> ⭐ **核心原则：LLM 只是中间层**
> 放行还是驳回，由机器模型给出，结果是确定的、每次都一样。LLM 负责把模型的结论翻译成运营看得懂的话，并提醒"这件商品可能被错杀了"。
> LLM 不做决定，只帮运营理解模型的判断。
>
> **统一叫法（2026-12-21）**：**爆品模型**给建议（官方 `baseline_scores.csv`），**选品助手**解释（我们的 LLM），**运营**做决定。界面和 prompt 都用这三个名字；代码里的 `machine_verdict` 等沿用官方字段名

## 1. 架构

```mermaid
flowchart LR
  U[运营<br/>简单网页 / CLI] --> API[后端 API]
  API --> D[(只读数据<br/>商品 / 官方分数 / 理由字典)]
  API --> AG[Agent 层<br/>Claude + 工具调用]
  AG -->|工具| T1[查商品字段]
  AG -->|工具| T2[查店铺 / 类目趋势]
  AG -->|工具| T3[站外宏观检索]
  API --> DB[(SQLite<br/>决策记录 / 推翻记录 / 证据日志)]
```

**模型分数不自己训练**：直接用官方 `baseline_scores.csv`（分数 + top3 原因）。
演示用 `human_review_sample.csv` 的 200 件商品（全部在训练集里，都有官方分数），其中 40 件是"机器驳回、人工放行"的分歧案例 —— 这就是推翻流程的核心演示素材。

## 2. 核心功能（对应官方四件事）

| # | 功能 | 后端要做的 |
|---|---|---|
| 1 | 分诊与解释 | `GET /items/{id}/triage` → 建议 + 理由，每条理由落到具体字段或证据 id |
| 2 | 对话与追问 | `POST /items/{id}/chat` → Agent 带工具回答，例如"按【重复铺货】再看一遍" |
| 3 | 例外闭环 | `POST /items/{id}/override` → 运营推翻，必填理由码（R01–R12）+ 文字；存库、可查询 |
| 4 | 域外检索 | Agent 工具调用站外搜索；每次写一条证据日志（query / 来源 / 抓取时间 / 引用片段 / 支撑哪个结论） |

## 3. 24 小时时间表

> 原则：**先跑通一条完整链路，再加功能**。

| 时间 | 做什么 | 完成标准 |
|---|---|---|
| H0–H1 | 定技术栈、建项目骨架、加载 CSV | 服务能启动，能按 id 查到商品 |
| H1–H3 | 数据层 + SQLite 表设计（decisions / overrides / evidence_log） | 表建好，有一个查询接口 |
| H3–H6 | **分诊接口 v1**：官方分数 + top3 原因 → Claude 生成理由 | ✅ 检查点：输入 id 能得到一段有字段依据的解释 |
| H6–H9 | 对话接口：Agent + 工具（查字段 / 查店铺 / 查类目趋势） | 能接住 3 种典型追问 |
| H9–H11 | 推翻接口 + 审计查询 | 推翻能存、能按商品 / 理由码查 |
| H11–H17 | 😴 睡觉 | —— |
| H17–H19 | 站外检索工具 + 证据日志 | 每次检索自动写一条日志 |
| H19–H20 | 最简前端（一个 HTML 页面或 CLI） | 评委 5 分钟能走完一次判断 |
| H20–H22 | 跑 ≥20 次真实交互（含 ≥5 次推翻），导出证据日志 | 官方交付物 ③ 完成 |
| H22–H24 | 文档：一页产品说明、AI 与合规声明、过程记录（含 1 个被证伪的假设）、README | 完成 |

**时间不够时的砍法**：前端 → 站外检索 → 对话。**分诊 + 推翻 + 审计 是底线。**

## 4. 红线（官方硬约束）

- 站外只查"风格 / 场景 / 类目"的**宏观热度**，不查具体商品的销量或评价
- 每条站外信息必须进证据日志，没记录的等于不存在
- 遵守 robots.txt，不抓登录墙，不采集个人信息
- 数据只限本次比赛使用：**GitHub 只推代码，不推数据**
- 不要把 API key 写进代码或提交

## 5. 简历写法（做完再填数字）

**SHEIN AI Challenge · AI 选品审核助手（个人项目）**
- 设计并实现基于 LLM Agent 的选品审核后端，为跨境电商新品上架提供可解释的放行/驳回建议，理由逐条追溯到商品字段与外部证据
- 设计人工推翻（override）流程与审计表，运营推翻需填写标准理由码，形成可查询、可复盘的例外记录
- 实现 Agent 工具调用（商品 / 店铺 / 类目趋势查询 + 站外检索），每次检索自动写入证据链日志；完成 [X] 次真实交互、覆盖 [X] 条人机分歧案例
- 技术栈：Python · FastAPI · SQLite · DeepSeek API（JSON output + tool calls）

## 6. 决策记录

| # | 决定 | 选择 | 理由 |
|---|---|---|---|
| 1 | 做哪个方向 | **O1 附加题 Copilot（后端 + Agent）**，不做模型训练 | 背景是后端；资料包已齐，马上能开工 |
| 2 | 模型分数从哪来 | **直接用官方 `baseline_scores.csv`** | 不训练模型；演示用的 200 件商品都有官方分数 |
| 3 | 更怕哪种错 | **更怕错杀爆品** | 错杀爆品代价 12 vs 放过平庸品 3–4；解释和推翻流程要重点照顾"机器驳回但可能是爆品"的商品 |
| 4 | 技术栈 | **Python + FastAPI + SQLite + DeepSeek**（`LLMClient` 接口；2026-12-21 从 Gemini 换过来） | 读 CSV 最方便；Gemini 免费额度小又常 503；换模型时 routers / tools / prompts 都没改 |
| 5 | LLM 的角色 | **只做中间层**：解释模型结论 + 提醒可能错杀，不改变放行/驳回 | 模型结果确定、可审计；LLM 每次输出可能不同且会编造，不能让它做决定 |

## 7. 进度 / Progress（last updated 2026-12-22）

**Done**
- Lesson 1: `GET /items/{id}` + `GET /items/{id}/baseline`（FastAPI app/ structure, schemas hide `tier`）
- Lesson 2: overrides — `POST /items/{id}/overrides`, `GET /overrides`（SQLModel + SQLite, business rules 400/422）
- Lesson 3: `GET /items/{id}/triage` — Gemini explains the model verdict; code drops made-up evidence fields
- Lesson 4: `app/signals.py` — code computes risk signals from shop history + category demand; `needs_human_review` is decided by code, not the LLM
- Lesson 5: `POST /items/{id}/chat` — agent loop with 6 read-only tools（`app/tools.py`）; tools enforce the time rule and never expose `tier`
- Lesson 6: `search_web` tool（Gemini + Google Search）; every search saved to `EvidenceLog`; `GET /evidence?item_id=` for audit
- Automated tests removed 2026-12-21 (user's decision: the event doesn't ask for them)
- Simple UI: `app/static/index.html`, served at `/`

**Open task (yours)**
- Add field descriptions to the prompt in `app/prompts.py`. The LLM still misreads shop fields as product fields（`score_band`, `onsale_band`）

**Real chat test passed**（H-003183: Gemini called `get_shop_history`, then answered, ~7 s）. Free tier = 20 Gemini requests/day per model

**Real search test（2026-12-17）**: plain Gemini calls work, but **Google Search grounding returns 429 on the free tier** (not a daily-reset issue). The search tool has only run with a fake LLM.
- Side effect found: when search fails, the whole `/chat` request returns 500 (the error isn't caught inside the tool) — fixed 2026-12-22

**Switched to DeepSeek（2026-12-21）**: `deepseek-flash`, thinking off, `DEEPSEEK_API_KEY` in `.env`. User has ~$1.3 credit: keep calls cheap
- Real calls passed: triage 2.1 s, chat 1.5 s, **web search chat 2.8 s**（evidence row + 5 source links saved）
- Peak-price cost: triage ≈ $0.0008, chat ≈ $0.0007, search chat ≈ $0.003
- Prompt fixed: `+`/`-` meaning of model reasons, and `demand_index` 100 = the category's OWN average. Before: "low score because of CN"（wrong, CN is +0.440）; after: "all listed factors are positive, the data doesn't show what lowered the score"

**Evidence chain（2026-12-21）**: every statement from the LLM cites refs, and code checks them
- `app/facts.py`: every citable value has a ref（`shop_history.B04`）; the LLM cites the ref, code fills in value + source
- `app/claims.py`: checks that the ref was looked up, that web quotes are on the page, and that numbers are in the evidence（2.97亿 = 297 million）
- The agent must answer through the `submit_answer` tool; web pages are saved one by one with text, publish date and the claims they support
- Stricter since 2026-12-21（see `LIMITATIONS.md` #1）: status is now checked / inference / problem / no_evidence
- Known limit: code can't check reasoning. Real example: "136.8, 47.8, 57.1 are all below 100" passed. Fixed that case by putting 高于/低于自身平均 into the evidence
- Answers are structured: one point per claim, grouped by section, numbered in the UI, evidence folded under each point
- The review reason and the "all factors are positive" note are written by code: the LLM once said a 10–15% shop met the ≥30% rule
- Field meanings are now in `ITEM_LABELS`, so the open practice task above is covered

**Interaction log（2026-12-21）**: every Explain and Chat is saved to `InteractionLog`（question, full answer, the facts the LLM saw, model, seconds）; `GET /interactions?item_id=`; reopen them in the UI's Audit trail. `/triage` is now POST because it costs money and saves a row

**External sources（2026-12-21）**
- Each search needs a topic（热度趋势 / 法规要求 / 零售观察 / 物流与其他）; each page is saved with authority 0–4, publish date and `why_allowed`
- Code blocks a search that contains the item, shop, supplier or category ID. It can't block a query that describes the item in words, so the log is still needed
- Low-relevance pages are dropped, max 3 per search; no attributes → no search
- UI button "让选品助手联网搜索": optional web search, see #7 below
- Known limits: both halves of that comparison come from ONE answer, written after the LLM saw the web, so "without" isn't independent. No listing dates in the data（only B01–B07）, so code can't prove a page is older than the listing
- Number check now handles rounding（4.98亿 = 498.10 million）and European decimals（0,2）

**Review status（2026-12-22, `LIMITATIONS.md` #2）**: `needs_human_review` (true/false) became `review_status`: 建议人工复核 / 数据不足，请人工看 / 未触发规则
- `past_hit_rates()` in `app/signals.py` counts earlier batches only. The 17.8% / 28.5% below are for choosing the rule, never shown

**Failure handling（2026-12-22, `LIMITATIONS.md` #4）**: `_stream()`, `within()`, `try_twice()`, `run_tool()` and `LLMError` in `app/llm.py`; `failure_warnings()` and `with_steps()` in `app/routers/chat.py`
- Limits: `LLM_SILENCE_SECONDS = 30`, `SEARCH_SECONDS = 180`（total per question）
- The 30 s limit is our own timer: per DeepSeek's docs it sends keep-alive lines while busy, so a normal read timeout wouldn't fire
- `POST /items/{id}/chat` now returns one JSON object per line: `step`…, then one `answer` or one `error`

**Listing checks（2026-12-22, `LIMITATIONS.md` #5）**: `app/listing.py` finds R07 / R10 hints in `attr_vals` by code

**Push-back answers（2026-12-22, `LIMITATIONS.md` #6）**: new Chat tool `get_evidence_strength`; the numbers come from `evidence_groups()` + `past_hit_rates()` in `app/signals.py`

**Optional web search（2026-12-22, `LIMITATIONS.md` #7）**: `POST /items/{id}/chat` never searches; `POST /items/{id}/chat/{chat_id}/web` adds a web round to a saved answer（`kind = "web"`, `based_on`）
- Prompts: `CHAT_SYSTEM`（own data）and `WEB_SYSTEM`（web round）in `app/prompts.py`

**Memory and compare（2026-12-22, `LIMITATIONS.md` #8）**: `previous_id` links the questions in one conversation; `get_other_item` reads a second item. Never use `human_review_sample.csv` in answers: it leaks `tier`

**Team memory（2026-12-24）**: goal is a team sharing one AI. `app/memory.py` + `app/routers/notes.py`, table `teamnote`
- 运营 saves a note for an attribute word, category, shop or every item. Code finds related notes（no LLM）, smallest scope first, max 5 per question
- Notes reach Chat as facts `memory.N`: an opinion, never ✓, never an order. Retired, not deleted
- Known limits: no login, so anyone can type any name; code can't catch sales results written in a note; Explain doesn't use notes; a follow-up can still see a retired note in an earlier answer
- Never fill it from `human_review_sample.csv`: it leaks `tier`

**Real tokens（measured 2026-12-24, `deepseek-flash`, 6 questions）**
- Normal question: 3,900–4,600 input tokens over 2 calls, $0.0004–0.0009. Web round: 20,000–24,000 over 3 calls, $0.004–0.008, and more than half of the off-peak cost is the searches
- Biggest single call: 13,192 tokens, about 1.3% of the 1M window. The window isn't the problem, so no trimming or summaries for now
- The API is stateless and doesn't compress: the client（the harness）has to do it
- First call on a new item: only 256 of 1,881 tokens are cached, because the item ID is in the first line of the prompt

**Next**: study DeepSeek Harness together with the user, then decide what to use here（context, memory, tools）→ simple users and cost limits（#11）→ #12, #13, #14 in `LIMITATIONS.md` → #10 / #15 → docs + resume. No AI-made tests or AI judges: only real people count
- Note: one chat question = 2–3 Gemini requests（one per agent step）, so the agent uses quota faster than triage
- Note: a quota error currently returns HTTP 500 to the client — fixed 2026-12-22 for DeepSeek

**Latency（measured 2026-12-13, `gemini-3.5-flash`, 5 items）**
- Data load at startup 0.14 s; signals + prompt < 4 ms; **Gemini ≈ 8.75 s avg (7–12 s)**. Prompt ≈ 760 tokens, one item only
- Speed-up not applied yet. Ideas: lower `thinking_level`（MINIMAL / LOW）, try `gemini-3.5-flash-lite`, cache triage results per item

**Lesson 4 findings（measured on the 19,163 items the model rejected）**
| signal | hit rate | used? |
|---|---|---|
| all rejected items | 17.8% | baseline |
| shop `cum_sku ≥ 3` and hit rate ≥ 30% | 28.5% | ✅ triggers review |
| category `demand_index ≥ 120` | 21.6% | shown as context only（weak） |
| category demand rising ≥ 1.2x | 17.5% | ❌ **falsified hypothesis**: rising demand does not predict missed hits |
- The shop rule catches only 6 of the 40 human-override cases. It's one signal, not the whole answer
- H-003183（a real hit）is **not** flagged: its shop's hit rate is 10–15%

**Key facts**
- Official baseline verdict = `score ≥ 0.5 → 放行`; it rejects 96% of items and **85% of real hits (3,409 / 4,000)**
- Scores exist only for the 20,000 train items, so the demo uses those
