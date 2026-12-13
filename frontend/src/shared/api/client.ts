import type { components, paths } from './schema'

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
  const response = await fetch(pathname + query, {
    credentials: 'include',
    headers: { Accept: 'application/json' },
    signal: options?.signal,
  })
  if (!response.ok) {
    const result: unknown = await response.json().catch(() => undefined)
    throw new ApiError(response.status, isApiErrorResponse(result) ? result.error : undefined)
  }
  return await response.json() as GetBody<Path>
}
