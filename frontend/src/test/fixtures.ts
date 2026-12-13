import { vi } from 'vitest'
import type { components } from '../shared/api/schema'

export const ids = Array.from({ length: 5 }, (_, index) => `12345678-1234-4123-8123-00000000000${index}`)
export const profiles: components['schemas']['Profile'][] = ids.map((id, index) => ({
  id, display_name: `Житель ${index + 1}`, login: `fixture_${index}`, phone: '+70000000001',
  bank_name: 'Банк теста', avatar_key: 'cat_01', building: '0512', apartment: '2А',
}))
export const current = profiles[0]
export const account: components['schemas']['Me'] = {
  id: current.id, login: current.login, status: 'ACTIVE', profile_completed: true,
  profile: current, session_expires_at: '2030-01-01T00:00:00+03:00',
}
export const apiError = (status: number, code: string, details = {}) =>
  Response.json({ error: { code, message: 'fixture', request_id: 'fixture', details } }, { status })

export function mockApi(initial: typeof account | null = account) {
  let session = initial
  let loginSession = account
  let csrf = 0
  const calls: { method: string; path: string; data: unknown; token: string | null }[] = []
  const failures = new Map<string, () => Response>()

  const fetcher = vi.fn(async (input: string, init?: RequestInit) => {
    const url = new URL(input, 'http://localhost')
    const method = init?.method ?? 'GET'
    const path = url.pathname
    const data = init?.body ? JSON.parse(String(init.body)) : undefined
    const token = new Headers(init?.headers).get('X-CSRF-Token')
    calls.push({ method, path: url.pathname + url.search, data, token })
    const failure = failures.get(method + ' ' + path)
    if (failure) return failure()
    if (path === '/api/v1/auth/csrf') return Response.json({ csrf_token: `fixture-${++csrf}` })
    if (method !== 'GET' && token !== `fixture-${csrf}`) return apiError(403, 'CSRF_INVALID')
    if (path === '/api/v1/auth/me') return session ? Response.json(session) : apiError(401, 'AUTH_REQUIRED')
    if (path === '/api/v1/auth/register') return Response.json({ ...account, status: 'PENDING' }, { status: 201 })
    if (path === '/api/v1/auth/login') { session = loginSession; return Response.json(session) }
    if (path === '/api/v1/auth/logout' || path === '/api/v1/auth/change-password') {
      session = null
      return new Response(null, { status: 204 })
    }
    if (!session) return apiError(401, 'AUTH_REQUIRED')
    if (path === '/api/v1/avatars') return Response.json(['cat_01', 'cat_02'].map(key => ({ key, url: '/assets/avatars/' + key + '.svg' })))
    if (path === '/api/v1/profiles/me') {
      const profile = { ...current, building: null, apartment: null, avatar_key: session.profile?.avatar_key ?? 'cat_01', ...data }
      session = { ...session, profile_completed: true, profile }
      return Response.json(profile)
    }
    if (path === '/api/v1/users') return Response.json(profiles.map(({ id, display_name, avatar_key }) => ({ id, display_name, avatar_key })))
    if (path.startsWith('/api/v1/users/')) {
      const profile = profiles.find(user => path.endsWith(user.id))
      return profile ? Response.json(profile) : apiError(404, 'RESOURCE_NOT_FOUND')
    }
    if (path === '/api/v1/quotes/daily') return Response.json({ quote: null })
    if (path === '/api/v1/quotes') {
      const author = url.searchParams.get('author_id')
      const user = profiles.find(profile => profile.id === author)
      return Response.json({ items: user ? [{
        id: user.id, text: `Тестовая цитата ${author}`, author: user, creator: current,
        created_at: '2026-12-01T21:30:00Z', updated_at: null, can_edit: false, can_delete: false, is_daily: false,
      }] : [], next_cursor: null })
    }
    if (path === '/api/v1/finance/pairs') return Response.json({
      items: [{ id: 'fedcba98-1234-4123-8123-000000000000', counterparty: profiles[1], version: '1', balance: '0' }],
      next_cursor: null,
    })
    throw new Error('Unexpected request ' + path)
  })
  vi.stubGlobal('fetch', fetcher)
  return { calls, fail: (method: string, path: string, response: () => Response) => failures.set(method + ' ' + path, response),
    recover: (method: string, path: string) => failures.delete(method + ' ' + path),
    setSession: (value: typeof session) => { session = value },
    setLoginSession: (value: typeof loginSession) => { loginSession = value },
  }
}
