const pad = (value: number) => String(value).padStart(2, '0')

/** Duração de áudio/vídeo, ex.: `65` → `"1:05"`, `3725` → `"1:02:05"`. */
export function formatDuration(seconds: number): string {
  const total = Math.max(0, Math.round(seconds))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const rest = total % 60
  return hours > 0 ? `${hours}:${pad(minutes)}:${pad(rest)}` : `${minutes}:${pad(rest)}`
}
