/**
 * Contratos de mídia e cota (ARQ §5.5), espelhando `backend/app/schemas/file.py`.
 * UUIDs e datas chegam como string no JSON.
 */

export type MediaType = 'image' | 'audio' | 'video'

export type MediaStatus = 'pending_upload' | 'queued' | 'processing' | 'ready' | 'failed'

/** Tipos aceitos no upload (ARQ §5.11); a API confere de novo pelos magic bytes. */
export const ACCEPTED_CONTENT_TYPES = [
  'image/jpeg',
  'image/png',
  'image/gif',
  'image/svg+xml',
  'image/webp',
  'audio/mpeg',
  'audio/wav',
  'audio/ogg',
  'audio/flac',
  'video/mp4',
  'video/x-msvideo',
  'video/quicktime',
  'video/webm',
] as const

export type AcceptedContentType = (typeof ACCEPTED_CONTENT_TYPES)[number]

/**
 * Tipo de cada extensão aceita, igual ao `EXTENSION_TO_MIME` do backend
 * (`services/media_types.py`): a API exige que o tipo declarado bata com a extensão.
 */
export const CONTENT_TYPE_BY_EXTENSION: Record<string, AcceptedContentType> = {
  jpg: 'image/jpeg',
  jpeg: 'image/jpeg',
  png: 'image/png',
  gif: 'image/gif',
  svg: 'image/svg+xml',
  webp: 'image/webp',
  mp3: 'audio/mpeg',
  wav: 'audio/wav',
  ogg: 'audio/ogg',
  flac: 'audio/flac',
  mp4: 'video/mp4',
  avi: 'video/x-msvideo',
  mov: 'video/quicktime',
  webm: 'video/webm',
}

/** Extensões dos mesmos formatos, para o seletor de arquivos. */
export const ACCEPTED_EXTENSIONS = Object.keys(CONTENT_TYPE_BY_EXTENSION).map(
  (extension) => `.${extension}`,
)

/** Limite por arquivo (`MAX_UPLOAD_BYTES`, ARQ §5.12): 100 MB. */
export const MAX_UPLOAD_BYTES = 100 * 1024 * 1024

/** Início de um upload (`UploadInit`). */
export interface UploadInit {
  filename: string
  size_bytes: number
  content_type: AcceptedContentType
}

/** Formulário do POST pré-assinado: `fields` + o arquivo, enviados para `url`. */
export interface UploadForm {
  url: string
  fields: Record<string, string>
}

/** Resposta de `POST /api/files/uploads` (`UploadTicket`). `expires_in` em segundos. */
export interface UploadTicket {
  file_id: string
  upload: UploadForm
  expires_in: number
}

export interface ImageMetadataRead {
  width: number | null
  height: number | null
  color_depth_bits: number | null
  dpi_x: number | null
  dpi_y: number | null
  format: string | null
  is_animated: boolean
  exif: Record<string, unknown> | null
  camera_make: string | null
  camera_model: string | null
  /** Data ISO 8601. */
  taken_at: string | null
  exposure_time: string | null
  f_number: number | null
  iso: number | null
  gps_lat: number | null
  gps_lon: number | null
}

export interface VideoMetadataRead {
  duration_seconds: number | null
  width: number | null
  height: number | null
  fps: number | null
  video_codec: string | null
  audio_codec: string | null
  bitrate: number | null
  container: string | null
}

export interface AudioMetadataRead {
  duration_seconds: number | null
  bitrate: number | null
  sample_rate: number | null
  channels: number | null
  codec: string | null
}

/** Versão de reprodução de um vídeo (`VariantRead`), com URL pré-assinada. */
export interface VariantRead {
  label: string
  width: number
  height: number
  size_bytes: number
  url: string
  is_original: boolean
}

/** Item da listagem do Drive (`FileSummary`). */
export interface FileSummary {
  id: string
  name: string
  media_type: MediaType
  mime_type: string
  size_bytes: number
  status: MediaStatus
  thumbnail_url: string | null
  duration_seconds: number | null
  tags: string[]
  /** Data ISO 8601 em UTC. */
  created_at: string
}

/** Detalhe do arquivo (`FileDetail`): só o bloco do próprio tipo vem preenchido. */
export interface FileDetail extends FileSummary {
  original_filename: string
  description: string | null
  genre: string | null
  error_code: string | null
  /** Data ISO 8601 em UTC. */
  updated_at: string
  /** Data ISO 8601 em UTC. */
  processed_at: string | null
  view_url: string | null
  download_url: string | null
  image: ImageMetadataRead | null
  video: VideoMetadataRead | null
  audio: AudioMetadataRead | null
  variants: VariantRead[]
  /** Rótulo da maior versão ≤ 1080p, ou `null`. */
  default_variant: string | null
}

/** Página da listagem (`FilePage`). */
export interface FilePage {
  items: FileSummary[]
  total: number
  page: number
  page_size: number
}

/** Query de `GET /api/files`; os campos omitidos usam o padrão da API. */
export interface FileListParams {
  type?: MediaType
  /** Até 100 caracteres. */
  q?: string
  tag?: string
  sort?: 'recent' | 'name' | 'size'
  page?: number
  /** 1 a 50, padrão 24. */
  page_size?: number
}

/** Edição parcial (`FileUpdate`): envie só os campos alterados. `tags` substitui a lista. */
export interface FileUpdate {
  name?: string
  description?: string | null
  tags?: string[] | null
  /** Só em áudio e vídeo. */
  genre?: string | null
}

/** Uso da cota (`StorageUsageRead`), em bytes. */
export interface StorageUsageRead {
  used_bytes: number
  quota_bytes: number
}
