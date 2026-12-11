import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import StopProxyView from '@/views/StopProxyView.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    { path: '/stop-proxy', name: 'stop-proxy', component: StopProxyView },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
