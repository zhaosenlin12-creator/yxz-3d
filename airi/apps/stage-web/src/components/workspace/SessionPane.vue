<script setup lang="ts">
import type { ChatHistoryItem } from '@proj-airi/stage-ui/types/chat'

import { ChatHistory } from '@proj-airi/stage-ui/components'
import { YXZPetScene } from '@proj-airi/stage-ui/components/scenes'
import { useChatOrchestratorStore } from '@proj-airi/stage-ui/stores/chat'
import { useChatSessionStore } from '@proj-airi/stage-ui/stores/chat/session-store'
import { useChatStreamStore } from '@proj-airi/stage-ui/stores/chat/stream-store'
import { useSettings } from '@proj-airi/stage-ui/stores/settings'
import { useYXZWorkspaceStore } from '@proj-airi/stage-ui/stores/workspace'
import { storeToRefs } from 'pinia'
import { computed, ref } from 'vue'

import ChatArea from '@proj-airi/stage-layouts/components/Widgets/ChatArea.vue'

const { sending } = storeToRefs(useChatOrchestratorStore())
const { messages } = storeToRefs(useChatSessionStore())
const { streamingMessage } = storeToRefs(useChatStreamStore())
const { stageModelSelected } = storeToRefs(useSettings())

const historyMessages = computed(() => messages.value as unknown as ChatHistoryItem[])
const assistantLabel = computed(() => stageModelSelected.value === 'preset-yxz' ? '宜小智' : undefined)

// 播放器挂在 WorkspaceShell 上（这里会重建，挂在会重建的组件里会把进行中的合成
// abort 掉）。这里只读状态用于显示「正在说话…」。
const store = useYXZWorkspaceStore()
const { speaking } = storeToRefs(store)
const welcome = computed(() => !historyMessages.value.some(m => m.role === 'user' || (m.role === 'assistant' && m.id !== 'yxz-proactive-intro')) && !sending.value)
const composer = ref<InstanceType<typeof ChatArea>>()
const ideas = [
  { art: 'kitten', title: '太空小猫', text: '帮我设计一只穿宇航服的可爱小猫摆件，圆圆的头盔，蓝白配色。' },
  { art: 'rocket', title: '火箭笔筒', text: '做一个红色小火箭笔筒，带三片尾翼，能放铅笔。' },
  { art: 'whale', title: '星星鲸鱼', text: '做一个圆润的小鲸鱼桌面摆件，蓝色身体，配一颗黄色小星星。' },
]

function handleDeleteMessage(index: number) {
  messages.value = messages.value.filter((_, messageIndex) => messageIndex !== index)
}
</script>

<template>
  <section class="talk" aria-label="对话">
    <header>
      <div class="pet">
        <YXZPetScene :paused="false" :status="store.listening ? 'listening' : speaking ? 'speaking' : sending ? 'thinking' : 'idle'" />
      </div>
      <div><strong>宜小智</strong><p>{{ store.listening ? '我在听' : speaking ? '正在朗读' : sending ? '正在想办法…' : '你的 AI 创作伙伴' }}</p></div>
      <button class="speak" :title="store.readAloud ? '关闭朗读' : '开启朗读'" :aria-pressed="store.readAloud" @click="store.readAloud = !store.readAloud">
        <i :class="store.readAloud ? 'i-ph:speaker-high-duotone' : 'i-ph:speaker-slash-bold'" />
      </button>
    </header>
    <div v-if="welcome" class="welcome">
      <div v-if="!store.activeTab" class="bubble">
        <h2>今天想做点什么？<i class="i-ph:sparkle-fill" /></h2>
        <p>告诉我你的想法，或者发一张画。<br>我们一起把它变成 3D 作品！</p>
      </div>
      <div v-else class="bubble" aria-live="polite">
        <template v-if="store.activeTab.kind === 'model'">
          <h2>{{ store.activeTab.status === 'loading' ? '作品正在成形' : store.activeTab.status === 'failed' ? '再试一次吧' : '看看你的作品！' }}</h2>
          <p>{{ store.activeTab.status === 'loading' ? '先转一转草模，看看轮廓。做好后，这里会自动换成你的作品。' : store.activeTab.status === 'failed' ? '回到原图可以重新制作。' : '试试转动模型、切换白模。准备打印时，先和老师一起做打印检查。' }}</p>
        </template>
        <template v-else-if="store.activeTab.kind === 'canvas'"><h2>在图上画一画</h2><p>画好后，点「保存设计」就能继续制作模型。</p></template>
        <template v-else><h2>下一步，变成立体作品</h2><p>想做一幅有厚度的画，选「本地浮雕」。想做能看背面的摆件，选「生成 3D」。</p></template>
      </div>
      <p v-if="!store.activeTab" class="inspire">试试这些灵感</p>
      <div v-if="!store.activeTab" class="ideas">
        <button v-for="item in ideas" :key="item.title" @click="composer?.fillIdea(item.text)">
          <img :src="`/examples/${item.art}.png`" alt="">{{ item.title }}
        </button>
      </div>
    </div>
    <div v-else class="history">
      <ChatHistory :messages="historyMessages" :sending="sending" :streaming-message="streamingMessage" :assistant-label="assistantLabel" h-full variant="desktop" @delete-message="handleDeleteMessage($event.index)" />
    </div>
    <ChatArea ref="composer" student />
  </section>
</template>

<style scoped src="./session.css"></style>
