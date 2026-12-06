import { zodResolver } from '@hookform/resolvers/zod'
import { Controller, useForm, useWatch } from 'react-hook-form'
import { toast } from 'sonner'
import {
  FILE_DESCRIPTION_MAX_LENGTH,
  fileEditSchema,
  type FileEditFormData,
} from '../../schemas/fileSchemas.ts'
import { updateFile } from '../../services/mediaService.ts'
import type { FileDetail, FileUpdate } from '../../types/media.ts'
import { getApiError, getValidationErrors } from '../../utils/apiError.ts'
import { FormField } from '../forms/FormField.tsx'
import { Button } from '../ui/Button.tsx'
import { Card } from '../ui/Card.tsx'
import { Input } from '../ui/Input.tsx'
import { TagInput } from './TagInput.tsx'

const FIELDS = ['name', 'description', 'tags', 'genre'] as const

function toFormValues(file: FileDetail): FileEditFormData {
  return {
    name: file.name,
    description: file.description ?? '',
    tags: file.tags,
    genre: file.genre ?? '',
  }
}

/** Monta o `PATCH` só com o que mudou; texto vazio vira `null` (apaga no backend). */
function getChanges(data: FileEditFormData, file: FileDetail): FileUpdate {
  const changes: FileUpdate = {}
  if (data.name !== file.name) changes.name = data.name
  const description = data.description.trim() || null
  if (description !== file.description) changes.description = description
  if (data.tags.join('\n') !== file.tags.join('\n')) changes.tags = data.tags
  // Gênero só existe em áudio e vídeo; em imagem a API responde 422 INVALID_FILE_GENRE
  if (file.media_type !== 'image') {
    const genre = data.genre || null
    if (genre !== file.genre) changes.genre = genre
  }
  return changes
}

interface FileEditFormProps {
  file: FileDetail
  /** Recebe o detalhe salvo pela API. */
  onSaved: (file: FileDetail) => void
}

/**
 * Edição de nome, descrição, tags e gênero (`PATCH /api/files/{id}`, RF-2.4); envia só os
 * campos alterados e mostra os erros 422 no campo, como o `ProfileForm`.
 */
export function FileEditForm({ file, onSaved }: FileEditFormProps) {
  const {
    register,
    control,
    handleSubmit,
    setError,
    reset,
    formState: { errors, isSubmitting, isDirty },
  } = useForm<FileEditFormData>({
    resolver: zodResolver(fileEditSchema),
    defaultValues: toFormValues(file),
  })
  const description = useWatch({ control, name: 'description' })

  async function onSubmit(data: FileEditFormData) {
    const changes = getChanges(data, file)
    if (Object.keys(changes).length === 0) {
      reset(toFormValues(file))
      return
    }

    try {
      const updated = await updateFile(file.id, changes)
      reset(toFormValues(updated))
      onSaved(updated)
      toast.success('Alterações salvas.')
    } catch (error) {
      const { status, code, detail } = getApiError(error)
      if (code === 'INVALID_FILE_GENRE') setError('genre', { message: detail })
      else if (status === 422) {
        for (const { field, message } of getValidationErrors(error)) {
          const formField = FIELDS.find((name) => name === field)
          if (formField) setError(formField, { message })
        }
      } else if (status !== 401) {
        // 401 já é tratado pelo api.ts: sessão expirada → /login
        toast.error('Não foi possível salvar as alterações. Tente novamente.')
      }
    }
  }

  return (
    <Card>
      <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-100">Editar</h2>
      <form onSubmit={handleSubmit(onSubmit)} noValidate className="mt-4 flex flex-col gap-4">
        <Input label="Nome" error={errors.name?.message} {...register('name')} />
        <FormField
          label="Descrição"
          error={errors.description?.message}
          hint={`${description.length}/${FILE_DESCRIPTION_MAX_LENGTH} caracteres`}
        >
          {(controlProps) => (
            <textarea
              rows={3}
              className={`rounded-md border px-3 py-2 text-sm focus:outline-2 focus:outline-blue-600 ${errors.description ? 'border-red-500' : 'border-slate-300 dark:border-slate-700'}`}
              {...controlProps}
              {...register('description')}
            />
          )}
        </FormField>
        <Controller
          control={control}
          name="tags"
          render={({ field }) => (
            <TagInput value={field.value} onChange={field.onChange} error={errors.tags?.message} />
          )}
        />
        {file.media_type !== 'image' && (
          <Input label="Gênero" error={errors.genre?.message} {...register('genre')} />
        )}
        <Button type="submit" isLoading={isSubmitting} disabled={!isDirty}>
          Salvar alterações
        </Button>
      </form>
    </Card>
  )
}
