import { useMemo } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import remarkMath from 'remark-math'
import remarkBreaks from 'remark-breaks'
import rehypeKatex from 'rehype-katex'
import rehypeHighlight from 'rehype-highlight'
import 'katex/dist/katex.min.css'

/**
 * 来源的显示顺序决定角标 [n]。
 *
 * 笔记来源没有显式的 index 字段（后端只给 chunk_id/snippet），
 * 而问答的引用自带 index，所以这里两者都吃：优先用 index，缺省按数组顺序。
 */
export interface MarkdownSource {
  chunk_id: string
  snippet?: string
  index?: number
  missing?: boolean
}

/**
 * 笔记正文渲染。
 *
 * `[[chunk:xxx]]` 不能交给 `dangerouslySetInnerHTML` 处理（LLM 输出不可全信）：
 * 先改写成 Markdown 链接，再由自定义 `a` 渲染器换成可点击的角标。
 * - `[[chunk:xxx]]` → `[n](#chunk-xxx)`
 * - `<!--ai-->`    → 灰色「AI 补写」徽记
 */
function transform(markdown: string, index: Map<string, number>): string {
  const lines = markdown.split('\n')
  let inFence = false

  return lines
    .map((line) => {
      if (line.trimStart().startsWith('```')) {
        inFence = !inFence
        return line
      }
      if (inFence) return line

      let out = line.replace(/\[\[chunk:([A-Za-z0-9_-]+)\]\]/g, (whole, id: string) => {
        const n = index.get(id)
        // 源码里出现但已不在来源列表中的角标（资料被删）不渲染，避免露出原始标记
        return n ? `[${n}](#chunk-${id})` : ''
      })
      out = out.replace(/<!--ai-->/g, '[AI 补写](#ai-written)')
      return out
    })
    .join('\n')
}

interface Props {
  markdown: string
  sources?: MarkdownSource[]
  onCite?: (chunkId: string) => void
  className?: string
}

export default function MarkdownView({ markdown, sources = [], onCite, className = '' }: Props) {
  const index = useMemo(() => {
    const map = new Map<string, number>()
    sources.forEach((source, i) => {
      map.set(source.chunk_id, source.index ?? i + 1)
    })
    return map
  }, [sources])

  const content = useMemo(() => transform(markdown, index), [markdown, index])

  return (
    <div className={`md ${className}`}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm, remarkMath, remarkBreaks]}
        rehypePlugins={[rehypeKatex, [rehypeHighlight, { detect: true, ignoreMissing: true }]]}
        components={{
          a({ href, children }) {
            if (href?.startsWith('#chunk-')) {
              const chunkId = href.slice('#chunk-'.length)
              const source = sources.find((s) => s.chunk_id === chunkId)
              return (
                <button
                  type="button"
                  className="cite"
                  data-missing={source?.missing ?? false}
                  title={source?.missing ? '来源资料已删除' : '查看原文片段'}
                  onClick={() => onCite?.(chunkId)}
                >
                  {children}
                </button>
              )
            }
            if (href === '#ai-written') {
              return <span className="ai-mark">AI 补写</span>
            }
            return (
              <a href={href} target="_blank" rel="noreferrer noopener">
                {children}
              </a>
            )
          },
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  )
}
