import { describe, expect, it } from 'vitest'
import {
  formatBitrate,
  formatChannels,
  formatExposure,
  formatFps,
  formatSampleRate,
  processingErrorMessage,
} from './formatMedia.ts'

describe('formatMedia', () => {
  it('formata a taxa de bits em kbps', () => {
    expect(formatBitrate(128000)).toBe('128 kbps')
    expect(formatBitrate(2500000)).toBe('2.500 kbps')
  })

  it('formata a taxa de amostragem em kHz', () => {
    expect(formatSampleRate(44100)).toBe('44,1 kHz')
    expect(formatSampleRate(48000)).toBe('48 kHz')
  })

  it('descreve os canais de áudio', () => {
    expect(formatChannels(1)).toBe('Mono')
    expect(formatChannels(2)).toBe('Estéreo')
    expect(formatChannels(6)).toBe('6 canais')
  })

  it('formata a exposição como fração de segundo', () => {
    expect(formatExposure('0.004')).toBe('1/250 s')
    expect(formatExposure('0.0333')).toBe('1/30 s')
    expect(formatExposure('1/125')).toBe('1/125 s')
    expect(formatExposure('2')).toBe('2 s')
    expect(formatExposure('0.5')).toBe('0,5 s')
  })

  it('formata os quadros por segundo', () => {
    expect(formatFps(24)).toBe('24 fps')
    expect(formatFps(29.97)).toBe('29,97 fps')
  })

  it('traduz o motivo da falha do processamento', () => {
    expect(processingErrorMessage('VIDEO_TOO_LONG')).toBe('O vídeo passa do limite de 10 minutos.')
    expect(processingErrorMessage('INVALID_MEDIA')).toBe(
      'O arquivo está corrompido ou não pôde ser lido.',
    )
    expect(processingErrorMessage('PROCESSING_ERROR')).toBe('Não foi possível processar o arquivo.')
    expect(processingErrorMessage(null)).toBe('Não foi possível processar o arquivo.')
  })
})
