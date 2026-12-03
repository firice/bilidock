<script setup>

import { useRouter } from 'vue-router'
import AppIcon from '../components/AppIcon.vue'

const router = useRouter()
</script>

<template>
  <div class="nf page">
    <div class="nf-code">404</div>
    <p class="nf-title">页面走丢了</p>
    <p class="nf-desc">链接可能已失效，或者这个功能还没实现。</p>
    <div class="nf-actions">
      <button class="btn btn-primary" type="button" @click="router.push('/')">
        <AppIcon name="home" :size="15" />回到首页
      </button>
      <button class="btn" type="button" @click="router.back()">返回上一页</button>
    </div>
  </div>
</template>

<style scoped>
.nf {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 90px 20px;
  text-align: center;
}
.nf-code {
  font-size: 72px;
  font-weight: 800;
  background: linear-gradient(120deg, #fb7299, #00aeec);
  -webkit-background-clip: text;
  background-clip: text;
  color: transparent;
}
.nf-title {
  margin: 0;
  font-size: 18px;
  font-weight: 600;
}
.nf-desc {
  margin: 0;
  color: var(--text-weak);
  font-size: 13px;
}
.nf-actions {
  display: flex;
  gap: 10px;
  margin-top: 12px;
}
</style>
