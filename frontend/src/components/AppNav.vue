<script setup>
defineEmits(['logout'])

const links = [
  { to: '/', label: '复习' },
  { to: '/quiz', label: '刷题' },
  { to: '/simulation', label: '模拟' },
  { to: '/wrong', label: '错题本' },
  { to: '/manage', label: '管理' },
]
</script>

<template>
  <header class="topbar">
    <router-link class="brand" to="/" aria-label="ExamReview 首页">
      <span class="brand-mark" aria-hidden="true">ER</span>
      <h1>ExamReview</h1>
    </router-link>
    <nav class="nav-links" aria-label="主导航">
      <router-link v-for="link in links" :key="link.to" :to="link.to" class="nav-link" active-class="active">
        {{ link.label }}
      </router-link>
    </nav>
    <div class="nav-side">
      <span class="version-tag">v0.6</span>
      <button class="quiet-button" @click="$emit('logout')">退出</button>
    </div>
  </header>
</template>
