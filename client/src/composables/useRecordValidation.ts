import { computed, type Ref } from 'vue'
import type { ClientConfig, TemplateItem } from '../api/sidecar'

export type FormProps = {
  config: ClientConfig | null
  templates: TemplateItem[]
  partners: string[]
  ready: boolean
  /** 还差的配置项短词（姓名），印在主按钮上 */
  missing?: string[]
  /** 同一批项的完整说法，挂在按钮 title 上（按钮里放不下整句） */
  missingDetail?: string
  /** 模板列表是否已拉取过：没拉过时不能把"空"当成"没有模板" */
  templatesLoaded?: boolean
  templateError?: string
  comUnavailable?: boolean
}

export const AUTHOR_MAX = 50
export const TITLE_MAX = 100

export function useRecordValidation(props: FormProps, templateId: Ref<string>, author: Ref<string>,
  title: Ref<string>, partner: Ref<string>, busy: Ref<boolean>, canCancel: Ref<boolean>, templateMissing: Ref<boolean>) {
  const shown = computed(() => props.templates.filter(
    t => t.show !== false && (t.journal === undefined || !!t.journal),
  ))
  const selectedTemplate = computed(() => shown.value.find(t => t.id === templateId.value))
  const selectedTemplateExists = computed(() => !!selectedTemplate.value)
  const lengthError = computed(() => {
    if (author.value.length > AUTHOR_MAX) return `作者最多 ${AUTHOR_MAX} 字`
    if (title.value.length > TITLE_MAX) return `标题最多 ${TITLE_MAX} 字`
    if (partner.value.trim().length > 100) return '合作代理最多 100 字'
    return ''
  })

  const canSubmit = computed(
    () =>
      !busy.value &&
      props.ready &&
      !props.comUnavailable && !props.templateError && !lengthError.value &&
      selectedTemplateExists.value &&
      author.value.trim().length > 0 &&
      title.value.trim().length > 0,
  )

  const needSetup = computed(() => !props.ready)

  const needTemplates = computed(
    () => props.ready && props.templatesLoaded === true && shown.value.length === 0,
  )

  const setupLabel = computed(() => {
    const list = props.missing ?? []
    return list.length ? `去配置：${list.join(' · ')}` : '去设置'
  })

  const setupHint = computed(
    () => (props.missingDetail ? `还差：${props.missingDetail}（点这里去设置）` : '去设置里补齐配置'),
  )

  /** 生成中：只有取消可点；空闲：配置没配完 -> 恒可点（点了去设置）；否则按表单是否填全 */
  const btnDisabled = computed(() =>
    busy.value
      ? !canCancel.value
      : needSetup.value || needTemplates.value
        ? false
        : !canSubmit.value,
  )

  const formHint = computed(() => {
    if (busy.value) return ''
    if (needSetup.value || needTemplates.value) return ' '
    if (props.comUnavailable) return '自动化组件不可用'
    if (props.templateError) return '请重新加载期刊'
    if (lengthError.value) return lengthError.value
    if (props.templatesLoaded === false && props.templates.length === 0) return '期刊列表加载中…'
    if (templateMissing.value) {
      return selectedTemplateExists.value
        ? '原期刊的模板已删除，已选中唯一可用期刊'
        : '原期刊的模板已删除或改名，请重新选择期刊'
    }
    if (!selectedTemplateExists.value) return '请选择期刊'
    if (!author.value.trim() && !title.value.trim()) return '请填写作者和标题'
    if (!author.value.trim()) return '请填写作者'
    if (!title.value.trim()) return '请填写标题'
    return ''
  })

  const btnTitle = computed(() =>
    busy.value
      ? ''
      : needSetup.value
        ? setupHint.value
        : needTemplates.value
          ? '还没有模板，点这里到设置导入 PSD 模板'
          : '',
  )

  return { selectedTemplate, selectedTemplateExists, lengthError, canSubmit, needSetup, needTemplates,
    setupLabel, setupHint, btnDisabled, formHint, btnTitle }
}
