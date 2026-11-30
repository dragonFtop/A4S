import { useEffect, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import {
  ArrowUp,
  BookOpen,
  ChevronDown,
  Cpu,
  FileText,
  History,
  ImagePlus,
  Loader2,
  MessageSquareText,
  Plus,
  Quote,
  SearchX,
  Square,
  Trash2,
  TriangleAlert,
} from 'lucide-react'
import Button from '../components/ui/Button'
import { Switch } from '../components/ui/Field'
import { useToast } from '../components/ui/Toast'
import MarkdownView from '../components/notes/MarkdownView'
import { useKB } from '../context/KBContext'
import {
  chatStream,
  deleteConversation,
  getConversation,
  listConversations,
  listModels,
  masterWrongAnswer,
  retryWrongAnswers,
  uploadChatImage,
  type ChatConversationBrief,
  type ChatMessage,
  type ChatReminder,
  type Citation,
  type ModelProfile,
  type NoContextInfo,
  type SourceGroup,
} from '../api/client'
import { formatRelative } from '../utils/format'
import '../styles/chat-page.css'

const SUGGESTIONS = [
  '这份资料的核心结论是什么？',
  '对比不同资料里的观点差异',
  '用一句话解释这个概念的直觉',
]

interface Turn {
  id: string
  role: 'user' | 'assistant'
  content: string
  /** 助手：本次回答可用的 [n] 引用 */
  sources?: Citation[]
  /** 助手：跨库分组命中 */
  groups?: SourceGroup[]
  /** 助手：本次路由计划 */
  plan?: { source: string; reason: string; cross_kb: boolean }
  /** 助手：是否需要按知识库分组展示来源 */
  multiKb?: boolean
  /** 助手：命中片段关联的错题提醒（不占 [n]） */
  reminders?: ChatReminder[]
  /** 助手：没有依据时的说明 */
  noContext?: NoContextInfo
  /** 助手：越界引用降级等警告 */
  notice?: string
  /** 助手：模型或请求错误 */
  error?: string
  /** 助手：流式是否结束 */
  done?: boolean
  /** 助手：用户主动停止 */
  stopped?: boolean
  /** 用户：本轮附带的上传图片地址 */
  images?: string[]
}

/**
 * 把正文里的 `[n]` 改写成 MarkdownView 认识的 `[[chunk:id]]`：
 * 渲染出来就是可点击的来源角标，点击后滚到对应来源卡片。
 * 代码块中的编号不改写，避免破坏示例代码。
 */
function linkCitations(markdown: string, sources: Citation[]): string {
  if (!markdown || !sources.length) return markdown
  const byIndex = new Map(sources.map((source) => [source.index, source.chunk_id]))
  let inFence = false

  return markdown
    .split('\n')
    .map((line) => {
      if (line.trimStart().startsWith('```')) {
        inFence = !inFence
        return line
      }
      if (inFence) return line
      return line.replace(/\[(\d+)\](?!\()/g, (whole, raw: string) => {
        const chunkId = byIndex.get(Number(raw))
        return chunkId ? `[[chunk:${chunkId}]]` : whole
      })
    })
    .join('\n')
}

/** 引用与笔记来源结构对齐：MarkdownView 直接复用。 */
function toNoteSources(sources?: Citation[]) {
  return (sources ?? []).map((source) => ({ ...source, missing: false }))
}

interface SourceGroupView {
  key: string
  kbName: string
  items: Citation[]
}

/** 多库时按 kb_name 分组；单库保持原顺序。 */
function buildSourceGroups(turn: Turn): SourceGroupView[] {
  const sources = turn.sources ?? []
  if (!turn.multiKb) return [{ key: 'all', kbName: '', items: sources }]

  const order = (turn.groups ?? []).filter((group) => group.hits > 0)
  const seen = new Set<string>()
  const groups: SourceGroupView[] = []

  for (const group of order) {
    if (seen.has(group.kb_id)) continue
    const items = sources.filter((source) => source.kb_id === group.kb_id)
    if (!items.length) continue
    groups.push({ key: group.kb_id, kbName: group.kb_name, items })
    seen.add(group.kb_id)
  }

  // 路由没给分组（或分组缺失）时，按引用自带的 kb 信息补齐
  for (const source of sources) {
    if (seen.has(source.kb_id)) continue
    groups.push({
      key: source.kb_id,
      kbName: source.kb_name,
      items: sources.filter((item) => item.kb_id === source.kb_id),
    })
    seen.add(source.kb_id)
  }
  return groups
}

/**
 * 问答页（PRD_v2 · 按知识库）。
 * SSE 事件顺序：sources → reminder → delta… → notice? → done；
 * 没有命中时先 no_context，再决定是否用通用知识作答。
 */
const CHAT_IMAGE_RE = /!\[[^\]]*\]\((\/api\/chat\/images\/[A-Za-z0-9_-]{1,80})\)/g

/** 会话历史里的图片以 markdown 形式保存，这里拆成缩略图地址 + 纯文本。 */
function splitUserContent(content: string): { text: string; images: string[] } {
  const images: string[] = []
  const text = content
    .replace(CHAT_IMAGE_RE, (_match, url: string) => {
      images.push(url)
      return ''
    })
    .trim()
  return { text, images }
}

export default function Chat() {
  const toast = useToast()
  const navigate = useNavigate()
  const [searchParams, setSearchParams] = useSearchParams()
  const { current, ready, kbs } = useKB()

  const [searchAll, setSearchAll] = useState(false)
  /** 本次提问选中的知识库：默认跟随侧栏的默认知识库，可单独切换 */
  const [scopeKbId, setScopeKbId] = useState('')
  /** 可用模型列表（仅 status=ok）与本次选中的模型 */
  const [llmModels, setLlmModels] = useState<ModelProfile[]>([])
  const [modelId, setModelId] = useState('')
  /** 当前会话（空串表示尚未落库的新会话） */
  const [conversationId, setConversationId] = useState('')
  const [conversationTitle, setConversationTitle] = useState('')
  const [conversations, setConversations] = useState<ChatConversationBrief[]>([])
  const [loadingConversation, setLoadingConversation] = useState(false)
  const [messages, setMessages] = useState<Turn[]>([])
  const [question, setQuestion] = useState('')
  /** 本轮附带的图片：先上传拿 img_id，发送时只传 id */
  const [attachedImages, setAttachedImages] = useState<
    { img_id: string; url: string; name: string }[]
  >([])
  const [uploadingImage, setUploadingImage] = useState(false)
  const [streaming, setStreaming] = useState(false)
  const [busyReminder, setBusyReminder] = useState<string | null>(null)
  const [activeCite, setActiveCite] = useState<{ turnId: string; chunkId: string } | null>(null)
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({})
  const [openCards, setOpenCards] = useState<Set<string>>(() => new Set())

  const bottomRef = useRef<HTMLDivElement>(null)
  const threadRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLInputElement>(null)
  const imageInputRef = useRef<HTMLInputElement>(null)
  const abortRef = useRef<AbortController | null>(null)
  const seq = useRef(0)
  const sourceRefs = useRef(new Map<string, HTMLDivElement>())
  const citeTimer = useRef<number | null>(null)
  const askedFromUrl = useRef(false)

  const patchTurn = (id: string, changes: Partial<Turn>) =>
    setMessages((prev) => prev.map((turn) => (turn.id === id ? { ...turn, ...changes } : turn)))

  // 只在打开 / 切换会话后贴到底部
  useEffect(() => {
    if (loadingConversation) return
    bottomRef.current?.scrollIntoView({ block: 'end' })
  }, [loadingConversation])

  // 流式回答时让视野缓慢跟着正文向下走，而不是一次跳到末尾
  useEffect(() => {
    const el = threadRef.current
    if (!el) return

    if (!streaming) {
      // 收尾时把最后几行平滑带出来
      const target = Math.max(0, el.scrollHeight - el.clientHeight)
      if (target - el.scrollTop > 4) el.scrollTo({ top: target, behavior: 'smooth' })
      return
    }

    let raf = 0
    const follow = () => {
      const target = Math.max(0, el.scrollHeight - el.clientHeight)
      const diff = target - el.scrollTop
      if (diff > 0.5) {
        // 按剩余距离缓动，内容来得再快也是滑下去而不是瞬移
        el.scrollTop += Math.max(0.6, diff * 0.09)
      }
      raf = requestAnimationFrame(follow)
    }
    raf = requestAnimationFrame(follow)
    return () => cancelAnimationFrame(raf)
  }, [streaming])

  useEffect(
    () => () => {
      abortRef.current?.abort()
      if (citeTimer.current) window.clearTimeout(citeTimer.current)
    },
    [],
  )

  // 提问范围默认跟随「默认知识库」；用户自己选过就保持
  useEffect(() => {
    if (!ready) return
    setScopeKbId((prev) =>
      prev && kbs.some((kb) => kb.id === prev) ? prev : (current?.id ?? ''),
    )
  }, [ready, kbs, current?.id])

  // 只展示测试通过的模型：未测试 / 失败的模型不能用于问答
  useEffect(() => {
    let alive = true
    listModels('llm')
      .then((res) => {
        if (!alive) return
        const usable = res.llm.filter((item) => item.status === 'ok')
        setLlmModels(usable)
        setModelId((prev) => {
          if (prev && usable.some((item) => item.id === prev)) return prev
          if (usable.some((item) => item.id === res.default_llm_id)) {
            return res.default_llm_id
          }
          return usable[0]?.id ?? ''
        })
      })
      .catch(() => {
        if (alive) setLlmModels([])
      })
    return () => {
      alive = false
    }
  }, [])

  const refreshConversations = async () => {
    try {
      setConversations(await listConversations())
    } catch {
      // 历史列表读不到不影响当前问答
    }
  }

  /** 打开一条历史会话：把已存消息还原成对话（引用也一起还原）。 */
  const openConversation = async (id: string) => {
    if (streaming) {
      toast.warn('请先停止当前回答再切换会话')
      return
    }
    setLoadingConversation(true)
    try {
      const detail = await getConversation(id)
      const kbIds = new Set<string>()
      detail.messages.forEach((item) => {
        ;(item.citations ?? []).forEach((cite) => kbIds.add(cite.kb_id))
      })
      setConversationId(detail.id)
      setConversationTitle(detail.title)
      if (detail.kb_id) setScopeKbId(detail.kb_id)
      setMessages(
        detail.messages.map((item) => ({
          id: `stored-${item.id}`,
          role: item.role,
          content: item.content,
          done: true,
          ...(item.role === 'assistant'
            ? { sources: item.citations ?? [], groups: [], multiKb: kbIds.size > 1 }
            : {}),
        })),
      )
      setCollapsed({})
      setOpenCards(new Set())
      const next = new URLSearchParams(searchParams)
      next.set('c', detail.id)
      setSearchParams(next, { replace: true })
    } catch (err) {
      toast.error((err as Error).message || '读取会话失败')
    } finally {
      setLoadingConversation(false)
    }
  }

  /** 新建会话：清空当前界面，下一次提问时后端再落库。 */
  const startNewSession = () => {
    if (streaming) {
      toast.warn('请先停止当前回答')
      return
    }
    setMessages([])
    setConversationId('')
    setConversationTitle('')
    setCollapsed({})
    setOpenCards(new Set())
    const next = new URLSearchParams(searchParams)
    next.delete('c')
    setSearchParams(next, { replace: true })
    inputRef.current?.focus()
  }

  const removeConversation = async () => {
    if (!conversationId) return
    if (
      !window.confirm(
        `删除会话「${conversationTitle || '未命名'}」？聊天记录会一起删除。`,
      )
    ) {
      return
    }
    try {
      await deleteConversation(conversationId)
      startNewSession()
      await refreshConversations()
      toast.success('已删除会话')
    } catch (err) {
      toast.error((err as Error).message || '删除失败')
    }
  }

  useEffect(() => {
    void refreshConversations()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // 刷新页面后从 ?c=<id> 恢复上次会话
  useEffect(() => {
    const cid = searchParams.get('c')
    if (!cid) return
    void openConversation(cid)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const activeModel =
    llmModels.find((item) => item.id === modelId) ??
    llmModels.find((item) => item.is_default)
  const canAttachImages = Boolean(activeModel?.vision)

  const pickImages = () => {
    if (!canAttachImages) {
      toast.warn('上传图片需要先选择「视图解析」模型')
      return
    }
    imageInputRef.current?.click()
  }

  const addImages = async (files: FileList | null) => {
    if (!files?.length) return
    if (!canAttachImages) {
      toast.warn('上传图片需要先选择「视图解析」模型')
      return
    }
    const room = 4 - attachedImages.length
    if (room <= 0) {
      toast.warn('单次最多附带 4 张图片')
      return
    }
    setUploadingImage(true)
    try {
      for (const file of Array.from(files).slice(0, room)) {
        if (file.size > 8 * 1024 * 1024) {
          toast.error(`${file.name} 超过 8 MB，已跳过`)
          continue
        }
        const res = await uploadChatImage(file)
        setAttachedImages((prev) => [...prev, { ...res, name: file.name }])
      }
    } catch (err) {
      toast.error((err as Error).message || '图片上传失败')
    } finally {
      setUploadingImage(false)
    }
  }

  const send = async (text?: string) => {
    const ask = (text ?? question).trim()
    const outgoing = attachedImages
    if ((!ask && outgoing.length === 0) || streaming) return
    setQuestion('')
    setAttachedImages([])

    // 只带正常完成的对话（错误/空回答不进上下文），最多最近 5 轮
    const history: ChatMessage[] = messages
      .filter((turn) => !turn.error && turn.content.trim())
      .map((turn) => ({ role: turn.role, content: turn.content }))
      .slice(-10)

    const id = `turn-${++seq.current}`
    const askedSearchAll = searchAll
    setMessages((prev) => [
      ...prev,
      { id: `${id}-q`, role: 'user', content: ask, images: outgoing.map((item) => item.url) },
      { id, role: 'assistant', content: '', done: false },
    ])

    setStreaming(true)
    const controller = new AbortController()
    abortRef.current = controller
    try {
      // 给「正在检索资料…」一个能被看见的最小停留，避免答案瞬间糊上来
      await new Promise((resolve) => window.setTimeout(resolve, 650))
      if (controller.signal.aborted) throw new DOMException('Aborted', 'AbortError')
      await chatStream(
        {
          question: ask,
          ...(outgoing.length ? { image_ids: outgoing.map((item) => item.img_id) } : {}),
          search_all: askedSearchAll,
          history,
          ...(askedSearchAll
            ? {}
            : scopeKbId
              ? { kb_id: scopeKbId }
              : current
                ? { kb_id: current.id }
                : {}),
          ...(modelId ? { model_id: modelId } : {}),
          ...(conversationId ? { conversation_id: conversationId } : {}),
        },
        {
          onConversation: (info) => {
            if (!info.id) return
            setConversationId(info.id)
            setConversationTitle(info.title)
            const next = new URLSearchParams(searchParams)
            next.set('c', info.id)
            setSearchParams(next, { replace: true })
            void refreshConversations()
          },
          onSources: (items, groups, plan) =>
            patchTurn(id, {
              sources: items,
              groups,
              plan,
              multiKb: askedSearchAll || groups.length > 1 || plan.cross_kb,
            }),
          onReminder: (items) => patchTurn(id, { reminders: items }),
          onDelta: (delta) =>
            setMessages((prev) =>
              prev.map((turn) =>
                turn.id === id ? { ...turn, content: turn.content + delta } : turn,
              ),
            ),
          onNoContext: (info) => patchTurn(id, { noContext: info }),
          onNotice: (detail) => patchTurn(id, { notice: detail }),
          onError: (detail) => {
            patchTurn(id, { error: detail })
            toast.error(detail)
          },
          onDone: (info) => {
            patchTurn(id, {
              done: true,
              ...(info.citation_ok
                ? {}
                : { notice: '回答中的引用编号无效，已降级为普通文本' }),
            })
            void refreshConversations()
          },
        },
        controller.signal,
      )
    } catch (err) {
      if ((err as Error).name !== 'AbortError') {
        const detail = (err as Error).message || '请求失败'
        patchTurn(id, { error: detail })
        toast.error(detail)
      }
    } finally {
      patchTurn(id, {
        done: true,
        ...(controller.signal.aborted ? { stopped: true } : {}),
      })
      setStreaming(false)
      abortRef.current = null
    }
  }

  // 概览页的大提问框带 ?q= 跳过来：直接发一次后清掉参数，刷新不重复发送
  useEffect(() => {
    if (!ready || askedFromUrl.current) return
    const q = searchParams.get('q')?.trim()
    if (!q) return
    askedFromUrl.current = true
    const next = new URLSearchParams(searchParams)
    next.delete('q')
    setSearchParams(next, { replace: true })
    void send(q)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, searchParams, setSearchParams])

  const stop = () => abortRef.current?.abort()

  const toggleCollapsed = (turnId: string) =>
    setCollapsed((prev) => ({ ...prev, [turnId]: !prev[turnId] }))

  const toggleCard = (key: string) =>
    setOpenCards((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })

  /** 点击正文 [n]：展开来源面板、滚到卡片并高亮。 */
  const focusSource = (turnId: string, chunkId: string) => {
    const key = `${turnId}:${chunkId}`
    setCollapsed((prev) => ({ ...prev, [turnId]: false }))
    setOpenCards((prev) => {
      const next = new Set(prev)
      next.add(key)
      return next
    })
    setActiveCite({ turnId, chunkId })

    window.setTimeout(() => {
      sourceRefs.current.get(key)?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
    }, 40)

    if (citeTimer.current) window.clearTimeout(citeTimer.current)
    citeTimer.current = window.setTimeout(() => setActiveCite(null), 2000)
  }

  const retryReminder = async (reminder: ChatReminder) => {
    setBusyReminder(`retry:${reminder.wrong_answer_id}`)
    try {
      const session = await retryWrongAnswers([reminder.wrong_answer_id])
      navigate(`/practice?session=${session.id}`)
    } catch (err) {
      toast.error((err as Error).message)
    } finally {
      setBusyReminder(null)
    }
  }

  const masterReminder = async (turnId: string, reminder: ChatReminder) => {
    setBusyReminder(`master:${reminder.wrong_answer_id}`)
    try {
      await masterWrongAnswer(reminder.wrong_answer_id)
      setMessages((prev) =>
        prev.map((turn) =>
          turn.id === turnId
            ? {
                ...turn,
                reminders: (turn.reminders ?? []).filter(
                  (item) => item.wrong_answer_id !== reminder.wrong_answer_id,
                ),
              }
            : turn,
        ),
      )
      toast.success('已标记为掌握')
    } catch (err) {
      toast.error((err as Error).message)
    } finally {
      setBusyReminder(null)
    }
  }

  return (
    <section className="page chat-page">
      <header className="page-head">
        <div>
          <h1>问答</h1>
          <p className="page-sub">先在你的资料里查找，回答会用角标标出依据，点角标就能看原文。</p>
        </div>
      </header>

      <div className="chat-shell">
        <div className="chat-scope chat-sessions">
          <span className="chat-scope-label">
            <History size={13} /> 会话
          </span>
          <select
            className="select chat-scope-select"
            value={conversationId}
            onChange={(event) => {
              const id = event.target.value
              if (id) void openConversation(id)
              else startNewSession()
            }}
            disabled={streaming || loadingConversation}
            title="切换历史会话"
            aria-label="历史会话"
          >
            <option value="">新会话</option>
            {conversations.map((item) => (
              <option key={item.id} value={item.id}>
                {item.title || '未命名会话'}（{item.message_count} 条）
              </option>
            ))}
          </select>
          <Button
            size="sm"
            variant="ghost"
            icon={<Plus size={13} />}
            disabled={streaming}
            onClick={startNewSession}
          >
            新建会话
          </Button>
          {conversationId && (
            <Button
              size="sm"
              variant="ghost"
              icon={<Trash2 size={13} />}
              disabled={streaming}
              onClick={() => void removeConversation()}
            >
              删除
            </Button>
          )}
          {loadingConversation && (
            <span className="muted" style={{ fontSize: 12 }}>
              读取中…
            </span>
          )}
        </div>

        <div className="chat-scope">
          <span className="chat-scope-label">
            <BookOpen size={13} /> 提问范围
          </span>
          <select
            className="select chat-scope-select"
            value={searchAll ? '' : scopeKbId}
            onChange={(event) => setScopeKbId(event.target.value)}
            disabled={streaming || searchAll || kbs.length === 0}
            title="选择本次提问使用的知识库"
            aria-label="提问范围知识库"
          >
            {kbs.length === 0 && <option value="">尚未创建知识库</option>}
            {kbs.map((kb) => (
              <option key={kb.id} value={kb.id}>
                {kb.name}
                {kb.id === current?.id ? '（默认）' : ''}
              </option>
            ))}
          </select>
          <span className="chat-scope-label">
            <Cpu size={13} /> 模型
          </span>
          <select
            className="select chat-scope-select"
            value={modelId}
            onChange={(event) => setModelId(event.target.value)}
            disabled={streaming || llmModels.length === 0}
            title="选择本次回答使用的模型（仅列出测试通过的模型）"
            aria-label="回答模型"
          >
            {llmModels.length === 0 && <option value="">未配置可用模型</option>}
            {llmModels.map((model) => (
              <option key={model.id} value={model.id}>
                {model.name}
                {model.is_default ? '（默认）' : ''}
                {model.vision ? '（视图解析）' : ''}
              </option>
            ))}
          </select>
          <label className="chat-all">
            <Switch
              checked={searchAll}
              onChange={setSearchAll}
              label="搜索全部知识库"
              disabled={streaming}
            />
            <span>搜索全部知识库</span>
          </label>
        </div>

        <div className="card chat-panel">
          <div className="thread" ref={threadRef}>
            {messages.length === 0 ? (
              <div className="thread-empty">
                <span className="orb">
                  <MessageSquareText size={19} />
                </span>
                <h3>问问你的知识库</h3>
                <p>
                  答案会先检索当前范围；有命中时附上来源卡片，正文里的 [n] 可以直接点开对应片段。
                </p>
                <div className="chat-examples">
                  {SUGGESTIONS.map((item) => (
                    <button
                      key={item}
                      type="button"
                      className="chip"
                      onClick={() => {
                        setQuestion(item)
                        inputRef.current?.focus()
                      }}
                    >
                      {item}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              messages.map((turn) => (
                <div key={turn.id} className={`chat-msg is-${turn.role}`}>
                  {turn.role === 'user' ? (
                    (() => {
                      const parsed = splitUserContent(turn.content)
                      // 本轮刚发出的图片走 turn.images；历史会话从正文里解析。
                      const images = turn.images?.length ? turn.images : parsed.images
                      const text = turn.images?.length ? turn.content.trim() : parsed.text
                      return (
                        <>
                          {images.length ? (
                            <div className="chat-q-images">
                              {images.map((src) => (
                                <img key={src} src={src} alt="上传的图片" />
                              ))}
                            </div>
                          ) : null}
                          {text ? <p className="chat-q">{text}</p> : null}
                        </>
                      )
                    })()
                  ) : (
                    <div className={turn.done ? 'chat-a' : 'chat-a is-streaming'}>
                      {turn.noContext &&
                        (turn.noContext.reason === 'empty' ? (
                          <div className="chat-kb">
                            <BookOpen size={14} />
                            <div className="chat-kb-body">
                              <p className="chat-kb-title">
                                知识库中还没有资料，以下为 AI 通用知识回答
                              </p>
                            </div>
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={() => navigate('/library')}
                            >
                              去知识库
                            </Button>
                          </div>
                        ) : (
                          <div className="chat-empty is-no_match">
                            <p className="chat-empty-title">
                              <SearchX size={14} />
                              当前范围没有相关资料
                            </p>
                            {turn.noContext.detail && (
                              <p className="chat-empty-detail">{turn.noContext.detail}</p>
                            )}
                          </div>
                        ))}

                      {turn.content ? (
                        <MarkdownView
                          markdown={linkCitations(turn.content, turn.sources ?? [])}
                          sources={toNoteSources(turn.sources)}
                          onCite={(chunkId) => focusSource(turn.id, chunkId)}
                        />
                      ) : (
                        !turn.done &&
                        !turn.error && (
                          <p className="chat-waiting">
                            <Loader2 size={13} className="spin" />
                            {turn.noContext ? '正在用通用知识回答…' : '正在检索资料…'}
                          </p>
                        )
                      )}

                      {turn.error && (
                        <p className="chat-hint is-error">
                          <TriangleAlert size={13} /> {turn.error}
                        </p>
                      )}

                      {turn.notice && (
                        <p className="chat-hint is-warn">
                          <TriangleAlert size={13} /> {turn.notice}
                        </p>
                      )}

                      {turn.stopped && !turn.error && (
                        <p className="chat-hint">已停止生成。</p>
                      )}

                      {turn.sources && turn.sources.length > 0 && (
                        <SourcePanel
                          turn={turn}
                          collapsed={collapsed[turn.id] ?? false}
                          activeCite={activeCite}
                          openCards={openCards}
                          onTogglePanel={() => toggleCollapsed(turn.id)}
                          onToggleCard={toggleCard}
                          registerRef={(key, el) => {
                            if (el) sourceRefs.current.set(key, el)
                            else sourceRefs.current.delete(key)
                          }}
                        />
                      )}

                      {turn.reminders && turn.reminders.length > 0 && (
                        <div className="chat-reminder">
                          <div className="chat-reminder-head">
                            <TriangleAlert size={13} />
                            错题提醒
                            <span className="chat-reminder-count">
                              {turn.reminders.length}
                            </span>
                          </div>
                          {turn.reminders.map((reminder) => {
                            const retryKey = `retry:${reminder.wrong_answer_id}`
                            const masterKey = `master:${reminder.wrong_answer_id}`
                            return (
                              <div className="chat-reminder-item" key={reminder.wrong_answer_id}>
                                <div className="chat-reminder-body">
                                  <p className="chat-reminder-stem">
                                    {reminder.stem || '（题目快照已丢失）'}
                                  </p>
                                  <p className="chat-reminder-meta">
                                    错 {reminder.wrong_count} 次 · 最近错误{' '}
                                    {formatRelative(reminder.last_wrong_at)}
                                  </p>
                                </div>
                                <div className="chat-reminder-actions">
                                  <Button
                                    size="sm"
                                    variant="ghost"
                                    loading={busyReminder === retryKey}
                                    disabled={busyReminder !== null}
                                    onClick={() => void retryReminder(reminder)}
                                  >
                                    重练这一题
                                  </Button>
                                  <Button
                                    size="sm"
                                    variant="ghost"
                                    loading={busyReminder === masterKey}
                                    disabled={busyReminder !== null}
                                    onClick={() => void masterReminder(turn.id, reminder)}
                                  >
                                    标记已掌握
                                  </Button>
                                </div>
                              </div>
                            )
                          })}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              ))
            )}
            <div ref={bottomRef} />
          </div>

          {attachedImages.length > 0 && (
            <div className="composer-images">
              {attachedImages.map((item) => (
                <span key={item.img_id} className="composer-image">
                  <img src={item.url} alt={item.name} />
                  <button
                    type="button"
                    aria-label="移除图片"
                    onClick={() =>
                      setAttachedImages((prev) =>
                        prev.filter((img) => img.img_id !== item.img_id),
                      )
                    }
                  >
                    ×
                  </button>
                </span>
              ))}
            </div>
          )}
          <div className="composer">
            <input
              ref={imageInputRef}
              type="file"
              accept="image/png,image/jpeg,image/webp,image/gif"
              multiple
              hidden
              onChange={(event) => {
                void addImages(event.target.files)
                event.target.value = ''
              }}
            />
            <button
              type="button"
              className="composer-image-btn"
              onClick={pickImages}
              disabled={streaming || uploadingImage}
              title={
                canAttachImages
                  ? '上传图片（本轮使用视图解析模型）'
                  : '请先选择「视图解析」模型'
              }
              aria-label="上传图片"
            >
              {uploadingImage ? (
                <Loader2 size={16} className="spin" />
              ) : (
                <ImagePlus size={16} />
              )}
            </button>
            <input
              ref={inputRef}
              className="input"
              value={question}
              onChange={(event) => setQuestion(event.target.value)}
              placeholder={streaming ? '回答生成中…' : '提一个具体问题…'}
              aria-label="提问"
              disabled={streaming}
              onKeyDown={(event) => {
                if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
                  event.preventDefault()
                  void send()
                }
              }}
            />
            {streaming ? (
              <Button variant="ghost" size="sm" icon={<Square size={13} />} onClick={stop}>
                停止
              </Button>
            ) : (
              <Button
                variant="primary"
                className="composer-send"
                aria-label="发送"
                title="发送"
                disabled={!question.trim() && attachedImages.length === 0}
                onClick={() => void send()}
                icon={<ArrowUp size={17} />}
              />
            )}
          </div>
        </div>
      </div>
    </section>
  )
}

interface SourcePanelProps {
  turn: Turn
  collapsed: boolean
  activeCite: { turnId: string; chunkId: string } | null
  openCards: Set<string>
  onTogglePanel: () => void
  onToggleCard: (key: string) => void
  registerRef: (key: string, el: HTMLDivElement | null) => void
}

/** 来源面板：整体可折叠；卡片片段默认两行，可展开。 */
function SourcePanel({
  turn,
  collapsed,
  activeCite,
  openCards,
  onTogglePanel,
  onToggleCard,
  registerRef,
}: SourcePanelProps) {
  const groups = buildSourceGroups(turn)

  return (
    <div className="chat-sources">
      <button
        type="button"
        className="chat-sources-head"
        onClick={onTogglePanel}
        aria-expanded={!collapsed}
        title={turn.plan?.reason || undefined}
      >
        <Quote size={10} />
        来源 {turn.sources?.length ?? 0}
        {turn.multiKb && (
          <span className="chat-sources-sub">· {groups.length} 个知识库</span>
        )}
        <ChevronDown size={12} className={collapsed ? '' : 'is-open'} />
      </button>

      {!collapsed && (
        <div className="chat-source-list">
          {groups.map((group) => (
            <div className="chat-source-group" key={group.key}>
              {turn.multiKb && (
                <div className="chat-source-group-head">
                  <span className="chat-source-group-name">{group.kbName}</span>
                  <span>{group.items.length} 条命中</span>
                </div>
              )}
              {group.items.map((source) => {
                const key = `${turn.id}:${source.chunk_id}`
                const open = openCards.has(key)
                const active =
                  activeCite?.turnId === turn.id && activeCite.chunkId === source.chunk_id
                return (
                  <div
                    key={key}
                    ref={(el) => registerRef(key, el)}
                    className={`chat-source${active ? ' is-cite-target' : ''}`}
                  >
                    <button
                      type="button"
                      className="chat-source-head"
                      onClick={() => onToggleCard(key)}
                      aria-expanded={open}
                    >
                      <span className="mono chat-source-idx">[{source.index}]</span>
                      <FileText size={11} />
                      <span className="chat-source-name">
                        {source.document_name ?? '（来源已删除）'}
                        {source.page ? ` · 第 ${source.page} 页` : ''}
                      </span>
                      <ChevronDown size={12} className={open ? 'is-open' : ''} />
                    </button>
                    <div className="chat-source-sub">
                      <span className="chat-source-kb">{source.kb_name}</span>
                      {source.vector_sim != null && (
                        <span className="chat-source-metric">
                          相似度 {source.vector_sim.toFixed(3)}
                        </span>
                      )}
                      <span className="chat-source-metric">
                        得分 {source.score.toFixed(3)}
                      </span>
                    </div>
                    <p className={`chat-source-snippet${open ? ' is-open' : ''}`}>
                      {source.snippet}
                    </p>
                  </div>
                )
              })}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
