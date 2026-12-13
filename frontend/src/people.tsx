import { useState } from 'react'
import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { ChevronRight } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { Avatar } from './profiles'
import { apiGet } from './shared/api/client'
import { errorMessage } from './shared/api/errors'
import { queryKeys } from './shared/api/query-keys'
import type { components } from './shared/api/schema'
import { useSession } from './session'
import { useFinance } from './finance/state'
import { Button, EmptyState, ErrorState, Input, Skeleton } from './ui'

function QueryError({ error, retry, loading }: { error: unknown; retry: () => void; loading: boolean }) {
  const { t } = useTranslation()
  return <ErrorState title={t(errorMessage(error))}>
    <Button onClick={retry} loading={loading}>{t('retry')}</Button>
  </ErrorState>
}

export function People() {
  const { t, i18n } = useTranslation()
  const [search, setSearch] = useState('')
  const users = useQuery({ queryKey: queryKeys.users, queryFn: ({ signal }) => apiGet('/api/v1/users', { signal }) })
  const needle = search.trim().toLocaleLowerCase(i18n.language)
  const visible = users.data?.filter(user => user.display_name.toLocaleLowerCase(i18n.language).includes(needle))
  return <div className="directory">
    <h1>{t('people')}</h1>
    <div className="stack">
      <Input label={t('search')} type="search" value={search} onChange={event => setSearch(event.target.value)} />
      {users.isPending && <Skeleton />}
      {users.isError && <QueryError error={users.error} retry={() => void users.refetch()} loading={users.isFetching} />}
      {users.isSuccess && (visible?.length ? <ul className="people-list">
        {visible.map(user => <li key={user.id}>
          <Link className="person-link" to={'/people/' + encodeURIComponent(user.id)}>
            <Avatar avatarKey={user.avatar_key} name={user.display_name} />
            <strong>{user.display_name}</strong>
            <ChevronRight aria-hidden />
          </Link>
        </li>)}
      </ul> : <EmptyState title={t('noPeople')} />)}
    </div>
  </div>
}

async function findPair(userId: string, signal: AbortSignal) {
  let cursor: string | null = null
  do {
    const page: components['schemas']['PairPage'] = await apiGet('/api/v1/finance/pairs', {
      query: { limit: 30, cursor: cursor ?? undefined }, signal,
    })
    const found = page.items.find(pair => pair.counterparty.id === userId)
    if (found) return found.id
    cursor = page.next_cursor
  } while (cursor)
  return null
}

function PairLink({ userId }: { userId: string }) {
  const { t } = useTranslation()
  const { finance } = useFinance()
  const pair = useQuery({ queryKey: finance.key(queryKeys.counterparty(userId)), queryFn: ({ signal }) => findPair(userId, signal) })
  if (pair.isPending) return <Skeleton />
  if (pair.isError) return <QueryError error={pair.error} retry={() => void pair.refetch()} loading={pair.isFetching} />
  return <Link className="button" to={pair.data
    ? '/finance/' + encodeURIComponent(pair.data)
    : '/finance/new?' + new URLSearchParams({ counterpartyId: userId })}>{t('openPair')}</Link>
}

function UserQuotes({ userId }: { userId: string }) {
  const { t } = useTranslation()
  const quotes = useInfiniteQuery({
    queryKey: queryKeys.quotes(userId),
    initialPageParam: null as string | null,
    queryFn: ({ signal, pageParam }) => apiGet('/api/v1/quotes', {
      query: { author_id: userId, limit: 30, cursor: pageParam ?? undefined }, signal,
    }),
    getNextPageParam: page => page.next_cursor ?? undefined,
  })
  const items = quotes.data?.pages.flatMap(page => page.items)
  return <section className="stack">
    <h2>{t('userQuotes')}</h2>
    {quotes.isPending && <Skeleton />}
    {quotes.isError && <QueryError error={quotes.error} retry={() => void quotes.refetch()} loading={quotes.isFetching} />}
    {quotes.isSuccess && (!items?.length ? <EmptyState title={t('noQuotes')} /> : <ul className="people-list">
      {items.map(quote => <li className="panel" key={quote.id}>
        <blockquote>{quote.text}</blockquote>
      </li>)}
    </ul>)}
    {quotes.hasNextPage && <Button className="secondary" loading={quotes.isFetchingNextPage}
      onClick={() => void quotes.fetchNextPage()}>{t('more')}</Button>}
  </section>
}

function PersonDetail({ userId }: { userId: string }) {
  const { t } = useTranslation()
  const { data: me } = useSession()
  const [copy, setCopy] = useState<'copied' | 'copyFailed'>()
  const profile = useQuery({
    queryKey: queryKeys.user(userId),
    queryFn: ({ signal }) => apiGet('/api/v1/users/{user_id}', { path: { user_id: userId }, signal }),
  })
  if (profile.isPending) return <Skeleton />
  if (profile.isError) return <QueryError error={profile.error} retry={() => void profile.refetch()} loading={profile.isFetching} />
  const user = profile.data
  return <div className="directory stack">
    <Link to="/people">{t('people')}</Link>
    <header className="person-heading">
      <Avatar avatarKey={user.avatar_key} name={user.display_name} />
      <div><h1>{user.display_name}</h1><p>@{user.login}</p></div>
    </header>
    <section className="panel contact-card">
      <dl>
        <div><dt>{t('phone')}</dt><dd><a href={'tel:' + user.phone}>{user.phone}</a></dd></div>
        <div><dt>{t('bank')}</dt><dd>{user.bank_name}</dd></div>
        {user.building && <div><dt>{t('building')}</dt><dd>{user.building}</dd></div>}
        {user.apartment && <div><dt>{t('apartment')}</dt><dd>{user.apartment}</dd></div>}
      </dl>
      <Button className="secondary" onClick={async () => {
        try {
          await navigator.clipboard.writeText(user.phone)
          setCopy('copied')
        } catch {
          setCopy('copyFailed')
        }
      }}>{t('copyPhone')}</Button>
      <p role="status">{copy && t(copy)}</p>
    </section>
    {userId !== me?.id && <PairLink userId={userId} />}
    <UserQuotes userId={userId} />
  </div>
}

export function Person() {
  const { userId } = useParams<{ userId: string }>()
  return userId && <PersonDetail key={userId} userId={userId} />
}
