import { describe, expect, it } from 'vitest'
import { formatDuration } from './formatDuration.ts'

describe('formatDuration', () => {
  it('formata minutos e segundos', () => {
    expect(formatDuration(0)).toBe('0:00')
    expect(formatDuration(5)).toBe('0:05')
    expect(formatDuration(65)).toBe('1:05')
  })

  it('inclui as horas a partir de 1 h', () => {
    expect(formatDuration(3600)).toBe('1:00:00')
    expect(formatDuration(3725)).toBe('1:02:05')
  })

  it('arredonda as frações de segundo', () => {
    expect(formatDuration(12.6)).toBe('0:13')
  })
})
