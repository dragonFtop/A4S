# 同类项目调研与对比

> 调研时间：2026-11-29 ｜ 数据来源：GitHub REST API（star 数为当时快照）
> 对比对象：A4S v0.2.1（本地优先的学习助手）

---

## 1. 调研方法

按"会不会和 A4S 抢同一个用户"分四层取样，而不是只看 star 高的：

| 层 | 取什么 | 为什么看 |
|---|---|---|
| L1 通用 RAG / Agent 平台 | Dify、RAGFlow、AnythingLLM、PrivateGPT、FastGPT、MaxKB、QAnything、Flowise | 用户可能"用它们 + 自己搭"来替代 A4S 的知识库部分 |
| L2 本地优先知识库 | AFFiNE、SiYuan、Logseq、Khoj、Quivr、Reor | 抢的是"我的资料放哪"这个入口 |
| L3 学习 / 记忆 | Anki、Mr. Ranedeer、Skill-Anything、OATutor、study-flashcards | 抢的是"练习与复习"这个场景 |
| L4 中文同题小项目 | 搜"AI 学习助手""错题本""quiz generation RAG"等 | 看有没有人已经在做同一件事 |

---

## 2. 样本与量级（2026-11-29）

| 项目 | Stars | 语言 | 许可 | 最近提交 | 定位 |
|---|---:|---|---|---|---|
| langgenius/dify | 162,087 | Python | 自定义 | 2026-11-29 | Agentic 工作流 + RAG 平台 |
| infiniflow/ragflow | 94,889 | Go/Python | Apache-2.0 | 2026-11-27 | 深度文档解析的 RAG 引擎 |
| toeverything/AFFiNE | 80,057 | TypeScript | 自定义 | 2026-11-29 | 文档 + 白板的知识库 |
| Mintplex-Labs/anything-llm | 68,746 | JS | MIT | 2026-11-24 | 本地优先的文档对话 + Agent |
| zylon-ai/private-gpt | 57,671 | Python | Apache-2.0 | 2026-11-26 | 私有化 RAG API 层 |
| FlowiseAI/Flowise | 55,601 | TypeScript | 自定义 | 2026-08-13 | 可视化 Agent 编排 |
| siyuan-note/siyuan | 47,451 | TypeScript | AGPL-3.0 | 2026-11-29 | 隐私优先的块级笔记 |
| logseq/logseq | 45,743 | Clojure | AGPL-3.0 | 2026-11-29 | 大纲笔记 + 双链 |
| QuivrHQ/quivr | 39,667 | Go | MIT | 2026-11-29 | 内容流检索与监控 |
| khoj-ai/khoj | 38,281 | Python | AGPL-3.0 | 2026-08-02 | 自托管的 AI 第二大脑 |
| ankitects/anki | 33,105 | Rust | AGPL-3.0 | 2026-11-29 | 间隔重复（SRS）标杆 |
| labring/FastGPT | 30,118 | TypeScript | 自定义 | 2026-11-28 | 知识库问答编排 |
| JushBJJ/Mr.-Ranedeer-AI-Tutor | 29,526 | — | — | 2025-09 | **一个提示词**，不是软件 |
| 1Panel-dev/MaxKB | 23,227 | Python | GPL-3.0 | 2026-11-27 | 企业级智能体平台 |
| netease-youdao/QAnything | 14,224 | Python | AGPL-3.0 | 2026-09-23 | 文档问答 |
| reorproject/reor | 8,523 | TypeScript | AGPL-3.0 | **2025-05** | 本地 AI 笔记（已 18 个月未更新） |
| SYuan03/Skill-Anything | 357 | Python | — | 2026-09 | 任意资料 → 学习包（含卡片/测验） |
| CAHLR/OATutor | 288 | JS | MIT | 2026-11-28 | 智能导师系统（BKT，非 LLM） |
| JingHao-Leon/study-flashcards | 80 | JS | — | 2026-09 | 本地题库 + 错题本 |
| A4S（本项目） | — | Python/TS | — | 2026-11 | 本地优先的学习闭环 |

---

## 3. 功能矩阵

✓ 原生支持 ｜ △ 需插件/自己搭 ｜ ✗ 没有

| 能力 | RAGFlow | Dify | AnythingLLM | Khoj | Anki | Skill-Anything | A4S |
|---|:--:|:--:|:--:|:--:|:--:|:--:|:--:|
| 多格式文档解析 | ✓ 强（DeepDoc） | ✓ | ✓ | ✓ | ✗ | ✓ | △ 基础 |
| 混合检索（向量+全文） | ✓ | ✓ | ✓ | ✓ | ✗ | ✗ | ✓ |
| Rerank 模型 | ✓ | ✓ | △ | ✓ | ✗ | ✗ | ✗ |
| 带来源角标的问答 | ✓ | ✓ | ✓ | ✓ | ✗ | ✗ | ✓ |
| 自动出题（多题型） | ✗ | △ | ✗ | ✗ | ✗ | ✓ | ✓ |
| 自动判分 | ✗ | ✗ | ✗ | ✗ | ✓ | △ | ✓ |
| 错题本（按题去重累计） | ✗ | ✗ | ✗ | ✗ | △ | △ | ✓ |
| 间隔重复调度 | ✗ | ✗ | ✗ | ✗ | ✓ | ✓ | ✗ |
| 周期回顾报告（数字聚合） | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ | ✓ |
| 学习计划 Agent | ✗ | △ 自搭 | △ 自搭 | △ 自搭 | ✗ | ✗ | ✓ |
| 电子笔记 + 引用溯源 | △ | ✗ | ✗ | ✓ | ✗ | ✗ | ✓ |
| 小组 / 团队空间 | ✓ | ✓ | ✓ | ✗ | ✗ | ✗ | ✓ |
| 只读共享（授权他人问答） | ✓ | ✓ | ✓ | ✗ | ✗ | ✗ | ✓ |
| 纯本地可离线 | △ | ✗ | ✓ | ✓ | ✓ | ✓ | ✓ |
| 客户端 / 服务端分离 | ✗ | ✗ | △ | △ | ✗ | ✗ | ✓ |
| 联邦查询（跨用户检索） | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ | 规划中 |
| 插件 / MCP 生态 | ✓ | ✓ | ✓ | △ | ✓ | ✗ | ✗ |
| 多模态（图/表/公式） | ✓ | ✓ | △ | △ | ✗ | ✗ | ✗ |

---

## 4. 三个关键发现

### 发现一：学习闭环是空白，不是红海

所有 1 万星以上的项目，**没有一个**把"出题 → 判分 → 错题 → 回顾 → 计划"串起来。RAGFlow、Dify、AnythingLLM 都停在"问答"，Anki 停在"记忆"，两边中间那段没人做。

A4S 的功能矩阵里，**错题本、周期回顾报告、学习计划 Agent 三格是独占的**（唯一列全 ✓ 的）。

### 发现二：学习类项目两极分化，中间层缺失

```
29.5k  Mr. Ranedeer      → 一个提示词，没有工程实现
 357   Skill-Anything    → 有卡片/测验，无工程化（无权限、无部署、无持久化设计）
 288   OATutor           → 有理论（BKT），无 LLM
  80   study-flashcards  → 有错题本，无 RAG
  10   Smart-Quiz-Tutor  → 有 SM-2，无一切
```

高星的是"提示词"，低星的是"玩具"。**中间那层"能长期用、能多人用、有数据模型"的开源实现是空的**——这正是 A4S 的位置。

### 发现三：本地优先这条路有人走，但走不长

Reor（8.5k）是理念最接近的：本地向量、本地模型、纯桌面。但它 **2025-05 之后没有提交**。Khoj 也停在 2026-08。

纯本地项目的共同困境：**没有协作场景，就没有留存；没有留存，就没人维护**。这反过来支持 A4S 现在的选择——本地为主，但保留"小组 + 共享 + 联邦"这条上行路径。

---

## 5. A4S 的位置

横轴是"通用问答 ↔ 学习闭环"，纵轴是"纯本地 ↔ 团队/云端"：

- 右上（学习 + 云端）：只有 OATutor（无 LLM、面向机构）
- 右下（学习 + 本地）：Anki、Skill-Anything、study-flashcards —— 都缺"资料 → 检索"这一段
- 左上（通用 + 云）：Dify、RAGFlow 的主战场
- **右下偏中**是 A4S：学习闭环 + 本地优先 + 可选上行，目前没有直接占位者

---

## 6. 领先与落后（诚实版）

### 明显领先

| 维度 | 说明 |
|---|---|
| 学习闭环完整度 | 资料→问答→出题→判分→错题→回顾→计划，全链路在一个应用内 |
| 可验证性 | 判分是纯函数、回顾数字由程序聚合、只有"计划"交给模型；同行普遍让模型包办 |
| 中文本土化 | 主题体系、学科预置包、中文题型与解析习惯 |
| 数据主权 | 个人库只在本地；服务器只存身份、授权与小组内容 |
| 共享模型 | 只读授权 + 主人显式开启 + 待审核投稿，比"邀请进空间"更细 |

### 明显落后

| 维度 | 差距 | 影响 |
|---|---|---|
| 文档解析 | RAGFlow 的 DeepDoc / MinerU 支持 OCR、表格、公式；我们只取文本层 | **最致命**：教材 PDF 的表格与公式会丢，直接影响出题质量 |
| 重排 | 他们用 cross-encoder rerank；我们只有 RRF 融合 | 长文档召回后排序不够准 |
| 规模 | SQLite 单文件 vs ES / pgvector | 单库过十万片段会吃力 |
| 生态 | MCP、连接器、API、多模态，我们基本为 0 | 无法接入外部工具链 |
| 工程成熟度 | 容器化、权限体系、可观测性 | 部署与运维成本高 |

---

## 7. 战略建议

### 不要做的

- **不要往通用 RAG 平台挤**。Dify（16 万星）和 RAGFlow（9.5 万）的护城河是解析 + 生态 + 社区，正面竞争没有胜算。
- **不要现在补 MCP / 插件体系**。那是平台型产品的必需品，不是学习工具的。

### 应该做的（按性价比排序）

1. **解析能力：接一个可选的重型解析后端**（MinerU / magic-pdf）。
   不必自己写，做成"设置里可选：轻量解析 / 深度解析"。这一步对出题质量的提升最直接——教材里的表格和公式现在等于丢了。
2. **加重排（bge-reranker-base）**。
   与现有 `bge-small-zh` 同源、512 维、CPU 可跑（约 100ms/20 条）。能把"召回 15 条挑 5 条"这一步做准。
3. **建一个出题质量评测集**（20~30 份真实教材片段 + 人工标注"好题/坏题"）。
   没有这个，出题质量只能靠感觉；有了它，"换了 prompt 是变好还是变坏"才是可回答的问题。这也是同行普遍没有的东西。
4. **把错题数据变成护城河**。
   错题 → 薄弱点 → 计划 这条链路产生的数据，通用 RAG 平台拿不到。可以做"错题驱动的自动重练"和"考前 N 天冲刺计划"。

### 一句话定位

> **别的工具让你"问资料"，A4S 让资料"考你"。**

---

## 8. 许可证提示（重要）

| 许可 | 项目 | 能否借鉴代码 |
|---|---|---|
| Apache-2.0 / MIT | RAGFlow、AnythingLLM、PrivateGPT、Quivr、OATutor | 可以，注意保留声明 |
| AGPL-3.0 | Khoj、SiYuan、Logseq、QAnything、Reor、Anki | **谨慎**：AGPL 有网络分发条款，闭源商用有风险 |
| GPL-3.0 | MaxKB | 同上 |
| 自定义 | Dify、FastGPT、AFFiNE、Flowise | 需逐条读附加条款 |

A4S 目前没有 LICENSE 文件。若要公开，建议 Apache-2.0（宽松 + 专利授权），并把"借鉴自 AGPL 项目的思路"与"复制代码"区分清楚。

---

## 9. 数据来源

- GitHub REST API：`/repos/{owner}/{repo}`、`/search/repositories`、`/repos/{owner}/{repo}/readme`
- 采样查询词：`AI 学习助手`、`错题本`、`study assistant RAG`、`spaced repetition LLM`、`quiz generation RAG`、`AI tutor`、`adaptive learning platform`、`exam question generation`、`personal knowledge base local first`
- star 数为 2026-11-29 快照，仅代表社区规模，不代表质量
