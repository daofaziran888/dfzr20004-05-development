import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import RelockView from '@/views/RelockView.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    // 整组改闸走专用页面，必须排在 /:moduleKey 之前。
    { path: '/relock', name: 'relock', component: RelockView },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
