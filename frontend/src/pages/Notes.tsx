import { useCallback, useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import {
  Check,
  CheckCircle2,
  FileText,
  Pencil,
  Plus,
  RefreshCw,
  Sparkles,
  Trash2,
  TriangleAlert,
} from 'lucide-react'
import {
  ApiError,
  confirmNote,
  createNote,
  deleteNote,
  listNotes,
  type NoteItem,
  type NoteStatus,
  type NoteTemplate,
} from '../api/client'
import { useKB } from '../context/KBContext'
import DraftWizard from '../components/notes/DraftWizard'
import Button from '../components/ui/Button'
import Empty, { SkeletonList } from '../components/ui/Feedback'
import Modal from '../components/ui/Modal'
import { useToast } from '../components/ui/Toast'
import { formatRelative } from '../utils/format'
import '../styles/notes-plan-review.css'

const TEMPLATE_TEXT: Record<NoteTemplate, string> = {
  outline: '章节摘要',
  concept: '概念卡',
  code: '代码笔记',
  formula: '公式清单',
}

const STATUS_OPTIONS: Array<{ key: '' | NoteStatus; label: string }> = [
  { key: '', label: '全部' },
  { key: 'draft', label: '草稿' },
  { key: 'confirmed', label: '定稿' },
]

/** 列表里不渲染 Markdown，只把标记抹平取一段纯文本做摘要。 */
function excerpt(markdown: string, max = 150): string {
  const plain = markdown
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/\[\[chunk:[^\]]+\]\]/g, '')
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/[#>*_`[\]()!-]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
  return plain.length > max ? `${plain.slice(0, max)}…` : plain
}

export default function Notes() {
  const { current, ready } = useKB()
  const toast = useToast()
  const navigate = useNavigate()

  const kbId = current?.id
  const [notes, setNotes] = useState<NoteItem[]>([])
  const [status, setStatus] = useState<'' | NoteStatus>('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [tick, setTick] = useState(0)

  const [wizardOpen, setWizardOpen] = useState(false)
  const [createOpen, setCreateOpen] = useState(false)
  const [newTitle, setNewTitle] = useState('')
  const [creating, setCreating] = useState(false)
  const [pendingDelete, setPendingDelete] = useState<NoteItem | null>(null)
  const [busyId, setBusyId] = useState<string | null>(null)

  useEffect(() => {
    if (!ready) return
    if (!kbId) {
      setNotes([])
      setLoading(false)
      return
    }
    let alive = true
    setLoading(true)
    setError('')
    listNotes(kbId, status || undefined)
      .then((list) => {
        if (alive) setNotes(list)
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
  }, [ready, kbId, status, tick])

  const refresh = useCallback(() => setTick((t) => t + 1), [])

  const openNew = () => {
    setNewTitle('')
    setCreateOpen(true)
  }

  const onCreate = async () => {
    if (!current) return
    setCreating(true)
    try {
      const note = await createNote({
        kb_id: current.id,
        title: newTitle.trim() || '未命名笔记',
      })
      setCreateOpen(false)
      navigate(`/notes/${note.id}`)
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : '创建失败')
    } finally {
      setCreating(false)
    }
  }

  const onConfirm = async (note: NoteItem) => {
    setBusyId(note.id)
    try {
      const updated = await confirmNote(note.id)
      setNotes((prev) => prev.map((item) => (item.id === updated.id ? updated : item)))
      toast.success('已确认定稿')
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : '确认失败')
    } finally {
      setBusyId(null)
    }
  }

  const onDelete = async () => {
    if (!pendingDelete) return
    try {
      await deleteNote(pendingDelete.id)
      toast.success('笔记已删除，来源资料不受影响')
      setPendingDelete(null)
      refresh()
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : '删除失败')
    }
  }

  const counts = {
    draft: notes.filter((note) => note.status === 'draft').length,
    confirmed: notes.filter((note) => note.status === 'confirmed').length,
  }

  return (
    <section className="page">
      <header className="page-head">
        <div>
          <h1>笔记</h1>
          <p className="page-sub">
            {current ? `当前知识库：${current.name}` : '还没有可用的知识库'}
          </p>
        </div>
        <div className="page-actions">
          <Button variant="ghost" size="sm" icon={<RefreshCw size={13} />} onClick={refresh}>
            刷新
          </Button>
          {kbId && (
            <>
              <Button icon={<Plus size={14} />} onClick={openNew}>
                空白新建
              </Button>
              <Button
                variant="primary"
                icon={<Sparkles size={14} />}
                onClick={() => setWizardOpen(true)}
              >
                从资料起草
              </Button>
            </>
          )}
        </div>
      </header>

      {!ready ? (
        <SkeletonList rows={4} />
      ) : !kbId ? (
        <div className="card">
          <Empty
            icon={<FileText size={22} />}
            title="还没有知识库"
            description="笔记归属到知识库，先建一个并导入资料。"
          >
            <Link to="/library" className="btn btn-primary">
              去知识库
            </Link>
          </Empty>
        </div>
      ) : (
        <>
          <div className="kb-toolbar note-toolbar">
            <div className="note-toolbar-right">
              <div className="seg seg-sm">
                {STATUS_OPTIONS.map((option) => (
                  <button
                    key={option.key || 'all'}
                    data-active={status === option.key}
                    onClick={() => setStatus(option.key)}
                  >
                    {option.label}
                  </button>
                ))}
              </div>
            </div>
          </div>

          {error && (
            <div className="notice notice-warn">
              <TriangleAlert />
              <span>{error}</span>
            </div>
          )}

          <div className="card note-list-card">
            <div className="card-head">
              <h2>
                <FileText size={16} /> 共 {notes.length} 篇
              </h2>
              <span className="head-note">
                草稿 {counts.draft} · 定稿 {counts.confirmed}
              </span>
            </div>

            {loading ? (
              <SkeletonList rows={4} />
            ) : notes.length === 0 ? (
              <Empty
                icon={<Sparkles size={20} />}
                title={status ? '该状态下还没有笔记' : '还没有笔记'}
                description={
                  status ? '换个筛选看看。' : '让模型从资料起草，或者从空白页开始。'
                }
              >
                <Button
                  variant="primary"
                  icon={<Sparkles size={13} />}
                  onClick={() => setWizardOpen(true)}
                >
                  从资料起草
                </Button>
                <Button icon={<Plus size={13} />} onClick={openNew}>
                  空白新建
                </Button>
              </Empty>
            ) : (
              <ul className="note-list">
                {notes.map((note) => {
                  const summary = excerpt(note.markdown)
                  return (
                    <li
                      key={note.id}
                      className="note-row"
                      onClick={() => navigate(`/notes/${note.id}`)}
                    >
                      <div className="note-row-main">
                        <div className="note-row-title">
                          <span className="note-title-text">{note.title || '未命名笔记'}</span>
                          {note.status === 'confirmed' ? (
                            <span className="tag tag-ok">
                              <CheckCircle2 size={10} /> 定稿
                            </span>
                          ) : (
                            <span className="tag tag-warn">草稿</span>
                          )}
                          {note.template && (
                            <span className="tag tag-plain">{TEMPLATE_TEXT[note.template]}</span>
                          )}
                        </div>
                        <p className="note-row-excerpt">{summary || '（还没有正文）'}</p>
                        <div className="note-row-meta">
                          {note.sources.length > 0 && (
                            <span className="note-src">来源 {note.sources.length} 条</span>
                          )}
                          {note.ai_model && <span className="mono">{note.ai_model}</span>}
                        </div>
                      </div>
                      <div className="note-row-side">
                        <span className="muted mono">{formatRelative(note.updated_at)}</span>
                        <div className="note-row-ops">
                          <button
                            aria-label="打开"
                            onClick={(e) => {
                              e.stopPropagation()
                              navigate(`/notes/${note.id}`)
                            }}
                          >
                            <Pencil size={12} />
                          </button>
                          {note.status === 'draft' && (
                            <button
                              aria-label="确认定稿"
                              disabled={busyId === note.id}
                              onClick={(e) => {
                                e.stopPropagation()
                                void onConfirm(note)
                              }}
                            >
                              <Check size={12} />
                            </button>
                          )}
                          <button
                            aria-label="删除"
                            onClick={(e) => {
                              e.stopPropagation()
                              setPendingDelete(note)
                            }}
                          >
                            <Trash2 size={12} />
                          </button>
                        </div>
                      </div>
                    </li>
                  )
                })}
              </ul>
            )}
          </div>
        </>
      )}

      {kbId && (
        <DraftWizard
          open={wizardOpen}
          kbId={kbId}
          onClose={() => setWizardOpen(false)}
          onDone={(noteId) => {
            setWizardOpen(false)
            navigate(`/notes/${noteId}`)
          }}
        />
      )}

      <Modal
        open={createOpen}
        title="新建空白笔记"
        description={current ? `将归属到「${current.name}」。` : undefined}
        onClose={() => setCreateOpen(false)}
        footer={
          <>
            <Button variant="ghost" onClick={() => setCreateOpen(false)}>
              取消
            </Button>
            <Button variant="primary" loading={creating} onClick={onCreate}>
              创建并编辑
            </Button>
          </>
        }
      >
        <label className="field">
          <span className="field-label">标题</span>
          <input
            className="input"
            value={newTitle}
            onChange={(e) => setNewTitle(e.target.value)}
            placeholder="例如：红黑树的插入与删除"
            autoFocus
            onKeyDown={(e) => {
              if (e.key === 'Enter') void onCreate()
            }}
          />
        </label>
      </Modal>

      <Modal
        open={Boolean(pendingDelete)}
        title="删除这篇笔记？"
        description="笔记会被删除，但它引用的资料不受影响。"
        onClose={() => setPendingDelete(null)}
        footer={
          <>
            <Button variant="ghost" onClick={() => setPendingDelete(null)}>
              取消
            </Button>
            <Button variant="danger" onClick={onDelete}>
              删除
            </Button>
          </>
        }
      />
    </section>
  )
}
