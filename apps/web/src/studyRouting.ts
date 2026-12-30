// The demo serves Canning on the next loopback port. The hosted app uses
// one origin, with a distinct API prefix even for image and download URLs.
export function studyRouting(page: URL, onBengalPort = page.searchParams.get('event') === 'bengal') {
  const event = page.searchParams.get('event')
  const local = page.protocol === 'http:' && !!page.port &&
    ['localhost', '127.0.0.1', '[::1]'].includes(page.hostname)
  const hostedCustom = !local && !!event && /^custom-[a-f0-9]{16,32}$/.test(event)
  const expected =
    hostedCustom
      ? event!
      : event === 'bengal'
        ? 'canning-v1'
        : event === 'assam'
          ? 'nagaon-v1'
          : ''
  const api = hostedCustom
    ? '/api/custom/' + event + '/v1'
    : !local && event === 'bengal'
      ? '/api/bengal/v1'
      : '/api/v1'
  const home = new URL('/', page)
  if (local) {
    const customPort = Number(page.searchParams.get('home'))
    if (customPort) home.port = String(customPort)
    else if (onBengalPort) home.port = String(Number(page.port) - 1)
  }
  function studyLink(id: string) {
    const url = new URL(home)
    if (local && id === 'bengal') url.port = String(Number(home.port) + 1)
    url.searchParams.set('event', id)
    url.hash = 'overview'
    return url.href
  }
  return { api, expected, event, local, home, studyLink }
}

export const routing = studyRouting(new URL(location.href))
export const apiRoot = routing.api

export function sceneArtifact(sceneId: string, filename: string) {
  return apiRoot + '/scenes/' + encodeURIComponent(sceneId) + '/artifacts/' + encodeURIComponent(filename)
}
