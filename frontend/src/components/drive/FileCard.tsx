import { Link } from 'react-router'
import type { FileSummary } from '../../types/media.ts'
import { formatBytes } from '../../utils/formatBytes.ts'
import { formatDate } from '../../utils/formatDate.ts'
import { formatDuration } from '../../utils/formatDuration.ts'
import { MediaTypeIcon } from './MediaTypeIcon.tsx'
import { StatusBadge } from './StatusBadge.tsx'

/** Cartão de um arquivo na grade; abre a visualização em `/dashboard/files/:id`. */
export function FileCard({ file }: { file: FileSummary }) {
  return (
    <Link
      to={`/dashboard/files/${file.id}`}
      className="group flex h-full flex-col overflow-hidden rounded-lg border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 shadow-sm transition-shadow hover:shadow-md focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600"
    >
      <div className="relative flex aspect-video items-center justify-center bg-slate-100 dark:bg-slate-800 text-slate-400 dark:text-slate-500">
        {file.thumbnail_url ? (
          <img
            src={file.thumbnail_url}
            alt={file.name}
            loading="lazy"
            className="size-full object-cover"
          />
        ) : (
          <MediaTypeIcon type={file.media_type} className="size-10" />
        )}
        {file.duration_seconds !== null && (
          <span className="absolute right-2 bottom-2 rounded bg-slate-900/80 px-1.5 py-0.5 text-xs font-medium text-white">
            {formatDuration(file.duration_seconds)}
          </span>
        )}
      </div>
      <div className="flex flex-1 flex-col gap-1 p-3">
        <p
          title={file.name}
          className="truncate text-sm font-medium text-slate-900 dark:text-slate-100 group-hover:text-blue-700 dark:group-hover:text-blue-300"
        >
          {file.name}
        </p>
        <p className="flex flex-wrap gap-x-2 text-xs text-slate-500 dark:text-slate-400">
          <span>{formatBytes(file.size_bytes)}</span>
          <span>{formatDate(file.created_at)}</span>
        </p>
        <div className="mt-auto pt-1 empty:hidden">
          <StatusBadge status={file.status} />
        </div>
      </div>
    </Link>
  )
}
