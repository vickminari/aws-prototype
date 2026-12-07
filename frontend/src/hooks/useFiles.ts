import { useCallback, useEffect, useRef, useState } from 'react'
import { listFiles } from '../services/mediaService.ts'
import type { FileListParams, FileSummary, MediaType } from '../types/media.ts'
import { onFilesChanged } from '../utils/filesChanged.ts'

/** Tamanho de cada página do "Carregar mais" (ARQ §7.9). */
export const PAGE_SIZE = 24

/** Intervalo do polling enquanto há item em processamento (#75). */
export const POLL_INTERVAL_MS = 5000

export type FileSort = NonNullable<FileListParams['sort']>

export interface DriveFilters {
  type: MediaType | null
  /** Texto da busca; vazio = sem busca. */
  q: string
  sort: FileSort
}

function buildParams({ type, q, sort }: DriveFilters, page: number): FileListParams {
  return { ...(type && { type }), ...(q && { q }), sort, page, page_size: PAGE_SIZE }
}

/** Mantém a primeira ocorrência de cada id: um envio novo desloca as páginas. */
function uniqueById(files: FileSummary[]) {
  const ids = new Set<string>()
  return files.filter((file) => {
    if (ids.has(file.id)) return false
    ids.add(file.id)
    return true
  })
}

function isPending(file: FileSummary) {
  return file.status === 'queued' || file.status === 'processing'
}

/**
 * Lista do Drive com "Carregar mais" e polling (ARQ §7.5): enquanto algum item estiver
 * `queued`/`processing`, busca de novo as páginas já carregadas a cada 5 s, exceto com a aba
 * oculta. O estado começa em "carregando": quem usa o hook troca a `key` do componente quando
 * os filtros mudam, para a lista recomeçar do zero.
 */
export function useFiles({ type, q, sort }: DriveFilters) {
  const [items, setItems] = useState<FileSummary[]>([])
  const [total, setTotal] = useState(0)
  const [pagesLoaded, setPagesLoaded] = useState(0)
  const [isLoading, setIsLoading] = useState(true)
  const [hasError, setHasError] = useState(false)
  const [isLoadingMore, setIsLoadingMore] = useState(false)
  // Só a resposta da busca mais recente vale (primeira página, "Carregar mais" ou polling).
  const lastRequest = useRef(0)

  /** Busca as páginas 1..`pages` e substitui a lista. */
  const fetchPages = useCallback(
    (pages: number, request: number) => {
      const filters = { type, q, sort }
      const calls = Array.from({ length: pages }, (_, i) => listFiles(buildParams(filters, i + 1)))
      return Promise.all(calls).then((results) => {
        if (request !== lastRequest.current) return
        setItems(uniqueById(results.flatMap((result) => result.items)))
        setTotal(results[results.length - 1].total)
        setPagesLoaded(pages)
        setHasError(false)
      })
    },
    [type, q, sort],
  )

  const loadFirstPage = useCallback(() => {
    const request = ++lastRequest.current
    fetchPages(1, request)
      .catch(() => {
        if (request === lastRequest.current) setHasError(true)
      })
      .finally(() => {
        if (request === lastRequest.current) setIsLoading(false)
      })
  }, [fetchPages])

  useEffect(() => {
    loadFirstPage()
  }, [loadFirstPage])

  const hasPending = items.some(isPending)

  useEffect(() => {
    if (!hasPending || isLoadingMore) return
    const timer = window.setInterval(() => {
      if (document.visibilityState !== 'visible') return
      // Falha no polling não apaga a lista; a próxima rodada tenta de novo.
      fetchPages(pagesLoaded, lastRequest.current).catch(() => {})
    }, POLL_INTERVAL_MS)
    return () => window.clearInterval(timer)
  }, [hasPending, isLoadingMore, pagesLoaded, fetchPages])

  // Um envio concluído (#76) busca de novo as páginas já carregadas, sem voltar ao "carregando"
  useEffect(() => {
    if (pagesLoaded === 0) return
    return onFilesChanged(() => {
      fetchPages(pagesLoaded, lastRequest.current).catch(() => {})
    })
  }, [pagesLoaded, fetchPages])

  /** Tenta a primeira página de novo depois de um erro. */
  function retry() {
    setIsLoading(true)
    setHasError(false)
    loadFirstPage()
  }

  /** Busca a próxima página e a junta à lista. Rejeita se a busca falhar. */
  async function loadMore() {
    const request = ++lastRequest.current
    setIsLoadingMore(true)
    try {
      const result = await listFiles(buildParams({ type, q, sort }, pagesLoaded + 1))
      if (request !== lastRequest.current) return
      setItems((current) => uniqueById([...current, ...result.items]))
      setTotal(result.total)
      setPagesLoaded((pages) => pages + 1)
    } finally {
      if (request === lastRequest.current) setIsLoadingMore(false)
    }
  }

  return {
    items,
    total,
    isLoading,
    hasError,
    isLoadingMore,
    hasMore: pagesLoaded * PAGE_SIZE < total,
    retry,
    loadMore,
  }
}
