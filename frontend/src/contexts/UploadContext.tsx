import { useCallback, useMemo, useRef, useState, type ReactNode } from 'react'
import { useStorageUsage } from '../hooks/useStorageUsage.ts'
import {
  UploadContext,
  isActive,
  type UploadContextValue,
  type UploadItem,
} from '../hooks/useUploads.ts'
import { completeUpload, deleteFile, initUpload, uploadToS3 } from '../services/mediaService.ts'
import type { AcceptedContentType, StorageUsageRead } from '../types/media.ts'
import { getApiError } from '../utils/apiError.ts'
import { notifyFilesChanged } from '../utils/filesChanged.ts'
import {
  TOO_LARGE_MESSAGE,
  UNSUPPORTED_MESSAGE,
  contentTypeFor,
  freeBytes,
  quotaMessage,
  validateFile,
} from '../utils/uploadValidation.ts'

interface UploadJob {
  id: number
  file: File
  contentType: AcceptedContentType
}

const S3_ERROR_MESSAGE = 'O envio falhou ou expirou. Tente de novo.'

/**
 * Fila de envios (ARQ §7.8, #76). Os arquivos sobem um de cada vez: antes de cada um a cota
 * é buscada de novo, então o espaço livre já conta os envios anteriores do mesmo lote.
 * Fica dentro do `StorageUsageProvider` e avisa o Drive a cada envio concluído.
 */
export function UploadProvider({ children }: { children: ReactNode }) {
  const { refresh } = useStorageUsage()
  const [uploads, setUploads] = useState<UploadItem[]>([])
  const queue = useRef<UploadJob[]>([])
  const isRunning = useRef(false)
  const nextId = useRef(1)

  const update = useCallback((id: number, patch: Partial<UploadItem>) => {
    setUploads((current) =>
      current.map((upload) => (upload.id === id ? { ...upload, ...patch } : upload)),
    )
  }, [])

  /** Mensagem para um erro da API na iniciação ou na conclusão do envio. */
  const describeApiError = useCallback(
    async (error: unknown) => {
      const { status, code, detail } = getApiError(error)
      // O cliente foi burlado ou a cota mudou em outra aba: mostra o espaço livre de agora
      if (code === 'QUOTA_EXCEEDED' || status === 413) return quotaMessage(await refresh())
      if (code === 'FILE_TOO_LARGE') return TOO_LARGE_MESSAGE
      if (code === 'UNSUPPORTED_FILE') {
        return 'O conteúdo do arquivo não corresponde a um formato aceito.'
      }
      if (status === undefined) return 'Falha de conexão. Tente de novo.'
      return detail ?? 'Não foi possível enviar o arquivo.'
    },
    [refresh],
  )

  const uploadOne = useCallback(
    async ({ id, file, contentType }: UploadJob, usage: StorageUsageRead | null) => {
      // Sem a cota em mãos (busca falhou), quem decide é a API
      if (usage && file.size > freeBytes(usage)) {
        update(id, { status: 'error', error: quotaMessage(usage) })
        return
      }

      update(id, { status: 'uploading' })
      let fileId: string
      try {
        const ticket = await initUpload({
          filename: file.name,
          size_bytes: file.size,
          content_type: contentType,
        })
        fileId = ticket.file_id
        try {
          await uploadToS3(ticket, file, (progress) => update(id, { progress }))
        } catch {
          // Devolve a cota reservada na iniciação, sem esperar a expiração do envio pendente
          deleteFile(fileId).catch(() => {})
          update(id, { status: 'error', error: S3_ERROR_MESSAGE })
          return
        }
        update(id, { status: 'finishing', progress: 100 })
        await completeUpload(fileId)
      } catch (error) {
        update(id, { status: 'error', error: await describeApiError(error) })
        return
      }

      update(id, { status: 'done' })
      notifyFilesChanged()
    },
    [update, describeApiError],
  )

  const run = useCallback(async () => {
    if (isRunning.current) return
    isRunning.current = true
    try {
      let job = queue.current.shift()
      while (job) {
        await uploadOne(job, await refresh())
        job = queue.current.shift()
      }
      // Atualiza a barra de cota com o resultado do último envio
      await refresh()
    } finally {
      isRunning.current = false
    }
  }, [uploadOne, refresh])

  const addFiles = useCallback(
    (files: File[]) => {
      const items = files.map((file): UploadItem => {
        const id = nextId.current++
        const error = validateFile(file)
        const contentType = contentTypeFor(file.name)
        if (error || !contentType) {
          return {
            id,
            name: file.name,
            sizeBytes: file.size,
            status: 'error',
            progress: 0,
            error: error ?? UNSUPPORTED_MESSAGE,
          }
        }
        queue.current.push({ id, file, contentType })
        return { id, name: file.name, sizeBytes: file.size, status: 'queued', progress: 0 }
      })
      setUploads((current) => [...current, ...items])
      void run()
    },
    [run],
  )

  const clearFinished = useCallback(() => {
    setUploads((current) => current.filter(isActive))
  }, [])

  const value = useMemo<UploadContextValue>(
    () => ({ uploads, isUploading: uploads.some(isActive), addFiles, clearFinished }),
    [uploads, addFiles, clearFinished],
  )

  return <UploadContext value={value}>{children}</UploadContext>
}
