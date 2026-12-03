<script setup>

import { onMounted } from 'vue'
import { useRoute } from 'vue-router'
import AppHeader from './components/AppHeader.vue'
import AppFooter from './components/AppFooter.vue'
import ImageLightbox from './components/ImageLightbox.vue'
import ToastHost from './components/ToastHost.vue'
import { actions } from './store'

const route = useRoute()

onMounted(() => {
  actions.bootstrap()
})
</script>

<template>
  <div class="app-shell">
    <AppHeader />
    <main class="app-main">
      <RouterView v-slot="{ Component }">
        <component :is="Component" :key="route.path" />
      </RouterView>
    </main>
    <AppFooter />
    <ToastHost />
    <ImageLightbox />
  </div>
</template>

<style scoped>
.app-shell {
  min-height: 100vh;
  display: flex;
  flex-direction: column;
  background: radial-gradient(1100px 460px at 8% -12%, rgba(255, 55, 95, 0.1), transparent 62%),
    radial-gradient(900px 420px at 92% -8%, rgba(10, 132, 255, 0.075), transparent 60%), var(--bg);
  background-attachment: fixed;
}
.app-main {
  flex: 1;
  min-height: 60vh;
}
</style>
