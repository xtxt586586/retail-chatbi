import type {Result} from '../results/ResultView'
import type {ChartOption} from '../results/Chart'

export type User = {user: string; region_ids: number[]; can_ingest: boolean; permissions?: string[]}
export type Intent = {
  metric: string
  group: string
  period: {start: string; end: string}
  regions: string[]
}
export type Outcome = 'success' | 'blocked' | 'clarification' | 'failed'
export type Detail = {
  outcome: Outcome
  intent: Intent | null
  retrieval: {
    tables: string[]
    fields: string[]
    metrics: string[]
    enums: {field: string; value: string}[]
    few_shot_count: number
    few_shot_ids?: string[]
  } | null
  knowledge_version?: string | null
  sql_source: 'template' | 'model' | 'cache' | null
  cached_source?: 'template' | 'model' | null
  repairs?: {count: number; reason: string | null}
  sql: string | null
  scan_budget: number | null
  audit: {status: 'passed' | 'blocked' | 'not_run'; estimated_scan: number | null}
  timings_ms: Partial<Record<string, number>>
}
export type Summary = {id: string; at: string; intent: Intent | null; outcome: Outcome; question?: string}
export type SavedTurn = Summary & {detail?: Detail; result?: Result; chart?: ChartOption | null;
  insight?: string[]; message?: string}
export type Thread = {thread_id: string; updated_at: string; first_turn: Summary | null}
export type SuggestedQuestion = {label: string; question: string}
export type Turn = {
  id: string
  text: string
  stage?: string
  visited?: string[]
  result?: Result
  chart?: ChartOption
  insight?: string[]
  message?: string
  suggestion?: SuggestedQuestion
  detail?: Detail
  summary?: Summary
}

export const groups: Record<string, string> = {
  total: '汇总', day: '逐日', region: '按大区', channel: '按渠道',
  store: '按店铺', campaign: '按活动', category: '按类目',
}
export const metrics: Record<string, string> = {
  net_gmv: '净 GMV', return_rate: '30 天退货订单率', roas: '投放 ROAS',
  net_gmv_mom: '净 GMV 环比', orders: '支付订单数', sales: '实付成交额',
  spend: '投放花费', quantity: '支付件数', custom: '自定义分析',
}
export const outcomes: Record<Outcome, string> = {
  success: '已完成', blocked: '已拦截', clarification: '需补充条件', failed: '未完成',
}
export const stages: Record<string, string> = {
  connecting: '连接服务', rewrite: '改写问题', cache: '查找 SQL 缓存', retrieve: '召回业务元数据', generate: '生成 SQL',
  query: '审计并执行 SQL', repair: '修正 SQL', present: '生成图表与洞察',
}

export function intentTitle(intent: Intent | null) {
  if (!intent) return '经营分析'
  return [metrics[intent.metric], groups[intent.group], intent.period.start].filter(Boolean).join(' · ')
}
