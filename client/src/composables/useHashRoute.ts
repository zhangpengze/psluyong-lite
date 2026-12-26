/**
 * hash 路由（composable）
 *
 * 三个窗口，各看各的页面：主窗 #/main、记录窗 #/history、设置窗 #/settings。
 * hash 路由而不是多入口 HTML：Rust 只建窗口，页面由这里分发，
 * 共享的状态（配置/模板/主题/toast）也集中在 App 这一层。
 */

import { onMounted, onUnmounted, ref } from 'vue'

export type Route = 'main' | 'history' | 'settings' | 'success'

const ROUTES: Route[] = ['main', 'history', 'settings', 'success']

function routeFromHash(): Route {
  // 成功提示窗会把数据放在 hash 查询参数里，例如
  // #/success?name=%E6%9D%8E%E5%9B%9B&kind=synced。路由只看路径，
  // 具体数据由 SuccessNotice 读取完整 hash。
  const raw = window.location.hash.replace(/^#\/?/, '').split('?')[0]
  return (ROUTES as string[]).includes(raw) ? (raw as Route) : 'main'
}

export function useHashRoute() {
  const route = ref<Route>(routeFromHash())

  const onHashChange = () => {
    route.value = routeFromHash()
  }

  onMounted(() => window.addEventListener('hashchange', onHashChange))
  onUnmounted(() => window.removeEventListener('hashchange', onHashChange))

  return route
}
