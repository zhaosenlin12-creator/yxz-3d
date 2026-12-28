import { useLocalStorage } from '@vueuse/core'
import { ref } from 'vue'

/**
 * Rollout switch for the tabbed workspace (`pages/index.vue`).
 *
 * Kept as a switch, not as a compatibility layer: the overlay layout is being
 * replaced, so this file goes away together with the `v-if` branch it guards.
 *
 * NOTICE: `?ui=v2` / `?ui=v1` exist so the layout can be compared on the same
 * machine without opening DevTools -- during the rollout the two layouts are
 * judged side by side in the same browser window.
 *
 * TODO: delete this module once P4 has shipped and the old layout is gone.
 */
export const WORKSPACE_V2_STORAGE_KEY = 'ui/workspace/v2/enabled'

const enabled = typeof window === 'undefined'
  ? ref(true)
  : useLocalStorage<boolean>(WORKSPACE_V2_STORAGE_KEY, true)

if (typeof window !== 'undefined') {
  const params = new URLSearchParams(window.location.search)
  const requested = params.get('ui')
  if (requested === 'v2')
    enabled.value = true
  else if (requested === 'v1')
    enabled.value = false
}

export function useWorkspaceV2() {
  return enabled
}
