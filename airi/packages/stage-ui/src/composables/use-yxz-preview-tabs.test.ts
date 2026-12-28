import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it } from 'vitest'

import { beginPendingPreview, openCanvasTab, publishCardTab, publishModelTab, publishPreviewTabs, toImageTabs } from './use-yxz-preview-tabs'
import { useYXZWorkspaceStore } from '../stores/workspace'

describe('preview tabs bridge', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('maps backend previews to titled image tabs', () => {
    const tabs = toImageTabs('s1', [
      { index: 1, path: '/api/data/s1/previews/img_1.png' },
      { index: 0, path: '/api/data/s1/previews/img_0.png' },
    ])

    expect(tabs.map(tab => tab.title)).toEqual(['设计 1', '设计 2'])
    expect(tabs.every(tab => tab.kind === 'image')).toBe(true)
    expect(tabs[0].status).toBe('ready')
  })

  it('keeps an already-resolved src instead of recomputing it', () => {
    const tabs = toImageTabs('s1', [{ index: 0, src: 'blob:preview-1' }])
    expect(tabs[0].source).toBe('blob:preview-1')
  })

  it('publishes every preview exactly once', () => {
    const ids = publishPreviewTabs('s1', [
      { index: 0, src: 'a' },
      { index: 1, src: 'b' },
    ])
    publishPreviewTabs('s1', [
      { index: 0, src: 'a' },
      { index: 1, src: 'b' },
    ])

    const store = useYXZWorkspaceStore()
    expect(ids).toHaveLength(2)
    expect(store.tabs).toHaveLength(2)
  })

  it('keeps the upload when the first edited view arrives', () => {
    const store = useYXZWorkspaceStore()
    publishPreviewTabs('s1', [{ index: 0, src: 'original' }])
    const waiting = beginPendingPreview('s1')
    expect(store.tabs[0].source).toBe('original')
    expect(store.activeId).toBe(waiting)
    const [first] = publishPreviewTabs('s1', [{ index: 3, src: 'edited' }])
    expect(store.tabs.map(tab => tab.source)).toEqual(['original', 'edited'])
    expect(store.activeId).toBe(first)
  })

  it('keeps the chosen preview when later renders arrive out of order', () => {
    const store = useYXZWorkspaceStore()
    const [chosen] = publishPreviewTabs('s1', [{ index: 2, src: 'c' }])
    publishPreviewTabs('s1', [{ index: 0, src: 'a' }, { index: 1, src: 'b' }])
    expect(store.activeId).toBe(chosen)
    expect(store.tabs.map(tab => tab.index)).toEqual([0, 1, 2])
  })

  it('opens a canvas tab that points at the same picture', () => {
    const [imageId] = publishPreviewTabs('s1', [{ index: 0, src: 'a' }])
    const store = useYXZWorkspaceStore()
    const imageTab = store.tabs.find(tab => tab.id === imageId)!

    const canvasId = openCanvasTab(imageTab)
    const canvasTab = store.tabs.find(tab => tab.id === canvasId)!

    expect(canvasTab.kind).toBe('canvas')
    expect(canvasTab.source).toBe('a')
    expect(canvasTab.sessionId).toBe('s1')
    expect(store.activeId).toBe(canvasId)
    expect(store.tabs).toHaveLength(2)
  })

  it('sorts by index so the strip reads left to right', () => {
    publishPreviewTabs('s1', [{ index: 2, src: 'c' }, { index: 0, src: 'a' }, { index: 1, src: 'b' }])
    const store = useYXZWorkspaceStore()
    expect(store.tabs.map(tab => tab.index)).toEqual([0, 1, 2])
  })

  it('publishes a laser card tab once per session', () => {
    const store = useYXZWorkspaceStore()
    const first = publishCardTab('card-1')
    const again = publishCardTab('card-1')

    expect(first).toBe(again)
    expect(store.tabs).toHaveLength(1)
    expect(store.tabs[0].kind).toBe('card')
    expect(store.tabs[0].title).toBe('激光卡')
  })

  it('keeps model tabs within their limit while publishing', () => {
    const store = useYXZWorkspaceStore()
    for (let index = 0; index < 6; index++)
      publishModelTab(`m${index}`)

    expect(store.modelTabCount).toBe(4)
    expect(store.tabs.some(tab => tab.sessionId === 'm0')).toBe(false)
  })
})
