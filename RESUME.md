# Resume Bullets (2026-12-27)

## English

**Team-Shared AI Copilot**
*Technologies used: Python, FastAPI, SQLModel, SQLite, DeepSeek API (tool calling, streaming)*

- **Optimized multi-turn context for KV-cache reuse** by replacing sliding-window history with append-only message threads, static prompts/tools, and batch history compaction without extra LLM calls
- **Reduced base system prompt size by 22–30%** by decoupling workflow SOPs into filesystem Markdown skills loaded on demand via a scoped `load_skill` tool
- **Isolated noisy web research from main conversation threads** by delegating retrieval to a stateless research subagent that validates citations at handoff and returns compact structured briefs
- **Prevented fabricated URLs and ungrounded citations** by hiding web links behind server-side `ref` IDs, verifying verbatim quotes and numbers against saved evidence, and backfilling real URLs in code

## 中文

**团队共享 AI Copilot**
*技术栈：Python · FastAPI · SQLModel · SQLite · DeepSeek API（tool calling、streaming）*

- **优化多轮对话上下文以提升 KV Cache 复用**，用纯追加多轮消息链、静态化提示词/工具及不额外调用 LLM 的按批历史折叠替代滑动窗口截断
- **将基础 System Prompt 体积缩减 22–30%**，把各场景分析规范拆分为文件系统 Markdown 技能并通过作用域受限的 `load_skill` 工具按需加载
- **将高噪音站外检索与主对话线程隔离**，委派无状态 Research Subagent 独立执行检索并在交接边界校验引用，仅向主对话返回精炼结构化简报
- **杜绝虚假链接与无依据引用**，通过向模型隐藏真实网址、仅暴露服务端 `ref` 编号并由代码逐字校验引用原文与数字后再回填真实 URL 实现

## Backup

- **Eliminated repeat 20k-token web searches** across a team-shared AI copilot by isolating user threads while sharing saved web evidence and team notes via read-only agent tools
- **消除团队共享 AI Copilot 单轮 20k+ tokens 的重复联网搜索**，通过隔离个人对话线程并以只读 Agent 工具共享商品级站外证据与团队记忆实现
