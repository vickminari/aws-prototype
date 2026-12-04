import { useState } from 'react'
import { useSearchParams } from 'react-router'
import { toast } from 'sonner'
import { EmptyState } from '../components/drive/EmptyState.tsx'
import { FileGrid } from '../components/drive/FileGrid.tsx'
import { Button } from '../components/ui/Button.tsx'
import { Spinner } from '../components/ui/Spinner.tsx'
import { useFiles, type DriveFilters, type FileSort } from '../hooks/useFiles.ts'
import { MEDIA_TYPE_LABELS, parseMediaType } from '../utils/mediaType.ts'

const SORT_OPTIONS: { value: FileSort; label: string }[] = [
  { value: 'recent', label: 'Mais recentes' },
  { value: 'name', label: 'Nome' },
  { value: 'size', label: 'Tamanho' },
]

/** Lista com os estados de carregando, erro, vazio e "Carregar mais". */
function DriveFiles({ filters }: { filters: DriveFilters }) {
  const { items, isLoading, hasError, isLoadingMore, hasMore, retry, loadMore } = useFiles(filters)

  if (isLoading) {
    return (
      <div className="flex justify-center py-16 text-slate-500 dark:text-slate-400">
        <Spinner label="Carregando arquivos" />
      </div>
    )
  }

  if (hasError) {
    return (
      <div
        role="alert"
        className="page-enter flex flex-col items-center gap-3 rounded-lg border border-red-200 dark:border-red-900 bg-red-50 dark:bg-red-950 px-6 py-12 text-center"
      >
        <p className="text-sm text-red-700 dark:text-red-300">
          Não foi possível carregar os arquivos.
        </p>
        <Button variant="secondary" onClick={retry}>
          Tentar de novo
        </Button>
      </div>
    )
  }

  if (items.length === 0) {
    return <EmptyState isFiltered={Boolean(filters.type || filters.q)} />
  }

  return (
    <>
      <FileGrid files={items} />
      {hasMore && (
        <div className="mt-6 flex justify-center">
          <Button
            variant="secondary"
            disabled={isLoadingMore}
            aria-busy={isLoadingMore || undefined}
            onClick={() =>
              loadMore().catch(() => toast.error('Não foi possível carregar mais arquivos.'))
            }
          >
            Carregar mais
          </Button>
        </div>
      )}
    </>
  )
}

/**
 * "Meu Drive" (ARQ §7.9, #75): grade dos arquivos do usuário, filtrada pela URL
 * (`?type=` da sidebar e `?q=` da busca na topbar) e ordenada pelo seletor.
 */
export function DrivePage() {
  const [searchParams] = useSearchParams()
  const type = parseMediaType(searchParams.get('type'))
  const q = (searchParams.get('q') ?? '').trim()
  const [sort, setSort] = useState<FileSort>('recent')

  return (
    <div className="mx-auto w-full max-w-7xl">
      <div className="mb-6 flex flex-wrap items-end justify-between gap-3">
        {/* key: o título entra suave (#53) ao trocar de filtro ou de busca */}
        <div key={`${type}|${q}`} className="page-enter min-w-0">
          <h1 className="text-2xl font-semibold text-slate-900 dark:text-slate-100">
            {type ? MEDIA_TYPE_LABELS[type] : 'Meu Drive'}
          </h1>
          {q && (
            <p className="mt-1 truncate text-sm text-slate-600 dark:text-slate-400">
              Resultados para “{q}”
            </p>
          )}
        </div>
        <label className="flex items-center gap-2 text-sm text-slate-700 dark:text-slate-300">
          Ordenar por
          <select
            value={sort}
            onChange={(event) => setSort(event.target.value as FileSort)}
            className="rounded-md border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 px-2 py-1.5 text-sm text-slate-900 dark:text-slate-100 focus-visible:outline-2 focus-visible:outline-blue-600"
          >
            {SORT_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
      </div>

      {/* key: trocar filtro, busca ou ordem recomeça a lista do zero (com o carregando) */}
      <DriveFiles key={`${type}|${q}|${sort}`} filters={{ type, q, sort }} />
    </div>
  )
}
