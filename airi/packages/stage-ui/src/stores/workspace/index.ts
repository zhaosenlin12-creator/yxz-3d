import type { Ref } from 'vue'

import { useLocalStorage } from '@vueuse/core'
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

/**
 * The right-hand preview workspace: every artefact the agent produces becomes
 * a tab instead of a modal, an overlay or a second browser window.
 *
 * Why this store exists: before it, the same preview showed up in four
 * unrelated places (`Stage.vue` overlay, `ChatArea.vue` workbench dialog,
 * `/yxz-studio` page, `/yxz-preview` page), each with its own open/close
 * state.  Nothing could be open side by side and nothing survived a reload.
 * One list of tabs + one active id fixes both.
 */

/** How the agent should work.  Drives the tool allow-list and the first tab. */
export type YXZWorkMode = 'chat' | 'image' | 'model3d' | 'laser' | 'print' | 'scene'

/** What a tab renders.  One panel component per kind. */
export type YXZPreviewKind = 'image' | 'canvas' | 'model' | 'card' | 'scene' | 'export'

export type YXZTabStatus = 'loading' | 'ready' | 'failed'

export interface YXZPreviewTab {
  /** Stable key: `${sessionId}:${kind}:${index}`.  Re-opening is a no-op. */
  id: string
  kind: YXZPreviewKind
  title: string
  sessionId: string
  /** Image index inside the session (`img_<index>.png`).  Model/card use 0. */
  index?: number
  /** Picture or model URL, already resolved against the backend. */
  source?: string
  status: YXZTabStatus
  /** Canvas edited but not persisted yet. */
  dirty?: boolean
  /** Short live label, such as a progress percentage. */
  badge?: string
  build?: {
    imageIndex: number
    picture?: string
    draft?: string
    up?: string
    percent: number
    message: string
    relief?: boolean
    revision: number
  }
}

export type YXZPreviewTabInput = Omit<YXZPreviewTab, 'id'>

/**
 * Every model tab keeps its own WebGL renderer alive while open, and browsers
 * cap the number of live contexts (well under twenty).  Four covers "compare
 * candidates" without ever reaching that cap.
 */
export const YXZ_MODEL_TAB_LIMIT = 4

/** Split ratio bounds, in percent of the viewport given to the chat column. */
export const YXZ_SPLIT_MIN = 20
export const YXZ_SPLIT_MAX = 70

/**
 * The stacked (narrow) layout needs its own number: a chat column that reads
 * well at 32% of the *width* leaves no room for messages at 32% of the
 * *height*.  One value cannot serve both, so each orientation remembers its
 * own.
 */
export const YXZ_STACK_MIN = 30
export const YXZ_STACK_MAX = 70

export function yxzPreviewTabId(input: { sessionId: string, kind: YXZPreviewKind, index?: number }): string {
  return `${input.sessionId}:${input.kind}:${input.index ?? 0}`
}

const TAB_TITLES: Record<YXZPreviewKind, string> = {
  image: '设计',
  canvas: '画布',
  model: '3D 模型',
  card: '激光卡',
  scene: '真实场景',
  export: '导出',
}

export function yxzPreviewTabTitle(kind: YXZPreviewKind, index?: number): string {
  const base = TAB_TITLES[kind]
  // Images are numbered 1..N for the visitor; the backend counts from 0.
  return kind === 'image' && typeof index === 'number' ? `${base} ${index + 1}` : base
}

/**
 * Persisted settings are harmless when they cannot be saved (SSR, vitest
 * without a DOM), so fall back to a plain ref instead of letting VueUse warn
 * on every access.
 */
function persistedRef<T>(key: string, fallback: T): Ref<T> {
  if (typeof window === 'undefined' || !('localStorage' in window))
    return ref(fallback) as Ref<T>
  return useLocalStorage<T>(key, fallback)
}

export const useYXZWorkspaceStore = defineStore('yxz-workspace', () => {
  const tabs = ref<YXZPreviewTab[]>([])
  const activeId = ref<string | null>(null)

  /**
   * True while the tabbed workspace is the mounted layout.
   *
   * Legacy surfaces (the preview panel floating on the stage, the workbench
   * dialog) read this to stay out of the way: in the tabbed layout the same
   * previews are already tabs, so showing both means showing everything twice.
   * The old layout keeps them, which is what makes `?ui=v1` a usable rollback.
   */
  const v2Active = ref(false)

  /**
   * 宜小智是否正在说话。
   *
   * 放在 store 里是因为播放器挂在稳定的外壳（WorkspaceShell）上，而「正在说话…」
   * 这个小标签要显示在会话窗里 —— 两个不同组件需要看到同一个状态。
   */
  const speaking = ref(false)
  const listening = ref(false)
  const setupRequested = ref(false)
  const readAloud = persistedRef('ui/workspace/read-aloud', true)

  // Both survive a reload: a visitor who always works at 40/60 should not have
  // to drag the divider back every morning.
  const mode = persistedRef<YXZWorkMode>('ui/workspace/v2/mode', 'chat')
  const splitRatio = persistedRef<number>('ui/workspace/v2/split', 32)
  const stackRatio = persistedRef<number>('ui/workspace/v2/stack', 55)

  const activeTab = computed(() => tabs.value.find(tab => tab.id === activeId.value) ?? null)
  const hasTabs = computed(() => tabs.value.length > 0)
  const modelTabCount = computed(() => tabs.value.filter(tab => tab.kind === 'model').length)

  function activate(id: string): void {
    if (tabs.value.some(tab => tab.id === id))
      activeId.value = id
  }

  /**
   * Open a tab, or bring the existing one forward.
   *
   * Opening the same artefact twice (a re-generated preview keeps its index)
   * must never produce two tabs: the visitor would be looking at the first,
   * older copy.  Instead the existing tab is updated and activated.
   */
  function openTab(input: YXZPreviewTabInput): string {
    const id = yxzPreviewTabId(input)
    const existing = tabs.value.find(tab => tab.id === id)
    if (existing) {
      Object.assign(existing, input, { id })
      activeId.value = id
      return id
    }

    if (input.kind === 'model' && modelTabCount.value >= YXZ_MODEL_TAB_LIMIT) {
      const oldestModel = tabs.value.find(tab => tab.kind === 'model')
      if (oldestModel)
        closeTab(oldestModel.id)
    }

    tabs.value.push({ ...input, id })
    activeId.value = id
    return id
  }

  function updateTab(id: string, patch: Partial<Omit<YXZPreviewTab, 'id'>>): void {
    const tab = tabs.value.find(item => item.id === id)
    if (tab)
      Object.assign(tab, patch)
  }

  /**
   * Close a tab and keep the neighbour in view.  Closing the active tab must
   * never leave the pane blank while other tabs are still open.
   */
  function closeTab(id: string): void {
    const index = tabs.value.findIndex(tab => tab.id === id)
    if (index < 0)
      return

    const wasActive = tabs.value[index].id === activeId.value
    tabs.value.splice(index, 1)

    if (!wasActive)
      return
    if (!tabs.value.length) {
      activeId.value = null
      return
    }
    // The tab that slid into this slot, otherwise the last one.
    activeId.value = (tabs.value[index] ?? tabs.value[tabs.value.length - 1]).id
  }

  function closeAll(): void {
    tabs.value = []
    activeId.value = null
  }

  /** Switching how the agent works must not throw away what is already open. */
  function setMode(next: YXZWorkMode): void {
    mode.value = next
  }

  function setSplitRatio(percent: number): void {
    splitRatio.value = Math.round(Math.min(YXZ_SPLIT_MAX, Math.max(YXZ_SPLIT_MIN, percent)))
  }

  function setStackRatio(percent: number): void {
    stackRatio.value = Math.round(Math.min(YXZ_STACK_MAX, Math.max(YXZ_STACK_MIN, percent)))
  }

  /**
   * Rebuild the tabs of a session from the backend listing, so a page reload
   * lands on the same set of tabs instead of an empty workspace.
   *
   * Pure by design: the caller fetches `/api/sessions/{sid}/previews` (314
   * bytes) and hands the items over.  Keeps this store free of network access
   * and therefore trivially testable.
   */
  function restoreFromPreviews(
    sessionId: string,
    previews: { index: number, path: string }[],
  ): number {
    let added = 0
    for (const preview of [...previews].sort((a, b) => a.index - b.index)) {
      const id = yxzPreviewTabId({ sessionId, kind: 'image', index: preview.index })
      if (tabs.value.some(tab => tab.id === id))
        continue
      tabs.value.push({
        id,
        kind: 'image',
        title: yxzPreviewTabTitle('image', preview.index),
        sessionId,
        index: preview.index,
        source: preview.path,
        status: 'ready',
      })
      added += 1
    }
    if (added && !activeId.value)
      activeId.value = tabs.value[tabs.value.length - 1].id
    return added
  }

  function setV2Active(active: boolean): void {
    v2Active.value = active
  }

  function setSpeaking(value: boolean): void {
    speaking.value = value
  }

  return {
    tabs,
    activeId,
    v2Active,
    setV2Active,
    speaking,
    listening,
    setupRequested,
    readAloud,
    setSpeaking,
    mode,
    splitRatio,
    stackRatio,
    activeTab,
    hasTabs,
    modelTabCount,
    activate,
    openTab,
    updateTab,
    closeTab,
    closeAll,
    setMode,
    setSplitRatio,
    setStackRatio,
    restoreFromPreviews,
  }
})
