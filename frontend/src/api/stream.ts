export type Packet = {
  event: string
  data: Record<string, unknown>
}

const jsonHeaders = {'Content-Type': 'application/json'}

async function responseError(response: Response, fallback: string) {
  const data = await response.json().catch(() => ({}))
  return Error(typeof data.detail === 'string' ? data.detail : fallback)
}

export async function request<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const init = body === undefined ? undefined : {
    method: 'POST',
    headers: jsonHeaders,
    body: JSON.stringify(body),
  }
  const response = await fetch('/api/v1' + path, {...init, signal})
  if (!response.ok) throw await responseError(response, '请求失败，请重试')
  return response.json()
}

export async function removeThread(id: string): Promise<void> {
  const response = await fetch('/api/v1/threads/' + encodeURIComponent(id), {method: 'DELETE'})
  if (!response.ok) throw await responseError(response, '删除会话失败，请重试')
}

export async function stream(
  threadId: string,
  question: string,
  signal: AbortSignal,
  listen: (packet: Packet) => void,
) {
  const response = await fetch('/api/v1/query/stream', {
    method: 'POST',
    signal,
    headers: jsonHeaders,
    body: JSON.stringify({thread_id: threadId, question}),
  })
  if (!response.ok || !response.body) {
    throw await responseError(response, '无法连接问数服务')
  }
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let seq = 0
  let requestId = ''
  try {
    while (true) {
      const chunk = await reader.read()
      if (chunk.done) throw Error('连接已中断，请重试')
      buffer += decoder.decode(chunk.value, {stream: true})
      let end = buffer.indexOf('\n\n')
      while (end >= 0) {
        const block = buffer.slice(0, end)
        buffer = buffer.slice(end + 2)
        const lines = block.split('\n')
        const event = lines.find(line => line.startsWith('event: '))?.slice(7)
        const payload = lines
          .filter(line => line.startsWith('data: '))
          .map(line => line.slice(6))
          .join('\n')
        if (event && payload) {
          const data = JSON.parse(payload)
          requestId ||= data.request_id
          if (data.request_id !== requestId || data.seq !== ++seq) throw Error('流式响应顺序无效')
          listen({event, data})
          if (event === 'done') return
        }
        end = buffer.indexOf('\n\n')
      }
    }
  } finally {
    await reader.cancel().catch(() => {})
  }
}
