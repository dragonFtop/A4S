import { useEffect, useMemo, useState } from 'react'
import { Link, NavLink, useLocation } from 'react-router-dom'
import {
  BookOpen,
  CalendarClock,
  FileText,
  LayoutDashboard,
  ListChecks,
  MessageSquareText,
  Moon,
  NotebookPen,
  Settings2,
  Sun,
} from 'lucide-react'
import { getHealth, getOverview, type Health } from '../api/client'
import { useTheme } from '../hooks/useTheme'
import { useKB } from '../context/KBContext'
import '../styles/kb.css'

const NAV_GROUPS = [
  {
    title: '学习',
    items: [
      { to: '/overview', label: '概览', icon: LayoutDashboard, count: null },
      { to: '/library', label: '知识库', icon: BookOpen, count: 'library' },
      { to: '/chat', label: '问答', icon: MessageSquareText, count: null },
      { to: '/notes', label: '笔记', icon: FileText, count: null },
      { to: '/practice', label: '练习', icon: ListChecks, count: null },
      { to: '/wrong', label: '错题本', icon: NotebookPen, count: 'wrong' },
    ],
  },
  {
    title: '记录',
    items: [{ to: '/review', label: '回顾', icon: CalendarClock, count: null }],
  },
]

const TITLES: Record<string, string> = {
  '/overview': '概览',
  '/library': '知识库',
  '/notes': '笔记',
  '/chat': '问答',
  '/practice': '练习',
  '/wrong': '错题本',
  '/plan': '计划助理',
  '/review': '回顾',
  '/settings': '设置',
}

const WEEKDAY = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']

export default function Layout({ children }: { children: React.ReactNode }) {
  const [health, setHealth] = useState<Health | null>(null)
  const [offline, setOffline] = useState(false)
  const [counts, setCounts] = useState<{ library?: number; wrong?: number }>({})
  const { theme, toggle } = useTheme()
  const location = useLocation()
  const { kbs, current, ready, switchTo } = useKB()

  useEffect(() => {
    getHealth()
      .then(setHealth)
      .catch(() => setOffline(true))
  }, [])

  // 导航上的计数：只统计当前知识库，页面切换后刷新一次
  useEffect(() => {
    if (!current) {
      setCounts({})
      return
    }
    let alive = true
    getOverview(current.id)
      .then((d) => {
        if (alive) setCounts({ library: d.cards.documents, wrong: d.cards.wrongs })
      })
      .catch(() => {
        if (alive) setCounts({})
      })
    return () => {
      alive = false
    }
  }, [location.pathname, current?.id])

  const online = health?.status === 'ok'
  // 前缀匹配：/notes/:id 也要算作「笔记」，否则详情页面包屑会掉回概览
  const title =
    Object.keys(TITLES)
      .filter((path) => location.pathname === path || location.pathname.startsWith(`${path}/`))
      .sort((a, b) => b.length - a.length)
      .map((path) => TITLES[path])[0] ?? '概览'

  const today = useMemo(() => {
    const d = new Date()
    return `${String(d.getMonth() + 1).padStart(2, '0')}.${String(d.getDate()).padStart(2, '0')} · ${
      WEEKDAY[d.getDay()]
    }`
  }, [])

  let kbSwitcher: React.ReactNode
  if (!ready) {
    kbSwitcher = (
      <div className="space-switch kb-single">
        <div className="kb-single-inner">
          <span className="space-icon">
            <BookOpen size={14} />
          </span>
          <span className="space-switch-text">
            <span className="space-switch-name">加载知识库…</span>
          </span>
        </div>
      </div>
    )
  } else if (!current) {
    kbSwitcher = (
      <Link className="space-switch kb-empty" to="/library" title="前往知识库管理">
        <span className="space-icon">
          <BookOpen size={14} />
        </span>
        <span>暂无知识库</span>
      </Link>
    )
  } else {
    // 始终可展开切换：即使只有一个知识库，也用它标识「当前默认知识库」
    kbSwitcher = (
      <details className="space-switch">
        <summary title={`当前默认知识库：${current.name}`}>
          <span className="space-icon">
            <BookOpen size={14} />
          </span>
          <span className="space-switch-text">
            <span className="space-switch-name">{current.name}</span>
            <span className="space-switch-kind">
              默认知识库 · {current.document_count} 份资料
            </span>
          </span>
        </summary>
        <div className="space-menu">
          {kbs.map((kb) => (
            <button
              key={kb.id}
              type="button"
              className={kb.id === current.id ? 'space-menu-item active' : 'space-menu-item'}
              onClick={() => {
                if (kb.id !== current.id) switchTo(kb.id)
              }}
            >
              <span className="truncate">{kb.name}</span>
              <span className="space-menu-kind">
                {kb.id === current.id ? '默认' : `${kb.document_count} 份`}
              </span>
            </button>
          ))}
          <Link className="space-menu-manage" to="/library">
            管理知识库
          </Link>
        </div>
      </details>
    )
  }

  return (
    <div className="app">
      <div className="bg" aria-hidden="true">
        <div className="aurora a1" />
        <div className="aurora a2" />
        <div className="aurora a3" />
        <div className="bg-grid" />
        <div className="bg-noise" />
      </div>

      <aside className="rail">
        <div className="brand">
          <img className="brand-mark" src="/logo.png" alt="" aria-hidden="true" />
          <div className="brand-text">
            <span className="brand-name">A4S</span>
            <span className="brand-sub">Agent for students</span>
          </div>
        </div>

        {kbSwitcher}

        <nav className="nav-groups" aria-label="主导航">
          {NAV_GROUPS.map((group) => (
            <div key={group.title} className="nav-group">
              <div className="nav-label">{group.title}</div>
              {group.items.map((item) => {
                const Icon = item.icon
                const count = item.count ? counts[item.count as 'library' | 'wrong'] : undefined
                return (
                  <NavLink
                    key={item.to}
                    to={item.to}
                    className={({ isActive }) => (isActive ? 'nav-item active' : 'nav-item')}
                  >
                    <Icon />
                    <span>{item.label}</span>
                    {count ? <span className="nav-count">{count}</span> : null}
                  </NavLink>
                )
              })}
            </div>
          ))}
        </nav>

        <div className="rail-foot">
          <NavLink
            to="/settings"
            className={({ isActive }) => (isActive ? 'nav-item active' : 'nav-item')}
          >
            <Settings2 />
            <span>设置</span>
          </NavLink>

          <button className="theme-toggle" onClick={toggle} aria-label="切换明暗主题">
            {theme === 'dark' ? <Sun size={16} /> : <Moon size={16} />}
            <span>{theme === 'dark' ? '浅色模式' : '深色模式'}</span>
          </button>

          <div className="rail-status">
            <span className={online ? 'dot dot-ok' : 'dot'} />
            <span className="truncate">
              {offline ? '后端未连接' : online ? `v${health?.version} · 本地` : '连接中…'}
            </span>
          </div>
        </div>
      </aside>

      <main className="main">
        <header className="topbar">
          <span className="crumb">{title}</span>
          <span className={online ? 'status-pill' : 'status-pill is-off'}>
            <i />
            {offline ? '离线' : online ? '本地工作区' : '连接中'}
          </span>
          <div className="topbar-right">
            <span className="topbar-date">{today}</span>
          </div>
        </header>

        <div
          className={
            location.pathname.startsWith('/chat') ? 'content content-chat' : 'content'
          }
        >
          {children}
        </div>
      </main>
    </div>
  )
}
