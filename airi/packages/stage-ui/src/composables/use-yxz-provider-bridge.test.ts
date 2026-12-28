import { describe, expect, it, vi } from 'vitest'

import { applyChatProvider, GENERIC_PROVIDER_ID, hasChatProvider, patchForChat, syncChatRuntimeFromBackend } from './use-yxz-provider-bridge'

function fakeStores(options: { known?: string[], chatMeta?: string[], config?: Record<string, any> } = {}) {
  const known = new Set(options.known ?? ['minimax', 'deepseek', 'openai-compatible'])
  const providers = {
    providers: {} as Record<string, any>,
    getProviderMetadata: vi.fn((id: string) => (known.has(id) ? { id } : undefined)),
    getProviderConfig: vi.fn((id: string) => options.config?.[id]),
    markProviderAdded: vi.fn(),
    persistedChatProvidersMetadata: (options.chatMeta ?? []).map(id => ({ id })),
  }
  const consciousness = { activeProvider: '', activeModel: '' }
  return { providers, consciousness }
}

describe('chat provider bridge', () => {
  it('maps a native provider without touching its base URL', () => {
    const patch = patchForChat({ providerId: 'deepseek', baseUrl: 'https://api.deepseek.com/', model: 'deepseek-chat', apiKey: 'sk-1' })
    expect(patch.providerId).toBe('deepseek')
    expect(patch.config.apiKey).toBe('sk-1')
    expect(patch.model).toBe('deepseek-chat')
  })

  it('maps every other provider onto the generic OpenAI-compatible channel', () => {
    const patch = patchForChat({ providerId: 'zhipu', baseUrl: 'https://open.bigmodel.cn/api/paas/v4/', model: 'glm-4.6', apiKey: 'abc.def' })
    expect(patch.providerId).toBe(GENERIC_PROVIDER_ID)
    expect(patch.config.baseUrl).toBe('https://open.bigmodel.cn/api/paas/v4/')
    expect(patch.config.apiKey).toBe('abc.def')
  })

  it('writes the config and switches the active provider', () => {
    const stores = fakeStores()
    const result = applyChatProvider(
      patchForChat({ providerId: 'minimax', baseUrl: 'https://api.minimaxi.com/v1/', model: 'MiniMax-M3', apiKey: 'sk-cp-1' }),
      stores as any,
    )

    expect(result.ok).toBe(true)
    expect(stores.providers.providers.minimax).toMatchObject({ apiKey: 'sk-cp-1' })
    expect(stores.providers.markProviderAdded).toHaveBeenCalledWith('minimax')
    expect(stores.consciousness.activeProvider).toBe('minimax')
    expect(stores.consciousness.activeModel).toBe('MiniMax-M3')
  })

  it('refuses an unknown provider instead of inventing one', () => {
    const stores = fakeStores()
    const result = applyChatProvider(
      { providerId: 'not-a-provider', config: { apiKey: 'x' }, model: 'm' },
      stores as any,
    )

    expect(result.ok).toBe(false)
    expect(result.reason).toContain('not-a-provider')
    expect(stores.consciousness.activeProvider).toBe('')
  })

  it('keeps fields the visitor already filled in', () => {
    const stores = fakeStores({ config: { 'openai-compatible': { baseUrl: 'https://kept.example/', apiKey: 'old' } } })
    applyChatProvider(
      patchForChat({ providerId: 'zhipu', baseUrl: 'https://open.bigmodel.cn/api/paas/v4/', model: 'glm-4.6', apiKey: 'new' }),
      stores as any,
    )

    expect(stores.providers.providers['openai-compatible'].baseUrl).toBe('https://open.bigmodel.cn/api/paas/v4/')
    expect(stores.providers.providers['openai-compatible'].apiKey).toBe('new')
  })

  it('reports "no chat" before anything is configured', () => {
    expect(hasChatProvider(fakeStores() as any)).toBe(false)
  })

  it('reports "chat ready" once a provider with a key is active', () => {
    const stores = fakeStores({ chatMeta: ['minimax'], config: { minimax: { apiKey: 'sk-cp-1' } } })
    stores.consciousness.activeProvider = 'minimax'
    stores.consciousness.activeModel = 'MiniMax-M3'
    expect(hasChatProvider(stores as any)).toBe(true)
  })

  it('a generic provider without a base URL is not ready', () => {
    const stores = fakeStores({ chatMeta: ['openai-compatible'], config: { 'openai-compatible': { apiKey: 'k' } } })
    stores.consciousness.activeProvider = 'openai-compatible'
    stores.consciousness.activeModel = 'glm-4.6'
    expect(hasChatProvider(stores as any)).toBe(false)
  })
})

describe('chat runtime sync (backend -> browser store after restart)', () => {
  function jsonResponse(body: unknown) {
    return new Response(JSON.stringify(body), { status: 200, headers: { 'content-type': 'application/json' } })
  }

  it('fills the browser store from the backend saved chat config', async () => {
    const fetchMock = vi.fn(async () => jsonResponse({
      ready: true,
      providerId: 'deepseek',
      baseUrl: 'https://api.deepseek.com/',
      model: 'deepseek-chat',
      apiKey: 'sk-from-backend',
    }))
    vi.stubGlobal('fetch', fetchMock)

    const stores = fakeStores()
    const result = await syncChatRuntimeFromBackend(stores as any, 'http://127.0.0.1:5555')

    expect(result).toMatchObject({ ok: true, synced: true })
    expect(stores.providers.providers.deepseek).toMatchObject({ apiKey: 'sk-from-backend' })
    expect(stores.consciousness.activeProvider).toBe('deepseek')
    expect(stores.consciousness.activeModel).toBe('deepseek-chat')
    expect(fetchMock).toHaveBeenCalledWith(
      'http://127.0.0.1:5555/api/providers/chat-runtime',
      expect.objectContaining({ cache: 'no-store' }),
    )
    vi.unstubAllGlobals()
  })

  it('maps third-party chat providers onto the generic channel with the custom base URL', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse({
      ready: true,
      providerId: 'zhipu',
      baseUrl: 'https://open.bigmodel.cn/api/paas/v4/',
      model: 'glm-4.6',
      apiKey: 'abc.def',
    })))

    const stores = fakeStores()
    const result = await syncChatRuntimeFromBackend(stores as any, 'http://127.0.0.1:5555')

    expect(result).toMatchObject({ ok: true, synced: true })
    expect(stores.providers.providers['openai-compatible']).toMatchObject({
      baseUrl: 'https://open.bigmodel.cn/api/paas/v4/',
      apiKey: 'abc.def',
    })
    expect(stores.consciousness.activeProvider).toBe(GENERIC_PROVIDER_ID)
    vi.unstubAllGlobals()
  })

  it('leaves the store alone when the backend has no ready chat runtime', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse({ ready: false, reason: '还没有选择对话模型' })))

    const stores = fakeStores()
    const result = await syncChatRuntimeFromBackend(stores as any, 'http://127.0.0.1:5555')

    expect(result).toMatchObject({ ok: false, synced: false })
    expect(stores.consciousness.activeProvider).toBe('')
    vi.unstubAllGlobals()
  })

  it('treats a failed request as no-op instead of throwing', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => {
      throw new Error('network down')
    }))

    const stores = fakeStores()
    const result = await syncChatRuntimeFromBackend(stores as any, 'http://127.0.0.1:5555')

    expect(result).toMatchObject({ ok: false, synced: false })
    vi.unstubAllGlobals()
  })
})
