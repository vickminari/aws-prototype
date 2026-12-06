import { useState, type KeyboardEvent } from 'react'
import { MAX_TAG_LENGTH, MAX_TAGS, normalizeTag } from '../../schemas/fileSchemas.ts'
import { FormField } from '../forms/FormField.tsx'

interface TagInputProps {
  value: string[]
  onChange: (tags: string[]) => void
  error?: string
}

/**
 * Tags em chips: Enter ou vírgula adiciona (minúsculas, sem repetir), × remove e Backspace
 * no campo vazio apaga a última. Até 10 tags de até 40 caracteres, como a API.
 */
export function TagInput({ value, onChange, error }: TagInputProps) {
  const [draft, setDraft] = useState('')
  const isFull = value.length >= MAX_TAGS

  function addDraft() {
    const tag = normalizeTag(draft)
    setDraft('')
    if (tag && !value.includes(tag) && !isFull) onChange([...value, tag])
  }

  function handleKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'Enter' || event.key === ',') {
      // Enter não envia o formulário: só fecha a tag
      event.preventDefault()
      addDraft()
    } else if (event.key === 'Backspace' && draft === '' && value.length > 0) {
      onChange(value.slice(0, -1))
    }
  }

  return (
    <FormField
      label="Tags"
      error={error}
      hint={`Enter ou vírgula para adicionar · ${value.length}/${MAX_TAGS}`}
    >
      {(controlProps) => (
        <div
          className={`flex flex-wrap items-center gap-1.5 rounded-md border px-2 py-1.5 focus-within:outline-2 focus-within:outline-blue-600 ${error ? 'border-red-500' : 'border-slate-300 dark:border-slate-700'}`}
        >
          {value.length > 0 && (
            <ul className="contents">
              {value.map((tag) => (
                <li
                  key={tag}
                  className="flex items-center gap-1 rounded-full bg-blue-50 dark:bg-blue-950 py-0.5 pr-1 pl-2.5 text-xs font-medium text-blue-700 dark:text-blue-300"
                >
                  {tag}
                  <button
                    type="button"
                    onClick={() => onChange(value.filter((item) => item !== tag))}
                    aria-label={`Remover a tag ${tag}`}
                    className="rounded-full px-1 hover:bg-blue-100 dark:hover:bg-blue-900 focus-visible:outline-2 focus-visible:outline-blue-600"
                  >
                    ×
                  </button>
                </li>
              ))}
            </ul>
          )}
          <input
            {...controlProps}
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={handleKeyDown}
            onBlur={addDraft}
            disabled={isFull}
            maxLength={MAX_TAG_LENGTH}
            placeholder={isFull ? 'Limite de 10 tags' : 'Nova tag'}
            className="min-w-24 flex-1 bg-transparent py-0.5 text-sm outline-none placeholder:text-slate-500 dark:placeholder:text-slate-400 disabled:cursor-not-allowed"
          />
        </div>
      )}
    </FormField>
  )
}
