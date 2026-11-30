import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import {
  BookOpen,
  Check,
  ChevronRight,
  FileText,
  ListChecks,
  Play,
  RotateCcw,
  Sparkles,
  Target,
  Timer,
  Trash2,
  TriangleAlert,
  X,
} from 'lucide-react'
import Button, { IconButton } from '../components/ui/Button'
import Empty, { Spinner } from '../components/ui/Feedback'
import Modal from '../components/ui/Modal'
import { useToast } from '../components/ui/Toast'
import AnswerSheet from '../components/practice/AnswerSheet'
import QuestionBody from '../components/practice/QuestionBody'
import ResultView from '../components/practice/ResultView'
import {
  errText,
  formatAnswer,
  formatClock,
  pad2,
  typeLabel,
} from '../components/practice/shared'
import { useKB } from '../context/KBContext'
import {
  createPracticeSession,
  deletePracticeSession,
  generateQuestions,
  getGenerateJob,
  getPracticeMeta,
  getPracticeSession,
  listDocuments,
  listPracticeSessions,
  type DocumentItem,
  type GenerateBody,
  type GenerateJob,
  type PracticeMeta,
  type PracticeSession,
  type QuestionPreview,
  type QuestionType,
  type SessionBrief,
  type SubmitResult,
} from '../api/client'
import '../styles/practice-page.css'

type Scope = 'kb' | 'manual' | 'recent'

const SCOPES: Array<{ key: Scope; label: string; hint: string }> = [
  { key: 'kb', label: '按知识库', hint: '从当前知识库的全部资料出题' },
  { key: 'manual', label: '手动选资料', hint: '只从勾选的资料出题' },
  { key: 'recent', label: '近 N 天', hint: '按导入时间筛选资料' },
]

const TYPE_HINT: Record<QuestionType, string> = {
  single: '四选一，选一个最符合的',
  multiple: '集合完全一致才得分',
  judge: '判断对或错',
  short: '自己作答，提交前自评',
}

const DAY_PRESETS = [7, 14, 30, 90]

const SESSION_STATUS: Record<PracticeSession['status'], string> = {
  draft: '草稿',
  in_progress: '作答中',
  submitted: '已提交',
}

const MODE_LABEL: Record<PracticeSession['mode'], string> = {
  kb: '按知识库',
  manual: '按资料',
  recent: '近 N 天',
  wrong_review: '错题重练',
}

/** 练习页：出题设置 → 预览删题 → 作答（自动保存）→ 判分结果。 */
export default function Practice() {
  const toast = useToast()
  const navigate = useNavigate()
  const { current, ready, kbs } = useKB()
  const [params, setParams] = useSearchParams()
  /** 出题选中的知识库：默认跟随侧栏默认知识库，可单独切换 */
  const [pickedKbId, setPickedKbId] = useState('')

  const [meta, setMeta] = useState<PracticeMeta | null>(null)
  const [documents, setDocuments] = useState<DocumentItem[]>([])
  const [history, setHistory] = useState<SessionBrief[]>([])
  const [loading, setLoading] = useState(false)

  const [scope, setScope] = useState<Scope>('kb')
  const [docIds, setDocIds] = useState<string[]>([])
  const [days, setDays] = useState(30)
  const [count, setCount] = useState(10)
  const [types, setTypes] = useState<QuestionType[]>([])

  const [job, setJob] = useState<GenerateJob | null>(null)
  const [generating, setGenerating] = useState(false)
  const [preview, setPreview] = useState<QuestionPreview[]>([])
  const [previewKb, setPreviewKb] = useState<string | null>(null)
  const [previewScope, setPreviewScope] = useState<PracticeSession['mode']>('kb')
  const [revealed, setRevealed] = useState<string[]>([])

  const [session, setSession] = useState<PracticeSession | null>(null)
  const [result, setResult] = useState<SubmitResult | null>(null)
  const [starting, setStarting] = useState(false)

  const [deleteTarget, setDeleteTarget] = useState<SessionBrief | null>(null)
  const [deleting, setDeleting] = useState(false)

  const loadedRef = useRef<string | null>(null)
  const kbId = pickedKbId || current?.id
  const activeKb = kbs.find((kb) => kb.id === kbId) ?? current

  // 默认知识库变化时同步；用户主动选过的库保持不变
  useEffect(() => {
    if (!ready) return
    setPickedKbId((prev) =>
      prev && kbs.some((kb) => kb.id === prev) ? prev : (current?.id ?? ''),
    )
  }, [ready, kbs, current?.id])

  const readyDocs = useMemo(
    () => documents.filter((doc) => doc.status === 'ready'),
    [documents]
  )
  const minCount = meta?.count.min ?? 1
  const maxCount = meta?.count.max ?? 30

  const loadHistory = useCallback(async () => {
    if (!kbId) {
      setHistory([])
      return
    }
    try {
      const rows = await listPracticeSessions(kbId, 20)
      setHistory(rows.filter((item) => item.status !== 'submitted'))
    } catch {
      // 列表失败不影响出题，静默即可
    }
  }, [kbId])

  useEffect(() => {
    void loadHistory()
  }, [loadHistory])

  // 切库时重拉题型/资料；用户已改过的题型选择只在仍有该题型时保留
  useEffect(() => {
    if (!ready) return
    if (!kbId) {
      setMeta(null)
      setDocuments([])
      return
    }
    let alive = true
    setLoading(true)
    void (async () => {
      try {
        const [metaData, docData] = await Promise.all([
          getPracticeMeta(kbId),
          listDocuments(kbId),
        ])
        if (!alive) return
        setMeta(metaData)
        setDocuments(docData)
        setCount((prev) => {
          const base = prev >= metaData.count.min && prev <= metaData.count.max
            ? prev
            : metaData.count.default
          return Math.min(Math.max(base, metaData.count.min), metaData.count.max)
        })
        setTypes((prev) => {
          const kept = prev.filter((item) => metaData.types.includes(item))
          return kept.length ? kept : metaData.types
        })
      } catch (error) {
        if (alive) toast.error(errText(error))
      } finally {
        if (alive) setLoading(false)
      }
    })()
    return () => {
      alive = false
    }
    // toast 是 provider 提供的稳定引用
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, kbId])

  // 深链：错题本「重练」跳转过来时直接打开那一场
  const focusId = params.get('session')
  useEffect(() => {
    if (!focusId || loadedRef.current === focusId) return
    loadedRef.current = focusId
    void (async () => {
      try {
        const detail = await getPracticeSession(focusId)
        if (detail.status === 'submitted') {
          toast.info('该练习已经提交过了')
          loadedRef.current = null
          setParams({}, { replace: true })
          return
        }
        setResult(null)
        setSession(detail)
        setPreview([])
        setJob(null)
      } catch (error) {
        toast.error(errText(error))
        loadedRef.current = null
        setParams({}, { replace: true })
      }
    })()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusId])

  // 轮询出题任务；done 后用 job.questions 做预览
  useEffect(() => {
    if (!job || job.state === 'done' || job.state === 'failed') return
    let stopped = false
    const timer = window.setTimeout(async () => {
      try {
        const snapshot = await getGenerateJob(job.job_id)
        if (stopped) return
        setJob(snapshot)
        if (snapshot.state === 'done') {
          setGenerating(false)
          setPreview(snapshot.questions ?? [])
          setRevealed([])
          if (!snapshot.questions?.length) {
            toast.warn('这次没有生成出题目，换个范围再试')
          } else {
            toast.success(`已生成 ${snapshot.questions.length} 道题，确认后开始练习`)
          }
        } else if (snapshot.state === 'failed') {
          setGenerating(false)
          toast.error(snapshot.error || snapshot.message || '出题失败')
        }
      } catch (error) {
        if (stopped) return
        setGenerating(false)
        setJob(null)
        toast.error(errText(error))
      }
    }, 1500)
    return () => {
      stopped = true
      window.clearTimeout(timer)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [job])

  const toggleIn = (list: string[], value: string) =>
    list.includes(value) ? list.filter((item) => item !== value) : [...list, value]

  const toggleType = (type: QuestionType) =>
    setTypes((prev) =>
      prev.includes(type) ? prev.filter((item) => item !== type) : [...prev, type]
    )

  const toggleReveal = (id: string) => setRevealed((prev) => toggleIn(prev, id))

  const canGenerate =
    Boolean(kbId) &&
    !generating &&
    types.length > 0 &&
    count >= minCount &&
    count <= maxCount &&
    (scope !== 'manual' || docIds.length > 0) &&
    (scope !== 'recent' || (days >= 1 && days <= 365))

  const onGenerate = async () => {
    if (!kbId) return
    if (!types.length) {
      toast.warn('至少选一种题型')
      return
    }
    if (scope === 'manual' && docIds.length === 0) {
      toast.warn('先选择至少一份资料')
      return
    }
    if (scope === 'recent' && (days < 1 || days > 365)) {
      toast.warn('天数需在 1~365 之间')
      return
    }

    const body: GenerateBody = { kb_id: kbId, count, types }
    if (scope === 'manual') body.document_ids = docIds
    if (scope === 'recent') body.recent_days = Math.min(365, Math.max(1, days))

    setGenerating(true)
    setJob(null)
    setPreview([])
    setRevealed([])
    try {
      const created = await generateQuestions(body)
      setPreviewKb(kbId)
      setPreviewScope(scope)
      setJob(created)
    } catch (error) {
      setGenerating(false)
      toast.error(errText(error))
    }
  }

  const startPractice = async () => {
    if (!preview.length) return
    const targetKb = previewKb ?? kbId
    if (!targetKb) return
    setStarting(true)
    try {
      const created = await createPracticeSession({
        kb_id: targetKb,
        mode: previewScope,
        question_ids: preview.map((question) => question.id),
      })
      loadedRef.current = created.id
      setParams({ session: created.id }, { replace: true })
      setResult(null)
      setSession(created)
      setPreview([])
      setJob(null)
      await loadHistory()
      window.scrollTo({ top: 0, behavior: 'smooth' })
    } catch (error) {
      toast.error(errText(error))
    } finally {
      setStarting(false)
    }
  }

  const resumeSession = async (sessionId: string) => {
    try {
      const detail = await getPracticeSession(sessionId)
      if (detail.status === 'submitted') {
        toast.info('该练习已经提交过了')
        await loadHistory()
        return
      }
      loadedRef.current = detail.id
      setParams({ session: detail.id }, { replace: true })
      setResult(null)
      setSession(detail)
      window.scrollTo({ top: 0, behavior: 'smooth' })
    } catch (error) {
      toast.error(errText(error))
    }
  }

  const clearSession = () => {
    loadedRef.current = null
    setSession(null)
    setParams({}, { replace: true })
  }

  const handleSubmitted = (done: SubmitResult) => {
    clearSession()
    setResult(done)
    setPreview([])
    setJob(null)
    void loadHistory()
    toast.success(`得分 ${Math.round(done.score)}，错题已收进错题本`)
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }

  const handleExit = () => {
    clearSession()
    void loadHistory()
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }

  const handleAgain = () => {
    setResult(null)
    clearSession()
    void loadHistory()
  }

  const doDelete = async () => {
    if (!deleteTarget) return
    setDeleting(true)
    try {
      await deletePracticeSession(deleteTarget.id)
      toast.success('已删除这场练习')
      if (loadedRef.current === deleteTarget.id) {
        loadedRef.current = null
        setParams({}, { replace: true })
      }
      setDeleteTarget(null)
      await loadHistory()
    } catch (error) {
      toast.error(errText(error))
    } finally {
      setDeleting(false)
    }
  }

  if (!ready) {
    return (
      <section className="page">
        <Spinner text="正在加载练习…" />
      </section>
    )
  }

  const progress = job?.total ? Math.round((job.done / job.total) * 100) : 0
  const total = count
  const scopeHint =
    scope === 'kb'
      ? `从「${activeKb?.name ?? '当前知识库'}」的全部资料出题`
      : scope === 'manual'
        ? `已选 ${docIds.length} 份资料`
        : `近 ${days} 天内导入的资料`

  return (
    <section className="page">
      <header className="page-head">
        <div>
          <h1>练习</h1>
          <p className="page-sub">从资料出题，答完提交后自动判分、收错题。</p>
        </div>
        <div className="page-actions">
          <select
            className="select select-sm"
            value={kbId ?? ''}
            onChange={(event) => setPickedKbId(event.target.value)}
            disabled={!ready || kbs.length === 0}
            title="选择出题使用的知识库"
            aria-label="出题知识库"
          >
            {kbs.map((kb) => (
              <option key={kb.id} value={kb.id}>
                {kb.name}
                {kb.id === current?.id ? '（默认）' : ''}
              </option>
            ))}
          </select>
          {session && <span className="badge">{SESSION_STATUS[session.status]}</span>}
          {result && <span className="badge">已提交</span>}
        </div>
      </header>

      {!kbId ? (
        <Empty
          icon={<BookOpen size={20} />}
          title="还没有可用的知识库"
          description="练习需要从资料里出题。先去知识库建一个，再导入资料。"
        >
          <Button variant="primary" onClick={() => navigate('/library')}>
            去知识库
          </Button>
        </Empty>
      ) : session ? (
        <AnswerSheet
          session={session}
          onSubmitted={handleSubmitted}
          onExit={handleExit}
          onDeleted={handleExit}
        />
      ) : result ? (
        <ResultView result={result} onAgain={handleAgain} />
      ) : (
        <>
          {preview.length > 0 && (
            <div className="card">
              <div className="card-head">
                <h2>
                  <ListChecks size={16} /> 题目预览
                </h2>
                <span className="head-note">
                  {preview.length} 题 · {MODE_LABEL[previewScope]} · 可逐题删除
                </span>
                <div style={{ marginLeft: 'auto', display: 'flex', gap: 8 }}>
                  <Button
                    size="sm"
                    variant="ghost"
                    icon={<RotateCcw size={13} />}
                    onClick={() => void onGenerate()}
                    loading={generating}
                  >
                    按当前配置重出
                  </Button>
                  <Button
                    size="sm"
                    variant="primary"
                    icon={<Play size={13} />}
                    onClick={() => void startPractice()}
                    loading={starting}
                  >
                    开始练习
                  </Button>
                </div>
              </div>

              <div className="pq-list">
                {preview.map((question, index) => {
                  const open = revealed.includes(question.id)
                  return (
                    <article className="pq" key={question.id}>
                      <div className="pq-head">
                        <span className="pq-idx">{pad2(index + 1)}</span>
                        <span className="tag">{typeLabel(question.type)}</span>
                        <IconButton
                          label="从预览中移除"
                          className="pq-remove"
                          onClick={() =>
                            setPreview((prev) =>
                              prev.filter((item) => item.id !== question.id)
                            )
                          }
                        >
                          <X size={13} />
                        </IconButton>
                      </div>

                      <QuestionBody
                        question={question}
                        mode="preview"
                        reveal={open}
                      />

                      <div className="pq-foot">
                        <button className="pq-link" onClick={() => toggleReveal(question.id)}>
                          {open ? '收起答案' : '查看答案与解析'}
                        </button>
                        <span className="pq-dot">·</span>
                        <span className="pr-preview-src">
                          {question.source_chunk_ids.length} 段依据
                        </span>
                      </div>

                      {open && (
                        <div className="pq-answer">
                          <div className="pq-answer-line">
                            <span className="pq-answer-k">答案</span>
                            <span className="pq-answer-v">
                              {formatAnswer(question, question.answer)}
                            </span>
                          </div>
                          <div className="pq-answer-line">
                            <span className="pq-answer-k">解析</span>
                            <span className="pq-answer-v">
                              {question.explanation || '暂无解析'}
                            </span>
                          </div>
                        </div>
                      )}
                    </article>
                  )
                })}
              </div>
            </div>
          )}

          <div className="workbench">
            <div className="card">
              <div className="card-head">
                <h2>
                  <Target size={16} /> 出题设置
                </h2>
                <span className="head-note">
                  {loading
                    ? '读取资料中…'
                    : `${readyDocs.length} 份可用资料 · 当前「${activeKb?.name ?? '知识库'}」`}
                </span>
              </div>
              <div
                className="card-body"
                style={{ display: 'flex', flexDirection: 'column', gap: 18 }}
              >
                <div>
                  <div className="field-label" style={{ marginBottom: 8 }}>
                    出题范围
                  </div>
                  <div className="opt-list">
                    {SCOPES.map((item, index) => (
                      <button
                        key={item.key}
                        className="opt"
                        data-selected={scope === item.key}
                        onClick={() => setScope(item.key)}
                      >
                        <span className="opt-key">{String.fromCharCode(65 + index)}</span>
                        <span style={{ flex: 1, minWidth: 0 }}>
                          <span style={{ display: 'block', fontWeight: 550 }}>{item.label}</span>
                          <span style={{ display: 'block', fontSize: 12, color: 'var(--ink-3)' }}>
                            {item.hint}
                          </span>
                        </span>
                        {scope === item.key && (
                          <Check size={14} style={{ color: 'var(--amber)' }} />
                        )}
                      </button>
                    ))}
                  </div>
                </div>

                {scope === 'manual' && (
                  <div>
                    <div className="field-label" style={{ marginBottom: 8 }}>
                      选资料
                      {docIds.length > 0 && (
                        <span className="muted" style={{ marginLeft: 6, fontSize: 12 }}>
                          已选 {docIds.length} 份
                        </span>
                      )}
                    </div>
                    {readyDocs.length === 0 ? (
                      <p className="muted" style={{ fontSize: 12.5 }}>
                        还没有已就绪的资料。导入后等资料处理完再来出题。
                      </p>
                    ) : (
                      <div className="doc-pick">
                        {readyDocs.map((doc) => (
                          <button
                            key={doc.id}
                            className="doc-pick-item"
                            data-selected={docIds.includes(doc.id)}
                            onClick={() =>
                              setDocIds((prev) => toggleIn(prev, doc.id))
                            }
                          >
                            <FileText size={13} />
                            <span className="doc-pick-name">{doc.source_name}</span>
                            <span className="doc-pick-meta">{doc.chunk_count} 段</span>
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {scope === 'recent' && (
                  <div>
                    <div className="field-label" style={{ marginBottom: 8 }}>
                      导入时间
                      <span className="muted" style={{ marginLeft: 6, fontSize: 12 }}>
                        1~365 天
                      </span>
                    </div>
                    <div className="pr-inline">
                      <input
                        className="pr-days"
                        type="number"
                        min={1}
                        max={365}
                        value={days}
                        onChange={(event) => {
                          const next = Number(event.target.value)
                          if (Number.isFinite(next)) setDays(next)
                        }}
                      />
                      <span className="muted" style={{ fontSize: 12.5 }}>
                        天内导入的资料
                      </span>
                      {DAY_PRESETS.map((preset) => (
                        <button
                          key={preset}
                          className="chip"
                          data-on={days === preset}
                          onClick={() => setDays(preset)}
                        >
                          {preset} 天
                        </button>
                      ))}
                    </div>
                  </div>
                )}

                <div>
                  <div className="field-label" style={{ marginBottom: 8 }}>
                    题量
                    <span className="muted" style={{ marginLeft: 6, fontSize: 12 }}>
                      共 {total} 题（{minCount}~{maxCount}）
                    </span>
                  </div>
                  <div className="pr-inline">
                    <div className="qty">
                      <button
                        type="button"
                        aria-label="减少题量"
                        disabled={count <= minCount}
                        onClick={() => setCount((prev) => Math.max(minCount, prev - 1))}
                      >
                        −
                      </button>
                      <span>{count}</span>
                      <button
                        type="button"
                        aria-label="增加题量"
                        disabled={count >= maxCount}
                        onClick={() => setCount((prev) => Math.min(maxCount, prev + 1))}
                      >
                        +
                      </button>
                    </div>
                    {[5, 10, 15, 20].map((preset) => (
                      <button
                        key={preset}
                        className="chip"
                        data-on={count === preset}
                        onClick={() => setCount(preset)}
                      >
                        {preset} 题
                      </button>
                    ))}
                  </div>
                </div>

                <div>
                  <div className="field-label" style={{ marginBottom: 8 }}>
                    题型
                    <span className="muted" style={{ marginLeft: 6, fontSize: 12 }}>
                      可多选，至少一种
                    </span>
                  </div>
                  <div className="chip-row">
                    {(meta?.types ?? []).map((type) => (
                      <button
                        key={type}
                        className="chip"
                        title={TYPE_HINT[type]}
                        data-on={types.includes(type)}
                        onClick={() => toggleType(type)}
                      >
                        {typeLabel(type)}
                      </button>
                    ))}
                  </div>
                </div>

                {generating && (
                  <div className="pr-gen">
                    <div className="pr-gen-head">
                      <Sparkles size={14} />
                      <span>{job?.message || '正在依据资料出题…'}</span>
                      <span className="pr-gen-num">
                        {job && typeof job.done === 'number' && typeof job.total === 'number'
                          ? `${job.done}/${job.total}`
                          : ''}
                      </span>
                    </div>
                    <div className="ans-track">
                      <div className="ans-fill" style={{ width: `${progress}%` }} />
                    </div>
                    <p className="pr-gen-note">约需几十秒，生成完可以逐题删除再开始。</p>
                  </div>
                )}

                <div className="row">
                  <Button
                    variant="primary"
                    icon={<ListChecks size={14} />}
                    onClick={() => void onGenerate()}
                    loading={generating}
                    disabled={!canGenerate}
                  >
                    生成题目
                  </Button>
                  <span className="mono" style={{ fontSize: 12, color: 'var(--ink-3)' }}>
                    {scopeHint} · {count} 题
                    {types.length ? ` · ${types.map(typeLabel).join(' / ')}` : ''}
                  </span>
                </div>
              </div>
            </div>

            <div className="stack">
              <div className="card">
                <div className="card-head">
                  <h2>
                    <Timer size={15} /> 判分方式
                  </h2>
                </div>
                <div className="mini-list">
                  <div className="mini-item">
                    <span className="k">单选 / 多选 / 判断</span>
                    <span className="n">自动</span>
                  </div>
                  <div className="mini-item">
                    <span className="k">多选计分</span>
                    <span className="n">完全一致</span>
                  </div>
                  <div className="mini-item">
                    <span className="k">简答</span>
                    <span className="n">自评</span>
                  </div>
                  <div className="mini-item">
                    <span className="k">未作答 / 待自评</span>
                    <span className="n">不计错</span>
                  </div>
                  <div className="mini-item">
                    <span className="k">答错后</span>
                    <span className="n">进错题本</span>
                  </div>
                  {meta && (
                    <div className="mini-item">
                      <span className="k">本库题目 / 错题 / 到期</span>
                      <span className="n">
                        {meta.stats.questions} / {meta.stats.wrongs} / {meta.stats.due}
                      </span>
                    </div>
                  )}
                </div>
              </div>

              <div className="card">
                <div className="card-head">
                  <h2>
                    <RotateCcw size={16} /> 未完成的练习
                  </h2>
                  <span className="head-note">{history.length} 条</span>
                </div>
                {history.length === 0 ? (
                  <div className="card-body">
                    <p className="muted" style={{ fontSize: 12.5 }}>
                      没有未完成的练习。中断后会自动出现在这里，随时接着答。
                    </p>
                  </div>
                ) : (
                  <div className="session-list">
                    {history.map((item) => (
                      <div key={item.id} className="pr-history-row">
                        <button
                          className="session-item"
                          onClick={() => void resumeSession(item.id)}
                        >
                          <span className="session-main">
                            <span className="session-title">
                              {item.question_count} 题 · {MODE_LABEL[item.mode]}
                            </span>
                            <span className="session-sub">
                              {formatClock(item.started_at)}
                            </span>
                          </span>
                          <ChevronRight size={13} style={{ opacity: 0.5 }} />
                        </button>
                        <IconButton
                          label="删除这场练习"
                          className="pr-history-del"
                          onClick={() => setDeleteTarget(item)}
                        >
                          <Trash2 size={13} />
                        </IconButton>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          </div>

          {!loading && meta && readyDocs.length === 0 && (
            <div className="notice notice-warn">
              <TriangleAlert size={14} />
              <span>
                当前知识库还没有已就绪的资料，先到知识库导入，再回来出题。
              </span>
              <Button size="sm" variant="ghost" onClick={() => navigate('/library')}>
                去导入
              </Button>
            </div>
          )}
        </>
      )}

      <Modal
        open={Boolean(deleteTarget)}
        title="删除这场练习？"
        description="已保存的作答会一并删除，且无法恢复。"
        onClose={() => setDeleteTarget(null)}
        footer={
          <>
            <Button variant="ghost" onClick={() => setDeleteTarget(null)}>
              取消
            </Button>
            <Button variant="danger" onClick={() => void doDelete()} loading={deleting}>
              删除
            </Button>
          </>
        }
      />
    </section>
  )
}
