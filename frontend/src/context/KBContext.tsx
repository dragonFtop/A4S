import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react'
import { listKbs, type KbItem } from '../api/client'

/** 当前知识库的本地记忆：只存 id，列表与详情每次挂载重新拉。 */
const STORAGE_KEY = 'a4s.kb'

function readSaved(): string | null {
  try {
    return window.localStorage.getItem(STORAGE_KEY)
  } catch {
    return null
  }
}

function writeSaved(id: string) {
  try {
    window.localStorage.setItem(STORAGE_KEY, id)
  } catch {
    // 隐私模式下写入失败不影响本次会话
  }
}

function clearSaved() {
  try {
    window.localStorage.removeItem(STORAGE_KEY)
  } catch {
    // 同上
  }
}

interface KBContextValue {
  /** 未归档的知识库（含当前） */
  kbs: KbItem[]
  current: KbItem | null
  /** 首次拉取是否完成 */
  ready: boolean
  /** 多于一个未归档知识库时才需要切换器 */
  showSwitcher: boolean
  /** 切库：写入本地记忆后整页重载，让各页面按新 kb 重新取数 */
  switchTo: (id: string) => void
  refresh: () => Promise<void>
}

const KBContext = createContext<KBContextValue | null>(null)

export function KBProvider({ children }: { children: ReactNode }) {
  const [kbs, setKbs] = useState<KbItem[]>([])
  const [currentId, setCurrentId] = useState<string | null>(readSaved)
  const [ready, setReady] = useState(false)

  const refresh = useCallback(async () => {
    try {
      const items = await listKbs()
      const active = items.filter((kb) => !kb.archived_at)
      setKbs(active)

      const saved = readSaved()
      const next = active.find((kb) => kb.id === saved) ?? active[0] ?? null
      if (next) {
        // 保存的库可能已被归档或删除，纠正记忆，避免下次又落空
        if (next.id !== saved) writeSaved(next.id)
        setCurrentId(next.id)
      } else {
        if (saved) clearSaved()
        setCurrentId(null)
      }
    } catch {
      // 拉取失败按「暂无知识库」处理，页面各自会提示错误
      setKbs([])
      setCurrentId(null)
    } finally {
      setReady(true)
    }
  }, [])

  useEffect(() => {
    void refresh()
  }, [refresh])

  const current = useMemo(
    () => kbs.find((kb) => kb.id === currentId) ?? null,
    [kbs, currentId],
  )

  const switchTo = useCallback((id: string) => {
    writeSaved(id)
    window.location.reload()
  }, [])

  const value = useMemo(
    () => ({
      kbs,
      current,
      ready,
      showSwitcher: kbs.length > 1,
      switchTo,
      refresh,
    }),
    [kbs, current, ready, switchTo, refresh],
  )

  return <KBContext.Provider value={value}>{children}</KBContext.Provider>
}

export function useKB(): KBContextValue {
  const ctx = useContext(KBContext)
  if (!ctx) throw new Error('useKB 必须在 KBProvider 内使用')
  return ctx
}
