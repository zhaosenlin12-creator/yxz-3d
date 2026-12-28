<script setup lang="ts">
import * as THREE from 'three'
import { DRACOLoader } from 'three/addons/loaders/DRACOLoader.js'
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps<{ modelUrl: string, upAxis?: string, demo?: boolean, draft?: boolean, tripo?: boolean }>()
const emit = defineEmits<{ loaded: [info: string], failed: [message: string] }>()
const host = ref<HTMLDivElement>()
const canvas = ref<HTMLCanvasElement>()
const busy = ref(true)
const rotating = ref(false)
const mode = ref('原色')
const states = ['原色', '白模', '线框']
const scene = new THREE.Scene()
const lens = new THREE.PerspectiveCamera(32, 1, 0.01, 200)
const clay = new THREE.MeshStandardMaterial({ color: 0xf5f6ff, roughness: 0.78, side: THREE.DoubleSide })
const wire = new THREE.MeshBasicMaterial({ color: 0x4171cd, wireframe: true })
const draco = new DRACOLoader().setDecoderPath('/draco/')
const loader = new GLTFLoader().setDRACOLoader(draco)
const clock = new THREE.Timer()
let controls: OrbitControls | undefined
let renderer: THREE.WebGLRenderer | undefined
let group: THREE.Group | undefined
let observer: ResizeObserver | undefined
let frame = 0
let sequence = 0
let distance = 6
let bounds = new THREE.Vector3(2, 2, 2)

function dispose(root: THREE.Object3D) {
  root.traverse((node) => {
    if (!(node instanceof THREE.Mesh))
      return
    node.geometry.dispose()
    for (const material of [node.material].flat()) {
      for (const property of Object.values(material)) {
        if (property instanceof THREE.Texture) {
          property.dispose()
          property.source.data?.close?.()
        }
      }
      material.dispose()
    }
  })
}

function paint() {
  frame = 0
  if (!renderer || !controls)
    return
  clock.update()
  controls.autoRotate = rotating.value
  controls.update(Math.min(0.05, clock.getDelta()))
  scene.overrideMaterial = mode.value === '白模' ? clay : mode.value === '线框' ? wire : null
  renderer.render(scene, lens)
  if (rotating.value)
    invalidate()
}

function invalidate() {
  if (!frame)
    frame = requestAnimationFrame(paint)
}

function reset() {
  rotating.value = false
  controls?.reset()
  invalidate()
}

function zoom(factor: number) {
  lens.position.multiplyScalar(factor)
  controls?.update()
  invalidate()
}

// A splitter can make a pane very tall or very wide. Fit both axes and
// preserve the student's zoom and orbit when the detailed mesh arrives.
function resize() {
  if (!renderer || !host.value || !controls)
    return
  const { clientWidth: w, clientHeight: h } = host.value
  if (!w || !h)
    return
  renderer.setSize(w, h, false)
  lens.aspect = w / h
  lens.updateProjectionMatrix()
  const previous = distance
  const fit = Math.max(bounds.y, bounds.x / lens.aspect) * (props.demo || props.draft ? 1 : 1.15)
  distance = fit * 0.62 / Math.tan(THREE.MathUtils.degToRad(lens.fov / 2)) + bounds.z * 0.28
  controls.minDistance = Math.max(distance * 0.17, 1.6)
  controls.maxDistance = distance * 4
  controls.position0.set(0, 0.055, 1).normalize().multiplyScalar(distance)
  lens.position.multiplyScalar(distance / previous)
  controls.update()
  invalidate()
}

async function load() {
  const id = ++sequence
  busy.value = true
  try {
    const gltf = await loader.loadAsync(props.modelUrl)
    if (id !== sequence || !renderer) {
      dispose(gltf.scene)
      return
    }
    const next = new THREE.Group()
    next.add(gltf.scene)
    const box = new THREE.Box3().setFromObject(next)
    if (props.upAxis === 'z') {
      // Print exports are Z-up. The presets face along X, reliefs along Y.
      next.rotation.x = -Math.PI / 2
      if (props.demo || props.tripo)
        next.rotateZ(-Math.PI / 2)
    }
    else if (props.tripo) {
      next.rotateY(-Math.PI / 2)
    }
    box.setFromObject(next)
    const size = box.getSize(new THREE.Vector3())
    const scale = 2.8 / Math.max(size.x, size.y, size.z, 0.001)
    next.scale.setScalar(scale)
    next.position.copy(box.getCenter(new THREE.Vector3())).multiplyScalar(-scale)
    bounds = size.clone().multiplyScalar(scale)
    let faces = 0
    next.traverse((object) => {
      if (object instanceof THREE.Mesh) {
        faces += Math.floor((object.geometry.index?.count ?? object.geometry.attributes.position.count) / 3)
        // Bare vertex-colour GLBs do not have an environment map for
        // glTF's default metallic surface. Use a matte print finish.
        const material = object.material
        if (material instanceof THREE.MeshStandardMaterial && material.vertexColors && !material.map) {
          material.metalness = 0
          material.roughness = 0.82
          // Local reliefs store sampled sRGB bytes. Three.js expects linear
          // vertex colours, so decode them once to preserve paint contrast.
          const paint = object.geometry.attributes.color
          if (paint && props.upAxis === 'z' && !props.demo && !props.tripo) {
            const rgb = new THREE.Color()
            for (let i = 0; i < paint.count; i++) {
              rgb.setRGB(paint.getX(i), paint.getY(i), paint.getZ(i), THREE.SRGBColorSpace)
              paint.setXYZ(i, rgb.r, rgb.g, rgb.b)
            }
            paint.needsUpdate = true
          }
        }
      }
    })
    if (!faces) {
      dispose(next)
      throw new Error('empty mesh')
    }
    if (group) {
      scene.remove(group)
      dispose(group)
    }
    group = next
    scene.add(group)
    resize()
    busy.value = false
    if (props.upAxis === 'y') {
      emit('loaded', `高清原模 · ${faces.toLocaleString()} 面`)
      invalidate()
      return
    }
    emit('loaded', `${Math.round(size.x)} × ${Math.round(size.z)} × ${Math.round(size.y)} mm · ${faces.toLocaleString()} 面`)
    invalidate()
  }
  catch {
    if (id === sequence) {
      busy.value = false
      emit('failed', '模型没能打开，请重试或下载文件。')
    }
  }
}

onMounted(() => {
  if (!canvas.value || !host.value)
    return
  try {
    renderer = new THREE.WebGLRenderer({ canvas: canvas.value, antialias: true, alpha: true })
  }
  catch {
    emit('failed', '这台设备无法启动 3D 显示，请检查显卡加速。')
    return
  }
  renderer.setPixelRatio(Math.min(2, window.devicePixelRatio))
  renderer.outputColorSpace = THREE.SRGBColorSpace
  renderer.toneMapping = THREE.ACESFilmicToneMapping
  renderer.toneMappingExposure = 1.15
  scene.add(new THREE.HemisphereLight(0xfffbf7, 0xb5caf4, 1.85))
  const key = new THREE.DirectionalLight(0xfffcf4, 2.25)
  key.position.set(-3, 5, 4)
  const rim = new THREE.DirectionalLight(0xc5e6ff, 2.6)
  rim.position.set(2, 3, -4)
  scene.add(key, rim)
  lens.position.set(0, 0.055, 1).normalize().multiplyScalar(distance)
  controls = new OrbitControls(lens, canvas.value)
  controls.enablePan = false
  controls.enableDamping = true
  controls.autoRotateSpeed = 2.6
  controls.addEventListener('change', invalidate)
  controls.addEventListener('start', () => { rotating.value = false })
  observer = new ResizeObserver(resize)
  observer.observe(host.value)
  void load()
})
watch(() => props.modelUrl, load)
watch([mode, rotating], invalidate)
onBeforeUnmount(() => {
  sequence++
  observer?.disconnect()
  controls?.dispose()
  cancelAnimationFrame(frame)
  if (group)
    dispose(group)
  clay.dispose()
  wire.dispose()
  clock.dispose()
  draco.dispose()
  renderer?.dispose()
  renderer = undefined
})
</script>

<template>
  <div ref="host" class="viewer">
    <div class="floor" />
    <canvas ref="canvas" aria-label="3D 模型，拖动旋转，滚动缩放" />
    <div v-if="busy" class="busy" role="status">{{ draft ? '正在打开草模…' : '正在加载模型…' }}</div>
    <div class="view-tools">
      <button title="放大" aria-label="放大" @click="zoom(.8)"><i class="i-ph:plus-bold" /></button>
      <button title="缩小" aria-label="缩小" @click="zoom(1.25)"><i class="i-ph:minus-bold" /></button>
      <button title="回到正面" aria-label="回到正面" @click="reset"><i class="i-ph:corners-out-bold" /></button>
      <button :title="rotating ? '暂停旋转' : '自动旋转'" :aria-pressed="rotating" @click="rotating = !rotating">
        <i :class="rotating ? 'i-ph:pause-fill' : 'i-ph:arrows-clockwise-bold'" />
      </button>
    </div>
    <div v-if="!demo && !draft" class="shaders">
      <button v-for="name in states" :key="name" :aria-pressed="mode === name" @click="mode = name">{{ name }}</button>
    </div>
  </div>
</template>

<style scoped>
.viewer { position:relative; width:100%; height:100%; min-height:0; overflow:hidden }
canvas { width:100%; height:100%; display:block; position:relative; cursor:grab; touch-action:none }
canvas:active { cursor:grabbing }
.floor { position:absolute; left:50%; bottom:5%; transform:translateX(-50%); width:min(48%, 42vh); height:11%; background:radial-gradient(ellipse, #689bd259, transparent 67%); pointer-events:none }
.view-tools,.shaders,.busy { display:flex; position:absolute; padding:5px; gap:3px; background:#fffffff2; color:#3e5779; box-shadow:0 5px 20px #48699c15; border:1px solid #fff; border-radius:18px }
.view-tools { top:50%; transform:translateY(-50%); right:18px; flex-direction:column }
button { display:grid; place-items:center; min-width:38px; height:38px; border-radius:13px; font-weight:600; font-size:14px }
button i { font-size:20px }
button:hover,button[aria-pressed=true] { background:#e5eeff; color:#305de5 }
.shaders,.busy { left:50%; transform:translateX(-50%); bottom:8px; white-space:nowrap }
.busy { top:8px; bottom:auto; padding:6px 14px; font-size:13px }
.shaders button { padding:0 15px; height:32px }
@media(max-width:650px),(max-height:600px){.view-tools{right:5px}.view-tools button{height:30px;min-width:30px}.shaders {bottom:2px;padding:2px}.shaders button{height:26px;padding:0 9px}}
</style>
