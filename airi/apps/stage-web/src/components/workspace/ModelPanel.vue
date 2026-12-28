<script setup lang="ts">
import type { YXZPreviewTab } from '@proj-airi/stage-ui/stores/workspace'

import {
  detectYXZLocalSoftware,
  getYXZPrintApiBase,
  openYXZExportInSoftware,
} from '@proj-airi/stage-ui/composables/use-yxz-print-preview'
import { buildInWorkspace } from '@proj-airi/stage-ui/composables/use-yxz-build-tab'
import { absoluteApiUrl, downloadUrl } from '@proj-airi/stage-ui/composables/use-yxz-preview-tabs'
import { useYXZWorkspaceStore } from '@proj-airi/stage-ui/stores/workspace'
import { computed, onMounted, ref, watch } from 'vue'

import ModelViewer from './ModelViewer.vue'

/**
 * The finished 3D model, inline.
 *
 * Previously "打开 3D 预览" opened `/yxz-preview` in a new tab (or an iframe),
 * which meant losing the design it came from.  Here the viewer sits in the pane
 * and the slicer buttons sit under it.
 */
const props = defineProps<{ tab: YXZPreviewTab }>()

interface ModelFiles {
  glbUrl: string
  rawUrl?: string
  stlUrl: string
  upAxis: string
  sizeMm?: { width: number, height: number, depth: number }
  printability?: string
}

const store = useYXZWorkspaceStore()

const model = ref<ModelFiles | null>(null)
const loading = ref(true)
const errorMessage = ref('')
const viewerKey = ref(0)
const geometry = ref('')
const rawView = ref(false)
const draftFailed = ref(false)
const draftLabel = computed(() => props.tab.build?.up === 'y'
  ? '云端原模 · 可旋转'
  : props.tab.build?.relief ? '浮雕草模 · 可旋转' : '本地浮雕草模 · 云端模型制作中')
watch(() => props.tab.build?.draft, () => {
  draftFailed.value = false
  geometry.value = ''
})
const imageIndex = ref(props.tab.build?.imageIndex ?? 0)
const building = computed(() => props.tab.status === 'loading')
const failed = computed(() => props.tab.status === 'failed')
// Keep the WebGL scene and orbit alive across the metadata fetch. The
// completed GLB replaces its predecessor only after it is decoded.
const showingDraft = computed(() => building.value || (!model.value && !!props.tab.build?.draft))
const viewerUrl = computed(() => showingDraft.value
  ? (draftFailed.value ? '' : absoluteApiUrl(props.tab.build?.draft ?? ''))
  : (rawView.value ? model.value?.rawUrl : model.value?.glbUrl) || '')
const relief = computed(() => props.tab.build?.relief || model.value?.glbUrl.includes('/model_relief/'))
const sourceImage = computed(() => store.tabs.find(t => t.kind === 'image' && t.sessionId === props.tab.sessionId && t.index === imageIndex.value))

function backToPicture() {
  if (sourceImage.value)
    store.activate(sourceImage.value.id)
  else if (props.tab.build?.picture)
    store.openTab({ kind: 'image', source: props.tab.build.picture, title: '原设计', sessionId: props.tab.sessionId, index: imageIndex.value, status: 'ready' })
  else
    store.closeTab(props.tab.id)
}
const software = ref<Array<{ id: string, name: string, kind: string }>>([])
const checking = ref(false)
const checkResult = ref('')
let checkId = 0
async function checkPrint() {
  const id = ++checkId
  checking.value = true
  try {
    const response = await fetch(absoluteApiUrl(`/api/printability/${props.tab.sessionId}?relief=${Boolean(relief.value)}`))
    if (!response.ok)
      throw new Error()
    const report = await response.json()
    if (id === checkId) {
      checkResult.value = report.ready
        ? '网格封闭，尺寸在常用范围内。请和老师一起检查切片和支撑。'
        : report.warnings.join(' · ') || '模型需要进一步检查。'
    }
  }
  catch {
    if (id === checkId)
      checkResult.value = '暂时无法检查，请稍后重试。'
  }
  finally {
    if (id === checkId)
      checking.value = false
  }
}
const opening = ref('')
const softwareMessage = ref('')

const stlUrl = computed(() => absoluteApiUrl(model.value?.stlUrl ?? ''))
const downloadStl = computed(() => downloadUrl(model.value?.stlUrl ?? ''))

async function loadModel() {
  if (building.value || failed.value)
    return
  rawView.value = false
  checkId++
  checking.value = false
  checkResult.value = ''
  if (!model.value)
    loading.value = true
  errorMessage.value = ''
  try {
    const stamp = Date.now()
    if (props.tab.build?.relief) {
      const dir = `/api/data/${props.tab.sessionId}/model_relief`
      model.value = { glbUrl: absoluteApiUrl(`${dir}/mesh.glb?v=${stamp}`), stlUrl: `${dir}/mesh.stl?v=${stamp}`, upAxis: 'z' }
      return
    }
    const response = await fetch(
      `${getYXZPrintApiBase()}/api/sessions/${encodeURIComponent(props.tab.sessionId)}/model`,
      { cache: 'no-store' },
    )
    if (!response.ok) {
      errorMessage.value = '这个会话还没有 3D 模型'
      model.value = null
      return
    }
    const data = await response.json() as {
      exists?: boolean
      glb_url?: string
      raw_url?: string
      image_index?: number
      stl_url?: string
      up_axis?: string
      size_mm?: { width: number, height: number, depth: number }
      printability?: string
    }
    if (!data?.exists || !data.glb_url) {
      errorMessage.value = '这个会话还没有 3D 模型'
      model.value = null
      return
    }
    imageIndex.value = data.image_index ?? props.tab.build?.imageIndex ?? 0
    model.value = {
      rawUrl: data.raw_url ? absoluteApiUrl(data.raw_url) + `?v=${stamp}` : undefined,
      glbUrl: absoluteApiUrl(data.glb_url) + `?v=${stamp}`,
      stlUrl: data.stl_url ?? '',
      upAxis: typeof data.up_axis === 'string' ? data.up_axis : 'z',
      sizeMm: data.size_mm,
      printability: data.printability,
    }
    store.updateTab(props.tab.id, { status: 'ready' })
  }
  catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '模型读取失败'
  }
  finally {
    loading.value = false
  }
}

async function loadSoftware() {
  try {
    const tools = await detectYXZLocalSoftware()
    software.value = tools
      .filter(tool => tool.available && tool.kind !== 'laser')
      .map(tool => ({ id: tool.id, name: tool.name, kind: tool.kind }))
  }
  catch {
    software.value = []
  }
}

async function openIn(softwareId: string) {
  if (!stlUrl.value)
    return
  opening.value = softwareId
  softwareMessage.value = ''
  try {
    const result = await openYXZExportInSoftware({
      softwareId,
      sessionId: props.tab.sessionId,
      format: 'stl',
      relief: relief.value,
    }) as { message?: string }
    softwareMessage.value = result?.message || '已交给打印软件'
  }
  catch (error) {
    softwareMessage.value = error instanceof Error ? error.message : '打开失败'
  }
  finally {
    opening.value = ''
  }
}

function onFailed(message: string) {
  if (building.value)
    draftFailed.value = true
  else if (rawView.value) {
    rawView.value = false
    softwareMessage.value = '高清文件没能打开，已切回打印版'
  }
  else
    errorMessage.value = message
}

/**
 * 「属性」面板：目标高度 / 面数 / 贴图精度。
 *
 * 这三个参数后端 `/api/3d_build` 原样透传给 Tripo 的任务参数（`target_height_mm`、
 * `face_limit`、`texture_quality`），所以面板改完点「再来一版」就是真的按新参数重做，
 * 不是只改界面。
 */
const propertiesOpen = ref(false)
const rebuilding = ref(false)
const rebuildMessage = ref('')
const targetHeightMm = ref(70)
const faceLimit = ref<number>(0) // 0 = 自动
const textureQuality = ref<'standard' | 'detailed'>('standard')
// 上色开关：关掉 = 无贴图（Tripo 便宜 10-20 credits）。
// 默认不上色：Tripo 无贴图 20 credits（约 ¥1.4），需要时再勾上。
const textureOn = ref(false)

/** 预估消耗（Tripo H3.1：无贴图 20 / 标准 30 / 精细 40 credits；1 credit ≈ ¥0.07） */
const estimatedCredits = computed(() => {
  if (!textureOn.value)
    return 20
  return textureQuality.value === 'detailed' ? 40 : 30
})

const FACE_OPTIONS = [
  { label: '自动', value: 0 },
  { label: '8 千面', value: 8000 },
  { label: '2 万面', value: 20000 },
  { label: '5 万面', value: 50000 },
] as const

/**
 * 历史版本条：每次「再来一版」之前的成品都会留一档，点一下就能切回去。
 * 数据来自 `/api/sessions/{sid}/model/versions`。
 */
interface ModelVersion {
  id: string
  created_at: string
  params: { face_limit?: number | null, texture_quality?: string, target_height_mm?: number }
  size_bytes: number
}

const versions = ref<ModelVersion[]>([])
const switching = ref('')

async function loadVersions() {
  try {
    const response = await fetch(
      `${getYXZPrintApiBase()}/api/sessions/${encodeURIComponent(props.tab.sessionId)}/model/versions`,
      { cache: 'no-store' },
    )
    if (!response.ok) {
      versions.value = []
      return
    }
    const data = await response.json() as { versions?: ModelVersion[] }
    versions.value = data.versions ?? []
  }
  catch {
    versions.value = []
  }
}

async function switchTo(versionId: string) {
  if (switching.value)
    return
  switching.value = versionId
  try {
    const response = await fetch(
      `${getYXZPrintApiBase()}/api/sessions/${encodeURIComponent(props.tab.sessionId)}/model/versions/${encodeURIComponent(versionId)}/activate`,
      { method: 'POST' },
    )
    if (!response.ok)
      throw new Error('切换失败')
    await loadModel()
    await loadVersions()
  }
  catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '切换失败'
  }
  finally {
    switching.value = ''
  }
}

function versionLabel(version: ModelVersion): string {
  const parts: string[] = []
  if (version.params?.target_height_mm)
    parts.push(`${Math.round(version.params.target_height_mm)}mm`)
  if (version.params?.face_limit)
    parts.push(`${Math.round(version.params.face_limit / 1000)}k面`)
  if (version.params?.texture_quality)
    parts.push(version.params.texture_quality === 'detailed' ? '精细' : '标准')
  return parts.join(' · ') || '历史版本'
}

async function rebuild() {
  rebuilding.value = true
  rebuildMessage.value = '正在按新参数重新生成…'
  try {
    await buildInWorkspace({
      picture: sourceImage.value?.source ?? props.tab.build?.picture,
      sessionId: props.tab.sessionId,
      imageIndex: imageIndex.value,
      targetHeightMm: targetHeightMm.value,
      faceLimit: faceLimit.value > 0 ? faceLimit.value : null,
      textureQuality: textureQuality.value,
      texture: textureOn.value,
      onProgress: (progress) => {
        rebuildMessage.value = progress.message || `生成中 ${progress.percent}%`
      },
    })
    rebuildMessage.value = '已生成新模型'
  }
  catch (error) {
    rebuildMessage.value = error instanceof Error ? error.message : '重新生成失败'
  }
  finally {
    rebuilding.value = false
  }
}

onMounted(() => {
  void loadSoftware()
})
watch([() => props.tab.status, () => props.tab.build?.revision], () => {
  if (building.value) {
    model.value = null
    draftFailed.value = false
    imageIndex.value = props.tab.build?.imageIndex ?? 0
    propertiesOpen.value = false
    geometry.value = ''
    errorMessage.value = ''
    return
  }
  if (!failed.value) {
    void loadModel()
    if (!props.tab.build?.relief)
      void loadVersions()
  }
}, { immediate: true })
</script>

<template>
  <div class="models">
    <div class="stage">
      <div v-if="failed || errorMessage" class="notice" role="alert">
        {{ failed ? tab.build?.message : errorMessage }}
        <button v-if="failed" @click="backToPicture">回到设计图</button>
        <button v-else @click="viewerKey++; loadModel()">重试</button>
      </div>
      <ModelViewer
        v-else-if="viewerUrl"
        :key="viewerKey"
        :model-url="viewerUrl"
        :draft="showingDraft"
        :up-axis="showingDraft ? tab.build?.up : rawView ? 'y' : model?.upAxis"
        :tripo="showingDraft ? tab.build?.up === 'y' : !!model?.rawUrl"
        @loaded="geometry = $event"
        @failed="onFailed"
      />
      <div v-else-if="building" class="notice">
        <img v-if="tab.build?.picture" :src="absoluteApiUrl(tab.build.picture)" alt="制作中的原设计">
        <p>这是你的原图，模型准备好会出现在这里</p>
      </div>
      <p v-else-if="loading" class="notice">正在读取模型…</p>
      <span v-if="geometry && !failed && !errorMessage" class="stats">{{ showingDraft ? draftLabel : geometry }}</span>
    </div>
    <div v-if="building && tab.build" class="progress" role="status">
      <div v-if="!tab.build.relief" class="milestones">
        <span :class="{ current: !tab.build.draft }"><i class="i-ph:image-duotone" />设计图</span>
        <i class="i-ph:caret-right-bold" />
        <span :class="{ current: tab.build.draft && tab.build.up !== 'y' }"><i class="i-ph:cube-transparent-duotone" />本地草模</span>
        <i class="i-ph:caret-right-bold" />
        <span :class="{ current: tab.build.up === 'y' }"><i class="i-ph:cube-duotone" />云端原模</span>
        <i class="i-ph:caret-right-bold" />
        <span><i class="i-ph:printer-duotone" />打印版</span>
      </div>
      <p>{{ tab.build.message }} <strong>{{ tab.build.percent }}%</strong></p>
      <progress :value="tab.build.percent" max="100" />
    </div>

    <div v-if="model && !building && !failed" class="tools">
      <button v-if="model.rawUrl && !errorMessage" :aria-pressed="rawView" @click="rawView = !rawView">{{ rawView ? '看打印版' : '看高清原模' }}</button>
      <button v-if="downloadStl" :disabled="checking" @click="checkPrint">{{ checking ? '检查中…' : '打印检查' }}</button>
      <button v-if="sourceImage || tab.build?.picture" @click="backToPicture">看原图</button>
      <a :href="downloadUrl(rawView && model.rawUrl ? model.rawUrl : model.glbUrl)" download="我的作品.glb">{{ rawView ? '原模 GLB' : '下载 GLB' }}</a>
      <span v-if="model.sizeMm" class="rounded bg-neutral-100 px-2 py-1 text-xs text-neutral-600 dark:bg-neutral-800 dark:text-neutral-300">
        {{ Math.round(model.sizeMm.width) }} × {{ Math.round(model.sizeMm.height) }} × {{ Math.round(model.sizeMm.depth) }} mm
      </span>
      <a
        v-if="downloadStl"
        :href="downloadStl" download="我的作品.stl"
        class="rounded-lg bg-neutral-100 px-2.5 py-1 text-xs text-neutral-700 hover:bg-neutral-200 dark:bg-neutral-800 dark:text-neutral-200"
      >
        下载 STL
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
      <p v-if="checkResult" class="w-full text-center text-sm" role="status">{{ checkResult }}</p>
      <span v-if="softwareMessage" class="text-xs text-neutral-500">{{ softwareMessage }}</span>

      <button
        type="button"
        class="rounded-lg bg-white/12 px-2.5 py-1 text-xs text-white/85 hover:bg-white/20"
        v-if="!relief" :aria-expanded="propertiesOpen"
        @click="propertiesOpen = !propertiesOpen"
      >
        {{ propertiesOpen ? '收起属性' : '属性 / 重新生成' }}
      </button>
    </div>

    <!-- 属性面板：参数直接落到 Tripo 的任务参数上 -->
    <div
      v-if="model && propertiesOpen && !building && !relief"
      class="mt-2 shrink-0 rounded-xl border border-white/15 bg-white/8 p-3 text-xs text-white/85"
    >
      <div class="flex flex-wrap items-center gap-3">
        <label class="flex items-center gap-2">
          <span class="text-white/60">目标高度</span>
          <input
            v-model.number="targetHeightMm"
            type="range"
            min="40"
            max="150"
            step="5"
            class="w-32 accent-[#2E7DFF]"
          >
          <span class="tabular-nums">{{ targetHeightMm }} mm</span>
        </label>

        <label class="flex items-center gap-2">
          <span class="text-white/60">面数</span>
          <select v-model.number="faceLimit" class="rounded-md bg-white/10 px-2 py-1 text-white">
            <option v-for="option in FACE_OPTIONS" :key="option.value" :value="option.value">
              {{ option.label }}
            </option>
          </select>
        </label>

        <label class="flex items-center gap-2">
          <input v-model="textureOn" type="checkbox" class="accent-[#2E7DFF]">
          <span class="text-white/60">上色</span>
        </label>

        <label class="flex items-center gap-2" :class="{ 'opacity-40': !textureOn }">
          <span class="text-white/60">贴图</span>
          <select v-model="textureQuality" :disabled="!textureOn" class="rounded-md bg-white/10 px-2 py-1 text-white">
            <option value="standard">标准</option>
            <option value="detailed">精细</option>
          </select>
        </label>

        <span class="rounded bg-white/10 px-2 py-1 text-[11px] text-white/70">
          约 {{ estimatedCredits }} credits（¥{{ (estimatedCredits * 0.07).toFixed(1) }}）
        </span>

        <button
          type="button"
          class="rounded-lg bg-[#2E7DFF] px-3 py-1.5 text-white disabled:opacity-60"
          :disabled="rebuilding"
          @click="rebuild"
        >
          {{ rebuilding ? '生成中…' : '再来一版' }}
        </button>
        <span v-if="rebuildMessage" class="text-white/60">{{ rebuildMessage }}</span>
      </div>
      <p class="mt-2 text-white/45">
        改完点「再来一版」会按新参数重新生成一个模型（会消耗一次 3D 额度）。
      </p>
    </div>

    <!-- 历史版本：每次重新生成前的成品都会留一档 -->
    <div v-if="versions.length && !building && !relief" class="mt-2 shrink-0">
      <p class="mb-1 text-[11px] text-white/45">
        历史版本（{{ versions.length }}）· 点一下切回去
      </p>
      <div class="flex gap-2 overflow-x-auto pb-1">
        <button
          v-for="version in versions"
          :key="version.id"
          type="button"
          :disabled="switching === version.id"
          class="shrink-0 rounded-lg border border-white/15 bg-white/8 px-2.5 py-1.5 text-left text-[11px] text-white/80 hover:bg-white/16 disabled:opacity-60"
          :title="`${version.created_at} · ${(version.size_bytes / 1024 / 1024).toFixed(1)} MB`"
          @click="switchTo(version.id)"
        >
          <span class="block font-medium">{{ versionLabel(version) }}</span>
          <span class="block text-white/45">{{ version.created_at || version.id }}</span>
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.models{display:flex;flex-direction:column;height:100%;min-height:260px;overflow:auto}
.stage{position:relative;min-height:170px;flex:1}
.notice{display:flex;flex-direction:column;align-items:center;justify-content:center;height:100%;gap:12px;color:#4e668c;text-align:center}
.notice img{height:70%;max-width:90%;object-fit:contain;border-radius:20px}
.stats{position:absolute;left:5px;top:0;background:#ffffffd9;border-radius:12px;padding:5px 10px;font-size:13px;color:#546d97;pointer-events:none}
.tools,.progress,.models>div:not(.stage){background:#ffffffed;border-radius:18px;padding:12px;flex:none}
.tools{display:flex;align-items:center;gap:8px;flex-wrap:wrap;justify-content:center}
.models button,.tools a,.notice button{border-radius:12px;padding:9px 14px;background:#eff4ff;color:#365695;font-size:14px;font-weight:650}
.tools a[download$=".stl"],.models button:hover,.tools a:hover{background:#385deb;color:white}
.models span:not(.stats),.models p,.models select{color:#4c648b}
.models select{background:#eef4ff}
.milestones,.milestones span{display:flex;align-items:center;justify-content:center;gap:6px}
.milestones{font-size:13px;color:#9db1d0;gap:clamp(3px,1vw,18px);margin-bottom:8px}
.milestones span{padding:5px 8px;border-radius:12px}
.milestones span.current{background:#edf2ff;color:#365bef;font-weight:700}
.milestones span i{font-size:18px}
.progress p{display:flex;justify-content:space-between;font-size:14px;padding:0 3px}
@media(max-width:899px){.milestones{font-size:11px;gap:3px;margin:0}.milestones span{padding:2px}.milestones span i{display:none}.progress p{font-size:12px}}
progress{width:100%;appearance:none;border-radius:8px;height:9px;overflow:hidden}
progress::-webkit-progress-bar{background:#e6edff}
progress::-webkit-progress-value{background:linear-gradient(90deg,#52b6ff,#486aff);border-radius:8px;transition:width .3s}
.tools button,.tools a{font-size:13px;padding:9px 11px}
@media(max-width:899px){.models{min-height:190px}.stage{min-height:140px}.models button,.tools a{font-size:12px;padding:6px}.models>div:not(.stage){padding:5px}.tools{gap:4px}.stats{font-size:11px;padding:2px 5px}.progress{font-size:12px}}
</style>
