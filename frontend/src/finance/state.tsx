import { createContext, useContext, useEffect, useState, useSyncExternalStore, type ReactNode } from 'react'
import { useQueryClient, type QueryClient, type QueryFilters } from '@tanstack/react-query'
import { ApiError, csrfToken, financeWrite, type FinanceInput } from '../shared/api/client'
import { queryKeys } from '../shared/api/query-keys'
import { readSession, setSession, useSession, type Me } from '../session'
import { updateMessage, Versions, type Intent, type Receipt } from './model'

type Connection = 'connecting' | 'connected' | 'offline' | 'blocked'
const finance = { queryKey: ['finance'] }

function filters(pairId?: string): QueryFilters {
  if (!pairId) return finance
  return {
    ...finance,
    predicate: ({ queryKey }) => queryKey[1] === 'pairs' || queryKey[1] === 'counterparty' ||
      (queryKey[2] === pairId && (queryKey[1] === 'pair' || queryKey[1] === 'operations')),
  }
}

const sessionKey = (me: Me | null | undefined) => me ? me.id + '|' + me.session_expires_at : ''

class FinanceState {
  versions = new Versions()
  private intents = new Map<string, Intent>()
  private listeners = new Set<() => void>()
  private controller = new AbortController()

  constructor(readonly client: QueryClient, readonly me: Me) {}

  key<Key extends readonly unknown[]>(key: Key) {
    return [...key, { financeSession: sessionKey(this.me) }] as const
  }

  matchesSession() {
    const current = this.client.getQueryData<Me | null>(queryKeys.me)
    return !this.controller.signal.aborted && current?.status === 'ACTIVE' && current.profile_completed &&
      sessionKey(current) === sessionKey(this.me)
  }

  stop() {
    this.controller.abort()
    this.intents.clear()
    const financeSession = sessionKey(this.me)
    this.client.removeQueries({
      ...finance,
      predicate: ({ queryKey }) => {
        const scope = queryKey.at(-1)
        return typeof scope === 'object' && scope !== null &&
          'financeSession' in scope && scope.financeSession === financeSession
      },
    })
  }

  synchronize(pairId?: string) {
    if (this.matchesSession()) void this.client.resetQueries(filters(pairId))
  }

  signal(pairId: string, version: string) {
    if (this.matchesSession() && this.versions.advance(pairId, version)) this.synchronize(pairId)
  }

  subscribe = (listener: () => void) => {
    this.listeners.add(listener)
    return () => this.listeners.delete(listener)
  }

  getIntent(slot: string) {
    return this.intents.get(slot)
  }

  private setIntent(slot: string, value?: Intent) {
    if (value) this.intents.set(slot, value)
    else this.intents.delete(slot)
    for (const listener of this.listeners) listener()
  }

  async send(slot: string, input?: FinanceInput): Promise<Receipt | undefined> {
    const existing = this.getIntent(slot)
    if (!this.matchesSession() || existing?.busy) return
    const intent = existing ?? (input && { key: crypto.randomUUID(), input, busy: false, uncertain: false })
    if (!intent) return
    this.setIntent(slot, { ...intent, busy: true })
    let posted = false
    try {
      const signal = AbortSignal.any([this.controller.signal, AbortSignal.timeout(15_000)])
      const csrf = await csrfToken(signal)
      const live = await readSession(signal)
      if (!this.matchesSession()) return
      if (!live || live.status !== 'ACTIVE' || !live.profile_completed || sessionKey(live) !== sessionKey(this.me)) {
        await this.client.cancelQueries({ queryKey: queryKeys.me })
        if (this.matchesSession()) setSession(this.client, live)
        return
      }
      signal.throwIfAborted()
      posted = true
      const receipt = await financeWrite(intent.input, intent.key, csrf, signal)
      if (!this.matchesSession()) return
      this.versions.advance(receipt.pair_id, receipt.version)
      this.setIntent(slot)
      this.synchronize(receipt.pair_id)
      return receipt
    } catch (error) {
      if (!this.matchesSession()) return
      const code = error instanceof ApiError ? error.body?.code : undefined
      const definitive = error instanceof ApiError && error.status < 500 && error.status !== 408
      const finalConflict = ['FINANCE_STATE_CHANGED', 'OPERATION_NOT_CANCELLABLE', 'ZERO_BALANCE', 'IDEMPOTENCY_CONFLICT'].includes(code ?? '')
      const uncertain = !finalConflict && (intent.uncertain || (posted && !definitive))
      this.setIntent(slot, uncertain ? { ...intent, busy: false, uncertain } : undefined)
      if (error instanceof ApiError && error.status === 401) {
        await this.client.cancelQueries({ queryKey: queryKeys.me })
        if (this.matchesSession()) setSession(this.client, null)
      }
      if (code === 'ACCOUNT_PENDING' || code === 'PROFILE_REQUIRED') {
        void this.client.invalidateQueries({ queryKey: queryKeys.me })
      }
      if (error instanceof ApiError && (error.status === 404 || error.status === 409)) {
        this.synchronize(intent.input.kind === 'settle' ? intent.input.pairId : undefined)
      }
      throw error
    }
  }
}

const State = createContext<{ finance: FinanceState; connection: Connection } | null>(null)

export function useFinance() {
  const value = useContext(State)
  if (!value) throw new Error('Finance requires a complete session')
  return value
}

export function useIntent(slot: string) {
  const { finance } = useFinance()
  return useSyncExternalStore(finance.subscribe, () => finance.getIntent(slot))
}

function FinanceSession({ me, children }: { me: Me; children: ReactNode }) {
  const client = useQueryClient()
  const [state] = useState(() => new FinanceState(client, me))
  const [connection, setConnection] = useState<Connection>('connecting')
  useEffect(() => {
    let socket: WebSocket | undefined
    let timer: ReturnType<typeof setTimeout> | undefined
    let retryDelay = 500
    let disposed = false
    let blocked = false
    let lastSync = 0

    function sessionIsCurrent() {
      return state.matchesSession() && Date.parse(me.session_expires_at) > Date.now()
    }

    function clearRetry() {
      clearTimeout(timer)
      timer = undefined
    }

    function synchronize() {
      lastSync = Date.now()
      state.synchronize()
    }

    function connect() {
      if (disposed || blocked || !sessionIsCurrent() || !navigator.onLine || socket) return
      setConnection('connecting')
      const url = new URL('/ws/v1/finance', window.location.href)
      url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
      const opened = new WebSocket(url)
      socket = opened
      opened.onopen = () => {
        if (disposed || socket !== opened) return
        retryDelay = 500
        setConnection('connected')
        synchronize()
      }
      opened.onmessage = (event: MessageEvent<unknown>) => {
        if (disposed || socket !== opened) return
        const update = updateMessage(event.data)
        if (update) state.signal(update.pairId, update.version)
      }
      opened.onclose = (event) => {
        if (disposed || socket !== opened) return
        socket = undefined
        if (event.code === 4401 || event.code === 4403) {
          blocked = true
          setConnection('blocked')
          if (state.matchesSession()) {
            if (event.code === 4401) {
              void client.cancelQueries({ queryKey: queryKeys.me })
              setSession(client, null)
            } else {
              client.removeQueries(finance)
              void client.invalidateQueries({ queryKey: queryKeys.me })
            }
          }
          return
        }
        setConnection('offline')
        if (event.code === 1006 && state.matchesSession()) {
          void client.invalidateQueries({ queryKey: queryKeys.me })
        }
        if (navigator.onLine && sessionIsCurrent()) {
          const delay = retryDelay * (0.5 + Math.random() * 0.5)
          retryDelay = Math.min(30_000, retryDelay * 2)
          timer = setTimeout(() => {
            timer = undefined
            connect()
          }, delay)
        }
      }
    }

    function resume() {
      if (document.visibilityState !== 'visible' || !navigator.onLine || !sessionIsCurrent()) return
      if (Date.now() - lastSync > 200) synchronize()
      if (timer === undefined) connect()
    }

    function online() {
      if (document.visibilityState === 'visible') resume()
      else if (timer === undefined) connect()
    }

    function offline() {
      clearRetry()
      socket?.close()
      setConnection('offline')
    }

    window.addEventListener('focus', resume)
    window.addEventListener('online', online)
    window.addEventListener('offline', offline)
    document.addEventListener('visibilitychange', resume)
    const reconciliation = setInterval(() => {
      if (document.visibilityState === 'visible' && navigator.onLine && sessionIsCurrent() &&
        Date.now() - lastSync > 200) {
        lastSync = Date.now()
        void client.invalidateQueries(finance, { cancelRefetch: false })
      }
    }, 30_000)
    if (navigator.onLine) connect()
    else setConnection('offline')
    return () => {
      disposed = true
      clearRetry()
      clearInterval(reconciliation)
      window.removeEventListener('focus', resume)
      window.removeEventListener('online', online)
      window.removeEventListener('offline', offline)
      document.removeEventListener('visibilitychange', resume)
      state.stop()
      socket?.close()
    }
  }, [client, me.session_expires_at, state])

  return <State.Provider value={{ finance: state, connection }}>{children}</State.Provider>
}

export function FinanceProvider({ children }: { children: ReactNode }) {
  const { data: me } = useSession()
  if (me?.status !== 'ACTIVE' || !me.profile_completed) return children
  return <FinanceSession key={sessionKey(me)} me={me}>{children}</FinanceSession>
}
