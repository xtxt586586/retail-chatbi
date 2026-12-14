import {useCallback, useMemo} from 'react'
import {ArrowDownRight, ArrowUpRight, CalendarDays, CircleDollarSign, Minus, MousePointerClick, PackageCheck, RotateCcw} from 'lucide-react'
import {Chart, type ChartOption} from '../results/Chart'

type Period = {start: string; end: string}
type Point = {label: string; value: number}
type MetricKey = 'net_gmv' | 'orders' | 'return_rate' | 'roas'
type Metric = {
  key: MetricKey
  value: number | null
  previous: number | null
  change: number | null
  period: Period
  previous_period: Period
}
export type DashboardData = {
  observed_data_before: string
  complete_data_before: string
  period: Period
  trend_period: Period
  metrics: Metric[]
  trend: Point[]
  channels: Point[]
}

const metricInfo = {
  net_gmv: {label: '净 GMV', icon: CircleDollarSign, question: '净 GMV'},
  orders: {label: '支付订单数', icon: PackageCheck, question: '支付订单数'},
  return_rate: {label: '30 天退货订单率', icon: RotateCcw, question: '退货订单率'},
  roas: {label: '投放 ROAS', icon: MousePointerClick, question: '投放 ROAS'},
}

function number(value: number, digits = 2) {
  return value.toLocaleString('zh-CN', {maximumFractionDigits: digits})
}

function format(metric: Metric) {
  if (metric.value === null) return '—'
  if (metric.key === 'net_gmv') return '¥' + number(metric.value)
  if (metric.key === 'return_rate') return number(metric.value * 100) + '%'
  if (metric.key === 'roas') return number(metric.value) + '×'
  return number(metric.value, 0)
}

function change(metric: Metric) {
  if (metric.change === null) return '暂无环比'
  const sign = metric.change > 0 ? '+' : ''
  if (metric.key === 'roas') return sign + number(metric.change) + '×'
  return sign + number(metric.change * 100) + (metric.key === 'return_rate' ? ' pp' : '%')
}

function inclusiveEnd(end: string) {
  let [year, month, day] = end.split('-').map(Number)
  if (--day === 0) {
    if (--month === 0) {
      month = 12
      year -= 1
    }
    const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0)
    day = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1]
  }
  return [String(year).padStart(4, '0'), ...[month, day].map(value => String(value).padStart(2, '0'))].join('-')
}

function interval(period: Period) {
  return period.start < period.end ? period.start + ' 至 ' + inclusiveEnd(period.end) : '暂无成熟队列'
}

export function Kpis({data, compact = false, onAsk}: {
  data: DashboardData
  compact?: boolean
  onAsk: (question: string) => void
}) {
  return (
    <div className={'kpi-grid' + (compact ? ' compact' : '')} aria-label="核心经营指标">
      {data.metrics.map(metric => {
        const {label, icon: Icon, question} = metricInfo[metric.key]
        const delta = metric.change ?? 0
        const favorable = metric.key === 'return_rate' ? delta < 0 : delta > 0
        const Trend = delta > 0 ? ArrowUpRight : delta < 0 ? ArrowDownRight : Minus
        const valid = metric.period.start < metric.period.end
        return (
          <button className="kpi-card" key={metric.key} disabled={!valid}
            title={interval(metric.period) + ' · 对比 ' + interval(metric.previous_period)}
            onClick={() => onAsk(interval(metric.period) + ' ' + question)}>
            <span className="kpi-label"><Icon size={15}/>{label}</span>
            <strong className="tabular-nums">{format(metric)}</strong>
            {!compact && (
              <span className="kpi-foot">
                <span className={'delta ' + (!delta ? 'flat' : favorable ? 'good' : 'bad')}>
                  <Trend size={13}/>{change(metric)}
                </span>
                <span>{metric.key === 'return_rate' ? '成熟队列对比' : '较上月'}</span>
              </span>
            )}
          </button>
        )
      })}
    </div>
  )
}

export function Dashboard({data, onAsk}: {data: DashboardData; onAsk: (question: string) => void}) {
  const trend = useMemo<ChartOption>(() => ({
    tooltip: {trigger: 'axis'},
    xAxis: {type: 'category', boundaryGap: false, data: data.trend.map(point => point.label.slice(5))},
    yAxis: {type: 'value'},
    series: [{name: '净 GMV（元）', type: 'line', data: data.trend.map(point => point.value)}],
  }), [data.trend])
  const channel = useMemo<ChartOption>(() => {
    const points = [...data.channels].sort((left, right) => right.value - left.value)
    return {
      tooltip: {trigger: 'axis'},
      xAxis: {type: 'category', data: points.map(point => point.label)},
      yAxis: {type: 'value'},
      series: [{name: '渠道净 GMV（元）', type: 'bar', data: points.map(point => point.value)}],
    }
  }, [data.channels])
  const month = interval(data.period)
  const askDate = useCallback((label: string) => {
    const point = data.trend.find(day => day.label.slice(5) === label)
    if (point) onAsk(point.label + ' 净 GMV')
  }, [data.trend, onAsk])
  const channelPeriod = interval(data.trend_period)
  const askChannel = useCallback((label: string) => onAsk(channelPeriod + ' ' + label + '渠道净 GMV'), [channelPeriod, onAsk])
  return (
    <div className="view-body">
      <header className="view-heading">
        <div>
          <h2>经营概览大盘</h2>
          <p><CalendarDays size={14}/>完整月 {month} · 完整水位 {data.complete_data_before}（不含）</p>
        </div>
        <button className="action" onClick={() => onAsk(channelPeriod + ' 按渠道净 GMV')}>
          在 Copilot 中继续追问<ArrowUpRight size={15}/>
        </button>
      </header>
      <Kpis data={data} onAsk={onAsk}/>
      <div className="dashboard-charts grid gap-4">
        <section className="panel">
          <header>
            <h3>逐日净 GMV 趋势</h3>
            <p>最近 30 天 · {interval(data.trend_period)}</p>
          </header>
          <Chart option={trend} label="最近 30 天净 GMV 图表" onSelect={askDate}/>
        </section>
        <section className="panel">
          <header>
            <h3>各渠道净 GMV</h3>
            <p>最近 30 天 · {channelPeriod}</p>
          </header>
          {data.channels.length ? <Chart option={channel} label="渠道净 GMV 图表" onSelect={askChannel}/>
            : <p className="view-empty">当前范围内无渠道数据</p>}
        </section>
      </div>
    </div>
  )
}
