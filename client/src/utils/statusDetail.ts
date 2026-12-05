/**
 * 底栏「详情」展开状态：异常全部消失时自动收起。
 *
 * 底栏一旦没有受阻/待补报/死信就会整条隐藏；若展开状态不复位，下次再出现异常
 * 时会直接弹出上次的旧详情，员工看到的是过期说明。规则单独放这里，App.vue 只管
 * 接线，便于在纯函数层面覆盖四路组合（正常/各异常/混在一起）。
 */
export function shouldCloseStatusDetail(
  blocked: number,
  unsynced: number,
  dead: number,
): boolean {
  return !blocked && !unsynced && !dead
}
