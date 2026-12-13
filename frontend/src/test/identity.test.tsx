import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { I18nextProvider } from 'react-i18next'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { App } from '../app'
import { createI18n } from '../i18n'
import { createAppQueryClient } from '../session'
import { queryKeys } from '../shared/api/query-keys'
import { account, apiError, current, ids, mockApi, profiles } from './fixtures'

const mePath = '/api/v1/auth/me'
const pending = { ...account, status: 'PENDING' as const, profile_completed: false, profile: null }
const incomplete = { ...pending, status: 'ACTIVE' as const }
const password = 'Fixture7!'

beforeEach(() => {
  localStorage.clear()
  vi.stubGlobal('matchMedia', () => ({ matches: false }))
  vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function mount(path: string) {
  const client = createAppQueryClient()
  const user = userEvent.setup()
  const ui = render(<I18nextProvider i18n={createI18n('ru')}>
    <QueryClientProvider client={client}><MemoryRouter initialEntries={[path]}><App /></MemoryRouter></QueryClientProvider>
  </I18nextProvider>)
  return { user, client, ...ui }
}

async function fillLogin(user: ReturnType<typeof userEvent.setup>) {
  await user.type(await screen.findByLabelText('Логин', { exact: true }), 'Example_User')
  await user.type(screen.getByLabelText('Пароль', { exact: true }), password)
}

it('registers through CSRF and goes to login without creating a session', async () => {
  const api = mockApi(null)
  const { user } = mount('/register')
  await fillLogin(user)
  await user.type(screen.getByLabelText('Подтверждение пароля'), password)
  await user.click(screen.getByRole('button', { name: 'Зарегистрироваться' }))
  expect(await screen.findByText('Аккаунт создан — войдите')).toBeVisible()
  expect(api.calls.map(call => call.path)).toEqual([
    mePath, '/api/v1/auth/csrf', '/api/v1/auth/register',
  ])
  expect(api.calls.at(-1)).toMatchObject({
    token: 'fixture-1', data: { login: 'Example_User', password, password_confirmation: password },
  })
})

it('localizes a case-insensitive login conflict next to the input', async () => {
  const api = mockApi(null)
  api.fail('POST', '/api/v1/auth/register', () => apiError(409, 'LOGIN_TAKEN'))
  const { user } = mount('/register')
  await fillLogin(user)
  await user.type(screen.getByLabelText('Подтверждение пароля'), password)
  await user.click(screen.getByRole('button', { name: 'Зарегистрироваться' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Этот логин уже занят')
  expect(screen.getByLabelText('Логин', { exact: true })).toHaveAttribute('aria-invalid', 'true')
})

it('does not open a private route while session is unknown or guest', async () => {
  const api = mockApi(null)
  mount('/people')
  expect(screen.queryByRole('navigation')).not.toBeInTheDocument()
  expect(await screen.findByRole('heading', { name: 'Вход' })).toBeVisible()
  expect(api.calls.map(call => call.path)).toEqual([mePath])
})

it('logs in with Enter, changes CSRF, refreshes approval and completes the profile', async () => {
  const api = mockApi(null)
  api.setLoginSession(pending)
  const { user } = mount('/login')
  await fillLogin(user)
  await user.click(screen.getByRole('button', { name: 'Показать пароль' }))
  expect(screen.getByLabelText('Пароль', { exact: true })).toHaveAttribute('type', 'text')
  await user.click(screen.getByRole('button', { name: 'Скрыть пароль' }))
  await user.click(screen.getByLabelText('Пароль', { exact: true }))
  await user.keyboard('{Enter}')
  expect(await screen.findByText('Заявка на рассмотрении')).toBeVisible()
  expect(api.calls.slice(1, 5).map(call => call.path)).toEqual([
    '/api/v1/auth/csrf', '/api/v1/auth/login', mePath, '/api/v1/auth/csrf',
  ])
  await user.click(screen.getByRole('button', { name: 'Проверить статус' }))
  expect(await screen.findByText('Заявка на рассмотрении')).toBeVisible()
  api.setSession(incomplete)
  await user.click(await screen.findByRole('button', { name: 'Проверить статус' }))
  await screen.findByRole('heading', { name: 'Настройка профиля' })
  await user.type(screen.getByLabelText('Имя', { exact: true }), 'Профиль теста')
  await user.type(screen.getByLabelText('Телефон'), current.phone)
  await user.type(screen.getByLabelText('Банк'), 'Тестовый банк')
  await user.type(screen.getByLabelText('Корпус'), '0512')
  await user.type(screen.getByLabelText('Квартира'), '2А')
  await user.click(await screen.findByRole('radio', { name: 'Аватар 2' }))
  await user.click(screen.getByRole('button', { name: 'Сохранить' }))
  expect(await screen.findByRole('heading', { name: 'Главная' })).toBeVisible()
  expect(api.calls.find(call => call.method === 'PUT')?.data).toMatchObject({
    building: '0512', apartment: '2А', avatar_key: 'cat_02', phone: current.phone,
  })
})

it('shows a generic error on invalid credentials and allows retry', async () => {
  const api = mockApi(null)
  api.fail('POST', '/api/v1/auth/login', () => apiError(401, 'INVALID_CREDENTIALS'))
  const { user } = mount('/login')
  await fillLogin(user)
  await user.click(screen.getByRole('button', { name: 'Войти' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Неверный логин или пароль')
  api.recover('POST', '/api/v1/auth/login')
  await user.click(screen.getByRole('button', { name: 'Войти' }))
  expect(await screen.findByRole('heading', { name: 'Главная' })).toBeVisible()
})

it('goes to login if the pending session is revoked', async () => {
  const api = mockApi(pending)
  const { user } = mount('/pending')
  const refresh = await screen.findByRole('button', { name: 'Проверить статус' })
  api.setSession(null)
  await user.click(refresh)
  expect(await screen.findByRole('heading', { name: 'Вход' })).toBeVisible()
})

it('submits profile replacement, localizes 422 and omits the unmodified avatar', async () => {
  const api = mockApi()
  const { user } = mount('/settings/profile')
  const building = await screen.findByLabelText('Корпус')
  expect(building).toHaveValue('0512')
  await user.clear(building)
  api.fail('PUT', '/api/v1/profiles/me', () => apiError(422, 'VALIDATION_ERROR', {
    fields: [{ path: 'phone', code: 'invalid_value' }],
  }))
  await user.click(screen.getByRole('button', { name: 'Сохранить' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Введите российский номер')
  api.recover('PUT', '/api/v1/profiles/me')
  await user.click(screen.getByRole('button', { name: 'Сохранить' }))
  expect(await screen.findByText('Профиль сохранён')).toBeVisible()
  const data = api.calls.filter(call => call.method === 'PUT').at(-1)?.data
  expect(data).not.toHaveProperty('building')
  expect(data).not.toHaveProperty('avatar_key')
  expect(data).toHaveProperty('apartment', '2А')
})

it('lists five real response IDs and loads only each selected profile and author filter', async () => {
  const api = mockApi()
  const { user } = mount('/people')
  for (const [index, id] of ids.entries()) {
    const link = await screen.findByRole('link', { name: profiles[index].display_name })
    expect(link).toHaveAttribute('href', '/people/' + id)
    const list = link.closest('ul')!
    expect(within(list).queryByText(/fixture_|\+7000|0512/)).not.toBeInTheDocument()
    await user.click(link)
    expect(await screen.findByRole('heading', { name: profiles[index].display_name })).toBeVisible()
    expect(await screen.findByText('Тестовая цитата ' + id)).toBeVisible()
    expect(api.calls.some(call => new URL(call.path, 'http://localhost').searchParams.get('author_id') === id)).toBe(true)
    expect(screen.getByText('2А')).toBeVisible()
    if (index === 0) {
      expect(screen.queryByRole('link', { name: 'Открыть расчёты' })).not.toBeInTheDocument()
    } else {
      const pair = await screen.findByRole('link', { name: 'Открыть расчёты' })
      expect(pair).toHaveAttribute('href', index === 1 ? '/finance/fedcba98-1234-4123-8123-000000000000'
        : '/finance/new?counterpartyId=' + id)
    }
    const back = screen.getAllByRole('link', { name: 'Люди' }).at(-1)!
    await user.click(back)
  }
})

it.each([['/settings', 'Выйти'], ['/settings/password', 'Сохранить']])(
  'clears private cache and ends session from %s', async (path, button) => {
    const api = mockApi()
    const { user, client } = mount(path)
    const submit = await screen.findByRole('button', { name: button })
    client.setQueryData(queryKeys.user(ids[1]), profiles[1])
    if (path.endsWith('/password')) {
      await user.type(screen.getByLabelText('Текущий пароль'), password)
      await user.type(screen.getByLabelText('Новый пароль'), 'Fixture8!')
      await user.type(screen.getByLabelText('Подтверждение пароля'), 'Fixture8!')
    }
    await user.click(submit)
    expect(await screen.findByRole('heading', { name: 'Вход' })).toBeVisible()
    if (path.endsWith('/password')) expect(screen.getByRole('status')).toHaveTextContent('Пароль изменён — войдите')
    expect(client.getQueryData(queryKeys.user(ids[1]))).toBeUndefined()
    expect(client.getMutationCache().getAll()).toHaveLength(0)
    expect(api.calls.find(call => call.method === 'POST')?.path).toBe(
      path.endsWith('/password') ? '/api/v1/auth/change-password' : '/api/v1/auth/logout',
    )
  },
)

it('hides contact data when access is denied and clears it on a subsequent 401', async () => {
  const api = mockApi()
  const path = '/api/v1/users/' + ids[2]
  api.fail('GET', path, () => apiError(403, 'ACCESS_DENIED'))
  const { user, client } = mount('/people/' + ids[2])
  expect(await screen.findByRole('alert')).toHaveTextContent('Доступ ограничен')
  expect(screen.queryByText(current.phone)).not.toBeInTheDocument()
  expect(api.calls.some(call => call.path.startsWith('/api/v1/quotes'))).toBe(false)
  api.fail('GET', path, () => apiError(401, 'AUTH_REQUIRED'))
  client.setQueryData(queryKeys.user(ids[1]), profiles[1])
  await user.click(screen.getByRole('button', { name: 'Повторить' }))
  await screen.findByRole('heading', { name: 'Вход' })
  await waitFor(() => expect(client.getQueryData(queryKeys.user(ids[1]))).toBeUndefined())
})
