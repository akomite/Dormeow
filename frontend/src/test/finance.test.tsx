import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { I18nextProvider } from 'react-i18next'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { App } from '../app'
import { debtAmount, direction, rubles, updateMessage, Versions, type Operation, type Pair } from '../finance/model'
import { createI18n } from '../i18n'
import { createAppQueryClient, setSession } from '../session'
import { account, apiError, mockApi, profiles } from './fixtures'

const balancePath = '/api/v1/finance/pairs'
const debtPath = '/api/v1/finance/debts'
const uuid = (number: number) => `a1123456-1234-4123-8123-${number.toString().padStart(12, '0')}`
const pairs: Pair[] = profiles.slice(1).map((counterparty, index) => ({
  id: uuid(index), counterparty, version: '9007199254740993', balance: ['1234567', '-12', '0', '4'][index],
}))
const active: Operation = {
  id: uuid(100), pair_id: pairs[0].id, sequence_no: '9007199254740993', operation_type: 'DEBT',
  creator_id: account.id, debtor_id: account.id, creditor_id: pairs[0].counterparty.id, amount: '12',
  reason: 'Тестовый повод', created_at: '2026-12-01T21:30:00Z', status: 'ACTIVE', can_cancel: true,
}
const other: Operation = { ...active, id: uuid(101), reason: 'Другая операция', can_cancel: false }
const settlement: Operation = { ...active, id: uuid(102), reason: null, operation_type: 'SETTLEMENT' }
const pairPath = (id: string) => balancePath + '/' + id

class Socket {
  static instances: Socket[] = []
  onopen?: () => void
  onmessage?: (event: { data: string }) => void
  onclose?: (event: { code: number }) => void
  closed = false
  constructor(readonly url: URL) { Socket.instances.push(this) }
  close() { this.closed = true }
  emit(id: string, version: string) {
    this.onmessage?.({ data: JSON.stringify({ type: 'finance.updated', pair_id: id, version }) })
  }
}

beforeEach(() => {
  localStorage.clear()
  Socket.instances = []
  vi.stubGlobal('WebSocket', Socket)
  vi.stubGlobal('matchMedia', () => ({ matches: false }))
  vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

type Handle = (url: URL, init?: RequestInit) => Response | Promise<Response> | undefined

function mount(path: string, handle: Handle) {
  const api = mockApi()
  const base = globalThis.fetch
  const calls: { url: URL; init?: RequestInit }[] = []
  vi.stubGlobal('fetch', async (path: string, init?: RequestInit) => {
    const url = new URL(path, 'http://localhost')
    if (url.pathname.startsWith('/api/v1/finance/')) {
      calls.push({ url, init })
      const result = handle(url, init)
      if (result) return result
    }
    return base(path, init)
  })
  const client = createAppQueryClient()
  const user = userEvent.setup()
  const ui = render(<I18nextProvider i18n={createI18n('ru')}><QueryClientProvider client={client}>
    <MemoryRouter initialEntries={[path]}><App /></MemoryRouter>
  </QueryClientProvider></I18nextProvider>)
  return { user, client, api, calls, ...ui }
}

function history(pair = pairs[0], items: Operation[] = [], next_cursor: string | null = null) {
  return Response.json({ pair, items, next_cursor })
}

it.each([['1', 1], ['100000', 100000], ['0', undefined], ['100001', undefined], ['1.5', undefined], ['1e2', undefined]])(
  'validates amount %s', (input, result) => expect(debtAmount(input)).toBe(result),
)

it('formats signed BIGINT rubles and ignores duplicate or older versions', () => {
  expect(rubles('9007199254740993', 'ru').replace(/\D/g, '')).toBe('9007199254740993')
  expect(direction('0')).toBe('noBalance')
  expect(direction('-10')).toBe('iOwe')
  const version = new Versions()
  expect(version.advance(pairs[0].id, '9007199254740994')).toBe(true)
  expect(version.advance(pairs[0].id, '9007199254740994')).toBe(false)
  expect(version.advance(pairs[0].id, '9007199254740993')).toBe(false)
  expect(version.accepts(pairs[0])).toBe(false)
  expect(() => version.read([pairs[0]], new AbortController().signal)).toThrow()
  expect(updateMessage(JSON.stringify({ type: 'finance.updated', pair_id: pairs[0].id, version: 3 }))).toBeNull()
})

it('offers a directory link for an empty list', async () => {
  mount('/finance', () => Response.json({ items: [], next_cursor: null }))
  const empty = await screen.findByRole('heading', { name: 'Задолженностей пока нет' })
  expect(within(empty.parentElement!).getByRole('link', { name: 'Люди' })).toHaveAttribute('href', '/people')
})

it('loads four independent pairs including zero and paginates before opening each history', async () => {
  const { user } = mount('/finance', url => {
    if (url.pathname === balancePath) {
      const next = url.searchParams.has('cursor')
      return Response.json({ items: next ? pairs.slice(2) : pairs.slice(0, 2), next_cursor: next ? null : 'next' })
    }
    const pair = pairs.find(item => url.pathname === pairPath(item.id) + '/operations')
    if (pair) return history(pair)
  })
  expect(await screen.findByText('Я должна')).toBeVisible()
  expect(screen.getByText('Мне должны')).toBeVisible()
  await user.click(await screen.findByRole('button', { name: 'Загрузить ещё' }))
  expect(await screen.findByText('Нет задолженности')).toBeVisible()
  for (const pair of pairs) {
    const link = await screen.findByRole('link', { name: new RegExp(pair.counterparty.display_name) })
    expect(link).toHaveAttribute('href', '/finance/' + pair.id)
    await user.click(link)
    expect(await screen.findByRole('heading', { name: pair.counterparty.display_name })).toBeVisible()
    if (pair.balance === '0') expect(screen.getByRole('button', { name: 'Погасить полностью' })).toBeDisabled()
    await user.click(within(screen.getByRole('main')).getByRole('link', { name: 'Долги' }))
  }
})

it('resets stale history cursor and discards old operations', async () => {
  let stale = false
  const { user, unmount } = mount('/finance/' + pairs[0].id, url => {
    if (url.searchParams.get('cursor') === 'next') {
      return history(pairs[0], [other])
    }
    return history(pairs[0], [active], 'next')
  })
  expect(await screen.findByText(active.reason!)).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Загрузить ещё' }))
  expect(await screen.findByText(other.reason!)).toBeVisible()
  unmount()
  const client = mount('/finance/' + pairs[0].id, url => {
    if (url.searchParams.get('cursor') === 'restart') {
      stale = true
      return apiError(409, 'CURSOR_STALE')
    }
    return stale ? history({ ...pairs[0], version: '9007199254740994' }, [])
      : history(pairs[0], [active], 'restart')
  })
  const main = within(await screen.findByRole('main'))
  await client.user.click(await main.findByRole('button', { name: 'Загрузить ещё' }))
  expect(await main.findByText('Операций пока нет')).toBeVisible()
  expect(main.queryByText(active.reason!)).not.toBeInTheDocument()
})

it.each(['Я должна', 'Мне должны'])('creates a first debt in direction %s and keeps exact retry intent', async directionLabel => {
  let post = 0
  const { user, calls } = mount('/finance/new?counterpartyId=' + pairs[0].counterparty.id, url => {
    if (url.pathname === debtPath) {
      if (++post === 1) return Promise.reject(new TypeError('timeout'))
      return Response.json({ pair_id: pairs[0].id, operation_id: active.id, version: pairs[0].version }, { status: 201 })
    }
    if (url.pathname.endsWith('/operations')) return history(pairs[0], [active])
  })
  const submit = await screen.findByRole('button', { name: 'Создать долг' })
  await user.click(screen.getByRole('radio', { name: directionLabel }))
  await user.type(screen.getByLabelText('Сумма, ₽'), '100001')
  await user.click(submit)
  expect(await screen.findByRole('alert')).toHaveTextContent('Введите целое число')
  expect(post).toBe(0)
  await user.clear(screen.getByLabelText('Сумма, ₽'))
  await user.type(screen.getByLabelText('Сумма, ₽'), '1')
  await user.type(screen.getByLabelText('Причина (необязательно)'), 'Тест')
  const form = submit.closest('form')!
  fireEvent.submit(form)
  fireEvent.submit(form)
  expect(await screen.findByText(/Результат операции неизвестен/)).toBeVisible()
  expect(post).toBe(1)
  await user.click(screen.getByRole('button', { name: 'Повторить исходную операцию' }))
  expect(await screen.findByText('Долг создан')).toBeVisible()
  const writes = calls.filter(call => call.url.pathname === debtPath)
  expect(writes).toHaveLength(2)
  expect(writes[0].init?.body).toBe(writes[1].init?.body)
  expect(JSON.parse(String(writes[1].init?.body))).toEqual({
    counterparty_id: pairs[0].counterparty.id,
    direction: directionLabel === 'Я должна' ? 'I_OWE' : 'OWED_TO_ME', amount: 1, reason: 'Тест',
  })
  const first = new Headers(writes[0].init?.headers)
  expect(first.get('Idempotency-Key')).toMatch(/^[\da-f-]{36}$/)
  expect(first.get('Idempotency-Key')).toBe(new Headers(writes[1].init?.headers).get('Idempotency-Key'))
  expect(first.get('X-CSRF-Token')).toBeTruthy()
  expect(writes[0].init?.credentials).toBe('include')
})

it('refreshes a settlement conflict, closes the dialog and requires a new key and confirmation', async () => {
  let current = { ...pairs[0], balance: '-12' }
  let attempts = 0
  const { user, calls } = mount('/finance/' + current.id + '/settle', url => {
    if (url.pathname.endsWith('/settlements')) {
      if (++attempts === 1) {
        current = { ...current, version: '9007199254740994', balance: '-20' }
        return apiError(409, 'FINANCE_STATE_CHANGED')
      }
      current = { ...current, version: '9007199254740995', balance: '0' }
      return Response.json({ pair_id: current.id, operation_id: active.id, version: current.version }, { status: 201 })
    }
    return url.pathname.endsWith('/operations') ? history(current) : Response.json(current)
  })
  const review = await screen.findByRole('button', { name: 'Подтвердить погашение' })
  await user.click(review)
  await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Погасить полностью' }))
  expect(await screen.findByText(/Баланс изменился/)).toBeVisible()
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(attempts).toBe(1)
  await user.click(await screen.findByRole('button', { name: 'Подтвердить погашение' }))
  const dialog = await screen.findByRole('dialog')
  expect(dialog).toHaveTextContent('20')
  await user.click(within(dialog).getByRole('button', { name: 'Погасить полностью' }))
  expect(await screen.findByText('Долг погашен')).toBeVisible()
  const writes = calls.filter(call => call.url.pathname.endsWith('/settlements'))
  expect(JSON.parse(String(writes[0].init?.body))).toEqual({ expected_version: pairs[0].version, expected_balance: '-12' })
  expect(JSON.parse(String(writes[1].init?.body))).toEqual({ expected_version: '9007199254740994', expected_balance: '-20' })
  expect(new Headers(writes[0].init?.headers).get('Idempotency-Key'))
    .not.toBe(new Headers(writes[1].init?.headers).get('Idempotency-Key'))
})

it.each([active, settlement])('cancels an available $operation_type and never offers an unavailable cancellation', async operation => {
  let cancelled = false
  let current = pairs[0]
  const { user, calls } = mount('/finance/' + current.id, url => {
    if (url.pathname.endsWith('/cancel')) {
      cancelled = true
      current = { ...current, version: '9007199254740994' }
      return Response.json({ pair_id: current.id, operation_id: operation.id, version: current.version })
    }
    return history(current, cancelled ? [other] : [operation, other])
  })
  await screen.findByText(other.reason!)
  const buttons = screen.getAllByRole('button', { name: 'Отменить операцию' })
  expect(buttons).toHaveLength(1)
  await user.click(buttons[0])
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Вернуться' }))
  expect(calls.some(call => call.init?.method === 'POST')).toBe(false)
  await user.click(buttons[0])
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Отменить операцию' }))
  expect(await screen.findByText('Операция отменена')).toBeVisible()
  expect(await screen.findByText(other.reason!)).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Отменить операцию' })).not.toBeInTheDocument()
  expect(calls.find(call => call.init?.method === 'POST')?.url.pathname).toContain(operation.id)
})

it.each([1012, 1013])('deduplicates events, cancels stale REST reads and resynchronizes after WS close %s', async code => {
  let current = pairs[0]
  let completeOlder: ((response: Response) => void) | undefined
  const { calls } = mount('/finance/' + current.id, () => {
    if (calls.length === 1) return new Promise(resolve => { completeOlder = resolve })
    return history(current, [other])
  })
  await waitFor(() => expect(completeOlder).toBeDefined())
  const socket = Socket.instances[0]
  current = { ...current, version: '9007199254740994', balance: '0' }
  act(() => socket.emit(current.id, current.version))
  expect(await screen.findByText(other.reason!)).toBeVisible()
  await act(async () => completeOlder?.(history(pairs[0], [active])))
  expect(screen.queryByText(active.reason!)).not.toBeInTheDocument()
  const count = calls.length
  act(() => { socket.emit(current.id, current.version); socket.emit(current.id, pairs[0].version) })
  expect(calls).toHaveLength(count)
  act(() => socket.onopen?.())
  await waitFor(() => expect(calls.length).toBeGreaterThan(count))
  act(() => socket.onclose?.({ code }))
  expect(await screen.findByText('Автообновление отключено')).toBeVisible()
  await waitFor(() => expect(Socket.instances).toHaveLength(2))
  const after = calls.length
  act(() => Socket.instances[1].onopen?.())
  await waitFor(() => expect(calls.length).toBeGreaterThan(after))
})

it('recovers after a prolonged outage, reconciles visible tabs and disposes its timers', async () => {
  vi.useFakeTimers()
  try {
    const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible')
    const network = vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(true)
    vi.spyOn(Math, 'random').mockReturnValue(0.999)
    const timeouts = vi.spyOn(globalThis, 'setTimeout')
    const intervals = vi.spyOn(globalThis, 'setInterval')
    const clearRetry = vi.spyOn(globalThis, 'clearTimeout')
    const clearPolling = vi.spyOn(globalThis, 'clearInterval')
    const { calls, unmount } = mount('/finance', () => Response.json({ items: pairs, next_cursor: null }))
    const advance = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms) })
    await advance(1)
    expect(Socket.instances).toHaveLength(1)
    expect(calls.length).toBeGreaterThan(0)
    const beforeOutage = calls.length

    for (let failure = 0; failure < 10; failure++) {
      act(() => Socket.instances[failure].onclose?.({ code: 1012 }))
      expect(Socket.instances).toHaveLength(failure + 1)
      if (failure === 0) fireEvent(window, new Event('focus'))
      expect(Socket.instances).toHaveLength(failure + 1)
      expect(timeouts).toHaveBeenCalledWith(expect.any(Function),
        Math.min(30_000, 500 * 2 ** failure) * 0.9995)
      await advance(Math.min(30_000, 500 * 2 ** failure))
      expect(Socket.instances).toHaveLength(failure + 2)
    }
    expect(calls.length).toBeGreaterThan(beforeOutage)

    const recovered = Socket.instances.at(-1)!
    const beforeOpen = calls.length
    act(() => recovered.onopen?.())
    await advance(1)
    expect(calls.length).toBeGreaterThan(beforeOpen)
    const beforePoll = calls.length
    await advance(30_000)
    expect(calls.length).toBe(beforePoll + 1)
    visibility.mockReturnValue('hidden')
    await advance(60_000)
    expect(calls.length).toBe(beforePoll + 1)
    expect(Socket.instances).toHaveLength(11)

    act(() => recovered.onclose?.({ code: 1012 }))
    const pendingRetry = timeouts.mock.results.at(-1)?.value
    network.mockReturnValue(false)
    fireEvent(window, new Event('offline'))
    expect(clearRetry).toHaveBeenCalledWith(pendingRetry)
    await advance(30_000)
    expect(Socket.instances).toHaveLength(11)
    network.mockReturnValue(true)
    fireEvent(window, new Event('online'))
    fireEvent(window, new Event('online'))
    expect(Socket.instances).toHaveLength(12)
    act(() => Socket.instances[11].onclose?.({ code: 1012 }))
    const finalRetry = timeouts.mock.results.at(-1)?.value
    const pollIndex = intervals.mock.calls.findIndex(([, delay]) => delay === 30_000)
    expect(pollIndex).toBeGreaterThanOrEqual(0)
    const polling = intervals.mock.results[pollIndex].value
    unmount()
    expect(clearRetry).toHaveBeenCalledWith(finalRetry)
    expect(clearPolling).toHaveBeenCalledWith(polling)
    await advance(60_000)
    expect(Socket.instances).toHaveLength(12)
    expect(calls.length).toBe(beforePoll + 1)
  } finally {
    vi.restoreAllMocks()
    vi.useRealTimers()
  }
})

it('drops late REST responses from the prior account and closes the socket on revocation', async () => {
  let old: ((response: Response) => void) | undefined
  const { client, api } = mount('/finance/' + pairs[0].id, () => {
    if (!old) return new Promise(resolve => { old = resolve })
    return apiError(404, 'RESOURCE_NOT_FOUND')
  })
  await waitFor(() => expect(old).toBeDefined())
  const newActor = { ...account, id: profiles[4].id, profile: profiles[4] }
  api.setSession(newActor)
  act(() => setSession(client, newActor))
  expect(await screen.findByText('Расчёты недоступны')).toBeVisible()
  await act(async () => old?.(history(pairs[0], [active])))
  expect(screen.queryByText(active.reason!)).not.toBeInTheDocument()
  expect(Socket.instances[0].closed).toBe(true)
  api.setSession(null)
  act(() => Socket.instances[1].onclose?.({ code: 4401 }))
  expect(await screen.findByRole('heading', { name: 'Вход' })).toBeVisible()
  await waitFor(() => expect(client.getQueryCache().findAll({ queryKey: ['finance'] })).toHaveLength(0))
})

it('keeps the receipt version after HTTP and ignores a later duplicate event', async () => {
  let current = pairs[0]
  const { user, calls } = mount('/finance/new?counterpartyId=' + current.counterparty.id, url => {
    if (url.pathname === debtPath) {
      current = { ...current, version: '9007199254740994' }
      return Response.json({ pair_id: current.id, operation_id: active.id, version: current.version }, { status: 201 })
    }
    return history(current, [active])
  })
  await user.type(await screen.findByLabelText('Сумма, ₽'), '100000')
  await user.click(screen.getByRole('button', { name: 'Создать долг' }))
  await screen.findByText(active.reason!)
  const reads = calls.filter(call => call.url.pathname.endsWith('/operations')).length
  act(() => {
    Socket.instances[0].emit(current.id, current.version)
    Socket.instances[0].emit(current.id, pairs[0].version)
  })
  expect(calls.filter(call => call.url.pathname.endsWith('/operations'))).toHaveLength(reads)
})

it('shows a definitive 422, then uses a new key for the edited intent', async () => {
  let attempts = 0
  const { user, calls } = mount('/finance/new?counterpartyId=' + pairs[0].counterparty.id, url => {
    if (url.pathname === debtPath) return ++attempts === 1 ? apiError(422, 'VALIDATION_ERROR')
      : Response.json({ pair_id: pairs[0].id, operation_id: active.id, version: pairs[0].version }, { status: 201 })
    return history(pairs[0], [active])
  })
  const amount = await screen.findByLabelText('Сумма, ₽')
  await user.type(amount, '1')
  await user.click(screen.getByRole('button', { name: 'Создать долг' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Проверьте введённые данные')
  await user.clear(amount)
  await user.type(amount, '100000')
  await user.click(screen.getByRole('button', { name: 'Создать долг' }))
  expect(await screen.findByText('Долг создан')).toBeVisible()
  const writes = calls.filter(call => call.url.pathname === debtPath)
  expect(writes).toHaveLength(2)
  expect(writes[0].init?.body).not.toBe(writes[1].init?.body)
  expect(new Headers(writes[0].init?.headers).get('Idempotency-Key'))
    .not.toBe(new Headers(writes[1].init?.headers).get('Idempotency-Key'))
})

it('retains an uncertain intent across a temporary session refresh failure', async () => {
  let attempts = 0
  const { user, calls, client, api } = mount('/finance/new?counterpartyId=' + pairs[0].counterparty.id, url => {
    if (url.pathname === debtPath) {
      if (++attempts === 1) return Promise.reject(new TypeError('timeout'))
      return Response.json({ pair_id: pairs[0].id, operation_id: active.id, version: pairs[0].version }, { status: 201 })
    }
    return history(pairs[0], [active])
  })
  await user.type(await screen.findByLabelText('Сумма, ₽'), '100')
  await user.click(screen.getByRole('button', { name: 'Создать долг' }))
  await screen.findByRole('button', { name: 'Повторить исходную операцию' })
  api.fail('GET', '/api/v1/auth/me', () => apiError(503, 'SERVICE_UNAVAILABLE'))
  await act(async () => client.invalidateQueries({ queryKey: ['auth', 'me'] }))
  expect(await screen.findByText('Сервис временно недоступен')).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Повторить исходную операцию' })).not.toBeInTheDocument()
  api.recover('GET', '/api/v1/auth/me')
  await user.click(screen.getByRole('button', { name: 'Повторить' }))
  await user.click(await screen.findByRole('button', { name: 'Повторить исходную операцию' }))
  expect(await screen.findByText('Долг создан')).toBeVisible()
  const writes = calls.filter(call => call.url.pathname === debtPath)
  expect(writes[0].init?.body).toBe(writes[1].init?.body)
  expect(new Headers(writes[0].init?.headers).get('Idempotency-Key'))
    .toBe(new Headers(writes[1].init?.headers).get('Idempotency-Key'))
})

it('stops reconnecting after 4403 while REST continues, then closes the next session on logout', async () => {
  const { user, client, api } = mount('/finance', () => Response.json({ items: pairs, next_cursor: null }))
  await screen.findAllByText('Мне должны', { selector: '.balance-value span' })
  const socket = Socket.instances[0]
  act(() => socket.onclose?.({ code: 4403 }))
  expect(await screen.findByText('Автообновление недоступно')).toBeVisible()
  fireEvent(window, new Event('online'))
  expect(Socket.instances).toHaveLength(1)
  await screen.findByText('Я должна')
  const replacement = { ...account, session_expires_at: '2030-01-02T00:00:00+03:00' }
  api.setSession(replacement)
  act(() => setSession(client, replacement))
  await waitFor(() => expect(Socket.instances).toHaveLength(2))
  const settings = within(screen.getByRole('navigation')).getByRole('link', { name: 'Настройки' })
  await user.click(settings)
  await user.click(await screen.findByRole('button', { name: 'Выйти' }))
  expect(await screen.findByRole('heading', { name: 'Вход' })).toBeVisible()
  expect(Socket.instances[1].closed).toBe(true)
})

it('redirects to login when a financial endpoint returns 401', async () => {
  const { client } = mount('/finance/' + pairs[0].id, () => apiError(401, 'AUTH_REQUIRED'))
  expect(await screen.findByRole('heading', { name: 'Вход' })).toBeVisible()
  expect(client.getQueryCache().findAll({ queryKey: ['finance'] })).toHaveLength(0)
})

it.each([[403, 'Доступ ограничен'], [404, 'Расчёты недоступны'], [429, 'Слишком много запросов'], [503, 'Сервис временно недоступен']])(
  'renders safe error status %s', async (status, message) => {
    mount('/finance/' + pairs[0].id, () => apiError(status, 'fixture'))
    expect(await screen.findByText(new RegExp(message))).toBeVisible()
    expect(screen.queryByText(pairs[0].counterparty.display_name)).not.toBeInTheDocument()
  },
)
