"""回顾报告的提示词与确定性模板（PRD_v2 §4.7）。

设计取舍：**数字交给程序，文字交给模型。**

指标（新增资料、作答、正确率、错题数……）由 `review_repo.collect_metrics`
从库里算好，作为事实喂给模型；模型只负责把这些数字组织成一份可读的
「本周学习回顾」。模型未配置、超时或输出为空时，`fallback_markdown` 用同一批
数字生成结构一致的中文报告——没配 Key 也永远拿得到报告，而不是一个错误。
"""

from __future__ import annotations

from datetime import datetime, timezone

# 指标 → 报告里的中文名与单位。顺序也是表格顺序。
METRIC_ROWS: tuple[tuple[str, str, str], ...] = (
    ("documents_added", "新增资料", "份"),
    ("chunks_added", "新增知识片段", "个"),
    ("questions_generated", "生成题目", "道"),
    ("practice_sessions", "完成练习", "套"),
    ("answers", "实际作答", "题"),
    ("accuracy", "正确率", "%"),
    ("wrong_new", "新增错题", "道"),
    ("wrong_due", "待复习错题", "道"),
)

SYSTEM_PROMPT = """你是一位学习教练，负责根据学生的真实学习数据写一份中文「本周学习回顾」。

硬性规则：
1. 只能依据给定的【学习数据】【薄弱知识点】【本期资料主题】判断。数据里没有的资料、知识点、题目，一个字都不能提。
2. 不许编造数字、比例、日期；引用数字时必须原样使用数据里已有的数字。
3. 输出 Markdown 正文，以「# 本周学习回顾」开头，依次包含：
   「## 数据摘要」（可保留关键数字）、「## 学习情况」、「## 薄弱点」、「## 下周建议」。
4. 「薄弱点」与「下周建议」必须具体、可执行，不许写「多复习」「要努力」这类空话。
5. 薄弱点与建议必须点名上面给出的具体知识点或资料主题，不能只谈数字。
6. 数据很少或本期没有学习行为时如实说明，并给出「从哪开始」的一步建议，不要虚构表现。
7. 只输出 Markdown 正文，不要代码块，不要任何额外说明。"""


def _fmt_day(value: datetime) -> str:
    """库里存的是朴素 UTC，报告面向本地读者，转成本地日期。"""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone().strftime("%Y-%m-%d")


def _metric_value(key: str, value) -> str:
    if key == "accuracy":
        return f"{float(value or 0):g}%"
    return f"{int(value or 0)}"


def data_lines(metrics: dict) -> list[str]:
    """把指标压成模型可读的紧凑文本（不让模型面对嵌套 JSON）。"""
    return [
        f"- {label}：{_metric_value(key, metrics.get(key, 0))}"
        for key, label, _unit in METRIC_ROWS
    ]


def _suggestions(metrics: dict) -> list[str]:
    """规则版建议：不依赖模型，措辞朴素但每条都能直接执行。"""
    suggestions: list[str] = []

    due = int(metrics.get("wrong_due") or 0)
    if due > 0:
        suggestions.append(f"有 {due} 道错题已到复习时间，先去错题本完成一轮重练，再回到资料核对概念。")

    answers = int(metrics.get("answers") or 0)
    accuracy = float(metrics.get("accuracy") or 0)
    if answers and accuracy < 60:
        suggestions.append(
            f"本期正确率 {accuracy:g}%，建议把答错的题重新做一遍，重点看解析里引用的原文片段。"
        )

    if int(metrics.get("questions_generated") or 0) == 0:
        suggestions.append("本期还没有生成练习题，可在练习页按当前知识库出 10 道题，检验资料是否真的读懂。")

    if int(metrics.get("documents_added") or 0) == 0:
        suggestions.append("本期没有新增资料，可以先导入一份要学的材料，再按资料出题和回顾。")

    if not suggestions:
        suggestions.append("本期学习节奏正常，继续保持：先读资料、再练习、最后用错题回顾收尾。")

    if len(suggestions) < 3:
        suggestions.append("每周固定做一次回顾，把到期错题集中处理掉，避免问题积压。")
    return suggestions[:4]


def fallback_markdown(
    metrics: dict,
    *,
    kb_name: str,
    window_days: int,
    period_start: datetime,
    period_end: datetime,
) -> str:
    """确定性模板：与模型版结构一致，数字完全来自 metrics。"""
    rows = ["| 指标 | 数值 |", "| --- | --- |"]
    for key, label, unit in METRIC_ROWS:
        value = _metric_value(key, metrics.get(key, 0))
        rows.append(f"| {label} | {value if key == 'accuracy' else value + ' ' + unit} |")

    suggestion_lines = [
        f"{index}. {text}"
        for index, text in enumerate(_suggestions(metrics), start=1)
    ]
    answers = int(metrics.get("answers") or 0)
    if answers:
        overview = (
            f"本期完成 **{int(metrics.get('practice_sessions') or 0)}** 套练习，"
            f"实际作答 **{answers}** 题，正确率 **{float(metrics.get('accuracy') or 0):g}%**。"
        )
    else:
        overview = "本期没有完成任何练习，暂时无法评估掌握程度。"

    documents = int(metrics.get("documents_added") or 0)
    chunks = int(metrics.get("chunks_added") or 0)
    wrong_new = int(metrics.get("wrong_new") or 0)
    wrong_due = int(metrics.get("wrong_due") or 0)

    weak_points = metrics.get("weak_points") or []
    focus_lines = (
        [f"- {item.get('stem') or '（无题干）'}" for item in weak_points]
        if weak_points
        else ["本期没有形成明确的薄弱知识点。"]
    )
    topics = [str(name) for name in (metrics.get("topics") or []) if str(name).strip()]
    topic_section = [f"本期资料主题：{'、'.join(topics)}", ""] if topics else []

    return "\n".join(
        [
            "# 本周学习回顾",
            "",
            f"> 知识库：{kb_name}　|　最近 {window_days} 天："
            f"{_fmt_day(period_start)} → {_fmt_day(period_end)}",
            "",
            "## 数据摘要",
            "",
            *rows,
            "",
            "## 学习情况",
            "",
            f"本期新增资料 **{documents}** 份、知识片段 **{chunks}** 个，"
            f"生成题目 **{int(metrics.get('questions_generated') or 0)}** 道。{overview}",
            "",
            "## 薄弱点",
            "",
            (
                f"本期新增错题 **{wrong_new}** 道，当前有 **{wrong_due}** 道错题到期未复习。"
                if wrong_new or wrong_due
                else "本期没有新增错题，也没有到期错题，暂无明确薄弱点。"
            ),
            "",
            "## 重点知识点",
            "",
            *focus_lines,
            "",
            *topic_section,
            "## 下周建议",
            "",
            *suggestion_lines,
            "",
            "---",
            "",
            "_本期分析由规则生成（模型未配置或调用失败），数字部分不受影响。_",
            "",
        ]
    )


def weak_point_lines(metrics: dict) -> list[str]:
    """把薄弱知识点压成逐条列表，模型与模板都能直接引用。"""
    weak_points = metrics.get("weak_points") or []
    if not weak_points:
        return ["本期没有记录"]
    return [
        f"- {item.get('kb_name') or '未知知识库'}：{item.get('stem') or '（无题干）'}"
        f"（错 {int(item.get('wrong_count') or 0)} 次）"
        for item in weak_points
    ]


def topic_line(metrics: dict) -> str:
    """本期资料主题用逗号连成一行，空则给出固定说明。"""
    topics = [str(name) for name in (metrics.get("topics") or []) if str(name).strip()]
    return "，".join(topics) if topics else "本期没有新增资料"


def build_user_prompt(
    metrics: dict,
    *,
    kb_name: str,
    window_days: int,
    period_start: datetime,
    period_end: datetime,
) -> str:
    lines = [
        f"知识库：{kb_name}",
        f"统计窗口：最近 {window_days} 天（{_fmt_day(period_start)} → {_fmt_day(period_end)}）",
        "",
        "【学习数据】",
        *data_lines(metrics),
        "",
        "【薄弱知识点】",
        *weak_point_lines(metrics),
        "",
        "【本期资料主题】",
        topic_line(metrics),
    ]
    if not any(int(metrics.get(key) or 0) for key, _label, _unit in METRIC_ROWS):
        lines.append("")
        lines.append("【注意】本期没有任何学习行为，请如实说明，并给出「从哪开始」的建议。")
    lines.append("")
    lines.append("请按系统要求输出「本周学习回顾」Markdown 正文。")
    return "\n".join(lines)


def build_messages(
    metrics: dict,
    *,
    kb_name: str,
    window_days: int,
    period_start: datetime,
    period_end: datetime,
) -> list[dict]:
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": build_user_prompt(
                metrics,
                kb_name=kb_name,
                window_days=window_days,
                period_start=period_start,
                period_end=period_end,
            ),
        },
    ]
