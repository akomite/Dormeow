import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, Outlet } from 'react-router'
import type { Message } from '../i18n'
import { ApiError, type FinanceInput } from '../shared/api/client'
import { errorMessage } from '../shared/api/errors'
import { Button, ErrorState } from '../ui'
import { direction, rubles, StaleSnapshot, type Pair, type Receipt } from './model'
import { useFinance, useIntent } from './state'

export function FinanceLayout() {
  const { connection } = useFinance()
  const { t } = useTranslation()
  return <section className="finance-screen">
    <p className="connection" role="status">{t(connection)}</p>
    <Outlet />
  </section>
}

export function Balance({ pair, absolute = false }: { pair: Pair; absolute?: boolean }) {
  const { t, i18n } = useTranslation()
  const meaning = direction(pair.balance)
  return <div className="balance-value" data-direction={meaning}>
    <span>{t(meaning)}</span>
    <strong>{rubles(pair.balance, i18n.language, absolute)}</strong>
  </div>
}

export function FinanceError({ error, retry, loading = false }: { error: unknown; retry: () => void; loading?: boolean }) {
  const { t } = useTranslation()
  if (error instanceof ApiError && error.status === 404) {
    return <ErrorState title={t('financeMissing')}><Link to="/finance">{t('back')}</Link></ErrorState>
  }
  return <ErrorState title={t(error instanceof StaleSnapshot ? 'financeStateChanged' : errorMessage(error))}>
    <Button onClick={retry} loading={loading}>{t('retry')}</Button>
  </ErrorState>
}

export function useCommand(slot: string, onSuccess: (receipt: Receipt) => void) {
  const { finance } = useFinance()
  const intent = useIntent(slot)
  const [error, setError] = useState<Message>()
  const alive = useRef(true)
  useEffect(() => {
    alive.current = true
    return () => { alive.current = false }
  }, [])

  async function send(input?: FinanceInput) {
    setError(undefined)
    try {
      const receipt = await finance.send(slot, input)
      if (receipt && alive.current) onSuccess(receipt)
    } catch (error) {
      if (alive.current) setError(errorMessage(error))
    }
  }
  return { send, intent, error, clear: () => setError(undefined) }
}

export function CommandFeedback({ action }: { action: ReturnType<typeof useCommand> }) {
  const { t, i18n } = useTranslation()
  const input = action.intent?.input
  return <div className="stack">
    {action.error && <p role="alert">{t(action.error)}</p>}
    {action.intent?.uncertain && <>
      <p role="status">{t('commandUncertain')}</p>
      {input?.kind === 'debt' && <p>
        {t(input.body.direction === 'I_OWE' ? 'iOwe' : 'owedToMe')}{' '}
        {rubles(String(input.body.amount), i18n.language)}
      </p>}
      {input?.kind === 'settle' && <p>
        {t(direction(input.body.expected_balance))}{' '}
        {rubles(input.body.expected_balance, i18n.language, true)}
      </p>}
      <Button loading={action.intent.busy} onClick={() => void action.send()}>{t('repeatCommand')}</Button>
    </>}
  </div>
}
