import { useId, useState, type FormEvent } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ChevronRight } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation, useNavigate, useParams, useSearchParams } from 'react-router'
import type { Message } from '../i18n'
import { Avatar } from '../profiles'
import { apiGet } from '../shared/api/client'
import { queryKeys } from '../shared/api/query-keys'
import { Button, ConfirmDialog, EmptyState, ErrorState, Input, Skeleton } from '../ui'
import { Balance, CommandFeedback, FinanceError, useCommand } from './controls'
import { debtAmount, isUuid, rubles, type Operation, type Pair } from './model'
import { useHistory, usePair, usePairs } from './queries'
import { useFinance } from './state'

export function FinanceList() {
  const { t } = useTranslation()
  const { finance } = useFinance()
  const list = usePairs()
  const pairs = list.data?.pages.flatMap(page => page.items)
  return <div className="stack">
    <h1>{t('finance')}</h1>
    <Link className="button finance-action" to="/finance/new">{t('newDebt')}</Link>
    {list.isPending && <Skeleton />}
    {list.isError && <FinanceError error={list.error} loading={list.isFetching}
      retry={() => void (list.isFetchNextPageError ? list.fetchNextPage() : list.refetch())} />}
    {list.isSuccess && (!pairs?.length ? <EmptyState title={t('noPairs')}><Link to="/people">{t('people')}</Link></EmptyState>
      : <ul className="people-list finance-pairs">
        {pairs.map(pair => <li key={pair.id}>
          {finance.versions.accepts(pair) ? <Link className="person-link" to={'/finance/' + pair.id}>
            <Avatar avatarKey={pair.counterparty.avatar_key} name={pair.counterparty.display_name} />
            <div className="pair-label"><strong>{pair.counterparty.display_name}</strong><Balance pair={pair} /></div>
            <ChevronRight aria-hidden />
          </Link> : <Skeleton />}
        </li>)}
      </ul>)}
    {list.hasNextPage && !list.isError && <Button className="secondary finance-action" loading={list.isFetching}
      onClick={() => void list.fetchNextPage()}>{t('more')}</Button>}
  </div>
}

function OperationCard({ operation, pair, onCancel, disabled }: {
  operation: Operation; pair: Pair; onCancel: () => void; disabled: boolean
}) {
  const { t, i18n } = useTranslation()
  const { finance } = useFinance()
  const name = (id: string) => id === finance.me.id ? t('you') : pair.counterparty.display_name
  const date = new Intl.DateTimeFormat(i18n.language, {
    timeZone: 'Europe/Moscow', dateStyle: 'medium', timeStyle: 'short',
  }).format(new Date(operation.created_at))

  return <li className="panel operation-card">
    <div className="operation-title">
      <h3>{t(operation.operation_type === 'DEBT' ? 'operationDebt' : 'operationSettlement')}</h3>
      <strong>{rubles(operation.amount, i18n.language, true)}</strong>
    </div>
    <dl>
      <div><dt>{t('debtor')}</dt><dd>{name(operation.debtor_id)}</dd></div>
      <div><dt>{t('creditor')}</dt><dd>{name(operation.creditor_id)}</dd></div>
    </dl>
    {operation.reason && <p>{operation.reason}</p>}
    <div className="operation-meta">
      <time dateTime={operation.created_at}>{date}</time>
      <span>{t(operation.status === 'ACTIVE' ? 'operationActive' : 'operationSettled')}</span>
    </div>
    {operation.can_cancel && <Button className="secondary" disabled={disabled} onClick={onCancel}>{t('cancelOperation')}</Button>}
  </li>
}

function PairHistory({ pairId }: { pairId: string }) {
  const { t, i18n } = useTranslation()
  const { finance } = useFinance()
  const { history, resetting } = useHistory(pairId)
  const location = useLocation()
  const [selected, setSelected] = useState<string>()
  const [cancelled, setCancelled] = useState(false)
  const action = useCommand('cancel:' + pairId, () => setCancelled(true))
  const first = history.data?.pages[0]
  const stale = first && !finance.versions.accepts(first.pair)
  const shown = history.isSuccess && !history.isRefetching && !stale ? first?.pair : undefined
  const operations = shown ? history.data?.pages.flatMap(page => page.items) ?? [] : []
  const target = operations.find(item => item.id === selected && item.can_cancel)
  const retry = () => void history.refetch()
  const receipt = location.state?.financeReceipt

  return <div className="stack">
    <Link className="finance-action" to="/finance">{t('finance')}</Link>
    <h1>{shown?.counterparty.display_name ?? t('pair')}</h1>
    {(cancelled || receipt === 'debtCreated' || receipt === 'settlementDone') &&
      <p className="finance-notice" role="status">{t(cancelled ? 'operationCancelled' : receipt)}</p>}
    <CommandFeedback action={action} />
    {(history.isPending || history.isRefetching || resetting || (stale && !history.isError)) && <Skeleton />}
    {history.isError && !resetting && <FinanceError error={history.error} loading={history.isFetching} retry={retry} />}
    {shown && <>
      <div className="panel pair-summary">
        <Avatar avatarKey={shown.counterparty.avatar_key} name={shown.counterparty.display_name} />
        <Balance pair={shown} />
        {BigInt(shown.balance) === 0n
          ? <Button disabled>{t('settle')}</Button>
          : <Link className="button" to={'/finance/' + pairId + '/settle'}>{t('settle')}</Link>}
      </div>
      <h2>{t('operationHistory')}</h2>
      {operations.length ? <ul className="people-list">{operations.map(operation =>
        <OperationCard key={operation.id} operation={operation} pair={shown}
          disabled={!!action.intent} onCancel={() => { action.clear(); setSelected(operation.id) }} />,
      )}</ul> : <EmptyState title={t('noOperations')} />}
      {history.hasNextPage && <Button className="secondary finance-action" loading={history.isFetching}
        onClick={() => void history.fetchNextPage()}>{t('more')}</Button>}
    </>}
    <ConfirmDialog open={!!target} title={t('confirmCancelOperation')} action={t('cancelOperation')}
      dismiss={t('back')} onClose={() => setSelected(undefined)} onConfirm={() => {
        setSelected(undefined)
        if (target) void action.send({ kind: 'cancel', operationId: target.id })
      }}>
      {target && <p className="confirmation-amount">{rubles(target.amount, i18n.language, true)}</p>}
    </ConfirmDialog>
  </div>
}

export function HistoryScreen() {
  const { pairId = '' } = useParams()
  return isUuid(pairId) ? <PairHistory pairId={pairId.toLowerCase()} key={pairId} /> : <MissingPair />
}

function MissingPair() {
  const { t } = useTranslation()
  return <ErrorState title={t('financeMissing')}><Link to="/finance">{t('back')}</Link></ErrorState>
}

export function NewDebt() {
  const { t } = useTranslation()
  const { finance } = useFinance()
  const [search] = useSearchParams()
  const navigate = useNavigate()
  const [selected, setSelected] = useState(search.get('counterpartyId') ?? '')
  const [errors, setErrors] = useState<Record<string, Message>>({})
  const selectId = useId()
  const reasonId = useId()
  const action = useCommand('debt', receipt => navigate('/finance/' + receipt.pair_id, {
    replace: true, state: { financeReceipt: 'debtCreated' },
  }))
  const users = useQuery({ queryKey: queryKeys.users, queryFn: ({ signal }) => apiGet('/api/v1/users', { signal }) })
  const neighbors = users.data?.filter(user => user.id !== finance.me.id) ?? []
  const counterparty = neighbors.find(user => user.id === selected)

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const amount = debtAmount(String(data.get('amount') ?? ''))
    const reason = String(data.get('reason') ?? '').trim()
    const direction = data.get('direction')
    const errors: Record<string, Message> = {}
    if (!counterparty) errors.counterparty = 'chooseCounterparty'
    if (amount === undefined) errors.amount = 'amountInvalid'
    if ([...reason].length > 255) errors.reason = 'reasonInvalid'
    setErrors(errors)
    action.clear()
    if (!counterparty || amount === undefined || errors.reason || (direction !== 'I_OWE' && direction !== 'OWED_TO_ME')) return
    void action.send({ kind: 'debt', body: { counterparty_id: counterparty.id, direction, amount, ...(reason && { reason }) } })
  }

  return <div className="form-card">
    <h1>{t('newDebt')}</h1>
    {users.isPending && <Skeleton />}
    {users.isError && <FinanceError error={users.error} retry={() => void users.refetch()} loading={users.isFetching} />}
    <form onSubmit={submit} noValidate>
      <fieldset className="stack" disabled={!!action.intent || !users.isSuccess}>
        <div className="field">
          <label htmlFor={selectId}>{t('counterparty')}</label>
          <select id={selectId} value={counterparty?.id ?? ''} onChange={event => setSelected(event.target.value)}
            aria-invalid={!!errors.counterparty} aria-describedby={errors.counterparty ? selectId + '-error' : undefined} required>
            <option value="">{t('chooseCounterparty')}</option>
            {neighbors.map(user => <option value={user.id} key={user.id}>{user.display_name}</option>)}
          </select>
          {errors.counterparty && <small id={selectId + '-error'} role="alert">{t(errors.counterparty)}</small>}
        </div>
        <fieldset className="direction-options">
          <legend>{t('direction')}</legend>
          <label><input type="radio" name="direction" value="I_OWE" defaultChecked />{t('iOwe')}</label>
          <label><input type="radio" name="direction" value="OWED_TO_ME" />{t('owedToMe')}</label>
        </fieldset>
        <Input label={t('amount')} name="amount" inputMode="numeric" required
          error={errors.amount && t(errors.amount)} />
        <div className="field">
          <label htmlFor={reasonId}>{t('reason')}</label>
          <textarea id={reasonId} name="reason" rows={3} aria-invalid={!!errors.reason}
            aria-describedby={errors.reason ? reasonId + '-error' : undefined} />
          {errors.reason && <small id={reasonId + '-error'} role="alert">{t(errors.reason)}</small>}
        </div>
        <Button type="submit" loading={action.intent?.busy}>{t('newDebt')}</Button>
      </fieldset>
    </form>
    <CommandFeedback action={action} />
    <Link to="/finance">{t('back')}</Link>
  </div>
}

function Settlement({ pairId }: { pairId: string }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { finance } = useFinance()
  const query = usePair(pairId)
  const [reviewed, setReviewed] = useState<Pair>()
  const [reviewing, setReviewing] = useState(false)
  const action = useCommand('settle:' + pairId, receipt => navigate('/finance/' + receipt.pair_id, {
    replace: true, state: { financeReceipt: 'settlementDone' },
  }))
  const current = query.isSuccess && finance.versions.accepts(query.data) ? query.data : undefined
  const canConfirm = !!reviewed && !!current && !action.intent && !query.isFetching &&
    reviewed.version === current.version && reviewed.balance === current.balance && BigInt(current.balance) !== 0n

  return <div className="form-card">
    <h1>{t('settle')}</h1>
    {(query.isPending || (!current && query.isFetching)) && <Skeleton />}
    {query.isError && <FinanceError error={query.error} retry={() => void query.refetch()} loading={query.isFetching} />}
    {current && <>
      <div className="panel">
        <h2>{current.counterparty.display_name}</h2>
        <Balance pair={current} absolute />
      </div>
      <Button aria-busy={reviewing} disabled={!!action.intent || BigInt(current.balance) === 0n}
        onClick={async () => {
          if (reviewing || query.isFetching) return
          action.clear()
          setReviewing(true)
          try {
            const latest = await query.refetch()
            if (latest.isSuccess && finance.versions.accepts(latest.data) && BigInt(latest.data.balance) !== 0n) {
              setReviewed(latest.data)
            }
          } finally {
            setReviewing(false)
          }
        }}>{t('confirmSettlement')}</Button>
    </>}
    <CommandFeedback action={action} />
    <Link to={'/finance/' + pairId}>{t('back')}</Link>
    <ConfirmDialog open={canConfirm} title={t('confirmSettlement')} action={t('settle')} dismiss={t('back')}
      onClose={() => setReviewed(undefined)} onConfirm={() => {
        setReviewed(undefined)
        if (canConfirm && reviewed) void action.send({
          kind: 'settle', pairId, body: { expected_version: reviewed.version, expected_balance: reviewed.balance },
        })
      }}>
      {reviewed && <div className="confirmation-amount"><Balance pair={reviewed} absolute /></div>}
    </ConfirmDialog>
  </div>
}

export function SettlementScreen() {
  const { pairId = '' } = useParams()
  return isUuid(pairId) ? <Settlement pairId={pairId.toLowerCase()} key={pairId} /> : <MissingPair />
}
