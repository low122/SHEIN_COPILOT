# 选品助手 Copilot: what we have built so far

Last updated: 2026-12-24. Details are in [PLAN.md](PLAN.md) and [LIMITATIONS.md](LIMITATIONS.md).

## In one sentence

An AI assistant backend that helps a team of product reviewers understand, question and override a black-box model's advice.

| Name | What it does |
|---|---|
| **爆品模型** | The organizers' model. Gives a score and suggests 放行 or 驳回 |
| **选品助手** | The LLM. Explains and answers questions, never decides |
| **运营** | The human reviewer. Makes the final decision and can override |

**Stack:** Python, FastAPI, SQLModel, SQLite, DeepSeek API, one plain HTML page

## How it works

```mermaid
flowchart LR
    A[运营 asks] --> B[选品助手]
    C[(Item, shop and category data)] --> B
    D[(Team memory)] --> B
    E[Web search, only if 运营 clicks] --> B
    B --> F[Code checks sources and numbers]
    F --> G[Answer, saved]
    G --> H[运营 decides]
```

## What works now

| Feature | In short |
|---|---|
| **Item lookup** | Shows the item and the 爆品模型 verdict. The true answer is always hidden |
| **Explain** | Says why 爆品模型 gave its verdict, in numbered points |
| **Listing checks** | Code points out things to verify, such as shipping info (R10) and test reports (R07) |
| **Review status** | Code says 建议人工复核, 数据不足，请人工看 or 未触发规则 |
| **Chat** | The LLM picks which tools to call, remembers the last 3 questions and can compare two items |
| **When 运营 disagrees** | Shows points for 放行, points for 驳回 and what's missing, instead of repeating the verdict |
| **Web search** | Optional. The answer from our own data is saved first, then the web answer is added below it |
| **Team memory** | A note saved by one person appears on similar items for everyone, with the writer's name |
| **Override** | 运营 can overrule 爆品模型 with a written note. Changing to 驳回 also needs a reason code |
| **Audit trail** | Explain answers, Chat answers, web searches and overrides are all saved. Old answers can be reopened |

## Engineering decisions worth remembering

- **The LLM never decides.** Rules and numbers come from code. The LLM only explains them.
- **No looking into the future.** Only data from before the item was listed is used.
- **No leaked answers.** The past human review file isn't used, because it gives away the true results.
- **Slow is not the same as broken.** We stop after 30 seconds of silence, but never cut off a reply that is still being written. Web search gets 3 minutes in total.
- **One failure doesn't lose the answer.** If web search fails, 选品助手 answers from our own data and shows a ⚠.
- **Team notes are opinions, not orders.** People save them, code picks the related ones (at most 5), and conflicting notes are both shown.

## What it costs

Real token counts from DeepSeek, measured on 6 questions on 2026-12-24.

| Question | Input tokens | Cost |
|---|---|---|
| Explain | about 1,700 | $0.0002–0.0005 |
| Normal question | 3,900–4,600 | $0.0004–0.0009 |
| Web search round | 20,000–24,000 | $0.004–0.008 |

The biggest single call used about 1.3% of DeepSeek's 1M window, so space isn't the problem. Cost is.