// Unidades legíveis das propriedades de mídia (ARQ §5.4), no formato numérico pt-BR.
const integerFormatter = new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 0 })
const decimalFormatter = new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 2 })

/** Taxa de bits em kbps, ex.: `128000` → `"128 kbps"`. */
export function formatBitrate(bitsPerSecond: number): string {
  return `${integerFormatter.format(bitsPerSecond / 1000)} kbps`
}

/** Taxa de amostragem em kHz, ex.: `44100` → `"44,1 kHz"`. */
export function formatSampleRate(hertz: number): string {
  return `${decimalFormatter.format(hertz / 1000)} kHz`
}

/** Canais de áudio, ex.: `2` → `"Estéreo"`. */
export function formatChannels(channels: number): string {
  if (channels === 1) return 'Mono'
  if (channels === 2) return 'Estéreo'
  return `${channels} canais`
}

/** Quadros por segundo, ex.: `29.97` → `"29,97 fps"`. */
export function formatFps(fps: number): string {
  return `${decimalFormatter.format(fps)} fps`
}

/**
 * Tempo de exposição do EXIF (a API envia em segundos, ex.: `"0.004"`), como nas câmeras:
 * abaixo de 0,5 s vira fração, ex.: `"0.004"` → `"1/250 s"`. Valor já em fração é mantido.
 */
export function formatExposure(seconds: string): string {
  const value = Number(seconds)
  if (!Number.isFinite(value) || value <= 0) return `${seconds} s`
  if (value < 0.5) return `1/${Math.round(1 / value)} s`
  return `${decimalFormatter.format(value)} s`
}

const PROCESSING_ERRORS: Record<string, string> = {
  VIDEO_TOO_LONG: 'O vídeo passa do limite de 10 minutos.',
  INVALID_MEDIA: 'O arquivo está corrompido ou não pôde ser lido.',
}

/** Motivo de um arquivo `failed` (`error_code`, ARQ §5.4) em texto para o usuário. */
export function processingErrorMessage(code: string | null): string {
  return (code && PROCESSING_ERRORS[code]) || 'Não foi possível processar o arquivo.'
}
