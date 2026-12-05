import { describe, expect, it } from 'vitest'
import { shouldCloseStatusDetail } from './statusDetail'

describe('底栏详情展开复位', () => {
  it('三类异常都为 0 时收起，避免下次异常弹出旧详情', () => {
    expect(shouldCloseStatusDetail(0, 0, 0)).toBe(true)
  })

  it('任一类异常仍存在时保持展开，不打断员工阅读', () => {
    expect(shouldCloseStatusDetail(2, 0, 0)).toBe(false)
    expect(shouldCloseStatusDetail(0, 1, 0)).toBe(false)
    expect(shouldCloseStatusDetail(0, 0, 3)).toBe(false)
    expect(shouldCloseStatusDetail(1, 1, 1)).toBe(false)
  })
})
