import type { AxiosAdapter, InternalAxiosRequestConfig } from 'axios'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { UploadTicket } from '../types/media.ts'
import { api } from './api.ts'
import { initUpload, s3Client, uploadToS3 } from './mediaService.ts'

const ticket: UploadTicket = {
  file_id: '0b7d5a8e-6c1f-4d0e-9a51-2f6f9f3c1a10',
  upload: {
    url: 'https://proto2-media-exemplo.s3.amazonaws.com/',
    fields: { key: 'users/u/images/f/original.jpg', 'Content-Type': 'image/jpeg', policy: 'abc' },
  },
  expires_in: 900,
}

/** Adapter falso: responde sem rede e guarda a config de cada requisição. */
function fakeAdapter(data: (config: InternalAxiosRequestConfig) => unknown) {
  return vi.fn<AxiosAdapter>(async (config) => ({
    data: data(config),
    status: 200,
    statusText: 'OK',
    headers: {},
    config,
  }))
}

describe('mediaService', () => {
  const originalApiAdapter = api.defaults.adapter
  const originalS3Adapter = s3Client.defaults.adapter

  beforeEach(() => {
    api.defaults.adapter = fakeAdapter((config) =>
      config.url === '/auth/csrf' ? { csrf_token: 'csrf-token' } : ticket,
    )
  })

  afterEach(() => {
    api.defaults.adapter = originalApiAdapter
    s3Client.defaults.adapter = originalS3Adapter
  })

  it('envia ao S3 sem X-CSRF-Token e sem cookies, com o arquivo por último', async () => {
    const s3Adapter = fakeAdapter(() => '')
    s3Client.defaults.adapter = s3Adapter
    // A iniciação passa pela `api` e leva o CSRF; o envio ao S3 não pode levar.
    await initUpload({ filename: 'praia.jpg', size_bytes: 4, content_type: 'image/jpeg' })
    const file = new File(['abcd'], 'praia.jpg', { type: 'image/jpeg' })

    await uploadToS3(ticket, file)

    const config = s3Adapter.mock.calls[0][0]
    expect(config.url).toBe(ticket.upload.url)
    expect(config.method).toBe('post')
    expect(config.withCredentials).toBe(false)
    expect(config.headers.has('X-CSRF-Token')).toBe(false)
    const form = config.data as FormData
    expect([...form.keys()]).toEqual(['key', 'Content-Type', 'policy', 'file'])
    expect(form.get('file')).toBe(file)
  })

  it('a iniciação do upload leva o X-CSRF-Token', async () => {
    const adapter = api.defaults.adapter as ReturnType<typeof fakeAdapter>

    await initUpload({ filename: 'praia.jpg', size_bytes: 4, content_type: 'image/jpeg' })

    const upload = adapter.mock.calls.find(([config]) => config.url === '/files/uploads')
    expect(upload?.[0].headers.get('X-CSRF-Token')).toBe('csrf-token')
  })

  it('informa o progresso em porcentagem', async () => {
    s3Client.defaults.adapter = vi.fn<AxiosAdapter>(async (config) => {
      config.onUploadProgress?.({ loaded: 1, total: 4, bytes: 1, lengthComputable: true })
      config.onUploadProgress?.({ loaded: 4, total: 4, bytes: 3, lengthComputable: true })
      return { data: '', status: 204, statusText: 'No Content', headers: {}, config }
    })
    const onProgress = vi.fn()

    await uploadToS3(ticket, new File(['abcd'], 'praia.jpg'), onProgress)

    expect(onProgress.mock.calls).toEqual([[25], [100]])
  })
})
