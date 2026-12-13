import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { App, Providers } from '../app'
import { Button, EmptyState, ErrorState, Input, Skeleton } from '../ui'

beforeEach(() => {
  localStorage.clear()
  vi.stubGlobal('matchMedia', () => ({ matches: false }))
  vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
})

function mount(path = '/') {
  const ui = render(<Providers><MemoryRouter initialEntries={[path]}><App /></MemoryRouter></Providers>)
  return { user: userEvent.setup(), ...ui }
}

describe('shell', () => {
  it('starts without demo data or backend requests', () => {
    const request = vi.spyOn(globalThis, 'fetch')
    mount()
    expect(screen.getByRole('heading', { name: 'Главная' })).toBeVisible()
    expect(screen.getByRole('heading', { name: 'Цитата дня' })).toBeVisible()
    expect(screen.queryByText(/₽|Анна/)).not.toBeInTheDocument()
    expect(request).not.toHaveBeenCalled()
    request.mockRestore()
  })

  it('navigates between all sections and marks the active one', async () => {
    const { user } = mount()
    for (const name of ['Люди', 'Долги', 'Цитаты', 'Настройки', 'Главная']) {
      const link = within(screen.getByRole('navigation')).getByRole('link', { name })
      await user.click(link)
      expect(screen.getByRole('heading', { name })).toBeVisible()
      expect(link).toHaveAttribute('aria-current', 'page')
    }
  })

  it.each(['/people', '/finance'])('accepts independent UUIDs in %s', (section) => {
    const ids = ['cf749b7a-9c7d-42e9-90a4-e85eae80f880', 'f27434f0-ecc4-4cfb-a864-3f817de77061']
    for (const id of ids) {
      const { container, unmount } = mount(section + '/' + id)
      expect(container.querySelector('[data-resource-id]')).toHaveAttribute('data-resource-id', id)
      expect(screen.getByRole('heading', { level: 1 })).toBeVisible()
      unmount()
    }
  })

  it.each([
    ['/login', 'Вход'], ['/register', 'Регистрация'], ['/pending', 'Ожидание одобрения'],
    ['/profile/setup', 'Настройка профиля'], ['/finance/new', 'Создать долг'], ['/quotes/new', 'Добавить цитату'],
  ])('opens %s directly', (path, heading) => {
    mount(path)
    expect(screen.getByRole('heading', { name: heading, level: 1 })).toBeVisible()
  })

  it('changes language and theme with the keyboard and remembers them', async () => {
    const { user, unmount } = mount()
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
    expect(document.documentElement).toHaveAttribute('lang', 'en')
    expect(document.documentElement).toHaveAttribute('data-theme', 'dark')
  })

  it('opens and closes the dialog, restores focus and announces confirmation', async () => {
    const { user } = mount('/settings')
    const trigger = screen.getByRole('button', { name: 'Сбросить настройки' })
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

  it('reports an unknown route', () => {
    mount('/unknown')
    expect(screen.getByRole('alert')).toHaveTextContent('Страница не найдена')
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
