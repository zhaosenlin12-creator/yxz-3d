import type { YXZModelResponse } from '../composables/use-yxz-print-preview'
import type { ChatAssistantMessage } from '../types/chat'

import { tool } from '@xsai/tool'
import { nanoid } from 'nanoid'
import { z } from 'zod'

import { buildYXZPreviewPrompt, createYXZLaserBackground, createYXZLaserCard, createYXZPreview, createYXZPreviewFromImage, hasYXZUploadedPicture, previewImageSrc } from '../composables/use-yxz-print-preview'
import { classifyYXZVisitorIntent, extractYXZRequirementSignals } from '../composables/use-yxz-guidance'
import { buildInWorkspace } from '../composables/use-yxz-build-tab'
import { useYXZWorkspaceStore } from '../stores/workspace'
import { beginPendingPreview, publishPreviewTabs, updatePendingPreview } from '../composables/use-yxz-preview-tabs'
import { useYXZRequirementMemory } from '../composables/use-yxz-requirement-memory'
import { useChatSessionStore } from '../stores/chat/session-store'
import { shortId } from '../utils/uuid'

/**
 * Decide whether a visitor message really means "go ahead and build it".
 *
 * The old pattern matched any sentence containing 可以 / 继续 / 好, so a
 * perfectly ordinary question such as "我可以继续微调的吗" started a
 * multi-minute cloud build and left the card stuck on "正在制作效果".
 * An approval now has to be either a short, unambiguous confirmation or a
 * message that explicitly talks about the 3D model.
 */
const YXZ_MODEL_KEYWORD_RE = /3\s*d|三维|模型|建模|立体|打印件/i
const YXZ_MODEL_QUESTION_RE = /[吗呢?？]|如何|怎么|为什么|多久|什么时候|是不是|好不好|行不行|要不要|会不会|难不难/
const YXZ_MODEL_STRONG_RE = /生成|制作|开始|导出|建模/
const YXZ_MODEL_NEGATION_RE = /不要|别|不用|先不|暂时不|还没想/
const YXZ_SHORT_CONFIRM_RE = /^(?:[好行嗯要]|好的|好吧|可以|行吧|没问题|确认|同意|嗯嗯|ok|okay|yes|生成吧|做吧|开始吧|就这个|就它)[。.!！,，、~～\s]*$/i

export function isYXZModelConfirmationText(text: string): boolean {
  const value = (text ?? '').trim()
  if (!value || value.length > 40)
    return false
  if (YXZ_SHORT_CONFIRM_RE.test(value))
    return true
  if (YXZ_MODEL_NEGATION_RE.test(value))
    return false
  if (!YXZ_MODEL_KEYWORD_RE.test(value))
    return false
  // An explicit action wins even with a polite tail ("可以帮我生成3D模型吗").
  if (YXZ_MODEL_STRONG_RE.test(value))
    return true
  if (YXZ_MODEL_QUESTION_RE.test(value))
    return false
  return value.includes('做')
}

function appendLaserCardCard(input: {
  sessionId: string
  svgUrl: string
  pngUrl: string
  frontUrl: string
  backUrl: string
  sizeMm: { width: number, height: number }
  backTemplate: string
  artworkSessionId?: string
  artworkImageIndex?: number
  name?: string
  description?: string
  hasArtwork: boolean
}) {
  const sessions = useChatSessionStore()
  const sessionId = sessions.activeSessionId
  if (!sessionId)
    return

  const messages = sessions.getSessionMessages(sessionId)
  const existingIndex = messages.findIndex(message => message.role === 'assistant'
    && message.yxzLaserCard?.kind === 'yxz-laser-card'
    && message.yxzLaserCard.sessionId === input.sessionId)
  const content = '激光切割卡片已生成：卡片正面是你的作品，背面是活动主视觉背景，可直接用 xTool 打开切割文件。'
  const message = {
    role: 'assistant' as const,
    content,
    slices: [{ type: 'text' as const, text: content }],
    tool_results: [],
    yxzLaserCard: {
      kind: 'yxz-laser-card' as const,
      ...input,
    },
    createdAt: Date.now(),
    id: existingIndex >= 0 ? messages[existingIndex].id : nanoid(),
  }
  if (existingIndex >= 0) {
    const next = [...messages]
    next[existingIndex] = message
    sessions.setSessionMessages(sessionId, next)
  }
  else {
    sessions.appendSessionMessage(sessionId, message)
  }
}

function appendCreationCard(input: {
  sessionId?: string
  description: string
  options: string[]
  preview: { index: number, src: string, caption: string }
  previews?: Array<{ index: number, src: string, caption: string }>
  model?: { modelUrl: string, stlUrl: string, glbUrl: string }
  status: 'preview' | 'preview-building' | 'model-building' | 'model-ready' | 'failed'
  progressMsg?: string
  errorMsg?: string
}) {
  const sessions = useChatSessionStore()
  const sessionId = sessions.activeSessionId
  if (!sessionId)
    return

  const messages = sessions.getSessionMessages(sessionId)
  // The card is identified by its backend session: the "正在出图" placeholder
  // has no picture yet, so matching on the image URL would leave the
  // placeholder behind and stack a second card under it.
  const existingIndex = messages.findIndex(message => message.role === 'assistant'
    && message.yxzCreation?.kind === 'yxz-creation'
    && (input.sessionId
      ? message.yxzCreation.sessionId === input.sessionId
      : message.yxzCreation.preview.src === input.preview.src))
  const content = input.status === 'model-ready'
    ? '3D 模型已完成，请查看方案卡片。'
    : input.status === 'failed'
      ? (input.errorMsg || '3D 模型这次没能做好，可以再试一次。')
      : input.status === 'model-building'
        ? (input.progressMsg || '正在制作 3D 模型，请耐心等待…')
        : input.status === 'preview-building'
          ? (input.progressMsg || '正在生成预览图，请稍候…')
        : '预览已生成，请查看方案卡片。'
  const message = {
    role: 'assistant' as const,
    content,
    slices: [{ type: 'text' as const, text: content }],
    tool_results: [],
    yxzCreation: {
      kind: 'yxz-creation' as const,
      sessionId: input.sessionId,
      description: input.description,
      options: input.options,
      preview: input.preview,
      previews: input.previews ?? (existingIndex >= 0
        ? (messages[existingIndex] as ChatAssistantMessage).yxzCreation?.previews
        : undefined),
      model: input.model,
      status: input.status,
      progressMsg: input.progressMsg,
      errorMsg: input.errorMsg,
    },
    createdAt: Date.now(),
    id: existingIndex >= 0 ? messages[existingIndex].id : nanoid(),
  }
  if (existingIndex >= 0) {
    const next = [...messages]
    next[existingIndex] = message
    sessions.setSessionMessages(sessionId, next)
  }
  else {
    sessions.appendSessionMessage(sessionId, message)
  }
}

/**
 * Run one 3D build and keep the chat card in sync with it.
 *
 * The card is switched to a failed state when the backend gives up, so a
 * build that dies halfway can never leave the visitor staring at a
 * "正在制作效果" card that never finishes.
 */
async function runYXZModelBuild(input: {
  sessionId?: string
  description: string
  options: string[]
  preview: { index: number, src: string, caption: string }
  imageIndex: number
  signal?: AbortSignal
}): Promise<YXZModelResponse> {
  const card = {
    sessionId: input.sessionId,
    description: input.description,
    options: input.options,
    preview: input.preview,
  }
  const active = useYXZWorkspaceStore().activeTab
  if (active?.kind === 'image' && active.sessionId === input.sessionId && active.source && active.index !== undefined) {
    card.preview = { index: active.index, src: active.source, caption: active.title }
  }
  if (!input.sessionId)
    throw new Error('缺少预览会话，无法生成 3D 模型')

  appendCreationCard({ ...card, status: 'model-building' })
  try {
    const result = await buildInWorkspace({
      picture: card.preview.src,
      sessionId: input.sessionId,
      imageIndex: card.preview.index,
      signal: input.signal,
      onProgress: progress => appendCreationCard({
        ...card,
        status: 'model-building',
        progressMsg: progress.message,
      }),
    })
    appendCreationCard({ ...card, model: result, status: 'model-ready' })
    return result
  }
  catch (error) {
    const message = error instanceof Error ? error.message : '3D 生成失败，请稍后重试'
    appendCreationCard({ ...card, status: 'failed', errorMsg: message })
    throw error
  }
}

/**
 * Deterministic confirmation path for the exhibition preset.
 *
 * Some local/compatible chat providers return a plain assistant turn instead
 * of emitting a tool call even though the user explicitly approved the
 * preview. The UI must not leave the visitor at a dead end in that case, so
 * the preset can call the same backend operation directly after validating
 * the latest preview card and confirmation text.
 */
export async function generateYXZModelFromConfirmation(sessionId: string, userText: string): Promise<{
  result: YXZModelResponse
  message: string
}> {
  const sessions = useChatSessionStore()
  const activeSessionId = sessions.activeSessionId
  if (!activeSessionId)
    throw new Error('当前没有可用的宜小智会话')

  const messages = sessions.getSessionMessages(activeSessionId)
  const card = [...messages].reverse().find((message): message is ChatAssistantMessage & { createdAt?: number } => message.role === 'assistant'
    && message.yxzCreation?.kind === 'yxz-creation'
    && message.yxzCreation.status === 'preview')
  const creation = card?.yxzCreation
  if (!creation)
    throw new Error('请先在当前对话生成预览图')

  if (!isYXZModelConfirmationText(userText))
    throw new Error('请先明确确认制作 3D 模型')
  // The caller normally supplies the active chat-session id. A tool caller
  // may instead pass the preview backend session id, so accept either while
  // always using the id stored on the validated preview card for generation.
  if (!creation.sessionId || (sessionId !== activeSessionId && sessionId !== creation.sessionId))
    throw new Error('预览会话已失效，请重新生成预览')

  const result = await runYXZModelBuild({
    sessionId: creation.sessionId,
    description: creation.description,
    options: creation.options,
    preview: creation.preview,
    imageIndex: creation.preview.index,
  })
  return {
    result,
    message: '3D 模型已完成，请查看方案卡片。',
  }
}

/**
 * Rebuild the 3D model of an existing preview card.
 *
 * Used by the "再试一次" button on a card whose build failed: the card keeps
 * the same preview, so the visitor does not have to describe the product
 * again.
 */
export async function retryYXZModelBuild(previewSrc: string): Promise<void> {
  const sessions = useChatSessionStore()
  const sessionId = sessions.activeSessionId
  if (!sessionId)
    throw new Error('当前没有可用的宜小智会话')

  const messages = sessions.getSessionMessages(sessionId)
  const card = [...messages].reverse().find((message): message is ChatAssistantMessage & { createdAt?: number } => message.role === 'assistant'
    && message.yxzCreation?.kind === 'yxz-creation'
    && message.yxzCreation.preview.src === previewSrc)
  const creation = card?.yxzCreation
  if (!creation?.sessionId)
    throw new Error('预览会话已失效，请重新生成预览')

  await runYXZModelBuild({
    sessionId: creation.sessionId,
    description: creation.description,
    options: creation.options,
    preview: creation.preview,
    imageIndex: creation.preview.index,
  })
}

export async function createYXZCreationTools() {
  return Promise.all([
    tool({
      name: 'yxz_laserCard',
      description: '宜小智专用：制作激光切割卡片（活动名片 / 作品卡 / 桌牌等平面切割物料）。\n调用顺序：先用 yxz_generatePreview 做出作品预览图 → 一次性问清姓名（必填）、身份、单位、联系方式 → 再调用本工具，并把预览返回的 sessionId 作为 previewSessionId 传入。\n卡片尺寸固定 100 × 56.25 mm 长方形，背面是带活动主题大字的宜昌主视觉，正面是访客自己的作品预览图加个人信息。\n生成后告诉访客三条路：在预览卡里下载切割 SVG、用 xTool 打开切割、或点「打开创作面板」继续编辑并产出 3D。',
      parameters: z.object({
        name: z.string().min(1).max(12).describe('卡片正面的姓名'),
        title: z.string().max(20).describe('身份/职位，可空'),
        unit: z.string().max(30).describe('学校或单位名，可空'),
        contact: z.string().max(120).describe('联系方式（电话/微信/邮箱），可空'),
        slogan: z.string().max(30).describe('卡片标语，默认“数理创未来 智慧启新程”'),
        previewSessionId: z.string().max(40).describe('作品预览会话 id（yxz_generatePreview 返回的 sessionId），作为卡片正面图；没有则留空'),
        previewImageIndex: z.number().int().min(0).max(9).describe('作品预览图序号，默认 0'),
        background: z.string().max(120).optional().describe('卡片背面的背景描述（例如“深蓝科技感，星辰与电路板”）；用户没有特别要求就留空使用默认活动背景'),
      }).strict(),
      execute: async ({ name, title, unit, contact, slogan, previewSessionId, previewImageIndex, background }, options) => {
        // The chat turn can be cancelled while this tool is running.  The
        // abort signal has to reach the request, otherwise the tool keeps the
        // whole turn alive and every later message queues up behind it.
        const abortSignal = options?.abortSignal
        const artworkSessionId = (previewSessionId ?? '').trim()
        const artworkImageIndex = previewImageIndex ?? 0
        let result: Awaited<ReturnType<typeof createYXZLaserCard>>
        try {
          let backTemplate: string | undefined
          const backgroundPrompt = (background ?? '').trim()
          if (backgroundPrompt) {
            const generated = await createYXZLaserBackground(backgroundPrompt)
            backTemplate = generated.id
          }
          result = await createYXZLaserCard({
            sessionId: artworkSessionId ? `${artworkSessionId}_card` : undefined,
            artworkSessionId: artworkSessionId || undefined,
            artworkImageIndex,
            name,
            title,
            unit,
            contact,
            slogan,
            ...(backTemplate ? { backTemplate } : {}),
            signal: abortSignal,
          })
        }
        catch (error) {
          // A failing tool must never take the whole turn down with it.
          // The model gets a structured result and can keep talking to the
          // visitor instead of the chat freezing mid-sentence.
          const reason = error instanceof Error ? error.message : '未知错误'
          return {
            status: 'laser-card-failed',
            message: `激光切割卡片这次没能生成出来（${reason}）。请告诉用户稍后可以再试一次，或者先确认作品预览图是否已经生成。`,
          }
        }
        appendLaserCardCard({
          sessionId: result.sessionId,
          svgUrl: result.svgUrl,
          pngUrl: result.pngUrl,
          frontUrl: result.frontUrl,
          backUrl: result.backUrl,
          sizeMm: result.sizeMm,
          backTemplate: result.backTemplate,
          artworkSessionId: artworkSessionId || undefined,
          artworkImageIndex,
          name,
          description: [title, unit].filter(Boolean).join(' · '),
          hasArtwork: result.hasArtwork,
        })
        return {
          status: 'laser-card-ready',
          sessionId: result.sessionId,
          pngUrl: result.pngUrl,
          svgUrl: result.svgUrl,
          message: result.hasArtwork
            ? '卡片已生成：正面是你的作品预览图，背面是活动背景。可在预览卡里下载切割 SVG、用 xTool 打开切割，或点「打开创作面板」继续编辑并产出 3D 效果。'
            : '卡片已生成：背面是活动背景，正面是姓名信息卡。可在预览卡里下载切割 SVG 或用 xTool 打开切割；也可以先让我生成作品预览图，把作品放到卡片正面。',
        }
      },
    }),
    tool({
      name: 'yxz_generatePreview',
      description: '宜小智专用：生成作品的 2D 设计稿预览图。\n什么时候用：访客已经说清“做什么”并且给了一个视觉信息（风格、配色或用途任意一个）之后，立刻调用它出图——不要让访客去点“开始创作”按钮。\n什么时候不用：访客还在补信息时不要调用；先按规则问那一个最关键的问题。\n访客说“再出一次 / 换一批 / 再看看 / 重新生成”时，沿用已经确认的需求再调一次，不要重新提问。\n一次生成 4 张备选预览，结果会自动出现在聊天卡片里，访客可以点图放大、切换查看。',
      parameters: z.object({
        description: z.string().min(3).max(500).describe('中文产品描述：做什么 + 关键造型特征。把访客已经说过的信息都写进来，不要漏掉配色和尺寸。'),
        constraints: z.array(z.string()).max(8).describe('访客已确认的风格、配色、尺寸和打印约束，逐条列出；没有就留空数组。'),
      }).strict(),
      execute: async ({ description, constraints }, options) => {
        const abortSignal = options?.abortSignal
        // The visitor's own words decide whether a preview is wanted at
        // all.  The model used to read every message as "draw it again",
        // so a "你???" after a failed preview started another long
        // generation and the visitor got a second picture they never
        // asked for.  Refusing here is the only reliable place: the
        // model can be told not to do something, but it can also be told
        // to do it and then quietly do it anyway.
        const latestUser = (() => {
          const sessions = useChatSessionStore()
          const messages = sessions.getSessionMessages(sessions.activeSessionId)
          return [...messages].reverse().find(message => message.role === 'user')
        })()
        const latestUserText = typeof latestUser?.content === 'string' ? latestUser.content : ''
        if (latestUserText) {
          const intent = classifyYXZVisitorIntent(latestUserText)
          if (intent === 'confused') {
            return {
              status: 'not-requested',
              message: '访客这一句不是要出图，是在表达困惑或不满。请先回应他，问清楚哪里不对劲，不要再出图。',
            }
          }
          // A question is a question.  "打印要多久" used to send the app
          // off drawing another picture -- the visitor asked how long
          // printing takes and got a design instead of an answer.  The
          // tool refuses, so the model can only answer.
          if (intent === 'question') {
            return {
              status: 'not-requested',
              message: '访客这一句是在提问，不是要出图。请直接回答问题，不要出图，也不要说已经出图了。',
            }
          }
        }
        const memory = useYXZRequirementMemory()
        // Keep the structured slots in sync with the free text. The prompt
        // block is rebuilt from these fields, so a slot that is only
        // mentioned in prose would otherwise be invisible to the model.
        const signals = extractYXZRequirementSignals([description, ...constraints].join(' '))
        memory.update({ description, constraints, ...signals })
        // 上传过照片时，预览要跟着那张照片走：图片是造型参考，描述是
 // 「想把它改成什么」。没有上传照片就走普通的文生图链路。
        //
        // 只有"这一轮对话里"上传的照片才算数。旧照片（上一场对话、几天前）
        // 会被当成造型参考，让本来纯文字的需求走图生图链路：更慢，而且
        // 出图根本不是用户说的那个东西。
        const activeSessionId = useChatSessionStore().activeSessionId
        const storedReference = memory.state.value?.referenceImage
        let reference = storedReference
          && (!storedReference.chatSessionId || storedReference.chatSessionId === activeSessionId)
          ? storedReference
          : undefined
        if (storedReference && !reference) {
          // The picture belongs to an earlier conversation: forget it so it
          // cannot leak into the next request either.
          memory.update({ referenceImage: null })
        }
        // The browser can still remember a picture the server has already
        // thrown away.  Generating with that stale reference makes the
        // backend render the designs inside the OLD session, so the new
        // card replaces the card of the earlier turn far up in the chat and
        // the bubble of this turn stays empty -- the visitor sees a reply
        // with nothing in it.  Drop the dead picture first and start a
        // clean session, so the new card lands right below this message.
        if (reference && !(await hasYXZUploadedPicture(reference.sessionId))) {
          reference = undefined
          memory.update({ referenceImage: null })
        }
        // The backend session id is generated here so the chat can follow the
        // image service step by step ("正在生成第 2/4 张…") instead of
        // showing a frozen bubble for a whole minute.
        // crypto.randomUUID() 只在安全上下文（https / localhost）里存在。
        // 同事从局域网 http://192.168.x.x 打开时它根本不存在，一调用整轮
        // 生成就抛 "crypto.randomUUID is not a function" 然后断掉。
        const sessionId = reference?.sessionId ?? shortId(12)
        const buildingCard = {
          sessionId,
          description,
          options: constraints,
          preview: { index: 0, src: '', caption: '产品预览' },
        }
        appendCreationCard({ ...buildingCard, status: 'preview-building' })
        // 一开始就在右栏放一个「生成中」标签，别让右边空着等 60 秒。
        const pendingId = beginPendingPreview(sessionId, '设计 1')
        try {
          const onProgress = (message: string) => {
            appendCreationCard({ ...buildingCard, status: 'preview-building', progressMsg: message })
            updatePendingPreview(sessionId, message)
            // 后端每落盘一张就发 `ready-<index>`（"第 N 张已经出来了"）。
            // 收到就把这一张先变成一个右栏标签 —— 不用等四张全好。
            const ready = /第 (\d+) 张已经出来了$/.exec(message)
            if (ready) {
              const index = Math.max(0, Number(ready[1]) - 1)
              publishPreviewTabs(sessionId, [{
                index,
                src: `/api/data/${sessionId}/previews/img_${index}.png?v=${Date.now()}`,
                caption: `方案 ${index + 1}`,
              }])
            }
          }
          const previewPrompt = reference
            ? [reference.description, description, ...constraints].filter(Boolean).join('。')
            : buildYXZPreviewPrompt(description, constraints)
          const result = reference
            ? await createYXZPreviewFromImage({
                sessionId: reference.sessionId,
                prompt: previewPrompt,
                n: 4,
                signal: abortSignal,
                onProgress,
              })
            : await createYXZPreview({
                prompt: previewPrompt,
                n: 4,
                sessionId,
                signal: abortSignal,
                onProgress,
              })
          // The picture the browser remembered is not on the server any
          // more, so the backend drew the designs from the description
          // instead.  Drop the dead reference: keeping it would send the
          // next turn down the same broken path.
          if (reference && result.referenceMissing)
            memory.update({ referenceImage: null })
          const item = result.previews[0]
          if (!item)
            throw new Error('后台没有返回预览图')
          const toCard = (it: typeof item) => ({
            index: it.index,
            src: previewImageSrc(it.path ? { ...it, b64: undefined } : it),
            caption: it.caption || '产品预览',
          })
          const preview = toCard(item)
          const previews = result.previews.map(toCard)
          const workspace = useYXZWorkspaceStore()
          if (result.sessionId !== sessionId)
            workspace.closeTab(pendingId)
          publishPreviewTabs(result.sessionId, previews)
          appendCreationCard({ sessionId: result.sessionId, description, options: constraints, preview, previews, status: 'preview' })
          // A draft from the local fallback is not the same thing as a
          // finished render, and the visitor has to be told which one
          // they are looking at.
          const draft = result.source === 'local-design'
            || result.source === 'placeholder'
            || result.source === 'sd-local'
          return {
            status: 'preview-ready',
            sessionId: result.sessionId,
            imageIndex: preview.index,
            previewUrl: preview.src,
            message: draft
              ? '预览图已在聊天中展示，但这是本地草稿（云端出图服务此刻不可用）。请如实告诉用户这是草稿、可以继续提修改意见，然后询问是否采用并生成 3D 模型。'
              : '预览图已在聊天中展示。请询问用户是否采用并生成 3D 模型。',
          }
        }
        catch (error) {
          // Never let a failed preview kill the conversation.  The visitor
          // gets a reply and a way forward instead of a dead chat turn.
          const reason = error instanceof Error ? error.message : '未知错误'
          const workspace = useYXZWorkspaceStore()
          const pending = workspace.tabs.find(t => t.id === pendingId)
          if (pending?.status === 'loading')
            workspace.updateTab(pending.id, { title: '生成未完成', status: 'failed' })
          // The placeholder card must not stay on "正在出图" forever.
          appendCreationCard({
            ...buildingCard,
            status: 'failed',
            errorMsg: `预览图这次没能生成出来：${reason}`,
          })
          return {
            status: 'preview-failed',
            // The wording matters more than it looks: the model reads this
            // string and turns it into what the visitor sees.  When it
            // said "预览图已生成" the assistant told the visitor the
            // picture was ready while the chat stayed empty.
            message: `预览图这次没能生成出来（${reason}）。请明确告诉用户这次没有出图成功，不要说已经出来或已经生成。然后自己再重试一次；如果重试仍然失败，就请用户补充一下产品细节（用途、造型、尺寸、颜色）后再试。`,
          }
        }
      },
    }),
    tool({
      name: 'yxz_generate3DModel',
      description: '宜小智专用：把访客选中的那张设计稿做成可以 3D 打印的立体模型（GLB / STL）。\n什么时候用：访客已经看到预览图，并且明确表示要做 3D（“就这个 / 可以 / 做一个 3D / 开始生成”）。\n什么时候不用：访客还没有看到预览，或者只是在对方案提修改意见——那时候应该重新调 yxz_generatePreview 出新一版。\n不要谎称没有 3D 能力，也不要自动启动打印机或替访客打开软件。',
      parameters: z.object({
        sessionId: z.string().min(1).describe('yxz_generatePreview 返回的 sessionId'),
        imageIndex: z.number().int().min(0).describe('yxz_generatePreview 返回的 imageIndex'),
      }).strict(),
      execute: async ({ sessionId, imageIndex }, options) => {
        const abortSignal = options?.abortSignal
        try {
          const sessions = useChatSessionStore()
          const messages = sessions.getSessionMessages(sessions.activeSessionId)
          const card = [...messages].reverse().find((message): message is ChatAssistantMessage & { createdAt?: number } => message.role === 'assistant'
            && message.yxzCreation?.kind === 'yxz-creation'
            && message.yxzCreation.status === 'preview'
            && message.yxzCreation.sessionId === sessionId
            && (message.yxzCreation.preview.index === imageIndex || !!message.yxzCreation.previews?.some(item => item.index === imageIndex)))
          const creation = card?.yxzCreation
          if (!creation)
            throw new Error('请先在当前对话生成并确认预览图')
          const latestUser = [...messages].reverse().find(message => message.role === 'user')
          const userText = typeof latestUser?.content === 'string' ? latestUser.content : ''
          const cardCreatedAt = card.createdAt ?? 0
          if (!latestUser || (latestUser.createdAt ?? 0) <= cardCreatedAt)
            throw new Error('请先查看预览，再回复是否制作 3D 模型')
          if (!isYXZModelConfirmationText(userText))
            throw new Error('请先让用户明确确认制作 3D 模型')
          if (!creation.sessionId || creation.sessionId !== sessionId)
            throw new Error('预览会话已失效，请重新生成预览')
          const result = await runYXZModelBuild({
            sessionId: creation.sessionId,
            description: creation.description,
            options: creation.options,
            preview: creation.preview,
            imageIndex,
            signal: abortSignal,
          })
          return {
            status: 'model-ready',
            glbUrl: result.glbUrl,
            stlUrl: result.stlUrl,
            message: '3D 模型已在聊天卡片中提供预览和下载。打印机尚未自动启动。',
          }
        }
        catch (error) {
          const reason = error instanceof Error ? error.message : '未知错误'
          return {
            status: 'model-failed',
            message: `3D 模型这次没能做出来（${reason}）。请把情况告诉用户，并说明可以稍后重试。`,
          }
        }
      },
    }),
  ])
}
