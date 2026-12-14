import {useId, useState} from 'react'
import {Check, ChevronDown, Circle, Code2, Copy, LoaderCircle, ShieldCheck, ShieldX} from 'lucide-react'
import {groups, metrics, type Detail} from '../workspace/types'

const steps = [
  {label: '问题改写', key: 'rewrite', stages: ['rewrite']},
  {label: 'Milvus + ES 召回', key: 'retrieve', stages: ['retrieve']},
  {label: 'SQL 生成 / 缓存', key: 'generate', stages: ['cache', 'generate', 'repair']},
  {label: 'sqlglot 安全审计', key: 'audit_execute', stages: ['query']},
  {label: '图表与洞察', key: 'chart_insight', stages: ['present']},
]
const sources = {template: '标准模板', model: '模型生成', cache: '模板缓存命中'}
const keywords = /\b(SELECT|FROM|WHERE|AS|JOIN|LEFT|RIGHT|INNER|ON|ORDER|GROUP|BY|ASC|DESC|LIMIT|IN|AND|OR|WITH|CASE|WHEN|THEN|ELSE|END|SUM|COUNT|COALESCE|DISTINCT|BETWEEN|HAVING|IS|NOT|NULL)\b/gi

export function Timeline({detail, stage, visited = []}: {detail?: Detail; stage?: string; visited?: string[]}) {
  return (
    <ol className="timeline" aria-label="执行步骤">
      {steps.map(({label, key, stages}) => {
        const timings = detail?.timings_ms ?? {}
        const elapsed = key === 'generate' && timings.cache !== undefined
          && (detail?.sql_source || timings.generate !== undefined)
          ? (timings.generate ?? 0) + timings.cache
          : timings[key]
        const denied = detail?.audit.status === 'blocked' && key === 'audit_execute'
        const active = stage !== undefined && stages.includes(stage)
        const complete = elapsed !== undefined || stages.some(value => value !== 'cache' && visited.includes(value))
        const state = denied ? 'denied' : active ? 'active' : complete ? 'complete' : ''
        const Icon = denied ? ShieldX : active ? LoaderCircle : complete ? Check : Circle
        const status = denied ? '已拦截' : active ? '进行中' : elapsed !== undefined ? elapsed.toFixed(1) + ' ms'
          : complete ? '已完成' : detail ? '未运行' : '待执行'
        return (
          <li key={key} className={state} aria-current={active ? 'step' : undefined}>
            <span className="step-icon"><Icon size={13}/></span>
            <span>{label}</span>
            <small>{status}</small>
          </li>
        )
      })}
    </ol>
  )
}

export function AuditTrail({detail, defaultExpanded}: {detail: Detail; defaultExpanded: boolean}) {
  const [copyStatus, setCopyStatus] = useState('')
  const [override, setOverride] = useState<boolean>()
  const expanded = override ?? defaultExpanded
  const bodyId = useId()
  const {intent, retrieval, audit, sql, sql_source: source, scan_budget: budget} = detail
  const blocked = audit.status === 'blocked'

  async function copySql() {
    if (!sql) return
    try {
      await navigator.clipboard.writeText(sql)
      setCopyStatus('已复制')
    } catch {
      setCopyStatus('复制失败，请手动选取')
    }
  }

  return (
    <section className="audit">
      <button className="audit-toggle" aria-expanded={expanded} aria-controls={bodyId}
        onClick={() => setOverride(!expanded)}>
        <span className="audit-heading"><Code2 size={18}/>AI 执行轨迹与 SQL 审计</span>
        {audit.status !== 'not_run' && (
          <span className={'audit-badge ' + audit.status}>
            {blocked ? <ShieldX size={14}/> : <ShieldCheck size={14}/>}
            {blocked ? '已拦截' : '审计通过'}
          </span>
        )}
        <ChevronDown className="audit-chevron" size={17}/>
      </button>
      <Timeline detail={detail}/>
      <div className="audit-body" id={bodyId} hidden={!expanded}>
        {intent && (
          <section>
            <h4>标准化意图</h4>
            <dl className="audit-facts">
              <div><dt>指标</dt><dd>{metrics[intent.metric]}</dd></div>
              <div><dt>分组</dt><dd>{groups[intent.group]}</dd></div>
              <div><dt>计算周期</dt><dd>{intent.period.start} 至 {intent.period.end}（不含）</dd></div>
              <div><dt>有效大区</dt><dd>{intent.regions.join('、')}</dd></div>
            </dl>
          </section>
        )}
        {retrieval && (
          <section className="retrieval">
            <h4>召回上下文 <span>Few-shot · {retrieval.few_shot_count} 条</span></h4>
            {detail.knowledge_version && <Tags label="知识版本" items={[detail.knowledge_version]}/>}
            <Tags label="业务表" items={retrieval.tables}/>
            <Tags label="字段" items={retrieval.fields}/>
            <Tags label="指标" items={retrieval.metrics}/>
            <Tags label="ES 枚举" items={retrieval.enums.map(item => item.field + ' · ' + item.value)}/>
            {retrieval.few_shot_ids?.length ? <Tags label="命中样例" items={retrieval.few_shot_ids}/> : null}
          </section>
        )}
        <dl className="audit-facts">
          <div><dt>SQL 来源</dt><dd>{detail.cached_source === 'model' ? '模型 SQL 缓存命中'
            : source ? sources[source] : '未生成'}</dd></div>
          <div><dt>SQL 自修复</dt><dd>{detail.repairs?.count ?? 0} 次</dd></div>
          {detail.repairs?.reason && <div><dt>修复原因</dt><dd>{detail.repairs.reason}</dd></div>}
          <div>
            <dt>EXPLAIN 预估扫描</dt>
            <dd>{audit.estimated_scan === null ? '无预估' : audit.estimated_scan.toLocaleString('zh-CN') + ' 行'}</dd>
          </div>
        </dl>
        {audit.estimated_scan !== null && !!budget && (
          <div className={'scan-budget' + (blocked ? ' over-budget' : '')}>
            <progress aria-label="扫描预算使用量" value={Math.min(audit.estimated_scan, budget)} max={budget}/>
            <span>预算 {budget.toLocaleString('zh-CN')} 行</span>
          </div>
        )}
        {sql && (
          <div className="sql-block">
            <div className="sql-bar">
              <span>MySQL · 脱敏预览</span>
              <span className="sql-shield"><ShieldCheck size={13}/>权限下推</span>
              <button onClick={() => void copySql()}><Copy size={14}/>复制 SQL</button>
              {copyStatus && <span role="status">{copyStatus}</span>}
            </div>
            <pre aria-label="脱敏 SQL"><code>{sql.split(keywords).map((part, index) => (
              index % 2 ? <span className="sql-keyword" key={index}>{part}</span> : part
            ))}</code></pre>
          </div>
        )}
      </div>
    </section>
  )
}

function Tags({label, items}: {label: string; items: string[]}) {
  return (
    <div className="tag-row">
      <span>{label}</span>
      <div className="tags">{items.length ? items.map(item => <code key={item}>{item}</code>) : '无命中'}</div>
    </div>
  )
}
