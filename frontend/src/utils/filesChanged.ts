/**
 * Aviso de que a lista de arquivos mudou fora da tela que a mostra (#76): o upload chama
 * `notifyFilesChanged()` e o `useFiles` busca de novo as páginas já carregadas.
 */
const listeners = new Set<() => void>()

/** Registra um ouvinte; devolve a função que o remove. */
export function onFilesChanged(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

export function notifyFilesChanged(): void {
  listeners.forEach((listener) => listener())
}
