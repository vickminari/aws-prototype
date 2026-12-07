import { useEffect, useState } from 'react'
import { useUploads } from '../../hooks/useUploads.ts'

function hasFiles(event: DragEvent) {
  return Array.from(event.dataTransfer?.types ?? []).includes('Files')
}

/**
 * Área de soltar do Drive (#76): arrastar arquivos sobre a página mostra "Solte para
 * enviar" e soltar os põe na fila. Não ocupa espaço: escuta a janela inteira.
 */
export function UploadDropzone() {
  const { addFiles } = useUploads()
  const [isDragging, setIsDragging] = useState(false)

  useEffect(() => {
    // dragenter/dragleave disparam a cada elemento filho; o contador sabe quando saiu da janela
    let depth = 0

    function handleDragEnter(event: DragEvent) {
      if (!hasFiles(event)) return
      depth += 1
      setIsDragging(true)
    }
    function handleDragOver(event: DragEvent) {
      // Sem isto o navegador não deixa soltar e abre o arquivo no lugar da página
      if (hasFiles(event)) event.preventDefault()
    }
    function handleDragLeave(event: DragEvent) {
      if (!hasFiles(event)) return
      depth = Math.max(depth - 1, 0)
      if (depth === 0) setIsDragging(false)
    }
    function handleDrop(event: DragEvent) {
      if (!hasFiles(event)) return
      event.preventDefault()
      depth = 0
      setIsDragging(false)
      const files = Array.from(event.dataTransfer?.files ?? [])
      if (files.length > 0) addFiles(files)
    }

    window.addEventListener('dragenter', handleDragEnter)
    window.addEventListener('dragover', handleDragOver)
    window.addEventListener('dragleave', handleDragLeave)
    window.addEventListener('drop', handleDrop)
    return () => {
      window.removeEventListener('dragenter', handleDragEnter)
      window.removeEventListener('dragover', handleDragOver)
      window.removeEventListener('dragleave', handleDragLeave)
      window.removeEventListener('drop', handleDrop)
    }
  }, [addFiles])

  if (!isDragging) return null

  return (
    <div className="pointer-events-none fixed inset-0 z-40 flex items-center justify-center bg-blue-600/20 p-4">
      <p className="rounded-xl border-2 border-dashed border-blue-600 bg-white dark:bg-slate-900 px-10 py-8 text-lg font-semibold text-blue-700 dark:text-blue-300 shadow-lg">
        Solte para enviar
      </p>
    </div>
  )
}
