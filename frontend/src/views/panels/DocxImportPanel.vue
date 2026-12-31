<script setup>
import { computed, nextTick, ref, watch } from 'vue'

import { api } from '../../api.js'
import { CHOICE_TYPES } from '../../lib/quiz.js'
import {
  ALLOWED_LANGUAGES,
  LANGUAGE_LABELS,
  MAIN_TYPES,
  TYPE_LABELS,
  getAllowedSubtypes,
  getLanguageLabel,
  getSubtypeLabel,
  normalizeLanguage,
} from '../../lib/questionTypes.js'
import { parseTableMarkdown } from '../../lib/questionMedia.js'
import {
  DEFAULT_IMPORT_CONCURRENCY,
  normalizeFileList,
  parserModeLabel,
  runConcurrentQueue,
  scopeConfidenceLabel,
} from '../../lib/batchImport.js'
import {
  buildReviewChecklistCsv,
  buildDocxPayload,
  docxRowValidationIssue,
  duplicateActionsFromPreview,
  imagePayload,
  normalizeDocxRow,
  optionsPayload,
  tablesPayload,
} from '../../lib/docxImport.js'
import { loadTaxonomy, notify, scopeReady, store } from '../../store'
import { branchLabel } from '../../lib/scope'
import StagedImage from '../../components/StagedImage.vue'
import Pagination from '../../components/Pagination.vue'

const fileInput = ref(null)
const dragging = ref(false)
const docxItems = ref([])
const activeDocId = ref(null)
const batchConfirming = ref(false)
const batchResult = ref(null)
let nextDocId = 1
const previewing = ref(false)
const confirming = ref(false)
const error = ref('')
const preview = ref(null)
const previewScope = ref(null)
const rows = ref([])
const duplicateActions = ref([])
const result = ref(null)
const previewFilter = ref('all')
const previewPage = ref(1)
const expandedRows = ref({})
const rowIssue = ref(null)
const scopeDetection = ref(null)
const analysis = ref(null)
const useAutoCreateScope = ref(false)
const docScope = ref({ year_id: null, course_id: null, branch_id: null, phase_id: null })
const PAGE_SIZE = 10

const activeDoc = computed(() => docxItems.value.find((item) => item.id === activeDocId.value) || null)
const docxBatchStats = computed(() => {
  let previewed = 0
  let ready = 0
  let confirmed = 0
  let failed = 0
  let running = 0
  for (const item of docxItems.value) {
    if (item.status === 'previewing' || item.status === 'confirming') running += 1
    else if (item.status === 'ready') { previewed += 1; ready += 1 }
    else if (item.status === 'confirmed') { previewed += 1; confirmed += 1 }
    else if (item.status === 'error') { previewed += 1; failed += 1 }
  }
  return { total: docxItems.value.length, previewed, ready, confirmed, failed, running }
})
const hasReadyDocs = computed(() => docxItems.value.some((item) => item.status === 'ready'))
const hasFailedDocs = computed(() => docxItems.value.some((item) => item.status === 'error'))

function saveActiveToDoc() {
  const item = activeDoc.value
  if (!item || !preview.value) return
  item.preview = preview.value
  item.previewScope = previewScope.value
  item.rows = rows.value
  item.duplicateActions = duplicateActions.value
  item.previewFilter = previewFilter.value
  item.previewPage = previewPage.value
  item.expandedRows = expandedRows.value
  item.rowIssue = rowIssue.value
  item.scopeDetection = scopeDetection.value
  item.analysis = analysis.value
  item.useAutoCreateScope = useAutoCreateScope.value
  item.docScope = { ...docScope.value }
}

function loadDocToActive(doc) {
  activeDocId.value = doc?.id ?? null
  if (!doc || !doc.preview) {
    preview.value = null
    previewScope.value = null
    rows.value = []
    duplicateActions.value = []
    previewFilter.value = 'all'
    previewPage.value = 1
    expandedRows.value = {}
    rowIssue.value = null
    scopeDetection.value = null
    analysis.value = null
    useAutoCreateScope.value = false
    docScope.value = { year_id: null, course_id: null, branch_id: null, phase_id: null }
    error.value = doc?.status === 'error' ? doc.error : ''
    result.value = doc?.result || null
    return
  }
  preview.value = doc.preview
  previewScope.value = doc.previewScope
  rows.value = doc.rows
  duplicateActions.value = doc.duplicateActions
  previewFilter.value = doc.previewFilter || 'all'
  previewPage.value = doc.previewPage || 1
  expandedRows.value = doc.expandedRows || {}
  rowIssue.value = doc.rowIssue || null
  scopeDetection.value = doc.scopeDetection || null
  analysis.value = doc.analysis || null
  useAutoCreateScope.value = Boolean(doc.useAutoCreateScope)
  docScope.value = doc.docScope ? { ...doc.docScope } : { year_id: null, course_id: null, branch_id: null, phase_id: null }
  error.value = ''
  result.value = doc.result || null
}

function applyDocScopeToAllRows(nextScope) {
  if (!nextScope?.year_id || !nextScope?.course_id || !nextScope?.branch_id || !nextScope?.phase_id) return
  docScope.value = { ...nextScope }
  for (const row of rows.value) {
    row.year_id = nextScope.year_id
    row.course_id = nextScope.course_id
    row.branch_id = nextScope.branch_id
    row.phase_id = nextScope.phase_id
  }
  if (activeDoc.value) {
    activeDoc.value.docScope = { ...nextScope }
    activeDoc.value.useAutoCreateScope = false
  }
  useAutoCreateScope.value = false
}

function onDocYearChange() {
  const course = coursesForYear(docScope.value.year_id)[0]
  const branch = course ? branchesForCourse(course.id)[0] : null
  const phase = branch ? phasesForBranch(branch.id)[0] : null
  applyDocScopeToAllRows({
    year_id: docScope.value.year_id,
    course_id: course?.id ?? null,
    branch_id: branch?.id ?? null,
    phase_id: phase?.id ?? null,
  })
}

function onDocCourseChange() {
  const branch = branchesForCourse(docScope.value.course_id)[0]
  const phase = branch ? phasesForBranch(branch.id)[0] : null
  applyDocScopeToAllRows({
    year_id: docScope.value.year_id,
    course_id: docScope.value.course_id,
    branch_id: branch?.id ?? null,
    phase_id: phase?.id ?? null,
  })
}

function onDocBranchChange() {
  const phase = phasesForBranch(docScope.value.branch_id)[0]
  applyDocScopeToAllRows({
    year_id: docScope.value.year_id,
    course_id: docScope.value.course_id,
    branch_id: docScope.value.branch_id,
    phase_id: phase?.id ?? null,
  })
}

function onDocPhaseChange() {
  applyDocScopeToAllRows({ ...docScope.value })
}

function switchDoc(doc) {
  if (!doc || confirming.value || batchConfirming.value) return
  saveActiveToDoc()
  loadDocToActive(doc)
}

function docStatusLabel(status) {
  if (status === 'previewing') return '解析中…'
  if (status === 'confirming') return '导入中…'
  if (status === 'ready') return '待确认'
  if (status === 'confirmed') return '已导入'
  if (status === 'error') return '失败'
  return '等待中'
}

const TYPES = MAIN_TYPES
const LETTERS = 'ABCDEFGH'
const PLACEMENTS = [
  { value: 'stem', label: '题干' },
  { value: 'option', label: '选项' },
  { value: 'answer', label: '答案' },
  { value: 'explanation', label: '解析' },
]
const TABLE_PLACEMENTS = PLACEMENTS.filter((item) => item.value !== 'option')
const PLACEMENT_LABELS = Object.fromEntries(PLACEMENTS.map((item) => [item.value, item.label]))

const duplicateMap = computed(() => {
  const groups = new Map()
  for (const item of duplicateActions.value) {
    if (!groups.has(item.index)) groups.set(item.index, [])
    groups.get(item.index).push(item)
  }
  return groups
})
const newRows = computed(() => rows.value.filter((row) => !duplicateMap.value.has(row.index)))
const includedNewRows = computed(() => newRows.value.filter((row) => row.include))
const activeDuplicateActions = computed(() => duplicateActions.value.filter((item) => item.action !== 'skip'))
const filters = computed(() => [
  { value: 'all', label: '全部', count: rows.value.length },
  { value: 'new', label: '新题', count: newRows.value.length },
  { value: 'duplicate', label: '重复题', count: rows.value.filter((row) => duplicateMap.value.has(row.index)).length },
  { value: 'warnings', label: '含警告', count: rows.value.filter((row) => row.warnings?.length).length },
  { value: 'excluded', label: '已排除', count: newRows.value.filter((row) => !row.include).length },
])
const filteredRows = computed(() => {
  if (previewFilter.value === 'new') return newRows.value
  if (previewFilter.value === 'duplicate') return rows.value.filter((row) => duplicateMap.value.has(row.index))
  if (previewFilter.value === 'warnings') return rows.value.filter((row) => row.warnings?.length)
  if (previewFilter.value === 'excluded') return newRows.value.filter((row) => !row.include)
  return rows.value
})
const previewPageCount = computed(() => Math.max(1, Math.ceil(filteredRows.value.length / PAGE_SIZE)))
const previewOffset = computed(() => (previewPage.value - 1) * PAGE_SIZE)
const pagedRows = computed(() => filteredRows.value.slice(previewOffset.value, previewOffset.value + PAGE_SIZE))
const pageAllExpanded = computed(() => pagedRows.value.length > 0 && pagedRows.value.every((row) => expandedRows.value[row.index]))

watch(previewPageCount, (count) => {
  if (previewPage.value > count) previewPage.value = count
})

function setPreviewFilter(value) {
  previewFilter.value = value
  previewPage.value = 1
}

function changePreviewPage(delta) {
  previewPage.value = Math.min(Math.max(1, previewPage.value + delta), previewPageCount.value)
}

function isExpanded(index) {
  return Boolean(expandedRows.value[index])
}

function toggleExpanded(index) {
  expandedRows.value = { ...expandedRows.value, [index]: !expandedRows.value[index] }
}

function toggleExpandPage() {
  const target = !pageAllExpanded.value
  const next = { ...expandedRows.value }
  for (const row of pagedRows.value) next[row.index] = target
  expandedRows.value = next
}

function rowSnippet(text, max = 96) {
  const clean = (text || '').replace(/\s+/g, ' ').trim()
  if (!clean) return '（空题干）'
  return clean.length > max ? `${clean.slice(0, max)}…` : clean
}

function duplicateFor(index) {
  const matches = duplicateMap.value.get(index) || []
  return matches.find((item) => item.action !== 'skip') || matches[0]
}

function selectDuplicate(match) {
  if (match.action === 'skip') return
  for (const item of duplicateActions.value) {
    if (item !== match && (item.index === match.index || item.question_id === match.question_id)) item.action = 'skip'
  }
  if (match.action === 'update') expandedRows.value = { ...expandedRows.value, [match.index]: true }
}

function imageIdLabel(image, index) {
  return `${image.id}-${index}`
}

function resetResult() {
  result.value = null
}

function downloadReviewChecklist() {
  const csv = buildReviewChecklistCsv(rows.value, duplicateActions.value, preview.value?.filename)
  const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = `DOCX导入待核对清单-${new Date().toISOString().slice(0, 10)}.csv`
  link.click()
  URL.revokeObjectURL(url)
}

function clearPreview() {
  preview.value = null
  previewScope.value = null
  rows.value = []
  duplicateActions.value = []
  error.value = ''
  previewFilter.value = 'all'
  previewPage.value = 1
  expandedRows.value = {}
  rowIssue.value = null
}

function resetPreview() {
  clearPreview()
  resetResult()
  docxItems.value = []
  activeDocId.value = null
  batchResult.value = null
  if (fileInput.value) fileInput.value.value = ''
}

async function runDocxPreviewQueue(targets, scope) {
  previewing.value = true
  try {
    await runConcurrentQueue(
      targets,
      async (doc) => {
        if (!/\.docx$/i.test(doc.filename)) {
          throw new Error('仅支持 .docx 文件')
        }
        return api.previewDocx(doc.file, {
          branch_id: scope.branch_id,
          year_id: scope.year_id,
          phase_id: scope.phase_id,
        })
      },
      {
        concurrency: DEFAULT_IMPORT_CONCURRENCY,
        onItemUpdate(idx, state) {
          const raw = targets[idx]
          const doc = raw ? docxItems.value.find((item) => item.id === raw.id) : null
          if (!doc) return
          if (state.status === 'running') {
            doc.status = 'previewing'
            doc.error = ''
          } else if (state.status === 'done') {
            const data = state.result
            const det = data.scope_detection || null
            const effectiveScope = det?.is_full_match && det.matched_scope?.branch_id && det.matched_scope?.phase_id
              ? {
                  year_id: det.matched_scope.year_id,
                  course_id: det.matched_scope.course_id,
                  branch_id: det.matched_scope.branch_id,
                  phase_id: det.matched_scope.phase_id,
                }
              : scope
            const shouldAutoCreate = Boolean(
              det && !det.is_full_match && det.suggested_create?.course_name && det.confidence !== 'none',
            )
            doc.preview = { ...data, filename: doc.filename }
            doc.previewScope = effectiveScope
            doc.docScope = { ...effectiveScope }
            doc.scopeDetection = det
            doc.analysis = data.analysis || null
            doc.useAutoCreateScope = shouldAutoCreate
            doc.rows = (data.rows || []).map((row) => normalizeDocxRow(row, effectiveScope))
            doc.duplicateActions = duplicateActionsFromPreview(data.duplicates)
            doc.previewFilter = 'all'
            doc.previewPage = 1
            doc.expandedRows = {}
            doc.rowIssue = null
            doc.result = null
            doc.status = 'ready'
            doc.error = ''
            if (!activeDocId.value) {
              loadDocToActive(doc)
            }
          } else if (state.status === 'error') {
            doc.status = 'error'
            doc.error = state.error || '解析失败'
            if (!activeDocId.value && targets.length === 1) {
              error.value = doc.error
            }
          }
        },
      },
    )
    if (!activeDocId.value) {
      const firstReady = docxItems.value.find((d) => d.status === 'ready')
      if (firstReady) loadDocToActive(firstReady)
    }
    if (docxItems.value.length > 1) {
      const stats = docxBatchStats.value
      notify(`并发解析完成：就绪 ${stats.ready} / ${stats.total} 份${stats.failed ? `，失败 ${stats.failed} 份` : ''}`)
    }
  } finally {
    previewing.value = false
    if (fileInput.value) fileInput.value.value = ''
  }
}

async function handleFiles(rawFiles) {
  const files = normalizeFileList(rawFiles)
  if (!files.length) return
  error.value = ''
  rowIssue.value = null
  batchResult.value = null
  resetResult()
  if (!scopeReady.value) {
    error.value = '请先选择完整的学年、课程、班级和阶段范围'
    if (fileInput.value) fileInput.value.value = ''
    return
  }
  const { branch_id, year_id, course_id, phase_id } = store.scope
  const scope = { branch_id, year_id, course_id, phase_id }
  clearPreview()
  activeDocId.value = null
  const created = files.map((file) => ({
    id: nextDocId++,
    file,
    filename: file.name,
    status: 'pending',
    error: '',
    preview: null,
    previewScope: scope,
    rows: [],
    duplicateActions: [],
    result: null,
    previewFilter: 'all',
    previewPage: 1,
    expandedRows: {},
    rowIssue: null,
  }))
  docxItems.value = created
  await runDocxPreviewQueue(created, scope)
}

async function retryFailedDocs() {
  const failed = docxItems.value.filter((d) => d.status === 'error')
  if (!failed.length || previewing.value || batchConfirming.value) return
  const scope = failed[0].previewScope || {
    branch_id: store.scope.branch_id,
    year_id: store.scope.year_id,
    course_id: store.scope.course_id,
    phase_id: store.scope.phase_id,
  }
  for (const d of failed) {
    d.status = 'pending'
    d.error = ''
  }
  await runDocxPreviewQueue(failed, scope)
}

async function onFile(event) {
  await handleFiles(event.target.files)
}

async function onDrop(event) {
  dragging.value = false
  if (previewing.value || confirming.value || batchConfirming.value) return
  await handleFiles(event.dataTransfer?.files)
}

function nextOptionId(row) {
  const used = new Set(row.options.map((option) => option.id))
  return [...LETTERS].find((letter) => !used.has(letter)) || ''
}

function changeType(row) {
  clearRowIssue(row)
  if (!getAllowedSubtypes(row.type).includes(row.subtype)) {
    row.subtype = ''
  }
  if (row.type !== 'code' && row.type !== 'qa') {
    row.language = ''
  } else if (!row.language) {
    row.language = normalizeLanguage('', row.subtype)
  }
  if (!CHOICE_TYPES.includes(row.type)) {
    row.options = []
    row.answer_ids = []
    return
  }
  if (row.type === 'judgment' && !row.options.length) {
    row.options = [
      { id: 'A', text: '对' },
      { id: 'B', text: '错' },
    ]
  } else if (!row.options.length) {
    row.options = [
      { id: 'A', text: '' },
      { id: 'B', text: '' },
    ]
  }
  const ids = new Set(row.options.map((option) => option.id))
  row.answer_ids = row.answer_ids.filter((id) => ids.has(id))
  if (row.type !== 'multiple' && row.answer_ids.length > 1) row.answer_ids = row.answer_ids.slice(0, 1)
}

function onSubtypeChange(row) {
  clearRowIssue(row)
  if (row.subtype === 'sql_query' && (!row.language || row.language === 'text')) {
    row.language = 'sql'
  }
}

function coursesForYear(yearId) {
  return (store.taxonomy.courses || []).filter((course) => course.year_id === yearId)
}

function branchesForCourse(courseId) {
  return (store.taxonomy.branches || []).filter((branch) => branch.course_id === courseId)
}

function phasesForBranch(branchId) {
  return (store.taxonomy.phases || []).filter((phase) => phase.branch_id === branchId)
}

function fillRowScope(row, yearId) {
  const course = coursesForYear(yearId)[0]
  const branch = course ? branchesForCourse(course.id)[0] : null
  const phase = branch ? phasesForBranch(branch.id)[0] : null
  row.year_id = yearId ?? null
  row.course_id = course?.id ?? null
  row.branch_id = branch?.id ?? null
  row.phase_id = phase?.id ?? null
}

function changeScopeYear(row) {
  clearRowIssue(row)
  fillRowScope(row, row.year_id)
}

function changeScopeCourse(row) {
  clearRowIssue(row)
  row.branch_id = branchesForCourse(row.course_id)[0]?.id ?? null
  row.phase_id = row.branch_id ? phasesForBranch(row.branch_id)[0]?.id ?? null : null
}

function changeScopeBranch(row) {
  clearRowIssue(row)
  row.phase_id = phasesForBranch(row.branch_id)[0]?.id ?? null
}

function rowScopeValid(row) {
  const year = (store.taxonomy.years || []).find((item) => item.id === row.year_id)
  const course = (store.taxonomy.courses || []).find((item) => item.id === row.course_id)
  const branch = (store.taxonomy.branches || []).find((item) => item.id === row.branch_id)
  const phase = (store.taxonomy.phases || []).find((item) => item.id === row.phase_id)
  return Boolean(year && course && branch && phase && course.year_id === year.id && branch.course_id === course.id && phase.branch_id === branch.id)
}

function clearRowIssue(row) {
  if (rowIssue.value?.index === row.index) {
    rowIssue.value = null
    error.value = ''
  }
}

function showRowIssue(row, issue) {
  previewFilter.value = 'all'
  expandedRows.value = { ...expandedRows.value, [row.index]: true }
  const label = `候选 #${row.index + 1}`
  rowIssue.value = { index: row.index, message: `${label}：${issue}` }
  error.value = `${label}（${rowSnippet(row.stem, 40)}）：${issue}`
  const position = filteredRows.value.findIndex((item) => item.index === row.index)
  if (position >= 0) previewPage.value = Math.floor(position / PAGE_SIZE) + 1
  nextTick(() => {
    document.querySelector(`[data-docx-row="${row.index}"]`)?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  })
}

function addOption(row) {
  if (row.options.length >= 8) return
  const id = nextOptionId(row)
  if (!id) return
  row.options.push({ id, text: '' })
  clearRowIssue(row)
}

function removeOption(row, id) {
  row.options = row.options.filter((option) => option.id !== id)
  row.answer_ids = row.answer_ids.filter((answerId) => answerId !== id)
  clearRowIssue(row)
}

function toggleAnswer(row, id) {
  if (row.type === 'multiple') {
    const next = new Set(row.answer_ids)
    if (next.has(id)) next.delete(id)
    else next.add(id)
    row.answer_ids = [...next].sort()
  } else {
    row.answer_ids = [id]
  }
  clearRowIssue(row)
}

function removeImage(row, index) {
  row.images.splice(index, 1)
}

async function uploadAttachment(row, issue, event) {
  const file = event.target.files?.[0]
  if (!file || confirming.value) return
  if (!['image/png', 'image/jpeg'].includes(file.type)) {
    showRowIssue(row, '补图仅支持 PNG 或 JPEG')
    event.target.value = ''
    return
  }
  confirming.value = true
  try {
    const asset = await api.replaceDocxAttachment(preview.value.stage_id, row.index, issue.id, file)
    row.images.push(asset)
    row.blocking_issues = (row.blocking_issues || []).filter((item) => item !== issue.message)
    clearRowIssue(row)
  } catch (err) {
    showRowIssue(row, err.message)
  } finally {
    confirming.value = false
    event.target.value = ''
  }
}

function removeTable(row, index) {
  row.tables.splice(index, 1)
}

function addTable(row) {
  row.tables.push({ markdown: '', placement: 'stem', confidence: 'review' })
}

function isChoice(row) {
  return CHOICE_TYPES.includes(row.type)
}

function buildPayload() {
  const payload = buildDocxPayload(preview.value, includedNewRows.value, activeDuplicateActions.value, rows.value)
  if (useAutoCreateScope.value && scopeDetection.value?.suggested_create?.course_name) {
    payload.auto_create_scope = scopeDetection.value.suggested_create
    // Let backend apply the newly created scope to every row instead of old fallback IDs
    payload.rows = payload.rows.map((r) => ({ ...r, branch_id: undefined, year_id: undefined, phase_id: undefined }))
  }
  return payload
}

async function confirmImport() {
  if (!preview.value || confirming.value) return
  if (!includedNewRows.value.length && !activeDuplicateActions.value.length) {
    error.value = '没有需要导入或更新的题目'
    return
  }
  const willAutoCreate = Boolean(useAutoCreateScope.value && scopeDetection.value?.suggested_create?.course_name)
  for (const row of includedNewRows.value) {
    if (!willAutoCreate && !rowScopeValid(row)) {
      showRowIssue(row, '请选择有效的学年、课程、班级和阶段范围')
      return
    }
    const issue = docxRowValidationIssue(row)
    if (issue) {
      showRowIssue(row, issue)
      return
    }
  }
  for (const action of activeDuplicateActions.value) {
    if (action.action !== 'update') continue
    const row = rows.value.find((item) => item.index === action.index)
    const issue = docxRowValidationIssue(row)
    if (issue) {
      showRowIssue(row, issue)
      return
    }
  }
  error.value = ''
  rowIssue.value = null
  confirming.value = true
  try {
    const data = await api.confirmDocx(buildPayload())
    result.value = data
    if (activeDoc.value) {
      activeDoc.value.status = 'confirmed'
      activeDoc.value.result = data
      activeDoc.value.preview = null
    }
    notify(`Word 导入完成：导入 ${data.imported} 题，更新 ${data.updated} 题`)
    clearPreview()
    result.value = data
    if (docxItems.value.length > 1) {
      const nextReady = docxItems.value.find((d) => d.status === 'ready')
      if (nextReady) loadDocToActive(nextReady)
    }
    await loadTaxonomy()
  } catch (err) {
    const match = /^候选 #(\d+)[：:]\s*(.+)$/.exec(err.message || '')
    const row = match ? rows.value.find((item) => item.index === Number(match[1]) - 1) : null
    if (row) showRowIssue(row, match[2])
    else error.value = err.message
  } finally {
    confirming.value = false
  }
}

async function confirmAllReady() {
  if (batchConfirming.value || confirming.value || previewing.value) return
  saveActiveToDoc()
  const readyDocs = docxItems.value.filter((d) => d.status === 'ready' && d.preview)
  if (!readyDocs.length) return
  for (const doc of readyDocs) {
    const dupSet = new Set((doc.duplicateActions || []).map((a) => a.index))
    const newList = (doc.rows || []).filter((r) => !dupSet.has(r.index) && r.include)
    const activeDups = (doc.duplicateActions || []).filter((a) => a.action !== 'skip')
    if (!newList.length && !activeDups.length) {
      loadDocToActive(doc)
      error.value = `${doc.filename}：没有需要导入或更新的题目`
      return
    }
    const willAutoCreate = Boolean(doc.useAutoCreateScope && doc.scopeDetection?.suggested_create?.course_name)
    for (const row of newList) {
      if (!willAutoCreate && !rowScopeValid(row)) {
        loadDocToActive(doc)
        showRowIssue(row, '请选择有效的学年、课程、班级和阶段范围')
        return
      }
      const issue = docxRowValidationIssue(row)
      if (issue) {
        loadDocToActive(doc)
        showRowIssue(row, issue)
        return
      }
    }
    for (const action of activeDups) {
      if (action.action !== 'update') continue
      const row = doc.rows.find((r) => r.index === action.index)
      const issue = docxRowValidationIssue(row)
      if (issue) {
        loadDocToActive(doc)
        showRowIssue(row, issue)
        return
      }
    }
  }
  batchConfirming.value = true
  error.value = ''
  let totalImported = 0
  let totalUpdated = 0
  let totalSkipped = 0
  let failedCount = 0
  try {
    await runConcurrentQueue(
      readyDocs,
      async (doc) => {
        const dupSet = new Set((doc.duplicateActions || []).map((a) => a.index))
        const newList = doc.rows.filter((r) => !dupSet.has(r.index) && r.include)
        const activeDups = doc.duplicateActions.filter((a) => a.action !== 'skip')
        const payload = buildDocxPayload(doc.preview, newList, activeDups, doc.rows)
        if (doc.useAutoCreateScope && doc.scopeDetection?.suggested_create?.course_name) {
          payload.auto_create_scope = doc.scopeDetection.suggested_create
          payload.rows = payload.rows.map((r) => ({ ...r, branch_id: undefined, year_id: undefined, phase_id: undefined }))
        }
        return api.confirmDocx(payload)
      },
      {
        concurrency: DEFAULT_IMPORT_CONCURRENCY,
        onItemUpdate(idx, state) {
          const raw = readyDocs[idx]
          const doc = raw ? docxItems.value.find((item) => item.id === raw.id) : null
          if (!doc) return
          if (state.status === 'running') {
            doc.status = 'confirming'
          } else if (state.status === 'done') {
            doc.status = 'confirmed'
            doc.result = state.result
            doc.preview = null
            totalImported += Number(state.result?.imported || 0)
            totalUpdated += Number(state.result?.updated || 0)
            totalSkipped += Number(state.result?.skipped || 0)
          } else if (state.status === 'error') {
            doc.status = 'ready'
            doc.error = state.error || '确认导入失败'
            failedCount += 1
          }
        },
      },
    )
    batchResult.value = { imported: totalImported, updated: totalUpdated, skipped: totalSkipped, failed: failedCount }
    clearPreview()
    const nextReady = docxItems.value.find((d) => d.status === 'ready')
    if (nextReady) loadDocToActive(nextReady)
    await loadTaxonomy()
    notify(`批量 Word 导入完成：导入 ${totalImported} 题，更新 ${totalUpdated} 题${failedCount ? `，${failedCount} 份失败` : ''}`)
  } finally {
    batchConfirming.value = false
  }
}
</script>

<template>
  <section class="panel docx-import">
    <h2 class="panel-title">导入 Word 文档（含图片与表格）</h2>
    <p class="search-help">
      上传 .docx 到当前范围后先预览，可修改题干、答案、题型、选项、图片位置与表格，再确认导入。
      <strong>支持一次选择或拖拽多个 .docx 并发解析预览</strong>（最多 {{ DEFAULT_IMPORT_CONCURRENCY }} 路并发）；重复题默认跳过。
    </p>
    <p v-if="!scopeReady" class="message error">请先在上方选择完整的学年、课程、班级和阶段范围。</p>
    <div
      class="batch-dropzone"
      :class="{ dragging }"
      @dragover.prevent="dragging = true"
      @dragleave.prevent="dragging = false"
      @drop.prevent="onDrop"
    >
      <div class="form-actions">
        <input
          ref="fileInput"
          type="file"
          multiple
          accept=".docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
          :disabled="previewing || confirming || batchConfirming || !scopeReady"
          @change="onFile"
        />
      </div>
      <p class="search-help">可同时选择多份 Word 文档，先完成解析的文档会立即打开供预览编辑，其余在后台并发解析。</p>
    </div>

    <div v-if="docxItems.length > 1" class="docx-batch-bar" role="status">
      <div class="batch-summary-row">
        <span>
          已解析 {{ docxBatchStats.previewed }} / {{ docxBatchStats.total }} 份：
          就绪 {{ docxBatchStats.ready }} 份，已导入 {{ docxBatchStats.confirmed }} 份<template v-if="docxBatchStats.failed">，失败 {{ docxBatchStats.failed }} 份</template>
        </span>
        <div class="batch-actions">
          <button v-if="hasFailedDocs && !previewing && !batchConfirming" type="button" class="secondary-button" @click="retryFailedDocs">重试失败文件</button>
          <button v-if="hasReadyDocs && !previewing" type="button" class="search-button" :disabled="batchConfirming || confirming" @click="confirmAllReady">
            {{ batchConfirming ? '批量导入中…' : `一键确认全部就绪（${docxBatchStats.ready} 份）` }}
          </button>
          <button v-if="!previewing && !batchConfirming" type="button" class="quiet-button" @click="resetPreview">清空队列</button>
        </div>
      </div>
      <div class="docx-tab-list" role="tablist" aria-label="Word 多文件预览切换">
        <button
          v-for="doc in docxItems"
          :key="doc.id"
          type="button"
          role="tab"
          class="docx-tab-item"
          :class="[`is-${doc.status}`, { active: doc.id === activeDocId }]"
          :aria-selected="doc.id === activeDocId"
          @click="switchDoc(doc)"
        >
          <span class="docx-tab-name">{{ doc.filename }}</span>
          <span v-if="doc.scopeDetection?.detected?.course" class="state-badge">{{ doc.scopeDetection.detected.course }}</span>
          <span class="batch-status-badge" :class="`is-${doc.status === 'ready' ? 'done' : doc.status}`">{{ docStatusLabel(doc.status) }}</span>
        </button>
      </div>
    </div>

    <div v-if="batchResult" class="message ok" role="status">
      批量导入完成：共导入 {{ batchResult.imported }} 题，更新 {{ batchResult.updated }} 题，跳过 {{ batchResult.skipped }} 条<template v-if="batchResult.failed">，{{ batchResult.failed }} 份失败</template>。
    </div>
    <p v-if="previewing" class="state-message">正在并发解析 Word 文档…</p>
    <p v-if="error" class="message error" role="alert">{{ error }}</p>

    <div v-if="result && !batchResult" class="message ok" role="status">
      导入完成：导入 {{ result.imported }} 题，更新 {{ result.updated }} 题，跳过 {{ result.skipped }} 条。
    </div>

    <div v-if="preview" class="docx-preview">
      <div class="analysis-card">
        <div class="analysis-head">
          <strong>前期分析与科目识别</strong>
          <span v-if="analysis" class="type-chip">{{ parserModeLabel(analysis.parser_mode) }}</span>
          <span v-if="scopeDetection" class="confidence-chip" :class="`is-${scopeDetection.confidence}`">
            {{ scopeConfidenceLabel(scopeDetection.confidence) }}
          </span>
        </div>

        <div v-if="scopeDetection" class="analysis-scope-bar">
          <template v-if="scopeDetection.is_full_match">
            <span class="analysis-match ok">
              已自动匹配分类：{{ scopeDetection.matched_names.year }} / {{ scopeDetection.matched_names.course }} / {{ scopeDetection.matched_names.branch }} / {{ scopeDetection.matched_names.phase }}
            </span>
          </template>
          <template v-else-if="scopeDetection.detected?.course">
            <span class="analysis-match warn">
              识别到科目：<strong>{{ scopeDetection.detected.course }}</strong>
              <template v-if="scopeDetection.detected.class_name"> · 班级：<strong>{{ scopeDetection.detected.class_name }}</strong></template>
              <template v-if="scopeDetection.detected.phase"> · 阶段：<strong>{{ scopeDetection.detected.phase }}</strong></template>
              （缺少：{{ scopeDetection.missing_nodes.join('、') }}）
            </span>
            <label v-if="scopeDetection.suggested_create?.course_name" class="auto-create-toggle">
              <input v-model="useAutoCreateScope" type="checkbox" :disabled="confirming || batchConfirming" />
              自动新建分类并导入：{{ scopeDetection.suggested_create.year_name }} / {{ scopeDetection.suggested_create.course_name }} / {{ scopeDetection.suggested_create.class_name || '公共题库' }} / {{ scopeDetection.suggested_create.phase_name }}
            </label>
          </template>
          <span v-else class="analysis-match muted">未从文档标题或文件名识别出科目，将导入下方所选范围。</span>
        </div>

        <div v-if="!useAutoCreateScope" class="doc-scope-controls" aria-label="整份文档目标范围">
          <label>整份目标学年
            <select v-model.number="docScope.year_id" :disabled="confirming || batchConfirming" @change="onDocYearChange">
              <option v-for="year in store.taxonomy.years" :key="year.id" :value="year.id">{{ year.name }}</option>
            </select>
          </label>
          <label>整份目标课程
            <select v-model.number="docScope.course_id" :disabled="confirming || batchConfirming" @change="onDocCourseChange">
              <option v-for="course in coursesForYear(docScope.year_id)" :key="course.id" :value="course.id">{{ course.name }}</option>
            </select>
          </label>
          <label>公共题库 / 班级
            <select v-model.number="docScope.branch_id" :disabled="confirming || batchConfirming" @change="onDocBranchChange">
              <option v-for="branch in branchesForCourse(docScope.course_id)" :key="branch.id" :value="branch.id">{{ branchLabel(branch) }}</option>
            </select>
          </label>
          <label>阶段
            <select v-model.number="docScope.phase_id" :disabled="confirming || batchConfirming" @change="onDocPhaseChange">
              <option v-for="phase in phasesForBranch(docScope.branch_id)" :key="phase.id" :value="phase.id">{{ phase.name }}</option>
            </select>
          </label>
        </div>

        <div v-if="analysis" class="analysis-grid">
          <div><strong>{{ analysis.total_rows }}</strong><span>总候选</span></div>
          <div><strong>{{ analysis.ready_count }}</strong><span>可导入新题</span></div>
          <div><strong>{{ analysis.blocked_count }}</strong><span>待修复</span></div>
          <div><strong>{{ analysis.duplicate_exact_count + analysis.duplicate_similar_count }}</strong><span>库内重复</span></div>
          <div><strong>{{ analysis.intra_duplicate_count }}</strong><span>文件内重复</span></div>
          <div><strong>{{ preview.image_count }} / {{ preview.table_count }}</strong><span>图片 / 表格</span></div>
        </div>
        <div v-if="analysis" class="analysis-chips">
          <span v-for="(cnt, t) in analysis.by_type" :key="`t-${t}`" class="type-chip">{{ TYPE_LABELS[t] || t }} {{ cnt }}</span>
          <span v-for="(cnt, s) in analysis.by_subtype" :key="`s-${s}`" class="state-badge">{{ getSubtypeLabel(s) }} {{ cnt }}</span>
        </div>
      </div>
      <ul v-if="preview.warnings?.length" class="docx-warnings">
        <li v-for="(warning, index) in preview.warnings" :key="index">{{ warning }}</li>
      </ul>

      <div class="docx-preview-toolbar">
        <div class="docx-filter-tabs" role="group" aria-label="筛选候选题目">
          <button
            v-for="filter in filters"
            :key="filter.value"
            type="button"
            class="docx-filter-button"
            :class="{ active: previewFilter === filter.value }"
            :aria-pressed="previewFilter === filter.value"
            :disabled="confirming"
            @click="setPreviewFilter(filter.value)"
          >
            {{ filter.label }} <span>{{ filter.count }}</span>
          </button>
        </div>
        <div class="docx-toolbar-actions">
          <button type="button" class="text-button" :disabled="!rows.length || confirming" @click="downloadReviewChecklist">导出待核对清单（CSV）</button>
          <button type="button" class="text-button" :disabled="!pagedRows.length || confirming" @click="toggleExpandPage">
            {{ pageAllExpanded ? '收起本页' : '展开本页' }}
          </button>
        </div>
      </div>
      <p class="search-help">
        每页显示 {{ PAGE_SIZE }} 条，当前第 {{ previewOffset + 1 }}–{{ Math.min(previewOffset + PAGE_SIZE, filteredRows.length) }} 条，共 {{ filteredRows.length }} 条。
        折叠时只展示摘要，点击“展开”编辑题干、答案和附件；切换页码或筛选不会丢失修改。
      </p>
      <Pagination
        :total="filteredRows.length"
        :limit="PAGE_SIZE"
        :offset="previewOffset"
        :busy="confirming"
        unit="条"
        @change="changePreviewPage"
      />
      <p v-if="!filteredRows.length" class="state-message">当前筛选下没有候选题目。</p>

      <div v-if="filteredRows.length" class="docx-rows">
        <article v-for="row in pagedRows" :key="row.index" class="editor-card docx-row-card" :data-docx-row="row.index">
          <header class="docx-row-head">
            <button
              type="button"
              class="secondary-button docx-expand-button"
              :aria-expanded="isExpanded(row.index)"
              :disabled="confirming"
              @click="toggleExpanded(row.index)"
            >
              {{ isExpanded(row.index) ? '收起' : '展开' }}
            </button>
            <strong>候选 #{{ row.index + 1 }}</strong>
            <span v-if="row.source_location" class="state-badge">{{ row.source_location }}</span>
            <span v-if="row.blocking_issues?.length" class="state-badge wrong">待修复 {{ row.blocking_issues.length }}</span>
            <span class="type-chip">{{ TYPE_LABELS[row.type] }}</span>
            <span v-if="row.subtype" class="state-badge">{{ getSubtypeLabel(row.subtype, row.type) }}</span>
            <span v-if="row.language && row.language !== 'text'" class="state-badge">{{ getLanguageLabel(row.language) }}</span>
            <span v-if="row.images.length" class="state-badge">图 {{ row.images.length }}</span>
            <span v-if="row.tables.length" class="state-badge">表 {{ row.tables.length }}</span>
            <span v-if="row.warnings?.length && !duplicateFor(row.index)" class="state-badge wrong">警告 {{ row.warnings.length }}</span>
            <span v-if="row.confidence && !duplicateFor(row.index)" class="state-badge">置信度：{{ row.confidence }}</span>
            <template v-if="duplicateFor(row.index)">
              <label v-for="match in duplicateMap.get(row.index)" :key="match.question_id">匹配现有题 #{{ match.question_id }}：{{ rowSnippet(match.stem, 36) }}
                <select v-model="match.action" :disabled="confirming" @change="selectDuplicate(match)">
                  <option value="skip">跳过（保留原题）</option>
                  <option value="attach">补充本次附件</option>
                  <option value="replace">替换原题附件</option>
                  <option value="update">原位更新内容及附件</option>
                </select>
              </label>
            </template>
            <label v-else>
              <input v-model="row.include" type="checkbox" :disabled="confirming" />
              导入此题
            </label>
          </header>

          <p v-if="rowIssue?.index === row.index" class="message error docx-row-error" role="alert">{{ rowIssue.message }}</p>

          <p v-if="duplicateFor(row.index)" class="docx-row-summary">
            <strong>预览：</strong>{{ rowSnippet(row.stem) }}<br />
            <strong>现有：</strong>{{ rowSnippet(duplicateFor(row.index).stem) }}
          </p>
          <p v-else class="docx-row-summary">{{ rowSnippet(row.stem) }}</p>
          <ul v-if="row.blocking_issues?.length" class="docx-warnings">
            <li v-for="(issue, issueIndex) in row.blocking_issues" :key="issueIndex">{{ issue }}</li>
          </ul>

          <template v-if="isExpanded(row.index)">
            <template v-if="duplicateFor(row.index)">
              <p class="search-help">预览题干：{{ row.stem }}</p>
              <p class="search-help">现有题干：{{ duplicateFor(row.index).stem }}</p>
              <p v-if="duplicateFor(row.index).action === 'update'" class="search-help">用下方内容和附件覆盖原题，保留原题 ID 和学习记录。</p>
              <p v-else-if="duplicateFor(row.index).action !== 'skip'" class="search-help">
                保留原题内容、题干、答案与学习记录，只处理下方附件。补充会去重追加，替换会覆盖原题全部附件。
              </p>
            </template>

            <template v-if="duplicateFor(row.index)?.action === 'update' || (!duplicateFor(row.index) && row.include)">
              <label class="field">
                <span>题干</span>
                <textarea v-model="row.stem" rows="3" maxlength="5000" :disabled="confirming" @input="clearRowIssue(row)" />
              </label>
              <div class="editor-row">
                <label class="field">
                  <span>题型</span>
                  <select v-model="row.type" :disabled="confirming" @change="changeType(row)">
                    <option v-for="type in TYPES" :key="type" :value="type">{{ TYPE_LABELS[type] }}</option>
                  </select>
                </label>
                <label v-if="getAllowedSubtypes(row.type).length" class="field">
                  <span>细分题型</span>
                  <select v-model="row.subtype" :disabled="confirming" @change="onSubtypeChange(row)">
                    <option value="">默认</option>
                    <option v-for="st in getAllowedSubtypes(row.type)" :key="st" :value="st">
                      {{ getSubtypeLabel(st, row.type) }}
                    </option>
                  </select>
                </label>
                <label v-if="row.type === 'code' || row.type === 'qa'" class="field">
                  <span>代码 / 内容语言</span>
                  <select v-model="row.language" :disabled="confirming" @change="clearRowIssue(row)">
                    <option v-for="lang in ALLOWED_LANGUAGES" :key="lang" :value="lang">
                      {{ LANGUAGE_LABELS[lang] }}
                    </option>
                  </select>
                </label>
                <label v-if="row.role_guess" class="field">
                  <span>Word 识别位置：{{ PLACEMENT_LABELS[row.role_guess] || row.role_guess }}</span>
                </label>
              </div>
              <div v-if="!duplicateFor(row.index)" class="editor-row">
                <label class="field">
                  <span>学年</span>
                  <select v-model.number="row.year_id" :disabled="confirming" @change="changeScopeYear(row)">
                    <option v-for="year in store.taxonomy.years" :key="year.id" :value="year.id">{{ year.name }}</option>
                  </select>
                </label>
                <label class="field">
                  <span>课程</span>
                  <select v-model.number="row.course_id" :disabled="confirming" @change="changeScopeCourse(row)">
                    <option v-for="course in coursesForYear(row.year_id)" :key="course.id" :value="course.id">{{ course.name }}</option>
                  </select>
                </label>
                <label class="field">
                  <span>公共题库 / 班级</span>
                  <select v-model.number="row.branch_id" :disabled="confirming" @change="changeScopeBranch(row)">
                    <option v-for="branch in branchesForCourse(row.course_id)" :key="branch.id" :value="branch.id">{{ branchLabel(branch) }}</option>
                  </select>
                </label>
                <label class="field">
                  <span>阶段</span>
                  <select v-model.number="row.phase_id" :disabled="confirming" @change="clearRowIssue(row)">
                    <option v-for="phase in phasesForBranch(row.branch_id)" :key="phase.id" :value="phase.id">{{ phase.name }}</option>
                  </select>
                </label>
              </div>

              <template v-if="isChoice(row)">
                <fieldset class="option-editor">
                  <legend>选项与正确答案</legend>
                  <div v-for="option in row.options" :key="option.id" class="option-row">
                    <label class="pick bare">
                      <input
                        :type="row.type === 'multiple' ? 'checkbox' : 'radio'"
                        :name="`docx-answer-${row.index}`"
                        :checked="row.answer_ids.includes(option.id)"
                        :disabled="confirming"
                        @change="toggleAnswer(row, option.id)"
                      />
                      <span class="option-id">{{ option.id }}</span>
                    </label>
                    <input v-model="option.text" type="text" maxlength="500" :disabled="confirming" @input="clearRowIssue(row)" />
                    <button type="button" class="text-button" :disabled="confirming || row.options.length <= 2" @click="removeOption(row, option.id)">删除</button>
                  </div>
                  <button type="button" class="secondary-button" :disabled="confirming || row.options.length >= 8" @click="addOption(row)">添加选项</button>
                </fieldset>
              </template>
              <label v-else class="field">
                <span>答案</span>
                <textarea v-model="row.answer" rows="3" maxlength="5000" :disabled="confirming" />
              </label>
              <label class="field">
                <span>解析</span>
                <textarea v-model="row.explanation" rows="2" maxlength="5000" :disabled="confirming" />
              </label>
              <div class="editor-row">
                <label class="field">
                  <span>章节 / 题型分组</span>
                  <input v-model="row.section" type="text" maxlength="200" :disabled="confirming" />
                </label>
                <label class="field">
                  <span>原稿位置</span>
                  <input v-model="row.source_location" type="text" maxlength="300" :disabled="confirming" />
                </label>
              </div>
              <p v-if="row.answer_source" class="search-help">答案来源：{{ row.answer_source }}</p>
            </template>
            <p v-else-if="!duplicateFor(row.index)" class="search-help">已排除此题；如需修改，请先勾选“导入此题”。</p>

            <ul v-if="row.warnings?.length && !duplicateFor(row.index)" class="docx-warnings">
              <li v-for="(warning, index) in row.warnings" :key="index">{{ warning }}</li>
            </ul>

            <template v-if="!duplicateFor(row.index) || duplicateFor(row.index).action !== 'skip'">
              <section v-if="row.attachment_issues?.length" class="docx-attachments">
                <h4>待补原稿附件</h4>
                <p class="search-help">原稿中的公式或图片未能转换，请逐项上传清晰的 PNG/JPEG 局部图。补图只保存在本地导入预览，确认导入前不会写入题库。</p>
                <div v-for="issue in row.attachment_issues" :key="issue.id" class="docx-attachment-item">
                  <span>{{ issue.message }}</span>
                  <input type="file" accept="image/png,image/jpeg" :disabled="confirming" @change="uploadAttachment(row, issue, $event)" />
                </div>
              </section>
              <section v-if="row.images.length" class="docx-attachments">
                <h4>图片（{{ row.images.length }}）</h4>
                <div v-for="(image, imageIndex) in row.images" :key="imageIdLabel(image, imageIndex)" class="docx-attachment-item">
                  <StagedImage :stage-id="preview.stage_id" :asset-id="image.id" :alt="image.alt || '题目配图'" />
                  <div class="docx-attachment-fields">
                    <label>位置
                      <select v-model="image.placement" :disabled="confirming">
                        <option v-for="placement in PLACEMENTS" :key="placement.value" :value="placement.value">{{ placement.label }}</option>
                      </select>
                    </label>
                    <label v-if="image.placement === 'option'">选项
                      <input v-model="image.option_id" type="text" maxlength="4" placeholder="如 A" :disabled="confirming" />
                    </label>
                    <label>说明
                      <input v-model="image.alt" type="text" maxlength="300" :disabled="confirming" />
                    </label>
                    <button type="button" class="text-button" :disabled="confirming" @click="removeImage(row, imageIndex)">移除图片</button>
                  </div>
                  <p v-if="image.rotation || image.crop" class="search-help">
                    <template v-if="image.rotation">旋转 {{ image.rotation }}°</template>
                    <template v-if="image.crop"> 已按 Word 裁剪区域处理</template>
                  </p>
                </div>
              </section>

              <section v-if="row.tables.length" class="docx-attachments">
                <h4>表格（{{ row.tables.length }}）</h4>
                <div v-for="(table, tableIndex) in row.tables" :key="tableIndex" class="docx-attachment-item">
                  <label>位置
                    <select v-model="table.placement" :disabled="confirming">
                      <option v-for="placement in TABLE_PLACEMENTS" :key="placement.value" :value="placement.value">{{ placement.label }}</option>
                    </select>
                  </label>
                  <textarea v-model="table.markdown" rows="5" :disabled="confirming" placeholder="支持 Markdown 表格" />
                  <div v-if="parseTableMarkdown(table.markdown).isTable" class="table-attachment">
                    <div class="table-scroll" tabindex="0">
                      <table>
                        <thead><tr><th v-for="(cell, cellIndex) in parseTableMarkdown(table.markdown).headers" :key="cellIndex">{{ cell }}</th></tr></thead>
                        <tbody>
                          <tr v-for="(tableRow, rowIndex) in parseTableMarkdown(table.markdown).rows" :key="rowIndex">
                            <td v-for="(cell, cellIndex) in tableRow" :key="cellIndex">{{ cell }}</td>
                          </tr>
                        </tbody>
                      </table>
                    </div>
                  </div>
                  <button type="button" class="text-button" :disabled="confirming" @click="removeTable(row, tableIndex)">移除表格</button>
                </div>
                <button type="button" class="secondary-button" :disabled="confirming" @click="addTable(row)">添加表格</button>
              </section>
            </template>
          </template>
        </article>
      </div>

      <div class="form-actions docx-confirm-bar">
        <button class="search-button" :disabled="confirming" @click="confirmImport">
          {{ confirming ? '正在导入…' : `确认导入 ${includedNewRows.length} 题，处理 ${activeDuplicateActions.length} 个重复题附件操作` }}
        </button>
        <button class="secondary-button" :disabled="confirming" @click="resetPreview">取消</button>
      </div>
    </div>
  </section>
</template>
