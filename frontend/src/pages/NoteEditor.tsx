import { useCallback, useEffect, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import {
  ArrowLeft,
  Check,
  CheckCircle2,
  Code2,
  Columns2,
  Eye,
  FileText,
  RefreshCw,
  Save,
  Trash2,
  TriangleAlert,
} from 'lucide-react'
import {
  ApiError,
  confirmNote,
  deleteNote,
  getNote,
  updateNote,
  type NoteItem,
  type NoteSourceItem,
  type NoteTemplate,
} from '../api/client'
import MarkdownView from '../components/notes/MarkdownView'
import Button from '../components/ui/Button'
import Empty, { Spinner } from '../components/ui/Feedback'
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

type View = 'source' | 'split' | 'preview'

function sourceIndexOf(sources: NoteSourceItem[], chunkId: string): number {
  const i = sources.findIndex((source) => source.chunk_id === chunkId)
  return i < 0 ? 0 : i + 1
}

export default function NoteEditor() {
  const { id = '' } = useParams()
  const navigate = useNavigate()
  const toast = useToast()

  const [note, setNote] = useState<NoteItem | null>(null)
  const [error, setError] = useState('')
  const [title, setTitle] = useState('')
  const [markdown, setMarkdown] = useState('')
  const [baseline, setBaseline] = useState({ title: '', markdown: '' })
  const [saving, setSaving] = useState(false)
  const [savedAt, setSavedAt] = useState<string | null>(null)
  const [view, setView] = useState<View>('split')
  const [activeSource, setActiveSource] = useState<NoteSourceItem | null>(null)
  const [confirmDelete, setConfirmDelete] = useState(false)

  const load = useCallback(async () => {
    setError('')
    try {
      const data = await getNote(id)
      setNote(data)
      setTitle(data.title)
      setMarkdown(data.markdown)
      setBaseline({ title: data.title, markdown: data.markdown })
      setSavedAt(data.updated_at)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '无法打开笔记')
    }
  }, [id])

  useEffect(() => {
    void load()
  }, [load])

  const dirty = title !== baseline.title || markdown !== baseline.markdown

  const apply = (res: NoteItem) => {
    setNote(res)
    setTitle(res.title)
    setMarkdown(res.markdown)
    setBaseline({ title: res.title, markdown: res.markdown })
    setSavedAt(res.updated_at)
  }

  const persist = async (): Promise<NoteItem | null> => {
    if (!note) return null
    setSaving(true)
    try {
      const res = await updateNote(note.id, {
        title: title.trim() || '未命名笔记',
        markdown,
      })
      apply(res)
      return res
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : '保存失败')
      return null
    } finally {
      setSaving(false)
    }
  }

  const onSave = async () => {
    const res = await persist()
    if (res) toast.success('已保存')
  }

  const onConfirm = async () => {
    if (!note) return
    try {
      if (dirty) {
        const saved = await persist()
        if (!saved) return
      }
      const res = await confirmNote(note.id)
      apply(res)
      toast.success('已确认定稿')
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : '确认失败')
    }
  }

  const onDelete = async () => {
    if (!note) return
    try {
      await deleteNote(note.id)
      toast.success('笔记已删除')
      navigate('/notes')
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : '删除失败')
    }
  }

  const openSource = (chunkId: string) => {
    const source = note?.sources.find((item) => item.chunk_id === chunkId)
    setActiveSource(source ?? null)
  }

  if (error) {
    return (
      <section className="page">
        <div className="card">
          <Empty icon={<TriangleAlert size={20} />} title="打不开这篇笔记" description={error}>
            <Button icon={<ArrowLeft size={13} />} onClick={() => navigate('/notes')}>
              返回列表
            </Button>
          </Empty>
        </div>
      </section>
    )
  }

  if (!note) {
    return (
      <section className="page">
        <Spinner text="正在打开笔记…" />
      </section>
    )
  }

  const sources = note.sources

  return (
    <section className="page note-editor">
      <header className="note-head">
        <button className="note-back" onClick={() => navigate('/notes')} aria-label="返回列表">
          <ArrowLeft size={15} />
        </button>
        <div className="note-head-main">
          <input
            className="note-title-input"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="笔记标题"
          />
          <div className="note-head-meta">
            {note.status === 'confirmed' ? (
              <span className="tag tag-ok">
                <CheckCircle2 size={10} /> 已定稿
              </span>
            ) : (
              <span className="tag tag-warn">草稿</span>
            )}
            {note.template && <span className="tag tag-plain">{TEMPLATE_TEXT[note.template]}</span>}
            {note.ai_model && <span className="muted mono note-model">{note.ai_model}</span>}
            <span className="muted">更新于 {formatRelative(note.updated_at)}</span>
          </div>
        </div>
        <div className="note-head-actions">
          <span className="note-save-state">
            {saving
              ? '保存中…'
              : dirty
                ? '未保存'
                : savedAt
                  ? `已保存 · ${formatRelative(savedAt)}`
                  : ''}
          </span>
          <Button size="sm" variant="ghost" icon={<Save size={13} />} loading={saving} onClick={onSave}>
            保存
          </Button>
          {note.status === 'draft' && (
            <Button variant="primary" size="sm" icon={<Check size={13} />} onClick={onConfirm}>
              确认定稿
            </Button>
          )}
          <Button
            size="sm"
            variant="ghost"
            icon={<Trash2 size={13} />}
            onClick={() => setConfirmDelete(true)}
            aria-label="删除笔记"
          />
        </div>
      </header>

      {note.status === 'confirmed' && dirty && (
        <div className="notice notice-warn">
          <TriangleAlert />
          <span>已修改，保存后状态会退回草稿，需要重新确认。</span>
        </div>
      )}

      <div className="note-panes" data-view={view}>
        <div className="note-pane note-pane-source">
          <div className="note-pane-head">
            <span className="muted" style={{ fontSize: 12.5 }}>
              Markdown
            </span>
            <div className="seg seg-sm note-view-seg">
              <button data-active={view === 'source'} onClick={() => setView('source')}>
                <Code2 size={12} /> 编辑
              </button>
              <button data-active={view === 'split'} onClick={() => setView('split')}>
                <Columns2 size={12} /> 双栏
              </button>
              <button data-active={view === 'preview'} onClick={() => setView('preview')}>
                <Eye size={12} /> 预览
              </button>
            </div>
          </div>
          <textarea
            className="note-source"
            value={markdown}
            spellCheck={false}
            onChange={(e) => setMarkdown(e.target.value)}
            placeholder={'# 标题\n\n在这里写 Markdown。正文里的来源角标会在预览中变成可点击的 [n]。'}
          />
        </div>

        <div className="note-pane note-pane-preview">
          <div className="note-pane-head">
            <span className="muted" style={{ fontSize: 12.5 }}>
              预览
            </span>
            <button
              className="note-refresh"
              onClick={load}
              title="从服务端重新读取"
              aria-label="重新读取"
            >
              <RefreshCw size={12} />
            </button>
          </div>
          <div className="note-preview-scroll">
            {markdown.trim() ? (
              <MarkdownView markdown={markdown} sources={sources} onCite={openSource} />
            ) : (
              <p className="note-empty-hint">还没有内容，先在上面写点什么。</p>
            )}
          </div>
        </div>
      </div>

      <div className="card npr-sources">
        <div className="card-head">
          <h2>
            <FileText size={15} /> 来源片段
          </h2>
          <span className="head-note">
            {sources.length > 0 ? `${sources.length} 条` : '无'}
          </span>
        </div>
        {sources.length === 0 ? (
          <p className="plan-side-empty">这篇笔记没有关联来源；正文里的角标不会跳转。</p>
        ) : (
          <ul className="npr-source-list">
            {sources.map((source, i) => (
              <li key={source.chunk_id}>
                <button className="npr-source-row" onClick={() => setActiveSource(source)}>
                  <span className="npr-source-index mono">[{i + 1}]</span>
                  <span className="npr-source-text">{source.snippet}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>

      <Modal
        open={Boolean(activeSource)}
        title={
          activeSource && note
            ? `来源 [${sourceIndexOf(note.sources, activeSource.chunk_id)}]`
            : '来源片段'
        }
        description={activeSource ? `片段 ${activeSource.chunk_id}` : undefined}
        onClose={() => setActiveSource(null)}
        footer={
          <Button variant="ghost" onClick={() => setActiveSource(null)}>
            关闭
          </Button>
        }
      >
        <p className="npr-snippet">{activeSource?.snippet}</p>
      </Modal>

      <Modal
        open={confirmDelete}
        title="删除这篇笔记？"
        description="来源资料不会被删除。"
        onClose={() => setConfirmDelete(false)}
        footer={
          <>
            <Button variant="ghost" onClick={() => setConfirmDelete(false)}>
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
