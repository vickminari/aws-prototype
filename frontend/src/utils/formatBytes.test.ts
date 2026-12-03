import { describe, expect, it } from 'vitest'
import { formatBytes } from './formatBytes.ts'

describe('formatBytes', () => {
  it('usa base 1024 e a unidade adequada', () => {
    expect(formatBytes(0)).toBe('0 B')
    expect(formatBytes(512)).toBe('512 B')
    expect(formatBytes(2048)).toBe('2 KB')
    expect(formatBytes(104857600)).toBe('100 MB')
    expect(formatBytes(3 * 1024 ** 3)).toBe('3 GB')
  })

  it('mostra uma casa decimal com vírgula', () => {
    expect(formatBytes(1.5 * 1024 * 1024)).toBe('1,5 MB')
    expect(formatBytes(99.96 * 1024 * 1024)).toBe('100 MB')
  })
})
