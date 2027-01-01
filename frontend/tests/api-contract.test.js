import assert from 'node:assert/strict'
import test from 'node:test'

import { api } from '../src/api.js'

const originalFetch = globalThis.fetch

function response(data, status = 200) {
  const contentType = 'application/json; charset=utf-8'
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: (name) => (name.toLowerCase() === 'content-type' ? contentType : null) },
    async json() { return data },
    async text() { return JSON.stringify(data) }
  }
}

function installFetch(calls) {
  globalThis.fetch = async (url, init) => {
    const text = String(url)
    calls.push({ url: text, init })
    if (text.includes('/api/auth/bootstrap')) return response({ csrfToken: 'test-csrf' })
    return response({ ok: true })
  }
}

test.after(() => {
  globalThis.fetch = originalFetch
})

test('formats forwards sizes=0 to disable range probing', async () => {
  const calls = []
  installFetch(calls)
  await api.formats('BV1test', { cid: 1, sizes: 0 })
  const request = calls.find((item) => item.url.includes('/api/video/BV1test/formats'))
  assert.match(request.url, /[?&]sizes=0(?:&|$)/)
})

test('translateModels forwards refresh as a query parameter', async () => {
  const calls = []
  installFetch(calls)
  await api.translateModels({ refresh: true })
  const request = calls.find((item) => item.url.includes('/api/asr/translate/models'))
  assert.match(request.url, /[?&]refresh=1(?:&|$)/)
})

test('commentReplies forwards page size and page count', async () => {
  const calls = []
  installFetch(calls)
  await api.commentReplies(123, { root: 7, pn: 2, ps: 10, pages: 3 })
  const request = calls.find((item) => item.url.includes('/api/comments/123/replies'))
  assert.match(request.url, /[?&]root=7(?:&|$)/)
  assert.match(request.url, /[?&]pn=2(?:&|$)/)
  assert.match(request.url, /[?&]ps=10(?:&|$)/)
  assert.match(request.url, /[?&]pages=3(?:&|$)/)
})

test('asrJobs forwards the requested limit', async () => {
  const calls = []
  installFetch(calls)
  await api.asrJobs({ limit: 200 })
  const request = calls.find((item) => item.url.includes('/api/asr/jobs'))
  assert.match(request.url, /[?&]limit=200(?:&|$)/)
})
