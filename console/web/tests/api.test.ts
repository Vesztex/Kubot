import { afterEach, test, mock } from 'node:test'
import assert from 'node:assert/strict'
import { api, ApiError, parseJson, subscribeEvents } from '../src/lib/api.ts'
import type { ConsoleEvent } from '../src/lib/types.ts'

afterEach(() => { mock.restoreAll(); Reflect.deleteProperty(globalThis, 'window') })

function location(pathname: string, assign = (_url: string) => {}) {
  Object.defineProperty(globalThis, 'window', { configurable: true, value: { location: { pathname, assign } } })
}

test('JSON requests include session credentials, accept header, and exact PATCH body', async () => {
  let request: RequestInit | undefined
  mock.method(globalThis, 'fetch', async (url: string, options: RequestInit) => {
    assert.equal(url, '/api/controls'); request = options
    return new Response('{"muted":true}')
  })
  assert.deepEqual(await api('/api/controls', { method: 'PATCH', body: '{"muted":true}', headers: { 'X-Request': 'console' } }), { muted: true })
  assert.equal(request?.credentials, 'same-origin')
  assert.equal(request?.cache, 'no-store')
  assert.equal(request?.body, '{"muted":true}')
  const headers = request?.headers as Headers
  assert.equal(headers.get('Content-Type'), 'application/json')
  assert.equal(headers.get('X-Request'), 'console')
  assert.equal(headers.get('Accept'), 'application/json')
})

test('GET requests do not invent a body or conditional caching protocol', async () => {
  mock.method(globalThis, 'fetch', async (_url: string, options: RequestInit) => {
    assert.equal(options.body, undefined)
    assert.equal((options.headers as Headers).has('Content-Type'), false)
    assert.equal((options.headers as Headers).has('If-None-Match'), false)
    return new Response('{"channels":[]}')
  })
  assert.deepEqual(await api('/api/status'), { channels: [] })
})

test('401 redirects to login and retains backend detail', async () => {
  let redirect = ''
  location('/memory', value => { redirect = value })
  mock.method(globalThis, 'fetch', async () => new Response('{"detail":"authentication required"}', { status: 401 }))
  await assert.rejects(api('/api/memory'), error => error instanceof ApiError && error.status === 401 && error.message === 'authentication required')
  assert.equal(redirect, '/login')
})

test('failed login stays on login and displays invalid password', async () => {
  location('/login', () => assert.fail('Login should not redirect to itself'))
  mock.method(globalThis, 'fetch', async () => new Response('{"detail":"invalid password"}', { status: 401 }))
  await assert.rejects(api('/api/login', { method: 'POST', body: '{"password":"wrong"}' }), /invalid password/)
})

test('extracts backend validation detail and handles non-JSON failures', async () => {
  mock.method(globalThis, 'fetch', async () => new Response('{"detail":"guild_id required"}', { status: 400 }))
  await assert.rejects(api('/api/episodes/run'), /guild_id required/)
  mock.method(globalThis, 'fetch', async () => new Response('unavailable', { status: 503, statusText: 'Service Unavailable' }))
  await assert.rejects(api('/api/status'), /Service Unavailable/)
})

test('supports structured error details, no-content responses, and transport failures', async () => {
  mock.method(globalThis, 'fetch', async () => new Response('{"detail":[{"msg":"invalid"}]}', { status: 422 }))
  await assert.rejects(api('/api/controls'), /invalid/)
  mock.method(globalThis, 'fetch', async () => new Response(null, { status: 204 }))
  assert.equal(await api('/api/memory/meme/1', { method: 'DELETE' }), undefined)
  mock.method(globalThis, 'fetch', async () => { throw new TypeError('Network offline') })
  await assert.rejects(api('/api/status'), /Network offline/)
})

test('preserves exact Discord snowflakes without modifying text, decimals, or safe numbers', () => {
  const raw = '{"guild_id":1234567890123456789,"ids":[9007199254740991,9007199254740992],"text":"1234567890123456789 and \\\"quoted\\\"","n":-1234567890123456789,"latency":0.1234567890123456789,"exponent":1e3}'
  const parsed = parseJson(raw) as Record<string, unknown>
  assert.equal(parsed.guild_id, '1234567890123456789')
  assert.deepEqual(parsed.ids, [9007199254740991, '9007199254740992'])
  assert.equal(parsed.n, '-1234567890123456789')
  assert.equal(parsed.text, '1234567890123456789 and "quoted"')
  assert.equal(typeof parsed.latency, 'number')
  assert.equal(parsed.exponent, 1000)
})

test('SSE parses replay and live frames across byte boundaries and ignores malformed frames', async () => {
  const received: ConsoleEvent[] = []
  const states: string[] = []
  let unsubscribe = () => {}
  const finished = new Promise<void>(resolve => {
    const bytes = new TextEncoder().encode(': keepalive\r\n\r\ndata: invalid\r\n\r\ndata: {"id":"a","ts":1,"kind":"evaluator_decision","action":"silent","reason":"café"}\r\n\r\ndata: {"id":"b","ts":2,"kind":"control"}\n\n')
    let offset = 0
    mock.method(globalThis, 'fetch', async (url: string, options: RequestInit) => {
      assert.equal(url, '/api/events')
      assert.equal(options.credentials, 'same-origin')
      assert.equal((options.headers as Record<string, string>).Accept, 'text/event-stream')
      return new Response(new ReadableStream({ pull(controller) { if (offset < bytes.length) controller.enqueue(bytes.slice(offset, ++offset)); else controller.close() } }))
    })
    unsubscribe = subscribeEvents(event => { received.push(event); if (received.length === 2) { unsubscribe(); resolve() } }, state => states.push(state))
  })
  try {
    await finished
    assert.deepEqual(received.map(event => event.id), ['a', 'b'])
    assert.equal(received[0].reason, 'café')
    assert.deepEqual(states, ['connecting', 'live'])
  } finally { unsubscribe() }
})

test('SSE authentication failures redirect without reconnecting', async () => {
  let unsubscribe = () => {}
  const redirected = new Promise<void>(resolve => {
    location('/', value => { assert.equal(value, '/login'); resolve() })
    mock.method(globalThis, 'fetch', async () => new Response('{"detail":"authentication required"}', { status: 401 }))
    unsubscribe = subscribeEvents(() => assert.fail('No event expected'))
  })
  try { await redirected } finally { unsubscribe() }
})
