import { useCallback, useEffect, useRef, useState } from 'react'
import { getFile } from '../services/mediaService.ts'
import type { FileDetail } from '../types/media.ts'
import { getApiError } from '../utils/apiError.ts'
import { POLL_INTERVAL_MS } from './useFiles.ts'

export type FileDetailError = 'not_found' | 'failed'

/**
 * Detalhe de um arquivo (`GET /api/files/{id}`) para a página de visualização (#77).
 *
 * Atualização automática (item da #78 adiantado na #77, ARQ §7.5): enquanto o arquivo estiver
 * `queued`/`processing`, busca o detalhe de novo a cada 5 s, exceto com a aba oculta, e para
 * quando ele fica `ready` ou `failed`. O player da #78 usa o mesmo hook e o `refresh()`.
 */
export function useFileDetail(fileId: string) {
  const [file, setFile] = useState<FileDetail | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [error, setError] = useState<FileDetailError | null>(null)
  // Só a resposta mais recente vale: um polling atrasado não desfaz uma edição salva.
  const lastRequest = useRef(0)

  const load = useCallback(() => {
    const request = ++lastRequest.current
    getFile(fileId)
      .then((data) => {
        if (request !== lastRequest.current) return
        setFile(data)
        setError(null)
      })
      .catch((reason: unknown) => {
        if (request === lastRequest.current) {
          // 422: o id da URL nem é um UUID; para o usuário, é o mesmo que não existir
          const { status } = getApiError(reason)
          setError(status === 404 || status === 422 ? 'not_found' : 'failed')
        }
      })
      .finally(() => {
        if (request === lastRequest.current) setIsLoading(false)
      })
  }, [fileId])

  useEffect(() => {
    load()
  }, [load])

  const isProcessing = file?.status === 'queued' || file?.status === 'processing'

  useEffect(() => {
    if (!isProcessing) return
    const timer = window.setInterval(() => {
      if (document.visibilityState !== 'visible') return
      const request = lastRequest.current
      // Falha no polling não troca a tela por erro; a próxima rodada tenta de novo.
      getFile(fileId)
        .then((data) => {
          if (request === lastRequest.current) setFile(data)
        })
        .catch(() => {})
    }, POLL_INTERVAL_MS)
    return () => window.clearInterval(timer)
  }, [isProcessing, fileId])

  /** Tenta de novo depois de um erro. */
  function retry() {
    setIsLoading(true)
    setError(null)
    load()
  }

  /**
   * Busca o detalhe de novo sem voltar ao "carregando" e o devolve, com URLs pré-assinadas
   * novas (#78: a do vídeo expirou); `null` se a busca falhar.
   */
  const refresh = useCallback((): Promise<FileDetail | null> => {
    const request = ++lastRequest.current
    return getFile(fileId)
      .then((data) => {
        if (request === lastRequest.current) setFile(data)
        return data
      })
      .catch(() => null)
  }, [fileId])

  /** Troca o detalhe pela resposta de uma edição; descarta pollings em andamento. */
  function replaceFile(updated: FileDetail) {
    lastRequest.current += 1
    setFile(updated)
  }

  return { file, isLoading, error, retry, refresh, replaceFile }
}
