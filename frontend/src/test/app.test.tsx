import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { App, Providers } from '../app'
import { Button, EmptyState, ErrorState, Input, Skeleton } from '../ui'
import { account, mockApi } from './fixtures'

beforeEach(() => {
  localStorage.clear()
  vi.stubGlobal('matchMedia', () => ({ matches: false }))
  vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
  mockApi()
})

function mount(path = '/') {
  const ui = render(<Providers><MemoryRouter initialEntries={[path]}><App /></MemoryRouter></Providers>)
  return { user: userEvent.setup(), ...ui }
}

describe('shell', () => {
  it('starts without demo data and checks the session', async () => {
    const api = mockApi()
    mount()
    expect(await screen.findByRole('heading', { name: 'Главная' })).toBeVisible()
    expect(screen.getByRole('heading', { name: 'Цитата дня' })).toBeVisible()
    expect(screen.queryByText(/₽|Анна/)).not.toBeInTheDocument()
    expect(api.calls.map(call => call.path)).toEqual(['/api/v1/auth/me'])
  })

  it('navigates between all sections and marks the active one', async () => {
    const { user } = mount()
    await screen.findByRole('navigation')
    for (const name of ['Люди', 'Долги', 'Цитаты', 'Настройки', 'Главная']) {
      const link = within(screen.getByRole('navigation')).getByRole('link', { name })
      await user.click(link)
      expect(screen.getByRole('heading', { name })).toBeVisible()
      expect(link).toHaveAttribute('aria-current', 'page')
    }
  })

  it('accepts independent finance UUIDs', async () => {
    const ids = ['cf749b7a-9c7d-42e9-90a4-e85eae80f880', 'f27434f0-ecc4-4cfb-a864-3f817de77061']
    for (const id of ids) {
      const { container, unmount } = mount('/finance/' + id)
      await screen.findByRole('heading', { level: 1 })
      expect(container.querySelector('[data-resource-id]')).toHaveAttribute('data-resource-id', id)
      expect(screen.getByRole('heading', { level: 1 })).toBeVisible()
      unmount()
    }
  })

  it.each([
    ['/login', 'Вход', null], ['/register', 'Регистрация', null],
    ['/pending', 'Ожидание одобрения', { ...account, status: 'PENDING', profile_completed: false, profile: null }],
    ['/profile/setup', 'Настройка профиля', { ...account, profile_completed: false, profile: null }],
    ['/finance/new', 'Создать долг', account], ['/quotes/new', 'Добавить цитату', account],
  ] as const)('opens %s directly for the corresponding session', async (path, heading, me) => {
    mockApi(me)
    mount(path)
    expect(await screen.findByRole('heading', { name: heading, level: 1 })).toBeVisible()
  })

  it('changes language and theme with the keyboard and remembers them', async () => {
    const { user, unmount } = mount()
    await screen.findByRole('navigation')
    await user.tab()
    expect(screen.getByRole('link', { name: 'К содержимому' })).toHaveFocus()
    const language = screen.getByRole('button', { name: 'Switch to English' })
    language.focus()
    await user.keyboard('{Enter}')
    expect(await screen.findByRole('heading', { name: 'Home', level: 1 })).toBeVisible()
    const theme = screen.getByRole('button', { name: 'Dark theme' })
    await user.tab()
    expect(theme).toHaveFocus()
    await user.keyboard(' ')
    await user.tab({ shift: true })
    expect(language).toHaveFocus()
    expect(localStorage.getItem('dormeow.language')).toBe('en')
    expect(localStorage.getItem('dormeow.theme')).toBe('dark')
    unmount()
    mount()
    await screen.findByRole('navigation')
    expect(document.documentElement).toHaveAttribute('lang', 'en')
    expect(document.documentElement).toHaveAttribute('data-theme', 'dark')
  })

  it('opens and closes the dialog, restores focus and announces confirmation', async () => {
    const { user } = mount('/settings')
    const trigger = await screen.findByRole('button', { name: 'Сбросить настройки' })
    await user.click(trigger)
    let dialog = screen.getByRole('dialog')
    expect(dialog).toHaveAccessibleName('Сбросить язык и тему?')
    await user.click(screen.getByRole('button', { name: 'Отмена' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
    await user.click(trigger)
    dialog = screen.getByRole('dialog')
    await user.click(dialog.querySelector('button:last-child')!)
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Настройки сброшены'))
  })

  it('reports an unknown route', async () => {
    mount('/unknown')
    expect(await screen.findByRole('alert')).toHaveTextContent('Страница не найдена')
  })
})

it('renders loading, empty, error and labeled inputs', () => {
  render(<Providers>
    <Button loading>Save</Button><Skeleton /><EmptyState title="Пусто" />
    <ErrorState title="Ошибка загрузки" /><Input label="Имя" hint="До 50 символов" error="Введите имя" />
  </Providers>)
  expect(screen.getByRole('button', { name: 'Загрузка' })).toBeDisabled()
  expect(screen.getByRole('status', { name: 'Загрузка' })).toBeInTheDocument()
  expect(screen.getByRole('heading', { name: 'Пусто' })).toBeVisible()
  expect(screen.getByText('Ошибка загрузки')).toBeVisible()
  expect(screen.getByRole('textbox', { name: 'Имя' })).toHaveAccessibleDescription('До 50 символов Введите имя')
  expect(screen.getByRole('textbox')).toHaveAttribute('aria-invalid', 'true')
})
