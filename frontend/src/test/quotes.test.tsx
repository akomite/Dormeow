import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { I18nextProvider } from 'react-i18next'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { App } from '../app'
import { createI18n } from '../i18n'
import { createAppQueryClient, setSession } from '../session'
import { queryKeys } from '../shared/api/query-keys'
import type { components } from '../shared/api/schema'
import { account, apiError, mockApi, profiles } from './fixtures'

type Quote = components['schemas']['Quote']
const root = '/api/v1/quotes'
const quoteId = 'acf3196c-52c7-482e-b024-1b29945de135'
const nextId = 'd087bd36-196f-4ceb-be19-9ef009277760'
const quote: Quote = {
  id: quoteId, author_id: account.id, creator_id: account.id, author: profiles[0], creator: profiles[0],
  text: 'Исходная цитата', created_at: '2026-12-01T21:30:00Z', updated_at: null,
  is_daily: true, can_edit: true, can_delete: true,
}

beforeEach(() => {
  localStorage.clear()
  vi.stubGlobal('matchMedia', () => ({ matches: false }))
  vi.stubGlobal('WebSocket', class { close() {} })
  vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

type Handler = (url: URL, init?: RequestInit) => Response | Promise<Response> | undefined

function mount(path: string, handler?: Handler) {
  const api = mockApi()
  const base = globalThis.fetch
  const calls: { url: URL; init?: RequestInit }[] = []
  vi.stubGlobal('fetch', async (path: string, init?: RequestInit) => {
    const url = new URL(path, 'http://localhost')
    if (url.pathname.startsWith(root)) {
      calls.push({ url, init })
      const result = handler?.(url, init)
      if (result) return result
    }
    return base(path, init)
  })
  const client = createAppQueryClient()
  const user = userEvent.setup()
  const result = render(<I18nextProvider i18n={createI18n('ru')}><QueryClientProvider client={client}>
    <MemoryRouter initialEntries={[path]}><App /></MemoryRouter>
  </QueryClientProvider></I18nextProvider>)
  return { user, calls, client, api, ...result }
}

function page(items: Quote[] = [], next_cursor: string | null = null) {
  return Response.json({ items, next_cursor })
}

it('shows an empty archive and an empty daily quote', async () => {
  const { user } = mount('/quotes', url => url.pathname === root ? page() : undefined)
  expect(await screen.findByText('Цитат пока нет')).toBeVisible()
  await user.click(within(screen.getByRole('navigation')).getByRole('link', { name: 'Главная' }))
  expect(await screen.findByText('Цитаты дня пока нет')).toBeVisible()
})

it('paginates the archive, preserves Moscow dates, and displays markup as plain text', async () => {
  const payload = '<img src=x onerror=alert(1)>'
  const { user, calls } = mount('/quotes', url => {
    if (url.searchParams.has('cursor')) return page([{ ...quote, id: nextId, text: payload, updated_at: quote.created_at }])
    return page([quote], 'opaque')
  })
  expect(await screen.findByText('Исходная цитата')).toBeVisible()
  expect(screen.getByText(/2 дек\. 2026.*00:30/)).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Загрузить ещё' }))
  const text = await screen.findByText(payload)
  expect(text.querySelector('img')).toBeNull()
  expect(await screen.findByText('Изменено')).toBeVisible()
  expect(calls.at(-1)?.url.searchParams.get('cursor')).toBe('opaque')
  expect(calls.at(-1)?.url.searchParams.get('limit')).toBe('30')
})

it.each(['', '   ', 'x'.repeat(1001)])('rejects empty, whitespace-only or oversized input (%#)', async text => {
  const { user, calls } = mount('/quotes/new')
  const field = await screen.findByRole('textbox', { name: 'Текст цитаты' })
  expect(field).toHaveValue('')
  expect(field).not.toHaveAttribute('placeholder')
  fireEvent.change(field, { target: { value: text } })
  await user.click(screen.getByRole('button', { name: 'Добавить цитату' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(/Введите от 1 до 1000/)
  expect(field).toHaveAttribute('aria-invalid', 'true')
  expect(calls.some(call => call.init?.method === 'POST')).toBe(false)
})

it.each([[1, 0], [1000, 1]])('creates %s symbols for author index %s and reloads the server daily', async (length, index) => {
  const text = 'x'.repeat(length)
  let items: Quote[] = []
  const { user, calls } = mount('/quotes/new', (url, init) => {
    if (init?.method === 'POST') {
      const data = JSON.parse(String(init.body))
      const saved = { ...quote, ...data, author: profiles[index] }
      items = [saved, ...items]
      return Response.json(saved, { status: 201 })
    }
    return url.pathname.endsWith('/daily') ? Response.json({ quote: items[0] ?? null }) : page(items)
  })
  const field = await screen.findByRole('textbox', { name: 'Текст цитаты' })
  const select = screen.getByLabelText('Автор')
  await within(select).findByRole('option', { name: profiles[0].display_name })
  expect(select).toHaveValue(account.id)
  if (index) await user.selectOptions(select, profiles[index].id)
  fireEvent.change(field, { target: { value: text } })
  expect(field).toHaveAccessibleDescription(length + ' из 1000 символов')
  const form = field.closest('form')!
  fireEvent.submit(form)
  fireEvent.submit(form)
  expect(await screen.findByText('Цитата добавлена')).toBeVisible()
  expect((await screen.findByText(text)).closest('li')).toHaveClass('quote-receipt')
  expect(document.getElementById('quote-' + quoteId)).toBeVisible()
  const writes = calls.filter(call => call.init?.method === 'POST')
  expect(writes).toHaveLength(1)
  expect(JSON.parse(String(writes[0].init?.body))).toEqual({ author_id: profiles[index].id, text })
  const headers = new Headers(writes[0].init?.headers)
  expect(headers.get('X-CSRF-Token')).toBeTruthy()
  expect(headers.has('Idempotency-Key')).toBe(false)
  expect(writes[0].init?.credentials).toBe('include')
  await user.click(within(screen.getByRole('navigation')).getByRole('link', { name: 'Главная' }))
  expect(await screen.findByText(text)).toBeVisible()
})

it('offers a new submission for identical text after a confirmed creation', async () => {
  const saved: Quote[] = []
  const { user } = mount('/quotes/new', (_url, init) => {
    if (init?.method !== 'POST') return page(saved)
    const item = { ...quote, id: saved.length ? nextId : quoteId, text: JSON.parse(String(init.body)).text }
    saved.unshift(item)
    return Response.json(item, { status: 201 })
  })
  for (let index = 0; index < 2; index++) {
    const field = await screen.findByRole('textbox', { name: 'Текст цитаты' })
    await within(screen.getByLabelText('Автор')).findByRole('option', { name: profiles[0].display_name })
    fireEvent.change(field, { target: { value: 'Повторяющийся текст' } })
    await user.click(screen.getByRole('button', { name: 'Добавить цитату' }))
    await screen.findByText('Цитата добавлена')
    if (index === 0) await user.click(screen.getByRole('link', { name: 'Добавить цитату' }))
  }
  expect(await screen.findAllByText('Повторяющийся текст')).toHaveLength(2)
})

it('edits the daily quote text while preserving author, date and ID', async () => {
  let current = quote
  const { user, calls } = mount('/quotes/' + quoteId + '/edit', (url, init) => {
    if (init?.method === 'PATCH') {
      current = { ...current, text: JSON.parse(String(init.body)).text, updated_at: current.created_at }
      return Response.json(current)
    }
    if (url.pathname.endsWith('/daily')) return Response.json({ quote: current })
    return url.pathname === root ? page([current]) : Response.json(current)
  })
  const field = await screen.findByRole('textbox', { name: 'Текст цитаты' })
  expect(field).toHaveValue(quote.text)
  expect(screen.queryByRole('combobox')).not.toBeInTheDocument()
  fireEvent.change(field, { target: { value: 'Обновлённый текст' } })
  await user.click(screen.getByRole('button', { name: 'Сохранить' }))
  expect(await screen.findByText('Цитата сохранена')).toBeVisible()
  expect(calls.find(call => call.init?.method === 'PATCH')?.init?.body).toBe(JSON.stringify({ text: 'Обновлённый текст' }))
  await user.click(within(screen.getByRole('navigation')).getByRole('link', { name: 'Главная' }))
  expect(await screen.findByText('Обновлённый текст')).toBeVisible()
  expect(screen.getByText('Изменено')).toBeVisible()
  expect(current).toMatchObject({ id: quote.id, author_id: quote.author_id, created_at: quote.created_at })
})

it.each([[false, true], [true, true], [false, false]])('uses server permissions edit=%s delete=%s', async (canEdit, canDelete) => {
  mount('/quotes', () => page([{ ...quote, can_edit: canEdit, can_delete: canDelete }]))
  await screen.findByText(quote.text)
  expect(!!screen.queryByRole('link', { name: 'Редактировать цитату' })).toBe(canEdit)
  expect(!!screen.queryByRole('button', { name: 'Удалить цитату' })).toBe(canDelete)
})

it('cancels deletion without a write, then removes the daily and drops a late archive response', async () => {
  let deleted = false
  let late: ((response: Response) => void) | undefined
  let started = false
  const { user, calls, client } = mount('/quotes', (url, init) => {
    if (init?.method === 'DELETE') {
      deleted = true
      return new Response(null, { status: 204 })
    }
    if (url.pathname.endsWith('/daily')) return Response.json({ quote: deleted ? null : quote })
    if (started && !deleted) return new Promise(resolve => { late = resolve })
    return page(deleted ? [] : [quote])
  })
  const trigger = await screen.findByRole('button', { name: 'Удалить цитату' })
  await user.click(trigger)
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Отмена' }))
  expect(trigger).toHaveFocus()
  expect(calls.some(call => call.init?.method === 'DELETE')).toBe(false)
  await user.click(trigger)
  started = true
  act(() => { void client.invalidateQueries({ queryKey: queryKeys.quotes() }) })
  await waitFor(() => expect(late).toBeDefined())
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Удалить цитату' }))
  expect(await screen.findByText('Цитата удалена')).toBeVisible()
  expect(await screen.findByText('Цитат пока нет')).toBeVisible()
  await act(async () => late?.(page([quote])))
  expect(screen.queryByText(quote.text)).not.toBeInTheDocument()
  expect(screen.getByRole('region', { name: 'Цитаты' })).toHaveFocus()
  await user.click(within(screen.getByRole('navigation')).getByRole('link', { name: 'Главная' }))
  expect(await screen.findByText('Цитаты дня пока нет')).toBeVisible()
})

it.each([[403, 'Цитата недоступна'], [404, 'Цитата недоступна'], [429, 'Слишком много запросов'], [503, 'Сервис временно недоступен']])(
  'handles quote detail status %s', async (status, message) => {
    mount('/quotes/' + quoteId + '/edit', () => apiError(status, 'fixture'))
    expect(await screen.findByText(new RegExp(message))).toBeVisible()
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
  },
)

it('redirects on 401 and clears cached quotes, including an old response after an account switch', async () => {
  let late: ((response: Response) => void) | undefined
  let count = 0
  const { client, api } = mount('/quotes', () => {
    if (++count === 1) return new Promise(resolve => { late = resolve })
    return apiError(401, 'AUTH_REQUIRED')
  })
  await waitFor(() => expect(late).toBeDefined())
  const other = { ...account, id: profiles[1].id, profile: profiles[1] }
  api.setSession(other)
  act(() => setSession(client, other))
  await act(async () => late?.(page([quote])))
  expect(await screen.findByRole('heading', { name: 'Вход' })).toBeVisible()
  expect(screen.queryByText(quote.text)).not.toBeInTheDocument()
  expect(client.getQueryData(queryKeys.quotes())).toBeUndefined()
})

it('clears daily, archive and detail caches on logout', async () => {
  const { user, client } = mount('/settings')
  const logout = await screen.findByRole('button', { name: 'Выйти' })
  client.setQueryData(queryKeys.daily, { quote })
  client.setQueryData(queryKeys.quotes(), { pages: [{ items: [quote], next_cursor: null }], pageParams: [null] })
  client.setQueryData(queryKeys.quote(quoteId), quote)
  await user.click(logout)
  expect(await screen.findByRole('heading', { name: 'Вход' })).toBeVisible()
  expect(client.getQueryCache().findAll({ queryKey: ['quotes'] })).toHaveLength(0)
})

it('does not revoke the new session on a late 401 from an old write', async () => {
  let late: ((response: Response) => void) | undefined
  const { client, api, user } = mount('/quotes/new', (_url, init) => {
    if (init?.method === 'POST') return new Promise(resolve => { late = resolve })
  })
  const field = await screen.findByRole('textbox', { name: 'Текст цитаты' })
  await within(screen.getByLabelText('Автор')).findByRole('option', { name: profiles[0].display_name })
  fireEvent.change(field, { target: { value: quote.text } })
  await user.click(screen.getByRole('button', { name: 'Добавить цитату' }))
  await waitFor(() => expect(late).toBeDefined())
  const other = { ...account, id: profiles[1].id, profile: profiles[1] }
  api.setSession(other)
  act(() => setSession(client, other))
  await act(async () => late?.(apiError(401, 'AUTH_REQUIRED')))
  expect(await screen.findByRole('heading', { name: 'Добавить цитату' })).toBeVisible()
  expect(client.getQueryData(queryKeys.me)).toMatchObject({ id: other.id })
})

it.each([422, 0])('does not show success on failed creation (%s)', async status => {
  const { user, calls } = mount('/quotes/new', (_url, init) => {
    if (init?.method !== 'POST') return page()
    if (status) return apiError(status, 'VALIDATION_ERROR', { fields: [{ path: 'text', code: 'invalid_value' }] })
    return Promise.reject(new TypeError('timeout'))
  })
  const field = await screen.findByRole('textbox', { name: 'Текст цитаты' })
  await within(screen.getByLabelText('Автор')).findByRole('option', { name: profiles[0].display_name })
  fireEvent.change(field, { target: { value: quote.text } })
  await user.click(screen.getByRole('button', { name: 'Добавить цитату' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(status ? /Введите от 1/ : /Проверьте архив/)
  expect(screen.queryByText('Цитата добавлена')).not.toBeInTheDocument()
  expect(calls.filter(call => call.init?.method === 'POST')).toHaveLength(1)
})
