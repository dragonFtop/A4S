import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  CalendarClock,
  ChevronRight,
  FileText,
  Mail,
  Send,
  Sparkles,
  Trash2,
  TriangleAlert,
} from 'lucide-react'
import Button from '../components/ui/Button'
import Empty from '../components/ui/Feedback'
import Modal from '../components/ui/Modal'
import { useToast } from '../components/ui/Toast'
import MarkdownView from '../components/notes/MarkdownView'
import { useKB } from '../context/KBContext'
import {
  createReview,
  deleteReview,
  listReviews,
  pushReview,
  type ReviewReport,
} from '../api/client'
import '../styles/notes-plan-review.css'

type WindowDays = 7 | 14 | 30

const WINDOWS: WindowDays[] = [7, 14, 30]

const PUSH_LABEL: Record<string, string> = {
  sent: '已推送',
  failed: '推送失败',
  pending: '待推送',
  skipped: '未推送',
  none: '未推送',
}

const METRIC_LABEL: Record<string, string> = {
  documents: '资料',
  chunks: '片段',
  questions: '题目',
  sessions: '练习套数',
  answered: '已作答',
  accuracy: '正确率',
  wrong: '新增错题',
  due: '待复习',
  reviewed: '复习次数',
  notes: '笔记',
  plans: '计划',
  days: '天数',
}

function fmtDay(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso.slice(0, 10)
  return `${date.getMonth() + 1} 月 ${date.getDate()} 日`
}

function fmtClock(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso.slice(0, 16).replace('T', ' ')
  return `${date.getMonth() + 1}/${date.getDate()} ${String(date.getHours()).padStart(2, '0')}:${String(
    date.getMinutes(),
  ).padStart(2, '0')}`
}

function metricText(value: unknown): string {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  return JSON.stringify(value)
}

function metricsOf(metrics: Record<string, unknown>): Array<{ key: string; label: string; value: string }> {
  return Object.entries(metrics).map(([key, value]) => ({
    key,
    label: METRIC_LABEL[key] ?? key,
    value: metricText(value),
  }))
}

/** 回顾页：按当前知识库生成、查看、推送报告。 */
export default function Review() {
  const { current, ready } = useKB()
  const toast = useToast()
  const kbId = current?.id

  const [reports, setReports] = useState<ReviewReport[]>([])
  const [activeId, setActiveId] = useState<string | null>(null)
  const [windowDays, setWindowDays] = useState<WindowDays>(7)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [generating, setGenerating] = useState(false)
  const [busy, setBusy] = useState<'push' | 'delete' | null>(null)
  const [confirmId, setConfirmId] = useState<string | null>(null)
  const [pushNote, setPushNote] = useState<{ ok: boolean; message: string } | null>(null)
  const [tick, setTick] = useState(0)

  useEffect(() => {
    if (!ready) return
    let alive = true
    setLoading(true)
    setError('')
    listReviews(kbId, 20)
      .then((list) => {
        if (!alive) return
        setReports(list)
        setActiveId((prev) =>
          prev && list.some((item) => item.id === prev) ? prev : list[0]?.id ?? null,
        )
      })
      .catch((e: Error) => {
        if (alive) setError(e.message)
      })
      .finally(() => {
        if (alive) setLoading(false)
      })
    return () => {
      alive = false
    }
  }, [ready, kbId, tick])

  const reload = useCallback(async () => {
    try {
      const list = await listReviews(kbId, 20)
      setReports(list)
      setActiveId((prev) =>
        prev && list.some((item) => item.id === prev) ? prev : list[0]?.id ?? null,
      )
      setError('')
    } catch (e) {
      setError((e as Error).message)
    }
  }, [kbId])

  const detail = useMemo(
    () => reports.find((item) => item.id === activeId) ?? null,
    [reports, activeId],
  )

  const metrics = useMemo(() => (detail ? metricsOf(detail.metrics) : []), [detail])

  const generate = async () => {
    setGenerating(true)
    setPushNote(null)
    try {
      const created = await createReview({
        kb_id: kbId,
        window_days: windowDays,
        trigger: 'manual',
      })
      toast.success(`已生成最近 ${windowDays} 天的回顾`)
      await reload()
      setActiveId(created.id)
    } catch (e) {
      toast.error((e as Error).message)
    } finally {
      setGenerating(false)
    }
  }

  const push = async (id: string) => {
    setBusy('push')
    setPushNote(null)
    try {
      const result = await pushReview(id)
      setPushNote({ ok: result.ok, message: result.message })
      if (result.ok) {
        toast.success(result.message || '已推送')
      } else {
        toast.error(result.message || '推送失败')
      }
      setReports((prev) =>
        prev.map((item) =>
          item.id === id ? { ...item, push_status: result.push_status } : item,
        ),
      )
    } catch (e) {
      toast.error((e as Error).message)
    } finally {
      setBusy(null)
    }
  }

  const remove = async (id: string) => {
    setBusy('delete')
    try {
      await deleteReview(id)
      setConfirmId(null)
      if (activeId === id) {
        setActiveId(null)
        setPushNote(null)
      }
      await reload()
      toast.success('已删除')
    } catch (e) {
      toast.error((e as Error).message)
    } finally {
      setBusy(null)
    }
  }

  return (
    <section className="page">
      <header className="page-head">
        <div>
          <h1>回顾</h1>
          <p className="page-sub">
            {current ? `当前知识库：${current.name}。` : '未选择知识库，将汇总全部资料。'}
          </p>
        </div>
        <div className="page-actions rv-actions">
          <div className="rv-window">
            {WINDOWS.map((days) => (
              <button
                key={days}
                className="chip"
                data-on={windowDays === days}
                disabled={generating}
                onClick={() => setWindowDays(days)}
              >
                近 {days} 天
              </button>
            ))}
          </div>
          <Button
            variant="primary"
            icon={<Sparkles size={14} />}
            loading={generating}
            onClick={generate}
          >
            {generating ? '正在生成…' : '生成回顾'}
          </Button>
        </div>
      </header>

      {generating && (
        <div className="notice rv-generating">
          <Sparkles />
          <span>正在读取最近 {windowDays} 天的数据，通常 10~30 秒。</span>
        </div>
      )}

      {error && (
        <div className="notice notice-warn">
          <TriangleAlert />
          <span>无法加载回顾：{error}</span>
        </div>
      )}

      <div className="workbench">
        <div className="card">
          <div className="card-head">
            <h2>
              <FileText size={16} /> 历史报告
            </h2>
            <span className="head-note">{loading ? '加载中…' : `${reports.length} 份`}</span>
          </div>

          {!loading && reports.length === 0 ? (
            <Empty
              icon={<CalendarClock size={18} />}
              title="还没有生成过回顾"
              description="导入资料并做几套练习后，报告会更有参考价值。"
            >
              <Button size="sm" onClick={generate} loading={generating}>
                试生成一份
              </Button>
            </Empty>
          ) : (
            <div className="rv-list">
              {reports.map((item) => (
                <button
                  key={item.id}
                  className="rv-item"
                  data-on={item.id === activeId}
                  onClick={() => {
                    setActiveId(item.id)
                    setPushNote(null)
                  }}
                >
                  <div className="rv-item-head">
                    <span className="rv-item-title">最近 {item.window_days} 天</span>
                    {item.trigger === 'schedule' && <span className="rv-tag">定时</span>}
                    <ChevronRight size={14} className="rv-item-arrow" />
                  </div>
                  <div className="rv-item-meta">
                    {fmtDay(item.period_start)} → {fmtDay(item.period_end)}
                    <span className="rv-dot">·</span>
                    {fmtClock(item.created_at)}
                  </div>
                  <div className="rv-item-stats">
                    <span data-tone={item.push_status === 'failed' ? 'bad' : 'muted'}>
                      {PUSH_LABEL[item.push_status] ?? item.push_status}
                    </span>
                    <span data-tone="muted">{item.trigger === 'schedule' ? '定时生成' : '手动生成'}</span>
                  </div>
                </button>
              ))}
            </div>
          )}
        </div>

        <div className="stack">
          <div className="card">
            <div className="card-head">
              <h2>
                <Mail size={15} /> 推送说明
              </h2>
            </div>
            <div className="card-body">
              <p className="npr-hint">
                生成后可以把报告推送到设置里配置的邮箱；SMTP 未配置时只能本地查看。
              </p>
              <div className="notice" style={{ marginTop: 2 }}>
                <CalendarClock />
                <span>报告汇总所选窗口内的资料、练习与错题数据，不会修改任何记录。</span>
              </div>
              <Link to="/settings" className="btn btn-sm btn-outline npr-settings-link">
                去设置
              </Link>
            </div>
          </div>
        </div>
      </div>

      {detail && (
        <div className="card rv-detail">
          <div className="card-head">
            <h2>
              <FileText size={16} /> 最近 {detail.window_days} 天 · {fmtDay(detail.period_start)} →{' '}
              {fmtDay(detail.period_end)}
            </h2>
            <div className="rv-detail-actions">
              <span className="rv-source">
                {PUSH_LABEL[detail.push_status] ?? detail.push_status}
              </span>
              <Button
                size="sm"
                variant="ghost"
                icon={<Send size={13} />}
                loading={busy === 'push'}
                onClick={() => void push(detail.id)}
              >
                推送
              </Button>
              <Button
                size="sm"
                variant="ghost"
                icon={<Trash2 size={13} />}
                onClick={() => setConfirmId(detail.id)}
              >
                删除
              </Button>
            </div>
          </div>

          {pushNote && (
            <div className={`notice ${pushNote.ok ? 'notice-ok' : 'notice-warn'}`}>
              {pushNote.ok ? <Mail /> : <TriangleAlert />}
              <span>{pushNote.message || (pushNote.ok ? '已推送' : '推送失败')}</span>
            </div>
          )}

          <div className="rv-detail-body">
            <MarkdownView markdown={detail.markdown} />
          </div>

          <div className="npr-metrics">
            <h3>指标</h3>
            {metrics.length === 0 ? (
              <p className="npr-hint">这份报告没有附带指标。</p>
            ) : (
              <div className="mini-list">
                {metrics.map((item) => (
                  <div key={item.key} className="mini-item">
                    <span className="k">{item.label}</span>
                    <span className="n">{item.value}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      <Modal
        open={confirmId !== null}
        title="删除这份回顾？"
        description="删除后无法恢复。错题本与练习记录不受影响。"
        onClose={() => setConfirmId(null)}
        footer={
          <>
            <Button variant="ghost" onClick={() => setConfirmId(null)}>
              取消
            </Button>
            <Button
              variant="danger"
              loading={busy === 'delete'}
              onClick={() => confirmId && void remove(confirmId)}
            >
              确认删除
            </Button>
          </>
        }
      />
    </section>
  )
}
