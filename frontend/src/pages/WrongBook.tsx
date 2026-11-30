import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  CalendarClock,
  ChevronDown,
  Clock,
  Filter,
  NotebookPen,
  RefreshCw,
  RotateCcw,
  Trash2,
  TriangleAlert,
} from 'lucide-react'
import Button from '../components/ui/Button'
import Empty, { Spinner } from '../components/ui/Feedback'
import HelpTip from '../components/ui/HelpTip'
import { Switch } from '../components/ui/Field'
import { useToast } from '../components/ui/Toast'
import { errText, formatClock, LETTERS } from '../components/practice/shared'
import { useKB } from '../context/KBContext'
import {
  deleteWrongAnswer,
  getDue,
  listWrongAnswers,
  masterWrongAnswer,
  retryWrongAnswers,
  unmasterWrongAnswer,
  type WrongAnswerItem,
} from '../api/client'

type Tab = 'due' | 'book'

interface CardActions {
  onMaster: (item: WrongAnswerItem) => void
  onUnmaster: (item: WrongAnswerItem) => void
  onRetry: (item: WrongAnswerItem) => void
  onForget: (item: WrongAnswerItem) => void
  onSelect: (id: string) => void
  busy: boolean
}

/** 错题本（PRD_v2 §4.6 / §6）：今日到期 + 错题本，支持标已掌握与按快照重练。 */
export default function WrongBook() {
  const toast = useToast()
  const navigate = useNavigate()
  const { kbs, current } = useKB()

  const [tab, setTab] = useState<Tab>('due')
  const [allKbs, setAllKbs] = useState(false)
  const [includeMastered, setIncludeMastered] = useState(false)
  const [due, setDue] = useState<{ items: WrongAnswerItem[]; today_count: number }>({
    items: [],
    today_count: 0,
  })
  const [book, setBook] = useState<WrongAnswerItem[]>([])
  const [selected, setSelected] = useState<string[]>([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)

  const kbId = allKbs ? undefined : current?.id

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const [dueData, wrongData] = await Promise.all([
        getDue(kbId),
        listWrongAnswers({ kb_id: kbId, include_mastered: includeMastered, limit: 50 }),
      ])
      setDue(dueData)
      setBook(wrongData)
      const valid = new Set([...dueData.items, ...wrongData].map((item) => item.id))
      setSelected((prev) => prev.filter((id) => valid.has(id)))
    } catch (error) {
      toast.error(errText(error))
    } finally {
      setLoading(false)
    }
  }, [kbId, includeMastered, toast])

  useEffect(() => {
    void load()
  }, [load])

  const items = tab === 'due' ? due.items : book
  const selectedInView = useMemo(
    () => items.filter((item) => selected.includes(item.id)).length,
    [items, selected]
  )
  const allSelected = items.length > 0 && selectedInView === items.length

  const toggleSelect = (id: string) =>
    setSelected((prev) => (prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]))

  const toggleSelectAll = () => {
    const ids = items.map((item) => item.id)
    setSelected((prev) =>
      allSelected
        ? prev.filter((id) => !ids.includes(id))
        : Array.from(new Set([...prev, ...ids]))
    )
  }

  const retry = async (ids: string[]) => {
    if (ids.length === 0) return
    if (ids.length > 20) {
      toast.warn('单次最多重练 20 题，请减少勾选')
      return
    }
    setBusy(true)
    try {
      const session = await retryWrongAnswers(ids)
      navigate(`/practice?session=${session.id}`)
    } catch (error) {
      toast.error(errText(error))
    } finally {
      setBusy(false)
    }
  }

  const markMastered = async (item: WrongAnswerItem) => {
    try {
      await masterWrongAnswer(item.id)
      toast.success('已标记掌握')
      await load()
    } catch (error) {
      toast.error(errText(error))
    }
  }

  const markUnmastered = async (item: WrongAnswerItem) => {
    try {
      await unmasterWrongAnswer(item.id)
      toast.success('已取消掌握')
      await load()
    } catch (error) {
      toast.error(errText(error))
    }
  }

  /** 已会、不再练：直接从错题本删除，之后不再出现在到期与重练里。 */
  const forgetWrong = async (item: WrongAnswerItem) => {
    if (!window.confirm('已经会了、不再练这道题？它会从错题本移除。')) return
    try {
      await deleteWrongAnswer(item.id)
      toast.success('已移出错题本')
      setSelected((prev) => prev.filter((id) => id !== item.id))
      await load()
    } catch (error) {
      toast.error(errText(error))
    }
  }

  const cardActions: CardActions = {
    onMaster: (item) => void markMastered(item),
    onUnmaster: (item) => void markUnmastered(item),
    onRetry: (item) => void retry([item.id]),
    onForget: (item) => void forgetWrong(item),
    onSelect: toggleSelect,
    busy,
  }

  return (
    <section className="page">
      <header className="page-head">
        <div>
          <h1>错题本</h1>
          <p className="page-sub">
            按遗忘规律安排复习；答错自动收录，同一题只累加次数。
            <HelpTip>
              复习时间由间隔复习算法（FSRS）安排：答得越稳，间隔拉得越长；到期才会进入今日队列。
            </HelpTip>
          </p>
        </div>
        <div className="page-actions">
          <Button
            size="sm"
            variant="ghost"
            icon={<RefreshCw size={13} />}
            loading={loading}
            onClick={() => void load()}
          >
            刷新
          </Button>
          <Button
            size="sm"
            variant="primary"
            icon={<RotateCcw size={13} />}
            loading={busy}
            disabled={selected.length === 0}
            onClick={() => void retry(selected)}
          >
            批量重练{selected.length ? ` (${selected.length})` : ''}
          </Button>
        </div>
      </header>

      <div className="wb-filters">
        <div className="wb-row">
          <span className="wb-label">
            <Filter size={11} /> 知识库
          </span>
          <button
            className="chip"
            data-on={!allKbs && Boolean(current)}
            disabled={!current}
            onClick={() => setAllKbs(false)}
          >
            当前：{current?.name ?? '暂无知识库'}
          </button>
          <button className="chip" data-on={allKbs} onClick={() => setAllKbs(true)}>
            全部知识库
          </button>
          {kbs.length > 1 && !allKbs && (
            <span className="muted" style={{ fontSize: 12 }}>
              共 {kbs.length} 个库，可在左侧切换
            </span>
          )}

          {tab === 'book' && (
            <>
              <span className="wb-label" style={{ width: 'auto', marginLeft: 8 }}>
                已掌握
              </span>
              <Switch
                label="包含已掌握"
                checked={includeMastered}
                onChange={setIncludeMastered}
              />
            </>
          )}
        </div>
      </div>

      <div className="wb-tabs">
        <button data-on={tab === 'due'} onClick={() => setTab('due')}>
          <Clock size={13} /> 今日到期
          <span className="wb-tab-n">{due.today_count}</span>
        </button>
        <button data-on={tab === 'book'} onClick={() => setTab('book')}>
          <NotebookPen size={13} /> 错题本
          <span className="wb-tab-n">{book.length}</span>
        </button>
      </div>

      <div className="card">
        <div className="card-head">
          <h2>
            {tab === 'due' ? <CalendarClock size={15} /> : <NotebookPen size={15} />}
            {tab === 'due' ? '今日到期' : '错题记录'}
          </h2>
          <span className="head-note">
            {loading ? '加载中…' : tab === 'due' ? `${due.today_count} 题到期` : `${book.length} 条`}
          </span>
          <div style={{ marginLeft: 'auto', display: 'flex', gap: 8 }}>
            <Button
              size="sm"
              variant="ghost"
              onClick={toggleSelectAll}
              disabled={items.length === 0}
            >
              {allSelected ? '取消全选' : '全选本页'}
            </Button>
            <Button
              size="sm"
              variant="outline"
              icon={<RotateCcw size={13} />}
              loading={busy}
              disabled={selectedInView === 0}
              onClick={() =>
                void retry(items.filter((item) => selected.includes(item.id)).map((item) => item.id))
              }
            >
              重练选中
            </Button>
          </div>
        </div>

        {loading ? (
          <Spinner text="正在加载错题…" />
        ) : items.length === 0 ? (
          <Empty
            icon={<TriangleAlert size={18} />}
            title={tab === 'due' ? '今天没有到期错题' : '错题本还是空的'}
            description={
              tab === 'due'
                ? '到期队列会按复习计划自动出现，先把这一轮练扎实。'
                : includeMastered
                  ? '当前知识库下还没有任何错题记录。'
                  : '答错的题会自动收进来；已掌握的可以打开「包含已掌握」查看。'
            }
          >
            <Button size="sm" variant="primary" onClick={() => navigate('/practice')}>
              去练习出题
            </Button>
          </Empty>
        ) : (
          <div>
            {items.map((item) => (
              <WrongCard
                key={item.id}
                item={item}
                picked={selected.includes(item.id)}
                actions={cardActions}
              />
            ))}
          </div>
        )}
      </div>
    </section>
  )
}

function WrongCard({
  item,
  picked,
  actions,
}: {
  item: WrongAnswerItem
  picked: boolean
  actions: CardActions
}) {
  const [open, setOpen] = useState(false)
  const mastered = item.manual_mastered

  return (
    <article
      className="wb-item"
      data-picked={picked}
      style={mastered ? { opacity: 0.68 } : undefined}
    >
      <div className="wb-item-head">
        <button
          type="button"
          className="wb-check"
          data-on={picked}
          aria-label={picked ? '取消选择' : '选择这道错题'}
          onClick={() => actions.onSelect(item.id)}
        >
          {picked && <span />}
        </button>
        <span className="wb-times" data-repeat={item.wrong_count > 1}>
          错 {item.wrong_count} 次
        </span>
        <span className="tag">
          最近错误 {formatClock(item.last_wrong_at) || '—'}
        </span>
        <span className="tag">
          下次复习 {item.fsrs_due_at ? formatClock(item.fsrs_due_at) : '未安排'}
        </span>
        {mastered && <span className="tag tag-ok">已掌握</span>}

        <div className="wb-item-actions">
          <Button
            size="sm"
            variant="ghost"
            onClick={() => (mastered ? actions.onUnmaster(item) : actions.onMaster(item))}
          >
            {mastered ? '取消掌握' : '标记已掌握'}
          </Button>
          <Button
            size="sm"
            variant="outline"
            icon={<RotateCcw size={12} />}
            loading={actions.busy}
            onClick={() => actions.onRetry(item)}
          >
            重练
          </Button>
          <Button
            size="sm"
            variant="ghost"
            icon={<Trash2 size={12} />}
            disabled={actions.busy}
            onClick={() => actions.onForget(item)}
          >
            已会，不再练
          </Button>
        </div>
      </div>

      <p className="pq-stem">{item.stem}</p>

      {item.options.length > 0 && (
        <div className="pq-options">
          {item.options.map((option, index) => {
            const letter = LETTERS[index] ?? ''
            const correct = isCorrectOption(option, letter, item.answer)
            return (
              <button
                type="button"
                key={`${item.id}-${letter}`}
                className="pq-option"
                data-static="true"
                data-tone={correct ? 'correct' : undefined}
              >
                <span className="pq-option-key">{letter}</span>
                <span>{option}</span>
              </button>
            )
          })}
        </div>
      )}

      <div className="res-compare">
        <div className="res-pair" data-kind="yours">
          <span className="res-pair-k">你的答案</span>
          <span className="res-pair-v">{formatWrongAnswer(item.options, item.user_answer)}</span>
        </div>
        <span className="res-pair-arrow">→</span>
        <div className="res-pair" data-kind="right">
          <span className="res-pair-k">正确答案</span>
          <span className="res-pair-v">{formatWrongAnswer(item.options, item.answer)}</span>
        </div>
        {item.explanation && (
          <div className="wb-item-actions">
            <button className="pq-link" onClick={() => setOpen((prev) => !prev)}>
              {open ? '收起解析' : '查看解析'}
              <ChevronDown
                size={11}
                style={{ transform: open ? 'rotate(180deg)' : undefined }}
              />
            </button>
          </div>
        )}
      </div>

      {open && item.explanation && (
        <div className="pq-answer">
          <div className="pq-answer-line">
            <span className="pq-answer-k">解析</span>
            <span className="pq-answer-v">{item.explanation}</span>
          </div>
        </div>
      )}
    </article>
  )
}

/** 选项字母命中判断：字母答案按字母比对，文本答案按选项原文比对。 */
function isCorrectOption(option: string, letter: string, answer: string): boolean {
  if (!answer) return false
  if (/^[A-F]+$/i.test(answer)) return answer.toUpperCase().includes(letter)
  return option === answer
}

/** 把字母答案展开成 `A. 选项内容`；文本答案原样显示。 */
function formatWrongAnswer(options: string[], value: string): string {
  if (!value) return '未作答'
  if (options.length > 0 && /^[A-F]+$/i.test(value)) {
    return value
      .toUpperCase()
      .split('')
      .map((letter) => {
        const index = LETTERS.indexOf(letter)
        return index >= 0 && options[index] ? `${letter}. ${options[index]}` : letter
      })
      .join('；')
  }
  return value
}
