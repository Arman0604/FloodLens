import { handleUpload, type HandleUploadBody } from '@vercel/blob/client'

const ALLOWED_CONTENT_TYPES = [
  'image/tiff',
  'image/x-tiff',
  'application/octet-stream',
]
const MAX_BYTES = 64 * 1024 * 1024

function blobAccess(): 'private' | 'public' {
  return process.env.BLOB_ACCESS === 'public' ? 'public' : 'private'
}

export async function GET(): Promise<Response> {
  const configured = Boolean(process.env.BLOB_READ_WRITE_TOKEN)
  return Response.json({ configured, access: blobAccess() })
}

export async function POST(request: Request): Promise<Response> {
  if (!process.env.BLOB_READ_WRITE_TOKEN) {
    return Response.json(
      {
        message:
          'Vercel Blob is not connected yet. Add a Blob store in Vercel Dashboard → Storage and redeploy.',
      },
      { status: 503 },
    )
  }

  let body: HandleUploadBody
  try {
    body = (await request.json()) as HandleUploadBody
  } catch {
    return Response.json({ message: 'Invalid upload request.' }, { status: 400 })
  }

  try {
    const result = await handleUpload({
      body,
      request,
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
    return Response.json(result)
  } catch (err) {
    const message = err instanceof Error ? err.message : 'Unable to authorize GeoTIFF upload.'
    return Response.json({ message }, { status: 400 })
  }
}
