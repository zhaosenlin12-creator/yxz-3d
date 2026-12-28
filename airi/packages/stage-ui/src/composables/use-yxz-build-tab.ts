import type { YXZModelRequest } from './use-yxz-print-preview'

import { useYXZWorkspaceStore } from '../stores/workspace'
import { createYXZCartoonModel } from './use-yxz-print-preview'

/** The job lives outside the viewer. Switching to an image never restarts a build. */
export async function buildInWorkspace(request: YXZModelRequest & { picture?: string }) {
  const store = useYXZWorkspaceStore()
  const sessionId = request.sessionId
  const key = `${sessionId}:model:0`
  if (store.tabs.some(t => t.id === key && t.status === 'loading'))
    throw new Error('这张图正在制作中，请等它完成')
  const build = {
    revision: Date.now(),
    imageIndex: request.imageIndex,
    picture: request.picture,
    relief: request.localRelief,
    message: '正在准备你的设计图…',
    percent: 0,
    draft: '',
    up: 'z',
  }
  store.openTab({ kind: 'model', sessionId, title: '制作中', status: 'loading', build: { ...build } })
  function current() {
    return store.tabs.find(t => t.id === key && t.build?.revision === build.revision)
  }
  try {
    const result = await createYXZCartoonModel({
      ...request,
      onProgress(progress) {
        if (!current())
          return
        const step = progress.step
        if (step === 'outline-ready') {
          build.draft = `/api/data/${sessionId}/draft/mesh.glb?v=${build.revision}`
          build.up = 'z'
        }
        if (step === 'relief-draft') {
          build.draft = `/api/data/${sessionId}/model_relief/draft/mesh.glb?v=${build.revision}`
          build.up = 'z'
        }
        if (step === 'preview-raw' || step === 'preview-pbr') {
          build.draft = `/api/data/${sessionId}/model/${step === 'preview-pbr' ? 'model_pbr' : 'model'}.glb?v=${build.revision}`
          build.up = 'y'
        }
        build.message = progress.message
        if (step !== 'fail' && step !== 'done')
          build.percent = Math.max(build.percent, progress.percent)
        store.updateTab(key, { build: { ...build }, badge: `${build.percent}%` })
        request.onProgress?.(progress)
      },
    })
    const relief = result.modelUrl.includes('/model_relief/')
    if (current()) {
      store.updateTab(key, {
        status: 'ready',
        title: relief ? '立体浮雕' : '3D 模型',
        badge: undefined,
        build: { ...build, relief, percent: 100, message: '制作完成' },
      })
    }
    return result
  }
  catch (error) {
    if (current()) {
      store.updateTab(key, {
        status: 'failed',
        title: '制作未完成',
        badge: undefined,
        build: { ...build, message: '这次没有做好。可以回到设计图再试，或选择本地浮雕。' },
      })
    }
    throw error
  }
}
