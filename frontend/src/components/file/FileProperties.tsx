import { useId, type ReactNode } from 'react'
import type {
  AudioMetadataRead,
  FileDetail,
  ImageMetadataRead,
  MediaStatus,
  VideoMetadataRead,
} from '../../types/media.ts'
import { formatBytes } from '../../utils/formatBytes.ts'
import { formatDate } from '../../utils/formatDate.ts'
import { formatDuration } from '../../utils/formatDuration.ts'
import {
  formatBitrate,
  formatChannels,
  formatExposure,
  formatFps,
  formatSampleRate,
} from '../../utils/formatMedia.ts'
import { Card } from '../ui/Card.tsx'

const STATUS_LABELS: Record<MediaStatus, string> = {
  pending_upload: 'Enviando',
  queued: 'Processando',
  processing: 'Processando',
  ready: 'Pronto',
  failed: 'Falhou',
}

const coordinateFormatter = new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 5 })

/** Linha da lista; propriedade sem valor (`null`) não aparece. */
type Row = [label: string, value: ReactNode | null]

function dimensions(width: number | null, height: number | null) {
  return width !== null && height !== null ? `${width} × ${height} px` : null
}

function imageRows(image: ImageMetadataRead): Row[] {
  // A API envia o DPI como número decimal (ex.: 300.0 ou 299.9998)
  const dpiX = image.dpi_x !== null ? Math.round(image.dpi_x) : null
  const dpiY = image.dpi_y !== null ? Math.round(image.dpi_y) : null
  const dpi =
    dpiX === null ? null : dpiX === dpiY || dpiY === null ? `${dpiX} dpi` : `${dpiX} × ${dpiY} dpi`
  const camera = [image.camera_make, image.camera_model].filter(Boolean).join(' ') || null
  const gps =
    image.gps_lat !== null && image.gps_lon !== null ? (
      <a
        href={`https://www.openstreetmap.org/?mlat=${image.gps_lat}&mlon=${image.gps_lon}`}
        target="_blank"
        rel="noopener noreferrer"
        className="text-blue-600 dark:text-blue-400 hover:underline"
      >
        {coordinateFormatter.format(image.gps_lat)}, {coordinateFormatter.format(image.gps_lon)}
      </a>
    ) : null
  return [
    ['Dimensões', dimensions(image.width, image.height)],
    [
      'Profundidade de cor',
      image.color_depth_bits !== null ? `${image.color_depth_bits} bits` : null,
    ],
    ['Resolução', dpi],
    ['Formato', image.format],
    ['Animada', image.is_animated ? 'Sim' : null],
    ['Câmera', camera],
    ['Data da foto', image.taken_at ? formatDate(image.taken_at) : null],
    ['Exposição', image.exposure_time ? formatExposure(image.exposure_time) : null],
    ['Abertura', image.f_number !== null ? `f/${image.f_number}` : null],
    ['Sensibilidade', image.iso !== null ? `ISO ${image.iso}` : null],
    ['Localização', gps],
  ]
}

function videoRows(video: VideoMetadataRead, file: FileDetail): Row[] {
  return [
    ['Duração', video.duration_seconds !== null ? formatDuration(video.duration_seconds) : null],
    ['Resolução', dimensions(video.width, video.height)],
    ['Quadros por segundo', video.fps !== null ? formatFps(video.fps) : null],
    ['Codec de vídeo', video.video_codec],
    ['Codec de áudio', video.audio_codec],
    ['Taxa de bits', video.bitrate !== null ? formatBitrate(video.bitrate) : null],
    // O ffprobe lista os formatos da família, ex.: "mov,mp4,m4a,3gp,3g2,mj2"
    ['Contêiner', video.container?.split(',').join(', ') ?? null],
    ['Versões', file.variants.length ? file.variants.map((item) => item.label).join(', ') : null],
  ]
}

function audioRows(audio: AudioMetadataRead): Row[] {
  return [
    ['Duração', audio.duration_seconds !== null ? formatDuration(audio.duration_seconds) : null],
    ['Taxa de bits', audio.bitrate !== null ? formatBitrate(audio.bitrate) : null],
    ['Taxa de amostragem', audio.sample_rate !== null ? formatSampleRate(audio.sample_rate) : null],
    ['Canais', audio.channels !== null ? formatChannels(audio.channels) : null],
    ['Codec', audio.codec],
  ]
}

/** Propriedades comuns e as do tipo (ARQ §5.4), com unidades legíveis. */
export function FileProperties({ file }: { file: FileDetail }) {
  const titleId = useId()
  const rows: Row[] = [
    ['Tipo', file.mime_type],
    ['Tamanho', formatBytes(file.size_bytes)],
    ['Nome original', file.original_filename],
    ['Enviado em', formatDate(file.created_at)],
    ['Status', STATUS_LABELS[file.status]],
    ...(file.image ? imageRows(file.image) : []),
    ...(file.video ? videoRows(file.video, file) : []),
    ...(file.audio ? audioRows(file.audio) : []),
  ]

  return (
    <Card role="region" aria-labelledby={titleId}>
      <h2 id={titleId} className="text-lg font-semibold text-slate-900 dark:text-slate-100">
        Propriedades
      </h2>
      <dl className="mt-4 grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-2 text-sm">
        {rows
          .filter(([, value]) => value !== null)
          .map(([label, value]) => (
            <div key={label} className="contents">
              <dt className="text-slate-500 dark:text-slate-400">{label}</dt>
              <dd className="break-words text-slate-900 dark:text-slate-100">{value}</dd>
            </div>
          ))}
      </dl>
    </Card>
  )
}
