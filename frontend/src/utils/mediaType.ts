import type { MediaType } from '../types/media.ts'

/** Nome de cada tipo no plural, usado na sidebar e no título do Drive. */
export const MEDIA_TYPE_LABELS: Record<MediaType, string> = {
  image: 'Imagens',
  audio: 'Áudios',
  video: 'Vídeos',
}

/** Lê o `?type=` da URL; valor ausente ou desconhecido vira `null` (todos os tipos). */
export function parseMediaType(value: string | null): MediaType | null {
  return value !== null && Object.hasOwn(MEDIA_TYPE_LABELS, value) ? (value as MediaType) : null
}
