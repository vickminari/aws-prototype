import { useStorageUsage } from '../hooks/useStorageUsage.ts'
import { formatBytes } from '../utils/formatBytes.ts'

/** Acima disso a barra fica na cor de alerta (#66). */
const WARNING_RATIO = 0.9

/** Uso da cota, "X MB de 100 MB", no rodapé da sidebar. */
export function StorageBar() {
  const { usage, isLoading, hasError, refresh } = useStorageUsage()

  if (!usage) {
    return (
      <div className="px-6 py-4 text-sm text-slate-500 dark:text-slate-400">
        {isLoading ? (
          'Carregando armazenamento…'
        ) : hasError ? (
          <>
            Não foi possível carregar o armazenamento.{' '}
            <button
              type="button"
              onClick={() => void refresh()}
              className="font-medium text-blue-600 dark:text-blue-400 hover:underline"
            >
              Tentar de novo
            </button>
          </>
        ) : null}
      </div>
    )
  }

  const ratio = usage.quota_bytes > 0 ? Math.min(usage.used_bytes / usage.quota_bytes, 1) : 0
  const percent = Math.round(ratio * 100)
  const isWarning = ratio > WARNING_RATIO

  return (
    <div className="px-6 py-4">
      <div
        role="progressbar"
        aria-label="Armazenamento usado"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
        className="h-1.5 overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800"
      >
        <div
          className={`h-full rounded-full transition-[width] ${isWarning ? 'bg-red-600' : 'bg-blue-600'}`}
          style={{ width: `${percent}%` }}
        />
      </div>
      <p className="mt-2 text-sm text-slate-600 dark:text-slate-400">
        {formatBytes(usage.used_bytes)} de {formatBytes(usage.quota_bytes)}
      </p>
      {isWarning && (
        <p className="mt-1 text-xs font-medium text-red-600 dark:text-red-400">
          Espaço quase esgotado
        </p>
      )}
    </div>
  )
}
