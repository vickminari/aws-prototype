import {
  CONTENT_TYPE_BY_EXTENSION,
  MAX_UPLOAD_BYTES,
  type AcceptedContentType,
  type StorageUsageRead,
} from '../types/media.ts'
import { formatBytes } from './formatBytes.ts'

export const UNSUPPORTED_MESSAGE =
  'Formato não aceito. Envie JPEG, PNG, GIF, SVG, WebP, MP3, WAV, OGG, FLAC, MP4, AVI, MOV ou WebM.'

export const TOO_LARGE_MESSAGE = `O arquivo passa do limite de ${formatBytes(MAX_UPLOAD_BYTES)}.`

/** Tipo a declarar na API, pela extensão do nome; `null` se o formato não é aceito. */
export function contentTypeFor(filename: string): AcceptedContentType | null {
  const dot = filename.lastIndexOf('.')
  if (dot < 0) return null
  return CONTENT_TYPE_BY_EXTENSION[filename.slice(dot + 1).toLowerCase()] ?? null
}

/** Confere formato e tamanho antes de chamar a API; devolve a mensagem de erro ou `null`. */
export function validateFile(file: File): string | null {
  if (!contentTypeFor(file.name)) return UNSUPPORTED_MESSAGE
  if (file.size === 0) return 'O arquivo está vazio.'
  if (file.size > MAX_UPLOAD_BYTES) return TOO_LARGE_MESSAGE
  return null
}

/** Espaço livre da cota, em bytes (nunca negativo). */
export function freeBytes(usage: StorageUsageRead): number {
  return Math.max(usage.quota_bytes - usage.used_bytes, 0)
}

/** Mensagem de cota insuficiente; sem o uso da cota em mãos, sai a versão curta. */
export function quotaMessage(usage: StorageUsageRead | null): string {
  return usage
    ? `Espaço insuficiente: ${formatBytes(freeBytes(usage))} livres.`
    : 'Espaço insuficiente.'
}
