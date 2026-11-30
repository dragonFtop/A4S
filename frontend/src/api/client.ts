// 浏览器开发态走 Vite 的 /api 代理；Tauri 安装包通过 .env.desktop 指向本地 sidecar。
const BASE = (import.meta.env.VITE_API_BASE as string | undefined) || '/api'

/** 给图片、下载等不能走 fetch 封装的地址补上同一个后端前缀。 */
export function apiUrl(path: string): string {
  return `${BASE}${path}`
}

/**
 * 单进程单用户的本地应用：不再有登录态与空间上下文。
 * 所有 JSON 请求共用这一组头；401 直接抛错，由页面自己提示，不做跳转。
 */
export function authHeaders(): Record<string, string> {
  return { 'Content-Type': 'application/json' }
}

export class ApiError extends Error {
  status: number
  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
}

function errorDetail(body: unknown, status: number): string {
  if (body && typeof body === 'object' && 'detail' in body) {
    const detail = (body as { detail?: unknown }).detail
    if (typeof detail === 'string' && detail) return detail
  }
  return `请求失败（${status}）`
}

async function request<T>(path: string, init?: RequestInit, jsonHeaders = true): Promise<T> {
  const extra = (init?.headers as Record<string, string> | undefined) ?? {}
  const res = await fetch(`${BASE}${path}`, {
    ...init,
    headers: jsonHeaders ? { ...authHeaders(), ...extra } : { ...extra },
  })
  if (!res.ok) {
    const body: unknown = await res.json().catch(() => ({}))
    throw new ApiError(errorDetail(body, res.status), res.status)
  }
  if (res.status === 204) return undefined as T
  return (await res.json()) as T
}

export function apiGet<T>(path: string): Promise<T> {
  return request<T>(path)
}

export function apiPost<T>(path: string, body?: unknown): Promise<T> {
  return request<T>(path, {
    method: 'POST',
    body: body === undefined ? undefined : JSON.stringify(body),
  })
}

export function apiPut<T>(path: string, body?: unknown): Promise<T> {
  return request<T>(path, {
    method: 'PUT',
    body: body === undefined ? undefined : JSON.stringify(body),
  })
}

export function apiPatch<T>(path: string, body?: unknown): Promise<T> {
  return request<T>(path, {
    method: 'PATCH',
    body: body === undefined ? undefined : JSON.stringify(body),
  })
}

export function apiDelete<T>(path: string): Promise<T> {
  return request<T>(path, { method: 'DELETE' })
}

/** multipart 上传：不能带 Content-Type，浏览器要自己加 boundary */
export function apiUpload<T>(path: string, form: FormData): Promise<T> {
  return request<T>(path, { method: 'POST', body: form }, false)
}

/** 查询串：空值与空串一律跳过，避免 `?kb_id=` 这类无意义参数。 */
function qs(params: Record<string, string | number | boolean | undefined | null>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue
    search.set(key, String(value))
  }
  const suffix = search.toString()
  return suffix ? `?${suffix}` : ''
}

/* ---------------- SSE ---------------- */

type SseHandler = (event: string, data: Record<string, unknown>) => void

/**
 * POST 方式的 SSE 只能用 fetch 手动读流；EventSource 不支持 POST body。
 * 事件块以空行分隔，`event:` / `data:` 各取最后一行（data 为单行 JSON）。
 */
async function streamSse(
  path: string,
  body: unknown,
  signal: AbortSignal | undefined,
  onEvent: SseHandler,
): Promise<void> {
  const res = await fetch(`${BASE}${path}`, {
    method: 'POST',
    headers: authHeaders(),
    body: JSON.stringify(body),
    signal,
  })
  if (!res.ok || !res.body) {
    const payload: unknown = await res.json().catch(() => ({}))
    throw new ApiError(errorDetail(payload, res.status), res.status)
  }

  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    let splitAt = buffer.indexOf('\n\n')
    while (splitAt >= 0) {
      const block = buffer.slice(0, splitAt)
      buffer = buffer.slice(splitAt + 2)
      splitAt = buffer.indexOf('\n\n')

      let event = ''
      let data = ''
      for (const line of block.split('\n')) {
        if (line.startsWith('event:')) event = line.slice(6).trim()
        else if (line.startsWith('data:')) data = line.slice(5).trim()
      }
      if (!event) continue

      let parsed: Record<string, unknown> = {}
      if (data) {
        try {
          const value: unknown = JSON.parse(data)
          if (value && typeof value === 'object') parsed = value as Record<string, unknown>
        } catch {
          // 单条事件解析失败不中断整条流
        }
      }
      onEvent(event, parsed)
    }
  }
}

/* ---------------- 系统 ---------------- */

export interface Health {
  status: string
  version: string
  env: string
  db: boolean
  llm_configured: boolean
  mineru_available: boolean
  libreoffice_available: boolean
}

export const getHealth = () => apiGet<Health>('/health')

/* ---------------- 知识库 ---------------- */

export interface KbItem {
  id: string
  name: string
  description: string
  embedding_provider: string
  embedding_model: string
  dim: number
  metric: string
  normalized: boolean
  /** 该库实测的相似度阈值；检索时低于它不算命中 */
  threshold: number
  threshold_meta: Record<string, unknown>
  status: string
  index_build_id: string
  index_table: string
  created_at: string
  archived_at: string | null
  document_count: number
  chunk_count: number
}

export interface RebuildJob {
  state: 'idle' | 'running' | 'done' | 'failed'
  total: number
  done: number
  message: string
  started_at: string | null
  finished_at: string | null
}

/** 索引状态：维度以 KB 自身记录为准，与向量表不一致时需要重建。 */
export interface IndexStatus {
  enabled: boolean
  dim: number
  chunk_count: number
  vector_count: number
  needs_rebuild: boolean
  compatible: boolean
  job: RebuildJob
}

export interface TestResult {
  ok: boolean
  message: string
  dim?: number
  detail?: string
}

export const listKbs = (includeArchived = false) =>
  apiGet<KbItem[]>(`/kbs${qs({ include_archived: includeArchived })}`)

export const createKb = (body: {
  name: string
  description?: string
  embedding_provider: string
  embedding_model: string
  dim: number
  metric?: string
  normalized?: boolean
}) => apiPost<KbItem>('/kbs', body)

export const getKb = (id: string) => apiGet<KbItem>(`/kbs/${id}`)

export const updateKb = (id: string, body: { name?: string; description?: string }) =>
  apiPatch<KbItem>(`/kbs/${id}`, body)

export const deleteKb = (id: string) =>
  apiDelete<{ deleted: boolean; documents: number; chunks: number }>(`/kbs/${id}`)

export const archiveKb = (id: string) => apiPost<KbItem>(`/kbs/${id}/archive`)

export const rebuildKb = (id: string) => apiPost<RebuildJob>(`/kbs/${id}/rebuild`)

export const getIndexStatus = (id: string) => apiGet<IndexStatus>(`/kbs/${id}/index`)

/** 用当前或调用方覆盖的嵌入参数真实跑一次 embed，返回实测维度。 */
export const testKbConnection = (
  id: string,
  overrides: {
    embedding_provider?: string
    embedding_model?: string
    dim?: number
    base_url?: string
    api_key?: string
  } = {},
) => apiPost<TestResult>(`/kbs/${id}/test-connection`, overrides)

/* ---------------- 资料 ---------------- */

export interface DocumentItem {
  id: string
  kb_id: string
  source_name: string
  source_type: string
  doc_kind: string
  status: string
  char_count: number
  page_count: number
  size: number
  chunk_count: number
  error: string | null
  created_at: string
  ready_at: string | null
  generation_meta: Record<string, unknown>
}

export interface UploadResultItem {
  source_name: string
  status: 'ingested' | 'skipped' | 'failed'
  document_id: string | null
  reason: string | null
  /** status=skipped 时回带同 KB 内的冲突资料 */
  existing?: DocumentItem
}

export interface UploadResult {
  items: UploadResultItem[]
}

export interface ChunkImage {
  img_id: string
  page: number | null
}

export interface ChunkItem {
  id: string
  chunk_index: number
  content: string
  page: number | null
  char_start: number
  char_end: number
  heading_path: string
  is_table: boolean
  is_code: boolean
  /** 课件里与该片段关联的图示 */
  images: ChunkImage[]
}

export const listDocuments = (kbId: string, status?: string) =>
  apiGet<DocumentItem[]>(`/documents${qs({ kb_id: kbId, status })}`)

export function uploadDocuments(files: File[], kbId: string) {
  const form = new FormData()
  files.forEach((file) => form.append('files', file))
  form.append('kb_id', kbId)
  return apiUpload<UploadResult>('/documents/upload', form)
}

export const pasteDocument = (body: { kb_id: string; title: string; text: string }) =>
  apiPost<UploadResultItem>('/documents/paste', body)

export const deleteDocument = (id: string) =>
  apiDelete<{ deleted: boolean; chunks: number; affected_wrong_answers: number }>(
    `/documents/${id}`,
  )

export const listChunks = (id: string) => apiGet<ChunkItem[]>(`/documents/${id}/chunks`)

export const retryDocument = (id: string) =>
  apiPost<DocumentItem>(`/documents/${id}/retry`)

/* ---------------- 问答（SSE） ---------------- */

export interface Citation {
  index: number
  chunk_id: string
  document_id: string | null
  document_name: string | null
  snippet: string
  page: number | null
  score: number
  vector_sim: number | null
  kb_id: string
  kb_name: string
}

export interface ChatMessage {
  role: 'user' | 'assistant'
  content: string
}

export interface ChatRequest {
  question: string
  /** 当前选中的知识库；不传时由后端路由决定 */
  kb_id?: string
  /** 显式圈定多个知识库，优先级高于单库 */
  kb_ids?: string[]
  search_all?: boolean
  /** 本次回答使用的 LLM；不传或不可用时回退全局默认 */
  model_id?: string
  /** 本次提问附带的上传图片（先调用 uploadChatImage 拿 img_id） */
  image_ids?: string[]
  /** 继续已有会话；不传时后端新建并通过 `conversation` 事件下发 id */
  conversation_id?: string
  history: ChatMessage[]
}

export interface ChatImageUpload {
  img_id: string
  url: string
}

/** 问答附图：先上传拿 img_id，提问时随 image_ids 一起发送。 */
export function uploadChatImage(file: File): Promise<ChatImageUpload> {
  const form = new FormData()
  form.append('file', file)
  return apiUpload<ChatImageUpload>('/chat/images', form)
}

/** 历史会话摘要 */
export interface ChatConversationBrief {
  id: string
  title: string
  kb_id: string | null
  created_at: string
  updated_at: string
  message_count: number
}

export interface StoredChatMessage {
  id: string
  role: 'user' | 'assistant'
  content: string
  citations: Citation[]
  created_at: string
}

export interface ChatConversationDetail extends ChatConversationBrief {
  messages: StoredChatMessage[]
}

export const listConversations = () =>
  apiGet<ChatConversationBrief[]>('/chat/conversations')

export const getConversation = (id: string) =>
  apiGet<ChatConversationDetail>(`/chat/conversations/${id}`)

export const deleteConversation = (id: string) =>
  apiDelete<{ deleted: boolean }>(`/chat/conversations/${id}`)

/** 命中片段关联的错题：附带提醒，不占 [n] 编号。 */
export interface ChatReminder {
  wrong_answer_id: string
  question_id: string | null
  stem: string
  wrong_count: number
  last_wrong_at: string | null
  chunk_id: string
  kb_id?: string
}

/**
 * 检索不到内容时后端发来的说明。
 * empty    知识库里还没有任何片段 → 整页提示一次，引导去导入
 * no_match 有片段但都不相关（或超出当前范围）→ 引导换说法 / 放宽范围
 */
export interface NoContextInfo {
  reason: 'empty' | 'no_match'
  detail: string
  /** 后端是否继续用通用知识作答 */
  fallback: boolean
}

/** 跨库检索的分组命中：每库本轮召回了几条。 */
export interface SourceGroup {
  kb_id: string
  kb_name: string
  hits: number
  source: string
}

export interface ChatHandlers {
  /** 本次会话 id（新会话第一次提问时下发） */
  onConversation?: (info: { id: string; title: string }) => void
  onSources?: (
    items: Citation[],
    groups: SourceGroup[],
    plan: { source: string; reason: string; cross_kb: boolean },
  ) => void
  onReminder?: (items: ChatReminder[]) => void
  onDelta?: (text: string) => void
  onNoContext?: (info: NoContextInfo) => void
  /** 回答里出现越界引用编号，已被后端降级为普通文本 */
  onNotice?: (detail: string) => void
  onError?: (detail: string) => void
  onDone?: (info: { citation_ok: boolean; citations: number }) => void
}

export async function chatStream(
  body: ChatRequest,
  handlers: ChatHandlers,
  signal?: AbortSignal,
): Promise<void> {
  await streamSse('/chat', body, signal, (event, data) => {
    if (event === 'conversation') {
      handlers.onConversation?.({
        id: typeof data.id === 'string' ? data.id : '',
        title: typeof data.title === 'string' ? data.title : '',
      })
    } else if (event === 'sources') {
      const plan = (data.plan as
        | { source: string; reason: string; cross_kb: boolean }
        | undefined) ?? { source: '', reason: '', cross_kb: false }
      handlers.onSources?.(
        (data.items as Citation[] | undefined) ?? [],
        (data.groups as SourceGroup[] | undefined) ?? [],
        plan,
      )
    } else if (event === 'reminder') {
      handlers.onReminder?.((data.items as ChatReminder[] | undefined) ?? [])
    } else if (event === 'delta') {
      handlers.onDelta?.(typeof data.text === 'string' ? data.text : '')
    } else if (event === 'no_context') {
      handlers.onNoContext?.({
        reason: data.reason === 'empty' ? 'empty' : 'no_match',
        detail: typeof data.detail === 'string' ? data.detail : '',
        fallback: Boolean(data.fallback),
      })
    } else if (event === 'notice') {
      handlers.onNotice?.(typeof data.detail === 'string' ? data.detail : '')
    } else if (event === 'error') {
      handlers.onError?.(
        typeof data.detail === 'string' ? data.detail : '生成失败',
      )
    } else if (event === 'done') {
      handlers.onDone?.({
        citation_ok: Boolean(data.citation_ok),
        citations: Number(data.citations ?? 0),
      })
    }
  })
}

/* ---------------- 练习 ---------------- */

export type QuestionType = 'single' | 'multiple' | 'judge' | 'short'

export interface PracticeQuestion {
  id: string
  kb_id: string
  type: QuestionType
  stem: string
  options: string[]
  source_chunk_ids: string[]
}

/** 出题完成后的预览：带答案与解析，确认后再组卷。 */
export interface QuestionPreview extends PracticeQuestion {
  answer: string
  explanation: string
}

export interface PracticeMeta {
  types: QuestionType[]
  count: { min: number; max: number; default: number }
  kbs: Array<{ id: string; name: string; document_count: number; chunk_count: number }>
  stats: { questions: number; wrongs: number; due: number }
}

export interface GenerateBody {
  kb_id: string
  document_ids?: string[]
  recent_days?: number
  count?: number
  types?: QuestionType[]
}

export interface GenerateJob {
  job_id: string
  state: 'pending' | 'running' | 'done' | 'failed'
  total: number
  done: number
  message: string
  started_at: string | null
  finished_at: string | null
  kb_id?: string
  question_ids: string[]
  error?: string | null
  questions?: QuestionPreview[]
}

export interface PracticeAnswer {
  question_id: string
  user_answer: string
  is_correct: boolean | null
  self_grade: 'correct' | 'partial' | 'wrong' | null
  status: 'correct' | 'wrong' | 'unanswered' | 'pending'
}

export interface PracticeSession {
  id: string
  kb_id: string
  mode: 'kb' | 'manual' | 'recent' | 'wrong_review'
  status: 'draft' | 'in_progress' | 'submitted'
  score: number
  started_at: string
  finished_at: string | null
  questions: PracticeQuestion[]
  answers: PracticeAnswer[]
}

export interface SessionBrief {
  id: string
  kb_id: string
  mode: PracticeSession['mode']
  status: PracticeSession['status']
  score: number
  started_at: string
  finished_at: string | null
  question_count: number
}

export interface SubmitResult {
  session_id: string
  score: number
  correct: number
  wrong: number
  unanswered: number
  pending: number
  results: Array<
    PracticeQuestion & {
      answer: string
      explanation: string
      user_answer: string
      status: PracticeAnswer['status']
      is_correct: boolean | null
    }
  >
}

export interface WrongAnswerItem {
  id: string
  kb_id: string
  question_id: string | null
  stem: string
  options: string[]
  answer: string
  explanation: string
  source_chunk_ids: string[]
  user_answer: string
  wrong_count: number
  last_wrong_at: string | null
  first_wrong_at: string | null
  manual_mastered: boolean
  fsrs_due_at: string | null
  fsrs_state: string
}

export const getPracticeMeta = (kbId?: string) =>
  apiGet<PracticeMeta>(`/practice/meta${qs({ kb_id: kbId })}`)

export const generateQuestions = (body: GenerateBody) =>
  apiPost<GenerateJob>('/practice/generate', body)

export const getGenerateJob = (jobId: string) =>
  apiGet<GenerateJob>(`/practice/jobs/${jobId}`)

export const createPracticeSession = (body: {
  kb_id: string
  mode?: PracticeSession['mode']
  question_ids: string[]
}) => apiPost<PracticeSession>('/practice/sessions', body)

export const listPracticeSessions = (kbId?: string, limit = 20) =>
  apiGet<SessionBrief[]>(`/practice/sessions${qs({ kb_id: kbId, limit })}`)

export const getPracticeSession = (id: string) =>
  apiGet<PracticeSession>(`/practice/sessions/${id}`)

export const savePracticeAnswer = (
  sessionId: string,
  body: {
    question_id: string
    user_answer: string
    self_grade?: PracticeAnswer['self_grade']
  },
) => apiPost<PracticeAnswer>(`/practice/sessions/${sessionId}/answers`, body)

export const submitPractice = (
  sessionId: string,
  answers: Array<{
    question_id: string
    user_answer: string
    self_grade?: PracticeAnswer['self_grade']
  }>,
) => apiPost<SubmitResult>(`/practice/sessions/${sessionId}/submit`, { answers })

export const deletePracticeSession = (id: string) =>
  apiDelete<{ deleted: string }>(`/practice/sessions/${id}`)

export const listWrongAnswers = (
  params: { kb_id?: string; include_mastered?: boolean; limit?: number } = {},
) => apiGet<WrongAnswerItem[]>(`/practice/wrong-answers${qs(params)}`)

export const masterWrongAnswer = (id: string) =>
  apiPost<{ id: string; manual_mastered: boolean }>(
    `/practice/wrong-answers/${id}/master`,
  )

export const unmasterWrongAnswer = (id: string) =>
  apiPost<{ id: string; manual_mastered: boolean }>(
    `/practice/wrong-answers/${id}/unmaster`,
  )

/** 已会、不再练：把这道错题从错题本里删掉（历史会话与统计快照不受影响）。 */
export const deleteWrongAnswer = (id: string) =>
  apiDelete<{ deleted: boolean }>(`/practice/wrong-answers/${id}`)

/** 从错题组卷：复用快照，不重新生成。 */
export const retryWrongAnswers = (ids: string[]) =>
  apiPost<PracticeSession>('/practice/retry', { wrong_answer_ids: ids })

export const getDue = (kbId?: string) =>
  apiGet<{ items: WrongAnswerItem[]; today_count: number }>(
    `/practice/due${qs({ kb_id: kbId })}`,
  )

/* ---------------- 概览 ---------------- */

export interface OverviewData {
  cards: {
    knowledge_bases: number
    documents: number
    questions: number
    wrongs: number
    due_today: number
  }
  recent_documents: Array<{
    id: string
    kb_id: string
    source_name: string
    source_type: string
    status: string
    chunk_count: number
    created_at: string
    ready_at: string | null
  }>
  recent_due: Array<{
    wrong_answer_id: string
    kb_id: string
    stem: string
    wrong_count: number
    fsrs_due_at: string
  }>
  empty: boolean
}

export const getOverview = (kbId?: string) =>
  apiGet<OverviewData>(`/overview${qs({ kb_id: kbId })}`)

/* ---------------- 设置 ---------------- */

export interface AppSettings {
  llm: {
    provider: string
    base_url: string
    model: string
    temperature: number
    timeout: number
    api_key_set: boolean
  }
  smtp: {
    host: string
    port: number
    use_ssl: boolean
    user: string
    password_set: boolean
    from_addr: string
    to: string
  }
  scheduler: { enabled: boolean; day_of_week: string; hour: number; minute: number }
  /** 仅作为新建 KB 的默认值；已有 KB 的维度以 KB 自身记录为准 */
  embedding_defaults: {
    provider: string
    model: string
    dimension: number
    base_url: string
    api_key_set: boolean
  }
}

/** 部分更新：只提交改动过的分组与字段；密钥留空表示保持原值。 */
export interface SettingsUpdate {
  llm?: {
    provider?: string
    base_url?: string
    model?: string
    temperature?: number
    timeout?: number
    api_key?: string
  }
  smtp?: {
    host?: string
    port?: number
    use_ssl?: boolean
    user?: string
    password?: string
    from_addr?: string
    to?: string
  }
  scheduler?: { enabled?: boolean; day_of_week?: string; hour?: number; minute?: number }
  embedding_defaults?: {
    provider?: string
    model?: string
    dimension?: number
    base_url?: string
    api_key?: string
  }
}

export const getSettings = () => apiGet<AppSettings>('/settings')

export const updateSettings = (body: SettingsUpdate) =>
  apiPut<{ saved: string[]; settings: AppSettings }>('/settings', body)

export const testLlm = () => apiPost<TestResult>('/settings/test-llm')

export const testSmtp = () => apiPost<TestResult>('/settings/test-smtp')

/* ---------------- 可用模型列表 ---------------- */

export type ModelKind = 'llm' | 'embedding'
export type ModelStatus = 'untested' | 'ok' | 'failed'

export interface ModelProfile {
  id: string
  kind: ModelKind
  name: string
  provider: string
  base_url: string
  model: string
  dim: number | null
  /** 对话模型是否支持读图（用于 PPT 图示的文字说明） */
  vision: boolean
  /** 只有 status=ok 的模型才可被问答 / 新建知识库选用 */
  status: ModelStatus
  tested_at: string
  error: string
  api_key_set: boolean
  is_default: boolean
}

export interface ModelsResponse {
  llm: ModelProfile[]
  embedding: ModelProfile[]
  default_llm_id: string
  default_embedding_id: string
}

export const listModels = (kind?: ModelKind) =>
  apiGet<ModelsResponse>(`/models${qs({ kind })}`)

export const addModel = (body: {
  kind: ModelKind
  name: string
  provider: string
  base_url?: string
  model: string
  api_key?: string
  dim?: number | null
  vision?: boolean
}) => apiPost<ModelProfile>('/models', body)

export const updateModel = (
  id: string,
  body: {
    name?: string
    provider?: string
    base_url?: string
    model?: string
    api_key?: string
    dim?: number | null
    vision?: boolean
  },
) => apiPatch<ModelProfile>(`/models/${id}`, body)

export const deleteModel = (id: string) =>
  apiDelete<{ deleted: boolean }>(`/models/${id}`)

/** 真实跑一次推理 / embed：成功才会把状态置为 ok，进入可用模型列表。 */
export const testModel = (id: string) =>
  apiPost<{ ok: boolean; message: string; dim?: number; item: ModelProfile }>(
    `/models/${id}/test`,
  )

export const makeDefaultModel = (id: string) =>
  apiPost<{ ok: boolean; kind: ModelKind; default_id: string; item: ModelProfile }>(
    `/models/${id}/default`,
  )

/* ---------------- 笔记 ---------------- */

export type NoteStatus = 'draft' | 'confirmed'
export type NoteTemplate = 'outline' | 'concept' | 'code' | 'formula'

export interface NoteSourceItem {
  chunk_id: string
  document_id: string | null
  snippet: string
}

export interface NoteItem {
  id: string
  kb_id: string
  title: string
  markdown: string
  status: NoteStatus
  source_type: string
  template: NoteTemplate | null
  ai_model: string | null
  created_at: string
  updated_at: string
  confirmed_at: string | null
  sources: NoteSourceItem[]
}

export interface DraftJob {
  id: string
  state: 'running' | 'done' | 'failed'
  note_id: string | null
  message: string
  started_at: string | null
  finished_at: string | null
}

export const listNotes = (kbId?: string, status?: NoteStatus | '', limit?: number) =>
  apiGet<NoteItem[]>(`/notes${qs({ kb_id: kbId, status, limit })}`)

export const getNote = (id: string) => apiGet<NoteItem>(`/notes/${id}`)

export const createNote = (body: {
  kb_id: string
  title?: string
  markdown?: string
  template?: NoteTemplate | null
  source_type?: string
}) => apiPost<NoteItem>('/notes', body)

export const updateNote = (
  id: string,
  body: { title?: string; markdown?: string; template?: NoteTemplate | null },
) => apiPatch<NoteItem>(`/notes/${id}`, body)

export const deleteNote = (id: string) => apiDelete<{ deleted: string }>(`/notes/${id}`)

export const confirmNote = (id: string) => apiPost<NoteItem>(`/notes/${id}/confirm`)

export const draftNote = (body: {
  kb_id: string
  chunk_ids: string[]
  template?: NoteTemplate | null
  instruction?: string
}) => apiPost<DraftJob>('/notes/draft', body)

export const getDraftJob = (jobId: string) =>
  apiGet<DraftJob>(`/notes/drafts/${jobId}`)

/** 粘贴文本 → AI 整理起草 */
export const draftNoteText = (body: {
  kb_id: string
  title?: string
  text: string
  instruction?: string
  template?: NoteTemplate | null
}) => apiPost<DraftJob>('/notes/draft-text', body)

/** 上传资料 → 解析 + AI 整理起草 */
export const draftNoteUpload = (form: FormData) =>
  apiUpload<DraftJob>('/notes/draft-upload', form)

/* ---------------- 学习计划（单 Agent，SSE） ---------------- */

export interface PlanMeta {
  kbs: Array<{ id: string; name: string }>
  tools: string[]
  llm_configured: boolean
}

export interface PlanItem {
  id: string
  kb_id: string | null
  goal: string
  markdown: string
  meta: Record<string, unknown>
  created_at: string
}

export interface PlanHandlers {
  /** 一个阶段或一次工具调用的开始 / 结束 */
  onStep?: (step: { name: string; status: string; detail?: string }) => void
  onTool?: (tool: { name: string; result: Record<string, unknown> }) => void
  onDelta?: (text: string) => void
  onDone?: (planId: string) => void
  onError?: (detail: string) => void
}

export const getPlanMeta = () => apiGet<PlanMeta>('/plan/meta')

export const listPlans = (kbId?: string, limit = 20) =>
  apiGet<PlanItem[]>(`/plan${qs({ kb_id: kbId, limit })}`)

export const getPlan = (id: string) => apiGet<PlanItem>(`/plan/${id}`)

export const deletePlan = (id: string) => apiDelete<{ deleted: string }>(`/plan/${id}`)

/**
 * 规划用的 SSE：和问答同一个套路（POST + fetch 读流）。
 * 单 Agent 循环：规划 → 顺序调工具 → 成文，全程只有一条流。
 */
export async function planStream(
  body: { goal: string; kb_id?: string; horizon_days?: number },
  handlers: PlanHandlers,
  signal?: AbortSignal,
): Promise<void> {
  await streamSse('/plan', body, signal, (event, data) => {
    if (event === 'step') {
      handlers.onStep?.({
        name: typeof data.name === 'string' ? data.name : '',
        status: typeof data.status === 'string' ? data.status : '',
        detail: typeof data.detail === 'string' ? data.detail : undefined,
      })
    } else if (event === 'tool') {
      handlers.onTool?.({
        name: typeof data.name === 'string' ? data.name : '',
        result: (data.result as Record<string, unknown> | undefined) ?? {},
      })
    } else if (event === 'delta') {
      handlers.onDelta?.(typeof data.text === 'string' ? data.text : '')
    } else if (event === 'done') {
      handlers.onDone?.(typeof data.plan_id === 'string' ? data.plan_id : '')
    } else if (event === 'error') {
      handlers.onError?.(
        typeof data.detail === 'string' ? data.detail : '生成失败',
      )
    }
  })
}

/* ---------------- 回顾报告 ---------------- */

export interface ReviewReport {
  id: string
  kb_id: string | null
  window_days: number
  period_start: string
  period_end: string
  markdown: string
  metrics: Record<string, unknown>
  trigger: string
  push_status: string
  /** 后端当前仅返回 push_status；该字段保留供后续推送明细使用 */
  push_detail?: string
  created_at: string
}

export const listReviews = (kbId?: string, limit = 20) =>
  apiGet<ReviewReport[]>(`/reviews${qs({ kb_id: kbId, limit })}`)

/** 生成报告要等模型，慢一点正常；失败时后端走确定性模板，不会 500。 */
export const createReview = (body: {
  kb_id?: string
  window_days?: number
  trigger?: 'manual' | 'schedule'
}) => apiPost<ReviewReport>('/reviews', body)

export const deleteReview = (id: string) =>
  apiDelete<{ deleted: string }>(`/reviews/${id}`)

export const pushReview = (id: string) =>
  apiPost<{ ok: boolean; message: string; push_status: string }>(
    `/reviews/${id}/push`,
  )

/* ---------------- 定时任务 ---------------- */

export interface ScheduleState {
  enabled: boolean
  job_registered: boolean
  next_run: string | null
  cron: { day_of_week: string; hour: number; minute: number }
  note: string
}

export const getSchedule = () => apiGet<ScheduleState>('/schedule')

export const runScheduleNow = () =>
  apiPost<{
    ok: boolean
    message: string
    enabled?: boolean
    reports?: number
    pushed?: number
    failed?: Array<Record<string, unknown>>
  }>('/schedule/run')
