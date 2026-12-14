import {useEffect, useRef, useState, type FormEvent} from 'react'
import {FileCheck2, GitBranch, RotateCcw, Upload} from 'lucide-react'
import {request} from '../api/stream'

type Example = {id: string; question: string; domain: string; sql: string}
type Draft = ({kind: 'few_shot'} & Example) | {kind: 'metric'; id: string; supplement: string}
type Release = {
  release_id: string; status: 'queued' | 'validating' | 'building' | 'ready' | 'failed'
  actor: string; validation: {error?: string; documents?: number}
}
type Knowledge = {
  active_version: string; previous_version: string | null; milvus_collection: string
  metrics: Record<string, {label: string; definition: string; supplement?: string}>
  few_shots: Example[]; drafts: Draft[]; releases: Release[]; rollback_available: boolean
}

const root = '/admin/knowledge'
const labels: Record<Release['status'], string> = {
  queued: '排队中', validating: '验证 SQL', building: '构建 Milvus', ready: '已验证', failed: '发布失败',
}
const empty = (): Draft => ({kind: 'few_shot', id: '', question: '', domain: 'sales', sql: ''})

async function mutate<T>(path: string, body: unknown = {}, method = 'POST'): Promise<T> {
  const response = await fetch('/api/v1' + root + path, {
    method, headers: {'Content-Type': 'application/json'}, body: method === 'DELETE' ? undefined : JSON.stringify(body),
  })
  if (!response.ok) {
    const {detail} = await response.json().catch(() => ({}))
    throw Error(typeof detail === 'string' ? detail : detail?.message ?? '知识请求失败，请检查表单')
  }
  return response.status === 204 ? undefined as T : response.json()
}

export function KnowledgePanel({onRelease}: {onRelease: () => void}) {
  const [data, setData] = useState<Knowledge>()
  const [draft, setDraft] = useState<Draft>(empty)
  const [error, setError] = useState('')
  const [pollError, setPollError] = useState('')
  const [notice, setNotice] = useState('')
  const [releaseId, setReleaseId] = useState('')
  const [busy, setBusy] = useState(false)
  const active = useRef('')
  const requested = useRef(0)
  const applied = useRef(0)
  const refreshCatalog = useRef(onRelease)
  refreshCatalog.current = onRelease

  async function refresh(signal?: AbortSignal) {
    const sequence = ++requested.current
    let next: Knowledge
    try {
      next = await request<Knowledge>(root, undefined, signal)
    } catch (failure) {
      if (!signal?.aborted && sequence >= applied.current) setPollError((failure as Error).message)
      return
    }
    if (signal?.aborted || sequence < applied.current) return
    applied.current = sequence
    if (active.current && active.current !== next.active_version) refreshCatalog.current()
    active.current = next.active_version
    setData(next)
    setPollError('')
  }

  useEffect(() => {
    const controller = new AbortController()
    let timer: number
    async function poll() {
      await refresh(controller.signal)
      if (!controller.signal.aborted) timer = window.setTimeout(poll, 1800)
    }
    void poll()
    return () => {controller.abort(); window.clearTimeout(timer)}
  }, [])

  useEffect(() => {
    const release = data?.releases.find(row => row.release_id === releaseId)
    if (release?.status === 'ready' && data?.active_version === releaseId) {
      setNotice('新版本 ' + releaseId + ' 已构建验证并生效')
      setReleaseId('')
    } else if (release?.status === 'failed') {
      setNotice('')
      setError(release.validation.error || '知识版本发布失败，请重试')
      setReleaseId('')
    }
  }, [data, releaseId])

  async function act(operation: () => Promise<string | void>) {
    setBusy(true)
    setError('')
    setNotice('')
    setReleaseId('')
    try {
      setNotice(await operation() ?? '')
      await refresh()
    } catch (failure) {
      setError((failure as Error).message)
    } finally {
      setBusy(false)
    }
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    void act(async () => {
      const result = await mutate<{estimated_scan?: number; trial_rows?: number}>('/drafts', draft)
      return result.estimated_scan === undefined ? '已保存口径草稿'
        : 'SQL 审计与只读试跑通过 · 预估扫描 ' + result.estimated_scan + ' 行 · 试跑返回 ' + result.trial_rows + ' 行'
    })
  }

  const pending = data?.releases.find(row => ['queued', 'validating', 'building'].includes(row.status))
  const currentNotice = releaseId ? '发布已排队' : notice
  const currentError = error || pollError
  const locked = busy || Boolean(pending) || Boolean(releaseId)
  return (
    <section className="panel knowledge-panel" aria-labelledby="knowledge-title">
      <header><h3 id="knowledge-title"><GitBranch size={18}/>知识发布与 Few-shot 治理</h3></header>
      {currentError && <p className="message" role="alert">{currentError}</p>}
      {currentNotice && <p className="ingestion-notice" role="status">{currentNotice}</p>}
      {!data ? <p role="status">正在加载知识版本…</p> : <>
        <dl className="knowledge-versions">
          <div><dt>激活版本</dt><dd><code>{data.active_version}</code></dd></div>
          <div><dt>Milvus 集合</dt><dd><code>{data.milvus_collection}</code></dd></div>
          <div><dt>上一版本</dt><dd><code>{data.previous_version ?? '—'}</code></dd></div>
        </dl>
        <div className="ingestion-actions">
          <button className="action solid" disabled={locked || !data.drafts.length} onClick={() => void act(async () => {
            const {release_id} = await mutate<Pick<Release, 'release_id'>>('/releases')
            setReleaseId(release_id)
          })}><Upload size={15}/>发布新版本</button>
          <button className="action" disabled={locked || !data.rollback_available} onClick={() => {
            if (window.confirm('回滚到上一知识版本？')) void act(async () => {
              await mutate('/rollback')
              return '已回滚到上一版本'
            })
          }}><RotateCcw size={15}/>回滚上一版本</button>
          {pending && <span role="status">{labels[pending.status]}</span>}
        </div>
        <form className="knowledge-form" onSubmit={save}>
          <label>草稿类型
            <select value={draft.kind} disabled={locked} onChange={event => setDraft(event.target.value === 'metric'
              ? {kind: 'metric', id: Object.keys(data.metrics)[0], supplement: ''} : empty())}>
              <option value="few_shot">Few-shot SQL</option><option value="metric">指标说明</option>
            </select>
          </label>
          {draft.kind === 'few_shot' ? <>
            <label>样例编号<input required pattern="[a-z][a-z0-9_]{0,47}" value={draft.id} disabled={locked}
              onChange={event => setDraft({...draft, id: event.target.value})}/></label>
            <label>业务域<select value={draft.domain} disabled={locked} onChange={event => setDraft({...draft, domain: event.target.value})}>
              <option value="sales">经营销售</option><option value="after_sales">退款售后</option>
              <option value="marketing">广告投放</option>
            </select></label>
            <label>样例问题<input required minLength={4} maxLength={200} value={draft.question} disabled={locked}
              onChange={event => setDraft({...draft, question: event.target.value})}/></label>
            <label className="knowledge-wide">样例 SQL<textarea required minLength={8} maxLength={6000} rows={4}
              value={draft.sql} disabled={locked} onChange={event => setDraft({...draft, sql: event.target.value})}
              placeholder="SELECT … WHERE paid_date >= :start AND paid_date < :end"/></label>
          </> : <>
            <label>指标<select value={draft.id} disabled={locked} onChange={event => setDraft({
              ...draft, id: event.target.value, supplement: data.metrics[event.target.value].supplement ?? '',
            })}>{Object.entries(data.metrics).map(([id, metric]) => <option key={id} value={id}>{metric.label}</option>)}</select></label>
            <label className="knowledge-wide">补充说明<textarea required maxLength={400} rows={3} value={draft.supplement}
              disabled={locked} onChange={event => setDraft({...draft, supplement: event.target.value})}/></label>
          </>}
          <button className="action" disabled={locked}><FileCheck2 size={15}/>校验并保存草稿</button>
        </form>
        <details open>
          <summary>待发布草稿 · {data.drafts.length}</summary>
          <ul className="knowledge-list">{data.drafts.map(row => (
            <li key={row.kind + row.id}><code>{row.id}</code>
              <button className="action" disabled={locked} onClick={() => setDraft(row)}>编辑</button>
              <button className="action" disabled={locked} onClick={() => void act(async () => {
                await mutate('/drafts/' + row.kind + '/' + row.id, {}, 'DELETE')
                return '已删除草稿'
              })}>删除</button>
            </li>
          ))}</ul>
        </details>
        <details>
          <summary>当前样例 · {data.few_shots.length}</summary>
          <ul className="knowledge-list">{data.few_shots.map(example => (
            <li key={example.id}><code>{example.id}</code><span>{example.question}</span>
              <button className="action" disabled={locked} onClick={() => setDraft({
                kind: 'few_shot', id: example.id, domain: example.domain, question: example.question, sql: example.sql,
              })}>修订</button>
            </li>
          ))}</ul>
        </details>
        <details open>
          <summary>发布历史</summary>
          <ul className="knowledge-list">{data.releases.map(row => (
            <li key={row.release_id}><code>{row.release_id}</code><span>{labels[row.status]}</span>
              <span>{row.actor}</span>
              {row.release_id === data.active_version && <strong>生效中</strong>}
              {row.validation.documents !== undefined && <span>{row.validation.documents} 个文档</span>}
              {row.validation.error && <span>{row.validation.error}</span>}
            </li>
          ))}</ul>
        </details>
      </>}
    </section>
  )
}
