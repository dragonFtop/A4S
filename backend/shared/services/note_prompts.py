"""笔记起草的提示词与输出契约。

模板不是"随便选个风格"，而是给笔记一个固定骨架：概念卡永远是
定义 / 为什么重要 / 易错点 / 相关概念 四项。结构稳定，两份笔记才能对比。
模板可以为空——此时由模型依据所选片段自行组织小节。

输出契约（模型必须遵守，落库前会被校验）
----------------------------------------
1. 只输出 Markdown 正文，第一行是 `# 标题`；
2. 每个要点/条目结尾必须带来源角标 `[[chunk:<id>]]`，id 只能来自给定片段；
3. 片段里确实没有、但为了让笔记成立必须补的一句话，单独成段并以 `<!--ai-->` 结尾；
4. 不允许编造 `[[chunk:...]]` 里不存在的 id——落库前会被剔除，等于白写。
"""

from __future__ import annotations

from shared.domain.models.entities import NoteTemplate

AI_MARK = "<!--ai-->"

TEMPLATE_LABELS: dict[NoteTemplate, str] = {
    NoteTemplate.OUTLINE: "章节摘要",
    NoteTemplate.CONCEPT: "概念卡",
    NoteTemplate.CODE: "代码笔记",
    NoteTemplate.FORMULA: "公式清单",
}

TEMPLATE_HINTS: dict[NoteTemplate, str] = {
    NoteTemplate.OUTLINE: "按原文小节平铺，每节 3~5 条要点",
    NoteTemplate.CONCEPT: "每个概念含 定义 / 为什么重要 / 易错点 / 相关概念",
    NoteTemplate.CODE: "每个知识点含 原理 / 最小示例 / 常见坑 / 相关 API",
    NoteTemplate.FORMULA: "每条含 公式 / 符号含义 / 适用条件 / 推导要点",
}

_BODY: dict[NoteTemplate, str] = {
    NoteTemplate.OUTLINE: """\
## 结构要求
- 用 `##` 作为小节标题，小节顺序与片段原有顺序一致，不要重新编排章节名。
- 每个小节下用无序列表写 3~5 条要点，一条只说一个结论，不要写成长段落。
- 每个小节末尾可加一行 `> 原文：<一句话概括这一节在讲什么>`。""",
    NoteTemplate.CONCEPT: """\
## 结构要求
- 一个概念一个 `###` 小节，小节标题就是概念名。
- 每个概念固定四项，用无序列表，前缀分别是「定义：」「为什么重要：」「易错点：」「相关概念：」。
- 「相关概念」里如果提到片段中的其他概念，请互相呼应，不要凭空发明。""",
    NoteTemplate.CODE: """\
## 结构要求
- 一个知识点一个 `###` 小节。
- 每个知识点固定四项：「原理：」「最小示例：」「常见坑：」「相关 API：」。
- 「最小示例」必须是可直接运行的最小代码块（```python 或对应语言），
  代码里不要出现伪代码或 `...` 省略，示例尽量 15 行以内。
- 如果片段没有给出代码，只能根据片段里的 API 说明补一个最小用法，并标 `<!--ai-->`。""",
    NoteTemplate.FORMULA: """\
## 结构要求
- 一个公式一个 `###` 小节，小节标题用公式的常用名。
- 每个公式固定四项：
  1. 公式本体：块级公式 `$$ ... $$`，变量用 LaTeX 语法；
  2. 符号含义：Markdown 表格，两列「符号 / 含义」；
  3. 适用条件：无序列表；
  4. 推导要点：有序列表，最多 4 步。""",
}

# 未选模板时的通用骨架：不预设章节，但仍要求小节化与小节内要点化。
DEFAULT_BODY = """\
## 结构要求
- 用 `##` 组织小节，按片段内容自然分节，不要空设章节。
- 每节用无序列表写 3~5 条要点，一条只说一个结论，不要写成长段落。
- 关键数字、条件、结论必须保留，合并重复内容。"""

SYSTEM_PROMPT = """\
你是严谨的学习笔记整理助手。你的读者是要考试、要动手写代码的学生。

硬性规则：
1. 只使用我提供的片段内容。片段没写的，不要用你自己的知识补；
   如果为了让笔记成立必须补一句话，就单独成段，并在该段末尾加上 {ai}。
2. 每条要点结尾必须带来源角标，格式为 [[chunk:片段id]]，id 只能取自我给出的
   「可用片段」列表。不要自己编 id。一条要点最多带两个角标。
3. 全部用简体中文，术语保留英文原样（如 B+ 树、attention）。
4. 直接输出 Markdown 正文，不要写"以下是笔记"这类开场白，也不要代码块包裹全文。
5. 第一行是 `# 标题`，标题要具体（例如「第 3 章 存储系统 · 章节摘要」），
   不要用"笔记""总结"这种空标题。"""

USER_TEMPLATE = """\
请依据所选片段起草一份学习笔记。

模板：{label}
骨架要求：
{body}

## 可用片段
{materials}

## 输出
按上面的骨架，把片段整理成一份可直接读的笔记。合并重复内容，保留关键结论与数字。
"""


def build_messages(
    template: NoteTemplate | None,
    materials: str,
    *,
    instruction: str = "",
) -> list[dict]:
    """组装一次起草请求。materials 已按「[chunk:id] 出处」格式拼好。

    template 可为空：此时走通用骨架，让模型依据片段自行分节。
    """
    system = SYSTEM_PROMPT.format(ai=AI_MARK)
    user = USER_TEMPLATE.format(
        label=TEMPLATE_LABELS[template] if template else "无固定模板",
        body=_BODY[template] if template else DEFAULT_BODY,
        materials=materials,
    )
    if instruction:
        user += f"\n## 额外要求\n{instruction.strip()}\n"
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


# ---------- 粘贴 / 上传资料的整理起草 ----------
# 场景没有可引用的片段，素材就是用户给的原文，因此不带 [[chunk:id]] 契约，
# 但保留「不得编造资料外内容」这条底线。

SOURCE_SYSTEM_PROMPT = """\
你是严谨的学习笔记整理助手。你的读者是要考试、要动手写代码的学生。

硬性规则：
1. 只使用我提供的资料。资料没写的，不要用你自己的知识补，不得编造资料外内容。
2. 全部用简体中文，术语保留英文原样（如 B+ 树、attention）。
3. 直接输出 Markdown 正文，不要写"以下是笔记"这类开场白，也不要用代码围栏包裹整篇。
4. 第一行是 `# 标题`，标题要具体；如果我给了标题就沿用。
5. 内容按资料自然取舍：有对比就列对比，有公式就用块级公式，有易错点就单列易错点；
   末尾必须有 `## 小结` 小节。"""

SOURCE_USER_TEMPLATE = """\
请把下面的资料整理成一份结构化的中文 Markdown 学习笔记。

标题：{title}

## 资料
{text}

## 输出要求
- 先给出标题与要点列表，再按资料内容组织小节（对比 / 公式 / 易错点等，没有就省略）。
- 合并重复内容，保留关键结论、数字与适用条件。
- 末尾用 `## 小结` 收尾，3~5 条结论。"""


def build_source_draft_messages(
    title: str, text: str, instruction: str = ""
) -> list[dict]:
    """把粘贴文本 / 上传资料整理成结构化笔记的提示词。

    与片段起草不同：这里没有来源角标，也不允许编造资料之外的内容。
    """
    user = SOURCE_USER_TEMPLATE.format(
        title=(title or "").strip() or "请根据资料拟定一个具体标题",
        text=(text or "").strip(),
    )
    if instruction:
        user += f"\n## 额外要求\n{instruction.strip()}\n"
    return [
        {"role": "system", "content": SOURCE_SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ]
