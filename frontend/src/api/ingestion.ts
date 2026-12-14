import {request} from './stream'

const root = '/admin/ingest'

export type DataState = {
  observed_data_before: string
  complete_data_before: string
  revision: number
  indexed_revision: number
}

export type RowCounts = {inserted: number; updated: number; unchanged: number}
export type Status = 'committed' | 'syncing' | 'ready' | 'sync_failed'

export type Batch = {
  batch_id: string
  revision: number
  actor: string
  source: 'csv' | 'simulate'
  status: Status
  counts: Record<string, RowCounts>
  summary: {rows: number; store_name?: string; brand?: string; first_day?: string; last_day?: string}
  attempts: number
  error_code: string | null
  created_at: string
}

export type BatchPage = {batches: Batch[]; before: number | null}
export type TableTemplate = {key: string; columns: string[]}
export type Issue = {file: string; line: number; column: string | null; code: string; message: string}
export type Validation = {rows: number; counts: Record<string, RowCounts>; observed_data_before: string}

export class IngestionError extends Error {
  constructor(message: string, readonly issues: Issue[] = []) {
    super(message)
  }
}

async function post<T>(path: string, body?: FormData, key?: string): Promise<T> {
  const response = await fetch('/api/v1' + root + path, {
    method: 'POST', body, headers: key ? {'Idempotency-Key': key} : undefined,
  })
  if (!response.ok) {
    const {detail} = await response.json().catch(() => ({}))
    throw new IngestionError(
      typeof detail === 'string' ? detail : detail?.message || '接入请求失败，请重试',
      detail?.errors,
    )
  }
  return response.json()
}

function upload(files: File[]) {
  const body = new FormData()
  files.forEach(file => body.append('files', file))
  return body
}

export const ingestion = {
  templates: () => request<{tables: TableTemplate[]}>(root + '/templates'),
  templateLink: (table: string) => '/api/v1' + root + '/templates/' + encodeURIComponent(table) + '.csv',
  state: () => request<DataState>(root + '/state'),
  batches: (before?: number) => request<BatchPage>(root + '/batches' + (before ? '?before=' + before : '')),
  validate: (files: File[]) => post<Validation>('/validate', upload(files)),
  submit: (files: File[], key: string) => post<Batch>('/batches', upload(files), key),
  simulate: (key: string) => post<Batch>('/simulate', undefined, key),
  retry: (id: string) => request<Batch>(root + '/batches/' + encodeURIComponent(id) + '/retry', {}),
  declare: (date: string) => request<DataState>(root + '/watermark', {
    complete_data_before: date,
    confirmed_sources: ['fact_order', 'fact_order_item', 'fact_refund', 'fact_ad_daily'],
  }),
}
