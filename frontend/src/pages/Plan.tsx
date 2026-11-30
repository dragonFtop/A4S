import { useEffect, useRef, useState } from 'react'
import {
  CalendarRange,
  Check,
  History,
  Loader2,
  Settings2,
  Sparkles,
  Target,
  Trash2,
  TriangleAlert,
  X,
} from 'lucide-react'
import { Link } from 'react-router-dom'
import Button from '../components/ui/Button'
import { useToast } from '../components/ui/Toast'
import MarkdownView from '../components/notes/MarkdownView'
import { useKB } from '../context/KBContext'
import {
  deletePlan,
  getPlan,
  getPlanMeta,
  listPlans,
  planStream,
  type PlanItem,
  type PlanMeta,
} from '../api/client'
import '../styles/notes-plan-review.css'

const HORIZONS = [7, 14, 30] as const

const PHASE_LABEL: Record<string, string> = {
  planning: '规划',
  writing: '成文',
}

interface TimelineStep {
  key: string
  kind: 'phase' | 'tool'
  name: string
  label: string
  status: string
  detail?: string
  result?: Record<string, unknown>
}

function stepLabel(name: string): string {
  if (name.startsWith('tool:')) return `取数 · ${name.slice(5)}`
  return PHASE_LABEL[name] ?? name ?? '步骤'
}

function stepKey(name: string): string {
  return name.startsWith('tool:') ? `tool:${name.slice(5)}` : `phase:${name}`
}

function statusLabel(status: string): string {
  if (!status) return ''
  if (/fail|error/i.test(status)) return '失败'
  if (/start|running|begin|pending|call/i.test(status)) return '进行中'
  if (/done|end|ok|complete|success|finish/i.test(status)) return '完成'
  return status
}

function isFailed(status: string): boolean {
  return /fail|error/i.test(status)
}

function isPending(status: string): boolean {
  return /start|running|begin|pending|call/i.test(status)
}

function upsertStep(prev: TimelineStep[], step: { name: string; status: string; detail?: string }): TimelineStep[] {
  const key = stepKey(step.name)
  const index = prev.findIndex((item) => item.key === key)
  if (index < 0) {
    return [
      ...prev,
      {
        key,
        kind: step.name.startsWith('tool:') ? 'tool' : 'phase',
        name: step.name,
        label: stepLabel(step.name),
        status: step.status,
        detail: step.detail,
      },
    ]
  }
  const next = prev.slice()
  const current = next[index]
  next[index] = {
    ...current,
    status: step.status || current.status,
    detail: step.detail ?? current.detail,
  }
  return next
}

function attachTool(
  prev: TimelineStep[],
  tool: { name: string; result: Record<string, unknown> },
): TimelineStep[] {
  const key = `tool:${tool.name}`
  const index = prev.findIndex((item) => item.key === key)
  if (index < 0) {
    return [
      ...prev,
      {
        key,
        kind: 'tool',
        name: `tool:${tool.name}`,
        label: stepLabel(`tool:${tool.name}`),
        status: 'done',
        result: tool.result,
      },
    ]
  }
  const next = prev.slice()
  next[index] = { ...next[index], status: 'done', result: tool.result }
  return next
}

function when(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleString('zh-CN', {
    month: 'numeric',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

/**
 * 学习计划（单 Agent）。
 *
 * 一条 SSE 流经历三个阶段：规划 → 顺序调工具取数 → 流式成文。
 * 页面把「用户关心的计划」放在左侧，把「Agent 做了什么」放在右侧，
 * 工具返回值默认折叠，需要核对时才展开。
 */
export default function Plan() {
  const { current, ready } = useKB()
  const toast = useToast()
  const kbId = current?.id

  const [goal, setGoal] = useState('')
  const [horizon, setHorizon] = useState<number>(14)
  const [running, setRunning] = useState(false)
  const [steps, setSteps] = useState<TimelineStep[]>([])
  const [streaming, setStreaming] = useState('')
  const [detail, setDetail] = useState<PlanItem | null>(null)
  const [error, setError] = useState('')
  const [history, setHistory] = useState<PlanItem[]>([])
  const [meta, setMeta] = useState<PlanMeta | null>(null)
  const [tick, setTick] = useState(0)
  const abortRef = useRef<AbortController | null>(null)

  const refreshHistory = () => setTick((t) => t + 1)

  useEffect(() => {
    getPlanMeta()
      .then(setMeta)
      .catch(() => setMeta(null))
  }, [])

  useEffect(() => {
    if (!ready) return
    listPlans(kbId, 20)
      .then(setHistory)
      .catch(() => undefined)
  }, [ready, kbId, tick])

  const finish = async (planId: string) => {
    try {
      const data = await getPlan(planId)
      setDetail(data)
      setStreaming('')
      refreshHistory()
    } catch {
      // 拉详情失败时保留流式正文，至少让用户看到已生成的内容
    }
  }

  const start = async () => {
    if (running) return
    if (!goal.trim()) {
      toast.warn('先写一句想达成的学习目标')
      return
    }
    setRunning(true)
    setSteps([])
    setStreaming('')
    setDetail(null)
    setError('')

    const controller = new AbortController()
    abortRef.current = controller
    try {
      await planStream(
        { goal: goal.trim(), kb_id: kbId, horizon_days: horizon },
        {
          onStep: (step) => setSteps((prev) => upsertStep(prev, step)),
          onTool: (tool) => setSteps((prev) => attachTool(prev, tool)),
          onDelta: (text) => setStreaming((prev) => prev + text),
          onDone: (planId) => {
            if (planId) void finish(planId)
          },
          onError: (message) => setError(message),
        },
        controller.signal,
      )
    } catch (e) {
      if ((e as Error).name !== 'AbortError') {
        setError((e as Error).message || '生成中断')
      }
    } finally {
      setRunning(false)
      abortRef.current = null
    }
  }

  const stop = () => abortRef.current?.abort()

  const openPlan = async (id: string) => {
    try {
      const data = await getPlan(id)
      setDetail(data)
      setStreaming('')
      setError('')
      setSteps([])
    } catch (e) {
      toast.error((e as Error).message)
    }
  }

  const removePlan = async (id: string, event: React.MouseEvent) => {
    event.stopPropagation()
    try {
      await deletePlan(id)
      if (detail?.id === id) setDetail(null)
      refreshHistory()
      toast.success('已删除')
    } catch (e) {
      toast.error((e as Error).message)
    }
  }

  const shown = detail?.markdown ?? streaming
  const activeId = detail?.id ?? null

  return (
    <section className="page plan-page">
      <header className="page-head">
        <div>
          <h1>学习计划</h1>
          <p className="page-sub">
            单 Agent：规划 → 取数 → 成文。
            {current ? `当前知识库：${current.name}。` : '当前没有知识库，计划将基于全部资料。'}
          </p>
        </div>
        <div className="page-actions">
          {running ? (
            <Button variant="ghost" onClick={stop}>
              停止
            </Button>
          ) : (
            <Button variant="primary" icon={<Sparkles size={15} />} onClick={start}>
              生成计划
            </Button>
          )}
        </div>
      </header>

      {meta && !meta.llm_configured && (
        <div className="notice notice-warn">
          <Settings2 />
          <span>
            还没有配置 LLM，计划无法生成。
            <Link to="/settings" className="npr-inline-link">
              去设置
            </Link>
          </span>
        </div>
      )}

      {error && (
        <div className="notice notice-warn">
          <TriangleAlert />
          <span>{error}</span>
        </div>
      )}

      <div className="workbench">
        <div className="card plan-panel">
          <div className="plan-goal">
            <Target size={15} />
            <input
              className="input"
              value={goal}
              maxLength={200}
              placeholder="这周想学什么？例如：搞懂 B+ 树的插入与删除"
              disabled={running}
              onChange={(e) => setGoal(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') void start()
              }}
            />
            <select
              className="select npr-horizon"
              value={horizon}
              disabled={running}
              onChange={(e) => setHorizon(Number(e.target.value))}
              aria-label="计划周期"
            >
              {HORIZONS.map((days) => (
                <option key={days} value={days}>
                  {days} 天
                </option>
              ))}
            </select>
          </div>

          {shown ? (
            <div className="plan-body">
              <div className="plan-body-head">
                <span className="plan-body-meta">
                  {detail ? `${when(detail.created_at)} · ${detail.goal || '学习计划'}` : '正在生成…'}
                </span>
                {detail && (
                  <Button
                    size="sm"
                    variant="ghost"
                    icon={<Trash2 size={13} />}
                    onClick={(e) => void removePlan(detail.id, e)}
                  >
                    删除
                  </Button>
                )}
              </div>
              <MarkdownView markdown={shown} sources={[]} />
            </div>
          ) : (
            !running && (
              <div className="thread-empty plan-empty">
                <span className="orb">
                  <Sparkles size={19} />
                </span>
                <h3>还没有生成计划</h3>
                <p>
                  写一句目标，单 Agent 会先规划要查什么，再顺序调用工具读取资料与错题，
                  最后把 {horizon} 天的安排写成一份 Markdown。
                </p>
              </div>
            )
          )}
        </div>

        <div className="stack">
          <div className="card">
            <div className="card-head">
              <h2>
                <Sparkles size={15} /> 执行过程
              </h2>
              <span className="head-note">规划 → 取数 → 成文</span>
            </div>
            {steps.length > 0 ? (
              <ol className="plan-steps" aria-label="单 Agent 的执行过程">
                {steps.map((step) => {
                  const failed = isFailed(step.status)
                  const pending = isPending(step.status)
                  return (
                    <li
                      key={step.key}
                      className={`plan-step${failed ? ' is-fail' : ''}`}
                    >
                      <span className="plan-step-dot">
                        {failed ? (
                          <X size={11} />
                        ) : pending ? (
                          <Loader2 size={11} className="spin" />
                        ) : (
                          <Check size={11} />
                        )}
                      </span>
                      <div className="plan-step-main">
                        <div className="plan-step-head">
                          <span className="plan-step-role">
                            {step.kind === 'tool' ? '工具' : '阶段'}
                          </span>
                          <span className="plan-step-label">{step.label}</span>
                          {statusLabel(step.status) && (
                            <span className="muted npr-step-status">
                              {statusLabel(step.status)}
                            </span>
                          )}
                        </div>
                        {step.detail && <p className="plan-step-brief">{step.detail}</p>}
                        {step.result && Object.keys(step.result).length > 0 && (
                          <details className="plan-tool-result">
                            <summary>查看工具返回</summary>
                            <pre>{JSON.stringify(step.result, null, 2)}</pre>
                          </details>
                        )}
                      </div>
                    </li>
                  )
                })}
              </ol>
            ) : (
              <p className="plan-side-empty">
                {running ? '正在规划第一步…' : '生成后，规划、取数与成文的每一步都会显示在这里。'}
              </p>
            )}
            {running && (
              <p className="plan-thinking">
                <Loader2 size={13} className="spin" />
                单 Agent 正在执行…
              </p>
            )}
          </div>

          <div className="card">
            <div className="card-head">
              <h2>
                <History size={15} /> 历史计划
              </h2>
            </div>
            {history.length === 0 ? (
              <p className="plan-side-empty">生成过的计划会留在这里。</p>
            ) : (
              <div className="plan-history">
                {history.map((item) => (
                  <div
                    key={item.id}
                    className={`plan-history-item${activeId === item.id ? ' is-active' : ''}`}
                    onClick={() => void openPlan(item.id)}
                    role="button"
                    tabIndex={0}
                    onKeyDown={(event) => {
                      if (event.key === 'Enter') void openPlan(item.id)
                    }}
                  >
                    <div className="plan-history-main">
                      <span className="plan-history-title">{item.goal || '未命名计划'}</span>
                      <span className="plan-history-meta">
                        <CalendarRange size={11} /> {when(item.created_at)}
                      </span>
                    </div>
                    <button
                      className="icon-mini"
                      aria-label="删除这份计划"
                      onClick={(event) => void removePlan(item.id, event)}
                    >
                      <Trash2 size={12} />
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    </section>
  )
}
