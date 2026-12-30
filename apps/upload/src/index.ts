import { issueSignedToken, presignUrl } from '@vercel/blob'
import { handleUpload, type HandleUploadBody } from '@vercel/blob/client'
import { Hono } from 'hono'

const ALLOWED_CONTENT_TYPES = [
  'image/tiff',
  'image/x-tiff',
  'application/octet-stream',
]
const MAX_BYTES = 64 * 1024 * 1024

function blobAccess(): 'private' | 'public' {
  return process.env.BLOB_ACCESS === 'public' ? 'public' : 'private'
}

function uploadMode(): 'client-token' | 'presigned' | null {
  if (process.env.BLOB_READ_WRITE_TOKEN) return 'client-token'
  if (process.env.BLOB_STORE_ID) return 'presigned'
  return null
}

function validUploadPath(pathname: string): boolean {
  return (
    pathname.startsWith('custom-uploads/') &&
    !pathname.includes('..') &&
    /\.tiff?$/i.test(pathname)
  )
}

function toPresignedPayload(presignedUrl: string) {
  const parsed = new URL(presignedUrl)
  const delegationToken = parsed.searchParams.get('vercel-blob-delegation') ?? ''
  const signature = parsed.searchParams.get('vercel-blob-signature') ?? ''
  if (!delegationToken || !signature) {
    throw new Error('Could not generate a valid presigned Blob upload URL.')
  }
  const params: Record<string, string> = {}
  for (const [key, value] of parsed.searchParams.entries()) {
    if (
      key === 'pathname' ||
      key === 'vercel-blob-delegation' ||
      key === 'vercel-blob-signature'
    ) {
      continue
    }
    params[key] = value
  }
  return { delegationToken, signature, params }
}

const app = new Hono()

app.get('/api/blob-upload', (c) => {
  const mode = uploadMode()
  return c.json({
    configured: mode !== null,
    access: blobAccess(),
    mode,
    hasToken: Boolean(process.env.BLOB_READ_WRITE_TOKEN),
    hasStoreId: Boolean(process.env.BLOB_STORE_ID),
  })
})

app.post('/api/blob-upload', async (c) => {
  const mode = uploadMode()
  if (!mode) {
    return c.json(
      {
        message:
          'Vercel Blob is not connected yet. Add a Blob store in Vercel Dashboard → Storage and redeploy.',
      },
      503,
    )
  }

  let rawBody: Record<string, unknown>
  try {
    rawBody = (await c.req.json()) as Record<string, unknown>
  } catch {
    return c.json({ message: 'Invalid upload request.' }, 400)
  }

  try {
    if (rawBody.type === 'blob.generate-presigned-url') {
      const payload = rawBody.payload as { pathname?: unknown } | undefined
      const pathname = typeof payload?.pathname === 'string' ? payload.pathname : ''
      if (!validUploadPath(pathname)) {
        return c.json({ message: 'Only GeoTIFF files (.tif or .tiff) may be uploaded.' }, 400)
      }
      const signed = await issueSignedToken({
        pathname,
        operations: ['put'],
        allowedContentTypes: ALLOWED_CONTENT_TYPES,
        maximumSizeInBytes: MAX_BYTES,
      })
      const { presignedUrl } = await presignUrl(signed, {
        operation: 'put',
        pathname,
        access: blobAccess(),
        allowedContentTypes: ALLOWED_CONTENT_TYPES,
        maximumSizeInBytes: MAX_BYTES,
        addRandomSuffix: true,
      })
      return c.json({
        type: 'blob.generate-presigned-url',
        presignedUrlPayload: toPresignedPayload(presignedUrl),
      })
    }

    const result = await handleUpload({
      body: rawBody as unknown as HandleUploadBody,
      request: c.req.raw,
      onBeforeGenerateToken: async (pathname) => {
        if (!validUploadPath(pathname)) {
          throw new Error('Only GeoTIFF files (.tif or .tiff) may be uploaded.')
        }
        return {
          allowedContentTypes: ALLOWED_CONTENT_TYPES,
          maximumSizeInBytes: MAX_BYTES,
          addRandomSuffix: true,
        }
      },
    })
    return c.json(result)
  } catch (err) {
    const message = err instanceof Error ? err.message : 'Unable to authorize GeoTIFF upload.'
    return c.json({ message }, 400)
  }
})

export default app
