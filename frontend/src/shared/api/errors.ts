import { ApiError } from './client'
import type { Message } from '../../i18n'

export function errorMessage(error: unknown): Message {
  if (!(error instanceof ApiError)) return 'networkError'
  switch (error.body?.code) {
    case 'INVALID_CREDENTIALS': return 'invalidCredentials'
    case 'LOGIN_TAKEN': return 'loginTaken'
    case 'CSRF_INVALID': return 'csrfInvalid'
    case 'ACCOUNT_PENDING': return 'approvalRequired'
    case 'PROFILE_REQUIRED': return 'profileRequired'
    case 'FINANCE_STATE_CHANGED': return 'financeStateChanged'
    case 'OPERATION_NOT_CANCELLABLE': return 'operationNotCancellable'
    case 'ZERO_BALANCE': return 'noBalance'
  }
  switch (error.status) {
    case 401: return 'sessionEnded'
    case 403: return 'forbidden'
    case 404: return 'missingResource'
    case 409: return 'conflict'
    case 422: return 'invalidForm'
    case 429: return 'rateLimited'
    default: return error.status >= 500 ? 'serverUnavailable' : 'networkError'
  }
}
