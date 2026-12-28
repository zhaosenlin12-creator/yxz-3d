<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'

const emit = defineEmits<{ confirm: [imageDataUrl: string, blob: Blob], cancel: [], pick: [] }>()
const video = ref<HTMLVideoElement>()
const shot = ref('')
const ready = ref(false)
const error = ref('')
const devices = ref<MediaDeviceInfo[]>([])
const selected = ref('')
let stream: MediaStream | undefined
let generation = 0

function release() {
  generation++
  ready.value = false
  stream?.getTracks().forEach(t => t.stop())
  stream = undefined
  if (video.value)
    video.value.srcObject = null
}

async function start() {
  release()
  error.value = ''
  shot.value = ''
  const id = generation
  try {
    const next = await navigator.mediaDevices.getUserMedia({
      audio: false,
      video: {
        width: { ideal: 1600 }, height: { ideal: 1200 },
        ...(selected.value ? { deviceId: { exact: selected.value } } : { facingMode: { ideal: 'environment' } }),
      },
    })
    if (id !== generation || !video.value) {
      next.getTracks().forEach(t => t.stop())
      return
    }
    stream = next
    video.value.srcObject = next
    const track = next.getVideoTracks()[0]
    selected.value = track.getSettings().deviceId ?? ''
    track.onended = () => {
      if (id === generation) {
        release()
        error.value = '摄像头断开了，请重新连接。'
      }
    }
    devices.value = (await navigator.mediaDevices.enumerateDevices()).filter(d => d.kind === 'videoinput')
  }
  catch (ex) {
    if (generation !== id)
      return
    release()
    error.value = (ex as DOMException).name === 'NotAllowedError'
      ? '没有摄像头权限。请在系统或浏览器设置里允许使用摄像头。'
      : '摄像头不可用。检查连接，或关闭其他正在拍照的应用。'
  }
}

function capture() {
  const el = video.value
  if (!el?.videoWidth || !el.videoHeight || !ready.value)
    return
  const canvas = document.createElement('canvas')
  canvas.width = el.videoWidth
  canvas.height = el.videoHeight
  canvas.getContext('2d')?.drawImage(el, 0, 0)
  shot.value = canvas.toDataURL('image/jpeg', 0.94)
  release()
}

async function confirm() {
  const url = shot.value
  if (url)
    emit('confirm', url, await (await fetch(url)).blob())
}
function escape(e: KeyboardEvent) {
  if (e.key === 'Escape')
    emit('cancel')
}
onMounted(() => {
  window.addEventListener('keydown', escape)
  void start()
})
onUnmounted(() => {
  window.removeEventListener('keydown', escape)
  release()
})
</script>

<template>
  <section class="camera" role="dialog" aria-label="拍照创作">
    <div class="frame">
      <video v-show="!shot" ref="video" autoplay muted playsinline @playing="ready = Boolean(stream && video?.videoWidth)" />
      <img v-if="shot" :src="shot" alt="刚拍的照片">
      <p v-else-if="!ready" role="status">{{ error || '正在打开摄像头，请允许拍照…' }}</p>
    </div>
    <p>只拍作品，放在画面中间。选好后再点「使用照片」。</p>
    <select v-if="!shot && devices.length > 1" v-model="selected" aria-label="选择摄像头" @change="start">
      <option v-for="d in devices" :key="d.deviceId" :value="d.deviceId">{{ d.label }}</option>
    </select>
    <div class="buttons">
      <button @click="emit('cancel')">取消</button>
      <button v-if="shot" @click="start">重拍</button>
      <button v-if="shot" class="primary" @click="confirm">使用照片</button>
      <button v-else-if="!error" class="primary" :disabled="!ready" @click="capture">拍下照片</button>
      <template v-else>
        <button @click="start">再试一次</button>
        <button class="primary" @click="emit('pick')">改用图片</button>
      </template>
    </div>
  </section>
</template>

<style scoped>
.camera{display:grid;gap:14px;text-align:center}
.frame{height:min(52vh,430px);border-radius:18px;background:#152844;display:grid;place-items:center;overflow:hidden;position:relative;color:white}
video,img{position:absolute;width:100%;height:100%;object-fit:contain}
.frame p{position:relative;max-width:80%}
.buttons{display:flex;justify-content:center;gap:10px;flex-wrap:wrap}
button,select{background:#edf2ff;color:#344981;border-radius:14px;padding:11px 20px;font-size:16px;font-weight:600;cursor:pointer}
.primary{background:#3c60e5;color:white}
button:disabled{opacity:.5}
</style>
