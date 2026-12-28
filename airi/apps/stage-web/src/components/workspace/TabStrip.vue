<script setup lang="ts">
import type { YXZPreviewKind, YXZPreviewTab } from '@proj-airi/stage-ui/stores/workspace'

import { useYXZWorkspaceStore } from '@proj-airi/stage-ui/stores/workspace'
import { storeToRefs } from 'pinia'
import { ref, watch } from 'vue'

/**
 * The strip above the preview area.  One tab per artefact, closable, and
 * reachable from the keyboard: the whole workspace is usable without a mouse,
 * which the old floating panel was not.
 */
const KIND_ICONS: Record<YXZPreviewKind, string> = {
  image: 'i-ph:image-duotone',
  canvas: 'i-ph:paint-brush-duotone',
  model: 'i-ph:cube-duotone',
  card: 'i-ph:identification-card-duotone',
  scene: 'i-ph:panorama-duotone',
  export: 'i-ph:download-simple-duotone',
}

const store = useYXZWorkspaceStore()
const { tabs, activeId } = storeToRefs(store)

const strip = ref<HTMLElement>()
watch(activeId, () => {
  strip.value?.querySelector('[aria-selected=true]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
}, { flush: 'post' })
function iconFor(kind: YXZPreviewKind): string {
  return KIND_ICONS[kind] ?? 'i-ph:square-duotone'
}

function onKeydown(event: KeyboardEvent, index: number) {
  const last = tabs.value.length - 1
  const target
    = event.key === 'ArrowRight' ? Math.min(last, index + 1)
      : event.key === 'ArrowLeft' ? Math.max(0, index - 1)
        : event.key === 'Home' ? 0
          : event.key === 'End' ? last
            : -1
  if (target < 0)
    return
  event.preventDefault()
  store.activate(tabs.value[target].id)
  strip.value?.querySelectorAll<HTMLButtonElement>('[role=tab]')[target]?.focus()
}

function close(tab: YXZPreviewTab) {
  store.closeTab(tab.id)
}
</script>

<template>
  <div
    class="flex min-h-9 items-center gap-1 overflow-x-auto border-b border-neutral-200/60 px-2 py-1 dark:border-neutral-800/60"
    ref="strip" role="tablist"
    aria-label="预览标签页"
  >
    <div
      v-for="(tab, index) in tabs"
      :key="tab.id"
      class="flex shrink-0 items-center"
    >
      <button
        type="button"
        role="tab"
        :aria-selected="activeId === tab.id"
        :tabindex="activeId === tab.id ? 0 : -1"
        :class="[
          'flex items-center gap-1.5 rounded-lg py-1 pl-2 pr-1 text-xs transition',
          'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500',
          activeId === tab.id
            ? 'bg-white/18 text-white shadow-sm border border-white/25'
            : 'text-white/60 hover:bg-white/10 hover:text-white',
        ]"
        @click="store.activate(tab.id)"
        @keydown="onKeydown($event, index)"
      >
        <div :class="[iconFor(tab.kind), 'h-3.5 w-3.5']" aria-hidden="true" />
        <span class="max-w-32 truncate">{{ tab.title }}</span>
        <span
          v-if="tab.badge"
          class="rounded bg-primary-100 px-1 text-[10px] text-primary-700 dark:bg-primary-900/40 dark:text-primary-300"
        >{{ tab.badge }}</span>
        <span
          v-if="tab.dirty"
          class="h-1.5 w-1.5 rounded-full bg-amber-400"
          aria-label="有未保存的修改"
        />
      </button>
      <button
        type="button"
        v-if="tab.status !== 'loading'"
        class="ml-0.5 rounded p-0.5 text-white/50 transition hover:bg-white/20 hover:text-white"
        :aria-label="`关闭 ${tab.title}`"
        @click.stop="close(tab)"
      >
        <div class="i-ph:x-bold h-3 w-3" aria-hidden="true" />
      </button>
    </div>
  </div>
</template>
