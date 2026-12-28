<script setup lang="ts">
import { ToasterRoot } from '@proj-airi/stage-ui/components'
import { applyProviderSeedFromFile } from '@proj-airi/stage-ui/composables/use-provider-seed'
import { ensureYXZProactiveIntro } from '@proj-airi/stage-ui/composables/use-yxz-proactive-intro'
import { syncChatRuntimeFromBackend } from '@proj-airi/stage-ui/composables/use-yxz-provider-bridge'
import { useSharedAnalyticsStore } from '@proj-airi/stage-ui/stores/analytics'
import { useCharacterOrchestratorStore } from '@proj-airi/stage-ui/stores/character'
import { useChatSessionStore } from '@proj-airi/stage-ui/stores/chat/session-store'
import { useDisplayModelsStore } from '@proj-airi/stage-ui/stores/display-models'
import { useModsServerChannelStore } from '@proj-airi/stage-ui/stores/mods/api/channel-server'
import { useContextBridgeStore } from '@proj-airi/stage-ui/stores/mods/api/context-bridge'
import { useAiriCardStore } from '@proj-airi/stage-ui/stores/modules/airi-card'
import { useConsciousnessStore } from '@proj-airi/stage-ui/stores/modules/consciousness'
import { useProvidersStore } from '@proj-airi/stage-ui/stores/providers'
import { useSettings, useSettingsAudioDevice } from '@proj-airi/stage-ui/stores/settings'
import { useTheme } from '@proj-airi/ui'
import { StageTransitionGroup } from '@proj-airi/ui-transitions'
import { storeToRefs } from 'pinia'
import { computed, onMounted, onUnmounted, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { RouterView } from 'vue-router'
import { toast, Toaster } from 'vue-sonner'

import PerformanceOverlay from './components/Devtools/PerformanceOverlay.vue'

import { usePWAStore } from './stores/pwa'

usePWAStore()

const contextBridgeStore = useContextBridgeStore()
const i18n = useI18n()
const displayModelsStore = useDisplayModelsStore()
const settingsStore = useSettings()
const settings = storeToRefs(settingsStore)
const chatSessionStore = useChatSessionStore()
const serverChannelStore = useModsServerChannelStore()
const characterOrchestratorStore = useCharacterOrchestratorStore()
const settingsAudioDeviceStore = useSettingsAudioDevice()
const { isDark } = useTheme()
const cardStore = useAiriCardStore()
const analyticsStore = useSharedAnalyticsStore()
const providersStore = useProvidersStore()
const consciousnessStore = useConsciousnessStore()

const primaryColor = computed(() => {
  return isDark.value
    ? `color-mix(in srgb, oklch(95% var(--chromatic-chroma-900) calc(var(--chromatic-hue) + ${0})) 70%, oklch(50% 0 360))`
    : `color-mix(in srgb, oklch(95% var(--chromatic-chroma-900) calc(var(--chromatic-hue) + ${0})) 90%, oklch(90% 0 360))`
})

const secondaryColor = computed(() => {
  return isDark.value
    ? `color-mix(in srgb, oklch(95% var(--chromatic-chroma-900) calc(var(--chromatic-hue) + ${180})) 70%, oklch(50% 0 360))`
    : `color-mix(in srgb, oklch(95% var(--chromatic-chroma-900) calc(var(--chromatic-hue) + ${180})) 90%, oklch(90% 0 360))`
})

const tertiaryColor = computed(() => {
  return isDark.value
    ? `color-mix(in srgb, oklch(95% var(--chromatic-chroma-900) calc(var(--chromatic-hue) + ${60})) 70%, oklch(50% 0 360))`
    : `color-mix(in srgb, oklch(95% var(--chromatic-chroma-900) calc(var(--chromatic-hue) + ${60})) 90%, oklch(90% 0 360))`
})

const colors = computed(() => {
  return [primaryColor.value, secondaryColor.value, tertiaryColor.value, isDark.value ? '#121212' : '#FFFFFF']
})

// NOTICE: AIRI 鑷甫鐨勯鍚悜瀵硷紙OnboardingDialog锛氬垎鏋愬０鏄庛€丱Auth 鐧诲綍銆乸rovider
// 閰嶇疆姝ラ锛夊湪鏈骇鍝侀噷宸茬Щ闄?鈥斺€?鐢ㄦ埛鐪嬪埌鐨勬槸銆屽疁灏忔櫤宸ヤ綔鍙般€嶈嚜宸辩殑
// 銆屾ā鍨嬩笌瀵嗛挜銆嶉潰鏉裤€傜暀鐫€瀹冧細鍑虹幇涓ゅ閰嶇疆鍏ュ彛锛屽苟涓斿啓鐫€ AIRI 鐨勫悕瀛楀拰鐧诲綍鎸夐挳銆?

watch(settings.language, () => {
  i18n.locale.value = settings.language.value
})

watch(settings.themeColorsHue, () => {
  document.documentElement.style.setProperty('--chromatic-hue', settings.themeColorsHue.value.toString())
}, { immediate: true })

watch(settings.themeColorsHueDynamic, () => {
  document.documentElement.classList.toggle('dynamic-hue', settings.themeColorsHueDynamic.value)
}, { immediate: true })

// Initialize first-time setup check when app mounts
onMounted(async () => {
  analyticsStore.initialize()
  await displayModelsStore.initialize()
  cardStore.initialize()

  // Optional local provider seed (public/provider-seed.json, git-ignored).
  // Lets the app talk to the LLM out of the box without the setup dialog.
  await applyProviderSeedFromFile()
  // 后端每次启动换随机端口 → localStorage 按 origin 分桶 → 浏览器侧 provider store 是空的。
  // 用后端已保存的对话配置补齐，否则配置页显示「使用中」而对话仍提示去配置。
  await syncChatRuntimeFromBackend({ providers: providersStore, consciousness: consciousnessStore })

  await chatSessionStore.initialize()
  await serverChannelStore.initialize({ possibleEvents: ['ui:configure'] }).catch(err => console.error('Failed to initialize Mods Server Channel in App.vue:', err))
  contextBridgeStore.initialize()
  characterOrchestratorStore.initialize()

  await displayModelsStore.loadDisplayModelsFromIndexedDB()
  await settingsStore.initializeStageModel()
  await settingsAudioDeviceStore.initialize()

  if (settingsStore.stageModelSelected === 'preset-yxz') {
    const sessionId = chatSessionStore.activeSessionId
    const currentMessages = chatSessionStore.getSessionMessages(sessionId)
    const result = ensureYXZProactiveIntro(currentMessages)
    if (result.added || result.messages !== currentMessages)
      chatSessionStore.setSessionMessages(sessionId, result.messages)
  }
})

onUnmounted(() => {
  contextBridgeStore.dispose()
})
</script>

<template>
  <StageTransitionGroup
    :primary-color="primaryColor"
    :secondary-color="secondaryColor"
    :tertiary-color="tertiaryColor"
    :colors="colors"
    :z-index="100"
    :disable-transitions="settings.disableTransitions.value"
    :use-page-specific-transitions="settings.usePageSpecificTransitions.value"
  >
    <RouterView v-slot="{ Component }">
      <component :is="Component" />
    </RouterView>
  </StageTransitionGroup>

  <ToasterRoot @close="id => toast.dismiss(id)">
    <Toaster />
  </ToasterRoot>

  <!-- NOTICE: AIRI 鐨?OnboardingDialog 宸茬Щ闄わ紝棣栧惎閰嶇疆鐢便€屾ā鍨嬩笌瀵嗛挜銆嶉潰鏉胯礋璐ｃ€? -->

  <PerformanceOverlay />
</template>

<style>
/* We need this to properly animate the CSS variable */
@property --chromatic-hue {
  syntax: '<number>';
  initial-value: 0;
  inherits: true;
}

@keyframes hue-anim {
  from {
    --chromatic-hue: 0;
  }
  to {
    --chromatic-hue: 360;
  }
}

.dynamic-hue {
  animation: hue-anim 10s linear infinite;
}
</style>
