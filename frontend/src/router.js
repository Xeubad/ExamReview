import { createRouter, createWebHistory } from 'vue-router'

const routes = [
  { path: '/', name: 'review', component: () => import('./views/ReviewView.vue'), meta: { title: '复习' } },
  { path: '/quiz', name: 'quiz', component: () => import('./views/QuizView.vue'), meta: { title: '刷题' } },
  {
    path: '/simulation',
    name: 'simulation',
    component: () => import('./views/SimulationView.vue'),
    meta: { title: '模拟测试' },
  },
  { path: '/wrong', name: 'wrong', component: () => import('./views/WrongView.vue'), meta: { title: '错题本' } },
  { path: '/manage', name: 'manage', component: () => import('./views/ManageView.vue'), meta: { title: '管理' } },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior: () => ({ top: 0 }),
})

router.afterEach((to) => {
  document.title = to.meta.title ? `${to.meta.title} · ExamReview` : 'ExamReview'
})

export default router
