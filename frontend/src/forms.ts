import { useRef, useState, type FormEvent } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { ApiError } from './shared/api/client'
import { queryKeys } from './shared/api/query-keys'
import { setSession } from './session'
import type { Message } from './i18n'

import { errorMessage } from './shared/api/errors'

type Fields = Record<string, Message>

function serverFields(error: unknown, fields: Fields): Fields {
  if (!(error instanceof ApiError) || error.status !== 422 || !Array.isArray(error.body?.details.fields)) return {}
  const result: Fields = {}
  for (const entry of error.body.details.fields) {
    if (entry && typeof entry.path === 'string' && Object.hasOwn(fields, entry.path)) result[entry.path] = fields[entry.path]
  }
  return result
}

export function useAction({ fields = {}, credentialsField, protectedAction = false }: {
  fields?: Fields; credentialsField?: string; protectedAction?: boolean
} = {}) {
  const client = useQueryClient()
  const busy = useRef(false)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<Message>()
  const [fieldErrors, setFields] = useState<Fields>({})

  function reportFields(errors: Fields) {
    setError(undefined)
    setFields(errors)
  }

  async function run(action: () => Promise<void>) {
    if (busy.current) return
    busy.current = true
    setLoading(true)
    reportFields({})
    try {
      await action()
    } catch (failure) {
      const code = failure instanceof ApiError ? failure.body?.code : undefined
      const field = code === 'LOGIN_TAKEN' ? 'login' : code === 'INVALID_CREDENTIALS' ? credentialsField : undefined
      const mapped = field ? { [field]: errorMessage(failure) } : serverFields(failure, fields)
      setFields(mapped)
      if (!Object.keys(mapped).length) setError(errorMessage(failure))
      if (protectedAction && failure instanceof ApiError && failure.status === 401 && code !== 'INVALID_CREDENTIALS') {
        await client.cancelQueries({ queryKey: queryKeys.me })
        setSession(client, null)
      }
      if (protectedAction && (code === 'ACCOUNT_PENDING' || code === 'PROFILE_REQUIRED')) {
        void client.invalidateQueries({ queryKey: queryKeys.me })
      }
    } finally {
      busy.current = false
      setLoading(false)
    }
  }

  return { run, reportFields, error, fieldErrors, loading }
}

export function readForm(event: FormEvent<HTMLFormElement>) {
  event.preventDefault()
  const data = new FormData(event.currentTarget)
  return (name: string) => String(data.get(name) ?? '')
}

export const validLogin = (value: string) => value.length <= 127 && /^[A-Za-z0-9_-]+$/.test(value) && !value.includes('\n')
export const validPassword = (value: string) =>
  value.length >= 6 && value.length <= 30 && /^[A-Za-zА-Яа-яЁё0-9!-/:-@[-`{-~]+$/.test(value) && !value.includes('\n')
