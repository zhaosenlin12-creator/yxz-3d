<script setup lang="ts">
import ProviderSetup from '../components/workspace/ProviderSetup.vue'
import { useRouter } from 'vue-router'

/**
 * Full-page setup, reachable from the first-run banner and from a bookmark.
 *
 * The overlay in the tabbed workspace covers the same job; this page exists so
 * the older layout (and anyone who just types a URL) can configure models too.
 * Without it a packaged build with no keys has no way in.
 */
const router = useRouter()

function close() {
  void router.push('/')
}
</script>

<template>
  <main class="flex min-h-100dvh w-full items-center justify-center bg-neutral-100 p-4 dark:bg-neutral-950">
    <ProviderSetup class="max-h-[92dvh] w-full max-w-3xl" @close="close" />
  </main>
</template>

<route lang="yaml">
meta:
  layout: default
</route>
