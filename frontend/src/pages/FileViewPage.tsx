import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { toast } from 'sonner'
import { FileEditForm } from '../components/file/FileEditForm.tsx'
import { FilePreview } from '../components/file/FilePreview.tsx'
import { FileProperties } from '../components/file/FileProperties.tsx'
import { Button } from '../components/ui/Button.tsx'
import { Card } from '../components/ui/Card.tsx'
import { ConfirmDialog } from '../components/ui/ConfirmDialog.tsx'
import { Spinner } from '../components/ui/Spinner.tsx'
import { useFileDetail } from '../hooks/useFileDetail.ts'
import { useStorageUsage } from '../hooks/useStorageUsage.ts'
import { deleteFile } from '../services/mediaService.ts'
import { getApiError } from '../utils/apiError.ts'

const backLinkClasses =
  'inline-flex items-center gap-1 text-sm font-medium text-blue-600 dark:text-blue-400 hover:underline focus-visible:outline-2 focus-visible:outline-blue-600'

function BackLink({ children = '← Meu Drive' }: { children?: string }) {
  return (
    <Link to="/dashboard" className={backLinkClasses}>
      {children}
    </Link>
  )
}

/** Conteúdo de um arquivo; a página troca a `key` quando o id da URL muda. */
function FileView({ fileId }: { fileId: string }) {
  const { file, isLoading, error, retry, refresh, replaceFile } = useFileDetail(fileId)
  const { refresh: refreshStorage } = useStorageUsage()
  const navigate = useNavigate()
  const [isConfirmOpen, setIsConfirmOpen] = useState(false)
  const [isDeleting, setIsDeleting] = useState(false)

  async function handleDelete() {
    setIsDeleting(true)
    try {
      await deleteFile(fileId)
    } catch (reason) {
      // 404: outro dispositivo já excluiu; segue como excluído
      if (getApiError(reason).status !== 404) {
        toast.error('Não foi possível excluir o arquivo.')
        setIsDeleting(false)
        setIsConfirmOpen(false)
        return
      }
    }
    void refreshStorage()
    toast.success('Arquivo excluído.')
    navigate('/dashboard', { replace: true })
  }

  if (isLoading) {
    return (
      <div className="flex justify-center py-16 text-slate-500 dark:text-slate-400">
        <Spinner label="Carregando arquivo" />
      </div>
    )
  }

  if (error === 'not_found') {
    return (
      <Card className="page-enter mx-auto max-w-md text-center">
        <h1 className="text-2xl font-semibold text-slate-900 dark:text-slate-100">
          Arquivo não encontrado
        </h1>
        <p className="mt-2 text-sm text-slate-500 dark:text-slate-400">
          Ele pode ter sido excluído ou o link está incorreto.
        </p>
        <div className="mt-4">
          <BackLink>Voltar ao Meu Drive</BackLink>
        </div>
      </Card>
    )
  }

  if (error || !file) {
    return (
      <div
        role="alert"
        className="page-enter mx-auto flex max-w-md flex-col items-center gap-3 rounded-lg border border-red-200 dark:border-red-900 bg-red-50 dark:bg-red-950 px-6 py-12 text-center"
      >
        <p className="text-sm text-red-700 dark:text-red-300">
          Não foi possível carregar o arquivo.
        </p>
        <Button variant="secondary" onClick={retry}>
          Tentar de novo
        </Button>
      </div>
    )
  }

  return (
    <div className="page-enter flex flex-col gap-6">
      <div className="flex flex-col gap-3">
        <BackLink />
        <div className="flex flex-wrap items-start justify-between gap-3">
          <h1 className="min-w-0 break-words text-2xl font-semibold text-slate-900 dark:text-slate-100">
            {file.name}
          </h1>
          <div className="flex shrink-0 gap-2">
            {file.download_url && (
              <a
                href={file.download_url}
                className="inline-flex items-center justify-center rounded-md border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 px-4 py-2 text-sm font-medium text-slate-700 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600"
              >
                Baixar
              </a>
            )}
            <Button variant="danger" onClick={() => setIsConfirmOpen(true)}>
              Excluir
            </Button>
          </div>
        </div>
      </div>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_22rem]">
        {/* A prévia tem a altura do conteúdo e acompanha a rolagem no desktop */}
        <div className="min-w-0 lg:sticky lg:top-8 lg:self-start">
          <FilePreview file={file} onRefresh={refresh} />
        </div>
        <div className="flex flex-col gap-6">
          <FileProperties file={file} />
          <FileEditForm file={file} onSaved={replaceFile} />
        </div>
      </div>

      {isConfirmOpen && (
        <ConfirmDialog
          title="Excluir arquivo?"
          confirmLabel="Excluir"
          onConfirm={() => void handleDelete()}
          onCancel={() => setIsConfirmOpen(false)}
          isConfirming={isDeleting}
        >
          <p>
            “{file.name}” será apagado de vez, com a miniatura e as versões. O espaço volta para a
            sua cota.
          </p>
        </ConfirmDialog>
      )}
    </div>
  )
}

/** Visualização do arquivo (ARQ §7.9, #77): prévia, propriedades, edição, download e exclusão. */
export function FileViewPage() {
  const { id = '' } = useParams()
  return <FileView key={id} fileId={id} />
}
