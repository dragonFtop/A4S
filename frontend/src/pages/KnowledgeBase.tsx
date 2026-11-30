import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertCircle,
  BookOpen,
  CheckCircle2,
  FileText,
  Info,
  Layers,
  Pencil,
  Plug,
  Plus,
  RefreshCw,
  RotateCcw,
  Trash2,
  TriangleAlert,
  Type,
  Upload,
} from 'lucide-react'
import {
  apiUrl,
  archiveKb,
  createKb,
  deleteDocument,
  deleteKb,
  getIndexStatus,
  listChunks,
  listDocuments,
  listModels,
  pasteDocument,
  rebuildKb,
  retryDocument,
  testKbConnection,
  updateKb,
  type ChunkItem,
  type DocumentItem,
  type ModelProfile,
  type RebuildJob,
  type TestResult,
} from '../api/client'
import { useKB } from '../context/KBContext'
import UploadPanel from '../components/kb/UploadPanel'
import Button from '../components/ui/Button'
import HelpTip from '../components/ui/HelpTip'
import Empty, { SkeletonList, Spinner } from '../components/ui/Feedback'
import Field from '../components/ui/Field'
import Modal from '../components/ui/Modal'
import { useToast } from '../components/ui/Toast'
import { formatBytes, formatRelative } from '../utils/format'
import '../styles/kb-page.css'

const STATUS_TEXT: Record<string, string> = {
  parsing: '解析中',
  ready: '已就绪',
  failed: '解析失败',
}

const KB_STATUS: Record<string, string> = {
  ready: '就绪',
  rebuilding: '重建中',
}

const JOB_TEXT: Record<RebuildJob['state'], string> = {
  idle: '空闲',
  running: '正在重建索引',
  done: '索引已更新',
  failed: '索引重建失败',
}

const FILTERS = [
  { value: '', label: '全部' },
  { value: 'parsing', label: '解析中' },
  { value: 'ready', label: '就绪' },
  { value: 'failed', label: '失败' },
] as const

type Filter = (typeof FILTERS)[number]['value']

const DEFAULT_FORM = {
  name: '',
  description: '',
  embedding_provider: 'local',
  embedding_model: 'BAAI/bge-base-zh-v1.5',
  dim: 768,
}

function truncate(text: string, max = 400): string {
  return text.length > max ? `${text.slice(0, max)}…` : text
}

export default function KnowledgeBase() {
  const { kbs, current, ready, switchTo, refresh } = useKB()
  const toast = useToast()
  const kbId = current?.id ?? ''

  /* ---------- 资料列表 ---------- */
  const [filter, setFilter] = useState<Filter>('')
  const [docs, setDocs] = useState<DocumentItem[]>([])
  const [docsLoading, setDocsLoading] = useState(false)
  const [docsError, setDocsError] = useState('')

  useEffect(() => {
    if (!kbId) {
      setDocs([])
      setDocsError('')
      setDocsLoading(false)
      return
    }
    let alive = true
    setDocsLoading(true)
    setDocsError('')
    listDocuments(kbId, filter || undefined)
      .then((list) => {
        if (alive) setDocs(list)
      })
      .catch((e: Error) => {
        if (alive) setDocsError(e.message)
      })
      .finally(() => {
        if (alive) setDocsLoading(false)
      })
    return () => {
      alive = false
    }
  }, [kbId, filter])

  const reloadDocs = useCallback(async () => {
    if (!kbId) return
    try {
      const list = await listDocuments(kbId, filter || undefined)
      setDocs(list)
      setDocsError('')
    } catch (e) {
      setDocsError((e as Error).message)
    }
  }, [kbId, filter])

  // 有资料在解析时每 2 秒拉一次，全部就绪 / 失败后自动停
  useEffect(() => {
    if (!docs.some((doc) => doc.status === 'parsing')) return
    const timer = window.setTimeout(() => {
      void reloadDocs()
    }, 2000)
    return () => window.clearTimeout(timer)
  }, [docs, reloadDocs])

  // 同名资料按返回顺序编号 #1 / #2…
  const numberedDocs = useMemo(() => {
    const totals = new Map<string, number>()
    docs.forEach((doc) => totals.set(doc.source_name, (totals.get(doc.source_name) ?? 0) + 1))
    const seen = new Map<string, number>()
    return docs.map((doc) => {
      const index = (seen.get(doc.source_name) ?? 0) + 1
      seen.set(doc.source_name, index)
      const duplicated = (totals.get(doc.source_name) ?? 0) > 1
      return { ...doc, label: duplicated ? `${doc.source_name} #${index}` : doc.source_name }
    })
  }, [docs])

  /* ---------- 新建 / 改名 ---------- */
  const [createOpen, setCreateOpen] = useState(false)
  const [form, setForm] = useState(DEFAULT_FORM)
  const [creating, setCreating] = useState(false)
  /** 设置页测试通过的嵌入模型；有可用模型时优先按模型建库 */
  const [embeddingModels, setEmbeddingModels] = useState<ModelProfile[]>([])
  const [embeddingModelId, setEmbeddingModelId] = useState('')

  const applyEmbeddingModel = (id: string, pool = embeddingModels) => {
    setEmbeddingModelId(id)
    const picked = pool.find((item) => item.id === id)
    if (picked) {
      setForm((prev) => ({
        ...prev,
        embedding_provider: picked.provider,
        embedding_model: picked.model,
        dim: picked.dim ?? prev.dim,
      }))
    }
  }

  const openCreate = () => {
    setForm(DEFAULT_FORM)
    setEmbeddingModelId('')
    setCreateOpen(true)
    listModels('embedding')
      .then((res) => {
        const usable = res.embedding.filter((item) => item.status === 'ok')
        setEmbeddingModels(usable)
        const pick =
          usable.find((item) => item.is_default) ??
          usable.find((item) => item.id === res.default_embedding_id) ??
          usable[0]
        if (pick) applyEmbeddingModel(pick.id, usable)
      })
      .catch(() => setEmbeddingModels([]))
  }

  const onCreate = async () => {
    const name = form.name.trim()
    if (!name) {
      toast.error('请填写知识库名称')
      return
    }
    if (!form.embedding_model.trim()) {
      toast.error('请选择或填写嵌入模型')
      return
    }
    setCreating(true)
    try {
      const kb = await createKb({
        name,
        description: form.description.trim(),
        embedding_provider: form.embedding_provider,
        embedding_model: form.embedding_model.trim(),
        dim: form.dim,
      })
      toast.success(`已创建「${kb.name}」`)
      setCreateOpen(false)
      setForm(DEFAULT_FORM)
      await refresh()
      switchTo(kb.id)
    } catch (e) {
      toast.error((e as Error).message)
    } finally {
      setCreating(false)
    }
  }

  const [renameOpen, setRenameOpen] = useState(false)
  const [renameName, setRenameName] = useState('')
  const [renaming, setRenaming] = useState(false)

  const openRename = () => {
    if (!current) return
    setRenameName(current.name)
    setRenameOpen(true)
  }

  const onRename = async () => {
    if (!current) return
    const name = renameName.trim()
    if (!name) {
      toast.error('名称不能为空')
      return
    }
    setRenaming(true)
    try {
      await updateKb(current.id, { name })
      toast.success('已重命名')
      setRenameOpen(false)
      await refresh()
    } catch (e) {
      toast.error((e as Error).message)
    } finally {
      setRenaming(false)
    }
  }

  /* ---------- 归档 / 删除 KB ---------- */
  const onArchive = async () => {
    if (!current) return
    if (
      !window.confirm(
        `归档「${current.name}」？归档后不再出现在列表与切换器中，资料与错题记录仍保留。`,
      )
    ) {
      return
    }
    try {
      await archiveKb(current.id)
      toast.success('已归档知识库')
      await refresh()
    } catch (e) {
      toast.error((e as Error).message)
    }
  }

  const onDeleteKb = async () => {
    if (!current) return
    if (
      !window.confirm(
        `删除「${current.name}」会同时删除 ${current.document_count} 份资料与 ${current.chunk_count} 段内容，无法恢复。\n` +
          '关联错题与资料的关联会被移除，但错题快照保留。确定删除？',
      )
    ) {
      return
    }
    try {
      const result = await deleteKb(current.id)
      toast.success(
        `已删除知识库（${result.documents} 份资料、${result.chunks} 段内容）`,
      )
      await refresh()
    } catch (e) {
      toast.error((e as Error).message)
    }
  }

  /* ---------- 重建索引 ---------- */
  const [job, setJob] = useState<RebuildJob | null>(null)
  const [rebuilding, setRebuilding] = useState(false)
  const [test, setTest] = useState<TestResult | null>(null)
  const [testing, setTesting] = useState(false)
  const pollRef = useRef<number | null>(null)

  const stopPoll = useCallback(() => {
    if (pollRef.current !== null) {
      window.clearInterval(pollRef.current)
      pollRef.current = null
    }
  }, [])

  useEffect(() => {
    return () => stopPoll()
  }, [stopPoll])

  // 切换知识库时清掉上一库的进度与测试结果
  useEffect(() => {
    stopPoll()
    setJob(null)
    setRebuilding(false)
    setTest(null)
  }, [kbId, stopPoll])

  const onRebuild = async () => {
    if (!current) return
    const target = current.id
    try {
      const started = await rebuildKb(target)
      setJob(started)
      setRebuilding(true)
      stopPoll()
      pollRef.current = window.setInterval(() => {
        getIndexStatus(target)
          .then((status) => {
            setJob(status.job)
            if (status.job.state === 'done' || status.job.state === 'failed') {
              stopPoll()
              setRebuilding(false)
              if (status.job.state === 'done') {
                toast.success('索引重建完成')
              } else {
                toast.error(`索引重建失败：${status.job.message || '未知错误'}`)
              }
              void refresh()
              void reloadDocs()
            }
          })
          .catch((e: Error) => {
            stopPoll()
            setRebuilding(false)
            toast.error(e.message)
          })
      }, 1500)
    } catch (e) {
      toast.error((e as Error).message)
    }
  }

  /* ---------- 测试连接 ---------- */
  const onTest = async () => {
    if (!current) return
    setTesting(true)
    setTest(null)
    try {
      setTest(await testKbConnection(current.id))
    } catch (e) {
      toast.error((e as Error).message)
    } finally {
      setTesting(false)
    }
  }

  /* ---------- 上传 / 粘贴 ---------- */
  const [uploadOpen, setUploadOpen] = useState(false)
  const [pasteOpen, setPasteOpen] = useState(false)
  const [pasteTitle, setPasteTitle] = useState('')
  const [pasteText, setPasteText] = useState('')
  const [pasting, setPasting] = useState(false)

  const openPaste = () => {
    setPasteTitle('')
    setPasteText('')
    setPasteOpen(true)
  }

  const onPaste = async () => {
    if (!current) return
    const title = pasteTitle.trim()
    if (!title) {
      toast.error('请填写标题')
      return
    }
    if (!pasteText.trim()) {
      toast.error('正文不能为空')
      return
    }
    setPasting(true)
    try {
      const item = await pasteDocument({ kb_id: current.id, title, text: pasteText })
      if (item.status === 'skipped') {
        toast.warn(`同内容资料已存在：${item.existing?.source_name ?? '已有资料'}`)
      } else {
        toast.success('已提交，正在后台解析')
      }
      setPasteOpen(false)
      setPasteTitle('')
      setPasteText('')
      await reloadDocs()
      await refresh()
    } catch (e) {
      toast.error((e as Error).message)
    } finally {
      setPasting(false)
    }
  }

  /* ---------- 删除资料 / 重试 ---------- */
  const [docToDelete, setDocToDelete] = useState<DocumentItem | null>(null)
  const [deletingDoc, setDeletingDoc] = useState(false)

  const onConfirmDeleteDoc = async () => {
    if (!docToDelete) return
    setDeletingDoc(true)
    try {
      const result = await deleteDocument(docToDelete.id)
      toast.success(
        `已删除，清理 ${result.chunks} 段内容；影响 ${result.affected_wrong_answers} 道错题（快照保留）`,
      )
      setDocToDelete(null)
      await reloadDocs()
      await refresh()
    } catch (e) {
      toast.error((e as Error).message)
    } finally {
      setDeletingDoc(false)
    }
  }

  const [retrying, setRetrying] = useState<string | null>(null)

  const onRetry = async (doc: DocumentItem) => {
    setRetrying(doc.id)
    try {
      await retryDocument(doc.id)
      toast.success('已重新提交解析')
      await reloadDocs()
    } catch (e) {
      toast.error((e as Error).message)
    } finally {
      setRetrying(null)
    }
  }

  /* ---------- 分块预览 ---------- */
  const [chunkDoc, setChunkDoc] = useState<DocumentItem | null>(null)
  const [chunks, setChunks] = useState<ChunkItem[] | null>(null)
  const [chunksLoading, setChunksLoading] = useState(false)
  const [chunksError, setChunksError] = useState('')

  const openChunks = (doc: DocumentItem) => {
    setChunkDoc(doc)
    setChunks(null)
    setChunksError('')
    setChunksLoading(true)
    listChunks(doc.id)
      .then(setChunks)
      .catch((e: Error) => setChunksError(e.message))
      .finally(() => setChunksLoading(false))
  }

  const closeChunks = () => {
    setChunkDoc(null)
    setChunks(null)
    setChunksError('')
  }

  /* ---------- 配置信息查看 ---------- */
  const [configOpen, setConfigOpen] = useState(false)

  const jobPercent = job && job.total > 0 ? Math.min(100, Math.round((job.done / job.total) * 100)) : 0

  return (
    <section className="page kb-page">
      <header className="page-head">
        <div>
          <h1>知识库</h1>
          <p className="page-sub">
            把同一门课的资料放在一起，问答和出题都会从里面找依据。
            <HelpTip>
              每个知识库单独保存资料、检索索引和相关度标准（也就是嵌入、索引、阈值），互不干扰。
            </HelpTip>
          </p>
        </div>
        <div className="page-actions">
          <Button
            variant="ghost"
            size="sm"
            icon={<RefreshCw size={13} />}
            onClick={() => {
              void refresh()
              void reloadDocs()
            }}
          >
            刷新
          </Button>
          <Button
            variant="primary"
            icon={<Plus size={14} />}
            onClick={openCreate}
          >
            新建知识库
          </Button>
        </div>
      </header>

      {!ready ? (
        <Spinner text="正在加载知识库…" />
      ) : !current ? (
        <div className="kb-empty-main">
          <Empty
            icon={<BookOpen size={22} />}
            title="还没有知识库"
            description="新建一个知识库，再导入 PDF、Word、Markdown 或粘贴文本。"
          >
            <Button
              variant="primary"
              onClick={openCreate}
            >
              新建知识库
            </Button>
          </Empty>
        </div>
      ) : (
        <div className="kb-shell">
          <aside className="kb-side" aria-label="知识库列表">
            <div className="kb-side-head">
              <span>知识库</span>
              <button
                className="kb-side-add"
                onClick={openCreate}
                aria-label="新建知识库"
              >
                <Plus size={13} />
              </button>
            </div>
            {kbs.map((kb) => (
              <button
                key={kb.id}
                className={`kb-topic${kb.id === current.id ? ' is-active' : ''}`}
                onClick={() => {
                  if (kb.id !== current.id) switchTo(kb.id)
                }}
              >
                <i
                  className="dot"
                  style={{ background: kb.status === 'rebuilding' ? 'var(--amber)' : 'var(--line-2)' }}
                />
                <span className="kb-topic-name">{kb.name}</span>
                <span className="kb-topic-count">{kb.document_count}</span>
              </button>
            ))}
          </aside>

          <div className="kb-main">
            <section className="card kb-detail">
              <div className="card-head">
                <h2>
                  <BookOpen size={15} />
                  {current.name}
                </h2>
                <span className="spacer" />
                <div className="row">
                  <Button
                    size="sm"
                    variant="ghost"
                    icon={<Pencil size={13} />}
                    onClick={openRename}
                  >
                    改名
                  </Button>
                  <Button size="sm" variant="ghost" onClick={onArchive}>
                    归档
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    icon={<Trash2 size={13} />}
                    onClick={onDeleteKb}
                  >
                    删除
                  </Button>
                </div>
              </div>
              <div className="card-body">
                {current.description && (
                  <p className="kb-detail-desc">{current.description}</p>
                )}
                <div className="kb-meta">
                  <span className="kb-badge">{current.document_count} 份资料</span>
                  <span className="kb-badge">{current.chunk_count} 段内容</span>
                </div>

                <div className="kb-detail-actions">
                  <Button
                    size="sm"
                    variant="ghost"
                    icon={<Info size={13} />}
                    onClick={() => setConfigOpen(true)}
                  >
                    配置信息
                  </Button>
                </div>
              </div>
            </section>

            <div className="kb-list">
              <div className="kb-bar">
                <div className="chip-row">
                  {FILTERS.map((item) => (
                    <button
                      key={item.value}
                      type="button"
                      className={`chip chip-sm${filter === item.value ? ' is-on' : ''}`}
                      onClick={() => setFilter(item.value)}
                    >
                      {item.label}
                    </button>
                  ))}
                </div>
                <div className="row" style={{ marginLeft: 'auto' }}>
                  <Button
                    size="sm"
                    variant="ghost"
                    icon={<Type size={13} />}
                    onClick={openPaste}
                  >
                    粘贴文本
                  </Button>
                  <Button
                    size="sm"
                    variant="primary"
                    icon={<Upload size={13} />}
                    onClick={() => setUploadOpen(true)}
                  >
                    导入资料
                  </Button>
                </div>
              </div>

              <div className="kb-list-head">
                <h2>资料</h2>
                <span className="kb-list-note">{docs.length} 份 · 按导入时间倒序</span>
              </div>

              {docsError && (
                <div className="notice notice-warn">
                  <TriangleAlert />
                  <span>无法加载资料：{docsError}</span>
                </div>
              )}

              {docsLoading && docs.length === 0 ? (
                <SkeletonList rows={5} />
              ) : numberedDocs.length === 0 ? (
                <Empty
                  icon={<FileText size={22} />}
                  title={filter ? '该状态下没有资料' : '这个知识库还没有资料'}
                  description={
                    filter
                      ? '换一个状态筛选，或导入新的资料。'
                      : '支持 PDF / Word / Markdown / TXT / PPTX，也可以直接粘贴文本。'
                  }
                >
                  <Button variant="primary" size="sm" onClick={() => setUploadOpen(true)}>
                    导入资料
                  </Button>
                </Empty>
              ) : (
                <div>
                  {numberedDocs.map((doc) => {
                    const failed = doc.status === 'failed'
                    return (
                      <div key={doc.id} className="kb-row">
                        <span className={`kb-row-ext${failed ? ' is-fail' : ''}`}>
                          {doc.source_type.replace('.', '').toUpperCase() || 'TXT'}
                        </span>
                        <span className="kb-row-main">
                          <span className="kb-row-title">{doc.label}</span>
                          <span className="kb-row-meta">
                            <span>{formatBytes(doc.size)}</span>
                            <span>{doc.chunk_count} 段内容</span>
                            <span>{formatRelative(doc.created_at)}</span>
                          </span>
                          {failed && doc.error && (
                            <span className="kb-row-error">{doc.error}</span>
                          )}
                        </span>
                        <span
                          className={`kb-row-state${
                            failed ? ' is-fail' : doc.status === 'ready' ? '' : ' is-busy'
                          }`}
                        >
                          {STATUS_TEXT[doc.status] ?? doc.status}
                        </span>
                        <span className="kb-row-ops">
                          <button
                            className="row-action"
                            title="内容预览"
                            aria-label="内容预览"
                            onClick={() => openChunks(doc)}
                          >
                            <Layers size={13} />
                          </button>
                          {failed && (
                            <button
                              className="row-action"
                              title="重新解析"
                              aria-label="重新解析"
                              disabled={retrying === doc.id}
                              onClick={() => void onRetry(doc)}
                            >
                              <RotateCcw size={13} />
                            </button>
                          )}
                          <button
                            className="row-action"
                            title="删除资料"
                            aria-label="删除资料"
                            onClick={() => setDocToDelete(doc)}
                          >
                            <Trash2 size={13} />
                          </button>
                        </span>
                      </div>
                    )
                  })}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      <UploadPanel
        open={uploadOpen}
        kbId={kbId}
        onClose={() => setUploadOpen(false)}
        onUploaded={() => {
          void reloadDocs()
          void refresh()
        }}
      />

      <Modal
        open={createOpen}
        title="新建知识库"
        description="建好后一般不用改；以后想换检索模型，重建一次索引即可。"
        onClose={() => setCreateOpen(false)}
        footer={
          <>
            <Button variant="ghost" onClick={() => setCreateOpen(false)} disabled={creating}>
              取消
            </Button>
            <Button variant="primary" loading={creating} onClick={onCreate}>
              创建
            </Button>
          </>
        }
      >
        <Field label="名称" required hint="同名不冲突，建议按用途区分">
          <input
            className="input"
            value={form.name}
            autoFocus
            maxLength={64}
            onChange={(e) => setForm({ ...form, name: e.target.value })}
            onKeyDown={(e) => e.key === 'Enter' && onCreate()}
            placeholder="例如：密码学"
          />
        </Field>
        <Field label="描述">
          <input
            className="input"
            value={form.description}
            onChange={(e) => setForm({ ...form, description: e.target.value })}
            placeholder="这个库放什么资料（可选）"
          />
        </Field>
        {embeddingModels.length > 0 ? (
          <Field
            label="资料检索模型"
            required
            hint="来自「设置 → 模型管理」里测试通过的模型"
          >
            <select
              className="input"
              value={embeddingModelId}
              onChange={(e) => applyEmbeddingModel(e.target.value)}
            >
              {embeddingModels.map((model) => (
                <option key={model.id} value={model.id}>
                  {model.name} · {model.model}
                  {model.is_default ? '（默认）' : ''}
                </option>
              ))}
            </select>
          </Field>
        ) : (
          <>
            <div className="kb-create-grid">
              <Field label="运行位置" required hint="本地不联网，云端需要地址与密钥">
                <select
                  className="input"
                  value={form.embedding_provider}
                  onChange={(e) => setForm({ ...form, embedding_provider: e.target.value })}
                >
                  <option value="local">本地（不联网）</option>
                  <option value="cloud">云端（需要联网）</option>
                </select>
              </Field>
              <Field label="数字指纹长度" required hint="选模型后会自动带出，不确定就别改">
                <select
                  className="input"
                  value={form.dim}
                  onChange={(e) => setForm({ ...form, dim: Number(e.target.value) })}
                >
                  {[512, 768, 1024].map((dim) => (
                    <option key={dim} value={dim}>
                      {dim}
                    </option>
                  ))}
                </select>
              </Field>
            </div>
            <Field label="资料检索模型" required hint="例如 BAAI/bge-base-zh-v1.5">
              <input
                className="input"
                value={form.embedding_model}
                maxLength={128}
                onChange={(e) => setForm({ ...form, embedding_model: e.target.value })}
              />
            </Field>
            <div className="notice notice-warn">
              <TriangleAlert />
              <span>
                还没有测试通过的检索模型。可以先去「设置 → 模型管理」添加并测试，也可以直接手填。
              </span>
            </div>
          </>
        )}
        {form.embedding_provider === 'cloud' && embeddingModels.length === 0 && (
          <div className="notice notice-warn">
            <TriangleAlert />
            <span>
              云端模型需要在「设置 → 默认嵌入」里填好服务地址和访问密钥，保存后再重建索引。
            </span>
          </div>
        )}
      </Modal>

      <Modal
        open={renameOpen}
        title="重命名知识库"
        onClose={() => setRenameOpen(false)}
        footer={
          <>
            <Button variant="ghost" onClick={() => setRenameOpen(false)} disabled={renaming}>
              取消
            </Button>
            <Button variant="primary" loading={renaming} onClick={onRename} disabled={!renameName.trim()}>
              保存
            </Button>
          </>
        }
      >
        <Field label="名称" required>
          <input
            className="input"
            value={renameName}
            autoFocus
            maxLength={64}
            onChange={(e) => setRenameName(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && onRename()}
          />
        </Field>
      </Modal>

      <Modal
        open={pasteOpen}
        title="粘贴文本"
        description="保存后会在后台切分并建立索引，稍等一会儿就能参与检索。"
        onClose={() => setPasteOpen(false)}
        footer={
          <>
            <Button variant="ghost" onClick={() => setPasteOpen(false)} disabled={pasting}>
              取消
            </Button>
            <Button variant="primary" loading={pasting} onClick={onPaste}>
              保存
            </Button>
          </>
        }
      >
        <Field label="标题" required hint="用作资料名">
          <input
            className="input"
            value={pasteTitle}
            autoFocus
            maxLength={255}
            onChange={(e) => setPasteTitle(e.target.value)}
            placeholder="例如：第三章 虚拟内存"
          />
        </Field>
        <Field label="正文" required hint={`${pasteText.length} / 100000 字符`}>
          <textarea
            className="input textarea"
            rows={10}
            maxLength={100000}
            value={pasteText}
            onChange={(e) => setPasteText(e.target.value)}
            placeholder="把课件文字、网页正文或自己的整理粘贴进来…"
          />
        </Field>
      </Modal>

      <Modal
        open={Boolean(docToDelete)}
        title="删除资料"
        onClose={() => setDocToDelete(null)}
        footer={
          <>
            <Button variant="ghost" onClick={() => setDocToDelete(null)} disabled={deletingDoc}>
              取消
            </Button>
            <Button variant="danger" loading={deletingDoc} onClick={onConfirmDeleteDoc}>
              删除
            </Button>
          </>
        }
      >
        <p className="modal-text">
          「{docToDelete?.source_name}」及其 {docToDelete?.chunk_count ?? 0} 段内容会被一并删除，
          问答与出题将不再引用它。关联错题与资料的关联会同时移除，但错题快照保留。此操作不可撤销。
        </p>
      </Modal>

      <Modal
        wide
        open={Boolean(chunkDoc)}
        title={chunkDoc ? `内容预览 · ${chunkDoc.source_name}` : '内容预览'}
        onClose={closeChunks}
        footer={
          <Button variant="ghost" onClick={closeChunks}>
            关闭
          </Button>
        }
      >
        {chunksLoading ? (
          <Spinner text="加载内容…" />
        ) : chunksError ? (
          <div className="notice notice-warn">
            <TriangleAlert />
            <span>无法加载内容：{chunksError}</span>
          </div>
        ) : !chunks || chunks.length === 0 ? (
          <Empty title="还没有切分内容" description="这份资料还没有切分完成，可能仍在解析。" />
        ) : (
          <div className="chunk-list">
            {chunks.map((chunk) => (
              <div key={chunk.id} className="chunk-item">
                <div className="chunk-head">
                  <span>#{chunk.chunk_index + 1}</span>
                  {chunk.heading_path && <span>{chunk.heading_path}</span>}
                  {chunk.page !== null && <span>P{chunk.page}</span>}
                  <span>{chunk.char_end - chunk.char_start} 字</span>
                </div>
                <p className="chunk-content">{truncate(chunk.content)}</p>
                {chunk.images?.length > 0 && (
                  <div className="chunk-images">
                    {chunk.images.map((img) => (
                      <a
                        key={img.img_id}
                        className="chunk-image"
                        href={apiUrl(`/documents/images/${img.img_id}`)}
                        target="_blank"
                        rel="noreferrer"
                        title="点击查看原图"
                      >
                        <img src={apiUrl(`/documents/images/${img.img_id}`)} alt="课件图示" loading="lazy" />
                      </a>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </Modal>

      <Modal
        wide
        open={configOpen}
        title={current ? `「${current.name}」配置信息` : '知识库配置信息'}
        description="这些是建库时定下的参数，一般不用改。"
        onClose={() => setConfigOpen(false)}
        footer={
          <Button variant="ghost" onClick={() => setConfigOpen(false)}>
            关闭
          </Button>
        }
      >
        {current && (
          <>
            <div className="kb-config-actions">
              <Button
                size="sm"
                icon={<RefreshCw size={13} />}
                loading={rebuilding}
                disabled={rebuilding}
                onClick={onRebuild}
              >
                {rebuilding ? '重建中…' : '重建索引'}
              </Button>
              <Button
                size="sm"
                icon={<Plug size={13} />}
                loading={testing}
                onClick={onTest}
              >
                测试连接
              </Button>
            </div>

            {job && job.state !== 'idle' && (
              <div
                className="index-status"
                data-state={job.state === 'failed' ? 'warn' : undefined}
              >
                <div className="index-status-head">
                  <strong>{JOB_TEXT[job.state]}</strong>
                  <span className="muted">
                    {job.done} / {job.total}
                  </span>
                </div>
                {job.state === 'running' && (
                  <div className="index-progress">
                    <div className="index-progress-bar">
                      <span style={{ width: `${jobPercent}%` }} />
                    </div>
                    <span className="muted">{jobPercent}%</span>
                  </div>
                )}
                {job.message && (
                  <p className="index-job-msg" data-failed={job.state === 'failed'}>
                    {job.message}
                  </p>
                )}
              </div>
            )}

            {test && (
              <div className={`notice ${test.ok ? 'notice-ok' : 'notice-warn'}`}>
                {test.ok ? <CheckCircle2 /> : <AlertCircle />}
                <span>
                  {test.ok ? '连接成功' : '连接失败'}
                  {typeof test.dim === 'number' ? ` · 实测长度 ${test.dim}` : ''}
                  {` · ${test.message}`}
                </span>
              </div>
            )}

            <dl className="kb-config-list">
            <div>
              <dt>知识库 ID</dt>
              <dd className="mono">{current.id}</dd>
            </div>
            <div>
              <dt>名称</dt>
              <dd>{current.name}</dd>
            </div>
            <div>
              <dt>描述</dt>
              <dd>{current.description || '（未填写）'}</dd>
            </div>
            <div>
              <dt>模型运行位置</dt>
              <dd className="mono">{current.embedding_provider}</dd>
            </div>
            <div>
              <dt>资料检索模型</dt>
              <dd className="mono">{current.embedding_model}</dd>
            </div>
            <div>
              <dt>数字指纹长度</dt>
              <dd className="mono">{current.dim}</dd>
            </div>
            <div>
              <dt>相似度算法</dt>
              <dd className="mono">{current.metric}</dd>
            </div>
            <div>
              <dt>统一尺度</dt>
              <dd>{current.normalized ? '是' : '否'}</dd>
            </div>
            <div>
              <dt>相关度门槛</dt>
              <dd className="mono">{current.threshold}</dd>
            </div>
            <div>
              <dt>门槛来源</dt>
              <dd className="mono">
                {Object.keys(current.threshold_meta ?? {}).length
                  ? JSON.stringify(current.threshold_meta)
                  : '（未标定）'}
              </dd>
            </div>
            <div>
              <dt>状态</dt>
              <dd>{KB_STATUS[current.status] ?? current.status}</dd>
            </div>
            <div>
              <dt>索引位置</dt>
              <dd className="mono">{current.index_table || '（未建立）'}</dd>
            </div>
            <div>
              <dt>索引版本</dt>
              <dd className="mono">{current.index_build_id || '（无）'}</dd>
            </div>
            <div>
              <dt>资料 / 内容段</dt>
              <dd>
                {current.document_count} 份 · {current.chunk_count} 段
              </dd>
            </div>
            <div>
              <dt>创建时间</dt>
              <dd className="mono">{current.created_at}</dd>
            </div>
            <div>
              <dt>归档时间</dt>
              <dd className="mono">{current.archived_at ?? '（未归档）'}</dd>
            </div>
          </dl>
          </>
        )}
      </Modal>
    </section>
  )
}
