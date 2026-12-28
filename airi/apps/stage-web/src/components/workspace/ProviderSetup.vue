<script setup lang="ts">
import type { YXZProviderCatalog, YXZProviderConfig, YXZProviderKeys } from './types'

import { getYXZPrintApiBase } from '@proj-airi/stage-ui/composables/use-yxz-print-preview'
import { syncChatRuntimeFromBackend } from '@proj-airi/stage-ui/composables/use-yxz-provider-bridge'
import { useConsciousnessStore } from '@proj-airi/stage-ui/stores/modules/consciousness'
import { useProvidersStore } from '@proj-airi/stage-ui/stores/providers'
import { computed, onMounted, ref } from 'vue'

/**
 * Model + key setup, grouped by what the model can do.
 *
 * Three rules this screen follows, learned from the old text-file setup:
 *
 * 1. nobody types a base URL unless they want to -- every field is pre-filled
 *    from the catalogue;
 * 2. a preset is a single click, and it says up front which keys are missing;
 * 3. a key is never echoed back. The backend returns a masked hint only.
 */
const emit = defineEmits<{ close: [] }>()

const base = computed(() => getYXZPrintApiBase())

// The chat runs in the browser through AIRI's own provider store, which knows
// nothing about the backend's keys.txt. Saving a key here has to arm both, or
// the visitor configures chat and still gets "刚才没有连接成功".
const providersStore = useProvidersStore()
const consciousnessStore = useConsciousnessStore()

const catalog = ref<YXZProviderCatalog | null>(null)
const keys = ref<YXZProviderKeys | null>(null)
const config = ref<YXZProviderConfig | null>(null)
const loading = ref(true)
const errorMessage = ref('')
const busy = ref('')
const drafts = ref<Record<string, string>>({})

const CHIP: Record<string, string> = {
  'integrated': 'bg-emerald-100 text-emerald-700 dark:bg-emerald-900/40 dark:text-emerald-300',
  'openai-compatible': 'bg-sky-100 text-sky-700 dark:bg-sky-900/40 dark:text-sky-300',
  'adapter-needed': 'bg-neutral-200 text-neutral-600 dark:bg-neutral-700 dark:text-neutral-300',
}

const keyByLabel = computed(() => {
  const map: Record<string, { present: boolean, masked: string }> = {}
  for (const item of keys.value?.providers ?? [])
    map[item.label.toLowerCase()] = { present: item.present, masked: item.masked }
  return map
})

/** Provider lists turned around: capability id -> providers that can do it. */
const byCapability = computed(() => {
  const result: Record<string, NonNullable<YXZProviderCatalog['providers']>[number][]> = {}
  for (const group of catalog.value?.groups ?? []) result[group.id] = []
  for (const provider of catalog.value?.providers ?? []) {
    for (const capabilityId of provider.capabilityIds ?? [])
      (result[capabilityId] ??= []).push(provider)
  }
  return result
})

const pickedProvider = computed<Record<string, string>>(() => {
  const map: Record<string, string> = {}
  for (const [capability, entry] of Object.entries(config.value?.resolved ?? {})) map[capability] = entry.provider
  return map
})

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${base.value}${path}`, {
    ...init,
    headers: { 'content-type': 'application/json', ...(init?.headers ?? {}) },
  })
  const text = await response.text()
  const data = text ? JSON.parse(text) : {}
  if (!response.ok)
    throw new Error((data as { detail?: string }).detail || `请求失败（${response.status}）`)
  return data as T
}

async function refresh() {
  loading.value = true
  errorMessage.value = ''
  try {
    const [catalogData, keysData, configData] = await Promise.all([
      request<YXZProviderCatalog>('/api/providers/catalog'),
      request<YXZProviderKeys>('/api/providers/keys'),
      request<YXZProviderConfig>('/api/providers/config'),
    ])
    catalog.value = catalogData
    keys.value = keysData
    config.value = configData
  }
  catch (error) {
    errorMessage.value = error instanceof Error ? error.message : String(error)
  }
  finally {
    loading.value = false
  }
}

async function applyPreset(presetId: string) {
  busy.value = `preset:${presetId}`
  errorMessage.value = ''
  try {
    await request('/api/providers/preset', {
      method: 'POST',
      body: JSON.stringify({ preset: presetId }),
    })
    await refresh()
  }
  catch (error) {
    errorMessage.value = error instanceof Error ? error.message : String(error)
  }
  finally {
    busy.value = ''
  }
}

async function saveKey(label: string) {
  const value = (drafts.value[label] ?? '').trim()
  if (!value) {
    errorMessage.value = '请先粘贴密钥'
    return
  }
  busy.value = `key:${label}`
  errorMessage.value = ''
  try {
    await request('/api/providers/keys', {
      method: 'POST',
      body: JSON.stringify({ entries: { [label]: value } }),
    })

    // Arm the browser-side chat as well: pick this provider for chat, then
    // sync the store from the backend (the backend has the key we just saved).
    const provider = catalog.value?.providers.find(item => (item.keyLabel || '').toLowerCase() === label.toLowerCase())
    const chat = provider?.capabilities?.chat
    if (provider && chat) {
      await pick('chat', provider.id, chat.default)
      const result = await syncChatRuntimeFromBackend(
        { providers: providersStore, consciousness: consciousnessStore },
        base.value,
      )
      if (!result.ok && result.reason)
        errorMessage.value = result.reason
    }

    drafts.value = { ...drafts.value, [label]: '' }
    await refresh()
  }
  catch (error) {
    errorMessage.value = error instanceof Error ? error.message : String(error)
  }
  finally {
    busy.value = ''
  }
}

async function pick(capability: string, providerId: string, model?: string, baseUrl?: string) {
  busy.value = `pick:${capability}:${providerId}`
  errorMessage.value = ''
  try {
    await request('/api/providers/pick', {
      method: 'POST',
      body: JSON.stringify({
        capability,
        provider: providerId,
        model: model ?? '',
        // 留空 = 用目录里的默认地址；填了就覆盖，走自建/代理地址。
        base_url: (baseUrl ?? '').trim(),
      }),
    })
    await refresh()
    if (capability === 'chat')
      await syncChatRuntimeFromBackend({ providers: providersStore, consciousness: consciousnessStore }, base.value)
  }
  catch (error) {
    errorMessage.value = error instanceof Error ? error.message : String(error)
  }
  finally {
    busy.value = ''
  }
}

/** 每一行自己的自定义地址（可选）。空 = 用目录里的默认地址。 */
const urlDrafts = ref<Record<string, string>>({})
function rowKey(groupId: string, providerId: string) {
  return `${groupId}:${providerId}`
}
function urlDraft(groupId: string, providerId: string) {
  return urlDrafts.value[rowKey(groupId, providerId)] ?? ''
}
function setUrlDraft(groupId: string, providerId: string, value: string) {
  urlDrafts.value = { ...urlDrafts.value, [rowKey(groupId, providerId)]: value }
}

/** 出图通道的兜底顺序：点一下加入，再点一下移除；顺序就是尝试顺序。 */
const CHAIN_PROVIDERS = ['minimax', 'yingke', 'aixj', 'jojo'] as const
const chainSaving = ref(false)
const currentChain = computed(() => config.value?.chains?.image ?? [])

function chainRank(providerId: string): number {
  const index = currentChain.value.indexOf(providerId)
  return index >= 0 ? index + 1 : 0
}

async function toggleChainProvider(providerId: string) {
  if (chainSaving.value)
    return
  const current = [...currentChain.value]
  const index = current.indexOf(providerId)
  if (index >= 0)
    current.splice(index, 1)
  else
    current.push(providerId)
  if (!current.length)
    return
  chainSaving.value = true
  try {
    await request('/api/providers/chain', {
      method: 'POST',
      body: JSON.stringify({ capability: 'image', providers: current }),
    })
    await refresh()
  }
  catch {
    // 失败就维持原状
  }
  finally {
    chainSaving.value = false
  }
}

/** 把当前的 key + 选择存成一个自己的预设，下次一键套用。 */
const customPresetName = ref('')
async function saveAsPreset() {
  const name = customPresetName.value.trim()
  if (!name) {
    errorMessage.value = '给预设起个名字'
    return
  }
  busy.value = 'save-preset'
  errorMessage.value = ''
  try {
    await request('/api/providers/preset/save', {
      method: 'POST',
      body: JSON.stringify({ name }),
    })
    customPresetName.value = ''
    await refresh()
  }
  catch (error) {
    errorMessage.value = error instanceof Error ? error.message : String(error)
  }
  finally {
    busy.value = ''
  }
}

function needsKey(provider: NonNullable<YXZProviderCatalog['providers']>[number]): boolean {
  const label = (provider.keyLabel || '').toLowerCase()
  if (!label)
    return false
  return !keyByLabel.value[label]?.present
}

function draftKey(label: string) {
  return drafts.value[label] ?? ''
}

function setDraft(label: string, value: string) {
  drafts.value = { ...drafts.value, [label]: value }
}

onMounted(refresh)
</script>

<template>
  <section
    class="min-h-0 flex flex-1 flex-col overflow-hidden rounded-2xl bg-white/85 shadow-xl backdrop-blur dark:bg-neutral-900/85"
    aria-label="模型与密钥"
  >
    <header class="flex shrink-0 items-center justify-between border-b border-neutral-200/60 px-4 py-2.5 dark:border-neutral-800/60">
      <div class="min-w-0">
        <h2 class="text-sm text-neutral-900 font-semibold dark:text-neutral-50">
          模型与密钥
        </h2>
        <p class="truncate text-xs text-neutral-500 dark:text-neutral-400">
          免费能力（配音 / 语音输入）已经内置，不配置也能用
        </p>
      </div>
      <button
        type="button"
        class="rounded-lg px-2 py-1 text-xs text-neutral-500 hover:bg-neutral-100 dark:hover:bg-neutral-800"
        @click="emit('close')"
      >
        关闭
      </button>
    </header>

    <div class="min-h-0 flex-1 overflow-y-auto px-4 py-3">
      <p v-if="loading" class="text-sm text-neutral-500">
        正在读取配置…
      </p>
      <p v-else-if="errorMessage" class="rounded-lg bg-rose-50 px-3 py-2 text-sm text-rose-700 dark:bg-rose-950/40 dark:text-rose-300" role="alert">
        {{ errorMessage }}
      </p>

      <template v-if="catalog">
        <!-- Recommended setups: one click, and it says what is still missing. -->
        <section class="mb-4">
          <h3 class="mb-1.5 text-xs text-neutral-500 font-medium dark:text-neutral-400">
            推荐配置（一键应用）
          </h3>
          <div class="grid gap-2 sm:grid-cols-3">
            <button
              v-for="preset in config?.presets ?? catalog.presets"
              :key="preset.id"
              type="button"
              :disabled="busy === `preset:${preset.id}`"
              :class="[
                'rounded-xl border p-2.5 text-left transition',
                config?.preset === preset.id
                  ? 'border-primary-500 bg-primary-50/60 dark:bg-primary-950/30'
                  : 'border-neutral-200 hover:border-primary-300 dark:border-neutral-700',
              ]"
              @click="applyPreset(preset.id)"
            >
              <div class="flex items-center gap-1">
                <span class="text-xs text-neutral-800 font-medium dark:text-neutral-100">{{ preset.name }}</span>
                <span
                  v-if="preset.ready"
                  class="rounded bg-emerald-100 px-1 text-[10px] text-emerald-700 dark:bg-emerald-900/40 dark:text-emerald-300"
                >可运行</span>
              </div>
              <p class="mt-1 text-[11px] text-neutral-500 leading-relaxed dark:text-neutral-400">
                {{ preset.desc }}
              </p>
              <p v-if="preset.missingKeys.length" class="mt-1 text-[10px] text-amber-600 dark:text-amber-400">
                还缺：{{ preset.missingKeys.join('、') }}
              </p>
            </button>
          </div>

          <!-- 把当前这套 key + 选择存成自己的预设，下次一键套用 -->
          <div class="mt-2 flex flex-wrap items-center gap-1.5">
            <input
              v-model="customPresetName"
              placeholder="给这套配置起个名字（保存为我的预设）"
              class="min-w-40 flex-1 border border-neutral-200 rounded-lg bg-white px-2 py-1 text-[11px] outline-none dark:border-neutral-700 focus:border-primary-400 dark:bg-neutral-900"
            >
            <button
              type="button"
              class="rounded-lg bg-neutral-900 px-2.5 py-1 text-[11px] text-white dark:bg-neutral-100 dark:text-neutral-900 disabled:opacity-50"
              :disabled="busy === 'save-preset'"
              @click="saveAsPreset"
            >
              保存为我的预设
            </button>
          </div>
        </section>

        <!-- One block per capability: the visitor only chooses here. -->
        <section v-for="group in catalog.groups" :key="group.id" class="mb-4">
          <h3 class="mb-1 flex items-baseline gap-2">
            <span class="text-xs text-neutral-800 font-medium dark:text-neutral-100">{{ group.name }}</span>
            <span class="truncate text-[11px] text-neutral-500 dark:text-neutral-400">{{ group.desc }}</span>
          </h3>

          <div class="space-y-1.5">
            <article
              v-for="provider in byCapability[group.id] ?? []"
              :key="`${group.id}:${provider.id}`"
              :class="[
                'rounded-xl border px-2.5 py-2 transition',
                pickedProvider[group.id] === provider.id
                  ? 'border-primary-500/70 bg-primary-50/40 dark:bg-primary-950/20'
                  : 'border-neutral-200/70 dark:border-neutral-800',
              ]"
            >
              <div class="flex flex-wrap items-center gap-1.5">
                <span class="text-xs text-neutral-800 font-medium dark:text-neutral-100">{{ provider.name }}</span>
                <span :class="['rounded px-1 py-0.5 text-[10px]', CHIP[provider.status] ?? '']">
                  {{ provider.statusLabel }}
                </span>
                <span
                  v-if="pickedProvider[group.id] === provider.id"
                  class="rounded bg-primary-500 px-1 py-0.5 text-[10px] text-white"
                >使用中</span>
                <span class="ml-auto text-[10px] text-neutral-400">
                  {{ provider.capabilities[group.id]?.default }}
                </span>
              </div>

              <div class="mt-1.5 flex flex-wrap items-center gap-1.5">
                <!-- key input: saved value is masked, but the input stays so a key can be
                     replaced/updated later (saving overwrites the old one) -->
                <template v-if="provider.keyLabel">
                  <span
                    v-if="keyByLabel[provider.keyLabel.toLowerCase()]?.present"
                    class="rounded bg-neutral-100 px-1.5 py-0.5 text-[10px] text-neutral-600 dark:bg-neutral-800 dark:text-neutral-300"
                  >已配置 {{ keyByLabel[provider.keyLabel.toLowerCase()]?.masked }}</span>
                  <input
                    :value="draftKey(provider.keyLabel)"
                    :placeholder="keyByLabel[provider.keyLabel.toLowerCase()]?.present
                      ? `输入新的 ${provider.keyLabel} 覆盖旧密钥`
                      : `粘贴 ${provider.keyLabel}${provider.keyPrefix ? `（${provider.keyPrefix}…）` : ''}`"
                    class="min-w-40 flex-1 border border-neutral-200 rounded-lg bg-white px-2 py-1 text-[11px] outline-none dark:border-neutral-700 focus:border-primary-400 dark:bg-neutral-900"
                    @input="setDraft(provider.keyLabel, ($event.target as HTMLInputElement).value)"
                  >
                  <button
                    type="button"
                    class="rounded-lg bg-neutral-900 px-2 py-1 text-[11px] text-white dark:bg-neutral-100 dark:text-neutral-900 disabled:opacity-50"
                    :disabled="busy === `key:${provider.keyLabel}`"
                    @click="saveKey(provider.keyLabel)"
                  >
                    {{ keyByLabel[provider.keyLabel.toLowerCase()]?.present ? '更新' : '保存' }}
                  </button>
                </template>
                <span v-else class="text-[10px] text-emerald-600 dark:text-emerald-400">
                  无需密钥
                </span>

                <select
                  v-if="(provider.capabilities[group.id]?.models?.length ?? 0) > 1"
                  class="border border-neutral-200 rounded-lg bg-white px-1.5 py-1 text-[11px] dark:border-neutral-700 dark:bg-neutral-900"
                  :value="config?.resolved?.[group.id]?.provider === provider.id ? config?.resolved?.[group.id]?.model : provider.capabilities[group.id]?.default"
                  @change="pick(group.id, provider.id, ($event.target as HTMLSelectElement).value)"
                >
                  <option v-for="model in provider.capabilities[group.id]?.models ?? []" :key="model" :value="model">
                    {{ model }}
                  </option>
                </select>

                <button
                  type="button"
                  :class="[
                    'ml-auto rounded-lg px-2 py-1 text-[11px] transition',
                    pickedProvider[group.id] === provider.id
                      ? 'bg-primary-100 text-primary-700 dark:bg-primary-900/40 dark:text-primary-300'
                      : 'bg-neutral-100 text-neutral-700 hover:bg-neutral-200 dark:bg-neutral-800 dark:text-neutral-200',
                  ]"
                  :disabled="busy === `pick:${group.id}:${provider.id}` || (needsKey(provider) && provider.status !== 'integrated')"
                  @click="pick(group.id, provider.id, config?.resolved?.[group.id]?.provider === provider.id ? config?.resolved?.[group.id]?.model : undefined, urlDraft(group.id, provider.id))"
                >
                  {{ pickedProvider[group.id] === provider.id ? '已选择' : '使用' }}
                </button>
              </div>

              <!-- 自定义 URL（可选）：自建/代理地址，留空就用默认 -->
              <div class="mt-1.5 flex items-center gap-1.5">
                <span class="shrink-0 text-[10px] text-neutral-400">地址</span>
                <input
                  :value="urlDraft(group.id, provider.id)"
                  :placeholder="provider.capabilities[group.id]?.baseUrl || '自定义 URL（可留空）'"
                  class="min-w-0 flex-1 border border-neutral-200 rounded-lg bg-white px-2 py-1 text-[10px] outline-none dark:border-neutral-700 focus:border-primary-400 dark:bg-neutral-900"
                  @input="setUrlDraft(group.id, provider.id, ($event.target as HTMLInputElement).value)"
                >
              </div>

              <p v-if="provider.keyHelp" class="mt-1 text-[10px] text-neutral-400 leading-snug">
                {{ provider.keyHelp }}
              </p>
            </article>
          </div>

          <!-- 出图兜底顺序：主通道失败自动换下一家 -->
          <div v-if="group.id === 'image'" class="mt-2 flex flex-wrap items-center gap-1.5">
            <span class="text-[11px] text-neutral-500 dark:text-neutral-400">兜底顺序：</span>
            <button
              v-for="name in CHAIN_PROVIDERS"
              :key="name"
              type="button"
              :disabled="chainSaving"
              :class="[
                'border rounded-full px-2 py-0.5 text-[11px] transition',
                chainRank(name)
                  ? 'border-primary-500 bg-primary-100/70 text-primary-700 dark:bg-primary-900/40 dark:text-primary-300'
                  : 'border-neutral-200 text-neutral-500 hover:border-primary-300 dark:border-neutral-700',
              ]"
              :title="chainRank(name) ? `第 ${chainRank(name)} 顺位` : '点一下加入兜底链'"
              @click="toggleChainProvider(name)"
            >
              {{ chainRank(name) ? `${chainRank(name)}. ` : '' }}{{ name }}
            </button>
            <span class="text-[10px] text-neutral-400">主通道失败会自动试下一家</span>
          </div>
        </section>
      </template>
    </div>

    <footer class="flex shrink-0 items-center justify-between border-t border-neutral-200/60 px-4 py-2 text-[11px] text-neutral-400 dark:border-neutral-800/60">
      <span>密钥只保存在本机后端，界面只显示掩码</span>
      <span v-if="keys?.file" class="truncate">{{ keys.file }}</span>
    </footer>
  </section>
</template>
