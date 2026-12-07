import { useRef } from 'react'
import { useUploads } from '../../hooks/useUploads.ts'
import { ACCEPTED_CONTENT_TYPES, ACCEPTED_EXTENSIONS } from '../../types/media.ts'
import { Button } from '../ui/Button.tsx'

const ACCEPT = [...ACCEPTED_CONTENT_TYPES, ...ACCEPTED_EXTENSIONS].join(',')

/** Botão "Novo": abre o seletor de arquivos (vários por vez) e põe a escolha na fila de envios. */
export function NewButton() {
  const { addFiles } = useUploads()
  const inputRef = useRef<HTMLInputElement>(null)

  return (
    <div className="px-3 pt-3">
      <Button onClick={() => inputRef.current?.click()} className="w-full sm:w-auto">
        <svg aria-hidden="true" viewBox="0 0 24 24" className="size-4" fill="none">
          <path d="M12 5v14M5 12h14" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
        </svg>
        Novo
      </Button>
      <input
        ref={inputRef}
        type="file"
        multiple
        accept={ACCEPT}
        hidden
        tabIndex={-1}
        data-testid="seletor-de-arquivos"
        onChange={(event) => {
          const files = Array.from(event.target.files ?? [])
          // Limpa o campo para o mesmo arquivo poder ser escolhido de novo
          event.target.value = ''
          if (files.length > 0) addFiles(files)
        }}
      />
    </div>
  )
}
