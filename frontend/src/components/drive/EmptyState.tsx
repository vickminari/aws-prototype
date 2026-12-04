interface EmptyStateProps {
  /** Há busca ou filtro de tipo ativo: o vazio é "nada encontrado", não "drive vazio". */
  isFiltered: boolean
}

/** Drive sem arquivos: convite para enviar o primeiro, ou aviso de busca sem resultado. */
export function EmptyState({ isFiltered }: EmptyStateProps) {
  return (
    <div className="page-enter flex flex-col items-center gap-2 rounded-lg border border-dashed border-slate-300 dark:border-slate-700 px-6 py-16 text-center">
      <svg
        aria-hidden="true"
        viewBox="0 0 24 24"
        fill="none"
        className="size-10 text-slate-400 dark:text-slate-500"
      >
        <path
          d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinejoin="round"
        />
      </svg>
      <p className="font-medium text-slate-700 dark:text-slate-300">
        {isFiltered ? 'Nenhum arquivo encontrado' : 'Nenhum arquivo ainda — use o botão Novo'}
      </p>
      {isFiltered && (
        <p className="text-sm text-slate-500 dark:text-slate-400">
          Tente outro termo ou outro filtro.
        </p>
      )}
    </div>
  )
}
