import type { FileSummary } from '../../types/media.ts'
import { FileCard } from './FileCard.tsx'

/** Grade de cartões: o número de colunas acompanha a largura (2 colunas em 360 px). */
export function FileGrid({ files }: { files: FileSummary[] }) {
  return (
    <ul className="grid grid-cols-[repeat(auto-fill,minmax(9rem,1fr))] gap-3 sm:grid-cols-[repeat(auto-fill,minmax(12rem,1fr))] sm:gap-4">
      {files.map((file) => (
        <li key={file.id}>
          <FileCard file={file} />
        </li>
      ))}
    </ul>
  )
}
