import type { PracticeQuestion, QuestionType } from '../../api/client'

export const LETTERS = 'ABCDEFGH'

/** 题型中文名。服务端 /practice/meta 也给了一份，这里只作渲染兜底。 */
export const TYPE_LABEL: Record<QuestionType, string> = {
  single: '单选',
  multiple: '多选',
  judge: '判断',
  short: '简答',
}

export function typeLabel(key: QuestionType): string {
  return TYPE_LABEL[key] ?? key
}

export type SelfGrade = 'correct' | 'partial' | 'wrong'

export const SELF_GRADE_LABEL: Record<SelfGrade, string> = {
  correct: '正确',
  partial: '部分正确',
  wrong: '错误',
}

export type AnswerStatus = 'correct' | 'wrong' | 'unanswered' | 'pending'

export const ANSWER_STATUS_LABEL: Record<AnswerStatus, string> = {
  correct: '答对',
  wrong: '答错',
  unanswered: '未作答',
  pending: '待自评',
}

export function errText(error: unknown): string {
  return error instanceof Error ? error.message : '操作失败，请稍后重试'
}

export function formatClock(value: string | null): string {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export function pad2(value: number): string {
  return String(value).padStart(2, '0')
}

/** 从作答里提取选项字母集合：`"a、c"` / `"CA"` 都归一成 `"AC"`。 */
export function optionLetters(value: string): string {
  return Array.from(new Set((value ?? '').toUpperCase().match(/[A-Z]/g) ?? []))
    .sort()
    .join('')
}

export function firstLetter(value: string): string {
  const found = (value ?? '').toUpperCase().match(/[A-Z]/)
  return found ? found[0] : ''
}

const TRUE_TOKENS = new Set(['正确', '对', '是', '真', 'true', 't', 'yes', 'y', '√', '✓', '1'])
const FALSE_TOKENS = new Set(['错误', '错', '否', '假', 'false', 'f', 'no', 'n', '×', '✕', 'x', '0'])

/** 把判断题的各种写法归一成「对 / 错」。 */
export function judgeValue(value: string): '对' | '错' | null {
  const token = (value ?? '').replace(/\s+/g, '').toLowerCase()
  if (!token) return null
  if (TRUE_TOKENS.has(token)) return '对'
  if (FALSE_TOKENS.has(token)) return '错'
  return null
}

type AnswerQuestion = Pick<PracticeQuestion, 'type' | 'options'>

/** 作答回显：选项题补上选项文字，判断题归一，简答保留原文。 */
export function formatAnswer(question: AnswerQuestion, value: string): string {
  const raw = (value ?? '').trim()
  if (!raw) return '未作答'

  if (question.type === 'single' || question.type === 'multiple') {
    const letters = optionLetters(raw)
    if (!letters) return raw
    return letters
      .split('')
      .map((letter) => {
        const text = question.options[LETTERS.indexOf(letter)]
        return text ? `${letter}. ${text}` : letter
      })
      .join('；')
  }

  if (question.type === 'judge') {
    return judgeValue(raw) ?? raw
  }

  return raw
}
