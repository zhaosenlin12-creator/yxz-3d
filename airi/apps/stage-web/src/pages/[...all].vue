<script setup lang="ts">
import { useRouter } from 'vue-router'

/**
 * Anything that is not a page lands here.
 *
 * Without it, a stale link (the old `/yxz-studio`, a bookmark, a QR code from a
 * previous event) renders an empty window because the router has no match at
 * all.  Saying so and offering the way back is the honest minimum.
 */
const router = useRouter()
</script>

<template>
  <main class="flex min-h-100dvh w-full flex-col items-center justify-center gap-3 bg-neutral-50 p-6 text-center dark:bg-neutral-950">
    <div class="i-ph:compass-tool-duotone h-12 w-12 text-neutral-300 dark:text-neutral-600" aria-hidden="true" />
    <h1 class="text-base text-neutral-800 font-medium dark:text-neutral-100">
      这个页面不存在了
    </h1>
    <p class="max-w-sm text-sm text-neutral-500 dark:text-neutral-400">
      可能是旧链接。你的设计和作品都还在，点下面的按钮回到对话就能继续。
    </p>
    <button
      type="button"
      class="rounded-xl bg-primary-500 px-4 py-2 text-sm text-white"
      @click="router.replace('/')"
    >
      回到对话
    </button>
  </main>
</template>

<route lang="yaml">
meta:
  layout: default
</route>
