<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'

import { resolveYXZPreviewIndex, yxzPreviewPageUrl } from '../../composables/use-yxz-print-preview'
import { openCanvasTab, publishModelTab, publishPreviewTabs } from '../../composables/use-yxz-preview-tabs'
import { retryYXZModelBuild } from '../../tools/yxz-creation'
import { useYXZWorkspaceStore } from '../../stores/workspace'

export interface YXZCardPreviewItem {
  /**
   * The number the backend gave this picture inside the session
   * (`img_<index>.png`).  It is NOT the position in the gallery: an
   * uploaded picture already owns `img_0.png`, so the first generated
   * design is `img_1.png`.
   */
  index: number
  src: string
  caption: string
}

const props = withDefaults(defineProps<{
  previewSrc: string
  caption: string
  description?: string
  modelUrl?: string
  stlUrl?: string
  sessionId?: string
  interactive?: boolean
  /** Index of the picture shown in the big preview above the thumbs. */
  previewIndex?: number
  status?: 'preview' | 'preview-building' | 'model-building' | 'model-ready' | 'failed' | 'adopted' | 'redescribe'
  progressMsg?: string
  errorMsg?: string
  previews?: YXZCardPreviewItem[]
}>(), {
  description: '',
  interactive: true,
  previewIndex: 0,
  status: 'preview',
  progressMsg: '',
  errorMsg: '',
  previews: () => [],
})

const emit = defineEmits<{
  (event: 'adopt'): void
  (event: 'redescribe'): void
}>()
const workspace = useYXZWorkspaceStore()
function showDesign(index: number) {
  if (!props.sessionId)
    return
  const ids = publishPreviewTabs(props.sessionId, gallery.value)
  workspace.activate(ids[index])
}

const copied = ref(false)
const retrying = ref(false)
const retryError = ref('')
const modelPreviewUrl = computed(() => props.modelUrl ? yxzPreviewPageUrl(props.modelUrl, props.sessionId) : '')

// Progressive disclosure: a chat bubble has to stay scannable while the
// conversation keeps going. L1 shows what matters at a glance, L2 keeps the
// browsing aids one click away, L3 hides the technical leftovers.
const detailsOpen = ref(false)
const advancedOpen = ref(false)
const detailsRef = ref<HTMLElement | null>(null)

const gallery = computed<YXZCardPreviewItem[]>(() => {
  const items = props.previews?.length
    ? props.previews
    : [{ index: props.previewIndex, src: props.previewSrc, caption: props.caption }]
  return items.filter(item => item.src)
})
const lightboxOpen = ref(false)
const lightboxIndex = ref(0)

/**
 * Open this design where it can be edited.
 *
 * Was: a new browser tab on `/yxz-studio`.  Now: the image becomes a tab in the
 * right pane and the canvas editor opens on it -- same session, same picture,
 * without leaving the conversation.
 */
function openStudio() {
  const item = gallery.value[lightboxIndex.value]
  if (!item || !props.sessionId)
    return

  // The backend numbers its pictures (`img_<image>.png`); using the gallery
  // position instead once aimed a build at the uploaded picture.
  const index = resolveYXZPreviewIndex(props.previews, item.src, props.previewIndex)
  const ids = publishPreviewTabs(props.sessionId, gallery.value.map(entry => ({
    index: entry.index,
    src: entry.src,
    caption: entry.caption,
  })))
  const imageTabId = ids.find(id => id.endsWith(`:${index}`)) ?? ids[0]
  const store = useYXZWorkspaceStore()
  if (imageTabId) {
    store.activate(imageTabId)
    const tab = store.tabs.find(entry => entry.id === imageTabId)
    if (tab)
      store.activate(openCanvasTab(tab))
  }
}

function openLightbox(index: number) {
  lightboxIndex.value = index
  lightboxOpen.value = true
}

function closeLightbox() {
  lightboxOpen.value = false
}

function stepLightbox(delta: number) {
  if (!gallery.value.length)
    return
  lightboxIndex.value = (lightboxIndex.value + delta + gallery.value.length) % gallery.value.length
}

function openLightboxInNewTab() {
  const item = gallery.value[lightboxIndex.value]
  if (!item)
    return
  window.open(item.src, '_blank', 'noopener,noreferrer')
}

const badgeText = computed(() => {
  if (props.status === 'model-ready')
    return '模型已完成'
  if (props.status === 'preview-building')
    return '出图中…'
  if (props.status === 'model-building')
    return '制作中…'
  if (props.status === 'failed')
    return '这次没做成功'
  if (props.status === 'adopted')
    return '已采用'
  if (props.status === 'redescribe')
    return '已重新描述'
  return '可继续制作'
})

async function retryBuild() {
  if (retrying.value || !props.previewSrc)
    return
  retrying.value = true
  retryError.value = ''
  try {
    await retryYXZModelBuild(props.previewSrc)
  }
  catch (error) {
    retryError.value = error instanceof Error ? error.message : '这次没能做好，可以再试一次'
  }
  finally {
    retrying.value = false
  }
}

async function copyPreviewAddress() {
  if (!modelPreviewUrl.value)
    return
  try {
    await navigator.clipboard.writeText(modelPreviewUrl.value)
    copied.value = true
    window.setTimeout(() => copied.value = false, 1600)
  }
  catch {
    copied.value = false
  }
}

/**
 * Revealing a layer has to bring it into view.
 *
 * The chat panel scrolls independently, so a card near the bottom of the
 * thread expands *below* the fold: the visitor taps "查看详情", nothing
 * appears to happen, and the conclusion is that the button is broken.
 * Scrolling the newly revealed block into view is what makes the
 * disclosure feel like an answer rather than a dead control.
 */
async function toggleDetails() {
  detailsOpen.value = !detailsOpen.value
  if (!detailsOpen.value)
    return

  await nextTick()
  detailsRef.value?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
}
</script>

<template>
  <div v-if="workspace.v2Active" class="mini-card">
    <button v-for="(item, i) in gallery" :key="item.index" :aria-label="'查看设计 ' + (item.index + 1)" @click="showDesign(i)">
      <img :src="item.src" :alt="item.caption">
    </button>
    <button v-if="modelUrl && sessionId" class="see-model" @click="publishModelTab(sessionId)">查看模型</button>
  </div>
  <article v-else class="yxz-creation-card" aria-label="宜小智创作方案">
    <div class="yxz-creation-card-heading">
      <div>
        <span class="yxz-creation-card-eyebrow">宜小智创作方案</span>
        <strong class="yxz-creation-card-caption" :class="{ 'is-open': detailsOpen }">{{ caption }}</strong>
      </div>
      <span class="yxz-creation-card-badge" :class="`is-${status}`">{{ badgeText }}</span>
    </div>
    <div v-if="status === 'model-building' || status === 'preview-building'" class="yxz-creation-card-building">
      <span class="yxz-creation-card-building-dot" />
      <span>{{ progressMsg || (status === 'preview-building' ? '正在生成预览图，请稍候…' : '正在制作 3D 模型，请耐心等待…') }}</span>
      <div class="yxz-creation-card-building-track">
        <div class="yxz-creation-card-building-bar" />
      </div>
    </div>
    <div v-else-if="status === 'failed'" class="yxz-creation-card-building is-failed">
      <span class="yxz-creation-card-building-dot" />
      <span>{{ errorMsg || '这次没能做好，可以再试一次。' }}</span>
      <button v-if="previewSrc" type="button" class="yxz-creation-card-secondary" :disabled="retrying" @click="retryBuild">
        {{ retrying ? '正在重试…' : '再试一次' }}
      </button>
      <small v-if="retryError" class="yxz-creation-card-retry-error">{{ retryError }}</small>
    </div>
    <img
      v-if="previewSrc"
      :src="previewSrc"
      :alt="caption"
      class="yxz-creation-card-image"
      :class="{ 'is-blurred': status === 'model-building' }"
      role="button"
      tabindex="0"
      @click="openLightbox(0)"
      @keydown.enter="openLightbox(0)"
    >

    <!-- L1: the one action that matters right now, plus a way into the rest. -->
    <div class="yxz-creation-card-primary-row">
      <button
        v-if="sessionId && status !== 'model-building' && status !== 'preview-building'"
        type="button"
        class="yxz-creation-card-studio"
        @click="openStudio"
      >
        打开创作面板
      </button>
      <button
        type="button"
        class="yxz-creation-card-secondary"
        :aria-expanded="detailsOpen"
        @click="toggleDetails"
      >
        {{ detailsOpen ? '收起详情' : '查看详情' }}
        <span v-if="!detailsOpen && gallery.length > 1" class="yxz-creation-card-count">共 {{ gallery.length }} 张</span>
      </button>
      <button
        v-if="modelUrl && sessionId"
        class="yxz-creation-card-link"
        type="button"
        @click="publishModelTab(sessionId)"
      >
        在右侧看 3D
      </button>
      <a
        v-else-if="modelUrl"
        :href="modelPreviewUrl"
        target="_blank"
        rel="noopener noreferrer"
        class="yxz-creation-card-link"
      >
        打开 3D 预览
      </a>
      <a
        v-if="stlUrl"
        :href="`${stlUrl}${stlUrl.includes('?') ? '&' : '?'}download=1`"
        download
        rel="noreferrer"
        class="yxz-creation-card-link"
      >
        下载 STL
      </a>
    </div>

    <!-- L2: browse the alternatives, read the full brief, decide. -->
    <div v-if="detailsOpen" ref="detailsRef" class="yxz-creation-card-details">
      <div v-if="gallery.length > 1" class="yxz-creation-card-thumbs">
        <button
          v-for="(item, index) in gallery"
          :key="item.src"
          type="button"
          class="yxz-creation-card-thumb"
          :class="{ 'is-active': index === lightboxIndex }"
          @click="openLightbox(index)"
        >
          <img :src="item.src" :alt="item.caption || `设计稿 ${index + 1}`">
        </button>
      </div>

      <p v-if="description" class="yxz-creation-card-description">
        {{ description }}
      </p>

      <div class="yxz-creation-card-zoom-hint">
        <button type="button" @click="openLightbox(0)">
          点击放大预览
        </button>
        <a :href="previewSrc" target="_blank" rel="noopener noreferrer">在新页面打开</a>
      </div>

      <div v-if="interactive && status !== 'model-building' && status !== 'preview-building' && status !== 'failed'" class="yxz-creation-card-actions">
        <button type="button" class="yxz-creation-card-primary" @click="emit('adopt')">
          采用这个方案
        </button>
        <button type="button" class="yxz-creation-card-secondary" @click="emit('redescribe')">
          重新描述
        </button>
      </div>

      <!-- L3: the technical leftovers. -->
      <div v-if="modelUrl" class="yxz-creation-card-advanced">
        <button
          type="button"
          class="yxz-creation-card-advanced-toggle"
          :aria-expanded="advancedOpen"
          @click="advancedOpen = !advancedOpen"
        >
          {{ advancedOpen ? '收起技术信息' : '技术信息' }}
        </button>
        <div v-if="advancedOpen" class="yxz-creation-card-address">
          <span>预览地址：{{ modelPreviewUrl }}</span>
          <button type="button" @click="copyPreviewAddress">
            {{ copied ? '已复制' : '复制地址' }}
          </button>
        </div>
      </div>
    </div>

    <Teleport to="body">
      <div v-if="lightboxOpen" class="yxz-lightbox" role="dialog" aria-modal="true" @click.self="closeLightbox">
        <div class="yxz-lightbox-topbar">
          <span>{{ gallery[lightboxIndex]?.caption || '' }}</span>
          <div class="yxz-lightbox-topbar-actions">
            <button type="button" @click="openLightboxInNewTab">
              新页面打开
            </button>
            <button type="button" @click="closeLightbox">
              关闭 ✕
            </button>
          </div>
        </div>
        <div class="yxz-lightbox-stage">
          <button v-if="gallery.length > 1" type="button" class="yxz-lightbox-nav is-prev" aria-label="上一张" @click="stepLightbox(-1)">
            ‹
          </button>
          <img :src="gallery[lightboxIndex]?.src" :alt="gallery[lightboxIndex]?.caption || '预览'" class="yxz-lightbox-image">
          <button v-if="gallery.length > 1" type="button" class="yxz-lightbox-nav is-next" aria-label="下一张" @click="stepLightbox(1)">
            ›
          </button>
        </div>
        <div v-if="gallery.length > 1" class="yxz-lightbox-thumbs">
          <button
            v-for="(item, index) in gallery"
            :key="`${item.src}-${index}`"
            type="button"
            class="yxz-lightbox-thumb"
            :class="{ 'is-active': index === lightboxIndex }"
            @click="lightboxIndex = index"
          >
            <img :src="item.src" :alt="item.caption">
          </button>
        </div>
      </div>
    </Teleport>
  </article>
</template>

<style scoped>
.mini-card{display:flex;flex-wrap:wrap;gap:6px}
.mini-card img{height:48px;width:48px;border:2px solid white;border-radius:12px;object-fit:cover}
.mini-card button:hover img{border-color:#6081ee}
.see-model{font-weight:600;color:#284fc8;padding:6px}

.yxz-creation-card {
  display: flex;
  flex-direction: column;
  gap: .65rem;
  padding: .85rem;
  border: 1px solid color-mix(in srgb, #2E7DFF 32%, transparent);
  border-radius: 1rem;
  background: linear-gradient(145deg, rgba(255, 255, 255, .10), rgba(255, 255, 255, .04));
  box-shadow: 0 12px 30px rgba(0, 0, 0, .28);
}

.yxz-creation-card-heading,
.yxz-creation-card-actions {
  display: flex;
  gap: .55rem;
  align-items: center;
  justify-content: space-between;
}

.yxz-creation-card-heading > div {
  display: flex;
  flex-direction: column;
  gap: .15rem;
}

.yxz-creation-card-eyebrow {
  color: #9BD7FF;
  font-size: .68rem;
  letter-spacing: .04em;
}

.yxz-creation-card-heading strong {
  color: #FFFFFF;
  font-size: .9rem;
}

.yxz-creation-card-caption {
  display: -webkit-box;
  overflow: hidden;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  line-clamp: 2;
}

.yxz-creation-card-caption.is-open {
  display: block;
  overflow: visible;
}

.yxz-creation-card-primary-row {
  display: flex;
  flex-wrap: wrap;
  gap: .45rem;
  align-items: center;
}

.yxz-creation-card-primary-row .yxz-creation-card-studio {
  border: 1px solid #2E7DFF;
  border-radius: .55rem;
  background: rgba(46, 125, 255, .22);
  color: #9BD7FF;
  padding: .4rem .7rem;
  cursor: pointer;
  font-size: .75rem;
  font-weight: 600;
}

.yxz-creation-card-primary-row .yxz-creation-card-studio:hover {
  background: rgba(46, 125, 255, .32);
}

.yxz-creation-card-primary-row .yxz-creation-card-secondary {
  display: inline-flex;
  gap: .35rem;
  align-items: center;
  border: 1px solid rgba(255, 255, 255, .22);
  border-radius: .55rem;
  background: rgba(255, 255, 255, .08);
  color: #FFFFFF;
  padding: .4rem .7rem;
  cursor: pointer;
  font-size: .75rem;
}

.yxz-creation-card-count {
  color: rgba(255, 255, 255, .60);
  font-size: .68rem;
}

.yxz-creation-card-link {
  border: 1px solid rgba(255, 255, 255, .22);
  border-radius: .55rem;
  background: rgba(255, 255, 255, .08);
  color: #9BD7FF;
  padding: .4rem .7rem;
  font-size: .75rem;
  text-decoration: none;
}

.yxz-creation-card-link:hover {
  background: rgba(46, 125, 255, .22);
}

.yxz-creation-card-details {
  display: flex;
  flex-direction: column;
  gap: .6rem;
  padding-top: .55rem;
  border-top: 1px dashed rgba(255, 255, 255, .16);
}

.yxz-creation-card-advanced {
  display: flex;
  flex-direction: column;
  gap: .35rem;
}

.yxz-creation-card-advanced-toggle {
  align-self: flex-start;
  border: 0;
  background: none;
  padding: 0;
  color: rgba(255, 255, 255, .60);
  cursor: pointer;
  font-size: .66rem;
  text-decoration: underline;
}

.yxz-creation-card-badge {
  flex: none;
  padding: .25rem .45rem;
  border-radius: 999px;
  background: rgba(46, 125, 255, .22);
  color: #9BD7FF;
  font-size: .68rem;
}

.yxz-creation-card-image {
  display: block;
  width: 100%;
  height: 12rem;
  border-radius: .7rem;
  background: rgba(255, 255, 255, .08);
  object-fit: contain;
}

.yxz-creation-card-thumbs {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: .35rem;
  margin-top: .45rem;
}

.yxz-creation-card-thumb {
  overflow: hidden;
  padding: 0;
  border: 1px solid rgba(126, 176, 202, .35);
  border-radius: .45rem;
  background: rgba(255, 255, 255, .08);
  cursor: pointer;
}

.yxz-creation-card-thumb.is-active {
  border-color: rgba(255, 255, 255, .45);
  box-shadow: 0 0 0 1px rgba(47, 143, 202, .45);
}

.yxz-creation-card-thumb img {
  display: block;
  width: 100%;
  height: 3.6rem;
  object-fit: cover;
  object-position: center;
}

.yxz-creation-card-description {
  margin: 0;
  color: rgba(255, 255, 255, .62);
  font-size: .76rem;
  line-height: 1.5;
}

.yxz-creation-card-actions button {
  flex: 1;
  min-height: 2.25rem;
  border-radius: .65rem;
  cursor: pointer;
  font-size: .76rem;
}

.yxz-creation-card-primary {
  border: 0;
  background: #2E7DFF;
  color: #fff;
}

.yxz-creation-card-secondary {
  border: 1px solid rgba(255, 255, 255, .22);
  background: rgba(255, 255, 255, .08);
  color: #FFFFFF;
}

.yxz-creation-card-address {
  display: flex;
  gap: .45rem;
  align-items: center;
  color: rgba(255, 255, 255, .60);
  font-size: .65rem;
}

.yxz-creation-card-address span {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.yxz-creation-card-address button {
  flex: none;
  border: 1px solid rgba(255, 255, 255, .22);
  border-radius: .4rem;
  background: rgba(255, 255, 255, .08);
  color: #9BD7FF;
  padding: .2rem .35rem;
  cursor: pointer;
  font-size: .65rem;
}

.yxz-creation-card-building {
  display: flex;
  flex-direction: column;
  gap: .45rem;
  align-items: stretch;
  padding: .5rem .6rem;
  border-radius: .6rem;
  background: rgba(46, 125, 255, .22);
  color: #9BD7FF;
  font-size: .76rem;
}

.yxz-creation-card-building > span:nth-child(2) {
  display: flex;
  align-items: center;
  gap: .45rem;
}

.yxz-creation-card-building.is-failed {
  background: rgba(220, 60, 60, .12);
  color: #b3261e;
}

.yxz-creation-card-building.is-failed .yxz-creation-card-building-dot {
  background: #d33;
  animation: none;
}

.yxz-creation-card-retry-error {
  font-size: .7rem;
  opacity: .85;
}

.yxz-creation-card-building-track {
  width: 100%;
  height: .28rem;
  border-radius: 999px;
  overflow: hidden;
  background: rgba(24, 168, 224, .16);
}

.yxz-creation-card-building-bar {
  width: 34%;
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, #2E7DFF, #7cc6f5);
  animation: yxz-progress 1.3s ease-in-out infinite;
}

@keyframes yxz-progress {
  0% { transform: translateX(-110%); }
  100% { transform: translateX(320%); }
}

.yxz-creation-card-building-dot {
  width: .55rem;
  height: .55rem;
  flex: none;
  border-radius: 999px;
  background: #2E7DFF;
  animation: yxz-pulse 1.1s ease-in-out infinite;
}

@keyframes yxz-pulse {
  0%, 100% { opacity: 1; transform: scale(1); }
  50% { opacity: .35; transform: scale(.72); }
}

.yxz-creation-card-image.is-blurred {
  filter: blur(3px) saturate(.9);
  opacity: .75;
}

.yxz-creation-card-zoom-hint {
  display: flex;
  gap: .8rem;
  align-items: center;
  font-size: .7rem;
  color: rgba(255, 255, 255, .60);
}

.yxz-creation-card-zoom-hint button,
.yxz-creation-card-zoom-hint a {
  border: 0;
  background: none;
  padding: 0;
  color: #9BD7FF;
  cursor: pointer;
  font-size: .7rem;
  text-decoration: underline;
}

.yxz-lightbox {
  position: fixed;
  inset: 0;
  z-index: 9999;
  display: flex;
  flex-direction: column;
  background: rgba(4, 14, 30, .92);
}

.yxz-lightbox-topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: .7rem 1rem;
  color: #d9ecff;
  font-size: .85rem;
}

.yxz-lightbox-topbar-actions {
  display: flex;
  gap: .6rem;
}

.yxz-lightbox-topbar-actions button {
  border: 1px solid rgba(160, 205, 255, .5);
  border-radius: .5rem;
  background: rgba(255, 255, 255, .08);
  color: #d9ecff;
  padding: .3rem .7rem;
  cursor: pointer;
  font-size: .75rem;
}

.yxz-lightbox-stage {
  position: relative;
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 0;
  padding: 0 4.5rem;
}

.yxz-lightbox-image {
  max-width: 100%;
  max-height: 100%;
  object-fit: contain;
  border-radius: .5rem;
  box-shadow: 0 18px 60px rgba(0, 0, 0, .5);
}

.yxz-lightbox-nav {
  position: absolute;
  top: 50%;
  transform: translateY(-50%);
  width: 2.6rem;
  height: 2.6rem;
  border: 1px solid rgba(160, 205, 255, .4);
  border-radius: 999px;
  background: rgba(255, 255, 255, .08);
  color: #fff;
  font-size: 1.6rem;
  cursor: pointer;
  line-height: 1;
}

.yxz-lightbox-nav.is-prev { left: 1rem; }
.yxz-lightbox-nav.is-next { right: 1rem; }

.yxz-lightbox-thumbs {
  display: flex;
  gap: .5rem;
  justify-content: center;
  padding: .8rem 1rem 1.2rem;
}

.yxz-lightbox-thumb {
  width: 4.2rem;
  height: 3rem;
  overflow: hidden;
  border: 2px solid transparent;
  border-radius: .45rem;
  background: none;
  padding: 0;
  cursor: pointer;
  opacity: .6;
}

.yxz-lightbox-thumb.is-active {
  border-color: #4db8f0;
  opacity: 1;
}

.yxz-lightbox-thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
</style>
