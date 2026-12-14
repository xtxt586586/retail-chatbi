import {useEffect, useRef, useState, type FormEvent} from 'react'
import {ArrowUpRight, DatabaseZap, Download, FileCheck2, FlaskConical, RefreshCw} from 'lucide-react'
import {
  ingestion, IngestionError, type BatchPage, type DataState, type RowCounts,
  type Status, type TableTemplate, type Validation,
} from '../api/ingestion'

const tableNames: Record<string, string> = {
  dim_store: '店铺', dim_sku: '商品 SKU', dim_campaign: '投放活动', fact_order: '订单',
  fact_order_item: '订单明细', fact_refund: '退款售后', fact_ad_daily: '广告日消耗',
}

const labels: Record<Status, string> = {
  committed: '已提交 · 待同步',
  syncing: '正在同步',
  ready: '召回就绪',
  sync_failed: '同步失败',
}

function Counts({counts}: {counts: Record<string, RowCounts>}) {
  return (
    <ul className="ingestion-counts">
      {Object.entries(counts).map(([table, row]) => (
        <li key={table}>
          <strong>{tableNames[table]}</strong>
          <span>新增 {row.inserted} · 更新 {row.updated} · 无变化 {row.unchanged}</span>
        </li>
      ))}
    </ul>
  )
}

export function Ingestion({onRefresh, onInspect}: {
  onRefresh: () => void
  onInspect: (question: string) => void
}) {
  const [state, setState] = useState<DataState>()
  const [page, setPage] = useState<BatchPage>({batches: [], before: null})
  const [templates, setTemplates] = useState<TableTemplate[]>([])
  const [files, setFiles] = useState<File[]>([])
  const [validation, setValidation] = useState<Validation>()
  const [error, setError] = useState<Error>()
  const [notice, setNotice] = useState('')
  const [working, setWorking] = useState('')
  const [watermark, setWatermark] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const [older, setOlder] = useState<BatchPage>()
  const fileInput = useRef<HTMLInputElement>(null)
  const uploadKey = useRef('')
  const simulationKey = useRef('')
  const refreshedRevision = useRef<number | undefined>(undefined)
  const onRefreshRef = useRef(onRefresh)
  onRefreshRef.current = onRefresh

  async function refresh() {
    const [current, recent] = await Promise.all([ingestion.state(), ingestion.batches()])
    setState(current)
    setPage(recent)
    if (refreshedRevision.current !== undefined && current.revision !== refreshedRevision.current) {
      onRefreshRef.current()
    }
    refreshedRevision.current = current.revision
  }

  useEffect(() => {
    let active = true
    let timer: number | undefined
    ingestion.templates().then(result => {
      if (active) setTemplates(result.tables)
    }).catch(failure => { if (active) setError(failure) })
    async function poll() {
      try {
        await refresh()
      } catch (failure) {
        if (active) setError(current => current ?? failure as Error)
      } finally {
        if (active) timer = window.setTimeout(poll, 2200)
      }
    }
    void poll()
    return () => { active = false; window.clearTimeout(timer) }
  }, [])

  async function act(name: string, operation: () => Promise<void>) {
    setWorking(name)
    setError(undefined)
    setNotice('')
    try {
      await operation()
    } catch (failure) {
      setError(failure as Error)
    } finally {
      setWorking('')
    }
  }

  function validate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    void act('validate', async () => {
      setValidation(undefined)
      setValidation(await ingestion.validate(files))
      setNotice('校验通过，可提交整个批次')
    })
  }

  function commit() {
    void act('commit', async () => {
      uploadKey.current ||= crypto.randomUUID()
      const batch = await ingestion.submit(files, uploadKey.current)
      setFiles([])
      setValidation(undefined)
      uploadKey.current = ''
      if (fileInput.current) fileInput.current.value = ''
      setNotice('已提交批次 #' + batch.revision)
      onRefresh()
      await refresh()
    })
  }

  function simulate() {
    void act('simulate', async () => {
      simulationKey.current ||= crypto.randomUUID()
      const batch = await ingestion.simulate(simulationKey.current)
      simulationKey.current = ''
      setNotice('已提交模拟批次 #' + batch.revision + ' · ' + batch.summary.store_name)
      onRefresh()
      await refresh()
    })
  }

  function declare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    void act('declare', async () => {
      await ingestion.declare(watermark)
      setConfirmed(false)
      setNotice('已更新完整水位')
      onRefresh()
      await refresh()
    })
  }

  const issues = error instanceof IngestionError ? error.issues : []
  const items = [...page.batches, ...(older?.batches.filter(
    batch => batch.revision < (page.batches.at(-1)?.revision ?? Infinity),
  ) ?? [])]
  const next = older ? older.before : page.before

  return (
    <div className="view-body ingestion">
      <header className="view-heading">
        <div>
          <h2>数据接入中心</h2>
          <p><DatabaseZap size={15}/>提交后即可查数，ES 同步完成后可按新实体召回。</p>
        </div>
        <button className="action solid" disabled={Boolean(working)} onClick={simulate}>
          <FlaskConical size={16}/>{working === 'simulate' ? '正在提交…' : '导入模拟增量'}
        </button>
      </header>
      {notice && <p className="ingestion-notice" role="status">{notice}</p>}
      {error && (
        <div className="ingestion-errors" role="alert">
          <strong>{error.message}</strong>
          {issues.length > 0 && (
            <ul>{issues.map((issue, index) => (
              <li key={index}>{issue.file} · 第 {issue.line} 行{issue.column && ' · ' + issue.column} · {issue.message}</li>
            ))}</ul>
          )}
        </div>
      )}
      <div className="ingestion-grid">
        <section className="panel ingestion-card" aria-labelledby="ingestion-upload">
          <h3 id="ingestion-upload">CSV 批量上传</h3>
          <p>每批最多 10 MiB、20,000 行。可同时上传有关联的表，文件名沿用模板。</p>
          <ul className="ingestion-templates" aria-label="下载 CSV 模板">
            {templates.map(table => (
              <li key={table.key}>
                <a className="action" href={ingestion.templateLink(table.key)}>
                  <Download size={13}/>{tableNames[table.key]}
                </a>
              </li>
            ))}
          </ul>
          <form onSubmit={validate}>
            <label htmlFor="ingestion-files" className="ingestion-label">选择 CSV 文件</label>
            <input id="ingestion-files" ref={fileInput} type="file" accept=".csv,text/csv" multiple
              disabled={Boolean(working)} onChange={event => {
                setFiles(Array.from(event.target.files ?? []))
                setValidation(undefined)
                setError(undefined)
                setNotice('')
                uploadKey.current = ''
              }}/>
            <div className="ingestion-actions">
              <button className="action" disabled={!files.length || Boolean(working)}>
                <FileCheck2 size={15}/>{working === 'validate' ? '正在校验…' : '预校验'}
              </button>
              <button className="action solid" type="button" disabled={!validation || Boolean(working)} onClick={commit}>
                {working === 'commit' ? '正在提交…' : '提交批次'}
              </button>
            </div>
          </form>
          {validation && <Counts counts={validation.counts}/>}
        </section>
        <section className="panel ingestion-card" aria-labelledby="ingestion-watermarks">
          <h3 id="ingestion-watermarks">数据水位</h3>
          <dl className="watermark-values">
            <div><dt>观察水位（不含）</dt><dd>{state?.observed_data_before ?? '—'}</dd></div>
            <div><dt>完整水位（不含）</dt><dd>{state?.complete_data_before ?? '—'}</dd></div>
          </dl>
          <p>趋势与 Copilot 使用观察水位。完整月指标和成熟退货率使用完整水位。</p>
          <form onSubmit={declare} className="watermark-form">
            <label className="ingestion-label" htmlFor="complete-watermark">声明完整数据截至日（不含）</label>
            <input id="complete-watermark" type="date" value={watermark} required
              min={state?.complete_data_before} max={state?.observed_data_before}
              disabled={!state || Boolean(working)} onChange={event => setWatermark(event.target.value)}/>
            <label className="watermark-confirm">
              <input type="checkbox" checked={confirmed} disabled={Boolean(working)}
                onChange={event => setConfirmed(event.target.checked)}/>
              确认截至该日期前，订单、订单明细、退款和投放数据均已补齐
            </label>
            <button className="action" disabled={!watermark || !confirmed || Boolean(working)}>确认完整水位</button>
          </form>
        </section>
      </div>
      <section className="panel ingestion-card" aria-labelledby="ingestion-batches">
        <h3 id="ingestion-batches">导入批次</h3>
        {!items.length && <p>{state ? '暂无导入批次' : '正在加载批次…'}</p>}
        <ul className="ingestion-batches">
          {items.map(batch => (
            <li key={batch.batch_id} className="ingestion-batch">
              <details>
                <summary>
                  <span><strong>#{batch.revision} · {batch.source === 'simulate' ? '模拟增量' : 'CSV 导入'}</strong>
                    <small>{batch.summary.rows} 行 · {batch.actor}{batch.summary.store_name && ' · ' + batch.summary.store_name}</small>
                  </span>
                  <span className={'ingestion-status status-' + batch.status}>{labels[batch.status]}</span>
                </summary>
                <Counts counts={batch.counts}/>
                <p>同步尝试 {batch.attempts} 次{batch.error_code && ' · ES 同步失败'}</p>
              </details>
              {batch.status === 'sync_failed' && (
                <button className="action" disabled={Boolean(working)} onClick={() => void act('retry', async () => {
                  await ingestion.retry(batch.batch_id)
                  setNotice('已重新排队同步批次 #' + batch.revision)
                  await refresh()
                })}>
                  <RefreshCw size={14}/>重试同步
                </button>
              )}
              {batch.status === 'ready' && batch.summary.store_name && (
                <button className="action" onClick={() => onInspect('本月' + batch.summary.store_name + '净 GMV')}>
                  在 Copilot 中查询新店铺<ArrowUpRight size={14}/>
                </button>
              )}
            </li>
          ))}
        </ul>
        {next && <button className="action" disabled={Boolean(working)} onClick={() => void act('older', async () => {
          const more = await ingestion.batches(next)
          setOlder(previous => ({batches: [...(previous?.batches ?? []), ...more.batches], before: more.before}))
        })}>加载更早批次</button>}
      </section>
    </div>
  )
}
