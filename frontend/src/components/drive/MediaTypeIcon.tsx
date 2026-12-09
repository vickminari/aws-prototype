import type { MediaType } from '../../types/media.ts'

const PATHS: Record<MediaType, string> = {
  image: 'M4 5h16v14H4zM4 16l5-5 4 4 3-3 4 4M15.5 9.5h.01',
  audio: 'M9 18V6l11-2v12M9 18a3 3 0 1 1-6 0 3 3 0 0 1 6 0zM20 16a3 3 0 1 1-6 0 3 3 0 0 1 6 0z',
  video: 'M4 6h11v12H4zM15 10l5-3v10l-5-3',
}

/** Ícone do tipo de mídia, no lugar da miniatura (áudio, ou item ainda sem miniatura). */
export function MediaTypeIcon({ type, className = '' }: { type: MediaType; className?: string }) {
  return (
    <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" className={className}>
      <path
        d={PATHS[type]}
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  )
}
