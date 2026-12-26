/**
 * 错误原文 → 「一句中文摘要 + 完整原文」两层
 *
 * 后端和 PS 侧抛上来的错误是给排障看的，不是给员工看的：
 *   Photoshop 模板被占用，请关闭已打开的文档后重试；错误码 -2147221008
 *   PS COM error 0x80004005
 * 前者员工能读懂但要在一行里读到底，后者根本读不懂。列表行 / 结果条只有一行的
 * 位置，所以这里把它拆成两层：
 *   - summary：剥掉错误码、把英文技术词换成说法后的一句人话，直接上屏；
 *   - detail：原封不动的原文，挂 title、进展开区、进「复制错误详情」。
 * 拆解的规则必须稳定可测，不要在这里做"智能归纳"——摘要写错比原文更难排查。
 */

export interface ErrorText {
  /** 一行中文摘要，直接画在记录行 / 结果条上 */
  summary: string
  /** 原文：含错误码、路径、英文，供排障复制 */
  detail: string
}

/** 错误码形态：HRESULT 负数、0x 十六进制、纯数字长串。都对员工没有信息量 */
const TECH_CODE = /(?<![\w.-])(?:0x[0-9a-f]{6,8}|-\d{6,}|\d{6,})(?![\w.])/gi

/**
 * 英文技术词 → 业务用户能对上的说法。
 * 顺序有意义：先匹配更长的组合，否则 "PS COM error" 会只剩半句中文。
 * 最后一条处理"代码被剥掉后剩下的空括号"：`COM 错误 (代码: -2147352567)`
 * 剥完数字会变成 `(代码: )`，留着它摘要就成了半句残句。
 *
 * 连接层单列一组：这类错误要告诉员工"去查地址和网络"，
 * 而不是笼统的"生成失败"——它有明确的动作指向，不能被兜底盖掉。
 */
const TECH_PHRASES: [RegExp, string][] = [
  [/\bPS\s+COM\s+error\b/gi, 'Photoshop 通讯异常'],
  [/\bCOM\s+error\b|\bcom_error\b|COM\s*错误/g, 'Photoshop 通讯异常'],
  // 连接层：传输根本没建立起来，一律指向"查地址与网络"。
  //
  // 这一条特意吃掉**整行**（`^.*?….*$`）而不是只换掉关键词：网络错误的整行
  // 都是 `connect ECONNREFUSED 127.0.0.1:8765`、`TypeError: Failed to fetch`
  // 这种形状，关键词前后全是英文残渣。只换关键词会得到
  // “connect 连不上服务器… when attempting to fetch resource”这种怪句子——
  // 中文夹英文，比原文还难读。整行换成一句完整结论，干净。
  //
  // 超时（timeout / timed out / ETIMEDOUT）归在同一层：对员工而言
  // “连不上”和“连上了没回”的下一步动作都是查地址与网络，分两句反而要他们猜。
  [
    /^.*?(?:\bFailed to fetch\b|\bNetworkError\b|\bfetch failed\b|Network request failed|\bERR_NETWORK\b|\bECONNREFUSED\b|\bECONNRESET\b|\bENOTFOUND\b|\bETIMEDOUT\b|\bEAI_AGAIN\b|\btimed?\s*out\b|\btimeout\b).*$/gim,
    '连不上服务器，请检查服务地址与网络',
  ],
  [/\bNotFoundError\b|\bFileNotFoundError\b|No such file or directory/gi, '找不到文件'],
  [/permission denied|Access is denied/gi, '没有权限访问'],
  [/\bout of memory\b/gi, '内存不足'],
  [/\bHRESULT\b/gi, '错误码'],
  [/[（(]\s*(?:代码|错误码|code|HRESULT)\s*[:：]?\s*[）)]/gi, ''],
]

/** 连兜底都无话可说时的最后一招：给一个能照做的动作 */
const FALLBACK_SUMMARY = '生成失败，请重试。反复失败请把错误详情发给主管'

/** 仅剩标点/括号的残句（如上面第二条规则清空后的 `( )`） */
const EMPTY_PAREN = /[（(][\s，,：:、;；\-]*[）)]/g
/** 句尾悬空的连接标点：剥错误码后常剩下“,：）”这类尾巴 */
const TRAILING_PUNCT = /[\s，,：:、；;]+$/g

/**
 * 补传受阻是 `HTTP {status}: {message}` 这种格式（侧车 queue_flush.py / reporter.py 拼的）。
 * 数字 401 不会被 TECH_CODE 剥（只剥 6 位以上），`Unauthorized` 也不含中文，
 * 整句会被兜底规则盖成“生成失败，请重试”——一字不对、事就办错：员工会一直重试，
 * 而真正该做的是去改 API Key。
 *
 * 5xx 用 `[^\n]*` 连尾巴一起吃掉：`HTTP 500: Internal Server Error` 里的
 * `Internal Server Error` 是服务端内部细节，对员工零信息量，留在摘要里只是噪音；
 * 原文在 detail 里一个字不少。4xx 保留精确的可选尾词，避免误吃后面的中文建议。
 */
const HTTP_STATUS: [RegExp, string][] = [
  [/HTTP\s*401\b(?:\s*:?\s*Unauthorized)?/gi, '连接密钥无效'],
  [/HTTP\s*403\b(?:\s*:?\s*Forbidden)?/gi, '此连接密钥没有录入权限'],
  [/HTTP\s*404\b(?:\s*:?\s*Not Found)?/gi, '服务器地址不对（找不到接口）'],
  [/HTTP\s*429\b(?:\s*:?\s*Too Many Requests)?/gi, '请求太频繁，稍后自动重试'],
  [/HTTP\s*413[^\n]*/gi, '图片太大，超出服务器上传上限'],
  [/HTTP\s*400[^\n]*/gi, '请求被服务器退回，请联系管理员'],
  [/HTTP\s*5\d{2}[^\n]*/gi, '服务器内部错误，请联系管理员'],
]

function hasChinese(text: string): boolean {
  return /[\u4e00-\u9fa5]/.test(text)
}

/** 摘要改用原文首段时的长度上限：再长也会被单行的省略号吃掉 */
const SNIPPET_MAX = 60
/** 只要出现汉字/拉丁字母/数字，就算“有信息量”；否则整段只剩标点符号 */
const MEANINGFUL = /[\u4e00-\u9fa5A-Za-z0-9]/

/**
 * 从原文里截一段可放进单行的文字，作为"翻译不出来时"的摘要。
 *
 * 只取首段：错误码、目标路径、堆栈都在后面的分句里，不该挤进一行；
 * 需要它们时展开看原文，一个字都不少。
 * 只剩标点（`---`、`···`、`（）`）时返回空串，让调用方落到真正的兜底——
 * 把一串破折号当摘要，看起来像"有信息"，实际比空话更让人困惑。
 */
function detailSnippet(detail: string): string {
  let s = (detail.split(/[。；;\n]/)[0] ?? '').trim()
  if (!s) s = detail
  s = s.replace(/\s+/g, ' ').trim()
  if (!MEANINGFUL.test(s)) return ''
  if (s.length > SNIPPET_MAX) s = `${s.slice(0, SNIPPET_MAX).trimEnd()}…`
  return s
}

/**
 * 拆分错误原文。
 * 只取第一句：错误码、目标路径、堆栈都在后面的分句里，不该挤进单行摘要；
 * 需要它们时展开看原文，一个字都不少。
 *
 * 先剥错误码再换英文词：`COM 错误 (代码: -2147352567)` 得先变成
 * `COM 错误 (代码: )` 才能被空括号规则收走，反过来顺序就留下了残括号。
 * 括号里的真内容（如 `请填写 API Key（向主管索取）`）完整保留。
 */
export function splitErrorText(raw: string | null | undefined): ErrorText {
  const detail = (raw ?? '').trim()
  if (!detail) return { summary: '', detail: '' }

  let summary = (detail.split(/[。；;\n]/)[0] ?? '').trim()
  summary = summary.replace(TECH_CODE, '')
  for (const [re, zh] of HTTP_STATUS) summary = summary.replace(re, zh)
  for (const [re, zh] of TECH_PHRASES) summary = summary.replace(re, zh)
  summary = summary.replace(EMPTY_PAREN, '')
  summary = summary.replace(TRAILING_PUNCT, '').trim()
  summary = summary.replace(/[\s，,：:、]{2,}/g, ' ').trim()

  if (!summary || !hasChinese(summary)) {
    // 摘要要落到兜底时，宁可上原文首段也不上"生成失败，请重试"：
    // 后者对员工和排查都是零信息，而原文首段（`HTTP 502: Bad Gateway`、
    // 某个库的异常名）至少能对上日志。原文仍完整留在 detail 里。
    summary = detailSnippet(detail) || FALLBACK_SUMMARY
  }
  return { summary, detail }
}

/**
 * toast 用的一段文字。
 * toast 是全局唯一能同时放两行的位置（.toast.error 会自动换行、可选中），
 * 所以摘要做第 1 行，原文作为「原始错误：…」第 2 行落下去——
 * 既不让员工先读懂一串 HRESULT，又保证报障时原文没丢。
 * 摘要本身就等于原文（例如“请填写你的姓名”）时不重复抄一遍。
 */
export function errorToastText(raw: string | null | undefined): string {
  const { summary, detail } = splitErrorText(raw)
  return summary === detail ? summary : `${summary}\n原始错误：${detail}`
}