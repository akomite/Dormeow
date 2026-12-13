import { useEffect, useId, useRef, useState, type FormEvent } from 'react'
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { Quote as QuoteIcon } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation, useNavigate, useParams } from 'react-router'
import { readForm, useAction } from '../forms'
import { ApiError, apiGet, csrfToken, quoteWrite } from '../shared/api/client'
import { errorMessage } from '../shared/api/errors'
import { queryKeys } from '../shared/api/query-keys'
import type { components } from '../shared/api/schema'
import { readSession, setSession, useSession, type Me } from '../session'
import { Button, ConfirmDialog, EmptyState, ErrorState, Skeleton } from '../ui'

type Quote = components['schemas']['Quote']
const quoteLimit = 30
const maxLength = 1000

function sessionId(me?: Me | null) {
  return me ? me.id + '|' + me.session_expires_at : undefined
}

function useQuoteRequest() {
  const queryClient = useQueryClient()
  return async function change<T>(write: (token: string) => Promise<T>, quoteId: (result: T) => string) {
    const activeSession = queryClient.getQueryData<Me | null>(queryKeys.me)
    const expected = sessionId(activeSession)
    const isCurrent = () => {
      const me = queryClient.getQueryData<Me | null>(queryKeys.me)
      return !!expected && me?.status === 'ACTIVE' && me.profile_completed && sessionId(me) === expected
    }
    try {
      const csrf = await csrfToken()
      const current = await readSession()
      if (!isCurrent()) return
      if (sessionId(current) !== expected || current?.status !== 'ACTIVE' || !current.profile_completed) {
        await queryClient.cancelQueries({ queryKey: queryKeys.me })
        if (isCurrent()) setSession(queryClient, current)
        return
      }
      const result = await write(csrf)
      if (!isCurrent()) return
      const id = quoteId(result)
      // Reset instead of leaving stale pages visible while the server is reread.
      void queryClient.resetQueries({ queryKey: ['quotes', 'list'] })
      void queryClient.resetQueries({ queryKey: queryKeys.daily })
      void queryClient.resetQueries({ queryKey: queryKeys.quote(id) })
      return { result }
    } catch (error) {
      if (isCurrent()) throw error
    }
  }
}

function QuoteError({ error, retry, loading }: { error: unknown; retry?: () => void; loading?: boolean }) {
  const { t } = useTranslation()
  const inaccessible = error instanceof ApiError && [403, 404].includes(error.status)
  return <ErrorState title={t(inaccessible ? 'quoteMissing' : errorMessage(error))}>
    {retry && !inaccessible && <Button onClick={retry} loading={loading}>{t('retry')}</Button>}
    {inaccessible && <Link to="/quotes">{t('openQuotes')}</Link>}
  </ErrorState>
}

function QuoteBody({ quote }: { quote: Quote }) {
  const { t, i18n } = useTranslation()
  const date = new Intl.DateTimeFormat(i18n.language, {
    dateStyle: 'medium', timeStyle: 'short', timeZone: 'Europe/Moscow',
  }).format(new Date(quote.created_at))
  return <>
    <blockquote className="quote-text">{quote.text}</blockquote>
    <dl className="quote-credits">
      <div><dt>{t('quoteAuthor')}</dt><dd>{quote.author.display_name}</dd></div>
      <div><dt>{t('quoteCreator')}</dt><dd>{quote.creator.display_name}</dd></div>
    </dl>
    <div className="quote-meta">
      <time dateTime={quote.created_at}>{date}</time>
      {quote.updated_at !== null && <span>{t('quoteEdited')}</span>}
    </div>
  </>
}

export function DailyQuote() {
  const { t } = useTranslation()
  const daily = useQuery({ queryKey: queryKeys.daily, queryFn: ({ signal }) => apiGet('/api/v1/quotes/daily', { signal }) })
  return <section className="panel daily">
    <h2>{t('daily')}</h2>
    <QuoteIcon className="panel-icon" aria-hidden />
    {daily.isPending && <Skeleton />}
    {daily.isError && <QuoteError error={daily.error} retry={() => void daily.refetch()} loading={daily.isFetching} />}
    {daily.isSuccess && (daily.data.quote ? <QuoteBody quote={daily.data.quote} /> : <p>{t('dailyEmpty')}</p>)}
    <Link to="/quotes">{t('openQuotes')}</Link>
  </section>
}

export function QuoteList({ authorId }: { authorId?: string }) {
  const { t } = useTranslation()
  const request = useQuoteRequest()
  const location = useLocation()
  const [selected, setSelected] = useState<Quote>()
  const [deleted, setDeleted] = useState(false)
  const list = useRef<HTMLElement>(null)
  const removal = useAction({ protectedAction: true })
  const archive = useInfiniteQuery({
    queryKey: queryKeys.quotes(authorId),
    initialPageParam: null as string | null,
    queryFn: ({ signal, pageParam }) => apiGet('/api/v1/quotes', {
      query: { author_id: authorId, limit: quoteLimit, cursor: pageParam ?? undefined }, signal,
    }),
    getNextPageParam: page => page.next_cursor,
  })
  const items = archive.data?.pages.flatMap(page => page.items) ?? []
  const receipt = !authorId ? location.state?.quoteReceipt : undefined
  const notice = receipt?.status === 'quoteCreated' || receipt?.status === 'quoteSaved' ? receipt.status : undefined

  useEffect(() => {
    if (deleted) list.current?.focus()
  }, [deleted])

  return <section className="stack quote-list" ref={list} tabIndex={-1} aria-label={t(authorId ? 'userQuotes' : 'quotes')}>
    {authorId ? <h2>{t('userQuotes')}</h2> : <h1>{t('quotes')}</h1>}
    {!authorId && <Link className="button quote-action" to="/quotes/new">{t('newQuote')}</Link>}
    <p role="status" className="quote-feedback">{deleted ? t('quoteDeleted') : notice ? t(notice) : ''}</p>
    {archive.isPending && <Skeleton />}
    {archive.isError && <QuoteError error={archive.error} loading={archive.isFetching}
      retry={() => void (archive.isFetchNextPageError ? archive.fetchNextPage() : archive.refetch())} />}
    {archive.isSuccess && (!items.length ? <EmptyState title={t('noQuotes')} /> : <ul className="people-list">
      {items.map(quote => <li className={'panel quote-card' + (notice && receipt.id === quote.id ? ' quote-receipt' : '')}
        key={quote.id} id={'quote-' + quote.id}>
        {quote.is_daily && <strong className="quote-daily">{t('daily')}</strong>}
        <QuoteBody quote={quote} />
        {(quote.can_edit || quote.can_delete) && <div className="actions">
          {quote.can_edit && <Link className="button secondary" to={'/quotes/' + quote.id + '/edit'}>{t('editQuote')}</Link>}
          {quote.can_delete && <Button className="secondary" onClick={() => {
            removal.reportFields({})
            setDeleted(false)
            setSelected(quote)
          }}>{t('deleteQuote')}</Button>}
        </div>}
      </li>)}
    </ul>)}
    {archive.hasNextPage && !archive.isError && <Button className="secondary quote-action" loading={archive.isFetching}
      onClick={() => void archive.fetchNextPage()}>{t('more')}</Button>}
    <ConfirmDialog open={!!selected} title={t('deleteQuoteTitle')} action={t('deleteQuote')}
      loading={removal.loading} onClose={() => setSelected(undefined)} onConfirm={() => {
        if (!selected?.can_delete) return
        void removal.run(async () => {
          const response = await request(token => quoteWrite({ method: 'DELETE', id: selected.id }, token), () => selected.id)
          if (!response) return
          setSelected(undefined)
          setDeleted(true)
        })
      }}>
      {removal.error && <p role="alert" className="quote-error">{t(removal.error)}</p>}
    </ConfirmDialog>
  </section>
}

function QuoteForm({ quote }: { quote?: Quote }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const request = useQuoteRequest()
  const { data: me } = useSession()
  const users = useQuery({
    queryKey: queryKeys.users, enabled: !quote,
    queryFn: ({ signal }) => apiGet('/api/v1/users', { signal }),
  })
  const authorId = useId()
  const textId = useId()
  const [text, setText] = useState(quote?.text ?? '')
  const [author, setAuthor] = useState(me?.id ?? '')
  const [uncertain, setUncertain] = useState(false)
  const mounted = useRef(true)
  const action = useAction({ protectedAction: true, fields: { text: 'quoteInvalid', author_id: 'chooseAuthor' } })
  const count = [...text].length

  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false }
  }, [])

  function submit(event: FormEvent<HTMLFormElement>) {
    const get = readForm(event)
    if (uncertain) return
    const author = get('author_id')
    const validText = count <= maxLength && !!text.trim() && !text.includes('\0')
    const validAuthor = !!quote || users.data?.some(user => user.id === author)
    if (!validText || !validAuthor) {
      action.reportFields({ ...(!validText && { text: 'quoteInvalid' }), ...(!validAuthor && { author_id: 'chooseAuthor' }) })
      return
    }
    void action.run(async () => {
      const response = await request(async token => {
        if (quote) return quoteWrite({ method: 'PATCH', id: quote.id, data: { text } }, token)
        try {
          return await quoteWrite({ method: 'POST', data: { author_id: author, text } }, token)
        } catch (error) {
          if (mounted.current && (!(error instanceof ApiError) || error.status >= 500 || error.status === 408)) setUncertain(true)
          throw error
        }
      }, value => value.id)
      if (response && mounted.current) navigate('/quotes', {
        replace: true, state: { quoteReceipt: { id: response.result.id, status: quote ? 'quoteSaved' : 'quoteCreated' } },
      })
    })
  }

  return <section className="form-card quote-form">
    <h1>{t(quote ? 'editQuote' : 'newQuote')}</h1>
    {!quote && users.isPending && <Skeleton />}
    {!quote && users.isError && <QuoteError error={users.error} retry={() => void users.refetch()} loading={users.isFetching} />}
    <form noValidate onSubmit={submit}>
      <fieldset className="stack" disabled={action.loading || uncertain || (!quote && !users.isSuccess)}>
        {quote ? <dl className="quote-credits"><div><dt>{t('quoteAuthor')}</dt><dd>{quote.author.display_name}</dd></div></dl>
          : <div className="field">
            <label htmlFor={authorId}>{t('quoteAuthor')}</label>
            <select id={authorId} name="author_id" value={users.data?.some(user => user.id === author) ? author : ''}
              onChange={event => setAuthor(event.target.value)} required
              aria-invalid={action.fieldErrors.author_id ? true : undefined}
              aria-describedby={action.fieldErrors.author_id ? authorId + '-error' : undefined}>
              <option value="">{t('chooseAuthor')}</option>
              {users.data?.map(user => <option value={user.id} key={user.id}>{user.display_name}</option>)}
            </select>
            {action.fieldErrors.author_id && <small id={authorId + '-error'} role="alert">{t(action.fieldErrors.author_id)}</small>}
          </div>}
        <div className="field">
          <label htmlFor={textId}>{t('quoteText')}</label>
          <textarea id={textId} name="text" rows={6} value={text} required
            aria-invalid={action.fieldErrors.text ? true : undefined}
            aria-describedby={textId + '-count' + (action.fieldErrors.text ? ' ' + textId + '-error' : '')}
            onChange={event => setText(event.target.value)} />
          <small id={textId + '-count'}>{t('quoteLength', { count })}</small>
          {action.fieldErrors.text && <small id={textId + '-error'} role="alert">{t(action.fieldErrors.text)}</small>}
        </div>
        {action.error && <p role="alert">{t(uncertain ? 'quoteUncertain' : action.error)}</p>}
        <Button loading={action.loading} type="submit">{t(quote ? 'save' : 'newQuote')}</Button>
      </fieldset>
    </form>
    <Link to="/quotes">{t('back')}</Link>
  </section>
}

export function NewQuote() {
  return <QuoteForm />
}

function EditQuoteResource({ id }: { id: string }) {
  const { t } = useTranslation()
  const quote = useQuery({
    queryKey: queryKeys.quote(id), queryFn: ({ signal }) => apiGet('/api/v1/quotes/{quote_id}', { path: { quote_id: id }, signal }),
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  })
  if (quote.isPending || quote.isFetching) return <Skeleton />
  if (quote.isError) return <QuoteError error={quote.error} retry={() => void quote.refetch()} />
  if (!quote.data.can_edit) return <ErrorState title={t('forbidden')}><Link to="/quotes">{t('back')}</Link></ErrorState>
  return <QuoteForm quote={quote.data} />
}

export function EditQuote() {
  const { quoteId = '' } = useParams()
  return <EditQuoteResource id={quoteId} key={quoteId} />
}
