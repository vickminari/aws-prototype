import { useCallback, useEffect, useRef, useState } from 'react'
import { getFile } from '../services/mediaService.ts'
import type { FileDetail } from '../types/media.ts'
import { getApiError } from '../utils/apiError.ts'

export type FileDetailError = 'not_found' | 'failed'

/**
 * Detalhe de um arquivo (`GET /api/files/{id}`) para a página de visualização (#77).
 */
export function useFileDetail(fileId: string) {
  const [file, setFile] = useState<FileDetail | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [error, setError] = useState<FileDetailError | null>(null)
  // Só a resposta mais recente vale.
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
          setError(getApiError(reason).status === 404 ? 'not_found' : 'failed')
        }
      })
      .finally(() => {
        if (request === lastRequest.current) setIsLoading(false)
      })
  }, [fileId])

  useEffect(() => {
    load()
  }, [load])

  /** Tenta de novo depois de um erro. */
  function retry() {
    setIsLoading(true)
    setError(null)
    load()
  }

  /** Troca o detalhe pela resposta de uma edição; descarta buscas em andamento. */
  function replaceFile(updated: FileDetail) {
    lastRequest.current += 1
    setFile(updated)
  }

  return { file, isLoading, error, retry, replaceFile }
}
