import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  ArrowRight,
  ChevronDown,
  FileText,
  ListChecks,
  NotebookPen,
  RotateCcw,
} from 'lucide-react'
import Button from '../ui/Button'
import type { SubmitResult } from '../../api/client'
import QuestionBody from './QuestionBody'
import { formatAnswer, pad2, typeLabel } from './shared'

interface Props {
  result: SubmitResult
  onAgain: () => void
}

type ResultStatus = SubmitResult['results'][number]['status']

const STATE_KEY: Record<ResultStatus, string> = {
  correct: 'right',
  wrong: 'wrong',
  unanswered: 'skipped',
  pending: 'pending',
}

const STATE_LABEL: Record<ResultStatus, string> = {
  correct: '答对',
  wrong: '答错',
  unanswered: '未作答',
  pending: '待自评',
}

function verdict(score: number, graded: number): { title: string; note: string } {
  if (!graded) {
    return {
      title: '还没有可判分的作答',
      note: '简答需要先自评，选择题要先作答。回去补答或再练一套都可以。',
    }
  }
  if (score >= 90) {
    return { title: '这一块基本清楚了', note: '错的那一两道值得看一眼，多半是边界条件。' }
  }
  if (score >= 70) {
    return { title: '大方向对，细节有漏', note: '点开错题，把解析和依据片段对照着看一遍。' }
  }
  if (score >= 50) {
    return { title: '对了一半', note: '先回去重读错题指向的段落，再重练这一批错题。' }
  }
  return {
    title: '这一块还没立住',
    note: '与其反复刷题，不如先把资料读一遍，再回来出一套小题。',
  }
}

/** 成绩页：分数、统计、逐题回顾（错题、未答、待自评默认展开）。 */
export default function ResultView({ result, onAgain }: Props) {
  const navigate = useNavigate()
  const [openIds, setOpenIds] = useState<string[]>(() =>
    result.results
      .filter((item) => item.status !== 'correct')
      .map((item) => item.id)
  )

  const graded = result.correct + result.wrong
  const total = result.results.length
  const text = verdict(result.score, graded)
  const tone = result.score >= 80 ? 'good' : result.score >= 60 ? 'mid' : 'low'

  const answered = useMemo(
    () => total - result.unanswered,
    [total, result.unanswered]
  )

  const toggle = (questionId: string) =>
    setOpenIds((prev) =>
      prev.includes(questionId)
        ? prev.filter((item) => item !== questionId)
        : [...prev, questionId]
    )

  return (
    <div className="res-wrap">
      <div className="res-head">
        <div
          className="score-ring"
          data-tone={tone}
          style={{ ['--pct' as string]: `${result.score}%` }}
        >
          <span className="score-num">{Math.round(result.score)}</span>
          <span className="score-unit">分</span>
        </div>
        <div className="res-head-main">
          <h2 className="res-title">{text.title}</h2>
          <p className="res-note">{text.note}</p>
          <div className="res-metrics">
            <div className="res-metric">
              <span className="res-metric-n">
                {result.correct}
                <em>/{total}</em>
              </span>
              <span className="res-metric-k">答对</span>
            </div>
            <div className="res-metric">
              <span className="res-metric-n">{result.wrong}</span>
              <span className="res-metric-k">答错</span>
            </div>
            <div className="res-metric">
              <span className="res-metric-n">{result.unanswered}</span>
              <span className="res-metric-k">未作答</span>
            </div>
            <div className="res-metric">
              <span className="res-metric-n">{result.pending}</span>
              <span className="res-metric-k">待自评</span>
            </div>
            <div className="res-metric">
              <span className="res-metric-n">{answered}</span>
              <span className="res-metric-k">已作答</span>
            </div>
          </div>
        </div>
        <div className="res-actions">
          <Button size="sm" variant="ghost" icon={<RotateCcw size={13} />} onClick={onAgain}>
            再练一套
          </Button>
          <Button
            size="sm"
            variant="outline"
            icon={<NotebookPen size={13} />}
            onClick={() => navigate('/wrong')}
          >
            打开错题本
          </Button>
        </div>
      </div>

      <div className="res-list">
        {result.results.map((question, index) => {
          const stateKey = STATE_KEY[question.status]
          const open = openIds.includes(question.id)
          return (
            <article className="res-item" key={question.id} data-state={stateKey}>
              <button type="button" className="res-item-head" onClick={() => toggle(question.id)}>
                <span className="pq-idx">{pad2(index + 1)}</span>
                <span className="tag">{typeLabel(question.type)}</span>
                <span className="res-state">{STATE_LABEL[question.status]}</span>
                <span className="res-item-stem">{question.stem}</span>
                <ChevronDown
                  size={14}
                  className="res-chevron"
                  style={{ transform: open ? 'rotate(180deg)' : undefined }}
                />
              </button>

              {open && (
                <div className="res-item-body">
                  <div className="res-compare">
                    <div className="res-pair" data-kind="yours">
                      <span className="res-pair-k">你的答案</span>
                      <span className="res-pair-v">
                        {formatAnswer(question, question.user_answer)}
                      </span>
                    </div>
                    <ArrowRight size={13} className="res-pair-arrow" />
                    <div className="res-pair" data-kind="right">
                      <span className="res-pair-k">正确答案</span>
                      <span className="res-pair-v">{formatAnswer(question, question.answer)}</span>
                    </div>
                  </div>

                  <QuestionBody
                    question={question}
                    mode="result"
                    value={question.user_answer}
                    showStem={false}
                  />

                  {question.explanation && (
                    <div className="pq-answer">
                      <div className="pq-answer-line">
                        <span className="pq-answer-k">解析</span>
                        <span className="pq-answer-v">{question.explanation}</span>
                      </div>
                    </div>
                  )}

                  {question.source_chunk_ids.length > 0 && (
                    <p className="pr-src-note">
                      <FileText size={12} />
                      依据 {question.source_chunk_ids.length} 段资料
                    </p>
                  )}
                </div>
              )}
            </article>
          )
        })}
      </div>

      <div className="res-foot">
        <span className="muted" style={{ fontSize: 11 }}>
          <ListChecks size={12} /> 完成 · 错题已收进错题本，待自评与未作答不计错
        </span>
        <Button
          variant="primary"
          icon={<NotebookPen size={14} />}
          onClick={() => navigate('/wrong')}
        >
          去处理错题
        </Button>
      </div>
    </div>
  )
}
