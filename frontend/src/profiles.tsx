import { useState, type FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { readForm, useAction } from './forms'
import type { Message } from './i18n'
import { apiGet, authApi } from './shared/api/client'
import { errorMessage } from './shared/api/errors'
import { queryKeys } from './shared/api/query-keys'
import { readSession, setSession, useSession } from './session'
import { Button, ErrorState, Input, Skeleton } from './ui'

const profileFields = {
  display_name: 'nameRules', phone: 'phoneRules', bank_name: 'bankRules',
  building: 'addressRules', apartment: 'addressRules', avatar_key: 'avatarInvalid',
} as const

export function useAvatars() {
  return useQuery({
    queryKey: queryKeys.avatars,
    queryFn: ({ signal }) => apiGet('/api/v1/avatars', { signal }),
    staleTime: 5 * 60_000,
  })
}

export function Avatar({ avatarKey, name }: { avatarKey: string; name: string }) {
  const avatars = useAvatars()
  const url = avatars.data?.find(avatar => avatar.key === avatarKey)?.url
  return <span className="avatar" aria-hidden>
    {url ? <img src={url} alt="" /> : [...name.trim()][0]?.toLocaleUpperCase()}
  </span>
}

export function ProfileForm({ edit = false }: { edit?: boolean }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const client = useQueryClient()
  const { data } = useSession()
  const profile = data?.profile
  const avatars = useAvatars()
  const [avatarKey, setAvatarKey] = useState<string>()
  const action = useAction({ fields: profileFields, protectedAction: true })
  const fieldError = (name: keyof typeof profileFields) => action.fieldErrors[name] && t(action.fieldErrors[name])

  function submit(event: FormEvent<HTMLFormElement>) {
    const get = readForm(event)
    const display_name = get('display_name').trim()
    const phone = get('phone')
    const bank_name = get('bank_name').trim()
    const building = get('building')
    const apartment = get('apartment')
    const errors: Record<string, Message> = {}
    if (!display_name || [...display_name].length > 50) errors.display_name = 'nameRules'
    if (!phone.trim() || [...phone].length > 40) errors.phone = 'phoneRules'
    if (!bank_name || [...bank_name].length > 100) errors.bank_name = 'bankRules'
    if ([...building].length > 20) errors.building = 'addressRules'
    if ([...apartment].length > 20) errors.apartment = 'addressRules'
    if (Object.keys(errors).length) return action.reportFields(errors)
    void action.run(async () => {
      await authApi.profile({
        display_name, phone, bank_name, ...(building.trim() && { building }),
        ...(apartment.trim() && { apartment }), ...(avatarKey && { avatar_key: avatarKey }),
      })
      await client.cancelQueries({ queryKey: queryKeys.me })
      const session = await readSession()
      setSession(client, session)
      void client.invalidateQueries({ queryKey: queryKeys.users })
      if (session) void client.invalidateQueries({ queryKey: queryKeys.user(session.id) })
      navigate(edit ? '/settings' : '/', { replace: true, state: { notice: 'saved' } })
    })
  }

  const selected = avatarKey ?? profile?.avatar_key ?? avatars.data?.[0]?.key
  return <section className="form-card">
    <h1>{t(edit ? 'editProfile' : 'setup')}</h1>
    <form onSubmit={submit} noValidate>
      <fieldset disabled={action.loading} className="stack">
        <fieldset className="avatar-picker">
          <legend>{t('avatar')}</legend>
          {avatars.isPending && <Skeleton />}
          {avatars.isError && <div className="stack">
            <p role="alert">{t(errorMessage(avatars.error))}</p>
            <Button onClick={() => void avatars.refetch()} loading={avatars.isFetching}>{t('retry')}</Button>
          </div>}
          <div className="avatar-options">
            {avatars.data?.map(({ key, url }, index) => <label key={key} className="avatar-option">
              <input type="radio" name="avatar_key" value={key} checked={selected === key}
                aria-label={t('avatarChoice', { number: index + 1 })} onChange={() => setAvatarKey(key)} />
              <img src={url} alt="" />
            </label>)}
          </div>
          {fieldError('avatar_key') && <p role="alert">{fieldError('avatar_key')}</p>}
        </fieldset>
        <Input name="display_name" label={t('displayName')} defaultValue={profile?.display_name}
          error={fieldError('display_name')} required autoComplete="nickname" />
        <Input name="phone" label={t('phone')} defaultValue={profile?.phone} type="tel"
          error={fieldError('phone')} required autoComplete="tel" />
        <Input name="bank_name" label={t('bank')} defaultValue={profile?.bank_name}
          error={fieldError('bank_name')} required />
        <div className="address-fields">
          <Input name="building" label={t('building')} defaultValue={profile?.building ?? ''}
            error={fieldError('building')} />
          <Input name="apartment" label={t('apartment')} defaultValue={profile?.apartment ?? ''}
            error={fieldError('apartment')} />
        </div>
        {action.error && <ErrorState title={t(action.error)} />}
        <Button type="submit" loading={action.loading}>{t('save')}</Button>
      </fieldset>
    </form>
    {edit && <Link to="/settings">{t('cancel')}</Link>}
  </section>
}
