import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it } from 'vitest'

import {
  useYXZWorkspaceStore,
  YXZ_MODEL_TAB_LIMIT,
  yxzPreviewTabId,
  yxzPreviewTabTitle,
} from './index'

function imageTab(sessionId: string, index: number) {
  return {
    kind: 'image' as const,
    title: yxzPreviewTabTitle('image', index),
    sessionId,
    index,
    status: 'ready' as const,
  }
}

describe('yXZ workspace store', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('opens the same artefact once and brings it forward', () => {
    const store = useYXZWorkspaceStore()
    const first = store.openTab(imageTab('s1', 0))
    store.openTab(imageTab('s1', 1))
    const again = store.openTab(imageTab('s1', 0))

    expect(first).toBe(again)
    expect(store.tabs).toHaveLength(2)
    expect(store.activeId).toBe(yxzPreviewTabId({ sessionId: 's1', kind: 'image', index: 0 }))
  })

  it('updates the existing tab instead of duplicating a regenerated preview', () => {
    const store = useYXZWorkspaceStore()
    store.openTab({ ...imageTab('s1', 0), source: '/old.png' })
    store.openTab({ ...imageTab('s1', 0), source: '/new.png' })

    expect(store.tabs).toHaveLength(1)
    expect(store.tabs[0].source).toBe('/new.png')
  })

  it('keeps a neighbour active when the active tab is closed', () => {
    const store = useYXZWorkspaceStore()
    store.openTab(imageTab('s1', 0))
    store.openTab(imageTab('s1', 1))
    store.openTab(imageTab('s1', 2))

    const middle = yxzPreviewTabId({ sessionId: 's1', kind: 'image', index: 1 })
    store.activate(middle)
    store.closeTab(middle)

    expect(store.tabs).toHaveLength(2)
    // The tab that slid into the freed slot.
    expect(store.activeId).toBe(yxzPreviewTabId({ sessionId: 's1', kind: 'image', index: 2 }))
  })

  it('clears the active id only when the last tab closes', () => {
    const store = useYXZWorkspaceStore()
    const id = store.openTab(imageTab('s1', 0))
    store.closeTab(id)

    expect(store.hasTabs).toBe(false)
    expect(store.activeId).toBeNull()
  })

  it('does not throw away open tabs when the work mode changes', () => {
    const store = useYXZWorkspaceStore()
    store.openTab(imageTab('s1', 0))
    store.setMode('laser')

    expect(store.mode).toBe('laser')
    expect(store.tabs).toHaveLength(1)
  })

  it('caps live model tabs so WebGL contexts cannot pile up', () => {
    const store = useYXZWorkspaceStore()
    for (let index = 0; index < YXZ_MODEL_TAB_LIMIT + 1; index++)
      store.openTab({ kind: 'model', title: '3D 模型', sessionId: `m${index}`, status: 'ready' })

    expect(store.modelTabCount).toBe(YXZ_MODEL_TAB_LIMIT)
    // The oldest one made room for the newest.
    expect(store.tabs.some(tab => tab.sessionId === 'm0')).toBe(false)
    expect(store.tabs.some(tab => tab.sessionId === `m${YXZ_MODEL_TAB_LIMIT}`)).toBe(true)
  })

  it('restores only the previews that are not open yet', () => {
    const store = useYXZWorkspaceStore()
    store.openTab(imageTab('s1', 0))

    const added = store.restoreFromPreviews('s1', [
      { index: 2, path: '/api/data/s1/previews/img_2.png' },
      { index: 1, path: '/api/data/s1/previews/img_1.png' },
      { index: 0, path: '/api/data/s1/previews/img_0.png' },
    ])

    expect(added).toBe(2)
    expect(store.tabs.map(tab => tab.index)).toEqual([0, 1, 2])
  })

  it('clamps the split ratio to the usable range', () => {
    const store = useYXZWorkspaceStore()
    store.setSplitRatio(5)
    expect(store.splitRatio).toBe(20)
    store.setSplitRatio(95)
    expect(store.splitRatio).toBe(70)
    store.setSplitRatio(42.4)
    expect(store.splitRatio).toBe(42)
  })

  it('keeps a separate, independently clamped ratio for the stacked layout', () => {
    const store = useYXZWorkspaceStore()
    store.setSplitRatio(30)
    store.setStackRatio(50)

    expect(store.splitRatio).toBe(30)
    expect(store.stackRatio).toBe(50)

    store.setStackRatio(5)
    expect(store.stackRatio).toBe(30)
    store.setStackRatio(99)
    expect(store.stackRatio).toBe(70)
  })

  it('numbers image tabs from one for the visitor', () => {
    expect(yxzPreviewTabTitle('image', 0)).toBe('设计 1')
    expect(yxzPreviewTabTitle('image', 3)).toBe('设计 4')
    expect(yxzPreviewTabTitle('model')).toBe('3D 模型')
  })
})
