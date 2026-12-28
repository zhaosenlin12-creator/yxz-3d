import type { YXZPreviewTab, YXZWorkMode } from '../stores/workspace'

import { getYXZPrintApiBase, previewImageSrc } from './use-yxz-print-preview'
import { useYXZWorkspaceStore } from '../stores/workspace'

/**
 * The bridge between "a preview exists" and "it is a tab on the right".
 *
 * Before this, a sequence of four designs lived only in one overlay: switching
 * away lost them, and comparing them meant scrolling a small grid. Publishing
 * them as tabs is all the right pane needs -- it renders whatever is open.
 */

export interface PreviewLike {
  index: number
  src?: string
  caption?: string
  /** Raw backend shape, when the caller has it. */
  path?: string
  b64?: string
}

export interface PublishOptions {
  sessionId: string
  /** Which capability produced these, so the work mode can follow along. */
  mode?: YXZWorkMode
}

/**
 * Resolve a backend path to a usable URL.
 *
 * NOTICE: the ternary here used to be written backwards in two panels, which
 * produced `http://host:port//api/...`. The backend answered that with the SPA
 * index page (200, text/html), and the 3D loader reported the memorable
 * "Unexpected token '<'". One helper, one chance to get it right.
 */
export function absoluteApiUrl(path: string): string {
  const text = (path ?? '').trim()
  if (!text)
    return ''
  if (/^(?:https?:|data:|blob:)/i.test(text))
    return text
  const base = getYXZPrintApiBase()
  return `${base}${text.startsWith('/') ? '' : '/'}${text}`
}

/** Append the backend's download flag without breaking an existing query. */
export function downloadUrl(path: string): string {
  const url = absoluteApiUrl(path)
  if (!url || url.startsWith('data:') || url.startsWith('blob:'))
    return ''
  return `${url}${url.includes('?') ? '&' : '?'}download=1`
}

/** Turn backend preview items into the shape the tab strip renders. */
export function toImageTabs(sessionId: string, previews: PreviewLike[]): Array<Omit<YXZPreviewTab, 'id'>> {
  return [...previews]
    .sort((a, b) => a.index - b.index)
    .map((preview) => {
      const source = preview.src || previewImageSrc({
        index: preview.index,
        path: preview.path,
        b64: preview.b64,
      })
      return {
        kind: 'image' as const,
        title: `设计 ${preview.index + 1}`,
        sessionId,
        index: preview.index,
        source,
        status: 'ready' as const,
      }
    })
}

/**
 * Publish a batch of previews as tabs (idempotent, like the store itself).
 * Returns the ids so the caller can activate one of them.
 */
export function publishPreviewTabs(sessionId: string, previews: PreviewLike[]): string[] {
  const store = useYXZWorkspaceStore()
  const prior = store.activeTab
  const keep = prior && (prior.sessionId !== sessionId || prior.status !== 'loading' || prior.kind !== 'image')
  const pending = store.tabs.find(tab => tab.sessionId === sessionId && tab.kind === 'image' && tab.index === -1)
  const ids = toImageTabs(sessionId, previews).map(tab => store.openTab(tab))
  if (ids.length && pending)
    store.closeTab(pending.id)
  // Concurrent renders finish in arbitrary order. Reorder only this batch's
  // slots, leaving other projects and open canvas tabs where the pupil put them.
  const ordered = store.tabs.filter(t => t.kind === 'image' && t.sessionId === sessionId)
    .sort((a, b) => (a.index ?? 0) - (b.index ?? 0))
  let cursor = 0
  store.tabs = store.tabs.map(t => t.kind === 'image' && t.sessionId === sessionId ? ordered[cursor++] : t)
  if (prior && keep)
    store.activate(prior.id)
  else if (ids.length)
    store.activate(ids[0])
  return ids
}

/** A separate slot protects img_0 (the uploaded reference) during redraws. */
export function beginPendingPreview(sessionId: string, caption = '设计 1'): string {
  const store = useYXZWorkspaceStore()
  return store.openTab({
    kind: 'image',
    title: `${caption} · 生成中…`,
    sessionId,
    index: -1,
    source: '',
    status: 'loading',
  })
}

/** 更新「生成中」标签的标题，让用户看到进行到哪一步。 */
export function updatePendingPreview(sessionId: string, message: string): void {
  const store = useYXZWorkspaceStore()
  const tab = store.tabs.find(tab => tab.id === `${sessionId}:image:-1`)
  if (tab?.status === 'loading')
    store.updateTab(tab.id, { title: message.slice(0, 28) })
}

/** Open the canvas editor for one image tab, carrying its picture over. */
export function openCanvasTab(imageTab: YXZPreviewTab): string {
  const store = useYXZWorkspaceStore()
  return store.openTab({
    kind: 'canvas',
    title: `${imageTab.title} · 画布`,
    sessionId: imageTab.sessionId,
    index: imageTab.index,
    source: imageTab.source,
    status: 'ready',
  })
}

/**
 * The laser card of a session, as a tab.
 *
 * The card panel fetches the files itself from the session id; the tab only has
 * to record which session and give the strip a readable title.
 */
export function publishCardTab(sessionId: string, title = '激光卡'): string {
  const store = useYXZWorkspaceStore()
  return store.openTab({
    kind: 'card',
    title,
    sessionId,
    status: 'ready',
  })
}

/** The 3D model of a session, as a tab (the viewer lives in P3). */
export function publishModelTab(sessionId: string, title = '3D 模型'): string {
  const store = useYXZWorkspaceStore()
  return store.openTab({
    kind: 'model',
    title,
    sessionId,
    status: 'ready',
  })
}

/**
 * Re-open the tabs a session already has, after a reload.
 *
 * Reads the light endpoint (paths only, ~300 bytes) instead of the heavy one
 * that inlines every picture as base64.
 */
export async function restoreTabsFromSession(sessionId: string): Promise<number> {
  const store = useYXZWorkspaceStore()
  if (!sessionId)
    return 0

  const response = await fetch(
    `${getYXZPrintApiBase()}/api/sessions/${encodeURIComponent(sessionId)}/previews`,
    { cache: 'no-store' },
  )
  if (!response.ok)
    return 0

  const data = await response.json() as { items?: Array<{ index: number, path: string }> }
  const items = (data.items ?? []).filter(item => typeof item?.index === 'number' && item.path)
  if (!items.length)
    return 0
  return store.restoreFromPreviews(sessionId, items)
}
