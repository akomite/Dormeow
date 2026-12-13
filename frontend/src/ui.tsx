import { useEffect, useId, useRef, type ButtonHTMLAttributes, type InputHTMLAttributes, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

export function Button({ loading, disabled, children, ...props }: ButtonHTMLAttributes<HTMLButtonElement> & { loading?: boolean }) {
  const { t } = useTranslation()
  return <button {...props} className={['button', props.className].filter(Boolean).join(' ')}
    type={props.type ?? 'button'} disabled={disabled || loading} aria-busy={loading || props['aria-busy']}>
    {loading ? t('loading') : children}
  </button>
}

export function Input({ label, hint, error, id, ...props }: InputHTMLAttributes<HTMLInputElement> & {
  label: string; hint?: string; error?: string
}) {
  const generatedId = useId()
  const inputId = id ?? generatedId
  return <div className="field">
    <label htmlFor={inputId}>{label}</label>
    <input {...props} id={inputId} aria-invalid={error ? true : props['aria-invalid']}
      aria-describedby={[props['aria-describedby'], hint && inputId + '-hint', error && inputId + '-error'].filter(Boolean).join(' ') || undefined} />
    {hint && <small id={inputId + '-hint'}>{hint}</small>}
    {error && <small id={inputId + '-error'} role="alert">{error}</small>}
  </div>
}

export function Dialog({ open, title, onClose, children }: {
  open: boolean; title: string; onClose: () => void; children: ReactNode
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const id = useId()
  useEffect(() => {
    if (!open) return
    const dialog = ref.current!
    const previous = document.activeElement
    dialog.showModal()
    return () => {
      dialog.close()
      if (previous instanceof HTMLElement && previous.isConnected) previous.focus()
    }
  }, [open])
  return <dialog ref={ref} aria-labelledby={id} onCancel={(event) => { event.preventDefault(); onClose() }}>
    <h2 id={id}>{title}</h2>
    {children}
  </dialog>
}

export function ConfirmDialog({ open, title, action, dismiss, onClose, onConfirm, children, loading = false }: {
  open: boolean; title: string; action: string; dismiss?: string; onClose: () => void; onConfirm: () => void; children?: ReactNode; loading?: boolean
}) {
  const { t } = useTranslation()
  return <Dialog open={open} title={title} onClose={() => { if (!loading) onClose() }}>
    {children}
    <div className="actions">
      <Button disabled={loading} onClick={onClose} className="secondary">{dismiss ?? t('cancel')}</Button>
      <Button loading={loading} onClick={onConfirm}>{action}</Button>
    </div>
  </Dialog>
}

export function StatusPanel({ title, children, error = false }: { title: string; children?: ReactNode; error?: boolean }) {
  return <section className="panel">
    <h2 role={error ? 'alert' : undefined}>{title}</h2>
    {children}
  </section>
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return <StatusPanel title={title}>{children}</StatusPanel>
}

export function ErrorState({ title, children }: { title: string; children?: ReactNode }) {
  return <StatusPanel title={title} error>{children}</StatusPanel>
}

export function Skeleton() {
  const { t } = useTranslation()
  return <div className="skeleton" role="status" aria-label={t('loading')} />
}

export function Toast({ message, onDismiss }: { message: string; onDismiss: () => void }) {
  const { t } = useTranslation()
  return <div className={message ? 'toast' : undefined}>
    <span role="status">{message}</span>
    {message && <Button onClick={onDismiss} className="secondary">{t('close')}</Button>}
  </div>
}
