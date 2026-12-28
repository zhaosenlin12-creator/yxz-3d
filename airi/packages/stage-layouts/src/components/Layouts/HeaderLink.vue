<script setup lang="ts">
import { yxzCharacter } from '@proj-airi/stage-ui/assets/yxz'
import { RouterLink } from 'vue-router'

/**
 * 左上角的品牌标识。
 *
 * 原来用的是 AIRI 的 logo —— 用户一眼就认出「这不是宜小智」。
 * 现在换成宜小智本人的形象（本来就是透明 PNG），文字用白色配蓝底。
 */
const mark = yxzCharacter.poses.frontWave.image
</script>

<template>
  <RouterLink
    to="/"
    class="w-max flex items-center gap-2 px-2 text-nowrap outline-none"
  >
    <img
      :src="mark"
      alt="宜小智"
      class="h-9 w-9 object-contain drop-shadow-[0_2px_8px_rgba(0,120,255,0.45)]"
    >
    <span class="text-lg text-white font-semibold tracking-wide">宜小智</span>
  </RouterLink>
</template>
