<script setup lang="ts">
import { absoluteApiUrl, publishCardTab, publishModelTab, publishPreviewTabs } from '@proj-airi/stage-ui/composables/use-yxz-preview-tabs'
import { YXZCreationWorkbench } from '@proj-airi/stage-ui/components/scenes'
import { useChatOrchestratorStore } from '@proj-airi/stage-ui/stores/chat'
import { createYXZProactiveIntro } from '@proj-airi/stage-ui/composables/use-yxz-proactive-intro'
import { useYXZSpeechPlayback } from '@proj-airi/stage-ui/composables/use-yxz-speech'
import { useChatSessionStore } from '@proj-airi/stage-ui/stores/chat/session-store'
import { useYXZWorkspaceStore } from '@proj-airi/stage-ui/stores/workspace'
import { storeToRefs } from 'pinia'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import PreviewWorkspace from './PreviewWorkspace.vue'
import ProviderSetup from './ProviderSetup.vue'
import SessionPane from './SessionPane.vue'

/**
 * Two columns: conversation on the left, previews on the right, drag handle in
 * between.
 *
 * Chosen over the "chat on top, preview below" stack on purpose: the chat grows
 * downwards as the conversation gets longer, so a vertical split keeps shrinking
 * the thing the visitor is actually looking at.
 *
 * Below 900px the same markup stacks (preview on top, chat at the bottom) --
 * a 1366x768 laptop or a projector cannot give two readable columns.
 */
const store = useYXZWorkspaceStore()
const { splitRatio, stackRatio } = storeToRefs(store)

/**
 * 语音播放器挂在这里，而不是会话窗里。
 *
 * NOTICE: 挂在会重建的组件里会出大问题 —— 组件一重建就 abort 掉正在合成的请求，
 * 听感就是「回复完全没声音」：TTS 请求明明 200 回来了，音频却从来没播过。
 * 这个外壳在 v2 生命周期里只挂载一次。
 */

const session = useChatSessionStore()
const chat = useChatOrchestratorStore()
const { speaking, stop } = useYXZSpeechPlayback({ enabled: () => store.readAloud && !store.listening })
watch(speaking, value => store.setSpeaking(value), { immediate: true })
watch(() => store.listening || !store.readAloud, (quiet) => {
  if (quiet)
    stop()
})
const setupOpen = computed({
  get: () => store.setupRequested,
  set: value => store.setupRequested = value,
})
const workbench = ref<'laser' | 'print'>()
interface LocalWork {
  session: string
  picture: string
  index: number
  updated: number
  relief: boolean
}
const works = ref<LocalWork[]>([])
const worksOpen = ref(false)
const worksMessage = ref('')
async function browseWorks() {
  worksOpen.value = true
  works.value = []
  worksMessage.value = '正在读取作品…'
  try {
    const res = await fetch(absoluteApiUrl('/api/works'), { cache: 'no-store' })
    if (!res.ok)
      throw new Error()
    works.value = (await res.json()).works
    worksMessage.value = works.value.length ? '' : '完成一个模型后，就可以从这里再打开它。'
  }
  catch {
    worksMessage.value = '作品暂时打不开，请稍后重试。'
  }
}
function showWork(work: LocalWork) {
  worksOpen.value = false
  if (work.picture)
    store.openTab({ kind: 'image', sessionId: work.session, source: work.picture, index: work.index, status: 'ready', title: '原设计' })
  store.openTab({
    kind: 'model',
    sessionId: work.session,
    title: work.relief ? '立体浮雕' : '3D 模型',
    status: 'ready',
    build: { revision: work.updated, relief: work.relief, imageIndex: work.index, picture: work.picture, percent: 100, message: '已完成' },
  })
}
const step = computed(() => store.activeTab?.kind === 'model' ? 3 : store.hasTabs ? 2 : 1)
const busy = computed(() => chat.sending || store.listening || store.tabs.some(t => t.status === 'loading'))
async function newProject() {
  if (busy.value || !session.activeSessionId)
    return
  const id = await session.forkSession({ fromSessionId: session.activeSessionId, atIndex: 0 })
  await session.setActiveSession(id)
  session.appendSessionMessage(id, createYXZProactiveIntro())
  store.closeAll()
}

/**
 * 生成结果一出来就变成右栏标签。
 *
 * NOTICE: 之前只有点「打开创作面板 / 在画布上编辑」才会发布标签，所以用户看到的
 * 是「图生成完了，但右边什么也没有」。这里直接盯着最新一条助手消息的载荷：
 * 有预览就发图片标签，有模型就发 3D 标签，有激光卡就发卡片标签。
 */
const chatMessages = storeToRefs(useChatSessionStore()).messages
watch(chatMessages, (list) => {
  const items = list as Array<{
    role?: string
    yxzCreation?: { sessionId?: string, model?: unknown, previews?: Array<{ index: number, src: string, caption?: string }>, preview?: { index: number, src: string, caption?: string } }
    yxzLaserCard?: { sessionId?: string }
  }>

  for (let index = items.length - 1; index >= 0; index--) {
    const message = items[index]
    if (message?.role !== 'assistant')
      continue
    const creation = message.yxzCreation
    if (creation?.sessionId && (!store.tabs.some(t => t.sessionId === creation.sessionId))) {
      const previews = creation.previews?.length
        ? creation.previews
        : (creation.preview ? [creation.preview] : [])
      if (previews.some(p => p.src))
        publishPreviewTabs(creation.sessionId, previews)
      if (creation.model)
        publishModelTab(creation.sessionId, '3D 模型')
    }
    if (message.yxzLaserCard?.sessionId)
      publishCardTab(message.yxzLaserCard.sessionId, '激光卡')
    return
  }
})

const body = ref<HTMLElement>()
const dragging = ref(false)
onMounted(() => store.setV2Active(true))

onBeforeUnmount(() => {
  store.setV2Active(false)
})

/** Below this the two columns stack, so the divider turns horizontal. */
const STACK_QUERY = '(max-width: 899px)'

function isStacked(): boolean {
  return typeof window !== 'undefined' && window.matchMedia?.(STACK_QUERY).matches === true
}

function updateFromPointer(event: PointerEvent) {
  const rect = body.value?.getBoundingClientRect()
  if (!rect?.width || !rect.height)
    return
  if (isStacked()) {
    // Stacked: the chat sits at the bottom, so the fraction it keeps is
    // measured from the bottom edge up.
    store.setStackRatio(((rect.bottom - event.clientY) / rect.height) * 100)
    return
  }
  store.setSplitRatio(((event.clientX - rect.left) / rect.width) * 100)
}

function onPointerDown(event: PointerEvent) {
  dragging.value = true
  ;(event.currentTarget as HTMLElement).setPointerCapture?.(event.pointerId)
  event.preventDefault()
}

function onPointerMove(event: PointerEvent) {
  if (dragging.value)
    updateFromPointer(event)
}

function onPointerUp(event: PointerEvent) {
  if (!dragging.value)
    return
  dragging.value = false
  ;(event.currentTarget as HTMLElement).releasePointerCapture?.(event.pointerId)
}

/** Keyboard dragging: a divider that only works with a mouse is not a divider. */
function onDividerKeydown(event: KeyboardEvent) {
  const stacked = isStacked()
  const grow = stacked ? 'ArrowUp' : 'ArrowRight'
  const shrink = stacked ? 'ArrowDown' : 'ArrowLeft'
  const step = event.key === grow ? 2 : event.key === shrink ? -2 : 0
  if (!step)
    return
  event.preventDefault()
  if (stacked)
    store.setStackRatio(stackRatio.value + step)
  else
    store.setSplitRatio(splitRatio.value + step)
}
</script>

<template>
  <main class="school">
    <header class="mast">
      <h1><span class="mark"><i class="i-ph:cube-duotone" /></span>宜小智<span class="brand-extra">创作工坊</span></h1>
      <ol aria-label="创作步骤">
        <li v-for="(label, i) in ['说想法', '选设计', '看模型']" :key="label" :class="{ active: step === i + 1, done: step > i + 1 }" :aria-current="step === i + 1 ? 'step' : undefined">
          <b><i v-if="step > i + 1" class="i-ph:check-bold" /><template v-else>{{ i + 1 }}</template></b>{{ label }}
        </li>
      </ol>
      <nav>
        <button :disabled="busy" class="new" title="新作品" @click="newProject"><i class="i-ph:plus-bold" /><span>新作品</span></button>
        <button title="本机作品" aria-label="本机作品" @click="browseWorks"><i class="i-ph:folder-open-duotone" /></button>
        <details>
          <summary aria-label="更多工具" title="更多工具"><i class="i-ph:squares-four-duotone" /></summary>
          <div class="extras" @click="($event.currentTarget as HTMLElement).parentElement?.removeAttribute('open')">
            <button @click="workbench = 'laser'">激光卡片</button>
            <button @click="workbench = 'print'">打印指南</button>
            <a href="/yxz-scene" target="_blank" rel="noopener">真实场景</a>
          </div>
        </details>
        <button aria-label="老师设置" title="老师设置 · 模型与密钥" @click="setupOpen = true"><i class="i-ph:gear-six-bold" /></button>
      </nav>
    </header>
    <div ref="body" class="workspace-body" :style="`--yxz-split: ${splitRatio}%; --yxz-stack: ${stackRatio}%`">
      <SessionPane :key="session.activeSessionId" class="workspace-chat" />
      <div
        class="workspace-divider"
        role="separator"
        aria-orientation="vertical"
        aria-label="拖动调整对话与预览的宽度"
        :aria-valuenow="splitRatio"
        aria-valuemin="20"
        aria-valuemax="70"
        tabindex="0"
        :class="dragging ? 'is-dragging' : ''"
        @pointerdown="onPointerDown"
        @pointermove="onPointerMove"
        @pointerup="onPointerUp"
        @pointercancel="onPointerUp"
        @keydown="onDividerKeydown"
      />

      <PreviewWorkspace class="workspace-preview min-h-0 min-w-0" />
    </div>

    <div v-if="worksOpen" class="scrim" @click.self="worksOpen = false">
      <section class="library" role="dialog" aria-label="本机作品">
        <div><h2>本机作品</h2><button aria-label="关闭作品" @click="worksOpen = false"><i class="i-ph:x-bold" /></button></div>
        <p>{{ worksMessage || '最近完成的模型 · 只保存在这台电脑上' }}</p>
        <div class="works">
          <button v-for="work in works" :key="work.session + work.relief" :disabled="store.tabs.some(t => t.sessionId === work.session && t.status === 'loading')" @click="showWork(work)">
            <img v-if="work.picture" :src="absoluteApiUrl(work.picture)" alt="" loading="lazy">
            <i v-else class="i-ph:cube-duotone" />
            {{ work.relief ? '立体浮雕' : '3D 模型' }}
            <small>{{ new Date(work.updated).toLocaleString('zh-CN', { dateStyle: 'short', timeStyle: 'short' }) }}</small>
          </button>
        </div>
      </section>
    </div>
    <YXZCreationWorkbench v-if="workbench" :open="true" :mode="workbench" @update:open="workbench = undefined" @status="workbench = undefined" />
    <!-- Overlay, not a page: the visitor keeps the conversation in view behind it. -->
    <div
      v-if="setupOpen"
      class="absolute inset-0 z-30 flex items-stretch justify-center bg-black/40 p-3 backdrop-blur-sm"
      @click.self="setupOpen = false"
    >
      <ProviderSetup class="max-w-3xl" @close="setupOpen = false" />
    </div>
  </main>
</template>

<style scoped src="./school.css"></style>
