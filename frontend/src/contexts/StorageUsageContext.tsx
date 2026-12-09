import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { StorageUsageContext, type StorageUsageContextValue } from '../hooks/useStorageUsage.ts'
import { getStorageUsage } from '../services/mediaService.ts'
import type { StorageUsageRead } from '../types/media.ts'

/**
 * Busca o uso da cota ao montar e o compartilha com o layout (barra de cota) e as telas
 * que o alteram (upload #76, exclusão #77), que chamam `refresh()`.
 */
export function StorageUsageProvider({ children }: { children: ReactNode }) {
  const [usage, setUsage] = useState<StorageUsageRead | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [hasError, setHasError] = useState(false)
  // Só a resposta da busca mais recente vale, se duas se cruzarem.
  const lastRequest = useRef(0)

  const refresh = useCallback(() => {
    const request = ++lastRequest.current
    const isLatest = () => request === lastRequest.current
    return getStorageUsage()
      .then((data) => {
        if (isLatest()) {
          setUsage(data)
          setHasError(false)
        }
        return data
      })
      .catch(() => {
        if (isLatest()) setHasError(true)
        return null
      })
      .finally(() => {
        if (isLatest()) setIsLoading(false)
      })
  }, [])

  useEffect(() => {
    void refresh()
  }, [refresh])

  const value = useMemo<StorageUsageContextValue>(
    () => ({ usage, isLoading, hasError, refresh }),
    [usage, isLoading, hasError, refresh],
  )

  return <StorageUsageContext value={value}>{children}</StorageUsageContext>
}
