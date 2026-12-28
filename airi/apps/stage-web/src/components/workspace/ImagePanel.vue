<script setup lang="ts">
import type { YXZPreviewTab } from '@proj-airi/stage-ui/stores/workspace'

import YXZPreviewCanvasEditor from '@proj-airi/stage-ui/components/scenes/YXZPreviewCanvasEditor.vue'
import { buildInWorkspace } from '@proj-airi/stage-ui/composables/use-yxz-build-tab'
import { absoluteApiUrl, openCanvasTab } from '@proj-airi/stage-ui/composables/use-yxz-preview-tabs'
import { useYXZRequirementMemory } from '@proj-airi/stage-ui/composables/use-yxz-requirement-memory'
import { useChatSessionStore } from '@proj-airi/stage-ui/stores/chat/session-store'
import { useYXZWorkspaceStore } from '@proj-airi/stage-ui/stores/workspace'
import { computed, ref } from 'vue'

const props = defineProps<{ tab: YXZPreviewTab }>()
const store = useYXZWorkspaceStore()
const memory = useYXZRequirementMemory()
const session = useChatSessionStore()
const picture = computed(() => absoluteApiUrl(props.tab.source ?? ''))
const siblings = computed(() => store.tabs.filter(t => t.sessionId === props.tab.sessionId && t.kind === 'image' && t.source))
const busy = computed(() => store.tabs.some(t => t.kind === 'model' && t.status === 'loading' && t.sessionId === props.tab.sessionId))
const error = ref('')
const saving = ref(false)
const confirmCloud = ref(false)
const color = ref(true)
const failed = ref(false)
const zoom = ref(1)

async function saveCanvas(dataUrl: string, refine = false) {
  if (saving.value)
    return
  saving.value = true
  try {
    const response = await fetch(absoluteApiUrl('/api/session/from-image'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ image: dataUrl }),
    })
    if (!response.ok)
      throw new Error()
    const data = await response.json()
    store.closeTab(props.tab.id)
    store.openTab({ kind: 'image', sessionId: data.session_id, title: '我的修改', index: 0, source: data.preview_url, status: 'ready' })
    if (refine) {
      memory.update({ referenceImage: {
        sessionId: data.session_id, path: data.preview_url, description: '按我的画布修改设计',
        width: data.width, height: data.height, chatSessionId: session.activeSessionId,
      } })
    }
  }
  catch {
    error.value = '没能保存修改，请重试。'
  }
  finally {
    saving.value = false
  }
}

async function build(localRelief: boolean) {
  if (busy.value)
    return
  confirmCloud.value = false
  try {
    await buildInWorkspace({
      sessionId: props.tab.sessionId,
      imageIndex: props.tab.index ?? 0,
      picture: picture.value,
      localRelief,
      texture: color.value,
      textureQuality: 'standard',
    })
  }
  catch {
    error.value = '请在制作标签里查看详情。'
  }
}
</script>

<template>
  <div class="images">
    <div v-if="tab.status === 'loading'" class="center" role="status">
      <i class="i-ph:paint-brush-duotone" />
      <strong>{{ tab.title }}</strong><p>画好一张就会先放到这里</p>
    </div>
    <div v-else-if="tab.status === 'failed' || !picture || failed" class="center" role="alert">
      <p>这张图没能打开。可以换张图片，或重新告诉宜小智你的想法。</p>
      <button @click="store.closeTab(tab.id)">返回</button>
    </div>
    <YXZPreviewCanvasEditor
      v-else-if="tab.kind === 'canvas'" :image-src="picture" :caption="tab.title" student
      @save="saveCanvas" @refine="saveCanvas($event, true)" @close="store.closeTab(tab.id)"
    />
    <template v-else>
      <div class="picture" :class="{ zoomed: zoom > 1 }">
        <img :src="picture" :alt="tab.title" @error="failed = true" @click="zoom = zoom === 1 ? 2 : 1">
      </div>
      <div v-if="siblings.length > 1" class="thumbs">
        <button v-for="s in siblings" :key="s.id" :aria-pressed="s.id === tab.id" @click="store.activate(s.id)">
          <img :src="absoluteApiUrl(s.source || '')" :alt="s.title">
        </button>
      </div>
      <div v-if="confirmCloud" class="bar">
        <span>会上传这张图并消耗 3D 额度</span>
        <label><input v-model="color" type="checkbox"> 彩色贴图</label>
        <button @click="confirmCloud = false">取消</button>
        <button class="primary" @click="build(false)">确认生成</button>
      </div>
      <div v-else class="bar">
        <button @click="openCanvasTab(tab)"><i class="i-ph:paint-brush-duotone" />画一画</button>
        <a :href="picture" download="我的设计.png"><i class="i-ph:download-simple-bold" />保存图片</a>
        <button :disabled="busy" title="使用本机制作有厚度的立体画，不消耗云端额度" @click="build(true)">本地浮雕</button>
        <button class="primary" :disabled="busy" @click="confirmCloud = true"><i class="i-ph:cube-duotone" />生成 3D</button>
      </div>
    </template>
    <p v-if="error || saving" role="status">{{ saving ? '正在保存…' : error }}</p>
  </div>
</template>

<style scoped>
.images{height:100%;display:flex;flex-direction:column;gap:10px;overflow:auto;text-align:center}
.picture,.center{min-height:110px;flex:1;overflow:auto;border-radius:22px}
.picture img{width:100%;height:100%;object-fit:contain;cursor:zoom-in}
.zoomed img{max-width:none;width:200%;height:200%;cursor:zoom-out}
.center,.thumbs,.bar,.bar button,.bar a{display:flex;justify-content:center;align-items:center;gap:9px}
.center{flex-direction:column}
.center i{font-size:54px;color:#5980ff}
.bar{flex-wrap:wrap}
.bar button,.bar a,.center button{border-radius:15px;padding:11px 18px;gap:6px;font-weight:600;background:white;color:#355185;border:1px solid #cfddf5}
.bar .primary{color:white;background:#385de5;border-color:#385de5}
.bar button:hover,.bar a:hover{transform:translateY(-2px)}
.thumbs button{border:2px solid white;border-radius:14px;overflow:hidden}
.thumbs img{height:54px;width:54px;object-fit:cover}
.thumbs button[aria-pressed=true]{border-color:#4164df}
@media(max-width:1050px),(max-height:670px){.bar{gap:4px}.bar button,.bar a{font-size:13px;padding:8px}.thumbs img{width:34px;height:34px}}
@media(max-width:500px){.bar i{display:none!important}.bar button,.bar a{font-size:12px;padding:8px 6px}}
.images :deep(.yxz-canvas-editor){min-height:470px;color:var(--ink);background:white}
.images :deep(.yxz-canvas-editor :is(label,button,span)){color:#415f8c}
.images :deep(.yxz-canvas-frame){background:#ebf1fa;width:auto;height:100%;max-width:100%;justify-self:center;align-self:center;container-type:size}
.images :deep(.yxz-canvas-frame canvas){width:min(100cqw,100cqh);height:min(100cqw,100cqh);position:absolute;inset:0;margin:auto}
.images :deep(.yxz-canvas-toolbar){background:#f6f9ff;overflow:auto}
.images :deep(.yxz-canvas-editor button.active){color:#284edd;background:#e1edff}
.images :deep(.yxz-canvas-editor .yxz-canvas-primary){background:#355fe6;color:white}
</style>
