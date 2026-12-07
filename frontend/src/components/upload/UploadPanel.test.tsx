import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { StorageUsageProvider } from '../../contexts/StorageUsageContext.tsx'
import { UploadProvider } from '../../contexts/UploadContext.tsx'
import * as mediaService from '../../services/mediaService.ts'
import { makeApiError } from '../../test/apiError.ts'
import type { FileDetail, UploadTicket } from '../../types/media.ts'
import { onFilesChanged } from '../../utils/filesChanged.ts'
import { NewButton } from './NewButton.tsx'
import { UploadDropzone } from './UploadDropzone.tsx'
import { UploadPanel } from './UploadPanel.tsx'

vi.mock('../../services/mediaService.ts')

const MB = 1024 * 1024

const ticket: UploadTicket = {
  file_id: '0b7d5a8e-6c1f-4d0e-9a51-2f6f9f3c1a10',
  upload: { url: 'https://bucket.example/', fields: { key: 'users/u/images/f/original.jpg' } },
  expires_in: 900,
}

/** Arquivo com o tamanho informado, sem alocar os bytes. */
function makeFile(name: string, sizeBytes: number) {
  const file = new File(['x'], name)
  Object.defineProperty(file, 'size', { value: sizeBytes })
  return file
}

function mockUsage(usedBytes: number) {
  vi.mocked(mediaService.getStorageUsage).mockResolvedValue({
    used_bytes: usedBytes,
    quota_bytes: 100 * MB,
  })
}

function renderUpload() {
  render(
    <StorageUsageProvider>
      <UploadProvider>
        <NewButton />
        <UploadDropzone />
        <UploadPanel />
      </UploadProvider>
    </StorageUsageProvider>,
  )
  // applyAccept: false simula quem escolhe "todos os arquivos" no seletor ou arrasta
  const user = userEvent.setup({ applyAccept: false })
  const choose = (...files: File[]) => user.upload(screen.getByTestId('seletor-de-arquivos'), files)
  return { user, choose }
}

describe('UploadPanel', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    mockUsage(10 * MB)
    vi.mocked(mediaService.initUpload).mockResolvedValue(ticket)
    vi.mocked(mediaService.uploadToS3).mockResolvedValue(undefined)
    vi.mocked(mediaService.completeUpload).mockResolvedValue({ id: ticket.file_id } as FileDetail)
    vi.mocked(mediaService.deleteFile).mockResolvedValue(undefined)
  })

  it('não aparece sem envios', () => {
    renderUpload()

    expect(screen.queryByRole('region', { name: 'Envios' })).not.toBeInTheDocument()
  })

  it('recusa arquivo de tipo inválido sem chamar a API', async () => {
    const { choose } = renderUpload()

    await choose(makeFile('notas.txt', 1024))

    expect(await screen.findByRole('alert')).toHaveTextContent(/Formato não aceito/)
    expect(screen.getByRole('heading', { name: '1 envio com erro' })).toBeInTheDocument()
    expect(mediaService.initUpload).not.toHaveBeenCalled()
  })

  it('recusa arquivo acima de 100 MB sem chamar a API', async () => {
    const { choose } = renderUpload()

    await choose(makeFile('filme.mp4', 100 * MB + 1))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'O arquivo passa do limite de 100 MB.',
    )
    expect(mediaService.initUpload).not.toHaveBeenCalled()
  })

  it('recusa arquivo maior que o espaço livre da cota', async () => {
    mockUsage(99 * MB)
    const { choose } = renderUpload()

    await choose(makeFile('praia.jpg', 2 * MB))

    expect(await screen.findByRole('alert')).toHaveTextContent('Espaço insuficiente: 1 MB livres.')
    expect(mediaService.initUpload).not.toHaveBeenCalled()
  })

  it('no sucesso, chama os 3 passos na ordem e atualiza o Drive e a cota', async () => {
    const filesChanged = vi.fn()
    const unsubscribe = onFilesChanged(filesChanged)
    const { choose } = renderUpload()
    const file = makeFile('Praia.JPG', 2 * MB)

    await choose(file)

    expect(await screen.findByText('Enviado')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '1 envio concluído' })).toBeInTheDocument()
    expect(mediaService.initUpload).toHaveBeenCalledWith({
      filename: 'Praia.JPG',
      size_bytes: 2 * MB,
      content_type: 'image/jpeg',
    })
    expect(mediaService.uploadToS3).toHaveBeenCalledWith(ticket, file, expect.any(Function))
    expect(mediaService.completeUpload).toHaveBeenCalledWith(ticket.file_id)
    const [init] = vi.mocked(mediaService.initUpload).mock.invocationCallOrder
    const [s3] = vi.mocked(mediaService.uploadToS3).mock.invocationCallOrder
    const [complete] = vi.mocked(mediaService.completeUpload).mock.invocationCallOrder
    expect(init).toBeLessThan(s3)
    expect(s3).toBeLessThan(complete)
    expect(filesChanged).toHaveBeenCalledOnce()
    // Ao montar, antes do envio e depois dele
    await waitFor(() => expect(mediaService.getStorageUsage).toHaveBeenCalledTimes(3))
    unsubscribe()
  })

  it('mostra o progresso enquanto envia e só deixa fechar no fim', async () => {
    let finishS3 = () => {}
    vi.mocked(mediaService.uploadToS3).mockImplementation((_ticket, _file, onProgress) => {
      onProgress?.(40)
      return new Promise((resolve) => {
        finishS3 = resolve
      })
    })
    const { user, choose } = renderUpload()

    await choose(makeFile('clipe.mp4', 5 * MB))

    expect(
      await screen.findByRole('progressbar', { name: 'Progresso de clipe.mp4' }),
    ).toHaveAttribute('aria-valuenow', '40')
    expect(screen.getByRole('heading', { name: 'Enviando 1 item' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Fechar' })).not.toBeInTheDocument()

    finishS3()
    expect(await screen.findByText('Enviado')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Fechar' }))
    expect(screen.queryByRole('region', { name: 'Envios' })).not.toBeInTheDocument()
  })

  it('erro 413 da API mostra a mensagem de cota com o espaço livre atual', async () => {
    vi.mocked(mediaService.initUpload).mockImplementation(async () => {
      // Outra aba ocupou a cota entre a checagem local e a iniciação
      mockUsage(99.5 * MB)
      throw makeApiError(413, {
        detail: 'Cota de armazenamento excedida',
        code: 'QUOTA_EXCEEDED',
      })
    })
    const { choose } = renderUpload()

    await choose(makeFile('praia.jpg', 2 * MB))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Espaço insuficiente: 512 KB livres.',
    )
    expect(mediaService.uploadToS3).not.toHaveBeenCalled()
  })

  it('traduz FILE_TOO_LARGE e UNSUPPORTED_FILE da API', async () => {
    vi.mocked(mediaService.initUpload).mockRejectedValueOnce(
      makeApiError(422, { detail: 'O arquivo passa do tamanho', code: 'FILE_TOO_LARGE' }),
    )
    vi.mocked(mediaService.completeUpload).mockRejectedValueOnce(
      makeApiError(422, { detail: 'Tipo de arquivo não suportado', code: 'UNSUPPORTED_FILE' }),
    )
    const { choose } = renderUpload()

    await choose(makeFile('grande.png', MB), makeFile('falso.png', MB))

    await waitFor(() => expect(screen.getAllByRole('alert')).toHaveLength(2))
    const [tooLarge, unsupported] = screen.getAllByRole('alert')
    expect(tooLarge).toHaveTextContent('O arquivo passa do limite de 100 MB.')
    expect(unsupported).toHaveTextContent(
      'O conteúdo do arquivo não corresponde a um formato aceito.',
    )
    expect(screen.getByRole('heading', { name: '2 envios com erro' })).toBeInTheDocument()
  })

  it('se o envio ao S3 falha, devolve a cota reservada', async () => {
    vi.mocked(mediaService.uploadToS3).mockRejectedValue(new Error('403'))
    const { choose } = renderUpload()

    await choose(makeFile('praia.jpg', MB))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'O envio falhou ou expirou. Tente de novo.',
    )
    expect(mediaService.deleteFile).toHaveBeenCalledWith(ticket.file_id)
    expect(mediaService.completeUpload).not.toHaveBeenCalled()
  })

  it('envia vários arquivos, um de cada vez, e separa os recusados', async () => {
    const { choose } = renderUpload()

    await choose(makeFile('a.png', MB), makeFile('b.exe', MB), makeFile('c.mp3', MB))

    expect(
      await screen.findByRole('heading', { name: '1 de 3 envios com erro' }),
    ).toBeInTheDocument()
    expect(screen.getAllByText('Enviado')).toHaveLength(2)
    expect(vi.mocked(mediaService.initUpload).mock.calls.map(([data]) => data.filename)).toEqual([
      'a.png',
      'c.mp3',
    ])
  })

  it('arrastar mostra "Solte para enviar" e soltar põe os arquivos na fila', async () => {
    renderUpload()
    const file = makeFile('praia.jpg', MB)
    const dataTransfer = { types: ['Files'], files: [file] }

    fireEvent.dragEnter(window, { dataTransfer })
    expect(screen.getByText('Solte para enviar')).toBeInTheDocument()

    fireEvent.drop(window, { dataTransfer })
    expect(screen.queryByText('Solte para enviar')).not.toBeInTheDocument()
    expect(await screen.findByText('Enviado')).toBeInTheDocument()
    expect(mediaService.uploadToS3).toHaveBeenCalledWith(ticket, file, expect.any(Function))
  })

  it('ignora o arrasto que não traz arquivos (ex.: texto selecionado)', () => {
    renderUpload()

    fireEvent.dragEnter(window, { dataTransfer: { types: ['text/plain'], files: [] } })

    expect(screen.queryByText('Solte para enviar')).not.toBeInTheDocument()
  })
})
