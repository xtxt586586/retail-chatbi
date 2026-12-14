import {useEffect, useId, useRef, useState, type FormEvent} from 'react'
import {createRoot} from 'react-dom/client'
import {ArrowUp, ChevronDown, CircleStop, Database, DatabaseZap, LayoutDashboard, MessageSquare, Sparkles} from 'lucide-react'
import {removeThread, request, stream} from './api/stream'
import {AuditTrail, Timeline} from './results/AuditTrail'
import type {ChartOption} from './results/Chart'
import {ResultView, type Result} from './results/ResultView'
import {Catalog, type CatalogData} from './workspace/Catalog'
import {Dashboard, Kpis, type DashboardData} from './workspace/Dashboard'
import {Login} from './workspace/Login'
import {Ingestion} from './workspace/Ingestion'
import {Scenarios, Sidebar} from './workspace/Navigation'
import {intentTitle, outcomes, stages, type Detail, type SavedTurn, type SuggestedQuestion, type Thread, type Turn, type User} from './workspace/types'
import './styles.css'

function App() {
  const [user, setUser] = useState<User | null>(null)
  const [checking, setChecking] = useState(true)
  const [error, setError] = useState('')
  const [logging, setLogging] = useState(false)

  useEffect(() => {
    request<User>('/auth/me').then(setUser).catch(() => {}).finally(() => setChecking(false))
  }, [])

  async function login(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setLogging(true)
    setError('')
    const form = new FormData(event.currentTarget)
    try {
      setUser(await request<User>('/auth/login', Object.fromEntries(form)))
    } catch (failure) {
      setError((failure as Error).message)
    } finally {
      setLogging(false)
    }
  }

  if (user) return <Workspace key={user.user} user={user} onLogout={() => setUser(null)}/>

  return <Login checking={checking} logging={logging} error={error} onLogin={login}/>
}

const views = [
  {key: 'copilot', label: '经营分析 Copilot', icon: Sparkles},
  {key: 'dashboard', label: '经营概览大盘', icon: LayoutDashboard},
  {key: 'catalog', label: '数仓资产与检索', icon: Database},
  {key: 'ingestion', label: '数据接入中心', icon: DatabaseZap},
] as const
type View = typeof views[number]['key']

function useViewData<T>(path: string, enabled = true) {
  const [data, setData] = useState<T>()
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    if (!enabled) return
    const controller = new AbortController()
    request<T>(path, undefined, controller.signal)
      .then(setData)
      .catch(failure => { if (!controller.signal.aborted) setError(failure.message) })
    return () => controller.abort()
  }, [path, enabled, attempt])
  return {data, error, retry: () => { setError(''); setAttempt(value => value + 1) }}
}

function LoadingView({error, retry, compact = false}: {error: string; retry: () => void; compact?: boolean}) {
  if (error) return <div className="message" role="alert">{error}<button onClick={retry}>重试</button></div>
  return (
    <div className={'kpi-grid skeletons' + (compact ? ' compact' : '')} role="status" aria-label="加载中">
      {[0, 1, 2, 3].map(index => <div className="skeleton" key={index}/>)}
    </div>
  )
}

function Workspace({user, onLogout}: {user: User; onLogout: () => void}) {
  const [view, setView] = useState<View>('copilot')
  const availableViews = views.filter(tab => tab.key !== 'ingestion' || user.can_ingest)
  const [catalogOpened, setCatalogOpened] = useState(false)
  const dashboard = useViewData<DashboardData>('/dashboard')
  const catalog = useViewData<CatalogData>('/catalog', catalogOpened)
  const [threads, setThreads] = useState<Thread[]>([])
  const [thread, setThread] = useState('')
  const [loadingHistory, setLoadingHistory] = useState(true)
  const [selecting, setSelecting] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [turns, setTurns] = useState<Turn[]>([])
  const [kpiOverride, setKpiOverride] = useState<boolean>()
  const kpiExpanded = kpiOverride ?? turns.length < 2
  const kpiId = useId()
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const controller = useRef<AbortController | null>(null)
  const history = useRef<HTMLDivElement>(null)
  const input = useRef<HTMLInputElement>(null)

  useEffect(() => {
    let mounted = true
    request<{threads: Thread[]}>('/threads')
      .then(data => { if (mounted) setThreads(data.threads) })
      .catch(failure => { if (mounted) setError(failure.message) })
      .finally(() => { if (mounted) setLoadingHistory(false) })
    return () => { mounted = false }
  }, [])

  useEffect(() => {
    if (turns.length && history.current) {
      history.current.scrollTop = history.current.scrollHeight
    }
  }, [thread, turns.length])

  function newAnalysis() {
    setView('copilot')
    setThread('')
    setTurns([])
    setKpiOverride(undefined)
    setDraft('')
    setError('')
  }

  async function openThread(id: string) {
    setView('copilot')
    if (selecting || busy || deleting) return
    setSelecting(true)
    setError('')
    try {
      const data = await request<{turns: SavedTurn[]}>('/threads/' + id)
      setThread(id)
      setTurns(data.turns.map(summary => ({
        id: summary.id,
        text: summary.question ?? intentTitle(summary.intent),
        detail: summary.detail, result: summary.result, chart: summary.chart ?? undefined,
        insight: summary.insight, message: summary.message,
        summary,
      })))
      setKpiOverride(undefined)
      setDraft('')
    } catch (failure) {
      setError((failure as Error).message)
    } finally {
      setSelecting(false)
    }
  }

  async function deleteThread(id: string) {
    if (selecting || busy || deleting) return
    setDeleting(true)
    setError('')
    try {
      await removeThread(id)
      setThreads(items => items.filter(item => item.thread_id !== id))
      if (id === thread) newAnalysis()
    } catch (failure) {
      setError((failure as Error).message)
    } finally {
      setDeleting(false)
    }
  }

  async function ask(question: string) {
    const text = question.trim()
    if (!text || controller.current || selecting || deleting) return
    const active = new AbortController()
    controller.current = active
    setBusy(true)
    setError('')
    setDraft('')
    const id = crypto.randomUUID()
    setTurns(old => [...old, {id, text, stage: 'connecting'}])
    function advance(stage: string) {
      setTurns(old => old.map(turn => turn.id !== id ? turn : {
        ...turn, stage, visited: [...(turn.visited ?? []), ...(turn.stage ? [turn.stage] : [])],
      }))
    }
    const update = (entry: Partial<Turn>) => setTurns(old => old.map(turn =>
      turn.id === id ? {...turn, ...entry} : turn
    ))
    try {
      let current = thread
      if (!current) {
        current = (await request<{thread_id: string}>('/threads', {})).thread_id
        setThread(current)
      }
      await stream(current, text, active.signal, ({event, data}) => {
        switch (event) {
          case 'progress': advance(String(data.stage)); break
          case 'result': update({result: data as unknown as Result}); break
          case 'chart':
            if (data.option) update({chart: data.option as ChartOption})
            break
          case 'insight': update({insight: data.sentences as string[]}); break
          case 'detail': update({detail: data as unknown as Detail}); break
          case 'clarification': update({
            message: String(data.message),
            suggestion: data.suggestion as SuggestedQuestion | undefined,
            stage: undefined,
          }); break
          case 'error': update({message: String(data.message), suggestion: undefined, stage: undefined}); break
          case 'done': update({stage: undefined}); break
        }
      })
    } catch (failure) {
      update({message: active.signal.aborted ? '查询已取消' : (failure as Error).message, stage: undefined})
    } finally {
      try {
        setThreads((await request<{threads: Thread[]}>('/threads')).threads)
      } catch (failure) {
        setError((failure as Error).message)
      } finally {
        controller.current = null
        setBusy(false)
        setLoadingHistory(false)
      }
    }
  }

  async function logout() {
    try {
      await request('/auth/logout', {})
      onLogout()
    } catch (failure) {
      setError((failure as Error).message)
    }
  }

  function switchView(next: View) {
    setView(next)
    if (next === 'catalog') setCatalogOpened(true)
  }

  function prefill(question: string) {
    setDraft(question)
    setView('copilot')
    requestAnimationFrame(() => input.current?.focus())
  }

  return (
    <div className="shell">
      <Sidebar user={user} threads={threads} current={thread} disabled={busy || selecting || deleting}
        loading={loadingHistory} onSelect={openThread} onDelete={deleteThread} onNew={newAnalysis} onLogout={logout}/>
      <main className="workspace">
        <header className="top">
          <div className="top-title">
            <h1>经营分析工作台</h1>
            <span><Database size={14}/>模拟经营数据</span>
          </div>
          <div className="view-tabs" role="tablist" aria-label="工作台视图">
            {availableViews.map(({key, label, icon: Icon}, index) => (
              <button key={key} id={'tab-' + key} role="tab" aria-selected={view === key}
                aria-controls={'view-' + key} tabIndex={view === key ? 0 : -1} onClick={() => switchView(key)}
                onKeyDown={event => {
                  if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
                  event.preventDefault()
                  const count = availableViews.length
                  const next = availableViews[(index + count + (event.key === 'ArrowRight' ? 1 : -1)) % count].key
                  switchView(next)
                  document.getElementById('tab-' + next)?.focus()
                }}>
                <Icon size={16}/>{label}
              </button>
            ))}
          </div>
        </header>
        {error && <p className="message workspace-error" role="alert">{error}</p>}
        <div className="copilot-view" id="view-copilot" role="tabpanel" aria-labelledby="tab-copilot" hidden={view !== 'copilot'}>
        <div className="kpi-strip">
          <button type="button" className="kpi-toggle" aria-expanded={kpiExpanded} aria-controls={kpiId}
            onClick={() => setKpiOverride(!kpiExpanded)}>
            核心经营指标<ChevronDown size={14}/>
          </button>
          <div id={kpiId} hidden={!kpiExpanded}>
            {dashboard.data ? <Kpis data={dashboard.data} compact onAsk={prefill}/>
              : <LoadingView error={dashboard.error} retry={dashboard.retry} compact/>}
          </div>
        </div>
        <div className="history" ref={history}>
          {selecting && <p className="subtle" role="status">加载会话…</p>}
          {!turns.length && !selecting && <Scenarios user={user} onAsk={ask}/>}
          {turns.map((turn, index) => (
            <article className="turn" key={turn.id}>
              <h2><MessageSquare size={17}/>{turn.text}</h2>
              {turn.summary && <p className="saved-summary">
                {outcomes[turn.summary.outcome]}
                {turn.summary.intent && ' · ' + turn.summary.intent.regions.join('、')}
                {' · ' + new Date(turn.summary.at).toLocaleString('zh-CN')}
              </p>}
              {turn.stage && !turn.detail && (
                <section className="audit live-audit" aria-label="实时执行轨迹">
                  <p role="status" className="audit-heading">{stages[turn.stage] ?? '执行查询'}…</p>
                  <Timeline stage={turn.stage} visited={turn.visited}/>
                </section>
              )}
              {turn.message && <div className="message">
                <span>{turn.message}</span>
                <button disabled={busy} onClick={() => setDraft(turn.text)}>修改问题</button>
                {turn.suggestion && <button disabled={busy} onClick={() => void ask(turn.suggestion!.question)}>
                  {turn.suggestion.label}
                </button>}
              </div>}
              {turn.detail && <AuditTrail detail={turn.detail}
                defaultExpanded={index === turns.length - 1 || turn.detail.sql_source === 'model'
                  || turn.detail.cached_source === 'model' || Boolean(turn.detail.repairs?.count)}/>}
              {turn.result && <ResultView result={turn.result} chart={turn.chart} insight={turn.insight}
                cachedSource={turn.detail?.cached_source}/>}
            </article>
          ))}
        </div>
        <form className="composer" onSubmit={event => { event.preventDefault(); void ask(draft) }}>
          <Sparkles className="composer-icon" size={18}/>
          <input ref={input} aria-label="分析问题" placeholder="输入分析问题…" maxLength={600} value={draft}
            onChange={event => setDraft(event.target.value)}/>
          {busy ? (
            <button className="icon primary" type="button" title="停止查询" aria-label="停止查询"
              onClick={() => controller.current?.abort()}><CircleStop size={19}/></button>
          ) : (
            <button className="icon primary" disabled={!draft.trim() || selecting || deleting} title="发送"
              aria-label="发送"><ArrowUp size={19}/></button>
          )}
        </form>
        </div>
        <div className="secondary-view" id="view-dashboard" role="tabpanel" aria-labelledby="tab-dashboard" hidden={view !== 'dashboard'}>
          {view === 'dashboard' && (dashboard.data ? <Dashboard data={dashboard.data} onAsk={prefill}/>
            : <div className="view-body"><LoadingView error={dashboard.error} retry={dashboard.retry}/></div>)}
        </div>
        <div className="secondary-view" id="view-catalog" role="tabpanel" aria-labelledby="tab-catalog" hidden={view !== 'catalog'}>
          {catalogOpened && (catalog.data ? <Catalog data={catalog.data}
            canPublish={user.permissions?.includes('knowledge:publish') ?? false} onRelease={catalog.retry}/>
            : <div className="view-body"><LoadingView error={catalog.error} retry={catalog.retry}/></div>)}
        </div>
        {user.can_ingest && (
          <div className="secondary-view" id="view-ingestion" role="tabpanel" aria-labelledby="tab-ingestion" hidden={view !== 'ingestion'}>
            {view === 'ingestion' && <Ingestion onRefresh={() => { dashboard.retry(); catalog.retry() }} onInspect={prefill}/>}
          </div>
        )}
      </main>
    </div>
  )
}

createRoot(document.getElementById('root')!).render(<App/>)
