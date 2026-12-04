import type { FileSummary } from '../../types/media.ts'
import { FileCard } from './FileCard.tsx'

/**
 * Grade de cartões: o número de colunas acompanha a largura (2 colunas em 360 px).
 * Cada cartão entra com o `page-enter` (#53) ao aparecer: a lista inteira ao trocar de filtro,
 * só os novos no "Carregar mais"; o polling não repete a animação (a `key` é o id).
 */
export function FileGrid({ files }: { files: FileSummary[] }) {
  return (
    <ul className="grid grid-cols-[repeat(auto-fill,minmax(9rem,1fr))] gap-3 sm:grid-cols-[repeat(auto-fill,minmax(12rem,1fr))] sm:gap-4">
      {files.map((file) => (
        <li key={file.id} className="page-enter">
          <FileCard file={file} />
        </li>
      ))}
    </ul>
  )
}
