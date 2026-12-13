import { useEffect } from 'react'
import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { ApiError, apiGet } from '../shared/api/client'
import { queryKeys } from '../shared/api/query-keys'
import { StaleSnapshot } from './model'
import { useFinance } from './state'

const retries = (count: number, error: Error) => error instanceof StaleSnapshot && count < 2

export function usePairs() {
  const { finance } = useFinance()
  return useInfiniteQuery({
    queryKey: finance.key(queryKeys.pairs()),
    initialPageParam: null as string | null,
    queryFn: async ({ pageParam, signal }) => {
      const result = await apiGet('/api/v1/finance/pairs', { query: { limit: 30, cursor: pageParam ?? undefined }, signal })
      finance.versions.read(result.items, signal)
      return result
    },
    getNextPageParam: page => page.next_cursor,
    retry: retries,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  })
}

export function usePair(pairId: string) {
  const { finance } = useFinance()
  return useQuery({
    queryKey: finance.key(queryKeys.pair(pairId)),
    queryFn: async ({ signal }) => {
      const pair = await apiGet('/api/v1/finance/pairs/{pair_id}', { path: { pair_id: pairId }, signal })
      finance.versions.read([pair], signal)
      return pair
    },
    retry: retries,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  })
}

export function useHistory(pairId: string) {
  const { finance } = useFinance()
  const key = finance.key(queryKeys.operations(pairId, 'current'))
  const history = useInfiniteQuery({
    queryKey: key,
    initialPageParam: null as { cursor: string; version: string } | null,
    queryFn: async ({ pageParam, signal }) => {
      const result = await apiGet('/api/v1/finance/pairs/{pair_id}/operations', {
        path: { pair_id: pairId }, query: { limit: 30, cursor: pageParam?.cursor }, signal,
      })
      finance.versions.read([result.pair], signal)
      if (pageParam && result.pair.version !== pageParam.version) throw new ApiError(409)
      return result
    },
    getNextPageParam: page => page.next_cursor ? { cursor: page.next_cursor, version: page.pair.version } : null,
    retry: retries,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  })
  const staleCursor = history.error instanceof ApiError && history.error.status === 409
  const reset = staleCursor && !!history.data
  useEffect(() => {
    if (reset) finance.synchronize(pairId)
  }, [reset, finance, pairId])
  return { history, resetting: reset }
}
