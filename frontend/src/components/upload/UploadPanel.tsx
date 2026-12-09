import { isActive, useUploads, type UploadItem } from '../../hooks/useUploads.ts'
import { formatBytes } from '../../utils/formatBytes.ts'

function plural(count: number, singular: string, pluralForm: string) {
  return `${count} ${count === 1 ? singular : pluralForm}`
}

function panelTitle(uploads: UploadItem[]) {
  const active = uploads.filter(isActive).length
  if (active > 0) return `Enviando ${plural(active, 'item', 'itens')}`
  const failed = uploads.filter((upload) => upload.status === 'error').length
  if (failed === 0) return plural(uploads.length, 'envio concluído', 'envios concluídos')
  if (failed === uploads.length) return plural(failed, 'envio com erro', 'envios com erro')
  return `${failed} de ${uploads.length} envios com erro`
}

function UploadRow({ upload }: { upload: UploadItem }) {
  return (
    <li className="px-4 py-3">
      <div className="flex items-baseline justify-between gap-3">
        <p
          title={upload.name}
          className="min-w-0 truncate text-sm font-medium text-slate-900 dark:text-slate-100"
        >
          {upload.name}
        </p>
        <span className="shrink-0 text-xs text-slate-500 dark:text-slate-400">
          {formatBytes(upload.sizeBytes)}
        </span>
      </div>

      {upload.status === 'queued' && (
        <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">Na fila</p>
      )}
      {upload.status === 'uploading' && (
        <div className="mt-2 flex items-center gap-2">
          <div
            role="progressbar"
            aria-label={`Progresso de ${upload.name}`}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={upload.progress}
            className="h-1.5 flex-1 overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800"
          >
            <div
              className="h-full rounded-full bg-blue-600 transition-[width]"
              style={{ width: `${upload.progress}%` }}
            />
          </div>
          <span className="w-9 text-right text-xs text-slate-500 dark:text-slate-400">
            {upload.progress}%
          </span>
        </div>
      )}
      {upload.status === 'finishing' && (
        <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">Finalizando…</p>
      )}
      {upload.status === 'done' && (
        <p className="mt-1 text-xs font-medium text-green-700 dark:text-green-400">Enviado</p>
      )}
      {upload.status === 'error' && (
        <p role="alert" className="mt-1 text-xs text-red-600 dark:text-red-400">
          {upload.error}
        </p>
      )}
    </li>
  )
}

/**
 * Painel "Enviando N itens" no canto da tela (ARQ §7.8, #76): uma linha por arquivo, com
 * barra de progresso, sucesso ou o motivo do erro. Dá para fechar quando nada mais está
 * em envio.
 */
export function UploadPanel() {
  const { uploads, isUploading, clearFinished } = useUploads()

  if (uploads.length === 0) return null

  return (
    <section
      aria-label="Envios"
      className="fixed right-4 bottom-4 z-30 w-80 max-w-[calc(100vw-2rem)] overflow-hidden rounded-lg border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 shadow-lg"
    >
      <header className="flex items-center justify-between gap-3 border-b border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-800 px-4 py-3">
        <h2 aria-live="polite" className="text-sm font-semibold text-slate-900 dark:text-slate-100">
          {panelTitle(uploads)}
        </h2>
        {!isUploading && (
          <button
            type="button"
            onClick={clearFinished}
            aria-label="Fechar"
            className="rounded-md p-1 text-slate-600 dark:text-slate-300 hover:bg-slate-200 dark:hover:bg-slate-700 focus-visible:outline-2 focus-visible:outline-blue-600"
          >
            <svg aria-hidden="true" viewBox="0 0 24 24" className="size-4" fill="none">
              <path
                d="M6 6l12 12M18 6L6 18"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
              />
            </svg>
          </button>
        )}
      </header>
      <ul className="max-h-64 divide-y divide-slate-200 dark:divide-slate-800 overflow-y-auto">
        {uploads.map((upload) => (
          <UploadRow key={upload.id} upload={upload} />
        ))}
      </ul>
    </section>
  )
}
