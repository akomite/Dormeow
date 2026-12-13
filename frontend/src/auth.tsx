import { useState, type FormEvent } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Eye, EyeOff } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation, useNavigate } from 'react-router'
import { type Message } from './i18n'
import { readForm, useAction, validLogin, validPassword } from './forms'
import { authApi, csrfToken } from './shared/api/client'
import { queryKeys } from './shared/api/query-keys'
import { readSession, setSession, useSession } from './session'
import { Button, Input, StatusPanel } from './ui'
import cat from './assets/cat.svg'

const fields = { login: 'loginRules', password: 'passwordRules', password_confirmation: 'mismatch' } as const

function Password({ name, label, error, hint, autoComplete, reveal = false }: {
  name: string; label: string; error?: string; hint?: string; autoComplete: string; reveal?: boolean
}) {
  const { t } = useTranslation()
  const [visible, setVisible] = useState(false)
  return <div className={reveal ? 'password reveal' : 'password'}>
    <Input label={label} name={name} type={visible ? 'text' : 'password'}
      autoComplete={autoComplete} error={error} hint={hint} required />
    {reveal && <Button className="icon-button" aria-label={t(visible ? 'hidePassword' : 'showPassword')}
      onClick={() => setVisible(value => !value)}>
      {visible ? <EyeOff aria-hidden /> : <Eye aria-hidden />}
    </Button>}
  </div>
}

export function AuthForm({ register = false, passwordChanged, onLogin }: {
  register?: boolean; passwordChanged?: boolean; onLogin?: () => void
}) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const location = useLocation()
  const client = useQueryClient()
  const action = useAction({ fields: { ...fields, ...(!register && { password: 'required' }) } })
  const notice: Message | undefined = location.state?.notice === 'registered' ? 'registered'
    : passwordChanged ? 'passwordChanged' : undefined

  function submit(event: FormEvent<HTMLFormElement>) {
    const get = readForm(event)
    const login = get('login')
    const password = get('password')
    const password_confirmation = get('password_confirmation')
    const errors: Record<string, Message> = {}
    if (!validLogin(login)) errors.login = 'loginRules'
    if (register && !validPassword(password)) errors.password = 'passwordRules'
    if (!register && (!password || password.length > 30)) errors.password = 'invalidForm'
    if (register && password !== password_confirmation) errors.password_confirmation = 'mismatch'
    if (Object.keys(errors).length) return action.reportFields(errors)
    void action.run(async () => {
      if (register) {
        await authApi.register({ login, password, password_confirmation })
        navigate('/login', { replace: true, state: { notice: 'registered' } })
      } else {
        await authApi.login({ login, password })
        onLogin?.()
        await client.cancelQueries({ queryKey: queryKeys.me })
        // A successful login replaces the anonymous CSRF cookie with a session-bound token.
        // Every later write obtains its own fresh token.
        try {
          await csrfToken()
        } finally {
          const session = await readSession()
          setSession(client, session)
        }
      }
    })
  }

  return <section className="form-card guest-form">
    <div className="auth-brand"><img src={cat} alt="" />Dormeow</div>
    <h1>{t(register ? 'register' : 'login')}</h1>
    {!register && notice && <p role="status">{t(notice)}</p>}
    <form noValidate onSubmit={submit} className="stack">
      <fieldset disabled={action.loading} className="stack">
        <Input name="login" label={t('username')} autoComplete="username" required
          hint={register ? t('loginRules') : undefined} error={action.fieldErrors.login && t(action.fieldErrors.login)} />
        <Password name="password" label={t('password')} reveal
          autoComplete={register ? 'new-password' : 'current-password'}
          hint={register ? t('passwordRules') : undefined}
          error={action.fieldErrors.password && t(action.fieldErrors.password)} />
        {register && <>
          <Password name="password_confirmation" label={t('confirmation')} autoComplete="new-password"
            error={action.fieldErrors.password_confirmation && t(action.fieldErrors.password_confirmation)} />
        </>}
        {action.error && <p role="alert">{t(action.error)}</p>}
        <Button type="submit" loading={action.loading}>{t(register ? 'signUp' : 'signIn')}</Button>
      </fieldset>
    </form>
    <Link to={register ? '/login' : '/register'}>{t(register ? 'signIn' : 'signUp')}</Link>
  </section>
}

export function Logout() {
  const { t } = useTranslation()
  const client = useQueryClient()
  const action = useAction({ protectedAction: true })
  return <div className="stack">
    <Button className="secondary" loading={action.loading} onClick={() => void action.run(async () => {
      await authApi.logout()
      await client.cancelQueries({ queryKey: queryKeys.me })
      setSession(client, null)
    })}>{t('logout')}</Button>
    {action.error && <p role="alert">{t(action.error)}</p>}
  </div>
}

export function Pending() {
  const { t } = useTranslation()
  const session = useSession()
  return <div className="form-card">
    <h1>{t('pending')}</h1>
    <StatusPanel title={t('pendingStatus')}>
      <Button onClick={() => void session.refetch()} loading={session.isFetching}>{t('checkStatus')}</Button>
      <Logout />
    </StatusPanel>
  </div>
}

export function PasswordSettings({ onChanged }: { onChanged: () => void }) {
  const { t } = useTranslation()
  const client = useQueryClient()
  const action = useAction({
    protectedAction: true, credentialsField: 'old_password',
    fields: { old_password: 'required', new_password: 'passwordRules', password_confirmation: 'mismatch' },
  })

  function submit(event: FormEvent<HTMLFormElement>) {
    const get = readForm(event)
    const old_password = get('old_password')
    const new_password = get('new_password')
    const password_confirmation = get('password_confirmation')
    const errors: Record<string, Message> = {}
    if (!old_password) errors.old_password = 'required'
    if (!validPassword(new_password)) errors.new_password = 'passwordRules'
    if (new_password !== password_confirmation) errors.password_confirmation = 'mismatch'
    if (Object.keys(errors).length) return action.reportFields(errors)
    void action.run(async () => {
      await authApi.changePassword({ old_password, new_password, password_confirmation })
      await client.cancelQueries({ queryKey: queryKeys.me })
      onChanged()
      setSession(client, null)
    })
  }

  return <section className="form-card">
    <h1>{t('changePassword')}</h1>
    <form onSubmit={submit} noValidate>
      <fieldset disabled={action.loading} className="stack">
        <Password name="old_password" label={t('oldPassword')} autoComplete="current-password" reveal
          error={action.fieldErrors.old_password && t(action.fieldErrors.old_password)} />
        <Password name="new_password" label={t('newPassword')} autoComplete="new-password" hint={t('passwordRules')}
          error={action.fieldErrors.new_password && t(action.fieldErrors.new_password)} />
        <Password name="password_confirmation" label={t('confirmation')} autoComplete="new-password"
          error={action.fieldErrors.password_confirmation && t(action.fieldErrors.password_confirmation)} />
        {action.error && <p role="alert">{t(action.error)}</p>}
        <Button loading={action.loading} type="submit">{t('save')}</Button>
      </fieldset>
    </form>
    <Link to="/settings">{t('cancel')}</Link>
  </section>
}
