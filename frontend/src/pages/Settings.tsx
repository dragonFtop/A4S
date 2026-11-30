import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Boxes,
  Check,
  Clock,
  Cpu,
  Mail,
  Play,
  Plug,
  Plus,
  RefreshCw,
  Save,
  Trash2,
  TriangleAlert,
  X,
} from 'lucide-react'
import {
  addModel,
  deleteModel,
  getSchedule,
  getSettings,
  listModels,
  makeDefaultModel,
  runScheduleNow,
  testModel,
  testSmtp,
  updateSettings,
  type AppSettings,
  type ModelKind,
  type ModelProfile,
  type ModelsResponse,
  type ScheduleState,
  type SettingsUpdate,
  type TestResult,
} from '../api/client'
import Button from '../components/ui/Button'
import Field, { Switch } from '../components/ui/Field'
import HelpTip from '../components/ui/HelpTip'
import Empty, { Spinner } from '../components/ui/Feedback'
import Modal from '../components/ui/Modal'
import { useToast } from '../components/ui/Toast'

type SectionKey = 'models' | 'smtp' | 'scheduler' | 'embedding'

const SECTIONS: Array<{ key: SectionKey; label: string; icon: typeof Cpu }> = [
  { key: 'models', label: '模型管理', icon: Cpu },
  { key: 'smtp', label: '邮件推送', icon: Mail },
  { key: 'scheduler', label: '定时回顾', icon: Clock },
  { key: 'embedding', label: '默认嵌入', icon: Boxes },
]

const WEEKDAYS = [
  { value: 'mon', label: '周一' },
  { value: 'tue', label: '周二' },
  { value: 'wed', label: '周三' },
  { value: 'thu', label: '周四' },
  { value: 'fri', label: '周五' },
  { value: 'sat', label: '周六' },
  { value: 'sun', label: '周日' },
]

const DIMENSIONS = [512, 768, 1024]

interface Draft {
  llm: {
    provider: string
    base_url: string
    model: string
    temperature: number
    timeout: number
    api_key: string
  }
  smtp: {
    host: string
    port: number
    use_ssl: boolean
    user: string
    password: string
    from_addr: string
    to: string
  }
  scheduler: { enabled: boolean; day_of_week: string; hour: number; minute: number }
  embedding_defaults: {
    provider: string
    model: string
    dimension: number
    base_url: string
    api_key: string
  }
}

function toDraft(s: AppSettings): Draft {
  return {
    llm: {
      provider: s.llm.provider,
      base_url: s.llm.base_url,
      model: s.llm.model,
      temperature: s.llm.temperature,
      timeout: s.llm.timeout,
      api_key: '',
    },
    smtp: {
      host: s.smtp.host,
      port: s.smtp.port,
      use_ssl: s.smtp.use_ssl,
      user: s.smtp.user,
      password: '',
      from_addr: s.smtp.from_addr,
      to: s.smtp.to,
    },
    scheduler: {
      enabled: s.scheduler.enabled,
      day_of_week: s.scheduler.day_of_week,
      hour: s.scheduler.hour,
      minute: s.scheduler.minute,
    },
    embedding_defaults: {
      provider: s.embedding_defaults.provider,
      model: s.embedding_defaults.model,
      dimension: s.embedding_defaults.dimension,
      base_url: s.embedding_defaults.base_url,
      api_key: '',
    },
  }
}

function validate(draft: Draft): Record<string, string> {
  const errors: Record<string, string> = {}
  const { temperature, timeout } = draft.llm
  if (!Number.isFinite(temperature) || temperature < 0 || temperature > 2) {
    errors.temperature = '温度需在 0 ~ 2 之间'
  }
  if (!Number.isInteger(timeout) || timeout < 5 || timeout > 300) {
    errors.timeout = '超时需为 5 ~ 300 之间的整数秒'
  }
  const { port } = draft.smtp
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    errors.port = '端口需为 1 ~ 65535 之间的整数'
  }
  const { hour, minute } = draft.scheduler
  if (!Number.isInteger(hour) || hour < 0 || hour > 23) {
    errors.hour = '小时需为 0 ~ 23 之间的整数'
  }
  if (!Number.isInteger(minute) || minute < 0 || minute > 59) {
    errors.minute = '分钟需为 0 ~ 59 之间的整数'
  }
  if (!DIMENSIONS.includes(draft.embedding_defaults.dimension)) {
    errors.dimension = '维度仅支持 512 / 768 / 1024'
  }
  return errors
}

export default function Settings() {
  const toast = useToast()

  const [section, setSection] = useState<SectionKey>('models')
  const [settings, setSettings] = useState<AppSettings | null>(null)
  const [draft, setDraft] = useState<Draft | null>(null)
  const [schedule, setSchedule] = useState<ScheduleState | null>(null)
  const [loadError, setLoadError] = useState('')
  const [saving, setSaving] = useState(false)
  const [testing, setTesting] = useState<'smtp' | 'run' | null>(null)
  const [results, setResults] = useState<Record<string, TestResult | undefined>>({})
  const [confirmRun, setConfirmRun] = useState(false)

  /* ---------- 模型管理 ---------- */
  const [models, setModels] = useState<ModelsResponse | null>(null)
  const [modelsError, setModelsError] = useState('')
  const [modelKind, setModelKind] = useState<ModelKind>('llm')
  const [modelForm, setModelForm] = useState({
    name: '',
    provider: '',
    base_url: '',
    model: '',
    api_key: '',
    dim: 512,
    vision: false,
  })
  const [addingModel, setAddingModel] = useState(false)
  const [busyModel, setBusyModel] = useState<string | null>(null)

  const loadModels = useCallback(async () => {
    try {
      setModels(await listModels())
      setModelsError('')
    } catch (error) {
      setModelsError(error instanceof Error ? error.message : '无法读取模型列表')
    }
  }, [])

  const refreshSchedule = useCallback(async () => {
    try {
      setSchedule(await getSchedule())
    } catch {
      setSchedule(null)
    }
  }, [])

  const load = useCallback(() => {
    setLoadError('')
    getSettings()
      .then((data) => {
        setSettings(data)
        setDraft(toDraft(data))
      })
      .catch((error: Error) => setLoadError(error.message))
    void refreshSchedule()
    void loadModels()
  }, [refreshSchedule, loadModels])

  useEffect(() => {
    load()
  }, [load])

  const patchLlm = (value: Partial<Draft['llm']>) =>
    setDraft((prev) => (prev ? { ...prev, llm: { ...prev.llm, ...value } } : prev))
  const patchSmtp = (value: Partial<Draft['smtp']>) =>
    setDraft((prev) => (prev ? { ...prev, smtp: { ...prev.smtp, ...value } } : prev))
  const patchScheduler = (value: Partial<Draft['scheduler']>) =>
    setDraft((prev) => (prev ? { ...prev, scheduler: { ...prev.scheduler, ...value } } : prev))
  const patchEmbedding = (value: Partial<Draft['embedding_defaults']>) =>
    setDraft((prev) =>
      prev ? { ...prev, embedding_defaults: { ...prev.embedding_defaults, ...value } } : prev
    )

  const errors = useMemo(() => (draft ? validate(draft) : {}), [draft])

  /** 只提交真正改过的字段；两组密钥留空表示不修改。 */
  const changes = useMemo<SettingsUpdate>(() => {
    if (!settings || !draft) return {}
    const out: SettingsUpdate = {}

    const llm: NonNullable<SettingsUpdate['llm']> = {}
    if (draft.llm.provider !== settings.llm.provider) llm.provider = draft.llm.provider
    if (draft.llm.base_url !== settings.llm.base_url) llm.base_url = draft.llm.base_url
    if (draft.llm.model !== settings.llm.model) llm.model = draft.llm.model
    if (draft.llm.temperature !== settings.llm.temperature) {
      llm.temperature = draft.llm.temperature
    }
    if (draft.llm.timeout !== settings.llm.timeout) llm.timeout = draft.llm.timeout
    if (draft.llm.api_key.trim()) llm.api_key = draft.llm.api_key.trim()
    if (Object.keys(llm).length > 0) out.llm = llm

    const smtp: NonNullable<SettingsUpdate['smtp']> = {}
    if (draft.smtp.host !== settings.smtp.host) smtp.host = draft.smtp.host
    if (draft.smtp.port !== settings.smtp.port) smtp.port = draft.smtp.port
    if (draft.smtp.use_ssl !== settings.smtp.use_ssl) smtp.use_ssl = draft.smtp.use_ssl
    if (draft.smtp.user !== settings.smtp.user) smtp.user = draft.smtp.user
    if (draft.smtp.password.trim()) smtp.password = draft.smtp.password.trim()
    if (draft.smtp.from_addr !== settings.smtp.from_addr) smtp.from_addr = draft.smtp.from_addr
    if (draft.smtp.to !== settings.smtp.to) smtp.to = draft.smtp.to
    if (Object.keys(smtp).length > 0) out.smtp = smtp

    const scheduler: NonNullable<SettingsUpdate['scheduler']> = {}
    if (draft.scheduler.enabled !== settings.scheduler.enabled) {
      scheduler.enabled = draft.scheduler.enabled
    }
    if (draft.scheduler.day_of_week !== settings.scheduler.day_of_week) {
      scheduler.day_of_week = draft.scheduler.day_of_week
    }
    if (draft.scheduler.hour !== settings.scheduler.hour) scheduler.hour = draft.scheduler.hour
    if (draft.scheduler.minute !== settings.scheduler.minute) {
      scheduler.minute = draft.scheduler.minute
    }
    if (Object.keys(scheduler).length > 0) out.scheduler = scheduler

    const embedding: NonNullable<SettingsUpdate['embedding_defaults']> = {}
    if (draft.embedding_defaults.provider !== settings.embedding_defaults.provider) {
      embedding.provider = draft.embedding_defaults.provider
    }
    if (draft.embedding_defaults.model !== settings.embedding_defaults.model) {
      embedding.model = draft.embedding_defaults.model
    }
    if (draft.embedding_defaults.dimension !== settings.embedding_defaults.dimension) {
      embedding.dimension = draft.embedding_defaults.dimension
    }
    if (draft.embedding_defaults.base_url !== settings.embedding_defaults.base_url) {
      embedding.base_url = draft.embedding_defaults.base_url
    }
    if (draft.embedding_defaults.api_key.trim()) {
      embedding.api_key = draft.embedding_defaults.api_key.trim()
    }
    if (Object.keys(embedding).length > 0) out.embedding_defaults = embedding

    return out
  }, [draft, settings])

  const changedCount = useMemo(
    () =>
      Object.values(changes).reduce(
        (sum, group) => sum + Object.keys(group ?? {}).length,
        0
      ),
    [changes]
  )

  const handleSave = async () => {
    const firstError = Object.values(errors)[0]
    if (firstError) {
      toast.error(firstError)
      return
    }
    if (changedCount === 0) {
      toast.info('没有需要保存的修改')
      return
    }

    setSaving(true)
    try {
      const res = await updateSettings(changes)
      setSettings(res.settings)
      setDraft(toDraft(res.settings))
      setResults({})
      await refreshSchedule()
      toast.success(`已保存 ${res.saved.length} 项配置`)
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '保存失败，请查看后端日志')
    } finally {
      setSaving(false)
    }
  }

  const runTest = async (target: 'smtp') => {
    setTesting(target)
    setResults((prev) => ({ ...prev, [target]: undefined }))
    try {
      const result = await testSmtp()
      setResults((prev) => ({ ...prev, [target]: result }))
      if (result.ok) toast.success(result.message)
      else toast.error(result.message)
    } catch (error) {
      const message = error instanceof Error ? error.message : '测试请求失败'
      setResults((prev) => ({ ...prev, [target]: { ok: false, message } }))
      toast.error(message)
    } finally {
      setTesting(null)
    }
  }

  const executeSchedule = async () => {
    setTesting('run')
    try {
      const res = await runScheduleNow()
      toast.success(res.message)
      setConfirmRun(false)
      await refreshSchedule()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '执行失败')
    } finally {
      setTesting(null)
    }
  }

  /** 添加模型后立刻测一次：只有成功才会以 ok 状态进入「可用模型」列表。 */
  const onAddModel = async () => {
    const name = modelForm.name.trim()
    const model = modelForm.model.trim()
    if (!name || !model) {
      toast.error('请填写模型名称与模型编号')
      return
    }
    if (modelKind === 'embedding' && !modelForm.dim) {
      toast.error('请选择数字指纹长度')
      return
    }
    setAddingModel(true)
    try {
      const created = await addModel({
        kind: modelKind,
        name,
        provider: modelForm.provider.trim(),
        base_url: modelForm.base_url.trim(),
        model,
        api_key: modelForm.api_key.trim() || undefined,
        dim: modelKind === 'embedding' ? modelForm.dim : null,
        vision: modelKind === 'llm' ? modelForm.vision : false,
      })
      setModelForm({
        name: '',
        provider: '',
        base_url: '',
        model: '',
        api_key: '',
        dim: 512,
        vision: false,
      })
      toast.info(`已添加「${created.name}」，正在测试连接…`)
      try {
        const result = await testModel(created.id)
        if (result.ok) {
          toast.success(
            `测试通过，已加入可用模型${result.dim ? ` · 实测 ${result.dim} 维` : ''}`,
          )
        } else {
          toast.error(`连接失败：${result.message}`)
        }
      } catch (error) {
        toast.error(error instanceof Error ? error.message : '测试连接失败')
      }
      await loadModels()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '添加模型失败')
    } finally {
      setAddingModel(false)
    }
  }

  const onTestModel = async (model: ModelProfile) => {
    setBusyModel(`test:${model.id}`)
    try {
      const result = await testModel(model.id)
      if (result.ok) {
        toast.success(
          `「${model.name}」连接成功${result.dim ? ` · 实测 ${result.dim} 维` : ''}`,
        )
      } else {
        toast.error(`「${model.name}」连接失败：${result.message}`)
      }
      await loadModels()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '测试连接失败')
    } finally {
      setBusyModel(null)
    }
  }

  const onDefaultModel = async (model: ModelProfile) => {
    setBusyModel(`default:${model.id}`)
    try {
      await makeDefaultModel(model.id)
      toast.success(`已设「${model.name}」为默认${model.kind === 'llm' ? '对话' : '嵌入'}模型`)
      await loadModels()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '设置默认失败')
    } finally {
      setBusyModel(null)
    }
  }

  const onDeleteModel = async (model: ModelProfile) => {
    if (!window.confirm(`删除模型「${model.name}」？不会影响已建好的知识库索引。`)) return
    setBusyModel(`delete:${model.id}`)
    try {
      await deleteModel(model.id)
      toast.success('已删除模型')
      await loadModels()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '删除失败')
    } finally {
      setBusyModel(null)
    }
  }

  if (loadError) {
    return (
      <section className="page">
        <div className="card">
          <Empty icon={<TriangleAlert size={20} />} title="无法读取配置" description={loadError}>
            <Button icon={<RefreshCw size={14} />} onClick={load}>
              重试
            </Button>
          </Empty>
        </div>
      </section>
    )
  }

  if (!settings || !draft) {
    return (
      <section className="page">
        <Spinner text="正在读取配置…" />
      </section>
    )
  }

  const dayLabel = WEEKDAYS.find((d) => d.value === draft.scheduler.day_of_week)?.label ?? '—'

  return (
    <section className="page">
      <header className="page-head">
        <div>
          <h1>设置</h1>
          <p className="page-sub">配置只保存在本地，密钥不会回显。</p>
        </div>
        <div className="page-actions">
          {changedCount > 0 && <span className="tag tag-warn">{changedCount} 项待保存</span>}
          <Button variant="ghost" size="sm" icon={<RefreshCw size={13} />} onClick={load}>
            重新读取
          </Button>
        </div>
      </header>

      <div className="settings-shell">
        <nav className="settings-nav">
          {SECTIONS.map((item) => {
            const Icon = item.icon
            return (
              <button
                key={item.key}
                data-active={section === item.key}
                onClick={() => setSection(item.key)}
              >
                <Icon />
                {item.label}
              </button>
            )
          })}
        </nav>

        <div className="settings-panel">
          {section === 'models' && (
            <>
              <div className="card">
                <div className="card-head">
                  <h2>
                    <Cpu size={14} /> 模型管理
                    <HelpTip>
                      这里管理所有可用模型。添加后会自动测试，只有测试通过的才会出现在问答页和新建知识库的选择里。
                    </HelpTip>
                  </h2>
                  <span className="tag">
                    {models
                      ? models.llm.filter((item) => item.status === 'ok').length +
                        models.embedding.filter((item) => item.status === 'ok').length
                      : 0}{' '}
                    个可用
                  </span>
                </div>
                <div className="card-body">
                  <div className="notice" style={{ marginBottom: 16 }}>
                    <TriangleAlert />
                    <span>
                      添加模型后会自动测试连接；只有测试通过的模型才进入「可用模型」，
                      可在问答页与新建知识库时选择。
                    </span>
                  </div>
                  {modelsError && (
                    <div className="notice notice-warn" style={{ marginBottom: 16 }}>
                      <TriangleAlert />
                      <span>{modelsError}</span>
                    </div>
                  )}

                  {(['llm', 'embedding'] as ModelKind[]).map((kind) => {
                    const list = models?.[kind] ?? []
                    return (
                      <div className="model-group" key={kind}>
                        <div className="model-group-head">
                          <h3>
                            {kind === 'llm' ? '对话模型' : '资料检索模型'}
                            <HelpTip>
                              {kind === 'llm'
                                ? '负责读懂问题并写出回答，问答与出题都用它。'
                                : '负责把资料和问题转成可以比对相似度的数字指纹（嵌入模型）。'}
                            </HelpTip>
                          </h3>
                          <span className="muted">
                            {kind === 'llm' ? settings.llm.model || '未设置' : settings.embedding_defaults.model || '未设置'}
                          </span>
                        </div>
                        {list.length === 0 ? (
                          <p className="muted" style={{ fontSize: 12.5 }}>
                            暂无模型，用下方表单添加。
                          </p>
                        ) : (
                          <div className="model-list">
                            {list.map((model) => (
                              <div className="model-row" key={model.id}>
                                <div className="model-main">
                                  <div className="model-title">
                                    <span>{model.name}</span>
                                    {model.is_default && <span className="tag tag-ok">默认</span>}
                                    {model.vision && <span className="tag">视图解析</span>}
                                    <span
                                      className={
                                        model.status === 'ok'
                                          ? 'tag tag-ok'
                                          : model.status === 'failed'
                                            ? 'tag tag-warn'
                                            : 'tag'
                                      }
                                    >
                                      {model.status === 'ok'
                                        ? '可用'
                                        : model.status === 'failed'
                                          ? '不可用'
                                          : '未测试'}
                                    </span>
                                  </div>
                                  <div className="model-meta mono">
                                    {model.model}
                                    {model.base_url ? ` · ${model.base_url}` : ''}
                                    {model.dim ? ` · ${model.dim} 长度` : ''}
                                    {model.api_key_set ? ' · 已配置密钥' : ''}
                                  </div>
                                  {model.status === 'failed' && model.error && (
                                    <div className="model-error">{model.error}</div>
                                  )}
                                </div>
                                <div className="model-ops">
                                  <Button
                                    size="sm"
                                    variant="ghost"
                                    icon={<Plug size={12} />}
                                    loading={busyModel === `test:${model.id}`}
                                    disabled={busyModel !== null}
                                    onClick={() => void onTestModel(model)}
                                  >
                                    {model.status === 'ok' ? '重测' : '测试'}
                                  </Button>
                                  {model.status === 'ok' && !model.is_default && (
                                    <Button
                                      size="sm"
                                      variant="ghost"
                                      loading={busyModel === `default:${model.id}`}
                                      disabled={busyModel !== null}
                                      onClick={() => void onDefaultModel(model)}
                                    >
                                      设为默认
                                    </Button>
                                  )}
                                  <Button
                                    size="sm"
                                    variant="ghost"
                                    icon={<Trash2 size={12} />}
                                    loading={busyModel === `delete:${model.id}`}
                                    disabled={busyModel !== null}
                                    onClick={() => void onDeleteModel(model)}
                                  >
                                    删除
                                  </Button>
                                </div>
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    )
                  })}
                </div>
              </div>

              <div className="card">
                <div className="card-head">
                  <h2>
                    <Plus size={14} /> 添加模型
                  </h2>
                </div>
                <div className="card-body">
                  <div className="form-grid">
                    <Field label="类型" required>
                      <select
                        className="select"
                        value={modelKind}
                        onChange={(e) => setModelKind(e.target.value as ModelKind)}
                      >
                        <option value="llm">对话模型</option>
                        <option value="embedding">资料检索模型</option>
                      </select>
                    </Field>
                    <Field label="显示名称" required>
                      <input
                        className="input"
                        value={modelForm.name}
                        onChange={(e) => setModelForm({ ...modelForm, name: e.target.value })}
                        placeholder="例如：DeepSeek 对话"
                      />
                    </Field>
                    <Field
                      label="服务提供方"
                      tip="例如 deepseek、qwen、local；只是备注，不影响调用。"
                    >
                      <input
                        className="input mono"
                        value={modelForm.provider}
                        onChange={(e) => setModelForm({ ...modelForm, provider: e.target.value })}
                        placeholder="deepseek"
                      />
                    </Field>
                    <Field
                      label="模型编号"
                      required
                      tip="服务商给模型起的名字，例如 deepseek-chat。"
                    >
                      <input
                        className="input mono"
                        value={modelForm.model}
                        onChange={(e) => setModelForm({ ...modelForm, model: e.target.value })}
                        placeholder={
                          modelKind === 'llm' ? 'deepseek-chat' : 'BAAI/bge-base-zh-v1.5'
                        }
                      />
                    </Field>
                    <Field
                      label="服务地址"
                      tip="调用模型服务的网址，通常以 /v1 结尾；本地模型可以留空。"
                      className="form-grid-full"
                    >
                      <input
                        className="input mono"
                        value={modelForm.base_url}
                        onChange={(e) =>
                          setModelForm({ ...modelForm, base_url: e.target.value })
                        }
                        placeholder="https://api.deepseek.com/v1"
                      />
                    </Field>
                    <Field
                      label="访问密钥"
                      tip="访问服务用的密码（API Key）；本地模型或公开服务可以留空。"
                      className="form-grid-full"
                    >
                      <input
                        className="input mono"
                        type="password"
                        autoComplete="off"
                        value={modelForm.api_key}
                        onChange={(e) => setModelForm({ ...modelForm, api_key: e.target.value })}
                        placeholder="sk-..."
                      />
                    </Field>
                    {modelKind === 'llm' && (
                      <label className="model-vision">
                        <input
                          type="checkbox"
                          checked={modelForm.vision}
                          onChange={(e) =>
                            setModelForm({ ...modelForm, vision: e.target.checked })
                          }
                        />
                        <span>
                          支持视图解析
                          <HelpTip>
                            勾选后，这个模型可以读图：导入课件时给图片写文字说明，问答时也能上传图片提问。
                          </HelpTip>
                        </span>
                      </label>
                    )}
                    {modelKind === 'embedding' && (
                      <Field
                        label="数字指纹长度"
                        required
                        tip="模型把资料压成一串数字，长度必须和模型一致；选常用值即可。"
                      >
                        <select
                          className="select"
                          value={modelForm.dim}
                          onChange={(e) =>
                            setModelForm({ ...modelForm, dim: Number(e.target.value) })
                          }
                        >
                          {DIMENSIONS.map((dim) => (
                            <option key={dim} value={dim}>
                              {dim}
                            </option>
                          ))}
                        </select>
                      </Field>
                    )}
                  </div>
                  <div className="index-actions">
                    <Button
                      variant="primary"
                      icon={<Plus size={13} />}
                      loading={addingModel}
                      onClick={() => void onAddModel()}
                    >
                      添加并测试
                    </Button>
                    <span className="muted" style={{ fontSize: 12 }}>
                      本地嵌入首次测试需加载模型，可能需要几分钟。
                    </span>
                  </div>
                </div>
              </div>

              <div className="card">
                <div className="card-head">
                  <h2>
                    <Cpu size={14} /> 回答参数
                  </h2>
                </div>
                <div className="card-body">
                  <div className="form-grid">
                    <Field label="温度" error={errors.temperature} hint="建议 0.2 ~ 0.5">
                      <input
                        className="input"
                        type="number"
                        step="0.1"
                        min="0"
                        max="2"
                        value={draft.llm.temperature}
                        onChange={(e) => patchLlm({ temperature: Number(e.target.value) })}
                      />
                    </Field>
                    <Field label="超时（秒）" error={errors.timeout} hint="5 ~ 300 秒">
                      <input
                        className="input"
                        type="number"
                        min="5"
                        max="300"
                        value={draft.llm.timeout}
                        onChange={(e) => patchLlm({ timeout: Number(e.target.value) })}
                      />
                    </Field>
                  </div>
                  <p className="muted" style={{ fontSize: 12, marginTop: 8 }}>
                    修改后点击页面底部「保存配置」生效。
                  </p>
                </div>
              </div>
            </>
          )}

          {section === 'smtp' && (
            <div className="card">
              <div className="card-head">
                <h2>
                  <Mail size={14} /> 邮件推送
                </h2>
                <StatusTag configured={settings.smtp.password_set} />
              </div>
              <div className="card-body">
                <div className="form-grid">
                  <Field label="SMTP 服务器" required>
                    <input
                      className="input mono"
                      value={draft.smtp.host}
                      onChange={(e) => patchSmtp({ host: e.target.value })}
                      placeholder="smtp.qq.com"
                    />
                  </Field>
                  <Field label="端口" required error={errors.port}>
                    <input
                      className="input"
                      type="number"
                      min="1"
                      max="65535"
                      value={draft.smtp.port}
                      onChange={(e) => patchSmtp({ port: Number(e.target.value) })}
                    />
                  </Field>
                  <Field label="账号" required hint="通常是完整邮箱地址">
                    <input
                      className="input"
                      value={draft.smtp.user}
                      onChange={(e) => patchSmtp({ user: e.target.value })}
                      placeholder="you@qq.com"
                    />
                  </Field>
                  <Field
                    label="授权码"
                    hint={
                      settings.smtp.password_set
                        ? '已配置；留空表示不修改'
                        : '多数邮箱需使用 SMTP 授权码'
                    }
                  >
                    <input
                      className="input mono"
                      type="password"
                      autoComplete="off"
                      value={draft.smtp.password}
                      onChange={(e) => patchSmtp({ password: e.target.value })}
                      placeholder={settings.smtp.password_set ? '留空则保持不变' : '授权码'}
                    />
                  </Field>
                  <Field label="发件人" hint="留空则使用账号">
                    <input
                      className="input"
                      value={draft.smtp.from_addr}
                      onChange={(e) => patchSmtp({ from_addr: e.target.value })}
                      placeholder="A4S <you@qq.com>"
                    />
                  </Field>
                  <Field label="收件人" hint="回顾报告接收邮箱，可填自己">
                    <input
                      className="input"
                      value={draft.smtp.to}
                      onChange={(e) => patchSmtp({ to: e.target.value })}
                      placeholder="you@qq.com"
                    />
                  </Field>
                </div>

                <div className="setting-row" style={{ marginTop: 8 }}>
                  <div className="setting-row-text">
                    <div className="setting-row-title">使用 SSL</div>
                    <div className="setting-row-desc">
                      465 端口通常开启；587 端口建议关闭并使用 STARTTLS
                    </div>
                  </div>
                  <Switch
                    label="使用 SSL"
                    checked={draft.smtp.use_ssl}
                    onChange={(value) => patchSmtp({ use_ssl: value })}
                  />
                </div>

                <div style={{ marginTop: 12 }}>
                  <Button
                    icon={testing === 'smtp' ? undefined : <Plug size={13} />}
                    loading={testing === 'smtp'}
                    onClick={() => void runTest('smtp')}
                  >
                    测试登录
                  </Button>
                  <p className="muted" style={{ fontSize: 12, marginTop: 8 }}>
                    只做登录校验，不发信；使用已保存的配置。
                  </p>
                </div>
                <TestBanner result={results.smtp} />
              </div>
            </div>
          )}

          {section === 'scheduler' && (
            <div className="card">
              <div className="card-head">
                <h2>
                  <Clock size={14} /> 定时回顾
                </h2>
                <span className={settings.scheduler.enabled ? 'tag tag-ok' : 'tag'}>
                  {settings.scheduler.enabled ? '已开启' : '已关闭'}
                </span>
              </div>
              <div className="card-body">
                <div className="setting-row">
                  <div className="setting-row-text">
                    <div className="setting-row-title">自动生成回顾并发送邮件</div>
                    <div className="setting-row-desc">
                      应用需保持运行才会触发；关机期间不会补发。
                    </div>
                  </div>
                  <Switch
                    label="定时回顾"
                    checked={draft.scheduler.enabled}
                    onChange={(value) => patchScheduler({ enabled: value })}
                  />
                </div>

                <div className="form-grid" style={{ marginTop: 16 }}>
                  <Field label="触发日">
                    <select
                      className="select"
                      value={draft.scheduler.day_of_week}
                      onChange={(e) => patchScheduler({ day_of_week: e.target.value })}
                    >
                      {WEEKDAYS.map((day) => (
                        <option key={day.value} value={day.value}>
                          {day.label}
                        </option>
                      ))}
                    </select>
                  </Field>
                  <Field label="小时" error={errors.hour}>
                    <input
                      className="input"
                      type="number"
                      min="0"
                      max="23"
                      value={draft.scheduler.hour}
                      onChange={(e) => patchScheduler({ hour: Number(e.target.value) })}
                    />
                  </Field>
                  <Field label="分钟" error={errors.minute}>
                    <input
                      className="input"
                      type="number"
                      min="0"
                      max="59"
                      value={draft.scheduler.minute}
                      onChange={(e) => patchScheduler({ minute: Number(e.target.value) })}
                    />
                  </Field>
                </div>

                <div className="notice" style={{ marginTop: 16 }}>
                  <Clock />
                  <span>
                    当前设定：每周{dayLabel}
                    {String(draft.scheduler.hour).padStart(2, '0')}:
                    {String(draft.scheduler.minute).padStart(2, '0')} 自动生成回顾报告
                  </span>
                </div>

                <dl className="kv" style={{ marginTop: 16 }}>
                  <dt>下次触发</dt>
                  <dd>
                    {schedule?.enabled
                      ? schedule.next_run
                        ? formatMoment(schedule.next_run)
                        : '等待装填'
                      : '定时未开启'}
                  </dd>
                  <dt>任务状态</dt>
                  <dd>{schedule?.job_registered ? '已装载' : '未装载'}</dd>
                  <dt>调度说明</dt>
                  <dd>{schedule?.note ?? '—'}</dd>
                </dl>

                <div style={{ marginTop: 16 }}>
                  <Button
                    icon={<Play size={13} />}
                    loading={testing === 'run'}
                    onClick={() => setConfirmRun(true)}
                  >
                    立即执行一次
                  </Button>
                </div>
              </div>
            </div>
          )}

          {section === 'embedding' && (
            <div className="card">
              <div className="card-head">
                <h2>
                  <Boxes size={14} /> 默认检索模型
                  <HelpTip>
                    新建知识库时默认使用这里的模型；已有知识库仍按自己的设置运行。
                  </HelpTip>
                </h2>
                <span className="tag">仅用于新建知识库</span>
              </div>
              <div className="card-body">
                <div className="notice notice-warn" style={{ marginBottom: 16 }}>
                  <TriangleAlert />
                  <span>
                    这里的默认值只影响之后新建的知识库；已有知识库以自己保存的设置和内容为准。
                    想给已有知识库换模型，请到知识库的「配置信息」里重建一次。
                  </span>
                </div>
                <div className="form-grid">
                  <Field label="运行位置" hint="本地填 local，云端填 cloud">
                    <input
                      className="input mono"
                      value={draft.embedding_defaults.provider}
                      onChange={(e) => patchEmbedding({ provider: e.target.value })}
                      placeholder="local"
                    />
                  </Field>
                  <Field
                    label="模型编号"
                    required
                    tip="服务商给模型起的名字，例如 BAAI/bge-base-zh-v1.5。"
                  >
                    <input
                      className="input mono"
                      value={draft.embedding_defaults.model}
                      onChange={(e) => patchEmbedding({ model: e.target.value })}
                      placeholder="BAAI/bge-base-zh-v1.5"
                    />
                  </Field>
                  <Field
                    label="服务地址"
                    tip="选择云端运行时填这里：调用模型服务的网址，通常以 /v1 结尾。"
                    className="form-grid-full"
                  >
                    <input
                      className="input mono"
                      value={draft.embedding_defaults.base_url}
                      onChange={(e) => patchEmbedding({ base_url: e.target.value })}
                      placeholder="https://api.openai.com/v1"
                    />
                  </Field>
                  <Field
                    label="访问密钥"
                    tip={
                      settings.embedding_defaults.api_key_set
                        ? '已配置；留空表示不修改。'
                        : '选择云端运行时，填写服务方提供的访问密钥（API Key）。'
                    }
                    className="form-grid-full"
                  >
                    <input
                      className="input mono"
                      type="password"
                      autoComplete="off"
                      value={draft.embedding_defaults.api_key}
                      onChange={(e) => patchEmbedding({ api_key: e.target.value })}
                      placeholder={
                        settings.embedding_defaults.api_key_set ? '留空则保持不变' : 'sk-...'
                      }
                    />
                  </Field>
                  <Field
                    label="数字指纹长度"
                    error={errors.dimension}
                    tip="模型把资料压成一串数字的长度；必须和模型匹配，选常用值即可。"
                  >
                    <select
                      className="select"
                      value={draft.embedding_defaults.dimension}
                      onChange={(e) =>
                        patchEmbedding({ dimension: Number(e.target.value) })
                      }
                    >
                      {DIMENSIONS.map((dim) => (
                        <option key={dim} value={dim}>
                          {dim}
                        </option>
                      ))}
                    </select>
                  </Field>
                </div>
              </div>
            </div>
          )}
        </div>
      </div>

      <div className="settings-foot">
        <span className="muted">
          {changedCount > 0 ? `共 ${changedCount} 项修改未保存` : '配置已是最新'}
        </span>
        <div className="row">
          <Button
            variant="ghost"
            onClick={() => setDraft(toDraft(settings))}
            disabled={changedCount === 0 || saving}
          >
            还原
          </Button>
          <Button
            variant="primary"
            icon={<Save size={13} />}
            loading={saving}
            disabled={changedCount === 0}
            onClick={() => void handleSave()}
          >
            保存配置
          </Button>
        </div>
      </div>

      <Modal
        open={confirmRun}
        title="立即执行一次定时回顾？"
        description="会按当前配置为所有未归档知识库生成回顾并尝试推送邮件，可能耗时几十秒。"
        onClose={() => setConfirmRun(false)}
        footer={
          <>
            <Button variant="ghost" onClick={() => setConfirmRun(false)}>
              取消
            </Button>
            <Button variant="primary" loading={testing === 'run'} onClick={() => void executeSchedule()}>
              执行
            </Button>
          </>
        }
      />
    </section>
  )
}

function StatusTag({ configured }: { configured: boolean }) {
  return (
    <span className={configured ? 'tag tag-ok' : 'tag tag-warn'}>
      {configured ? '已配置' : '未配置'}
    </span>
  )
}

function formatMoment(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getMonth() + 1} 月 ${date.getDate()} 日 ${pad(date.getHours())}:${pad(
    date.getMinutes()
  )}`
}

function TestBanner({ result }: { result?: TestResult }) {
  if (!result) return null
  return (
    <div className={result.ok ? 'notice' : 'notice notice-warn'} style={{ marginTop: 16 }}>
      {result.ok ? <Check size={14} /> : <X size={14} />}
      <span>
        {result.message}
        {result.detail && <span className="mono"> · {result.detail}</span>}
      </span>
    </div>
  )
}
