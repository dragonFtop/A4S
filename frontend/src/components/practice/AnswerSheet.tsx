import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { CheckCircle2, Send, Timer, Trash2 } from 'lucide-react'
import Button from '../ui/Button'
import Modal from '../ui/Modal'
import { useToast } from '../ui/Toast'
import {
  deletePracticeSession,
  savePracticeAnswer,
  submitPractice,
  type PracticeQuestion,
  type PracticeSession,
  type SubmitResult,
} from '../../api/client'
import QuestionBody from './QuestionBody'
import { errText, pad2, typeLabel, type SelfGrade } from './shared'

interface Props {
  session: PracticeSession
  onSubmitted: (result: SubmitResult) => void
  onExit: () => void
  onDeleted: () => void
}

interface PendingSave {
  question_id: string
  user_answer: string
  self_grade?: SelfGrade
}

const SAVE_DELAY = 600

/**
 * 答题卡。
 *
 * 每次点选都落库（600ms 防抖），断点续答只靠服务端持久化；
 * 简答必须选自评，否则提交后是「待自评」，不会替用户猜对错。
 */
export default function AnswerSheet({ session, onSubmitted, onExit, onDeleted }: Props) {
  const toast = useToast()
  const [values, setValues] = useState<Record<string, string>>({})
  const [grades, setGrades] = useState<Record<string, SelfGrade>>({})
  const [submitting, setSubmitting] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [confirmSubmit, setConfirmSubmit] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [savedAt, setSavedAt] = useState<number | null>(null)

  // 事件处理里读 state 会拿到同一 tick 的旧值，写入与发送队列都以 ref 为准
  const valuesRef = useRef<Record<string, string>>({})
  const gradesRef = useRef<Record<string, SelfGrade>>({})
  const queue = useRef(new Map<string, PendingSave>())
  const timer = useRef<number | null>(null)

  // 回填：服务端存的是用户原文与自评结果，直接还原
  useEffect(() => {
    const nextValues: Record<string, string> = {}
    const nextGrades: Record<string, SelfGrade> = {}
    const questionMap = new Map(session.questions.map((question) => [question.id, question]))
    session.answers.forEach((answer) => {
      nextValues[answer.question_id] = answer.user_answer
      const grade = answer.self_grade
      if (questionMap.get(answer.question_id)?.type === 'short' && grade) {
        nextGrades[answer.question_id] = grade
      }
    })
    valuesRef.current = nextValues
    gradesRef.current = nextGrades
    setValues(nextValues)
    setGrades(nextGrades)
    // 只在换会话时回填，避免刷新答案时覆盖正在输入的内容
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [session.id])

  const flush = useCallback(async () => {
    if (timer.current) {
      window.clearTimeout(timer.current)
      timer.current = null
    }
    const items = Array.from(queue.current.values())
    queue.current.clear()
    if (!items.length) return
    for (const item of items) {
      try {
        await savePracticeAnswer(session.id, item)
      } catch (error) {
        toast.error(errText(error))
        return
      }
    }
    setSavedAt(Date.now())
  }, [session.id, toast])

  // 离开页面时补一次保存：防抖窗口内关掉页签不该丢掉最后一下点击
  useEffect(() => {
    return () => {
      const items = Array.from(queue.current.values())
      queue.current.clear()
      items.forEach((item) => {
        void savePracticeAnswer(session.id, item).catch(() => undefined)
      })
    }
  }, [session.id])

  const setAnswer = (question: PracticeQuestion, value: string, nextGrade?: SelfGrade) => {
    const nextValues = { ...valuesRef.current, [question.id]: value }
    valuesRef.current = nextValues
    setValues(nextValues)

    let nextGrades = gradesRef.current
    if (nextGrade) {
      nextGrades = { ...nextGrades, [question.id]: nextGrade }
      gradesRef.current = nextGrades
      setGrades(nextGrades)
    }

    queue.current.set(question.id, {
      question_id: question.id,
      user_answer: value,
      self_grade: nextGrades[question.id],
    })
    if (timer.current) window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => {
      void flush()
    }, SAVE_DELAY)
  }

  const isAnswered = (question: PracticeQuestion): boolean => {
    const text = (values[question.id] ?? '').trim()
    if (!text) return false
    if (question.type === 'short') return Boolean(grades[question.id])
    return true
  }

  const answeredCount = useMemo(
    () => session.questions.filter(isAnswered).length,
    // isAnswered 依赖 values/grades，两者变化时必须重算
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [session.questions, values, grades]
  )
  const total = session.questions.length
  const percent = total ? Math.round((answeredCount / total) * 100) : 0
  const missing = total - answeredCount

  const doSubmit = async () => {
    setSubmitting(true)
    setConfirmSubmit(false)
    try {
      await flush()
      const payload = session.questions.map((question) => ({
        question_id: question.id,
        user_answer: valuesRef.current[question.id] ?? '',
        self_grade:
          question.type === 'short' ? gradesRef.current[question.id] ?? undefined : undefined,
      }))
      const done = await submitPractice(session.id, payload)
      onSubmitted(done)
    } catch (error) {
      toast.error(errText(error))
    } finally {
      setSubmitting(false)
    }
  }

  const doDelete = async () => {
    setDeleting(true)
    try {
      await deletePracticeSession(session.id)
      setConfirmDelete(false)
      toast.success('已删除这场练习')
      onDeleted()
    } catch (error) {
      toast.error(errText(error))
    } finally {
      setDeleting(false)
    }
  }

  return (
    <div className="ans-wrap">
      <div className="ans-bar">
        <div className="ans-bar-main">
          <span className="ans-bar-count">
            {answeredCount}
            <em>/{total}</em>
          </span>
          <div className="ans-track">
            <div className="ans-fill" style={{ width: `${percent}%` }} />
          </div>
          <span className="ans-bar-hint">
            {savedAt ? (
              <>
                <CheckCircle2 size={11} /> 已自动保存
              </>
            ) : (
              <>
                <Timer size={11} /> 共 {total} 题，答过的随时保存
              </>
            )}
          </span>
        </div>
        <div className="ans-bar-actions">
          <Button size="sm" variant="ghost" onClick={onExit}>
            先退出
          </Button>
          <Button
            size="sm"
            variant="ghost"
            icon={<Trash2 size={13} />}
            onClick={() => setConfirmDelete(true)}
          >
            删除
          </Button>
          <Button
            size="sm"
            variant="primary"
            icon={<Send size={13} />}
            loading={submitting}
            onClick={() => (missing > 0 ? setConfirmSubmit(true) : void doSubmit())}
          >
            提交判分
          </Button>
        </div>
      </div>

      <div className="ans-list">
        {session.questions.map((question, index) => (
          <article className="ans-card" key={question.id} id={`practice-q${index + 1}`}>
            <div className="pq-head">
              <span className="pq-idx">{pad2(index + 1)}</span>
              <span className="tag">{typeLabel(question.type)}</span>
              {isAnswered(question) && <span className="ans-done">已答</span>}
            </div>
            <QuestionBody
              question={question}
              mode="answer"
              value={values[question.id] ?? ''}
              selfGrade={grades[question.id] ?? null}
              onChange={(value) => setAnswer(question, value)}
              onSelfGrade={(grade) =>
                setAnswer(question, valuesRef.current[question.id] ?? '', grade)
              }
            />
          </article>
        ))}
      </div>

      <Modal
        open={confirmSubmit}
        title={`还有 ${missing} 题没有答完`}
        description="未作答的题按 0 分计，但不会进入错题本；简答没选自评会记为「待自评」。确定现在提交吗？"
        onClose={() => setConfirmSubmit(false)}
        footer={
          <>
            <Button variant="ghost" onClick={() => setConfirmSubmit(false)}>
              回去补答
            </Button>
            <Button variant="primary" onClick={() => void doSubmit()} loading={submitting}>
              仍然提交
            </Button>
          </>
        }
      />

      <Modal
        open={confirmDelete}
        title="删除这场练习？"
        description="已保存的作答会一并删除，且无法恢复。"
        onClose={() => setConfirmDelete(false)}
        footer={
          <>
            <Button variant="ghost" onClick={() => setConfirmDelete(false)}>
              取消
            </Button>
            <Button variant="danger" onClick={() => void doDelete()} loading={deleting}>
              删除
            </Button>
          </>
        }
      />
    </div>
  )
}
