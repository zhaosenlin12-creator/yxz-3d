<script setup lang="ts">
import { absoluteApiUrl } from '@proj-airi/stage-ui/composables/use-yxz-preview-tabs'
import { useYXZWorkspaceStore } from '@proj-airi/stage-ui/stores/workspace'
import { storeToRefs } from 'pinia'
import { onBeforeUnmount, ref, watch } from 'vue'

import CardPanel from './CardPanel.vue'
import ImagePanel from './ImagePanel.vue'
import ModelPanel from './ModelPanel.vue'
import ModelViewer from './ModelViewer.vue'
import TabStrip from './TabStrip.vue'

const store = useYXZWorkspaceStore()
const { activeTab } = storeToRefs(store)
const poses = [
  { id: 'wave', label: '招招手' },
  { id: 'salute', label: '敬个礼' },
  { id: 'hip', label: '叉叉腰' },
]
const pose = ref('wave')
const failed = ref(false)
const large = ref(false)
function escape(event: KeyboardEvent) {
  if (event.key === 'Escape')
    large.value = false
}
watch(large, (value) => {
  if (value)
    window.addEventListener('keydown', escape)
  else
    window.removeEventListener('keydown', escape)
})
onBeforeUnmount(() => window.removeEventListener('keydown', escape))
</script>

<template>
  <section class="studio" :class="{ large }" aria-label="预览工作区">
    <header>
      <h2 v-if="!activeTab"><i class="i-ph:cube-duotone" />3D 展台<span>示例作品</span></h2>
      <TabStrip v-else />
      <button class="expand" :title="large ? '退出大图' : '放大展台'" @click="large = !large">
        <i :class="large ? 'i-ph:arrows-in-bold' : 'i-ph:arrows-out-bold'" />
      </button>
    </header>
    <div v-if="!activeTab" class="demo">
      <div class="sky" aria-hidden="true">
        <i class="i-ph:star-fill" /><i class="i-ph:sparkle-fill" /><i class="i-ph:planet-duotone" /><i class="i-ph:sparkle-fill" />
      </div>
      <ModelViewer v-if="!failed" demo :model-url="absoluteApiUrl('/api/presets/pose_' + pose + '/model.glb')" up-axis="z" @failed="failed = true" />
      <div v-else class="fallback">
        <img :src="absoluteApiUrl('/api/presets/pose_' + pose + '/thumb.png')" alt="宜小智">
        <button @click="failed = false">重新打开 3D 展台</button>
      </div>
    </div>
    <footer v-if="!activeTab">
      <p v-if="!failed"><i class="i-ph:hand-grabbing-duotone" />拖动转一转 · 滚轮或双指缩放</p>
      <div class="poses">
        <button v-for="p in poses" :key="p.id" :aria-pressed="pose === p.id" @click="pose = p.id">
          <img :src="absoluteApiUrl('/api/presets/pose_' + p.id + '/thumb.png')" alt="">{{ p.label }}
        </button>
      </div>
    </footer>
    <div v-else class="content">
      <ImagePanel v-if="activeTab.kind === 'image' || activeTab.kind === 'canvas'" :key="activeTab.id" :tab="activeTab" />
      <CardPanel v-else-if="activeTab.kind === 'card'" :key="activeTab.id" :tab="activeTab" />
      <ModelPanel v-else-if="activeTab.kind === 'model'" :key="activeTab.id" :tab="activeTab" />
      <a v-else-if="activeTab.kind === 'scene'" href="/yxz-scene">打开场景工具</a>
      <a v-else-if="activeTab.source" :href="absoluteApiUrl(activeTab.source)" download>下载作品</a>
    </div>
  </section>
</template>

<style scoped>
.studio{display:flex;flex-direction:column;background:radial-gradient(ellipse at 50% 46%,#fff 0%,#f3f9ff80 58%,#e3eeff 100%),radial-gradient(#c3d7f3 1.1px,transparent 1.2px) 0 0/23px 23px,#eaf4ff;position:relative;isolation:isolate}
.studio.large{position:fixed;inset:8px;z-index:20;box-shadow:0 0 0 15px #21365855}
header,h2,footer,.poses,.poses button,footer p{display:flex;align-items:center}
header{padding:15px 20px 0;gap:10px;flex:none}
h2{gap:9px;font-size:19px;font-weight:750}
h2 i{color:var(--blue);font-size:25px}
h2 span{color:#506c9f;background:#dfeaff;border-radius:10px;font-size:12px;padding:4px 10px;font-weight:550}
.expand{margin-left:auto;flex:none;display:grid;place-items:center;background:white;border-radius:14px;width:40px;height:40px;font-size:20px;color:#476488;box-shadow:0 3px 9px #4975af12}
.demo,.content{position:relative;min-height:0;flex:1}
.content{padding:10px 18px 16px;overflow:auto}
.fallback{height:100%;display:flex;flex-direction:column;align-items:center;justify-content:center}
.fallback img{height:75%;object-fit:contain}
.sky{position:absolute;inset:0;pointer-events:none}
.sky i{position:absolute;opacity:.8}
.sky i:nth-child(1){top:24%;left:21%;font-size:clamp(30px,3.8vw,64px);color:#ffd055;transform:rotate(-16deg);filter:drop-shadow(0 4px 0 #ffa42c)}
.sky i:nth-child(2){top:59%;left:26%;font-size:28px;color:#91adff}
.sky i:nth-child(3){right:19%;top:19%;font-size:clamp(42px,5.2vw,86px);color:#91a5fa;transform:rotate(-12deg)}
.sky i:nth-child(4){right:23%;top:63%;font-size:36px;color:#ffbe3d}
footer{flex-direction:column;gap:15px;padding-bottom:26px}
footer p{font-size:14px;color:#587298;gap:6px}
footer p i{font-size:20px}
.poses{gap:9px;padding:7px;border-radius:23px;background:#ffffffdc;box-shadow:0 5px 20px #46649c12;border:1px solid white}
.poses button{padding:3px 16px 3px 7px;gap:6px;border:2px solid transparent;border-radius:17px;font-weight:600;color:var(--sub)}
.poses button:hover{background:#f4f8ff}
.poses button[aria-pressed=true]{border-color:#6685ff;background:#e9f0ff;color:#315adf}
.poses img{width:44px;height:44px;object-fit:contain}
header :deep([role=tablist]){min-width:0;border:none;padding:2px}
header :deep([role=tablist] button){color:var(--sub);font-size:14px}
header :deep([role=tab][aria-selected=true]){background:white;color:var(--blue);font-weight:650}
@media(max-width:899px),(max-height:650px){
  header{padding:6px 10px 0}h2{font-size:16px}.expand{height:32px;width:32px}
  footer{gap:4px;padding-bottom:9px}footer p{font-size:12px}.poses{gap:2px;padding:3px}.poses button{font-size:13px;padding:1px 7px;gap:1px;border-radius:13px}.poses img{width:27px;height:27px}.content{padding:5px 9px 7px}
}
@media(max-width:500px){.sky i:nth-child(3){right:12%}.sky i:nth-child(1){left:13%}}
</style>
