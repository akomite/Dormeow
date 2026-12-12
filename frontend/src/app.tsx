import { useEffect, useState, type ReactNode } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { House, Languages, Moon, Quote, Settings, Users, Wallet } from 'lucide-react'
import { I18nextProvider, useTranslation } from 'react-i18next'
import { Link, NavLink, Outlet, Route, Routes, useLocation, useParams } from 'react-router'
import { createI18n, readPreference, savePreference, type Message } from './i18n'
import { Button, ConfirmDialog, ErrorState, StatusPanel, Toast } from './ui'
import cat from './assets/cat.svg'

export function Providers({ children }: { children: ReactNode }) {
  const [i18n] = useState(() => createI18n())
  const [client] = useState(() => new QueryClient())
  return <I18nextProvider i18n={i18n}><QueryClientProvider client={client}>
    {children}
  </QueryClientProvider></I18nextProvider>
}

const navigation = [
  { path: '/', name: 'home', Icon: House },
  { path: '/people', name: 'people', Icon: Users },
  { path: '/finance', name: 'finance', Icon: Wallet },
  { path: '/quotes', name: 'quotes', Icon: Quote },
  { path: '/settings', name: 'settings', Icon: Settings },
] as const

export function Navigation() {
  const { t } = useTranslation()
  return <nav className="navigation" aria-label={t('navigation')}>
    {navigation.map(({ path, name, Icon }) =>
      <NavLink key={path} to={path} end={path === '/'} className={name === 'settings' ? 'desktop-settings' : undefined}>
        <Icon aria-hidden="true" />{t(name)}
      </NavLink>,
    )}
  </nav>
}

function Brand() {
  return <Link className="brand" to="/"><img src={cat} alt="" />Dormeow</Link>
}

function Shell({ standalone = false, dark, toggleTheme }: {
  standalone?: boolean; dark: boolean; toggleTheme: () => void
}) {
  const { t, i18n } = useTranslation()
  const location = useLocation()
  useEffect(() => {
    if (location.key !== 'default') {
      document.getElementById('content')?.focus()
      window.scrollTo(0, 0)
    }
  }, [location.key])
  return <div className={standalone ? 'shell standalone' : 'shell'}>
    <a className="skip" href="#content">{t('skip')}</a>
    {!standalone && <aside className="sidebar"><Brand /><Navigation /></aside>}
    <header className="topbar">
      <div className="top-brand"><Brand /></div>
      <div className="controls">
        <Button className="icon-button" onClick={() => void i18n.changeLanguage(i18n.language === 'ru' ? 'en' : 'ru')}
          title={t('language')} aria-label={t('language')}>
          <Languages aria-hidden="true" />
        </Button>
        <Button className="icon-button" onClick={toggleTheme} aria-pressed={dark}
          title={t('theme')} aria-label={t('theme')}>
          <Moon aria-hidden="true" />
        </Button>
        {!standalone && <NavLink className="button icon-button mobile-settings" to="/settings"
          title={t('settings')} aria-label={t('settings')}>
          <Settings aria-hidden="true" />
        </NavLink>}
      </div>
    </header>
    <main id="content" tabIndex={-1}><Outlet /></main>
  </div>
}

function Home() {
  const { t } = useTranslation()
  return <>
    <h1 className="home-heading">{t('home')}</h1>
    <div className="home-panels">
      <section className="panel daily">
        <h2>{t('daily')}</h2>
        <Quote className="panel-icon" aria-hidden="true" />
        <Link to="/quotes">{t('openQuotes')}</Link>
      </section>
      <section className="panel balance">
        <h2>{t('balances')}</h2>
        <Link to="/finance">{t('openFinance')}</Link>
      </section>
      <section className="panel home-actions">
        <h2>{t('quickActions')}</h2>
        <Link className="button" to="/finance/new">{t('newDebt')}</Link>
        <Link className="button secondary" to="/quotes/new">{t('newQuote')}</Link>
      </section>
    </div>
  </>
}

function Placeholder({ title, resource, action }: {
  title: Message; resource?: 'userId' | 'pairId'; action?: { to: string; label: Message }
}) {
  const { t } = useTranslation()
  const params = useParams()
  return <div data-resource-id={resource ? params[resource] : undefined}>
    <h1>{t(title)}</h1>
    <StatusPanel title={t('unavailable')}>
      {action && <Link to={action.to}>{t(action.label)}</Link>}
    </StatusPanel>
  </div>
}

function SettingsPage({ onReset }: { onReset: () => void }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const [reset, setReset] = useState(false)
  return <>
    <h1>{t('settings')}</h1>
    <Button className="secondary" onClick={() => setOpen(true)}>{t('reset')}</Button>
    <ConfirmDialog open={open} title={t('confirmReset')} action={t('reset')}
      onClose={() => setOpen(false)} onConfirm={() => { setOpen(false); onReset(); setReset(true) }} />
    <Toast message={reset ? t('resetSuccess') : ''} onDismiss={() => setReset(false)} />
  </>
}

function NotFound() {
  const { t } = useTranslation()
  return <ErrorState title={t('notFound')}><Link to="/">{t('home')}</Link></ErrorState>
}

export function App() {
  const { i18n } = useTranslation()
  const [dark, setDark] = useState(() => {
    const saved = readPreference('theme')
    return saved ? saved === 'dark' : window.matchMedia('(prefers-color-scheme: dark)').matches
  })
  useEffect(() => {
    document.documentElement.lang = i18n.language
    savePreference('language', i18n.language)
  }, [i18n.language])
  useEffect(() => {
    const theme = dark ? 'dark' : 'light'
    document.documentElement.dataset.theme = theme
    savePreference('theme', theme)
  }, [dark])

  const toggleTheme = () => setDark(value => !value)
  return <Routes>
    <Route element={<Shell standalone dark={dark} toggleTheme={toggleTheme} />}>
      <Route path="login" element={<Placeholder title="login" action={{ to: '/register', label: 'register' }} />} />
      <Route path="register" element={<Placeholder title="register" action={{ to: '/login', label: 'login' }} />} />
      <Route path="pending" element={<Placeholder title="pending" />} />
      <Route path="profile/setup" element={<Placeholder title="setup" />} />
    </Route>
    <Route element={<Shell dark={dark} toggleTheme={toggleTheme} />}>
      <Route index element={<Home />} />
      <Route path="people" element={<Placeholder title="people" />} />
      <Route path="people/:userId" element={<Placeholder title="person" resource="userId" />} />
      <Route path="finance" element={<Placeholder title="finance" action={{ to: '/finance/new', label: 'newDebt' }} />} />
      <Route path="finance/:pairId" element={<Placeholder title="pair" resource="pairId" />} />
      <Route path="finance/new" element={<Placeholder title="newDebt" />} />
      <Route path="quotes" element={<Placeholder title="quotes" action={{ to: '/quotes/new', label: 'newQuote' }} />} />
      <Route path="quotes/new" element={<Placeholder title="newQuote" />} />
      <Route path="settings" element={<SettingsPage onReset={() => { setDark(false); void i18n.changeLanguage('ru') }} />} />
      <Route path="*" element={<NotFound />} />
    </Route>
  </Routes>
}
