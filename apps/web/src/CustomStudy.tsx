import { apiRoot } from './studyRouting'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { CheckCircle2, CloudUpload, Info, LoaderCircle, SquarePlus, X } from 'lucide-react'

const endpoint = apiRoot + '/custom'
async function readSession(response: Response) {
  if (response.status === 405 || (response.status === 404 && response.url.endsWith(endpoint)))
    throw new Error('This server does not support custom uploads. Restart FloodLens with python manage.py demo and open the study selector on that server.')
  const info = await response.json().catch(() => null)
  if (!response.ok || !info || info.error)
    throw new Error(info?.error || info?.message || (typeof info?.detail === 'string' && info.detail) ||
      `The local server could not process this request (HTTP ${response.status}). Check the demo terminal.`)
  return info
}

const fields = {
  radar: 'Radar imagery',
  reference: 'Pre-flood water reference',
  mask: 'Comparison mask (optional)',
}
type Field = keyof typeof fields

export function CustomStudy({ homePort }: { homePort: number }) {
  const [files, setFiles] = useState<Partial<Record<Field, File>>>({})
  const [error, fail] = useState('')
  const [unsupported, setUnsupported] = useState(false)
  const [progress, update] = useState('')
  const controller = useRef<AbortController | null>(null)
  useEffect(() => () => { controller.current?.abort() }, [])

  // Older demo processes can serve today's web bundle without the upload API.
  useEffect(() => {
    if (homePort === 8000) return
    const ctrl = new AbortController()
    void fetch('/openapi.json', { signal: ctrl.signal })
      .then(response => response.ok ? response.json() : null)
      .then(schema => {
        if (schema?.info?.title === 'FloodLens' && schema.paths && !schema.paths[endpoint]?.post)
          setUnsupported(true)
      })
      .catch(() => { /* The upload request handles servers without a schema. */ })
    return () => ctrl.abort()
  }, [homePort])

  function choose(role: Field, file?: File) {
    if (progress) return
    fail('')
    if (file && (!/\.tiff?$/i.test(file.name) || !file.size || file.size > 64 * 1024 ** 2)) {
      fail(fields[role] + ' requires a non-empty .tif or .tiff file up to 64 MiB.')
      file = undefined
    }
    setFiles(prev => ({ ...prev, [role]: file }))
  }

  async function open() {
    if (progress) return
    fail('')
    const body = new FormData()
    if (!files.radar || !files.reference) {
      fail('Choose both radar imagery and a pre-flood water reference.')
      return
    }
    for (const [role, file] of Object.entries(files)) if (file) body.append(role, file)
    update('Checking GeoTIFFs, coordinates and acquisition date…')
    const ctrl = new AbortController()
    controller.current = ctrl
    try {
      const response = await fetch(endpoint, {
        method: 'POST', body, signal: ctrl.signal,
      })
      const info = await readSession(response)
      if (!info.id) throw new Error('The server did not return a custom study session.')
      while (!ctrl.signal.aborted) {
        const status = await fetch(endpoint + '/' + info.id, { signal: ctrl.signal })
        const result = await readSession(status)
        if (result.port) {
          const url = new URL('/', location.href)
          url.port = String(result.port)
          url.searchParams.set('home', String(homePort))
          url.hash = 'overview'
          location.assign(url)
          return
        }
        update(result.message)
        await new Promise(resolve => setTimeout(resolve, 1200))
      }
    } catch (e) {
      if (!ctrl.signal.aborted) {
        fail(e instanceof Error && !(e instanceof TypeError)
          ? e.message : 'Cannot reach the local server. Check that the demo is running and retry.')
        update('')
      }
    }
  }

  function picker(role: Field) {
    const file = files[role]
    return <div className="customField">
      <span className="customLabel">{fields[role]} {role !== 'mask' && <span className="customReq">*</span>}</span>
      <div className="customPicker">
        <label className={'customDropzone' + (role === 'radar' ? '' : ' customDropzoneCompact') + (file ? ' chosen' : '')}
          onDragOver={e => e.preventDefault()}
          onDrop={e => { e.preventDefault(); choose(role, e.dataTransfer.files[0]) }}>
          <input type="file" aria-label={fields[role]} accept=".tif,.tiff,image/tiff" disabled={!!progress}
            onChange={e => { if (e.target.files?.[0]) choose(role, e.target.files[0]); e.target.value = '' }} />
          {file ? <CheckCircle2 size={20} /> : <CloudUpload size={21} />}
          <strong>{file?.name ?? (role === 'radar' ? 'Choose or drop a GeoTIFF' : 'Upload GeoTIFF')}</strong>
          {role === 'radar' && <>
            <span>Sentinel-1 RTC γ⁰ · VV then VH · float32 dB · 10 m</span>
            <span>Up to 64 MiB per file · 16 million pixels</span>
          </>}
        </label>
        {file && <button type="button" disabled={!!progress} aria-label={'Remove ' + fields[role]} onClick={() => choose(role)}><X size={15} /></button>}
      </div>
    </div>
  }

  return <section className="studyPanel customPanel" aria-label="Create a custom study">
    <div className="studyPanelHead studyPanelHeadTeal"><SquarePlus size={20} /><h2>Create a custom study</h2></div>
    {unsupported ? <div className="studyPanelBody customBody">
      <p className="customInfo">This older server cannot accept uploads. Open the current demo to create a temporary study.</p>
      <a className="studyCardBtn studyCardBtnPrimary" href="http://localhost:8000/#studies">Open the upload page on localhost:8000</a>
    </div> : <form className="studyPanelBody customBody" onSubmit={(e: FormEvent) => { e.preventDefault(); void open() }}>
      {picker('radar')}
      <div className="customUploadRow">{picker('reference')}{picker('mask')}</div>
      <p className="customInfo"><Info size={16} /><span>Both water files must match the radar grid. Use one uint8 band with 0 for land, 1 for water and 255 for unknown.</span></p>
      {error && <p className="customError" role="alert">{error}</p>}
      {progress && <p className="customProgress" role="status"><LoaderCircle size={17} />{progress}</p>}
      <button className="customSubmit" disabled={!!progress}>{progress ? 'Preparing study…' : 'Validate & create study'}</button>
      <p className="customFootnote">Uploads are temporary. Leaving the study ends your session. Only map coordinates are sent to OpenStreetMap services.</p>
    </form>}
  </section>
}
