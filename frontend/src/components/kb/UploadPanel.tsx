import { useEffect, useRef, useState } from 'react'
import { AlertCircle, CheckCircle2, FileUp, SkipForward } from 'lucide-react'
import { uploadDocuments, type UploadResultItem } from '../../api/client'
import Button from '../ui/Button'
import Modal from '../ui/Modal'
import { useToast } from '../ui/Toast'

const ACCEPT = '.pdf,.docx,.md,.markdown,.txt,.pptx,.ppt'
const MAX_MB = 20
const MAX_FILES = 20

const RESULT_NOTE: Record<UploadResultItem['status'], string> = {
  ingested: '已入库，后台解析中',
  skipped: '同内容资料已存在',
  failed: '导入失败',
}

const RESULT_ICON = {
  ingested: CheckCircle2,
  skipped: SkipForward,
  failed: AlertCircle,
}

interface Props {
  open: boolean
  onClose: () => void
  /** 目标知识库；为空时不接受上传 */
  kbId: string
  /** 整批提交后回调：页面借此刷新资料列表与 KB 统计 */
  onUploaded: () => void
}

/** 文件上传面板：逐条展示 ingested / skipped / failed，重复内容给出冲突资料名。 */
export default function UploadPanel({ open, onClose, kbId, onUploaded }: Props) {
  const toast = useToast()
  const [files, setFiles] = useState<File[]>([])
  const [dragging, setDragging] = useState(false)
  const [busy, setBusy] = useState(false)
  const [results, setResults] = useState<UploadResultItem[] | null>(null)
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (!open) return
    setFiles([])
    setResults(null)
    setBusy(false)
    setDragging(false)
  }, [open])

  const addFiles = (list: FileList | null) => {
    if (!list) return
    const next = Array.from(list)
    const oversize = next.filter((f) => f.size > MAX_MB * 1024 * 1024)
    if (oversize.length) {
      toast.error(`${oversize[0].name} 超过 ${MAX_MB} MB，已跳过`)
    }
    const accepted = next.filter((f) => f.size <= MAX_MB * 1024 * 1024)
    setFiles((prev) => {
      const room = MAX_FILES - prev.length
      if (room <= 0) {
        toast.warn(`单次最多 ${MAX_FILES} 个文件`)
        return prev
      }
      if (accepted.length > room) toast.warn(`单次最多 ${MAX_FILES} 个文件，多余已忽略`)
      return [...prev, ...accepted.slice(0, room)]
    })
  }

  const submit = async () => {
    if (!kbId) {
      toast.error('请先选择知识库')
      return
    }
    if (files.length === 0) {
      toast.error('请先选择文件')
      return
    }
    setBusy(true)
    try {
      const res = await uploadDocuments(files, kbId)
      setResults(res.items)
      setFiles([])
      const count = (state: UploadResultItem['status']) =>
        res.items.filter((item) => item.status === state).length
      if (count('ingested') > 0) toast.success(`已提交 ${count('ingested')} 份，正在后台解析`)
      if (count('skipped') > 0) toast.warn(`${count('skipped')} 份内容重复，已跳过`)
      if (count('failed') > 0) toast.error(`${count('failed')} 份导入失败`)
      onUploaded()
    } catch (err) {
      toast.error((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal
      open={open}
      title="导入资料"
      description="解析与向量化在后台进行，可以继续做别的事。"
      onClose={onClose}
      footer={
        results ? (
          <Button variant="primary" onClick={onClose}>
            完成
          </Button>
        ) : (
          <>
            <Button variant="ghost" onClick={onClose} disabled={busy}>
              取消
            </Button>
            <Button variant="primary" loading={busy} onClick={submit} disabled={!kbId}>
              {files.length ? `导入 ${files.length} 份` : '选择文件'}
            </Button>
          </>
        )
      }
    >
      {!kbId ? (
        <div className="notice notice-warn">
          <AlertCircle />
          <span>请先在上方选择一个知识库。</span>
        </div>
      ) : (
        <>
          <div
            className={`dropzone${dragging ? ' is-over' : ''}`}
            role="button"
            tabIndex={0}
            onClick={() => inputRef.current?.click()}
            onKeyDown={(e) => e.key === 'Enter' && inputRef.current?.click()}
            onDragOver={(e) => {
              e.preventDefault()
              setDragging(true)
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault()
              setDragging(false)
              addFiles(e.dataTransfer.files)
            }}
          >
            <FileUp />
            <span className="dropzone-title">拖入文件，或点击选择</span>
            <span className="dropzone-hint">
              PDF / DOCX / MD / TXT / PPTX · 单文件 {MAX_MB} MB 以内
            </span>
            <span className="dropzone-hint">
              PPT 会自动拆成文字、表格与图示；图示的文字说明需要先在模型管理里勾选「视图解析」
            </span>
          </div>
          <input
            ref={inputRef}
            type="file"
            accept={ACCEPT}
            multiple
            hidden
            onChange={(e) => {
              addFiles(e.target.files)
              e.target.value = ''
            }}
          />

          {files.length > 0 && (
            <ul className="file-queue">
              {files.map((f, i) => (
                <li key={`${f.name}-${i}`}>
                  <span className="file-queue-name">{f.name}</span>
                  <span className="file-queue-size">{Math.round(f.size / 1024)} KB</span>
                  <button
                    className="file-queue-remove"
                    onClick={() => setFiles((prev) => prev.filter((_, idx) => idx !== i))}
                    aria-label="移除"
                  >
                    ×
                  </button>
                </li>
              ))}
            </ul>
          )}

          {results && (
            <div className="upload-result">
              <div className="upload-result-head">
                <span>导入结果 · 共 {results.length} 份</span>
              </div>
              <div className="upload-result-list">
                {results.map((item, i) => {
                  const Icon = RESULT_ICON[item.status]
                  return (
                    <div key={`${item.source_name}-${i}`} className={`upload-item is-${item.status}`}>
                      <Icon size={13} />
                      <span className="upload-item-name">{item.source_name}</span>
                      <span className="upload-item-note">
                        {item.status === 'skipped'
                          ? `同内容资料已存在：${item.existing?.source_name ?? '已有资料'}`
                          : item.status === 'failed'
                            ? item.reason || RESULT_NOTE.failed
                            : RESULT_NOTE[item.status]}
                      </span>
                    </div>
                  )
                })}
              </div>
            </div>
          )}
        </>
      )}
    </Modal>
  )
}
