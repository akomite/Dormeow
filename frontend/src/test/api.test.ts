import { afterEach, expect, it, vi } from 'vitest'
import { ApiError, apiGet } from '../shared/api/client'
import { queryKeys } from '../shared/api/query-keys'

afterEach(() => vi.unstubAllGlobals())

it('encodes path and query parameters and retains decimal strings', async () => {
  const signal = new AbortController().signal
  const pairId = 'a/b'
  const url = '/api/v1/finance/pairs/a%2Fb/operations?cursor=opaque%2Btoken&limit=30'
  const pair = { version: '9007199254740993', balance: '-9007199254740993' }
  const fetcher = vi.fn().mockResolvedValue(Response.json({ pair }))
  vi.stubGlobal('fetch', fetcher)

  const result = await apiGet('/api/v1/finance/pairs/{pair_id}/operations', {
    path: { pair_id: pairId }, query: { cursor: 'opaque+token', limit: 30 }, signal,
  })
  expect(fetcher).toHaveBeenCalledWith(url, {
    credentials: 'include', headers: { Accept: 'application/json' }, signal,
  })
  expect(result.pair.version).toBe(pair.version)
  expect(result.pair.balance).toBe(pair.balance)
  expect(queryKeys.operations(pairId, result.pair.version)).toEqual(
    ['finance', 'operations', pairId, '9007199254740993', null],
  )
})

it('preserves the structured error envelope and handles non-JSON failures', async () => {
  const error = { code: 'UNAUTHORIZED', message: 'Unauthorized', request_id: 'request-id', details: {} }
  const fetcher = vi.fn()
    .mockResolvedValueOnce(Response.json({ error }, { status: 401 }))
    .mockResolvedValueOnce(new Response('<p>Unavailable</p>', { status: 503 }))
  vi.stubGlobal('fetch', fetcher)

  await expect(apiGet('/api/v1/auth/me')).rejects.toMatchObject({ status: 401, body: error })
  await expect(apiGet('/api/v1/auth/me')).rejects.toEqual(new ApiError(503))
})
