import { afterEach, expect, it, vi } from 'vitest'
import { QueryClient } from '@tanstack/react-query'
import { authApi, csrfToken } from '../shared/api/client'
import { setSession } from '../session'
import { account, apiError, ids, mockApi } from './fixtures'

afterEach(() => vi.unstubAllGlobals())

it('shares one token until the session changes, including login, logout and password change', async () => {
  const { calls } = mockApi()
  const csrfCalls = () => calls.filter(call => call.path.endsWith('/csrf'))
  expect(await Promise.all([csrfToken(), csrfToken()])).toEqual(['fixture-1', 'fixture-1'])
  expect(csrfCalls()).toHaveLength(1)
  await authApi.login({ login: 'synthetic', password: 'synthetic' })
  expect(await csrfToken()).toBe('fixture-2')
  await authApi.logout()
  expect(await csrfToken()).toBe('fixture-3')
  await authApi.login({ login: 'synthetic', password: 'synthetic' })
  await authApi.changePassword({ old_password: 'synthetic', new_password: 'another', password_confirmation: 'another' })
  expect(await csrfToken()).toBe('fixture-5')
  expect(calls.filter(call => call.method === 'POST').map(call => call.token))
    .toEqual(['fixture-1', 'fixture-2', 'fixture-3', 'fixture-4'])
})

it('refreshes after a CSRF rejection without repeating the failed write', async () => {
  const { calls, fail, recover } = mockApi()
  const path = '/api/v1/auth/register'
  const body = { login: 'synthetic', password: 'synthetic', password_confirmation: 'synthetic' }
  fail('POST', path, () => apiError(403, 'CSRF_INVALID'))
  await expect(authApi.register(body)).rejects.toMatchObject({ status: 403 })
  expect(calls.filter(call => call.path === path)).toHaveLength(1)
  recover('POST', path)
  await authApi.register(body)
  expect(calls.filter(call => call.path === path).map(call => call.token)).toEqual(['fixture-1', 'fixture-2'])
})

it('discards an in-flight token when the observed account changes', async () => {
  const client = new QueryClient()
  setSession(client, account)
  let complete: (response: Response) => void = () => { throw new Error('request did not start') }
  const fetcher = vi.fn().mockImplementationOnce(() => new Promise(resolve => { complete = resolve }))
    .mockResolvedValueOnce(Response.json({ csrf_token: 'next-session' }))
  vi.stubGlobal('fetch', fetcher)
  const stale = csrfToken()
  setSession(client, { ...account, id: ids[1] })
  const fresh = csrfToken()
  complete(Response.json({ csrf_token: 'previous-session' }))
  await expect(stale).rejects.toMatchObject({ name: 'AbortError' })
  expect(await fresh).toBe('next-session')
  expect(await csrfToken()).toBe('next-session')
  expect(fetcher).toHaveBeenCalledTimes(2)
})
