<script setup lang="ts">
import type { YXZWorkMode } from '@proj-airi/stage-ui/stores/workspace'

import { useYXZWorkspaceStore } from '@proj-airi/stage-ui/stores/workspace'
import { storeToRefs } from 'pinia'
import { computed } from 'vue'

/**
 * How 宜小智 should work right now.
 *
 * This is not a cosmetic toggle: it decides which creation tools the model may
 * call and which preview opens first.  Keeping it visible (instead of behind
 * the "+" dialog it used to live in) is what makes the agent feel like it knows
 * what kind of help you came for.
 */
interface ModeOption {
  id: YXZWorkMode
  label: string
  icon: string
  hint: string
}

const MODES: ModeOption[] = [
  { id: 'chat', label: '对话', icon: 'i-ph:chats-circle-duotone', hint: '先聊清楚想法，不自动出图' },
  { id: 'image', label: '出图', icon: 'i-ph:image-square-duotone', hint: '生成 2D 设计预览' },
  { id: 'model3d', label: '3D', icon: 'i-ph:cube-duotone', hint: '把设计做成可打印的 3D 模型' },
  { id: 'laser', label: '激光卡', icon: 'i-ph:identification-card-duotone', hint: '切割名片 / 作品卡' },
  { id: 'print', label: '打印', icon: 'i-ph:printer-duotone', hint: '打印性预检并打开切片软件' },
  { id: 'scene', label: '场景', icon: 'i-ph:panorama-duotone', hint: '把真实场景重建出来' },
]

const store = useYXZWorkspaceStore()
const { mode } = storeToRefs(store)

const items = computed<ModeOption[]>(() => MODES)

function onKeydown(event: KeyboardEvent, index: number) {
  const step = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0
  if (!step)
    return
  event.preventDefault()
  const next = items.value[(index + step + items.value.length) % items.value.length]
  store.setMode(next.id)
}
</script>

<template>
  <div
    class="flex flex-wrap items-center gap-1 px-2 py-1.5"
    role="radiogroup"
    aria-label="工作方式"
  >
    <button
      v-for="(option, index) in items"
      :key="option.id"
      type="button"
      role="radio"
      :aria-checked="mode === option.id"
      :title="option.hint"
      :tabindex="mode === option.id ? 0 : -1"
      :class="[
        'shrink-0 rounded-full px-2.5 py-1 text-xs transition',
        'flex items-center gap-1 whitespace-nowrap',
        'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500',
        mode === option.id
          ? 'bg-primary-500 text-white font-medium shadow-sm'
          : 'text-white/70 hover:bg-white/12 hover:text-white',
      ]"
      @click="store.setMode(option.id)"
      @keydown="onKeydown($event, index)"
    >
      <div :class="[option.icon, 'h-3.5 w-3.5']" aria-hidden="true" />
      <span>{{ option.label }}</span>
    </button>
  </div>
</template>
