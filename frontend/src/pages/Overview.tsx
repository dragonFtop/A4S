import { useEffect, useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { BookOpen, RefreshCw, TriangleAlert } from 'lucide-react'
import { getOverview, type OverviewData } from '../api/client'
import { useKB } from '../context/KBContext'
import Button from '../components/ui/Button'
import Empty, { SkeletonList } from '../components/ui/Feedback'
import { formatDateTime, formatRelative, greeting } from '../utils/format'

const WEEKDAY = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']

const STATUS_TEXT: Record<string, string> = {
  parsing: '解析中',
  ready: '已就绪',
  failed: '解析失败',
}

export default function Overview() {
  const { current, ready } = useKB()
  const navigate = useNavigate()
  const [data, setData] = useState<OverviewData | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [tick, setTick] = useState(0)

  // 概览始终跨全部知识库汇总：知识库数量与四卡口径保持一致
  useEffect(() => {
    if (!ready) return
    let alive = true
    setLoading(true)
    setError('')
    setData(null)
    getOverview()
      .then((d) => {
        if (alive) setData(d)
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
  }, [ready, tick])

  const today = useMemo(() => {
    const d = new Date()
    return `${d.getFullYear()}.${String(d.getMonth() + 1).padStart(2, '0')}.${String(
      d.getDate()
    ).padStart(2, '0')} ${WEEKDAY[d.getDay()]}`
  }, [])

  if (error) {
    return (
      <section className="page ov">
        <div className="ov-error">
          <Empty icon={<TriangleAlert size={20} />} title="无法加载概览数据" description={error}>
            <Button icon={<RefreshCw size={14} />} onClick={() => setTick((t) => t + 1)}>
              重试
            </Button>
          </Empty>
        </div>
      </section>
    )
  }

  return (
    <section className="page ov">
      <div className="ov-intro">
        <div className="ov-date">
          <span className={current ? 'dot dot-ok' : 'dot'} />
          {today}
        </div>
        <h1 className="ov-title">
          {greeting()}，
          {current ? (
            <>
              在「{current.name}」继续<em>学习</em>
            </>
          ) : (
            <>
              先<em>建一个知识库</em>
            </>
          )}
        </h1>
        <p className="ov-sub">
          {current
            ? `${current.document_count} 份资料 · ${current.chunk_count} 个知识片段`
            : '当前没有可用的知识库，去知识库页新建一个再导入资料。'}
        </p>
      </div>

      {loading || !data ? (
        <>
          <div className="figures">
            {[0, 1, 2, 3].map((i) => (
              <div key={i} className="figure">
                <div className="skeleton" style={{ width: 52, height: 22 }} />
                <div className="skeleton" style={{ width: 64, height: 10, marginTop: 4 }} />
              </div>
            ))}
          </div>
          <div className="ov-body">
            <div className="ov-col">
              <section className="ov-block">
                <header className="ov-block-head">
                  <h2>最近资料</h2>
                </header>
                <SkeletonList rows={4} />
              </section>
            </div>
            <div className="ov-col">
              <section className="ov-block">
                <header className="ov-block-head">
                  <h2>最近到期</h2>
                </header>
                <SkeletonList rows={3} />
              </section>
            </div>
          </div>
        </>
      ) : (
        <div className="figures">
          <Link to="/library" className="figure" title="管理知识库">
            <span className="figure-value">
              {data.cards.knowledge_bases}
              <i>个</i>
            </span>
            <span className="figure-label">知识库</span>
          </Link>
          <div className="figure">
            <span className="figure-value">
              {data.cards.documents}
              <i>份</i>
            </span>
            <span className="figure-label">资料</span>
          </div>
          <div className="figure">
            <span className="figure-value">
              {data.cards.questions}
              <i>道</i>
            </span>
            <span className="figure-label">题目</span>
          </div>
          <div className={`figure${data.cards.wrongs > 0 ? ' is-danger' : ''}`}>
            <span className="figure-value">
              {data.cards.wrongs}
              <i>道</i>
            </span>
            <span className="figure-label">错题</span>
          </div>
          <Link
            to="/wrong"
            className={`figure${data.cards.due_today > 0 ? ' is-danger' : ''}`}
            title="查看今日到期错题"
          >
            <span className="figure-value">
              {data.cards.due_today}
              <i>道</i>
            </span>
            <span className="figure-label">今日到期 · 去复习 →</span>
          </Link>
        </div>
      )}

      {data && data.empty && (
        <Empty
          icon={<BookOpen size={22} />}
          title="还没有学习数据"
          description="导入资料后就能问答、出题，并把做错的题收进错题本。"
        >
          <Link to="/library" className="btn btn-primary">
            去知识库导入资料
          </Link>
          <Link to="/practice" className="btn btn-outline">
            去练习出题
          </Link>
        </Empty>
      )}

      {data && !data.empty && (
        <div className="ov-body">
          <div className="ov-col">
            <section className="ov-block">
              <header className="ov-block-head">
                <h2>最近资料</h2>
                <Link to="/library">全部</Link>
              </header>
              {data.recent_documents.length > 0 ? (
                data.recent_documents.slice(0, 5).map((doc) => {
                  const failed = doc.status === 'failed'
                  return (
                    <Link key={doc.id} to="/library" className="ov-row">
                      <span className="ov-row-ext">
                        {doc.source_type.replace('.', '').toUpperCase() || 'TXT'}
                      </span>
                      <span className="ov-row-main">
                        <span className="ov-row-title">{doc.source_name}</span>
                        <span className="ov-row-meta">
                          <span>{doc.chunk_count} 个片段</span>
                          <span>{formatRelative(doc.created_at)}</span>
                        </span>
                      </span>
                      <span
                        className={`ov-row-state${
                          failed ? ' is-fail' : doc.status === 'ready' ? '' : ' is-busy'
                        }`}
                      >
                        {STATUS_TEXT[doc.status] ?? doc.status}
                      </span>
                    </Link>
                  )
                })
              ) : (
                <div className="ov-empty">
                  <span>这个知识库还没有资料。</span>
                  <button onClick={() => navigate('/library')}>去导入 →</button>
                </div>
              )}
            </section>
          </div>

          <div className="ov-col">
            <section className="ov-block">
              <header className="ov-block-head">
                <h2>最近到期</h2>
                <Link to="/wrong">全部</Link>
              </header>
              {data.recent_due.length > 0 ? (
                data.recent_due.slice(0, 5).map((item) => (
                  <Link key={item.wrong_answer_id} to="/wrong" className="ov-row">
                    <span className="ov-row-main">
                      <span className="ov-row-title">{item.stem || '（题干缺失）'}</span>
                      <span className="ov-row-meta">
                        <span>到期 {formatDateTime(item.fsrs_due_at)}</span>
                      </span>
                    </span>
                    <span className="ov-row-state is-fail">错 {item.wrong_count} 次</span>
                  </Link>
                ))
              ) : (
                <div className="ov-empty">
                  <span>今天没有到期的错题。</span>
                  <button onClick={() => navigate('/wrong')}>去错题本 →</button>
                </div>
              )}
            </section>
          </div>
        </div>
      )}

    </section>
  )
}
