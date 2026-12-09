import * as Dialog from '@radix-ui/react-dialog'
import * as Switch from '@radix-ui/react-switch'
import { X } from 'lucide-react'
import type { ReactNode } from 'react'

export function PageHeading({ eyebrow, title, description, children }: { eyebrow: string; title: string; description: string; children?: ReactNode }) {
  return <header className="page-heading"><div><p className="eyebrow">{eyebrow}</p><h1>{title}</h1><p className="muted">{description}</p></div>{children && <div className="actions">{children}</div>}</header>
}
export function Toggle({ label, description, checked, disabled, onChange }: { label: string; description?: string; checked: boolean; disabled?: boolean; onChange: (value: boolean) => void }) {
  return <label className="toggle-row"><span><span className="field-title">{label}</span>{description && <span className="field-description">{description}</span>}</span><Switch.Root className="switch" checked={checked} disabled={disabled} onCheckedChange={onChange} aria-label={label}><Switch.Thumb className="switch-thumb" /></Switch.Root></label>
}
export function Modal({ open, onOpenChange, title, description, children }: { open: boolean; onOpenChange: (open: boolean) => void; title: string; description: string; children: ReactNode }) {
  return <Dialog.Root open={open} onOpenChange={onOpenChange}><Dialog.Portal><Dialog.Overlay className="dialog-overlay" /><Dialog.Content className="dialog-content"><div className="section-heading"><div><Dialog.Title>{title}</Dialog.Title><Dialog.Description className="muted">{description}</Dialog.Description></div><Dialog.Close className="icon-button" aria-label="Close dialog"><X size={18} /></Dialog.Close></div>{children}</Dialog.Content></Dialog.Portal></Dialog.Root>
}
export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return <div className="empty-state"><span className="empty-mark">·</span><h3>{title}</h3><p className="muted">{children}</p></div>
}
export function ErrorNotice({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return <div className="error-notice" role="alert"><span>{message}</span>{onRetry && <button className="button small" onClick={onRetry}>Try again</button>}</div>
}
