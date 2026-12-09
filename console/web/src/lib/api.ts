import type { ConsoleEvent } from './types.ts'

// FastAPI serializes status/memory snowflakes as JSON numbers. Preserve them before parsing.
export function parseJson(text: string): unknown {
  return JSON.parse(text.replace(/"(?:\\.|[^"\\])*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g, token => {
    if (/^-?\d{16,}$/.test(token) && !Number.isSafeInteger(Number(token))) return `"${token}"`
    return token
  }))
}

export class ApiError extends Error {
  status: number
  constructor(message: string, status: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

function redirectToLogin() {
  if (typeof window !== 'undefined' && window.location.pathname !== '/login') window.location.assign('/login')
}

async function checkResponse(response: Response): Promise<void> {
  if (response.ok) return
  if (response.status === 401) redirectToLogin()
  const payload = await response.text().then(text => parseJson(text)).catch(() => null) as { detail?: unknown } | null
  const detail = payload?.detail
  throw new ApiError(typeof detail === 'string' ? detail : detail ? JSON.stringify(detail) : response.statusText || `Request failed (${response.status})`, response.status)
}

export async function api<T = unknown>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers)
  if (options.body != null && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json')
  headers.set('Accept', 'application/json')
  const response = await fetch(path, { ...options, credentials: 'same-origin', cache: 'no-store', headers })
  await checkResponse(response)
  if (response.status === 204) return undefined as T
  return parseJson(await response.text()) as T
}

export type StreamState = 'connecting' | 'live' | 'reconnecting'

// Use fetch for SSE so expired sessions can be handled just like JSON requests.
export function subscribeEvents(onEvent: (event: ConsoleEvent) => void, onState?: (state: StreamState) => void): () => void {
  const controller = new AbortController()
  let retry: ReturnType<typeof setTimeout> | undefined
  async function connect() {
    onState?.('connecting')
    try {
      const response = await fetch('/api/events', { credentials: 'same-origin', cache: 'no-store', headers: { Accept: 'text/event-stream' }, signal: controller.signal })
      await checkResponse(response)
      if (!response.body) throw new Error('Event stream unavailable')
      onState?.('live')
      const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
      let buffer = ''
      try {
        while (!controller.signal.aborted) {
          const { value, done } = await reader.read()
          if (done) break
          buffer += value
          let boundary: number
          while ((boundary = buffer.search(/\r?\n\r?\n/)) !== -1) {
            const frame = buffer.slice(0, boundary)
            buffer = buffer.slice(boundary + (buffer[boundary] === '\r' ? 4 : 2))
            const data = frame.split(/\r?\n/).filter(line => line.startsWith('data:')).map(line => line.slice(5).trimStart()).join('\n')
            if (data) {
              try {
                const event = parseJson(data) as ConsoleEvent
                if (typeof event.id === 'string' && typeof event.ts === 'number' && typeof event.kind === 'string') onEvent(event)
              } catch { /* Ignore malformed frames; retain the live connection. */ }
            }
          }
        }
      } finally { await reader.cancel().catch(() => {}); reader.releaseLock() }
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) return
    }
    if (!controller.signal.aborted) {
      onState?.('reconnecting')
      retry = setTimeout(() => { void connect() }, 3000)
    }
  }
  void connect()
  return () => { controller.abort(); clearTimeout(retry) }
}
