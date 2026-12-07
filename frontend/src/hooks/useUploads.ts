import { createContext, useContext } from 'react'

/** `finishing`: o arquivo já está no S3 e a API está confirmando o envio. */
export type UploadStatus = 'queued' | 'uploading' | 'finishing' | 'done' | 'error'

/** Um arquivo no painel "Enviando N itens". */
export interface UploadItem {
  id: number
  name: string
  sizeBytes: number
  status: UploadStatus
  /** Porcentagem enviada ao S3 (0 a 100). */
  progress: number
  /** Motivo, quando `status` é `error`. */
  error?: string
}

/** Fila de envios exposta por `useUploads()`. */
export interface UploadContextValue {
  uploads: UploadItem[]
  /** `true` enquanto há arquivo na fila ou em envio. */
  isUploading: boolean
  /** Valida e põe os arquivos na fila; os recusados aparecem no painel com o motivo. */
  addFiles: (files: File[]) => void
  /** Tira do painel os envios que já terminaram (com sucesso ou erro). */
  clearFinished: () => void
}

/**
 * Contexto dos envios, preenchido pelo `UploadProvider` (contexts/UploadContext.tsx)
 * dentro do `DashboardLayout`. Fica fora do arquivo do provider pelo Fast Refresh.
 */
export const UploadContext = createContext<UploadContextValue | null>(null)

/** Acessa a fila de envios. Exige o `UploadProvider`. */
export function useUploads(): UploadContextValue {
  const context = useContext(UploadContext)
  if (!context) throw new Error('useUploads precisa estar dentro de <UploadProvider>')
  return context
}

export function isActive(upload: UploadItem): boolean {
  return upload.status !== 'done' && upload.status !== 'error'
}
