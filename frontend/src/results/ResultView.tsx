import {useRef, useState} from 'react'
import {ChartNoAxesCombined, Download, Hash, ImageDown, Inbox, Sparkles, Table2} from 'lucide-react'
import {Chart, type ChartOption} from './Chart'

type Cell = string | number | boolean | null

export type Result = {
  metric: string
  columns: string[]
  rows: Cell[][]
  value_column?: number | null
  scalar_column?: number | null
  definition?: string
  truncated: boolean
  period: {start: string; end: string}
  data_before: string
  rate: boolean
  cache: string
}

function csvCell(cell: Cell) {
  if (cell === null) return ''
  const text = typeof cell === 'string' && /^[\s\uFEFF]*[=+\-@]|^[\t\r\n]/u.test(cell) ? "'" + cell : String(cell)
  return '"' + text.replaceAll('"', '""') + '"'
}

export function ResultView({result, chart, insight, cachedSource}: {
  result: Result
  chart?: ChartOption
  insight?: string[]
  cachedSource?: 'template' | 'model' | null
}) {
  const [mode, setMode] = useState<'chart' | 'table'>('chart')
  const image = useRef<(() => string) | null>(null)
  const scalarColumn = result.scalar_column
  const scalar = scalarColumn == null ? null : result.rows[0]?.[scalarColumn]
  const showKpi = scalar != null
  const columns = result.columns.map(column => (
    column === 'bucket' ? '维度' : column === 'value' ? result.metric : column
  ))

  function format(cell: Cell, column: number) {
    if (cell === null) return '—'
    if (typeof cell !== 'number') return String(cell)
    return cell.toLocaleString('zh-CN', {
      maximumFractionDigits: 2,
      style: result.rate && column === (result.value_column ?? 1) ? 'percent' : 'decimal',
    })
  }

  function exportCsv() {
    const csv = [columns, ...result.rows].map(row => row.map(csvCell).join(',')).join('\r\n')
    const url = URL.createObjectURL(new Blob(['\uFEFF', csv], {type: 'text/csv;charset=utf-8'}))
    const link = document.createElement('a')
    link.href = url
    link.download = 'chatbi-' + result.period.start + '.csv'
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }

  function saveImage() {
    if (!image.current) return
    const link = document.createElement('a')
    link.href = image.current()
    link.download = 'chatbi-' + result.period.start + '.png'
    link.click()
  }

  return (
    <section className="result">
      <header className="result-head">
        <div>
          <h3>{result.metric}</h3>
          <small>{result.period.start} 至 {result.period.end}（不含）</small>
        </div>
        <div className="result-tools">
          {(chart || showKpi) && (
            <div className="segments" role="group" aria-label="结果视图">
              <button title={showKpi ? '指标卡片' : '图表'} aria-label={showKpi ? '指标卡片' : '图表'}
                aria-pressed={mode === 'chart'} onClick={() => setMode('chart')}>
                {showKpi ? <Hash size={17}/> : <ChartNoAxesCombined size={17}/>}
              </button>
              <button title="数据表" aria-label="数据表" aria-pressed={mode === 'table'} onClick={() => setMode('table')}>
                <Table2 size={17}/>
              </button>
            </div>
          )}
          {chart && mode === 'chart' && (
            <button className="icon download" title="保存图表 PNG" aria-label="保存图表 PNG" onClick={saveImage}>
              <ImageDown size={17}/>
            </button>
          )}
          <button className="icon download" title="导出 CSV" aria-label="导出 CSV" disabled={!result.rows.length}
            onClick={exportCsv}><Download size={17}/></button>
        </div>
      </header>
      {showKpi && mode === 'chart' ? (
        <div key="kpi" className="result-kpi" aria-label="指标汇总">
          <span>合计</span><strong className="tabular-nums">{format(scalar, scalarColumn!)}</strong>
        </div>
      ) : chart && mode === 'chart' ? (
        <Chart key="chart" option={chart} label={result.metric + '图表'} image={image}/>
      ) : result.rows.length ? (
        <div key="table" className="table-scroll">
          <table>
            <thead><tr>{columns.map((column, index) => <th key={index} scope="col">{column}</th>)}</tr></thead>
            <tbody>
              {result.rows.map((row, index) => (
                <tr key={index}>{row.map((cell, column) => <td key={column}>{format(cell, column)}</td>)}</tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="view-empty"><Inbox size={23}/><span>当前分析范围内无匹配记录</span></div>
      )}
      {!!insight?.length && (
        <section className="insights">
          <h4><Sparkles size={16}/>经营洞察</h4>
          <ul>{insight.map((line, index) => <li key={index}>{line}</li>)}</ul>
        </section>
      )}
      <footer className="subtle">
        {result.definition}{result.truncated ? ' · 结果已截断' : ''}
        {result.cache !== 'miss' && (cachedSource === 'model' ? ' · 模型 SQL 缓存命中' : ' · SQL 模板缓存命中')}
      </footer>
    </section>
  )
}
