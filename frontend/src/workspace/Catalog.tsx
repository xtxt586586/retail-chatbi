import {useState, type FormEvent} from 'react'
import {ArrowRight, Database, GitBranch, Layers3, LockKeyhole, Search, Workflow} from 'lucide-react'
import {request} from '../api/stream'
import {KnowledgePanel} from './KnowledgePanel'

export type CatalogData = {
  version: string
  tables: {key: string; label: string; kind: 'fact' | 'dimension'; grain: string;
    columns: {name: string; type: string | null; sensitive: boolean; description: string}[]}[]
  joins: {from: string; to: string; keys: string[]}[]
  metrics: {key: string; label: string; definition: string; supplement?: string; tables: string[]}[]
  indexes: {
    milvus: {version: string; collection: string}
    elasticsearch: {document_count: number | null; field_count: number; analyzer: string}
  }
}

type Preview = {
  milvus: {fields: string[]; metrics: string[]; few_shot_count: number; few_shot_ids: string[]; version: string}
  elasticsearch: {field: string; value: string}[]
  rrf: string[]
}

function Inspector() {
  const [question, setQuestion] = useState('')
  const [loading, setLoading] = useState(false)
  const [preview, setPreview] = useState<Preview>()
  const [error, setError] = useState('')

  async function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!question.trim() || loading) return
    setLoading(true)
    setError('')
    setPreview(undefined)
    try {
      setPreview(await request<Preview>('/retrieval/preview', {question}))
    } catch (failure) {
      setError((failure as Error).message)
    } finally {
      setLoading(false)
    }
  }

  return (
    <section className="panel inspector">
      <header>
        <h3><Workflow size={18}/>混合检索实时调试器</h3>
        <p>召回当前账号可见的业务元数据</p>
      </header>
      <form onSubmit={search} className="inspector-form">
        <input aria-label="检索问题" placeholder="例如：天猫家居类目净 GMV" maxLength={200}
          value={question} onChange={event => setQuestion(event.target.value)}/>
        <button className="action solid" disabled={loading || !question.trim()}><Search size={17}/>查看召回</button>
      </form>
      {loading && <p className="loading-line" role="status">正在召回与融合…</p>}
      {error && <p className="message" role="alert">{error}</p>}
      {preview && (
        <div className="rank-grid grid gap-3">
          <Rank title="Milvus 语义召回" items={preview.milvus.fields}>
            <p>Few-shot {preview.milvus.few_shot_count} 条</p>
            <p>版本 <code>{preview.milvus.version}</code></p>
            {preview.milvus.few_shot_ids.length > 0 && (
              <ul className="tags rank-tags" aria-label="命中样例">
                {preview.milvus.few_shot_ids.map(id => <li key={id}><code>{id}</code></li>)}
              </ul>
            )}
            {!!preview.milvus.metrics.length && <p>{preview.milvus.metrics.join(' · ')}</p>}
          </Rank>
          <Rank title="ES IK 枚举命中" items={preview.elasticsearch.map(row => row.field + ' · ' + row.value)}/>
          <Rank title="RRF 融合排序" items={preview.rrf}/>
        </div>
      )}
    </section>
  )
}

function Rank({title, items, children}: {title: string; items: string[]; children?: React.ReactNode}) {
  return (
    <section className="rank" aria-label={title}>
      <h4>{title}</h4>
      {children}
      {items.length ? <ol>{items.map(item => <li key={item}><code>{item}</code></li>)}</ol>
        : <p>无匹配元数据</p>}
    </section>
  )
}

export function Catalog({data, canPublish, onRelease}: {
  data: CatalogData
  canPublish: boolean
  onRelease: () => void
}) {
  return (
    <div className="view-body">
      <header className="view-heading">
        <div><h2>数仓资产与混合检索</h2><p>目录版本 {data.version}</p></div>
      </header>
      <div className="index-grid">
        <div><Layers3 size={19}/><span>Milvus 索引版本</span><code>{data.indexes.milvus.version}</code></div>
        <div><Search size={19}/><span>Elasticsearch · IK</span>
          <strong>{data.indexes.elasticsearch.document_count?.toLocaleString('zh-CN') ?? '—'} 条可见文档 · {data.indexes.elasticsearch.field_count} 个字段</strong>
        </div>
      </div>
      <Inspector key={data.indexes.milvus.version}/>
      {canPublish && <KnowledgePanel onRelease={onRelease}/>}
      <section className="asset-section">
        <h3><Database size={18}/>数仓表 <span>{data.tables.length}</span></h3>
        <div className="asset-grid grid gap-3">
          {data.tables.map(table => (
            <section className="panel asset-card" key={table.key}>
              <header><h4>{table.label}</h4><span className={'table-kind ' + table.kind}>
                {table.kind === 'fact' ? '事实表' : '维表'}
              </span></header>
              <code>{table.key}</code>
              <p>粒度 · {table.grain}</p>
              <div className="field-chips">
                {table.columns.filter(column => column.sensitive).map(column => (
                  <span className="locked" key={column.name}><LockKeyhole size={12}/>{column.name}</span>
                ))}
              </div>
              <details>
                <summary>字段结构 · {table.columns.length}</summary>
                <dl>{table.columns.map(column => (
                  <div key={column.name}>
                    <dt><code>{column.name}</code></dt><dd>{column.type ?? '敏感列'}</dd>
                    <dd className="field-description">{column.description}</dd>
                  </div>
                ))}</dl>
              </details>
            </section>
          ))}
        </div>
      </section>
      <div className="catalog-reference grid gap-4">
        <section className="panel">
          <header><h3><GitBranch size={18}/>JOIN 关系</h3></header>
          <ul className="join-list">{data.joins.map(join => (
            <li key={JSON.stringify([join.from, join.to, join.keys])}>
              <div><code>{join.from}</code><ArrowRight size={13}/><code>{join.to}</code></div>
              <p>{join.keys.join(' + ')}</p>
            </li>
          ))}</ul>
        </section>
        <section className="panel">
          <header><h3>指标定义</h3></header>
          <dl className="definition-list">{data.metrics.map(metric => (
            <div key={metric.key}><dt>{metric.label}</dt><dd>{metric.definition}</dd>
              {metric.supplement && <dd>{metric.supplement}</dd>}
            </div>
          ))}</dl>
        </section>
      </div>
    </div>
  )
}
