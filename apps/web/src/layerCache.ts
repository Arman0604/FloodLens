import { apiRoot } from './studyRouting'
import type { FeatureCollection } from 'geojson'

const layerCache = new Map<string, Promise<FeatureCollection>>()
const sceneJsonCache = new Map<string, unknown>()
const sceneJsonInFlight = new Map<string, Promise<unknown>>()
const MAX_SCENE_JSON = 12

function withAbort<T>(promise: Promise<T>, signal?: AbortSignal): Promise<T> {
  if (!signal) return promise
  if (signal.aborted) return Promise.reject(new DOMException('Aborted', 'AbortError'))
  return new Promise<T>((resolve, reject) => {
    const onAbort = () => reject(new DOMException('Aborted', 'AbortError'))
    signal.addEventListener('abort', onAbort, { once: true })
    promise.then(
      (value) => {
        signal.removeEventListener('abort', onAbort)
        resolve(value)
      },
      (err) => {
        signal.removeEventListener('abort', onAbort)
        reject(err)
      },
    )
  })
}

export type FetchRetryOptions = {
  retries?: number
  timeoutMs?: number
  signal?: AbortSignal
}

function waitWithAbort(ms: number, signal?: AbortSignal): Promise<void> {
  if (!signal) return new Promise((resolve) => setTimeout(resolve, ms))
  if (signal.aborted) return Promise.reject(new DOMException('Aborted', 'AbortError'))
  return new Promise((resolve, reject) => {
    const onAbort = () => {
      clearTimeout(timer)
      reject(new DOMException('Aborted', 'AbortError'))
    }
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', onAbort)
      resolve()
    }, ms)
    signal.addEventListener('abort', onAbort, { once: true })
  })
}

export async function fetchJsonWithRetry<T>(
  url: string,
  init: RequestInit = {},
  options: FetchRetryOptions = {},
): Promise<T> {
  const retries = options.retries ?? 2
  const timeoutMs = options.timeoutMs ?? 45000
  const callerSignal = options.signal ?? init.signal ?? undefined
  let lastError: unknown
  for (let attempt = 0; attempt <= retries; attempt++) {
    if (callerSignal?.aborted) {
      throw new DOMException('Aborted', 'AbortError')
    }
    try {
      const timeout = AbortSignal.timeout(timeoutMs)
      const signal = callerSignal ? AbortSignal.any([callerSignal, timeout]) : timeout
      const response = await fetch(url, { ...init, signal })
      const text = await response.text()
      let parsed: unknown = null
      if (text) {
        try {
          parsed = JSON.parse(text)
        } catch {
          parsed = null
        }
      }
      if (!response.ok) {
        const obj = parsed && typeof parsed === 'object' ? (parsed as Record<string, unknown>) : null
        const msg =
          typeof obj?.message === 'string'
            ? obj.message
            : typeof obj?.detail === 'string'
              ? obj.detail
              : ''
        const err = new Error(msg || `Request failed (${response.status}).`)
        const retryableStatus =
          response.status === 429 || (response.status >= 500 && response.status < 600)
        if (retryableStatus && attempt < retries) {
          lastError = err
          await waitWithAbort(450 * (attempt + 1), callerSignal)
          continue
        }
        throw err
      }
      if (parsed === null) throw new Error('Received an invalid response from the server.')
      return parsed as T
    } catch (err) {
      if (callerSignal?.aborted) {
        throw err instanceof Error ? err : new DOMException('Aborted', 'AbortError')
      }
      lastError = err
      const retryable =
        attempt < retries &&
        (err instanceof TypeError ||
          (err instanceof DOMException && err.name === 'TimeoutError'))
      if (retryable) {
        await waitWithAbort(450 * (attempt + 1), callerSignal)
        continue
      }
      throw err
    }
  }
  throw lastError instanceof Error ? lastError : new Error('Request failed.')
}

export function loadCachedLayer(
  studyId: string,
  name: string,
  signal?: AbortSignal,
): Promise<FeatureCollection> {
  const url = apiRoot + '/studies/' + encodeURIComponent(studyId) + '/layers/' + encodeURIComponent(name)
  let shared = layerCache.get(url)
  if (!shared) {
    shared = fetchJsonWithRetry<FeatureCollection>(url, {}, { retries: 2, timeoutMs: 45000 }).catch(
      (err) => {
        layerCache.delete(url)
        throw err
      },
    )
    layerCache.set(url, shared)
  }
  return withAbort(shared, signal)
}

export function peekCachedSceneJson<T>(path: string): T | undefined {
  const url = apiRoot + '/' + path
  return sceneJsonCache.get(url) as T | undefined
}

const inventoryCache = new Map<string, unknown>()
const inventoryInFlight = new Map<string, Promise<unknown>>()
const catalogCache = new Map<string, unknown>()
const catalogInFlight = new Map<string, Promise<unknown>>()
const experimentsCache = new Map<string, unknown>()

export function peekCachedInventory<T>(studyId: string): T | undefined {
  return inventoryCache.get(apiRoot + '|' + studyId) as T | undefined
}

export function invalidateInventoryCache(studyId: string): void {
  inventoryCache.delete(apiRoot + '|' + studyId)
}

export function loadCachedInventory<T>(
  studyId: string,
  signal?: AbortSignal,
  force = false,
): Promise<T> {
  const key = apiRoot + '|' + studyId
  if (!force && inventoryCache.has(key)) {
    return withAbort(Promise.resolve(inventoryCache.get(key) as T), signal)
  }
  const url = apiRoot + '/studies/' + encodeURIComponent(studyId) + '/scenes'
  let shared = !force ? (inventoryInFlight.get(key) as Promise<T> | undefined) : undefined
  if (!shared) {
    shared = fetchJsonWithRetry<T>(url, {}, { retries: 2, timeoutMs: 45000 })
      .then((value) => {
        inventoryInFlight.delete(key)
        inventoryCache.set(key, value)
        return value
      })
      .catch((err) => {
        inventoryInFlight.delete(key)
        throw err
      })
    inventoryInFlight.set(key, shared)
  }
  return withAbort(shared, signal)
}

export function peekCachedCatalog<T>(studyId: string): T | undefined {
  return catalogCache.get(apiRoot + '|' + studyId) as T | undefined
}

export function loadCachedCatalog<T>(studyId: string, signal?: AbortSignal): Promise<T> {
  const key = apiRoot + '|' + studyId
  if (catalogCache.has(key)) {
    return withAbort(Promise.resolve(catalogCache.get(key) as T), signal)
  }
  const url = apiRoot + '/scenarios?study_id=' + encodeURIComponent(studyId)
  let shared = catalogInFlight.get(key) as Promise<T> | undefined
  if (!shared) {
    shared = fetchJsonWithRetry<T>(url, {}, { retries: 2, timeoutMs: 45000 })
      .then((value) => {
        catalogInFlight.delete(key)
        catalogCache.set(key, value)
        return value
      })
      .catch((err) => {
        catalogInFlight.delete(key)
        throw err
      })
    catalogInFlight.set(key, shared)
  }
  return withAbort(shared, signal)
}

export function peekCachedExperiments<T>(): T | undefined {
  return experimentsCache.get(apiRoot) as T | undefined
}

export function setCachedExperiments<T>(value: T): void {
  experimentsCache.set(apiRoot, value)
}

export function loadCachedSceneJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const url = apiRoot + '/' + path
  if (sceneJsonCache.has(url)) {
    const hit = sceneJsonCache.get(url) as T
    // Refresh LRU position.
    sceneJsonCache.delete(url)
    sceneJsonCache.set(url, hit)
    return withAbort(Promise.resolve(hit), signal)
  }
  let shared = sceneJsonInFlight.get(url) as Promise<T> | undefined
  if (!shared) {
    shared = fetchJsonWithRetry<T>(url, {}, { retries: 2, timeoutMs: 90000 })
      .then((value) => {
        sceneJsonInFlight.delete(url)
        sceneJsonCache.set(url, value)
        while (sceneJsonCache.size > MAX_SCENE_JSON) {
          const oldest = sceneJsonCache.keys().next().value
          if (oldest === undefined) break
          sceneJsonCache.delete(oldest)
        }
        return value
      })
      .catch((err) => {
        sceneJsonInFlight.delete(url)
        throw err
      })
    sceneJsonInFlight.set(url, shared)
  }
  return withAbort(shared, signal)
}

export function preloadImage(url: string, signal?: AbortSignal, retries = 2): Promise<string> {
  return new Promise((resolve, reject) => {
    let timer: number | undefined
    let img: HTMLImageElement | null = null
    let settled = false

    const cleanup = () => {
      if (timer !== undefined) clearTimeout(timer)
      if (img) {
        img.onload = null
        img.onerror = null
      }
      signal?.removeEventListener('abort', onAbort)
    }

    const onAbort = () => {
      if (settled) return
      settled = true
      cleanup()
      reject(new DOMException('Aborted', 'AbortError'))
    }

    if (signal?.aborted) {
      reject(new DOMException('Aborted', 'AbortError'))
      return
    }
    signal?.addEventListener('abort', onAbort, { once: true })

    const attemptLoad = (attempt: number) => {
      if (settled) return
      const target =
        attempt === 0 ? url : url + (url.includes('?') ? '&' : '?') + 'retry=' + attempt
      const next = new Image()
      img = next
      next.onload = () => {
        if (settled) return
        settled = true
        cleanup()
        resolve(target)
      }
      next.onerror = () => {
        if (settled) return
        if (attempt < retries) {
          timer = window.setTimeout(() => attemptLoad(attempt + 1), 450 * (attempt + 1))
        } else {
          settled = true
          cleanup()
          reject(new Error('Overlay image failed to load.'))
        }
      }
      next.src = target
    }

    attemptLoad(0)
  })
}
