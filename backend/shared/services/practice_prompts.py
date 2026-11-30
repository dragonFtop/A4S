"""出题提示词（spec §4.5 / T22）。

四套模板对应四种题型，但**一次调用只出一批题**：把题型分配写进同一条提示词，
由模型在 JSON 数组里逐题回报 `type`，比按题型分别调用少一半请求，也更容易
让各题型的难度保持一致。

一条底线：题目只能来自给定片段。片段以 `[n]` 编号，模型必须在
`source_indexes` 里回报编号；服务层据此做结构校验与关键词覆盖校验——
宁可少一道，也不要一道没出处的题混进题库。

输出契约（严格 JSON 数组，每个元素）::

    {
      "type": "single|multiple|judge|short",
      "stem": "题干",
      "options": ["选项1", "选项2", "选项3", "选项4"],
      "answer": "A",
      "explanation": "引用片段事实的解析",
      "source_indexes": [1, 2]
    }

judge / short 的 `options` 必须是空数组；其他字段一律为字符串/数组。
"""

from __future__ import annotations

import json

# 题型顺序也是「缺省轮转」的顺序。
TYPE_ORDER: tuple[str, ...] = ("single", "multiple", "judge", "short")

TYPE_LABELS = {
    "single": "单选",
    "multiple": "多选",
    "judge": "判断",
    "short": "简答",
}

# 模型常见别名 → 规范题型；parse 阶段做容错，结构校验仍只认规范值。
_TYPE_ALIASES = {
    "single": "single",
    "single_choice": "single",
    "single-choice": "single",
    "单选": "single",
    "multiple": "multiple",
    "multi": "multiple",
    "multiple_choice": "multiple",
    "multiple-choice": "multiple",
    "multi_choice": "multiple",
    "多选": "multiple",
    "judge": "judge",
    "true_false": "judge",
    "true-false": "judge",
    "truefalse": "judge",
    "tf": "judge",
    "判断": "judge",
    "short": "short",
    "short_answer": "short",
    "short-answer": "short",
    "essay": "short",
    "简答": "short",
}

TYPE_RULES: dict[str, str] = {
    "single": (
        "T1 单选 single：4 个选项，只有一个正确答案；干扰项要像「真的会有人这么想」的"
        "常见误解，不要明显荒谬。`options` 只写选项内容（不带“A.”前缀），"
        "`answer` 只写一个字母 A/B/C/D。"
    ),
    "multiple": (
        "T3 多选 multiple：4 个选项，2~3 个正确；每个正确项都要能在片段里找到依据。"
        "`answer` 写字母集合，按字母升序，如 \"AC\"。"
    ),
    "judge": (
        "T2 判断 judge：题干是一句可以被判定对错的陈述，不要写成疑问句；"
        "`options` 留空数组，`answer` 只能是“对”或“错”。"
    ),
    "short": (
        "T4 简答 short：不出选项（`options` 留空数组）；题干聚焦一个概念或机制，"
        "能让人用 2~4 个要点答完；`answer` 是参考答案，写 2~4 个要点（可用分号分隔）。"
    ),
}

_SYSTEM_RULES = """你是一位严谨的命题老师，只能依据给定资料片段出题。

硬性规则：
1. 只能依据【资料片段】出题。不得使用片段之外的常识，不得推测，不得编造数据、结论或事实。
2. 每道题必须真正可判定：读完片段的人能唯一确定答案。
3. `explanation` 必须引用片段中的事实（可复述关键句），不能只写“答案是对的”。
4. 题干不得出现“根据资料”“根据材料”“如上所述”等套话，也不得在题干里透露答案。
5. `source_indexes` 只能填片段编号 [n] 中的整数 n，且必须真实支撑该题；至少 1 个，禁止编造编号。
6. 题目之间不要重复，不要只改一个词就当成新题。
7. 材料不足以支撑要求数量时，宁可少出几道——材料不够时编题是最严重的问题。
8. 只输出一个 JSON 数组，不要 Markdown 代码块，不要任何解释性文字。

输出契约：严格 JSON 数组，每个元素包含且只包含以下字段：
{"type": "single|multiple|judge|short", "stem": "题干", "options": ["..."],
 "answer": "答案", "explanation": "解析", "source_indexes": [1]}
judge / short 的 options 必须是空数组；answer 与 explanation 都不能为空。"""


def canonical_type(value) -> str:
    """把题型别名归一成 single|multiple|judge|short；未知值原样返回。"""
    text = str(value or "").strip().lower()
    return _TYPE_ALIASES.get(text, text)


def normalize_types(types: list[str] | None) -> list[str]:
    """清洗题型列表：去重、只保留规范值；空输入返回四类轮转顺序。"""
    if not types:
        return list(TYPE_ORDER)
    result: list[str] = []
    for raw in types:
        value = canonical_type(raw)
        if value in TYPE_ORDER and value not in result:
            result.append(value)
    return result or list(TYPE_ORDER)


def allocate_counts(count: int, types: list[str]) -> list[tuple[str, int]]:
    """把总题量尽量平均分配到各题型，余数从前往后各加一道。"""
    normalized = normalize_types(types)
    total = max(1, int(count))
    base, remainder = divmod(total, len(normalized))
    return [
        (qtype, base + (1 if index < remainder else 0))
        for index, qtype in enumerate(normalized)
    ]


def build_generation_messages(
    chunks: list[dict],
    *,
    types: list[str],
    count: int,
    weak_hint: str = "",
) -> list[dict]:
    """构建一次出题的 messages。

    `chunks` 每项 `{index, document_name, page, content}`，`index` 从 1 开始，
    直接作为 `[n]` 编号写进提示词；服务层负责把模型回报的编号映射回 chunk id。
    """
    selected = normalize_types(types)
    total = max(1, int(count))
    allocation = allocate_counts(total, selected)
    allocation_text = "、".join(
        f"{TYPE_LABELS[qtype]} {amount} 道" for qtype, amount in allocation if amount > 0
    )

    system = (
        f"{_SYSTEM_RULES}\n\n"
        f"本次题型约束：\n" + "\n".join(f"- {TYPE_RULES[qtype]}" for qtype in selected)
    )

    blocks: list[str] = []
    for chunk in chunks:
        index = int(chunk.get("index") or 0)
        name = (chunk.get("document_name") or "未命名资料").strip()
        page = chunk.get("page")
        page_text = f" 第 {page} 页" if page else ""
        content = (chunk.get("content") or "").strip()
        blocks.append(f"[{index}] 《{name}》{page_text}\n{content}")

    hint = (weak_hint or "").strip()
    hint_text = f"\n薄弱提示：{hint}\n" if hint else ""
    user = (
        f"请依据下面的资料片段出题。\n"
        f"数量：{total} 道\n"
        f"题型分配：{allocation_text}\n"
        f"{hint_text}\n"
        f"【资料片段】\n" + "\n\n".join(blocks)
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def parse_generation_output(raw: str) -> list[dict]:
    """容错解析模型输出。

    容忍 ```json 围栏与前后废话：截取第一个 `[` 到最后一个 `]` 再解析。
    顶层不是数组、JSON 非法或没有任何对象元素时抛 `ValueError`；
    单个元素的问题留给服务层做结构校验，这里只做字段归一。
    """
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("模型输出为空，无法解析")

    start = raw.find("[")
    end = raw.rfind("]")
    if start < 0 or end <= start:
        raise ValueError("模型输出中没有 JSON 数组")

    payload = raw[start : end + 1]
    try:
        data = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise ValueError(f"模型输出不是合法 JSON：{exc.msg}") from exc

    if not isinstance(data, list):
        raise ValueError("模型输出顶层不是数组")

    items: list[dict] = []
    for entry in data:
        if isinstance(entry, dict):
            items.append(_normalize_item(entry))
    if not items:
        raise ValueError("模型输出的数组里没有题目对象")
    return items


def _normalize_item(entry: dict) -> dict:
    """把单个题目对象压成统一形状；不做合法性判断。"""
    raw_options = entry.get("options")
    options: list[str] = []
    if isinstance(raw_options, list):
        options = [str(option).strip() for option in raw_options if str(option).strip()]
    elif isinstance(raw_options, str) and raw_options.strip():
        options = [raw_options.strip()]

    raw_indexes = entry.get("source_indexes")
    if raw_indexes is None:
        raw_indexes = entry.get("source_chunk_ids")  # 兼容旧字段名
    indexes: list[int] = []
    if isinstance(raw_indexes, list):
        for item in raw_indexes:
            try:
                value = int(item)
            except (TypeError, ValueError):
                continue
            if value not in indexes:
                indexes.append(value)

    return {
        "type": canonical_type(entry.get("type")),
        "stem": str(entry.get("stem") or "").strip(),
        "options": options,
        "answer": _normalize_answer_text(entry.get("answer")),
        "explanation": str(entry.get("explanation") or "").strip(),
        "source_indexes": indexes,
    }


def _normalize_answer_text(value) -> str:
    """答案可能是字符串、字母数组或布尔值，统一成字符串。"""
    if isinstance(value, bool):
        return "对" if value else "错"
    if isinstance(value, (list, tuple)):
        return "".join(str(item).strip() for item in value)
    if value is None:
        return ""
    return str(value).strip()
