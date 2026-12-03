import axios from 'axios'
import type {
  FileDetail,
  FileListParams,
  FilePage,
  FileUpdate,
  StorageUsageRead,
  UploadInit,
  UploadTicket,
} from '../types/media.ts'
import { api } from './api.ts'

/**
 * Instância só para o envio do arquivo ao S3 (ARQ §7.8): sem os interceptors da `api`
 * (nada de `X-CSRF-Token`) e sem cookies. Em dev, a URL do ticket é `/api/files/_local-upload`.
 * Exportada para os testes.
 */
export const s3Client = axios.create({ withCredentials: false })

/** Reserva a cota e devolve o formulário pré-assinado (413 `QUOTA_EXCEEDED`, 422 `FILE_TOO_LARGE`). */
export async function initUpload(data: UploadInit): Promise<UploadTicket> {
  const response = await api.post<UploadTicket>('/files/uploads', data)
  return response.data
}

/**
 * Envia o arquivo direto ao S3 pelo POST pré-assinado. Os `fields` vão na ordem recebida e
 * o arquivo por último, como o S3 exige. `onProgress` recebe a porcentagem (0 a 100).
 */
export async function uploadToS3(
  ticket: UploadTicket,
  file: File,
  onProgress?: (percent: number) => void,
): Promise<void> {
  const form = new FormData()
  for (const [name, value] of Object.entries(ticket.upload.fields)) {
    form.append(name, value)
  }
  form.append('file', file)

  await s3Client.post(ticket.upload.url, form, {
    onUploadProgress: (event) => {
      const total = event.total ?? file.size
      if (onProgress && total > 0) onProgress(Math.round((event.loaded / total) * 100))
    },
  })
}

/** Confirma o envio: 200 com a imagem pronta, 202 com áudio/vídeo na fila. */
export async function completeUpload(fileId: string): Promise<FileDetail> {
  const response = await api.post<FileDetail>(`/files/${fileId}/complete`)
  return response.data
}

/** Lista os arquivos do usuário com filtros, ordenação e paginação. */
export async function listFiles(params: FileListParams = {}): Promise<FilePage> {
  const response = await api.get<FilePage>('/files', { params })
  return response.data
}

/** Detalhe de um arquivo, com URLs pré-assinadas (404 se não for do usuário). */
export async function getFile(fileId: string): Promise<FileDetail> {
  const response = await api.get<FileDetail>(`/files/${fileId}`)
  return response.data
}

/** Atualiza nome, descrição, tags ou gênero; envie só os campos alterados. */
export async function updateFile(fileId: string, data: FileUpdate): Promise<FileDetail> {
  const response = await api.patch<FileDetail>(`/files/${fileId}`, data)
  return response.data
}

/** Exclui o arquivo e todos os derivados (204 sem corpo). */
export async function deleteFile(fileId: string): Promise<void> {
  await api.delete(`/files/${fileId}`)
}

/** Uso da cota do usuário logado. */
export async function getStorageUsage(): Promise<StorageUsageRead> {
  const response = await api.get<StorageUsageRead>('/users/me/storage')
  return response.data
}
