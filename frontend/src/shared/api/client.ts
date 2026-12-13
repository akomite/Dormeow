import type { components, operations, paths } from './schema'

type GetPath = {
  [Path in keyof paths]: paths[Path]['get'] extends undefined ? never : Path
}[keyof paths]

type Operation<Path extends GetPath> = NonNullable<paths[Path]['get']>
type JsonResponse<Response> = Response extends { content: { 'application/json': infer Body } } ? Body : never
type GetBody<Path extends GetPath> = Operation<Path> extends { responses: { 200: infer Response } }
  ? JsonResponse<Response> : never
type ParametersOf<Path extends GetPath> = Operation<Path>['parameters']
type GetOptions<Path extends GetPath> = Pick<ParametersOf<Path>, 'path' | 'query'> & { signal?: AbortSignal }
type RequiredGetParameters = { path: unknown } | { query: unknown }

type ErrorDetails = components['schemas']['Error']['error']

function isApiErrorResponse(value: unknown): value is { error: ErrorDetails } {
  if (typeof value !== 'object' || value === null || !('error' in value)) return false
  const error = value.error
  return typeof error === 'object' && error !== null &&
    'code' in error && typeof error.code === 'string' &&
    'message' in error && typeof error.message === 'string' &&
    'request_id' in error && typeof error.request_id === 'string' &&
    'details' in error && typeof error.details === 'object' && error.details !== null
}

export class ApiError extends Error {
  constructor(public readonly status: number, public readonly body?: ErrorDetails) {
    super(body?.code ?? `HTTP ${status}`)
    this.name = 'ApiError'
  }
}

export async function apiGet<Path extends GetPath>(
  path: Path,
  ...[options]: ParametersOf<NoInfer<Path>> extends RequiredGetParameters
    ? [options: GetOptions<Path>]
    : [options?: GetOptions<Path>]
): Promise<GetBody<Path>> {
  const segments = options?.path as Record<string, string> | undefined
  const pathname = path.replace(/\{([^}]+)\}/g, (_, key: string) => {
    const value = segments?.[key]
    if (value === undefined) throw new TypeError(`Missing path parameter: ${key}`)
    return encodeURIComponent(value)
  })
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(options?.query ?? {})) {
    if (value !== undefined && value !== null) search.set(key, String(value))
  }
  const query = search.size ? '?' + search.toString() : ''
  return await request(pathname + query, { signal: options?.signal }) as GetBody<Path>
}

async function request(url: string, init: RequestInit) {
  const response = await fetch(url, {
    ...init,
    credentials: 'include',
    headers: { Accept: 'application/json', ...init.headers },
  })
  if (!response.ok) {
    const result: unknown = await response.json().catch(() => undefined)
    throw new ApiError(response.status, isApiErrorResponse(result) ? result.error : undefined)
  }
  return response.status === 204 ? undefined : await response.json() as unknown
}

export async function csrfToken(signal?: AbortSignal) {
  return (await apiGet('/api/v1/auth/csrf', { signal })).csrf_token
}

type Body<Name extends keyof operations> = NonNullable<operations[Name]['requestBody']> extends
  { content: { 'application/json': infer Data } } ? Data : never

async function write(path: string, method: 'POST' | 'PUT', data?: object) {
  const csrf = await csrfToken()
  return request(path, {
    method,
    headers: { 'X-CSRF-Token': csrf, ...(data && { 'Content-Type': 'application/json' }) },
    body: data && JSON.stringify(data),
  })
}

export const authApi = {
  register: (data: Body<'register'>) => write('/api/v1/auth/register', 'POST', data),
  login: (data: Body<'login'>) => write('/api/v1/auth/login', 'POST', data),
  logout: () => write('/api/v1/auth/logout', 'POST'),
  changePassword: (data: Body<'changePassword'>) => write('/api/v1/auth/change-password', 'POST', data),
  profile: (data: components['schemas']['ProfileInput']) => write('/api/v1/profiles/me', 'PUT', data),
}

export type QuoteChange =
  | { method: 'POST'; data: Body<'createQuote'> }
  | { method: 'PATCH'; id: string; data: Body<'editQuote'> }
  | { method: 'DELETE'; id: string }

export async function quoteWrite(change: Exclude<QuoteChange, { method: 'DELETE' }>, csrf: string): Promise<components['schemas']['Quote']>
export async function quoteWrite(change: Extract<QuoteChange, { method: 'DELETE' }>, csrf: string): Promise<void>
export async function quoteWrite(change: QuoteChange, csrf: string) {
  const path = '/api/v1/quotes' + ('id' in change ? '/' + encodeURIComponent(change.id) : '')
  const body = 'data' in change ? JSON.stringify(change.data) : undefined
  return request(path, {
    method: change.method, body,
    headers: { 'X-CSRF-Token': csrf, ...(body && { 'Content-Type': 'application/json' }) },
  })
}

export type FinanceInput =
  | { kind: 'debt'; body: Body<'debt'> }
  | { kind: 'settle'; pairId: string; body: Body<'settle'> }
  | { kind: 'cancel'; operationId: string }

export async function financeWrite(command: FinanceInput, key: string, csrf: string, signal: AbortSignal) {
  const path = command.kind === 'debt' ? '/debts' : command.kind === 'settle'
    ? '/pairs/' + encodeURIComponent(command.pairId) + '/settlements'
    : '/operations/' + encodeURIComponent(command.operationId) + '/cancel'
  const body = 'body' in command ? JSON.stringify(command.body) : undefined
  return await request('/api/v1/finance' + path, {
    method: 'POST', signal, body,
    headers: {
      'X-CSRF-Token': csrf,
      'Idempotency-Key': key,
      ...(body && { 'Content-Type': 'application/json' }),
    },
  }) as components['schemas']['MutationReceipt']
}
