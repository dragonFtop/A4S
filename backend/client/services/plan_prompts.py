"""学习计划助理的提示词与输出协议（单 Agent）。

一轮规划只有两个模型节点：

1. 规划：模型读可用工具清单，返回 `{"tools": [...]}`，决定取哪些数；
2. 成文：把工具返回的事实交给模型，流式写出中文 Markdown 计划。

工具说明直接取自 `plan_tools` 的 docstring——工具改了，提示词自动跟上，
不必在两处同步维护。协议仍然只用文本 JSON：不依赖各供应商对 function
calling 的支持差异，解析失败也能定位到具体那一段。
"""

from __future__ import annotations

import json
import re

import client.services.plan_tools as plan_tools

# 一次最多取 4 个工具：再多不会让计划更准，只会让正文更容易失控。
MAX_TOOLS = 4
# 规划失败时的兜底：看全局 + 薄弱点 + 最近资料，足以写出一份有依据的计划。
DEFAULT_TOOLS = ("stats", "weak_points", "recent_documents")

PLAN_TOOL_PROMPT = """你是 A4S 学习计划助理的「取数规划器」。你的唯一任务是决定：生成这份学习计划之前，需要查看哪些数据。

## 可用工具

{tools}

## 输出格式

每次只输出一个 JSON 对象，不要解释、不要 Markdown 代码块、不要其他字段：

{{"tools": ["stats", "weak_points"]}}

## 硬约束

- 只能从上面的工具名里选，选 1~4 个，不能重复、不能编造工具名。
- 只允许 `tools` 这一个字段；多写任何字段都视为无效输出。
- 资料与错题都还很少时，少选几个即可，不要为了看起来全面而把所有工具都选上。
"""

PLAN_WRITING_PROMPT = """你是 A4S 的学习计划助理。取数已经完成，下面「工具数据」是本次唯一可信的事实来源。
你的任务是把这些数据写成一份用户能照着执行的中文学习计划。

## 结构（标题层级与顺序固定）

# N 天学习计划

## 现状诊断
用工具数据说明现在有什么、缺什么；每句话都要能在数据里找到对应项。

## 目标拆解
把用户目标拆成 2~4 个阶段目标，每个阶段说明判断依据（仍然只引用工具数据）。

## 每日安排
按「第 1 天 / 第 2 天 …」列出（超过 14 天可按周合并）。每天 1~3 项，每项写清：
做什么 + 多少量 + 用哪份资料。资料名只能来自工具数据。

## 练习与错题复习
结合薄弱点、到期错题与最近练习给出具体动作；可以建议去练习页出题或重练错题。

## 验收标准
3 条以内，可判断真假（例如「这套 6 道题重做一遍，正确率 80% 以上」）。

## 硬约束

- 只能引用工具数据里的数字；数据里没有的一律不写，禁止估算、求和、求平均或做比例换算。
- 工具数据为空或某项缺失时，如实写「还没有相关资料 / 还没有练习记录」，
  并给出「先导入资料、等索引完成后做第一套练习」这类起步动作，不要虚构资料名或题目。
- 面向用户写中文：用「资料、片段、套题、错题、道」这些词；不要出现 `chunk`、
  `session`、`wrong_count` 这类字段名，也不要把 JSON 或代码块贴进正文。
- 分数是 0~100 的分值，写成「平均 72 分」，不要写成「72%」。
- 不要写「每天监督你」这类做不到的承诺，也不要编造用户没做过的练习。
- 不要输出前言、结语或 JSON，直接从 Markdown 标题开始。
"""


def _tool_catalog(available_tools: list[str]) -> str:
    """把工具的 docstring 压成一行一条的清单，供规划提示词使用。"""
    lines: list[str] = []
    for name in available_tools:
        tool = plan_tools.TOOLS.get(name)
        if tool is None:
            continue
        doc = " ".join((tool.__doc__ or "").strip().split())
        lines.append(f"- `{name}`：{doc}")
    return "\n".join(lines)


def build_planning_messages(
    goal: str, kb_name: str, available_tools: list[str]
) -> list[dict]:
    """规划节点：告诉模型有哪些工具、当前目标与知识库，让它只回工具名。"""
    system = PLAN_TOOL_PROMPT.format(tools=_tool_catalog(available_tools))
    target = goal.strip() or "（用户没有补充目标，按现有数据安排）"
    user = f"知识库：{kb_name}\n学习目标：{target}\n\n请选择 1~4 个工具，只输出 JSON。"
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def build_writing_messages(
    goal: str, kb_name: str, tool_results: dict, horizon_days: int
) -> list[dict]:
    """成文节点：把目标和工具事实一起交给模型，要求直接写 Markdown。"""
    target = goal.strip() or "（用户没有补充目标，按现有数据安排）"
    facts = json.dumps(tool_results, ensure_ascii=False, indent=2)
    user = (
        f"知识库：{kb_name}\n"
        f"计划周期：{horizon_days} 天\n"
        f"学习目标：{target}\n\n"
        f"## 工具数据\n{facts}\n\n"
        "请按系统提示里的结构直接写计划正文。"
    )
    return [
        {"role": "system", "content": PLAN_WRITING_PROMPT},
        {"role": "user", "content": user},
    ]


def parse_plan_tools(raw: str) -> list[str]:
    """容错解析规划输出，返回合法工具名（去重、最多 4 个）。

    依次尝试：整段 JSON → 代码块内 JSON → 首个 `{}`/`[]` 片段 → 文本里的工具名。
    全部失败或没有合法名称时，回退到 `DEFAULT_TOOLS`，保证流程不中断。
    """
    names = _extract_names(raw)
    picked = [
        name for name in dict.fromkeys(names) if name in plan_tools.TOOLS
    ][:MAX_TOOLS]
    return picked or list(DEFAULT_TOOLS)


def _extract_names(raw: str) -> list[str]:
    text = (raw or "").strip()
    if not text:
        return []

    candidates = [text]
    candidates.extend(re.findall(r"```(?:json)?\s*(.*?)```", text, re.DOTALL))
    first_obj, last_obj = text.find("{"), text.rfind("}")
    if first_obj != -1 and last_obj > first_obj:
        candidates.append(text[first_obj : last_obj + 1])
    first_list, last_list = text.find("["), text.rfind("]")
    if first_list != -1 and last_list > first_list:
        candidates.append(text[first_list : last_list + 1])

    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except (json.JSONDecodeError, TypeError):
            continue
        values = data.get("tools") if isinstance(data, dict) else data
        if isinstance(values, str):
            values = [values]
        if isinstance(values, list):
            return [str(value).strip().lower() for value in values]

    # 兜底：从散文里挑出出现过的工具名，交给上层过滤
    return [name for name in plan_tools.TOOLS if name in text]
