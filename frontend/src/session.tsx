import { QueryCache, QueryClient, useQuery, useQueryClient } from '@tanstack/react-query'
import { Navigate, Outlet } from 'react-router'
import { useTranslation } from 'react-i18next'
import { ApiError, apiGet, resetCsrfToken } from './shared/api/client'
import { queryKeys } from './shared/api/query-keys'
import type { components } from './shared/api/schema'
import { Button, ErrorState, Skeleton } from './ui'
import { errorMessage } from './shared/api/errors'

export type Me = components['schemas']['Me']
type Access = 'guest' | 'pending' | 'setup' | 'complete'

const redirects = { guest: '/login', pending: '/pending', setup: '/profile/setup', complete: '/' }

function isMe(key: readonly unknown[]) {
  return key.length === 2 && key[0] === 'auth' && key[1] === 'me'
}

export function setSession(client: QueryClient, next: Me | null) {
  const previous = client.getQueryData<Me | null>(queryKeys.me)
  if (previous?.id !== next?.id) resetCsrfToken()
  if (previous?.id !== next?.id || !next || previous?.profile_completed !== next.profile_completed || previous?.status !== next.status) {
    client.removeQueries({ predicate: query => !isMe(query.queryKey) })
  }
  client.setQueryData(queryKeys.me, next)
}

export function createAppQueryClient() {
  const cache = new QueryCache({
    onError(error, query) {
      if (!isMe(query.queryKey) && error instanceof ApiError && error.status === 401) {
        void client.cancelQueries({ queryKey: queryKeys.me })
        setSession(client, null)
      }
      if (!isMe(query.queryKey) && error instanceof ApiError &&
        ['PROFILE_REQUIRED', 'ACCOUNT_PENDING'].includes(error.body?.code ?? '')) {
        void client.invalidateQueries({ queryKey: queryKeys.me })
      }
    },
    onSuccess(data, query) {
      if (!isMe(query.queryKey)) return
      const next = data as Me | null
      if (!next || next.status !== 'ACTIVE' || !next.profile_completed) {
        client.removeQueries({ predicate: item => !isMe(item.queryKey) })
      }
    },
  })
  const client = new QueryClient({ queryCache: cache, defaultOptions: { queries: { retry: false } } })
  return client
}

export async function readSession(signal?: AbortSignal): Promise<Me | null> {
  try {
    return await apiGet('/api/v1/auth/me', { signal })
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) return null
    throw error
  }
}

export function useSession() {
  const client = useQueryClient()
  return useQuery({
    queryKey: queryKeys.me,
    staleTime: 15_000,
    refetchOnWindowFocus: 'always',
    refetchOnReconnect: 'always',
    queryFn: async ({ signal }) => {
      const next = await readSession(signal)
      const previous = client.getQueryData<Me | null>(queryKeys.me)
      if (!signal.aborted && previous?.id !== next?.id) {
        resetCsrfToken()
        client.removeQueries({ predicate: query => !isMe(query.queryKey) })
      }
      return next
    },
  })
}

export function SessionGuard({ allow }: { allow: Access }) {
  const { t } = useTranslation()
  const session = useSession()
  if (session.isPending) return <div className="form-card"><Skeleton /></div>
  if (session.isError) return <ErrorState title={t(errorMessage(session.error))}>
    <Button onClick={() => void session.refetch()} loading={session.isFetching}>{t('retry')}</Button>
  </ErrorState>
  const me = session.data
  const access = !me ? 'guest' : me.status === 'PENDING' ? 'pending' : me.profile_completed ? 'complete' : 'setup'
  return access === allow ? <Outlet /> : <Navigate to={redirects[access]} replace />
}
