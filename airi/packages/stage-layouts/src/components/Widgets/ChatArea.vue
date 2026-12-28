<script setup lang="ts">
import type { ChatProvider } from '@xsai-ext/providers/utils'

import { YXZCreationWorkbench } from '@proj-airi/stage-ui/components/scenes'
import { getYXZPrintApiBase } from '@proj-airi/stage-ui/composables/use-yxz-print-preview'
import { useYXZRequirementMemory } from '@proj-airi/stage-ui/composables/use-yxz-requirement-memory'
import { useYXZVoiceInput } from '@proj-airi/stage-ui/composables/use-yxz-voice-input'
import { hasChatProvider } from '@proj-airi/stage-ui/composables/use-yxz-provider-bridge'
import { publishModelTab, publishPreviewTabs } from '@proj-airi/stage-ui/composables/use-yxz-preview-tabs'
import { useChatOrchestratorStore } from '@proj-airi/stage-ui/stores/chat'
import { useChatSessionStore } from '@proj-airi/stage-ui/stores/chat/session-store'
import { resolveFallbackCandidates } from '@proj-airi/stage-ui/stores/llm'
import { useConsciousnessStore } from '@proj-airi/stage-ui/stores/modules/consciousness'
import { useHearingStore } from '@proj-airi/stage-ui/stores/modules/hearing'
import { useProvidersStore } from '@proj-airi/stage-ui/stores/providers'
import { useSettings, useSettingsAudioDevice } from '@proj-airi/stage-ui/stores/settings'
import { useYXZWorkspaceStore } from '@proj-airi/stage-ui/stores/workspace'
import { BasicTextarea, FieldCombobox } from '@proj-airi/ui'
import { useLocalStorage } from '@vueuse/core'
import { storeToRefs } from 'pinia'
import { DropdownMenuContent, DropdownMenuItem, DropdownMenuPortal, DropdownMenuRoot, DropdownMenuTrigger, PopoverContent, PopoverRoot, PopoverTrigger } from 'reka-ui'
import { computed, nextTick, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { toast } from 'vue-sonner'

import CameraCapture from './CameraCapture.vue'

import { ChatSendTimeoutError, notifyYXZChatRecovery, withChatSendTimeout } from './chat-send-recovery'
import { useYXZChatTurnGuard } from './use-yxz-chat-turn-guard'

const props = defineProps<{ student?: boolean }>()
const messageInput = ref('')
const inputElement = ref<HTMLTextAreaElement>()
const uploading = ref(false)
const mediaError = ref('')
let currentUpload: AbortController | undefined

function fillIdea(text: string) {
  messageInput.value = text
  nextTick(() => inputElement.value?.focus())
}
defineExpose({ fillIdea })
const hearingPopoverOpen = ref(false)
const isComposing = ref(false)
const workbenchOpen = ref(false)
const workbenchMode = ref<'laser' | 'print'>('laser')
// The tabbed workspace renders previews as tabs; its dialog would duplicate them.
const workspaceStore = useYXZWorkspaceStore()
const cameraModalOpen = ref(false)
const uploadedImagePath = computed(() => requirementMemory.state.value?.referenceImage?.path)
const imageFileInput = ref<HTMLInputElement>()
const DOUBLE_ENTER_INTERVAL_MS = 300
const TRAILING_NEWLINES_REGEX = /[\r\n]+$/
const SEND_MODES = ['enter', 'ctrl-enter', 'double-enter'] as const
type SendMode = (typeof SEND_MODES)[number]
const sendMode = useLocalStorage<SendMode>('ui/chat/settings/send-mode', 'enter')
const lastEnterTime = ref(0)
const STALE_TRANSPORT_ERROR_REGEX = /structuredClone|无法在[“"]Window[”"]上执行/

const providersStore = useProvidersStore()
const consciousnessStore = useConsciousnessStore()
const { activeProvider, activeModel } = storeToRefs(consciousnessStore)

/**
 * A packaged build ships without keys, so the most likely first action is
 * typing a message that cannot be answered.  Saying so above the input beats a
 * toast after the failure ("刚才没有连接成功" explains nothing).
 */
const chatReady = computed(() => hasChatProvider({ providers: providersStore, consciousness: consciousnessStore }))

/** The send button lights up only when there is something to send. */
const canSend = computed(() => Boolean(messageInput.value.trim()) && !sendInFlight.value)
const { stageModelSelected, themeColorsHueDynamic } = storeToRefs(useSettings())
const isYXZExhibition = computed(() => stageModelSelected.value === 'preset-yxz')
const quickStartPrompts = [
  '帮我设计一个校园纪念徽章',
  '我想做一个可爱的桌面摆件',
  '帮我把一个环保创意做成 3D 作品',
] as const

const { askPermission } = useSettingsAudioDevice()
const { selectedAudioInput, audioInputs } = storeToRefs(useSettingsAudioDevice())
const chatOrchestrator = useChatOrchestratorStore()
const chatSession = useChatSessionStore()
const requirementMemory = useYXZRequirementMemory()
const { cancelPendingSends, ingest, onAfterMessageComposed } = chatOrchestrator
// A turn is in flight: a second tap must not queue another identical turn.
const sendInFlight = ref(false)
const { messages } = storeToRefs(chatSession)
const { t } = useI18n()
const sendModeLabels = computed<Record<SendMode, string>>(() => ({
  'enter': t('stage.send-mode.enter'),
  'ctrl-enter': t('stage.send-mode.ctrl-enter'),
  'double-enter': t('stage.send-mode.double-enter'),
}))

// Speech input pipeline
const hearingStore = useHearingStore()
const { autoSendEnabled, autoSendDelay } = storeToRefs(hearingStore)

// Auto-send logic
let autoSendTimeout: ReturnType<typeof setTimeout> | undefined
const pendingAutoSendText = ref('')

function clearPendingAutoSend() {
  if (autoSendTimeout) {
    clearTimeout(autoSendTimeout)
    autoSendTimeout = undefined
  }
  pendingAutoSendText.value = ''
}

/**
 * Insert recognized speech at the textarea caret (or replace the current
 * selection), falling back to appending at the end when the input is not
 * focused. Keeps the caret right after the inserted text so students can
 * keep talking / continue typing.
 */
function insertTranscriptAtCaret(text: string) {
  const current = messageInput.value
  const el = inputElement.value ?? document.activeElement as HTMLTextAreaElement | null
  if (el && el.tagName === 'TEXTAREA' && typeof el.selectionStart === 'number') {
    const start = el.selectionStart
    const end = el.selectionEnd
    const replacement = start === end ? `${text} ` : text
    messageInput.value = current.slice(0, start) + replacement + current.slice(end)
    nextTick(() => {
      const caret = start + replacement.length
      el.focus()
      el.setSelectionRange(caret, caret)
    })
    return
  }
  const trimmed = current.trim()
  messageInput.value = trimmed ? `${trimmed} ${text}` : text
}

function scheduleAutoSend() {
  if (autoSendTimeout)
    clearTimeout(autoSendTimeout)

  autoSendTimeout = setTimeout(() => {
    autoSendTimeout = undefined
    void runAutoSend()
  }, autoSendDelay.value)
}

async function runAutoSend() {
  if (!autoSendEnabled.value) {
    clearPendingAutoSend()
    return
  }

  // A turn is still running: wait for it instead of queueing a second one.
  if (sendInFlight.value) {
    scheduleAutoSend()
    return
  }

  const textToSend = pendingAutoSendText.value.trim()
  if (!textToSend)
    return

  try {
    messageInput.value = ''
    pendingAutoSendText.value = ''
    await sendMessage(textToSend)
  }
  catch (err) {
    console.error('[ChatArea] Auto-send error:', err)
    messageInput.value = [textToSend, messageInput.value.trim()].filter(Boolean).join(' ')
    pendingAutoSendText.value = [textToSend, pendingAutoSendText.value.trim()].filter(Boolean).join(' ')
    recoverFromSendError(err)
  }
}

// A turn can legitimately take minutes: four preview images plus a 3D model.
// The stall detector must therefore see that the assistant is still working,
// otherwise a slow-but-healthy turn is aborted and the visitor is left
// looking at a chat that never answers.  The guard is shared with the
// narrow layout so the two cannot drift apart again.
const { chatProgressStamp, chatTurnIsBusy } = useYXZChatTurnGuard()

async function sendMessage(text: string, providerId?: string, model?: string) {
  if (sendInFlight.value) {
    console.warn('[ChatArea] Send ignored: a turn is already running')
    return
  }

  sendInFlight.value = true
  const pid = providerId ?? activeProvider.value
  try {
    const operation = (async () => {
      const providerConfig = providersStore.getProviderConfig(pid)
      await ingest(text, {
        chatProvider: await providersStore.getProviderInstance(pid) as ChatProvider,
        // A backup channel speaks its own model: sending "MiniMax-M2.7" to
        // DeepSeek (or the other way round) is exactly the "please pick
        // another model" dead end this app is supposed to handle itself.
        model: model || activeModel.value,
        providerConfig,
        providerId: pid,
      })
    })()

    return await withChatSendTimeout(
      operation,
      () => {
        cancelPendingSends(chatSession.activeSessionId)
      },
      chatProgressStamp,
      { isTurnActive: chatTurnIsBusy },
    )
  }
  finally {
    sendInFlight.value = false
  }
}

// One automatic retry per preserved message: a failed turn is retried
// through the next configured chat channel before the recovery toast
// surfaces.  Students should not have to understand provider failures at all.
let lastAutoRetriedText = ''

// The failed turn already appended the visitor's question to the session.
// Drop that copy before a retry so the chat keeps exactly one of it.
function removeTrailingUserMessage(text: string) {
  const sessionId = chatSession.activeSessionId
  const messages = chatSession.getSessionMessages(sessionId)

  const last = messages.at(-1)
  if (!last || last.role !== 'user')
    return

  const content = typeof last.content === 'string' ? last.content : ''
  if (content.trim() !== text.trim())
    return

  chatSession.setSessionMessages(sessionId, messages.slice(0, -1))
}

async function recoverFromSendError(error: unknown) {
  // Keep implementation details in the console only. The conversation should
  // remain readable and actionable for a visitor at the exhibition.
  const timedOut = error instanceof ChatSendTimeoutError
  const retryText = pendingAutoSendText.value.trim() || messageInput.value.trim()

  if (retryText && retryText !== lastAutoRetriedText) {
    // The visitor never picks a model: the app walks the configured backup
    // channels itself.  The explicit fallback list (provider + model) comes
    // first; the remaining chat providers are the last resort.
    const { candidates } = resolveFallbackCandidates({
      providerId: activeProvider.value,
      model: activeModel.value,
      scope: 'consciousness',
    })
    const configuredChat = providersStore.persistedChatProvidersMetadata ?? []
    const backups = [
      ...candidates.map(candidate => ({ providerId: candidate.providerId, model: candidate.model })),
      ...configuredChat
        .filter(meta => meta.id !== activeProvider.value && !candidates.some(candidate => candidate.providerId === meta.id))
        .map(meta => ({ providerId: meta.id, model: '' })),
    ]

    for (const backup of backups) {
      lastAutoRetriedText = retryText
      toast.info('正在换一条可用通道继续…')
      try {
        removeTrailingUserMessage(retryText)
        await sendMessage(retryText, backup.providerId, backup.model || undefined)
        pendingAutoSendText.value = ''
        messageInput.value = ''
        return
      }
      catch (retryError) {
        console.warn('[ChatArea] Backup provider retry failed:', retryError)
      }
    }
  }

  console.error('[ChatArea] Send recovery:', error)
  notifyYXZChatRecovery()
  toast.error(timedOut ? '连接等待时间较长' : '刚才没有连接成功', {
    description: timedOut
      ? '我已经保留你的内容，稍等一下再点发送就能继续。'
      : '我已经保留你的内容，请再试一次。',
  })

  // Remove only stale internal transport cards left by an older session.
  const cleanMessages = messages.value.filter(message => message.role !== 'error' || !STALE_TRANSPORT_ERROR_REGEX.test(message.content))
  if (cleanMessages.length !== messages.value.length)
    chatSession.setSessionMessages(chatSession.activeSessionId, cleanMessages)
}

async function handleSend() {
  if (props.student) {
    if (uploading.value || workspaceStore.listening)
      return
    if (!chatReady.value) {
      workspaceStore.setupRequested = true
      return
    }
  }
  if (!messageInput.value.trim() || isComposing.value || sendInFlight.value) {
    return
  }

  const textToSend = messageInput.value
  messageInput.value = ''

  try {
    await sendMessage(textToSend)
  }
  catch (error) {
    messageInput.value = textToSend
    recoverFromSendError(error)
  }
}

async function sendQuickStart(prompt: string) {
  if (messageInput.value.trim() || sendInFlight.value)
    return

  messageInput.value = prompt
  await handleSend()
}

/** The newest assistant message that carries a creation payload. */
const latestCreation = computed(() => {
  const list = messages.value as Array<{ role?: string, yxzCreation?: { sessionId?: string, description?: string, preview?: { index?: number, src?: string, caption?: string }, model?: unknown } }>
  for (let index = list.length - 1; index >= 0; index--) {
    const message = list[index]
    if (message?.role === 'assistant' && message.yxzCreation)
      return message.yxzCreation
  }
  return undefined
})

// + menu: continue the current design in the right pane (image / canvas / model
// tabs).  It used to open `/yxz-studio` in a second browser window.
function openPresetYXZ3D() {
  const creation = latestCreation.value
  if (!creation?.sessionId)
    return
  publishPreviewTabs(creation.sessionId, [{
    index: creation.preview?.index ?? 0,
    src: creation.preview?.src ?? '',
    caption: creation.preview?.caption || creation.description || '宜小智创作方案',
  }])
  if (creation.model)
    publishModelTab(creation.sessionId, '3D 模型')
}

// + menu: open the guided creation workbench. The laser branch drives the
// full chain (conversation -> preview -> studio -> 3D -> SVG -> xTool) and the
// print branch drives the same chain up to the printable STL.
function openWorkbench(mode: 'laser' | 'print') {
  workbenchMode.value = mode
  workbenchOpen.value = true
}

function handleWorkbenchStatus(status: string) {
  if (status === 'sent')
    workbenchOpen.value = false
}

/**
 * Upload a picture (camera shot or picked file) and remember it as the shape
 * reference for the next creation round.
 *
 * Whatever the visitor already typed travels along with the picture so the
 * vision model reads the image *together with* the request ("this cat, but as
 * a lamp") instead of captioning it in isolation.  The returned session id
 * is what the preview step later asks for image-to-image generation.
 */
async function describePicture() {
  const refImage = requirementMemory.state.value?.referenceImage
  if (!refImage || uploading.value)
    return
  const controller = new AbortController()
  currentUpload = controller
  uploading.value = true
  mediaError.value = ''
  try {
    // Only an explicit request to read the picture may send it to a vision provider.
    const response = await fetch(getYXZPrintApiBase() + refImage.path, { signal: controller.signal })
    if (!response.ok)
      throw new Error()
    const form = new FormData()
    form.append('image', await response.blob(), 'reference.png')
    form.append('source', 'picker')
    form.append('prompt', messageInput.value.trim())
    const reply = await fetch(getYXZPrintApiBase() + '/api/upload-image', {
      method: 'POST', body: form, signal: controller.signal,
    })
    const data = await reply.json()
    if (controller.signal.aborted)
      return
    if (!reply.ok || !data.description || /^一张 \d+x\d+ 的照片$/.test(data.description))
      throw new Error()
    requirementMemory.update({ referenceImage: { ...refImage, description: data.description } })
    fillIdea([data.description, messageInput.value.trim()].filter(Boolean).join(' '))
  }
  catch {
    if (!controller.signal.aborted)
      mediaError.value = '没能读出图片内容。你可以自己描述，或直接做浮雕。'
  }
  finally {
    uploading.value = false
  }
}
async function uploadImageBlob(blob: Blob, filename: string, source: 'camera' | 'picker') {
  if (uploading.value)
    return
  mediaError.value = ''
  if (!blob.type.startsWith('image/') || blob.size > 15 * 1024 * 1024) {
    mediaError.value = '请选择小于 15 MB 的图片'
    toast.error(mediaError.value)
    return
  }
  const controller = new AbortController()
  currentUpload = controller
  uploading.value = true
  const wish = messageInput.value.trim()
  const formData = new FormData()
  formData.append('image', blob, filename)
  formData.append('source', source)
  formData.append('prompt', wish)
  if (props.student)
    formData.append('describe', 'false')

  const uploadingToast = toast.loading('正在上传图片...')

  try {
    const response = await fetch(`${getYXZPrintApiBase()}/api/upload-image`, {
      method: 'POST',
      body: formData,
      signal: controller.signal,
    })

    if (!response.ok) {
      let detail = `上传失败（${response.status}）`
      try {
        const raw = await response.json()
        if (raw && typeof raw.detail === 'string' && raw.detail)
          detail = raw.detail
      }
      catch {
        // Keep the generic message.
      }
      throw new Error(detail)
    }

    const result = await response.json()
    if (controller.signal.aborted)
      return

    // The picture becomes the reference of the next creation round.
    requirementMemory.update({
      referenceImage: {
        sessionId: result.session_id,
        path: result.image_path,
        description: result.description || '',
        width: result.width,
        height: result.height,
        // Remember which conversation the picture belongs to: a picture
        // from an earlier chat must not silently become the shape
        // reference of a brand new request.
        chatSessionId: chatSession.activeSessionId,
      },
    })

    toast.dismiss(uploadingToast)
    if (!props.student)
      toast.success('图片已上传', { description: result.description || '可以开始创作了' })

    if (props.student) {
      workspaceStore.openTab({
        kind: 'image', sessionId: result.session_id, index: 0,
        title: source === 'camera' ? '我的照片' : '我的图片',
        status: 'ready', source: result.image_path,
      })
      inputElement.value?.focus()
      return
    }
    // Keep what the visitor already wrote and add the picture context.
    const description = result.description || '这张图片'
    const existing = messageInput.value.trim()
    messageInput.value = existing
      ? `[参考图片: ${description}] ${existing}`
      : `[参考图片: ${description}] 帮我把这张图做成一个可以3D打印的作品`

    await nextTick()
    const textarea = document.querySelector('textarea')
    if (textarea) {
      textarea.focus()
      // Move cursor to end
      textarea.setSelectionRange(messageInput.value.length, messageInput.value.length)
    }
  }
  catch (error) {
    toast.dismiss(uploadingToast)
    if (controller.signal.aborted)
      return
    mediaError.value = error instanceof Error && !error.message.includes('cannot identify')
      ? error.message : '图片打不开，试试 PNG 或 JPG 格式'
    toast.error('图片上传失败', {
      description: error instanceof Error ? error.message : '请检查网络连接或稍后重试',
    })
  }
  finally {
    toast.dismiss(uploadingToast)
    uploading.value = false
  }
}

// Camera capture: handle photo taken from camera
async function handleCameraImage(_imageDataUrl: string, blob: Blob) {
  cameraModalOpen.value = false
  await uploadImageBlob(blob, 'camera-capture.jpg', 'camera')
}

// Picked file: the same pipeline as the camera shot.
function handleImageFileChange(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  // Allow picking the very same file again.
  input.value = ''
  if (!file)
    return
  if (!file.type.startsWith('image/')) {
    toast.error('只能上传图片文件')
    return
  }
  void uploadImageBlob(file, file.name || 'upload.png', 'picker')
}

function acceptImage(event: DragEvent | ClipboardEvent) {
  const files = 'clipboardData' in event ? event.clipboardData?.files : event.dataTransfer?.files
  if (!files?.length)
    return
  event.preventDefault()
  void uploadImageBlob(files[0], files[0].name, 'picker')
}

function openImagePicker() {
  imageFileInput.value?.click()
}

function removeUploadedImage() {
  requirementMemory.update({ referenceImage: null })
}

function sendFromKeyboard() {
  messageInput.value = messageInput.value.replace(TRAILING_NEWLINES_REGEX, '')
  void handleSend()
}

function handleMessageInputKeydown(event: KeyboardEvent) {
  if (isComposing.value || event.key !== 'Enter')
    return

  const hasControl = event.ctrlKey || event.metaKey
  const hasShift = event.shiftKey

  switch (sendMode.value) {
    case 'enter':
      if (!hasShift && !hasControl) {
        event.preventDefault()
        sendFromKeyboard()
      }
      return
    case 'ctrl-enter':
      if (hasControl) {
        event.preventDefault()
        sendFromKeyboard()
      }
      return
    case 'double-enter':
      if (!hasShift && !hasControl) {
        const now = Date.now()
        if (now - lastEnterTime.value < DOUBLE_ENTER_INTERVAL_MS) {
          event.preventDefault()
          sendFromKeyboard()
          lastEnterTime.value = 0
        }
        else {
          lastEnterTime.value = now
        }
      }
  }
}

watch(hearingPopoverOpen, async (value) => {
  if (value) {
    await askPermission()
  }
})

onAfterMessageComposed(async () => {
})

onUnmounted(() => {
  // Clear auto-send timeout on unmount
  if (autoSendTimeout) {
    clearTimeout(autoSendTimeout)
    autoSendTimeout = undefined
  }
})

// --- Voice input -------------------------------------------------------
// The browser only records the clip; the recognition itself runs on the
// machine that serves 宜小智 (see useYXZVoiceInput).  No API key, no
// network, and the same answer on every computer in the room.
const voice = useYXZVoiceInput({
  deviceId: () => selectedAudioInput.value || undefined,
  onText: (text) => {
    // Fill the recognised speech into the input box at the caret.
    insertTranscriptAtCaret(text)
    if (autoSendEnabled.value && !props.student) {
      pendingAutoSendText.value = text
      scheduleAutoSend()
    }
    else {
      clearPendingAutoSend()
    }
  },
  onError: (description) => {
    if (props.student)
      mediaError.value = description
    else
      toast.error('语音输入失败', { description })
  },
})

const isVoiceRecording = computed(() => voice.state.value === 'recording')
const voiceState = voice.state
const voiceLevel = voice.level
const voiceElapsed = voice.elapsed
const voicePartialText = voice.partialText
const voiceTranscribingFor = voice.transcribingFor

async function toggleVoiceRecording() {
  if (voice.state.value === 'recording') {
    await voice.stop()
    return
  }
  if (voice.state.value === 'transcribing')
    return
  mediaError.value = ''
  await voice.start()
}

// Watch for auto-send setting changes and clear pending sends if disabled
watch(voiceState, (state) => {
  if (props.student)
    workspaceStore.listening = ['requesting', 'recording', 'transcribing'].includes(state)
}, { flush: 'sync' })
onUnmounted(() => {
  currentUpload?.abort()
  if (props.student)
    workspaceStore.listening = false
})

watch(autoSendEnabled, (enabled) => {
  if (!enabled) {
    // Auto-send was disabled - clear any pending auto-send
    clearPendingAutoSend()
    console.info('[ChatArea] Auto-send disabled, cleared pending text')
  }
})

watch(sendMode, () => {
  lastEnterTime.value = 0
})
</script>

<template>
  <section v-if="student" class="composer" @dragover.prevent @drop.prevent="acceptImage" @paste="acceptImage">
    <input ref="imageFileInput" hidden type="file" accept="image/png,image/jpeg,image/webp,image/bmp" @change="handleImageFileChange">
    <div v-if="mediaError" class="notice error" role="alert">{{ mediaError }}<button aria-label="关闭提示" @click="mediaError = ''">×</button></div>
    <div v-if="uploading" class="notice" role="status">正在读图片…<button @click="currentUpload?.abort()">取消</button></div>
    <div v-else-if="uploadedImagePath" class="notice">
      <img :src="getYXZPrintApiBase() + uploadedImagePath" alt="参考图">
      参考图
      <button title="将这张图交给云端识别" @click="describePicture">云端读图</button>
      <button @click="removeUploadedImage">移除</button>
    </div>
    <div v-if="workspaceStore.listening" class="notice listening" role="status">
      <div class="meter"><b v-for="n in 5" :key="n" :style="{ height: (5 + voiceLevel * (30 - Math.abs(3-n)*9)) + 'px' }" /></div>
      <span>{{ voicePartialText || (voiceState === 'requesting' ? '请允许使用麦克风' : isVoiceRecording ? '我在听，说完点完成' : '正在转成文字…') }}</span>
      <small v-if="isVoiceRecording">{{ Math.floor(voiceElapsed) }}s</small>
      <button @click="voice.cancel()">取消</button>
    </div>
    <textarea ref="inputElement" v-model="messageInput" aria-label="创作想法" :placeholder="uploadedImagePath ? '想把这张图变成什么？' : '说说你的想法，或把图片拖到这里…'" rows="2" @compositionstart="isComposing = true" @compositionend="isComposing = false" @keydown="handleMessageInputKeydown" />
    <div class="actions">
      <button :class="{ recording: isVoiceRecording }" :disabled="voiceState === 'requesting' || voiceState === 'transcribing' || uploading" @click="toggleVoiceRecording">
        <i :class="isVoiceRecording ? 'i-ph:stop-fill' : 'i-ph:microphone-duotone'" />{{ isVoiceRecording ? '完成' : '语音' }}
      </button>
      <button :disabled="uploading || workspaceStore.listening" @click="openImagePicker"><i class="i-ph:image-duotone" />图片</button>
      <button :disabled="uploading || workspaceStore.listening" @click="cameraModalOpen = true"><i class="i-ph:camera-duotone" />拍照</button>
      <button v-if="sendInFlight" aria-label="停止回答" class="send" @click="cancelPendingSends(chatSession.activeSessionId)"><i class="i-ph:stop-fill" /></button>
      <button v-else :disabled="!canSend || workspaceStore.listening || uploading" class="send" aria-label="发送" @click="handleSend()"><i class="i-ph:paper-plane-tilt-fill" /></button>
    </div>
    <button v-if="!chatReady" class="offline" @click="workspaceStore.setupRequested = true">对话待老师配置 · 仍可用图片做浮雕</button>
  </section>
  <div v-else h="<md:full" flex gap-2 class="ph-no-capture">
    <div
      :class="[
        'relative',
        'w-full',
        'bg-primary-200/20 dark:bg-primary-400/20',
      ]"
    >
      <div
        v-if="isYXZExhibition && !messageInput.trim()"
        class="yxz-quickstart flex flex-wrap gap-1.5 border-b border-primary-200/30 px-3 pb-2 pt-2"
        aria-label="宜小智体验示例"
      >
        <span class="w-full text-xs text-white/55">不知道怎么开始？选一个创作方向：</span>
        <button
          v-for="prompt in quickStartPrompts"
          :key="prompt"
          type="button"
          :disabled="sendInFlight"
          class="border border-white/20 rounded-full bg-white/10 px-2.5 py-1 text-xs text-white/85 backdrop-blur transition active:scale-95 disabled:cursor-not-allowed hover:bg-white/20 disabled:opacity-45"
          @click="void sendQuickStart(prompt)"
        >
          {{ prompt }}
        </button>
        <span
          v-if="sendInFlight"
          class="w-full text-xs text-primary-600/75 dark:text-primary-200/80"
        >
          宜小智正在思考，请稍候…
        </span>
      </div>

      <!-- Uploaded photo chip: the camera capture result that the agent can use -->
      <div
        v-if="uploadedImagePath"
        class="flex items-center gap-2 border-b border-primary-200/30 px-3 py-2"
      >
        <img
          :src="`${getYXZPrintApiBase()}${uploadedImagePath}`"
          alt="已上传的照片"
          class="h-10 w-10 shrink-0 border border-primary-200/60 rounded-lg object-cover"
        >
        <span class="min-w-0 flex-1 truncate text-xs text-white/60">
          图片已上传，可以补充你的创作想法
        </span>
        <button
          type="button"
          class="shrink-0 rounded-md px-2 py-1 text-xs text-neutral-400 transition hover:bg-neutral-100 dark:hover:bg-neutral-800"
          @click="removeUploadedImage"
        >
          移除
        </button>
      </div>

      <!--
        Live caption of what is being said.

        While the visitor talks, the quick recognition model puts their words
        on screen within about a second.  Without it the input box simply
        sits there for three seconds and the visitor concludes the
        microphone is broken.
      -->
      <div
        v-if="isVoiceRecording || voiceState === 'transcribing'"
        class="yxz-voice-caption flex items-start gap-2 border-b border-primary-200/30 px-3 py-2"
      >
        <span
          class="mt-1 h-2 w-2 shrink-0 rounded-full"
          :class="isVoiceRecording ? 'animate-pulse bg-rose-500' : 'bg-primary-500'"
        />
        <div class="min-w-0 flex-1">
          <p
            v-if="voicePartialText"
            class="truncate text-sm font-medium text-neutral-700 dark:text-neutral-200"
          >
            {{ voicePartialText }}
          </p>
          <p
            v-else
            class="text-sm text-white/60"
          >
            {{ isVoiceRecording ? '正在听…' : '正在识别…' }}
          </p>
          <p
            v-if="voiceState === 'transcribing'"
            class="mt-0.5 text-[11px] text-neutral-400"
          >
            正在整理成最终文字
          </p>
        </div>
        <span
          class="shrink-0 text-[11px] tabular-nums text-neutral-400"
        >
          {{ isVoiceRecording ? `${voiceElapsed.toFixed(0)}s` : `${(voiceTranscribingFor / 1000).toFixed(1)}s` }}
        </span>
      </div>

      <!-- No chat model yet: say it here, before the visitor types into a
           window that cannot answer. -->
      <div
        v-if="!chatReady"
        class="mx-2 mt-1 flex items-center gap-2 rounded-lg bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-900 dark:bg-amber-950/40 dark:text-amber-200"
        role="status"
      >
        <div class="i-ph:key-duotone h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        <span class="min-w-0 flex-1">还没有配置对话模型，现在发消息不会得到回复。配音和语音输入是内置免费的。</span>
        <a href="/setup" class="shrink-0 rounded bg-amber-500 px-2 py-0.5 text-white font-medium">去配置</a>
      </div>

      <input
        ref="imageFileInput"
        type="file"
        accept="image/*"
        class="hidden"
        @change="handleImageFileChange"
      >

      <BasicTextarea
        v-model="messageInput"
        :submit-on-enter="false"
        :placeholder="t('stage.message')"
        aria-label="给宜小智说话"
        text="white placeholder:white/45"
        bg="transparent"
        min-h="[100px]" max-h="[300px]" w-full
        rounded-t-xl p-4 font-medium pb="[60px]"
        outline-none transition="all duration-250 ease-in-out placeholder:all placeholder:duration-250 placeholder:ease-in-out"
        :class="{
          'transition-colors-none placeholder:transition-colors-none': themeColorsHueDynamic,
        }"
        @keydown="handleMessageInputKeydown"
        @compositionstart="isComposing = true"
        @compositionend="isComposing = false"
      />

      <!--
        发送按钮：原来只有「回车发送」，触屏和鼠标用户找不到任何可点的东西。
        放在输入区右下角，是这一屏唯一的实心主色按钮。
      -->
      <button
        type="button"
        class="absolute right-3 bottom-3 z-10 h-10 w-10 flex items-center justify-center rounded-full transition-all duration-200"
        :class="[
          canSend
            ? 'bg-[#2E7DFF] text-white shadow-[0_4px_16px_rgba(46,125,255,0.45)] hover:bg-[#4A90FF] active:scale-95'
            : 'bg-white/10 text-white/35 cursor-not-allowed',
        ]"
        :disabled="!canSend"
        :aria-label="sendInFlight ? '正在发送' : '发送'"
        :title="sendInFlight ? '正在发送' : '发送（回车）'"
        @click="void handleSend()"
      >
        <div v-if="sendInFlight" class="i-solar:loading-animation-linear h-5 w-5" />
        <div v-else class="i-ph:paper-plane-right-fill h-5 w-5" />
      </button>

      <!-- Bottom-left action buttons: Create (+) / Send mode / Microphone -->
      <div
        absolute bottom-2 left-2 z-10 flex items-center gap-2
      >
        <!-- Create menu: laser-cut business card -->
        <DropdownMenuRoot>
          <DropdownMenuTrigger as-child>
            <button
              :class="[
                'h-8 w-8 flex items-center justify-center rounded-md outline-none transition-all duration-200 active:scale-95',
                'text-lg text-white/60',
              ]"
              title="创建"
              aria-label="创建"
            >
              <div class="i-ph:plus-bold h-5 w-5" />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuPortal>
            <DropdownMenuContent
              side="top"
              align="start"
              :side-offset="8"
              :class="[
                'z-50 min-w-[220px] rounded-xl border border-neutral-200/60 bg-neutral-50/90 p-1',
                'shadow-lg backdrop-blur-md dark:border-neutral-800/30 dark:bg-neutral-900/80',
                'flex flex-col gap-1',
              ]"
            >
              <DropdownMenuItem
                class="w-full flex cursor-pointer items-center gap-2 rounded-lg px-3 py-2 text-xs outline-none transition-colors hover:bg-primary-100/60 dark:hover:bg-primary-900/40"
                @select="openWorkbench('laser')"
              >
                <div class="i-ph:cardholder-bold h-4 w-4 text-primary-600 dark:text-primary-300" />
                <span>激光切割卡片</span>
                <small class="text-neutral-400">对话引导 · 作品正面 · SVG 切割</small>
              </DropdownMenuItem>
              <DropdownMenuItem
                class="w-full flex cursor-pointer items-center gap-2 rounded-lg px-3 py-2 text-xs outline-none transition-colors hover:bg-primary-100/60 dark:hover:bg-primary-900/40"
                @select="openWorkbench('print')"
              >
                <div class="i-ph:robot-bold h-4 w-4 text-primary-600 dark:text-primary-300" />
                <span>3D 打印作品</span>
                <small class="text-neutral-400">对话引导 · 预览 · 3D 打印</small>
              </DropdownMenuItem>
              <DropdownMenuItem
                class="w-full flex cursor-pointer items-center gap-2 rounded-lg px-3 py-2 text-xs outline-none transition-colors hover:bg-primary-100/60 dark:hover:bg-primary-900/40"
                @select="openPresetYXZ3D"
              >
                <div class="i-ph:hammer-bold h-4 w-4 text-primary-600 dark:text-primary-300" />
                <span>创作工作室</span>
                <small class="text-neutral-400">2D 批注编辑 · 产出 3D</small>
              </DropdownMenuItem>
              <DropdownMenuItem
                class="w-full flex cursor-pointer items-center gap-2 rounded-lg px-3 py-2 text-xs outline-none transition-colors hover:bg-primary-100/60 dark:hover:bg-primary-900/40"
                @select="cameraModalOpen = true"
              >
                <div class="i-ph:camera-bold h-4 w-4 text-primary-600 dark:text-primary-300" />
                <span>拍照创作</span>
                <small class="text-neutral-400">摄像头拍摄 · AI 识图 · 引导创作</small>
              </DropdownMenuItem>
              <DropdownMenuItem
                class="w-full flex cursor-pointer items-center gap-2 rounded-lg px-3 py-2 text-xs outline-none transition-colors hover:bg-primary-100/60 dark:hover:bg-primary-900/40"
                @select="openImagePicker"
              >
                <div class="i-ph:image-square-bold h-4 w-4 text-primary-600 dark:text-primary-300" />
                <span>上传图片</span>
                <small class="text-neutral-400">选一张图 · AI 识图 · 照着做预览</small>
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenuPortal>
        </DropdownMenuRoot>

        <DropdownMenuRoot>
          <DropdownMenuTrigger as-child>
            <button
              :class="[
                'h-8 w-8 flex items-center justify-center rounded-md outline-none transition-all duration-200 active:scale-95',
                'text-lg text-white/60',
              ]"
              :title="t('stage.send-mode.title')"
            >
              <div class="i-solar:keyboard-bold-duotone h-5 w-5" />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuPortal>
            <DropdownMenuContent
              side="top"
              align="start"
              :side-offset="8"
              :class="[
                'z-50 min-w-[180px] rounded-xl border border-neutral-200/60 bg-neutral-50/90 p-1',
                'shadow-lg backdrop-blur-md dark:border-neutral-800/30 dark:bg-neutral-900/80',
                'flex flex-col gap-1',
              ]"
            >
              <DropdownMenuItem
                v-for="mode in SEND_MODES"
                :key="mode"
                :class="[
                  'w-full flex cursor-pointer items-center rounded-lg px-3 py-2 text-xs outline-none transition-colors',
                  'hover:bg-primary-100/60 dark:hover:bg-primary-900/40',
                  sendMode === mode ? 'bg-primary-100/60 text-primary-600 font-medium dark:bg-primary-900/40 dark:text-primary-300' : 'text-neutral-600 dark:text-neutral-300',
                ]"
                @select="sendMode = mode"
              >
                <div class="mr-2 h-4 w-4 flex items-center justify-center">
                  <div v-if="sendMode === mode" class="i-ph:check-bold h-4 w-4" />
                </div>
                <span>{{ sendModeLabels[mode] }}</span>
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenuPortal>
        </DropdownMenuRoot>

        <!-- Voice input: one click to record, one click to send it off -->
        <button
          :class="[
            'h-8 w-8 flex items-center justify-center rounded-md outline-none',
            'transition-all duration-200 active:scale-95',
            isVoiceRecording ? 'text-rose-400' : 'text-white/75',
          ]"
          :title="isVoiceRecording ? `正在录音 ${voiceElapsed.toFixed(0)} 秒，点击结束` : '语音输入'"
          :aria-label="isVoiceRecording ? '结束录音' : '开始录音'"
          :disabled="voiceState === 'transcribing'"
          @click="void toggleVoiceRecording()"
        >
          <span
            v-if="isVoiceRecording"
            class="relative grid h-5 w-5 place-items-center"
          >
            <span
              class="absolute inset-0 rounded-full bg-rose-500/25"
              :style="{ transform: `scale(${1 + voiceLevel * 0.6})`, opacity: String(0.35 + voiceLevel * 0.5) }"
            />
            <span class="h-2.5 w-2.5 rounded-[3px] bg-rose-500" />
          </span>
          <div v-else-if="voiceState === 'transcribing'" class="i-solar:loading-animation-linear h-5 w-5" />
          <div v-else class="i-ph:microphone h-5 w-5" />
        </button>

        <!-- Microphone picker -->
        <PopoverRoot v-model:open="hearingPopoverOpen">
          <PopoverTrigger as-child>
            <button
              :class="[
                'h-8 w-8 flex items-center justify-center rounded-md outline-none',
                'transition-all duration-200 active:scale-95',
              ]"
              text="lg neutral-500 dark:neutral-400"
              title="选择麦克风"
              aria-label="选择麦克风"
            >
              <div class="i-ph:sliders-horizontal h-5 w-5" />
            </button>
          </PopoverTrigger>
          <PopoverContent
            side="top"
            :side-offset="8"
            :class="[
              'w-72 max-w-[18rem] rounded-xl border border-neutral-200/60 bg-neutral-50/90 p-4',
              'shadow-lg backdrop-blur-md dark:border-neutral-800/30 dark:bg-neutral-900/80',
              'flex flex-col gap-3',
            ]"
          >
            <FieldCombobox
              v-model="selectedAudioInput"
              label="Input device"
              description="Select the microphone you want to use."
              :options="audioInputs.map(device => ({ label: device.label || 'Unknown Device', value: device.deviceId }))"
              layout="vertical"
              placeholder="Select microphone"
            />
            <p class="text-xs text-white/60">
              语音识别在本机完成，无需联网，也不会消耗任何额度。
            </p>
          </PopoverContent>
        </PopoverRoot>
      </div>
    </div>

    <YXZCreationWorkbench
      v-if="!workspaceStore.v2Active"
      v-model:open="workbenchOpen"
      :mode="workbenchMode"
      @status="handleWorkbenchStatus"
    />

  </div>
  <Teleport to="body">
    <!-- Camera capture modal: shoot a photo, then let the agent guide the creation -->
    <div
      v-if="cameraModalOpen"
      class="fixed inset-0 z-[60] flex items-center justify-center bg-black/60 p-4 backdrop-blur-sm"
      @click.self="cameraModalOpen = false"
    >
      <div class="max-h-[90vh] max-w-2xl w-full overflow-y-auto rounded-2xl bg-white p-5 shadow-2xl dark:bg-neutral-900">
        <div class="mb-4 flex items-center justify-between">
          <h3 class="text-sm text-neutral-800 font-medium dark:text-neutral-100">
            拍照创作
          </h3>
          <button
            type="button"
            class="rounded-md px-2 py-1 text-xs text-neutral-400 transition hover:bg-neutral-100 dark:hover:bg-neutral-800"
            @click="cameraModalOpen = false"
          >
            关闭
          </button>
        </div>
        <CameraCapture
          @confirm="handleCameraImage"
          @cancel="cameraModalOpen = false"
          @pick="cameraModalOpen = false; openImagePicker()"
        />
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
/*
 * 小窗口（笔记本半屏、演示用的 720×440 那种）里，输入区固定 100px + 60px 内边距
 * 会把发送按钮顶到窗口外面，快捷提问也白占两行。这里按高度收一收。
 */
@media (max-height: 620px) {
  .yxz-quickstart {
    display: none;
  }

  :deep(textarea) {
    min-height: 48px !important;
    padding-bottom: 32px !important;
  }
}
</style>
<style scoped src="./student-composer.css"></style>
