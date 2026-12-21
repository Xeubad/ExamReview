<script setup>
import { computed } from 'vue'
import { isAdmin, store } from '../store.js'
import UpdateStatus from './UpdateStatus.vue'

defineEmits(['logout'])

const links = computed(() => [
  { to: '/', label: '背题' },
  { to: '/code-review', label: '代码背题' },
  { to: '/quiz', label: '刷题' },
  { to: '/simulation', label: '模拟' },
  { to: '/wrong', label: '错题本' },
  ...(isAdmin.value ? [{ to: '/manage', label: '管理' }] : []),
])
</script>

<template>
  <header class="topbar">
    <div class="brand-group">
      <router-link class="brand" to="/" aria-label="ExamReview 首页">
        <span class="brand-mark" aria-hidden="true">ER</span>
        <h1>ExamReview</h1>
      </router-link>
      <UpdateStatus />
    </div>
    <nav class="nav-links" aria-label="主导航">
      <router-link v-for="link in links" :key="link.to" :to="link.to" class="nav-link" active-class="active">
        {{ link.label }}
      </router-link>
    </nav>
    <div class="nav-side">
      <span v-if="store.user" class="user-name">{{ store.user.name }}</span>
      <button class="quiet-button" @click="$emit('logout')">退出</button>
    </div>
  </header>
</template>
