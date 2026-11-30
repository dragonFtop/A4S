import type { PracticeQuestion } from '../../api/client'
import {
  LETTERS,
  firstLetter,
  judgeValue,
  optionLetters,
  type SelfGrade,
} from './shared'

export type QuestionMode = 'preview' | 'answer' | 'result'

type QuestionLike = PracticeQuestion & { answer?: string }

interface Props {
  question: QuestionLike
  mode: QuestionMode
  /** answer 模式下的当前作答；result 模式传用户答案 */
  value?: string
  selfGrade?: SelfGrade | null
  onChange?: (value: string) => void
  onSelfGrade?: (grade: SelfGrade) => void
  /** 非作答模式下是否点亮正确项与正确答案；草稿预览时可以先不剧透 */
  reveal?: boolean
  /** 外层已经渲染过题干时关掉，避免成绩页重复一遍 */
  showStem?: boolean
}

const SELF_GRADES: Array<{ key: SelfGrade; label: string }> = [
  { key: 'correct', label: '正确' },
  { key: 'partial', label: '部分正确' },
  { key: 'wrong', label: '错误' },
]

/**
 * 题目正文：预览、作答、成绩回顾三种模式共用一套渲染。
 *
 * 正确项的判定集中在这里一处：single/multiple 看选项字母，judge 归一成
 * 对/错，简答交给自评——改判分口径时不会漏掉某个视图。
 */
export default function QuestionBody({
  question,
  mode,
  value = '',
  selfGrade = null,
  onChange,
  onSelfGrade,
  reveal,
  showStem = true,
}: Props) {
  const interactive = mode === 'answer'
  const canReveal = reveal ?? !interactive
  const stem = showStem ? <p className="pq-stem">{question.stem}</p> : null

  if (question.type === 'single' || question.type === 'multiple') {
    const pickedLetters = optionLetters(value)
    const correctLetters = optionLetters(question.answer ?? '')

    return (
      <>
        {stem}
        <div className="pq-options">
          {question.options.map((option, index) => {
            const letter = LETTERS[index] ?? ''
            const isPicked = pickedLetters.includes(letter)
            const isCorrect =
              question.type === 'single'
                ? Boolean(canReveal) && firstLetter(question.answer ?? '') === letter
                : Boolean(canReveal) && correctLetters.includes(letter)
            const tone = interactive
              ? isPicked
                ? 'picked'
                : undefined
              : isCorrect
                ? 'correct'
                : isPicked
                  ? 'wrong'
                  : undefined

            return (
              <label
                key={letter || index}
                className="pq-option"
                data-tone={tone}
                data-static={!interactive}
                data-picked={isPicked && isCorrect ? 'true' : undefined}
              >
                <input
                  type={question.type === 'single' ? 'radio' : 'checkbox'}
                  name={`question-${question.id}`}
                  value={letter}
                  checked={isPicked}
                  disabled={!interactive}
                  onChange={() => {
                    if (!interactive) return
                    if (question.type === 'single') {
                      onChange?.(letter)
                      return
                    }
                    const next = new Set(pickedLetters)
                    if (next.has(letter)) next.delete(letter)
                    else next.add(letter)
                    onChange?.(Array.from(next).sort().join(''))
                  }}
                />
                <span className="pq-option-key">{letter}</span>
                <span className="pq-option-text">{option}</span>
              </label>
            )
          })}
        </div>
      </>
    )
  }

  if (question.type === 'judge') {
    const picked = judgeValue(value)
    const correct = judgeValue(question.answer ?? '')

    return (
      <>
        {stem}
        <div className="pq-options pq-options-judge">
          {(['对', '错'] as const).map((label) => {
            const isPicked = picked === label
            const isCorrect = Boolean(canReveal) && correct === label
            const tone = interactive
              ? isPicked
                ? 'picked'
                : undefined
              : isCorrect
                ? 'correct'
                : isPicked
                  ? 'wrong'
                  : undefined

            return (
              <button
                type="button"
                key={label}
                className="pq-option"
                data-tone={tone}
                data-static={!interactive}
                data-picked={isPicked && isCorrect ? 'true' : undefined}
                onClick={interactive ? () => onChange?.(label) : undefined}
              >
                <span className="pq-option-key">{label === '对' ? '✓' : '✕'}</span>
                <span className="pq-option-text">{label}</span>
              </button>
            )
          })}
        </div>
      </>
    )
  }

  // 简答：作答时写字并自评；预览/成绩页的答案对比由外层负责，
  // 这里不再重复渲染一遍参考答案。
  if (!interactive) {
    return stem ? <>{stem}</> : null
  }

  return (
    <>
      {stem}
      <div className="ans-short">
        <textarea
          className="ans-text"
          rows={4}
          value={value}
          placeholder="写下自己的理解，再对照参考答案自评…"
          onChange={(event) => onChange?.(event.target.value)}
        />
        <div className="pr-self">
          <span className="ans-self-label">提交前自评</span>
          <div className="pr-self-btns">
            {SELF_GRADES.map((item) => (
              <button
                type="button"
                key={item.key}
                data-grade={item.key}
                data-on={selfGrade === item.key}
                onClick={() => onSelfGrade?.(item.key)}
              >
                {item.label}
              </button>
            ))}
          </div>
        </div>
        <p className="pr-self-hint">不选自评的话，提交后会记为「待自评」，不计对错。</p>
      </div>
    </>
  )
}
