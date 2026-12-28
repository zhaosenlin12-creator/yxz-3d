/**
 * Shapes returned by `/api/providers/catalog|keys|config`.
 *
 * Kept in one place because three endpoints share the same provider vocabulary
 * and the settings screen is useless if they drift apart.
 */

export interface YXZProviderCapability {
  baseUrl: string
  models: string[]
  default: string
  modelsNote?: string
}

export interface YXZProvider {
  id: string
  name: string
  icon?: string
  homepage?: string
  status: 'integrated' | 'openai-compatible' | 'adapter-needed' | string
  statusLabel: string
  keyLabel: string
  keyPrefix?: string
  keyHelp?: string
  keyRequired?: boolean
  note?: string
  capabilityIds: string[]
  capabilities: Record<string, YXZProviderCapability>
}

export interface YXZProviderGroup {
  id: string
  name: string
  icon: string
  desc: string
}

export interface YXZProviderPreset {
  id: string
  name: string
  desc: string
  picks: Record<string, string>
  ready: boolean
  missingKeys: string[]
}

export interface YXZProviderCatalog {
  version: number
  updatedAt: string
  groups: YXZProviderGroup[]
  providers: YXZProvider[]
  presets: YXZProviderPreset[]
}

export interface YXZProviderKeyStatus {
  id: string
  name: string
  group: string
  label: string
  hint: string
  prefix: string
  count: number
  present: boolean
  masked: string
  source: string
}

export interface YXZProviderKeys {
  providers: YXZProviderKeyStatus[]
  file: string
  fileExists: boolean
  encrypted: boolean
  dpapi: boolean
  counts: { chat: number, image: number, tripo: number }
}

export interface YXZProviderResolved {
  provider: string
  providerName?: string
  status?: string
  model: string
  modelAvailable?: boolean
  baseUrl: string
  models?: string[]
  missing?: boolean
}

export interface YXZProviderConfig {
  preset: string
  picks: Record<string, { provider: string, model: string, baseUrl: string }>
  resolved: Record<string, YXZProviderResolved>
  /** 每个能力配的兜底顺序（如 image: ['aixj', 'minimax']）。 */
  chains?: Record<string, string[]>
  file: string
  presets?: YXZProviderPreset[]
  capabilities?: string[]
}
