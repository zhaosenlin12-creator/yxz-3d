<script setup lang="ts">
import type { ChatAssistantMessage, ChatHistoryItem, ChatSlices, ChatSlicesText } from '../../../../types/chat'

import { isStageCapacitor, isStageWeb } from '@proj-airi/stage-shared'
import { computed } from 'vue'

import YXZCreationMessageCard from '../../../scenes/YXZCreationMessageCard.vue'
import YXZLaserCardMessageCard from '../../../scenes/YXZLaserCardMessageCard.vue'
import ChatResponsePart from './response-part.vue'
import ChatToolCallBlock from './tool-call-block.vue'

import { MarkdownRenderer } from '../../../markdown'
import { getChatHistoryItemCopyText } from '../utils'
import { ChatActionMenu } from './action-menu'

const props = withDefaults(defineProps<{
  message: ChatAssistantMessage
  label: string
  showPlaceholder?: boolean
  variant?: 'desktop' | 'mobile'
}>(), {
  showPlaceholder: false,
  variant: 'desktop',
})

const emit = defineEmits<{
  (e: 'copy'): void
  (e: 'delete'): void
  (e: 'adoptCreation'): void
  (e: 'redescribeCreation'): void
}>()

// Internal stage direction (`[ACT:{"emotion":...}]`) drives the avatar and
// must never leak into the bubble.  The model sometimes emits it without the
// closing bracket, so fall back to dropping the whole leading line.
function stripAct(text: string): string {
  let out = text.replace(/^\s*\[ACT[\s\S]*?\]\s*/, '')
  if (/^\s*\[ACT/.test(out))
    out = out.replace(/^\s*\[ACT.*(?:\r?\n|$)/, '')
  return out.replace(/^\s*\n/, '')
}

const resolvedSlices = computed<ChatSlices[]>(() => {
  if (props.message.slices?.length) {
    return props.message.slices.map((slice) => {
      if (slice.type === 'text' && typeof slice.text === 'string')
        return { ...slice, text: stripAct(slice.text) }
      return slice
    })
  }

  if (typeof props.message.content === 'string' && props.message.content.trim()) {
    return [{ type: 'text', text: stripAct(props.message.content) } satisfies ChatSlicesText]
  }

  if (Array.isArray(props.message.content)) {
    const textPart = props.message.content.find(part => 'type' in part && part.type === 'text') as { text?: string } | undefined
    if (textPart?.text)
      return [{ type: 'text', text: stripAct(textPart.text) } satisfies ChatSlicesText]
  }

  return []
})

const showLoader = computed(() => props.showPlaceholder && resolvedSlices.value.length === 0)
// A tool call is in flight (preview / 3D generation / laser svg...) — show an explicit
// "making" hint so the user never thinks the chat froze.
const toolPending = computed(() => {
  if (props.showPlaceholder)
    return false
  const slices = props.message.slices ?? []
  const last = slices.at(-1)
  return !!last && last.type === 'tool-call'
})
const containerClass = computed(() => props.variant === 'mobile' ? 'mr-0' : 'mr-12')
const boxClasses = computed(() => [
  // NOTICE: 深色模式下原来是 primary-950/80（暗青），在深蓝底图上看不出边界。
  // 改成白色玻璃 + 白字，气泡从背景里浮起来。
  props.variant === 'mobile'
    ? 'px-2 py-2 text-sm bg-white/10 border border-white/15 backdrop-blur-sm text-white/95'
    : 'px-3 py-3 bg-white/10 border border-white/15 backdrop-blur-sm text-white/95',
])
const copyText = computed(() => getChatHistoryItemCopyText(props.message as ChatHistoryItem))
const creation = computed(() => props.message.yxzCreation)
const laserCard = computed(() => props.message.yxzLaserCard)
const isInternalTool = (toolName: string) => toolName.startsWith('builtIn_')
// The exhibition tools (yxz_generatePreview / yxz_generate3DModel /
// yxz_laserCard) are product features, not developer tools: the visitor
// already gets a real card for them (方案预览 / 3D 模型 / 切割名片).
// Showing the raw tool name plus its JSON arguments next to the reply
// reads as leftover debug text, so those blocks stay hidden. The message
// itself must NOT be hidden - it carries the assistant's actual answer.
const isVisitorHiddenTool = (toolName: string) => isInternalTool(toolName) || toolName.startsWith('yxz_')
const hideInternalFailure = computed(() => !creation.value && !laserCard.value
  && props.message.slices?.some(slice => slice.type === 'tool-call' && isInternalTool(slice.toolCall.toolName)))
</script>

<template>
  <div v-if="!hideInternalFailure" flex :class="containerClass" class="ph-no-capture">
    <ChatActionMenu
      :copy-text="copyText"
      :can-delete="!showPlaceholder"
      @copy="emit('copy')"
      @delete="emit('delete')"
    >
      <template #default="{ setMeasuredElement }">
        <div
          :ref="setMeasuredElement"
          flex="~ col" shadow="sm black/20"
          min-w-20 rounded-xl h="unset <sm:fit"
          :class="[
            boxClasses,
            (isStageWeb() || isStageCapacitor()) && props.variant === 'mobile' ? 'select-none sm:select-auto' : '',
          ]"
        >
          <div>
            <span text-sm text="white/60" font-normal class="inline <sm:hidden">{{ label }}</span>
          </div>
          <div v-if="resolvedSlices.length > 0" class="break-words" text="white/95">
            <template v-for="(slice, sliceIndex) in resolvedSlices" :key="sliceIndex">
              <ChatToolCallBlock
                v-if="slice.type === 'tool-call' && !isVisitorHiddenTool(slice.toolCall.toolName)"
                :tool-name="slice.toolCall.toolName"
                :args="slice.toolCall.args"
                class="mb-2"
              />
              <template v-else-if="slice.type === 'tool-call-result'" />
              <template v-else-if="slice.type === 'text'">
                <MarkdownRenderer :content="slice.text" />
              </template>
            </template>
          </div>
          <div v-else-if="showLoader" class="flex items-center gap-2 py-0.5">
            <div i-eos-icons:three-dots-loading />
            <span class="text-xs text-white/70">宜小智 正在思考，请稍候…</span>
          </div>
          <div v-else-if="toolPending" class="flex items-center gap-2 py-0.5 text-xs text-white/70">
            <div i-eos-icons:three-dots-loading />
            <span>宜小智 正在制作，请耐心等待…</span>
          </div>

          <ChatResponsePart
            v-if="message.categorization"
            :message="message"
            :variant="variant"
          />

          <YXZCreationMessageCard
            v-if="creation"
            :preview-src="creation.preview.src"
            :preview-index="creation.preview.index"
            :caption="creation.preview.caption"
            :description="creation.description"
            :previews="creation.previews"
            :model-url="creation.model?.glbUrl"
            :stl-url="creation.model?.stlUrl"
            :session-id="creation.sessionId"
            :status="creation.status"
            :progress-msg="creation.progressMsg"
            :error-msg="creation.errorMsg"
            :interactive="false"
            class="mt-3"
          />
          <YXZLaserCardMessageCard
            v-if="laserCard"
            :session-id="laserCard.sessionId"
            :svg-url="laserCard.svgUrl"
            :png-url="laserCard.pngUrl"
            :front-url="laserCard.frontUrl"
            :back-url="laserCard.backUrl"
            :size-mm="laserCard.sizeMm"
            :back-template="laserCard.backTemplate"
            :artwork-session-id="laserCard.artworkSessionId"
            :artwork-image-index="laserCard.artworkImageIndex"
            :name="laserCard.name"
            :description="laserCard.description"
            :has-artwork="laserCard.hasArtwork"
            class="mt-3"
          />
        </div>
      </template>
    </ChatActionMenu>
  </div>
</template>
