<script setup lang="ts">
import type { YXZPreviewTab } from '@proj-airi/stage-ui/stores/workspace'

import {
  detectYXZLocalSoftware,
  getYXZLaserCard,
  openYXZLaserCardInSoftware,
} from '@proj-airi/stage-ui/composables/use-yxz-print-preview'
import { absoluteApiUrl, downloadUrl } from '@proj-airi/stage-ui/composables/use-yxz-preview-tabs'
import { useYXZWorkspaceStore } from '@proj-airi/stage-ui/stores/workspace'
import { computed, onMounted, ref, watch } from 'vue'

/**
 * The laser-cut card, at full size.
 *
 * What it replaces: the card lived on `/yxz-studio`, a separate browser tab that
 * nobody could compare with the design it came from.  Here the front and the
 * back sit next to the chat, and the cut files are one click away.
 *
 * The card itself is not re-generated here -- the backend already has it under
 * the session id; this panel only fetches and shows it.
 */
const props = defineProps<{ tab: YXZPreviewTab }>()

interface CardFiles {
  svgUrl: string
  pngUrl: string
  frontUrl: string
  backUrl: string
  sizeMm: { width: number, height: number }
  hasArtwork: boolean
}

const store = useYXZWorkspaceStore()

const card = ref<CardFiles | null>(null)
const loading = ref(true)
const errorMessage = ref('')
const software = ref<Array<{ id: string, name: string, available: boolean }>>([])
const softwareMessage = ref('')
const opening = ref('')

const front = computed(() => absoluteApiUrl(card.value?.frontUrl ?? ''))
const back = computed(() => absoluteApiUrl(card.value?.backUrl ?? ''))
const ratio = computed(() => {
  const size = card.value?.sizeMm
  return size && size.height ? size.width / size.height : 16 / 9
})

async function loadCard() {
  loading.value = true
  errorMessage.value = ''
  try {
    const result = await getYXZLaserCard(props.tab.sessionId)
    if (!result) {
      errorMessage.value = '这个会话还没有生成卡片'
      card.value = null
      return
    }
    card.value = {
      svgUrl: result.svgUrl,
      pngUrl: result.pngUrl,
      frontUrl: result.frontUrl,
      backUrl: result.backUrl,
      sizeMm: result.sizeMm,
      hasArtwork: result.hasArtwork,
    }
    store.updateTab(props.tab.id, { status: 'ready', badge: `${result.sizeMm.width}×${result.sizeMm.height}mm` })
  }
  catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '卡片读取失败'
  }
  finally {
    loading.value = false
  }
}

async function loadSoftware() {
  try {
    const tools = await detectYXZLocalSoftware()
    software.value = tools
      .filter(tool => tool.available && (tool.formats ?? []).includes('svg'))
      .map(tool => ({ id: tool.id, name: tool.name, available: tool.available }))
  }
  catch {
    software.value = []
  }
}

async function openIn(softwareId: string) {
  if (!card.value)
    return
  opening.value = softwareId
  softwareMessage.value = ''
  try {
    const result = await openYXZLaserCardInSoftware(softwareId, props.tab.sessionId) as { message?: string }
    softwareMessage.value = result?.message || '已交给切割软件'
  }
  catch (error) {
    softwareMessage.value = error instanceof Error ? error.message : '打开失败'
  }
  finally {
    opening.value = ''
  }
}

onMounted(async () => {
  await loadCard()
  await loadSoftware()
})

watch(() => props.tab.sessionId, loadCard)
</script>

<template>
  <div class="flex h-full min-h-0 flex-col">
    <p v-if="loading" class="py-6 text-center text-sm text-neutral-500">
      正在读取卡片…
    </p>
    <p v-else-if="errorMessage" class="py-6 text-center text-sm text-rose-600 dark:text-rose-400" role="alert">
      {{ errorMessage }}
    </p>

    <template v-else-if="card">
      <div class="flex min-h-0 flex-1 flex-col items-center justify-center gap-3 overflow-auto">
        <figure class="w-full max-w-md">
          <div
            class="w-full overflow-hidden rounded-xl bg-white shadow-sm ring-1 ring-neutral-200 dark:ring-neutral-700"
            :style="{ aspectRatio: String(ratio) }"
          >
            <img v-if="front" :src="front" alt="卡片正面" class="h-full w-full object-contain">
          </div>
          <figcaption class="mt-1 text-center text-xs text-neutral-500">
            正面 · 你的作品 + 个人信息
          </figcaption>
        </figure>

        <figure class="w-full max-w-md">
          <div
            class="w-full overflow-hidden rounded-xl bg-white shadow-sm ring-1 ring-neutral-200 dark:ring-neutral-700"
            :style="{ aspectRatio: String(ratio) }"
          >
            <img v-if="back" :src="back" alt="卡片背面" class="h-full w-full object-contain">
          </div>
          <figcaption class="mt-1 text-center text-xs text-neutral-500">
            背面 · 活动主视觉
          </figcaption>
        </figure>
      </div>

      <div class="mt-2 flex shrink-0 flex-wrap items-center gap-2">
        <a
          :href="downloadUrl(card.svgUrl)"
          class="rounded-lg bg-neutral-100 px-2.5 py-1 text-xs text-neutral-700 hover:bg-neutral-200 dark:bg-neutral-800 dark:text-neutral-200"
        >
          下载切割 SVG
        </a>
        <a
          :href="downloadUrl(card.pngUrl)"
          class="rounded-lg bg-neutral-100 px-2.5 py-1 text-xs text-neutral-700 hover:bg-neutral-200 dark:bg-neutral-800 dark:text-neutral-200"
        >
          下载预览 PNG
        </a>
        <button
          v-for="tool in software"
          :key="tool.id"
          type="button"
          :disabled="opening === tool.id"
          class="rounded-lg bg-primary-500 px-2.5 py-1 text-xs text-white disabled:opacity-60"
          @click="openIn(tool.id)"
        >
          用 {{ tool.name }} 打开
        </button>
        <span v-if="softwareMessage" class="text-xs text-neutral-500">{{ softwareMessage }}</span>
        <span v-if="!software.length" class="text-xs text-neutral-400">
          没检测到切割软件，下载 SVG 用别的软件打开也可以
        </span>
      </div>
    </template>
  </div>
</template>
