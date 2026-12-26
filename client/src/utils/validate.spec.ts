import { describe, expect, it, vi } from 'vitest'
import { isHttpUrl, isServerUrlConfigured, isWinAbsPath } from './validate'

describe('isHttpUrl', () => {
  it('http / https 开头即通过', () => {
    expect(isHttpUrl('http://192.168.1.10:8080')).toBe(true)
    expect(isHttpUrl('  https://erp.example.cn')).toBe(true)
  })

  it('缺协议或空串不通过（员工最常填错的形态）', () => {
    expect(isHttpUrl('192.168.1.10:8080')).toBe(false)
    expect(isHttpUrl('')).toBe(false)
  })

  it('只有 http 字样但不是合法协议的脏值不通过（与 sidecar 判定一致）', () => {
    expect(isHttpUrl('httpblah')).toBe(false)
    expect(isHttpUrl('http:/x')).toBe(false)
    expect(isHttpUrl('ftp://host')).toBe(false)
    expect(isHttpUrl('http://')).toBe(false)
    expect(isHttpUrl('http://bad host')).toBe(false)
    expect(isHttpUrl('http://192.168.1.10:8080/path?x=1')).toBe(true)
  })
})

describe('isServerUrlConfigured', () => {
  it('仅验收构建指定的本机地址可用', () => {
    expect(isServerUrlConfigured('http://127.0.0.1:18821')).toBe(false)
    vi.stubEnv('VITE_LOCAL_ACCEPTANCE_ORIGIN', 'http://127.0.0.1:18821')
    try {
      expect(isServerUrlConfigured('http://127.0.0.1:18821')).toBe(true)
      expect(isServerUrlConfigured('http://127.0.0.1:8080')).toBe(false)
      expect(isServerUrlConfigured('http://127.0.0.2:18821')).toBe(false)
      expect(isServerUrlConfigured('http://localhost.:18821')).toBe(false)
    } finally {
      vi.unstubAllEnvs()
    }
  })
  it('真实局域网 / 公网地址算已配置', () => {
    expect(isServerUrlConfigured('http://192.168.1.10:8080')).toBe(true)
    expect(isServerUrlConfigured('https://erp.example.cn')).toBe(true)
  })

  it('默认值 127.0.0.1 及其他 loopback 视为未配置', () => {
    expect(isServerUrlConfigured('http://127.0.0.1:8080')).toBe(false)
    expect(isServerUrlConfigured('http://localhost:8080')).toBe(false)
    expect(isServerUrlConfigured('http://[::1]:8080')).toBe(false)
    expect(isServerUrlConfigured('')).toBe(false)
  })

  it('缺协议 / 脏值不算完成（避免首次配置提示"已就绪"）', () => {
    expect(isServerUrlConfigured('192.168.1.10:8080')).toBe(false)
    expect(isServerUrlConfigured('http://')).toBe(false)
  })
})

describe('isWinAbsPath', () => {
  it('盘符开头的完整路径通过', () => {
    expect(isWinAbsPath('D:\\期刊投稿')).toBe(true)
    expect(isWinAbsPath('E:/psluyong-lite/templates')).toBe(true)
  })

  it('留空通过：留空表示用默认目录 / 自动识别', () => {
    expect(isWinAbsPath('')).toBe(true)
    expect(isWinAbsPath('   ')).toBe(true)
  })

  it('相对路径 / 纯文字不通过', () => {
    expect(isWinAbsPath('期刊投稿')).toBe(false)
    expect(isWinAbsPath('.\\output')).toBe(false)
  })
})
