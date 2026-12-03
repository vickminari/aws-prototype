const UNITS = ['B', 'KB', 'MB', 'GB']

const numberFormatter = new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 1 })

/** Tamanho legível em base 1024, como a cota (ARQ §5.12), ex.: `104857600` → `"100 MB"`. */
export function formatBytes(bytes: number): string {
  let value = bytes
  let unit = 0
  while (value >= 1024 && unit < UNITS.length - 1) {
    value /= 1024
    unit += 1
  }
  return `${numberFormatter.format(value)} ${UNITS[unit]}`
}
