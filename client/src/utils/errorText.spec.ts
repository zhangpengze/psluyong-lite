import { describe, expect, it } from 'vitest'
import { errorToastText, splitErrorText } from './errorText'

/**
 * 摘要规则是"员工第一眼看到的那句话"，写错比原文更难排查，
 * 所以每条规则都要对着真实的后端文案锁住。
 *
 * 核心不变量（最后一个 describe 用属性式断言守住）：
 * 任何非空错误，摘要层都必须带上可诊断的信息——不允许出现
 * 「摘要只有『生成失败，请重试』而 detail 里其实有内容」。
 */
describe('splitErrorText', () => {
  it('剥掉尾部分句里的错误码，摘要只留能自救的那句', () => {
    const raw = 'Photoshop 模板被占用，请关闭已打开的文档后重试；错误码 -2147221008'
    const { summary, detail } = splitErrorText(raw)
    expect(summary).toBe('Photoshop 模板被占用，请关闭已打开的文档后重试')
    expect(summary).not.toMatch(/-\d{6,}/)
    expect(detail).toBe(raw)
  })

  it('英文技术词换成业务说法，代码整体消失', () => {
    expect(splitErrorText('PS COM error 0x80004005').summary).toBe('Photoshop 通讯异常')
    expect(splitErrorText('COM 错误 (代码: -2147352567)').summary).toBe('Photoshop 通讯异常')
  })

  it('括号里的真内容不误删：校验类文案原样保留', () => {
    const raw = '请填写 API Key（向主管索取）'
    expect(splitErrorText(raw).summary).toBe(raw)
  })

  it('空输入返回空摘要，不产生占位文案', () => {
    expect(splitErrorText('')).toEqual({ summary: '', detail: '' })
    expect(splitErrorText(null)).toEqual({ summary: '', detail: '' })
    expect(splitErrorText(undefined)).toEqual({ summary: '', detail: '' })
  })
})

/**
 * 连接层：传输没建立起来。侧车的 queue_flush / reporter 把这些英文原样抛上来，
 * 而它们对应的动作和「生成失败请重试」完全不同——要去查地址和网络。
 */
describe('连接层与超时', () => {
  it('各种 fetch / socket 失败都指向“查地址与网络”', () => {
    const want = '连不上服务器，请检查服务地址与网络'
    expect(splitErrorText('Failed to fetch').summary).toBe(want)
    expect(splitErrorText('NetworkError when attempting to fetch resource').summary).toBe(want)
    expect(splitErrorText('Network request failed').summary).toBe(want)
    expect(splitErrorText('connect ECONNREFUSED 127.0.0.1:8765').summary).toBe(want)
    expect(splitErrorText('read ECONNRESET').summary).toBe(want)
    expect(splitErrorText('getaddrinfo ENOTFOUND example.invalid').summary).toBe(want)
  })

  it('超时与“连不上”同属一层：下一步动作都是查地址与网络', () => {
    const want = '连不上服务器，请检查服务地址与网络'
    expect(splitErrorText('timeout of 10000ms exceeded').summary).toBe(want)
    expect(splitErrorText('Request timed out').summary).toBe(want)
    expect(splitErrorText('ETIMEDOUT').summary).toBe(want)
    expect(splitErrorText('connect ETIMEDOUT 10.0.0.1:443').summary).toBe(want)
  })

  it('整行替换：头部残留的 connect / Request 不该跟着摘要上台', () => {
    const headless = (raw: string) => {
      const s = splitErrorText(raw).summary
      expect(s).not.toMatch(/^[A-Za-z]+\s/)
      return s
    }
    headless('connect ECONNREFUSED 127.0.0.1:8765')
    headless('Request timed out')
    headless('read ECONNRESET')
  })
})

/**
 * 补传受阻的格式是 `HTTP {status}: {message}`（侧车 queue_flush.py / reporter.py）。
 * 数字不会被 TECH_CODE 剥掉，英文尾词也不含中文——不显式映射就会整句被兜底盖掉，
 * 员工看到"生成失败请重试"然后一直重试，而该做的是去改 Key 或等服务器恢复。
 */
describe('HTTP 状态码', () => {
  it('4xx 配置类：直接给出该动哪个设置', () => {
    expect(splitErrorText('HTTP 401: Unauthorized').summary).toBe('连接密钥无效')
    expect(splitErrorText('HTTP 403: Forbidden').summary).toBe('此连接密钥没有录入权限')
    expect(splitErrorText('HTTP 404: Not Found').summary).toBe('服务器地址不对（找不到接口）')
    expect(splitErrorText('HTTP 429: Too Many Requests').summary).toBe('请求太频繁，稍后自动重试')
    expect(splitErrorText('HTTP 400: Bad Request').summary).toBe('请求被服务器退回，请联系管理员')
    expect(splitErrorText('HTTP 413: Request Entity Too Large').summary).toBe(
      '图片太大，超出服务器上传上限',
    )
  })

  it('没有冒号和英文尾词时也能认出来', () => {
    expect(splitErrorText('HTTP 401').summary).toBe('连接密钥无效')
    expect(splitErrorText('HTTP 403').summary).toBe('此连接密钥没有录入权限')
    expect(splitErrorText('HTTP 500').summary).toBe('服务器内部错误，请联系管理员')
  })

  it('5xx 一律指向“服务器内部错误”，英文尾词不该留在摘要里', () => {
    const want = '服务器内部错误，请联系管理员'
    expect(splitErrorText('HTTP 500: Internal Server Error').summary).toBe(want)
    expect(splitErrorText('HTTP 502: Bad Gateway').summary).toBe(want)
    expect(splitErrorText('HTTP 503: Service Unavailable').summary).toBe(want)
    expect(splitErrorText('HTTP 504: Gateway Timeout').summary).toBe(want)
    // 英文尾词被吃掉，摘要里不该残留服务端内部细节
    expect(splitErrorText('HTTP 500: Internal Server Error').summary).not.toContain('Internal')
  })

  it('原文完整保留在 detail 里，一个字都没丢', () => {
    const raw = 'HTTP 502: Bad Gateway'
    expect(splitErrorText(raw).detail).toBe(raw)
  })
})

/**
 * 兜底改造：摘要要落到 FALLBACK 时，改用原文首段。
 * 这一条是用户最在意的——"翻译不出来"和"没有信息"是两件事。
 */
describe('兜底改用 detail 首段', () => {
  it('纯英文未知错误：上原文首段，不上“生成失败请重试”', () => {
    const raw = 'Unknown internal failure in worker thread 7'
    const { summary, detail } = splitErrorText(raw)
    expect(summary).toBe(raw)
    expect(summary).not.toContain('生成失败')
    expect(detail).toBe(raw)
  })

  it('只取首段：后面的路径与堆栈不挤进单行摘要', () => {
    // 分句符后是堆栈/路径，不该出现在摘要里
    const raw = 'Exception in thread main; at C:\\work\\export.py:88'
    expect(splitErrorText(raw).summary).toBe('Exception in thread main')
  })

  it('超过 60 字截断并加省略号，detail 仍是完整原文', () => {
    const long = `VeryLongUnknownErrorName${'x'.repeat(80)}`
    const { summary, detail } = splitErrorText(long)
    expect(summary.length).toBeLessThanOrEqual(61) // 60 + '…'
    expect(summary.endsWith('…')).toBe(true)
    expect(detail).toBe(long)
  })

  it('原文全是标点 / 只剩错误码时，才允许落到 FALLBACK', () => {
    // 标点串：截出来也没有任何信息量，只能用兜底
    expect(splitErrorText('---').summary).toContain('重试')
    expect(splitErrorText('···').summary).toContain('主管')
    // 纯错误码：剥完 SUMMARY 是空的，但 detail 里有码——上码，不上“生成失败”
    expect(splitErrorText('0x80004005').summary).toBe('0x80004005')
  })
})

describe('errorToastText', () => {
  it('两行：摘要 + 原文；摘要等于原文时不重复抄一遍', () => {
    expect(errorToastText('Failed to fetch')).toBe(
      '连不上服务器，请检查服务地址与网络\n原始错误：Failed to fetch',
    )
    expect(errorToastText('请填写你的姓名')).toBe('请填写你的姓名')
  })
})

/**
 * 属性式断言：不枚举具体文案，只守"有内容就必须可诊断"这条不变量。
 * 将来新增映射规则时，这条会替我们挡住"改回无信息量兜底"的回归。
 */
describe('不变量：非空错误的摘要必须可诊断', () => {
  const FALLBACK = '生成失败，请重试'
  const samples = [
    'PS COM error 0x80004005',
    'Failed to fetch',
    'HTTP 500: Internal Server Error',
    'HTTP 503: Service Unavailable',
    'timeout of 10000ms exceeded',
    'Request timed out',
    'connect ECONNREFUSED 127.0.0.1:8765',
    'SomeUnknownLibraryException: cannot proceed',
    'Photoshop 模板被占用，请关闭已打开的文档后重试；错误码 -2147221008',
    '请求被服务器退回',
    '0x80004005',
    'a',
  ]

  it.each(samples)('「%s」的摘要不是空话，且 detail 原样保留', (raw) => {
    const { summary, detail } = splitErrorText(raw)
    expect(summary).not.toBe('')
    // 唯一允许出现兜底的情况：原文本身就没有可摘的内容
    if (summary.includes(FALLBACK)) {
      // 到这里说明连原文首段都取不出来——此时 detail 只能是标点/空白
      expect(detail.replace(/[\s，,：:、；;。.\-—_（）()]/g, '')).toBe('')
    }
    expect(detail).toBe(raw.trim())
  })
})
