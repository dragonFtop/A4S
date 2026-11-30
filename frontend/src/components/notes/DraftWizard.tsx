import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  FileText,
  Loader2,
  Sparkles,
  TriangleAlert,
  Upload,
  ClipboardPaste,
  Library,
} from 'lucide-react'
import {
  ApiError,
  draftNote,
  draftNoteText,
  draftNoteUpload,
  getDraftJob,
  listChunks,
  listDocuments,
  type ChunkItem,
  type DocumentItem,
  type NoteTemplate,
} from '../../api/client'
import Button from '../ui/Button'
import Modal from '../ui/Modal'
import { Spinner } from '../ui/Feedback'
import { useToast } from '../ui/Toast'

const MAX_CHUNKS = 20

const TEMPLATES: Array<{ key: NoteTemplate; label: string; hint: string }> = [
  { key: 'outline', label: '章节摘要', hint: '按资料结构顺下来，适合通读' },
  { key: 'concept', label: '概念卡', hint: '一个概念一条：定义、要点、易错' },
  { key: 'code', label: '代码笔记', hint: '接口、示例、坑点分开写' },
  { key: 'formula', label: '公式清单', hint: '公式、符号说明、适用条件' },
]

type SourceMode = 'library' | 'paste' | 'upload'

const SOURCE_MODES: Array<{
  key: SourceMode
  label: string
  hint: string
  icon: typeof Library
}> = [
  { key: 'library', label: '已入库资料', hint: '从现有内容中挑依据', icon: Library },
  { key: 'paste', label: '粘贴文本', hint: '复制课件或网页正文', icon: ClipboardPaste },
  { key: 'upload', label: '上传文件', hint: 'PDF / Word / MD / TXT', icon: Upload },
]

interface Props {
  open: boolean
  kbId: string
  onClose: () => void
  onDone: (noteId: string) => void
}

/**
 * 笔记起草向导：选来源（已入库资料 / 粘贴文本 / 上传文件）→ 选骨架 + 写要求 → 后台起草。
 *
 * 起草是后台任务，轮询到 done 才跳编辑页；期间关掉弹窗不影响生成。
 */
export default function DraftWizard({ open, kbId, onClose, onDone }: Props) {
  const toast = useToast()
  const navigate = useNavigate()

  const [source, setSource] = useState<SourceMode>('library')
  const [docs, setDocs] = useState<DocumentItem[] | null>(null)
  const [docId, setDocId] = useState('')
  const [chunks, setChunks] = useState<ChunkItem[] | null>(null)
  const [chunksLoading, setChunksLoading] = useState(false)
  const [chunksError, setChunksError] = useState('')
  const [selected, setSelected] = useState<string[]>([])

  const [pasteTitle, setPasteTitle] = useState('')
  const [pasteText, setPasteText] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [fileTitle, setFileTitle] = useState('')

  const [template, setTemplate] = useState<NoteTemplate>('outline')
  const [instruction, setInstruction] = useState('')
  const [running, setRunning] = useState(false)
  const [message, setMessage] = useState('')

  // 每次打开都回到初始状态，避免上次选中的片段/资料串到下个知识库
  useEffect(() => {
    if (!open || !kbId) return
    let alive = true
    setSource('library')
    setDocs(null)
    setDocId('')
    setChunks(null)
    setChunksError('')
    setChunksLoading(false)
    setSelected([])
    setPasteTitle('')
    setPasteText('')
    setFile(null)
    setFileTitle('')
    setInstruction('')
    setMessage('')
    setTemplate('outline')

    listDocuments(kbId, 'ready')
      .then((list) => {
        if (alive) setDocs(list.filter((doc) => doc.status === 'ready'))
      })
      .catch(() => {
        if (alive) setDocs([])
      })
    return () => {
      alive = false
    }
  }, [open, kbId])

  useEffect(() => {
    if (!docId) {
      setChunks(null)
      setSelected([])
      return
    }
    let alive = true
    setChunksLoading(true)
    setChunksError('')
    setSelected([])
    listChunks(docId)
      .then((list) => {
        if (alive) setChunks(list)
      })
      .catch((e: Error) => {
        if (alive) {
          setChunks(null)
          setChunksError(e.message)
        }
      })
      .finally(() => {
        if (alive) setChunksLoading(false)
      })
    return () => {
      alive = false
    }
  }, [docId])

  const toggle = (chunkId: string) => {
    setSelected((prev) => {
      if (prev.includes(chunkId)) return prev.filter((id) => id !== chunkId)
      if (prev.length >= MAX_CHUNKS) return prev
      return [...prev, chunkId]
    })
  }

  const canSubmit =
    !running &&
    (source === 'library'
      ? Boolean(docId) && selected.length > 0
      : source === 'paste'
        ? pasteText.trim().length > 0
        : file !== null)

  const close = () => {
    if (running) return
    onClose()
  }

  const submit = async () => {
    if (!canSubmit) return
    setRunning(true)
    setMessage('正在提交资料…')
    try {
      let job
      if (source === 'library') {
        job = await draftNote({
          kb_id: kbId,
          chunk_ids: selected,
          template,
          instruction: instruction.trim() || undefined,
        })
      } else if (source === 'paste') {
        job = await draftNoteText({
          kb_id: kbId,
          title: pasteTitle.trim() || undefined,
          text: pasteText,
          template,
          instruction: instruction.trim() || undefined,
        })
      } else {
        const form = new FormData()
        form.append('kb_id', kbId)
        form.append('title', fileTitle.trim())
        form.append('instruction', instruction.trim())
        form.append('template', template)
        form.append('file', file as File)
        job = await draftNoteUpload(form)
      }

      setMessage('模型正在整理内容，通常需要几十秒…')
      for (;;) {
        await new Promise((resolve) => window.setTimeout(resolve, 1500))
        const info = await getDraftJob(job.id)
        if (info.state === 'running') continue
        if (info.state === 'failed') {
          toast.error(info.message || '起草失败')
          setMessage('')
          break
        }
        if (info.note_id) {
          toast.success('草稿已生成')
          onDone(info.note_id)
        } else {
          toast.error(info.message || '没有生成笔记')
        }
        break
      }
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : '起草请求失败')
      setMessage('')
    } finally {
      setRunning(false)
    }
  }

  const selectedDoc = docs?.find((doc) => doc.id === docId) ?? null
  const skeletonStep = source === 'library' ? 3 : 2
  const instructionStep = source === 'library' ? 4 : 3

  return (
    <Modal
      open={open}
      title="AI 整理起草"
      description="粘贴文本、上传资料，或从已入库资料里挑内容段；模型据此写一篇草稿，核对、改完再确认定稿。"
      wide
      onClose={close}
      footer={
        <>
          <Button variant="ghost" onClick={close} disabled={running}>
            取消
          </Button>
          <Button variant="primary" loading={running} disabled={!canSubmit} onClick={submit}>
            {running ? '生成中…' : '开始起草'}
          </Button>
        </>
      }
    >
      {source === 'library' && docs === null ? (
        <Spinner text="正在读取资料…" />
      ) : (
        <div className="wizard">
          <div className="wizard-step">
            <span className="wizard-index">1</span>
            <div className="wizard-body">
              <div className="wizard-title">资料来源</div>
              <div className="wizard-templates">
                {SOURCE_MODES.map((item) => {
                  const Icon = item.icon
                  return (
                    <button
                      key={item.key}
                      className="wizard-template"
                      data-active={source === item.key}
                      disabled={running}
                      onClick={() => setSource(item.key)}
                    >
                      <strong>
                        <Icon size={13} /> {item.label}
                      </strong>
                      <span>{item.hint}</span>
                    </button>
                  )
                })}
              </div>

              {source === 'library' && (
                <div style={{ marginTop: 12 }}>
                  {docs && docs.length === 0 ? (
                    <div className="notice notice-warn">
                      <TriangleAlert />
                      <span>
                        当前知识库还没有已就绪的资料。也可以切换到「粘贴文本」或「上传文件」直接起草。
                      </span>
                    </div>
                  ) : (
                    <div className="npr-doc-row">
                      <select
                        className="select"
                        value={docId}
                        disabled={running}
                        onChange={(e) => setDocId(e.target.value)}
                      >
                        <option value="">请选择一份资料</option>
                        {(docs ?? []).map((doc) => (
                          <option key={doc.id} value={doc.id}>
                            {doc.source_name}（{doc.chunk_count} 段内容）
                          </option>
                        ))}
                      </select>
                      {selectedDoc && (
                        <span className="muted mono npr-doc-meta">
                          <FileText size={12} /> {selectedDoc.chunk_count} 段内容 ·{' '}
                          {selectedDoc.source_type}
                        </span>
                      )}
                    </div>
                  )}
                </div>
              )}

              {source === 'paste' && (
                <div style={{ marginTop: 12, display: 'flex', flexDirection: 'column', gap: 10 }}>
                  <input
                    className="input"
                    value={pasteTitle}
                    maxLength={255}
                    disabled={running}
                    onChange={(e) => setPasteTitle(e.target.value)}
                    placeholder="标题（可选，例如：第三章 虚拟内存）"
                  />
                  <textarea
                    className="textarea"
                    rows={8}
                    value={pasteText}
                    maxLength={100000}
                    disabled={running}
                    onChange={(e) => setPasteText(e.target.value)}
                    placeholder="把课件文字、网页正文或自己的整理粘贴进来…"
                  />
                  <span className="npr-hint">{pasteText.length} / 100000 字符</span>
                </div>
              )}

              {source === 'upload' && (
                <div style={{ marginTop: 12, display: 'flex', flexDirection: 'column', gap: 10 }}>
                  <input
                    className="input"
                    type="file"
                    accept=".pdf,.md,.markdown,.txt,.docx,.pptx"
                    disabled={running}
                    onChange={(e) => {
                      const picked = e.target.files?.[0] ?? null
                      setFile(picked)
                      if (picked) setFileTitle(picked.name)
                    }}
                  />
                  <input
                    className="input"
                    value={fileTitle}
                    maxLength={255}
                    disabled={running}
                    onChange={(e) => setFileTitle(e.target.value)}
                    placeholder="笔记标题（默认取文件名）"
                  />
                  <span className="npr-hint">
                    支持 PDF / Markdown / TXT / DOCX / PPTX，单个文件不超过 20 MB。
                  </span>
                </div>
              )}
            </div>
          </div>

          {source === 'library' && (
            <div className="wizard-step">
              <span className="wizard-index">2</span>
              <div className="wizard-body">
                <div className="wizard-title">
                  选择内容段
                  <span className="npr-count">
                    已选 {selected.length} / {MAX_CHUNKS}
                  </span>
                </div>
                {!docId ? (
                  <p className="npr-hint">先选一份资料，再勾选要作为依据的内容段。</p>
                ) : chunksLoading ? (
                  <Spinner text="正在读取内容…" />
                ) : chunksError ? (
                  <div className="notice notice-warn">
                    <TriangleAlert />
                    <span>读取内容失败：{chunksError}</span>
                  </div>
                ) : !chunks || chunks.length === 0 ? (
                  <p className="npr-hint">这份资料没有可用的内容段。</p>
                ) : (
                  <div className="npr-chunks">
                    {chunks.map((chunk) => {
                      const active = selected.includes(chunk.id)
                      const full = !active && selected.length >= MAX_CHUNKS
                      return (
                        <label
                          key={chunk.id}
                          className="npr-chunk"
                          data-active={active}
                          data-disabled={full}
                        >
                          <input
                            type="checkbox"
                            checked={active}
                            disabled={running || full}
                            onChange={() => toggle(chunk.id)}
                          />
                          <span className="npr-chunk-main">
                            <span className="npr-chunk-text">{chunk.content}</span>
                            <span className="npr-chunk-meta">
                              <span className="mono">#{chunk.chunk_index + 1}</span>
                              {chunk.heading_path && <span>{chunk.heading_path}</span>}
                              {chunk.page !== null && <span>第 {chunk.page} 页</span>}
                              {chunk.is_table && <span>表格</span>}
                              {chunk.is_code && <span>代码</span>}
                            </span>
                          </span>
                        </label>
                      )
                    })}
                  </div>
                )}
              </div>
            </div>
          )}

          <div className="wizard-step">
            <span className="wizard-index">{skeletonStep}</span>
            <div className="wizard-body">
              <div className="wizard-title">笔记骨架</div>
              <div className="wizard-templates">
                {TEMPLATES.map((item) => (
                  <button
                    key={item.key}
                    className="wizard-template"
                    data-active={template === item.key}
                    disabled={running}
                    onClick={() => setTemplate(item.key)}
                  >
                    <strong>{item.label}</strong>
                    <span>{item.hint}</span>
                  </button>
                ))}
              </div>
            </div>
          </div>

          <div className="wizard-step">
            <span className="wizard-index">{instructionStep}</span>
            <div className="wizard-body">
              <div className="wizard-title">额外要求（可选）</div>
              <textarea
                className="textarea"
                rows={3}
                value={instruction}
                disabled={running}
                maxLength={500}
                placeholder="例如：面向考试复习，多写易错点；代码示例用 Python。"
                onChange={(e) => setInstruction(e.target.value)}
              />
            </div>
          </div>

          {message && (
            <div className="wizard-status">
              {running ? <Loader2 size={13} className="spin" /> : <Sparkles size={13} />}
              <span>{message}</span>
            </div>
          )}
        </div>
      )}

      {source === 'library' && docs !== null && docs.length === 0 && (
        <div className="npr-wizard-foot">
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              onClose()
              navigate('/library')
            }}
          >
            去知识库导入资料
          </Button>
        </div>
      )}
    </Modal>
  )
}
