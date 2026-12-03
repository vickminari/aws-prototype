import { useSearchParams } from 'react-router'
import { PlaceholderPage } from '../components/PlaceholderPage.tsx'
import { MEDIA_TYPE_LABELS, parseMediaType } from '../utils/mediaType.ts'

/** "Meu Drive" (ARQ §7.9). Provisória: só mostra o filtro da URL até a #75. */
export function DrivePage() {
  const [searchParams] = useSearchParams()
  const type = parseMediaType(searchParams.get('type'))
  const query = searchParams.get('q')

  return (
    <PlaceholderPage title={type ? MEDIA_TYPE_LABELS[type] : 'Meu Drive'} issue={75}>
      {query && (
        <p className="mt-2 text-sm text-slate-700 dark:text-slate-300">Pesquisa: “{query}”</p>
      )}
    </PlaceholderPage>
  )
}
