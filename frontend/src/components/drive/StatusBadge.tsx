import type { MediaStatus } from '../../types/media.ts'

const BADGES: Partial<Record<MediaStatus, { label: string; className: string }>> = {
  queued: {
    label: 'Processando',
    className: 'bg-amber-100 dark:bg-amber-950 text-amber-800 dark:text-amber-300',
  },
  processing: {
    label: 'Processando',
    className: 'bg-amber-100 dark:bg-amber-950 text-amber-800 dark:text-amber-300',
  },
  failed: {
    label: 'Falhou',
    className: 'bg-red-100 dark:bg-red-950 text-red-700 dark:text-red-300',
  },
}

/** Selo do cartão: "Processando" (`queued`/`processing`) ou "Falhou"; nada quando pronto. */
export function StatusBadge({ status }: { status: MediaStatus }) {
  const badge = BADGES[status]
  if (!badge) return null
  return (
    <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${badge.className}`}>
      {badge.label}
    </span>
  )
}
