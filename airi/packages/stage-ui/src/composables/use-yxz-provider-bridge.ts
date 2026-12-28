import type { useConsciousnessStore } from '../stores/modules/consciousness'
import type { useProvidersStore } from '../stores/providers'

import { getYXZPrintApiBase } from './use-yxz-print-preview'

/**
 * Bring the browser's chat configuration in line with the backend's.
 *
 * Two stores own two halves of the same decision:
 * - the backend reads `keys.txt` for everything it renders itself (thinking,
 *   previews, 3D, laser cards);
 * - the chat runs in the browser through AIRI's provider store, which knows
 *   nothing about `keys.txt`.
 *
 * Configure only the backend and the visitor sees "刚才没有连接成功" forever,
 * with no hint that a second place needs the same key.  This module is the one
 * bridge between the two, so saving a key in the setup screen also arms the
 * chat.
 */

/** What the setup screen knows when it saves a key. */
export interface ChatProviderInput {
  /** Catalogue id (minimax / deepseek / zhipu / ...). */
  providerId: string
  /** Base URL from the catalogue; ignored by providers with a fixed host. */
  baseUrl: string
  /** Model the catalogue marks as the default for chat. */
  model: string
  apiKey: string
}

export interface ChatProviderPatch {
  /** Provider id in AIRI's own provider store. */
  providerId: string
  config: Record<string, string>
  model: string
}

/** Providers that have a first-class implementation in the provider store. */
const NATIVE_PROVIDERS = new Set(['minimax', 'deepseek'])

/**
 * Everything else speaks the OpenAI wire format, which AIRI supports through a
 * single "openai-compatible" provider configured with a base URL.
 */
export const GENERIC_PROVIDER_ID = 'openai-compatible'

export function patchForChat(input: ChatProviderInput): ChatProviderPatch {
  const apiKey = (input.apiKey ?? '').trim()
  const model = (input.model ?? '').trim()

  if (NATIVE_PROVIDERS.has(input.providerId)) {
    const config: Record<string, string> = { apiKey }
    if (input.baseUrl)
      config.baseUrl = input.baseUrl
    return { providerId: input.providerId, config, model }
  }

  return {
    providerId: GENERIC_PROVIDER_ID,
    config: {
      baseUrl: input.baseUrl ?? '',
      apiKey,
    },
    model,
  }
}

type ProvidersStore = ReturnType<typeof useProvidersStore>
type ConsciousnessStore = ReturnType<typeof useConsciousnessStore>

export interface ApplyResult {
  ok: boolean
  /** Why it did not apply, for the caller to show instead of failing silently. */
  reason?: string
}

/**
 * Write the patch into the provider store and make it the active chat model.
 *
 * Refuses to change anything for an unknown provider id: inventing a provider
 * would produce a config nothing can read.
 */
export function applyChatProvider(
  patch: ChatProviderPatch,
  stores: { providers: ProvidersStore, consciousness: ConsciousnessStore },
): ApplyResult {
  const { providers, consciousness } = stores

  if (!providers.getProviderMetadata?.(patch.providerId)) {
    return { ok: false, reason: `前端没有 ${patch.providerId} 这个通道，对话仍需要在设置里单独配置` }
  }

  const existing = (providers.getProviderConfig?.(patch.providerId) ?? {}) as Record<string, unknown>
  const merged: Record<string, unknown> = { ...existing, ...patch.config }
  providers.providers[patch.providerId] = merged
  providers.markProviderAdded?.(patch.providerId)

  consciousness.activeProvider = patch.providerId
  if (patch.model)
    consciousness.activeModel = patch.model

  return { ok: true }
}

/** What the backend knows about the configured chat channel. */
export interface ChatRuntime {
  ready: boolean
  providerId?: string
  providerName?: string
  baseUrl?: string
  model?: string
  /** The raw key: the browser-side chat calls the provider directly. */
  apiKey?: string
  reason?: string
}

/**
 * Fetch the chat configuration the backend saved (including the raw key).
 * `/api/providers/keys` only ever returns masked hints; the browser-side chat
 * needs the key itself to call the provider directly.
 */
export async function fetchChatRuntime(base: string = getYXZPrintApiBase()): Promise<ChatRuntime | null> {
  try {
    const response = await fetch(`${base}/api/providers/chat-runtime`, { cache: 'no-store' })
    if (!response.ok)
      return null
    return await response.json() as ChatRuntime
  }
  catch {
    return null
  }
}

/**
 * Re-arm the browser-side chat from what the backend saved.
 *
 * NOTICE: the backend picks a random port on every launch and localStorage is
 * bucketed per origin, so the browser provider store starts empty after a
 * restart. Without this sync the setup screen says 「使用中」 (backend pick)
 * while the chat still says 「还没有配置对话模型」 (browser store).
 */
export async function syncChatRuntimeFromBackend(
  stores: { providers: ProvidersStore, consciousness: ConsciousnessStore },
  base: string = getYXZPrintApiBase(),
): Promise<ApplyResult & { synced: boolean }> {
  const runtime = await fetchChatRuntime(base)
  if (!runtime?.ready || !runtime.providerId || !runtime.model)
    return { ok: false, synced: false, reason: runtime?.reason ?? '后端还没有可用的对话配置' }

  const result = applyChatProvider(patchForChat({
    providerId: runtime.providerId,
    baseUrl: runtime.baseUrl ?? '',
    model: runtime.model,
    apiKey: runtime.apiKey ?? '',
  }), stores)
  return { ...result, synced: true }
}

/** True when the browser can actually send a chat message right now. */
export function hasChatProvider(stores: { providers: ProvidersStore, consciousness: ConsciousnessStore }): boolean {
  const { providers, consciousness } = stores
  const providerId = consciousness.activeProvider
  if (!providerId)
    return false
  if (!consciousness.activeModel)
    return false
  const config = (providers.getProviderConfig?.(providerId) ?? {}) as Record<string, unknown>
  const listed = (providers.persistedChatProvidersMetadata ?? []).some(meta => meta.id === providerId)
  // A provider the store counts as configured is enough; a generic
  // OpenAI-compatible one additionally needs its base URL.
  if (!listed && !config.apiKey)
    return false
  if (providerId === GENERIC_PROVIDER_ID && !config.baseUrl)
    return false
  return true
}
