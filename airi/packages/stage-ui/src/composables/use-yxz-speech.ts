import type { SpeechProviderWithExtraOptions } from '@xsai-ext/providers/utils'
import type { UnElevenLabsOptions } from 'unspeech'

import type { ChatAssistantMessage, ChatHistoryItem } from '../types/chat'

import { errorMessageFrom } from '@moeru/std'
import { generateSpeech } from '@xsai/generate-speech'
import { storeToRefs } from 'pinia'
import { onBeforeUnmount, ref, watch } from 'vue'

import { useChatSessionStore } from '../stores/chat/session-store'
import { useSpeechStore } from '../stores/modules/speech'
import { useProvidersStore } from '../stores/providers'

/**
 * 让对话「说话」，在标签页布局里。
 *
 * 原来的语音合成链跑在 `Stage.vue` 里 —— 而标签页布局没有 Stage（右侧全给了
 * 预览），所以回复只有字没有声。这里用同一个 provider 目录把文字合成音频，
 * 再用 Web Audio 播出来，不依赖舞台组件。
 *
 * 三个容易踩的坑（都踩过）：
 * 1. 免费 Edge 通道的 baseUrl 在打包版里是空串（同源），直接 new URL 会抛错；
 * 2. 组件一重建就会 abort 掉进行中的合成，听感就是「完全没声音」——
 *    所以这个 composable 必须挂在**稳定**的壳上，不要挂在会重建的会话窗里；
 * 3. 消息数组连续变化会连着触发多次合成，得去抖 + 同文本去重。
 */

const MARKDOWN_NOISE_RE = /[*_`#>~]|\[(.*?)\]\(.*?\)/g
const MAX_CHARS = 240
const DEBOUNCE_MS = 250

/** Text a person would want read out loud, with markdown noise stripped. */
export function speakableText(raw: string): string {
  const cleaned = raw
    .replace(/```[\s\S]*?```/g, '')
    .replace(MARKDOWN_NOISE_RE, '$1')
    .replace(/\s+/g, ' ')
    .trim()
  return cleaned.length > MAX_CHARS ? cleaned.slice(0, MAX_CHARS) : cleaned
}

/** Only Chinese/Latin sentences are worth synthesising; emoji and code are not. */
export function hasSpeakableContent(text: string): boolean {
  return /[\u4E00-\u9FFF0-9A-Za-z]/.test(text)
}

type SpeechLogEntry = { at: number, event: string, detail?: string }

/**
 * 现场排查用：把语音链的每一步记在 `window.__yxzSpeechLog` 里。
 * 打包版没有 devtools 时，这就是唯一能看出「卡在哪一步」的东西。
 */
function logSpeech(event: string, detail?: string) {
  try {
    const scope = globalThis as unknown as { __yxzSpeechLog?: SpeechLogEntry[] }
    scope.__yxzSpeechLog ??= []
    scope.__yxzSpeechLog.push({ at: Date.now(), event, detail })
    if (scope.__yxzSpeechLog.length > 60)
      scope.__yxzSpeechLog.splice(0, scope.__yxzSpeechLog.length - 60)
  }
  catch {}
}

export function useYXZSpeechPlayback(options: { enabled?: () => boolean } = {}) {
  const providersStore = useProvidersStore()
  const speechStore = useSpeechStore()
  const { messages } = storeToRefs(useChatSessionStore())

  const speaking = ref(false)
  let audioContext: AudioContext | undefined
  let currentSource: AudioBufferSourceNode | undefined
  let abort: AbortController | undefined
  let utterance: SpeechSynthesisUtterance | undefined
  let lastSpoken = ''
  let debounceTimer: ReturnType<typeof setTimeout> | undefined

  function ensureContext(): AudioContext | undefined {
    if (typeof window === 'undefined' || typeof AudioContext === 'undefined')
      return undefined
    if (!audioContext) {
      audioContext = new AudioContext()
      logSpeech('context-created', audioContext.state)
    }
    if (audioContext.state === 'suspended') {
      audioContext.resume().then(
        () => logSpeech('context-resumed', audioContext?.state),
        (error: unknown) => logSpeech('context-resume-failed', errorMessageFrom(error)),
      )
    }
    return audioContext
  }

  function stop() {
    if (debounceTimer) {
      clearTimeout(debounceTimer)
      debounceTimer = undefined
    }
    if (utterance) {
      utterance = undefined
      window.speechSynthesis.cancel()
    }
    abort?.abort()
    abort = undefined
    try {
      currentSource?.stop()
      currentSource?.disconnect()
    }
    catch {}
    currentSource = undefined
    speaking.value = false
  }

  async function synthesise(text: string, signal: AbortSignal): Promise<AudioBuffer | null> {
    const candidates = speechStore.resolveSpeechChain()
    logSpeech('chain', candidates.map(item => item.providerId).join(','))
    for (const candidate of candidates) {
      if (signal.aborted) {
        logSpeech('aborted-before-candidate', candidate.providerId)
        return null
      }
      try {
        const provider = await providersStore.getProviderInstance(candidate.providerId) as SpeechProviderWithExtraOptions<string, UnElevenLabsOptions>
        if (!provider)
          continue

        const config = providersStore.getProviderConfig(candidate.providerId)
        const voices = speechStore.getVoicesForProvider(candidate.providerId)
        const voiceId = candidate.voice || voices[0]?.id || String(config?.voice ?? '') || 'zh-CN-XiaoxiaoNeural'
        const model = candidate.model || String(config?.model ?? '') || 'edge-tts'

        logSpeech('request', `${candidate.providerId}/${model}/${voiceId}`)
        const audio = await generateSpeech({
          ...provider.speech(model, config),
          input: text,
          voice: voiceId,
          abortSignal: signal,
        })
        logSpeech('response', `${audio ? audio.byteLength : 0}B`)
        if (!audio || audio.byteLength === 0)
          continue

        const context = ensureContext()
        if (!context)
          return null
        const buffer = await context.decodeAudioData(audio.slice(0))
        logSpeech('decoded', `${buffer.duration.toFixed(2)}s`)
        return buffer
      }
      catch (error) {
        // 一个候选失败就换下一个：这正是「没声音」最常见的成因
        // （没配 key、网络断了、音色 id 不认）。
        logSpeech('candidate-failed', `${candidate.providerId}: ${errorMessageFrom(error)}`)
        console.warn('[yxz-speech] candidate failed', candidate.providerId, errorMessageFrom(error))
      }
    }
    return null
  }

  // Use only installed Mandarin voices. Never send a failed request to an
  // additional cloud speech provider through the browser's default voice.
  function localVoice() {
    if (typeof window === 'undefined' || !window.speechSynthesis)
      return
    return window.speechSynthesis.getVoices().find(v =>
      v.localService && /^zh[-_](?:CN|Hans)/i.test(v.lang))
  }

  function speakLocally(text: string) {
    const voice = localVoice()
    if (!voice)
      return
    const line = new SpeechSynthesisUtterance(text)
    line.voice = voice
    line.lang = voice.lang
    line.onstart = () => {
      if (line === utterance) {
        lastSpoken = text
        logSpeech('local-start')
      }
    }
    line.onend = line.onerror = () => {
      if (line === utterance) {
        utterance = undefined
        speaking.value = false
        logSpeech('local-end')
      }
    }
    utterance = line
    try {
      window.speechSynthesis.speak(line)
    }
    catch {
      utterance = undefined
    }
  }

  async function speak(text: string) {
    const clean = speakableText(text)
    if (!clean || !hasSpeakableContent(clean)) {
      logSpeech('skip-empty')
      return
    }
    if (clean === lastSpoken) {
      logSpeech('skip-repeat')
      return
    }
    if (options.enabled && !options.enabled())
      return

    stop()
    const request = new AbortController()
    abort = request
    speaking.value = true
    logSpeech('speak', clean.slice(0, 24))
    try {
      const signal = localVoice() && typeof AbortSignal.any === 'function'
        ? AbortSignal.any([request.signal, AbortSignal.timeout(8000)])
        : request.signal
      const buffer = await synthesise(clean, signal)
      if (request.signal.aborted)
        return
      if (!buffer || signal.aborted) {
        speakLocally(clean)
        return
      }
      const context = ensureContext()
      if (!context)
        return
      lastSpoken = clean
      const source = context.createBufferSource()
      source.buffer = buffer
      source.connect(context.destination)
      currentSource = source
      source.onended = () => {
        if (currentSource === source) {
          currentSource = undefined
          speaking.value = false
        }
      }
      source.start()
      logSpeech('play-start', `${buffer.duration.toFixed(2)}s`)
    }
    catch (error) {
      logSpeech('play-failed', errorMessageFrom(error))
      console.warn('[yxz-speech] playback failed', errorMessageFrom(error))
    }
    finally {
      if (!currentSource && !utterance && request === abort)
        speaking.value = false
    }
  }

  /** 去抖：消息连续变化（流式结束、追加）时只合成最后一条。 */
  function scheduleSpeak(text: string) {
    if (debounceTimer)
      clearTimeout(debounceTimer)
    debounceTimer = setTimeout(() => {
      debounceTimer = undefined
      void speak(text)
    }, DEBOUNCE_MS)
  }

  watch(messages, (list) => {
    const items = list as ChatHistoryItem[]
    for (let index = items.length - 1; index >= 0; index--) {
      const item = items[index]
      if (item.role === 'user')
        return
      if (item.role === 'assistant') {
        // A changing progress card is already visible next to the model.
        // Speaking every elapsed-time tick cuts off the actual reply.
        if ((item as ChatAssistantMessage).yxzCreation)
          return
        const content = (item as ChatAssistantMessage).content
        scheduleSpeak(typeof content === 'string' ? content : '')
        return
      }
    }
  })

  onBeforeUnmount(() => {
    if (debounceTimer)
      clearTimeout(debounceTimer)
    logSpeech('unmount')
    stop()
  })

  return { speaking, speak, stop }
}
