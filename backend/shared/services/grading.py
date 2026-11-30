"""判分口径（spec §4.6）。

v1 只有四种题型，判分方式各不相同：

- single：正规化后比较选项字母；用户直接输入选项文本也算对
- multiple：提取字母集合，**集合完全一致**才得分（少选、多选都不得分）
- judge：把 对/错、true/false、√/×、1/0 等写法归一成布尔值后比较
- short：系统不假装能判，返回 pending，由用户自评

「未作答」单独返回 `status="unanswered"`，**不计错、不进错题本**。
判分集中在一个纯函数文件里，口径才能被单独测试和审查。
"""

from __future__ import annotations

import re

from shared.domain.models.entities import QuestionType

_LETTER = re.compile(r"[A-Z]")
_WS = re.compile(r"\s+")

# 判断题的各种写法：模型可能写「正确」，用户点的是「对」，都算同一个答案
_TRUE_TOKENS = {"正确", "对", "是", "真", "true", "t", "yes", "y", "√", "✓", "1"}
_FALSE_TOKENS = {"错误", "错", "否", "假", "false", "f", "no", "n", "×", "✕", "x", "0"}

# 简答自评：correct 算对；partial 不算对，但也不计入错题；wrong 算错并进错题
SELF_GRADES = ("correct", "partial", "wrong")

STATUS_CORRECT = "correct"
STATUS_WRONG = "wrong"
STATUS_UNANSWERED = "unanswered"
STATUS_PENDING = "pending"


def _coerce_type(question_type: QuestionType | str) -> QuestionType:
    if isinstance(question_type, QuestionType):
        return question_type
    return QuestionType(str(question_type))


def _plain(value: str) -> str:
    """去掉首尾空白、压缩内部空白，并忽略大小写。"""
    return _WS.sub(" ", (value or "").strip()).casefold()


def _letters(value: str) -> str:
    """提取选项字母并排序去重：`"A、C"` / `"a c"` / `"CA"` 都归一成 `"AC"`。"""
    return "".join(sorted(set(_LETTER.findall((value or "").upper()))))


def _first_letter(value: str) -> str:
    """单选只取第一个字母：多写字母属于作答口径问题，按第一个判，避免整题弃判。"""
    found = _LETTER.findall((value or "").upper())
    return found[0] if found else ""


def _judge_value(value: str) -> bool | None:
    token = _WS.sub("", (value or "").strip()).casefold()
    if token in _TRUE_TOKENS:
        return True
    if token in _FALSE_TOKENS:
        return False
    return None


def grade_answer(
    question_type: QuestionType | str,
    answer: str,
    user_answer: str,
) -> dict:
    """判一道题。

    返回 `{"status": correct|wrong|unanswered|pending, "is_correct": bool|None}`。
    - 空作答 / 纯空白：unanswered，is_correct=None（未答不计错）
    - short：pending，is_correct=None（等待自评）
    """
    qtype = _coerce_type(question_type)
    raw_user = (user_answer or "").strip()

    if not raw_user:
        return {"status": STATUS_UNANSWERED, "is_correct": None}

    expected_text = (answer or "").strip()

    if qtype is QuestionType.SHORT:
        return {"status": STATUS_PENDING, "is_correct": None}

    if qtype is QuestionType.SINGLE:
        user_letter = _first_letter(raw_user)
        expected_letter = _first_letter(expected_text)
        # 字母一致，或用户直接输入了选项/答案文本，都算对
        correct = (
            bool(user_letter and expected_letter and user_letter == expected_letter)
            or _plain(raw_user) == _plain(expected_text)
        )
    elif qtype is QuestionType.MULTIPLE:
        user_set = set(_letters(raw_user))
        expected_set = set(_letters(expected_text))
        if expected_set:
            correct = user_set == expected_set
        else:
            # 答案没写成字母时退回文本比较，避免整题无法判
            correct = _plain(raw_user) == _plain(expected_text)
    elif qtype is QuestionType.JUDGE:
        user_value = _judge_value(raw_user)
        expected_value = _judge_value(expected_text)
        if user_value is None or expected_value is None:
            correct = _plain(raw_user) == _plain(expected_text)
        else:
            correct = user_value is expected_value
    else:  # pragma: no cover - QuestionType 已限定四种
        raise ValueError(f"不支持的题型：{question_type!r}")

    return {
        "status": STATUS_CORRECT if correct else STATUS_WRONG,
        "is_correct": correct,
    }


def apply_self_grade(self_grade: str) -> dict:
    """简答自评结果转成统一判分口径。

    - correct → correct / True，不计错题
    - partial → wrong / False，但 `count_as_wrong=False`（似是而非，不罚进错题本）
    - wrong   → wrong / False，`count_as_wrong=True`
    """
    grade = (self_grade or "").strip().casefold()
    if grade == "correct":
        return {
            "status": STATUS_CORRECT,
            "is_correct": True,
            "count_as_wrong": False,
        }
    if grade == "partial":
        return {
            "status": STATUS_WRONG,
            "is_correct": False,
            "count_as_wrong": False,
        }
    if grade == "wrong":
        return {
            "status": STATUS_WRONG,
            "is_correct": False,
            "count_as_wrong": True,
        }
    raise ValueError(f"不支持的自评结果：{self_grade!r}，仅支持 {SELF_GRADES}")
