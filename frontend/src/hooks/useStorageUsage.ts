import { createContext, useContext } from 'react'
import type { StorageUsageRead } from '../types/media.ts'

/** Estado da cota exposto por `useStorageUsage()`. */
export interface StorageUsageContextValue {
  /** Uso atual, ou `null` enquanto carrega ou se a busca falhou. */
  usage: StorageUsageRead | null
  isLoading: boolean
  /** `true` se a última busca falhou. */
  hasError: boolean
  /**
   * Busca o uso de novo (ex.: depois de um upload ou de uma exclusão) e o devolve;
   * `null` se a busca falhar.
   */
  refresh: () => Promise<StorageUsageRead | null>
}

/**
 * Contexto da cota, preenchido pelo `StorageUsageProvider` (contexts/StorageUsageContext.tsx)
 * dentro do `DashboardLayout`. Fica fora do arquivo do provider pelo Fast Refresh, como o `AuthContext`.
 */
export const StorageUsageContext = createContext<StorageUsageContextValue | null>(null)

/** Acessa o uso da cota e o `refresh()`. Exige o `StorageUsageProvider`. */
export function useStorageUsage(): StorageUsageContextValue {
  const context = useContext(StorageUsageContext)
  if (!context) throw new Error('useStorageUsage precisa estar dentro de <StorageUsageProvider>')
  return context
}
