import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { AlertCircle, CheckCircle2, Info, TriangleAlert, X } from 'lucide-react'

type ToastKind = 'success' | 'error' | 'info' | 'warn'

interface ToastItem {
  id: number
  kind: ToastKind
  message: string
  /** 正在退场：先播完收起动画，再真正移除 */
  leaving?: boolean
}

interface ToastApi {
  success: (message: string) => void
  error: (message: string) => void
  info: (message: string) => void
  warn: (message: string) => void
}

const ToastContext = createContext<ToastApi>({
  success: () => {},
  error: () => {},
  info: () => {},
  warn: () => {},
})

export function useToast() {
  return useContext(ToastContext)
}

const ICONS = {
  success: CheckCircle2,
  error: AlertCircle,
  info: Info,
  warn: TriangleAlert,
}

/** 停留时长与退场动画要和 components.css 里的数值保持一致 */
const LIFETIME = 4200
const EXIT_MS = 180

export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([])
  const seq = useRef(0)
  const timers = useRef(new Map<number, number>())

  const clearTimer = useCallback((id: number) => {
    const timer = timers.current.get(id)
    if (timer) {
      window.clearTimeout(timer)
      timers.current.delete(id)
    }
  }, [])

  const dismiss = useCallback(
    (id: number) => {
      clearTimer(id)
      setItems((prev) => prev.map((item) => (item.id === id ? { ...item, leaving: true } : item)))
      const timer = window.setTimeout(() => {
        setItems((prev) => prev.filter((item) => item.id !== id))
        timers.current.delete(id)
      }, EXIT_MS)
      timers.current.set(id, timer)
    },
    [clearTimer]
  )

  const push = useCallback(
    (message: string, kind: ToastKind) => {
      const id = ++seq.current
      setItems((prev) => [...prev, { id, kind, message }])
      const timer = window.setTimeout(() => dismiss(id), LIFETIME)
      timers.current.set(id, timer)
    },
    [dismiss]
  )

  // 卸载时清掉所有计时器，避免对已卸载组件调用 setState
  useEffect(
    () => () => {
      timers.current.forEach((timer) => window.clearTimeout(timer))
      timers.current.clear()
    },
    []
  )

  const api = useMemo<ToastApi>(
    () => ({
      success: (message) => push(message, 'success'),
      error: (message) => push(message, 'error'),
      info: (message) => push(message, 'info'),
      warn: (message) => push(message, 'warn'),
    }),
    [push]
  )

  return (
    <ToastContext.Provider value={api}>
      {children}
      <div className="toast-viewport" role="status" aria-live="polite">
        {items.map((item) => {
          const Icon = ICONS[item.kind]
          return (
            <div
              key={item.id}
              className={`toast toast-${item.kind}${item.leaving ? ' is-leaving' : ''}`}
            >
              <span className="toast-icon">
                <Icon size={15} />
              </span>
              <span className="toast-body">{item.message}</span>
              <button
                type="button"
                className="toast-close"
                aria-label="关闭提示"
                onClick={() => dismiss(item.id)}
              >
                <X size={13} />
              </button>
              <span className="toast-progress" aria-hidden="true" />
            </div>
          )
        })}
      </div>
    </ToastContext.Provider>
  )
}
