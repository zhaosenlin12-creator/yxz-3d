import type { ChatHistoryItem } from '../types/chat'

export const YXZ_PROACTIVE_INTRO_ID = 'yxz-proactive-intro'
export const YXZ_PROACTIVE_INTRO_TEXT = '嗨，我是宜小智！你想做什么？说一说、画一画，或者给我看张照片吧。'

export function createYXZProactiveIntro(createdAt = Date.now()): ChatHistoryItem {
  return {
    role: 'assistant',
    content: YXZ_PROACTIVE_INTRO_TEXT,
    slices: [{ type: 'text', text: YXZ_PROACTIVE_INTRO_TEXT }],
    tool_results: [],
    createdAt,
    id: YXZ_PROACTIVE_INTRO_ID,
  }
}

export function ensureYXZProactiveIntro(messages: ChatHistoryItem[], createdAt = Date.now()) {
  const existingIndex = messages.findIndex(message => message.id === YXZ_PROACTIVE_INTRO_ID)
  if (existingIndex >= 0) {
    const existing = messages[existingIndex]
    if (existing?.content === YXZ_PROACTIVE_INTRO_TEXT)
      return { messages, added: false }

    const refreshed = createYXZProactiveIntro(existing?.createdAt ?? createdAt)
    const next = [...messages]
    next[existingIndex] = refreshed
    return { messages: next, added: false }
  }

  return {
    messages: [...messages, createYXZProactiveIntro(createdAt)],
    added: true,
  }
}
