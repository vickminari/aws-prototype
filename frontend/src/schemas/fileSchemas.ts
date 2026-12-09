import { z } from 'zod'

/** Limites do `FileUpdate` (backend/app/schemas/file.py, ARQ §5.5). */
export const FILE_NAME_MAX_LENGTH = 255
export const FILE_DESCRIPTION_MAX_LENGTH = 2000
export const FILE_GENRE_MAX_LENGTH = 50
export const MAX_TAGS = 10
export const MAX_TAG_LENGTH = 40

/** Edição do arquivo: nome, descrição, tags e gênero (este só em áudio e vídeo). */
export const fileEditSchema = z.object({
  name: z
    .string()
    .trim()
    .min(1, 'Informe o nome')
    .max(FILE_NAME_MAX_LENGTH, `Use no máximo ${FILE_NAME_MAX_LENGTH} caracteres`),
  description: z
    .string()
    .max(FILE_DESCRIPTION_MAX_LENGTH, `Use no máximo ${FILE_DESCRIPTION_MAX_LENGTH} caracteres`),
  tags: z
    .array(z.string().min(1).max(MAX_TAG_LENGTH))
    .max(MAX_TAGS, `Use no máximo ${MAX_TAGS} tags`),
  genre: z
    .string()
    .trim()
    .max(FILE_GENRE_MAX_LENGTH, `Use no máximo ${FILE_GENRE_MAX_LENGTH} caracteres`),
})

export type FileEditFormData = z.infer<typeof fileEditSchema>

/** Normaliza uma tag como a API (minúsculas, sem espaços nas pontas). */
export function normalizeTag(tag: string): string {
  return tag.trim().toLowerCase()
}
