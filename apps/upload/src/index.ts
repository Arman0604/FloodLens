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

const app = new Hono()

app.get('/api/blob-upload', (c) => {
  const configured = Boolean(process.env.BLOB_READ_WRITE_TOKEN)
  return c.json({ configured, access: blobAccess() })
})

app.post('/api/blob-upload', async (c) => {
  if (!process.env.BLOB_READ_WRITE_TOKEN) {
    return c.json(
      {
        message:
          'Vercel Blob is not connected yet. Add a Blob store in Vercel Dashboard → Storage and redeploy.',
      },
      503,
    )
  }

  let body: HandleUploadBody
  try {
    body = (await c.req.json()) as HandleUploadBody
  } catch {
    return c.json({ message: 'Invalid upload request.' }, 400)
  }

  try {
    const result = await handleUpload({
      body,
      request: c.req.raw,
      onBeforeGenerateToken: async (pathname) => {
        if (
          !pathname.startsWith('custom-uploads/') ||
          pathname.includes('..') ||
          !/\.tiff?$/i.test(pathname)
        ) {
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
