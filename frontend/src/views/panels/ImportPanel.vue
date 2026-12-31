<script setup>
import { computed, ref, watch } from 'vue'

import { api } from '../../api.js'
import {
  DEFAULT_IMPORT_CONCURRENCY,
  normalizeFileList,
  runConcurrentQueue,
  summarizeBatchImport,
} from '../../lib/batchImport.js'
import { parseQuizText, stripCodeFence } from '../../lib/htmlImport.js'
import { TYPE_LABELS, getLanguageLabel, getSubtypeLabel } from '../../lib/questionTypes.js'
import { classesOfSchool, currentBranch, currentCourse, currentPhase, currentSchool, currentYear, loadTaxonomy, notify, scopeReady, selectBranchScope, setSchool, store } from '../../store'
import DocxImportPanel from './DocxImportPanel.vue'

const fileInput = ref(null)
const uploading = ref(false)
const dragging = ref(false)
const result = ref(null)
const error = ref('')
const pasted = ref('')
const preview = ref(null)
const restoreInput = ref(null)
const restoring = ref(false)
const restoreResult = ref(null)

const batchTasks = ref([])
const batchTargetLabel = ref('')
const batchScopeTarget = ref(null)
let nextTaskId = 1

const mode = ref('package')
const schoolId = computed({ get: () => store.scope.school_id, set: setSchool })
const targetClassId = ref(null)
watch(schoolId, () => { targetClassId.value = null })
const canImport = computed(() => mode.value === 'scope' ? scopeReady.value : Boolean(currentSchool.value))
const resultTarget = ref('')
const importedScope = ref(null)

const batchSummary = computed(() => summarizeBatchImport(batchTasks.value))
const hasFailedTasks = computed(() => batchTasks.value.some((task) => task.status === 'error'))
const batchProgressPercent = computed(() => {
  if (!batchSummary.value.total) return 0
  return Math.round(((batchSummary.value.done + batchSummary.value.failed) / batchSummary.value.total) * 100)
})

const scopeLabel = computed(() =>
  scopeReady.value
    ? `${currentSchool.value?.name} / ${currentYear.value?.name} / ${currentCourse.value?.name} / ${currentBranch.value?.class_name || '公共题库'} / ${currentPhase.value?.name}`
    : '未选择范围',
)

const targetClassLabel = computed(() =>
  currentSchool.value
    ? `${currentSchool.value.name} / ${classesOfSchool.value.find((group) => group.id === targetClassId.value)?.name || '公共题库'}`
    : '未选择范围',
)

function importParams() {
  if (mode.value === 'scope') {
    const { branch_id, year_id, phase_id } = store.scope
    return { branch_id, year_id, phase_id }
  }
  return targetClassId.value === null ? { school_id: schoolId.value } : { school_id: schoolId.value, class_id: targetClassId.value }
}

async function openImportedBranch(target = importedScope.value) {
  if (!target) return
  const { branch_id, phase_id } = target
  await loadTaxonomy()
  selectBranchScope(branch_id, phase_id)
}

function taskStatusLabel(status) {
  if (status === 'running') return '分析上传中…'
  if (status === 'done') return '已完成'
  if (status === 'error') return '失败'
  return '等待中'
}

async function convertHtmlFileToJson(file) {
  const text = await file.text()
  const parsed = parseQuizText(stripCodeFence(text))
  if (!parsed.rows.length) {
    throw new Error('没有解析出有效题目，请检查 HTML/文本格式')
  }
  return new File(
    [JSON.stringify({ questions: parsed.rows }, null, 2)],
    `${file.name.replace(/\.html?$/i, '')}.json`,
    { type: 'application/json' },
  )
}

async function runBatchUpload(tasksToRun, params, label, scopeTarget) {
  uploading.value = true
  error.value = ''
  result.value = null
  batchTargetLabel.value = label
  batchScopeTarget.value = scopeTarget
  try {
    await runConcurrentQueue(
      tasksToRun,
      async (task) => {
        const uploadFile = /\.html?$/i.test(task.name)
          ? await convertHtmlFileToJson(task.file)
          : task.file
        return api.importFile(uploadFile, params)
      },
      {
        concurrency: DEFAULT_IMPORT_CONCURRENCY,
        onItemUpdate(idx, state) {
          const raw = tasksToRun[idx]
          const target = raw ? batchTasks.value.find((item) => item.id === raw.id) : null
          if (!target) return
          target.status = state.status
          if (state.status === 'done') {
            target.result = state.result
            target.error = ''
          } else if (state.status === 'error') {
            target.error = state.error || '导入失败'
          }
        },
      },
    )
    await loadTaxonomy()
    const summary = summarizeBatchImport(batchTasks.value)
    if (tasksToRun.length === 1 && batchTasks.value.length === 1 && batchTasks.value[0].status === 'done') {
      result.value = batchTasks.value[0].result
      importedScope.value = scopeTarget
      resultTarget.value = label
      const made = result.value.created ? `，新建 ${result.value.created} 个分类` : ''
      notify(`已导入 ${result.value.imported} 题${made}`)
      return true
    }
    const made = summary.created ? `，新建 ${summary.created} 个分类` : ''
    const failNote = summary.failed ? `，${summary.failed} 个文件失败` : ''
    notify(`并发导入完成：共导入 ${summary.imported} 题${made}${failNote}`)
    return summary.failed === 0
  } finally {
    uploading.value = false
    if (fileInput.value) fileInput.value.value = ''
  }
}

async function uploadFiles(rawFiles) {
  const files = normalizeFileList(rawFiles)
  if (!files.length) return
  if (!canImport.value) {
    error.value = '请先选择有效的导入目标'
    if (fileInput.value) fileInput.value.value = ''
    return
  }
  // Single HTML file keeps the familiar paste-preview workflow
  if (files.length === 1 && /\.html?$/i.test(files[0].name)) {
    pasted.value = await files[0].text()
    parsePasted()
    if (fileInput.value) fileInput.value.value = ''
    return
  }
  const params = importParams()
  const scopeTarget = mode.value === 'scope' ? { branch_id: params.branch_id, phase_id: params.phase_id } : null
  const label = mode.value === 'scope' ? scopeLabel.value : targetClassLabel.value
  const newTasks = files.map((file) => ({
    id: nextTaskId++,
    file,
    name: file.name,
    status: 'pending',
    result: null,
    error: '',
    params,
    label,
    scopeTarget,
  }))
  batchTasks.value = newTasks
  return runBatchUpload(newTasks, params, label, scopeTarget)
}

async function retryFailedBatch() {
  const failed = batchTasks.value.filter((task) => task.status === 'error')
  if (!failed.length || uploading.value) return
  for (const task of failed) {
    task.status = 'pending'
    task.error = ''
  }
  const params = failed[0].params || importParams()
  const label = failed[0].label || (mode.value === 'scope' ? scopeLabel.value : targetClassLabel.value)
  const scopeTarget = failed[0].scopeTarget ?? null
  await runBatchUpload(failed, params, label, scopeTarget)
}

function clearBatchTasks() {
  if (uploading.value) return
  batchTasks.value = []
  result.value = null
  error.value = ''
}

async function onFile(event) {
  await uploadFiles(event.target.files)
}

async function onDrop(event) {
  dragging.value = false
  if (uploading.value) return
  await uploadFiles(event.dataTransfer?.files)
}

async function upload(file) {
  if (!file) return false
  return uploadFiles([file])
}

const STEM_KEYS = ['stem', 'content', '题目']

function stemKey(row) {
  const raw = STEM_KEYS.map((key) => row?.[key]).find((value) => typeof value === 'string' && value.trim())
  return raw ? raw.trim().replace(/\s+/g, '') : ''
}

function countDuplicateStems(rows) {
  const seen = new Set()
  let duplicates = 0
  for (const row of rows) {
    const key = stemKey(row)
    if (!key) continue
    if (seen.has(key)) duplicates += 1
    else seen.add(key)
  }
  return duplicates
}

function parsePasted() {
  error.value = ''
  let parsed
  try {
    const text = stripCodeFence(pasted.value)
    if (text.startsWith('{') || text.startsWith('[')) {
      const json = JSON.parse(text)
      const rows = Array.isArray(json) ? json : json.questions
      if (!Array.isArray(rows) || !rows.length) throw new Error('JSON 应为题目数组或包含 questions 数组的对象')
      parsed = { rows, skipped: 0, duplicates: countDuplicateStems(rows) }
    } else parsed = parseQuizText(text)
  } catch (err) {
    preview.value = null
    error.value = `解析失败：${err.message}`
    return
  }
  if (!parsed.rows.length) {
    preview.value = null
    error.value = '没有解析出有效题目，请检查格式（题号 + 题干 + 选项 + 答案）。'
    return
  }
  preview.value = parsed
}

async function importPasted() {
  if (!preview.value?.rows.length) return
  const blob = new File(
    [JSON.stringify({ questions: preview.value.rows }, null, 2)],
    'pasted-questions.json',
    { type: 'application/json' },
  )
  if (await upload(blob)) {
    preview.value = null
    pasted.value = ''
  }
}

async function downloadScopeExport() {
  if (!currentSchool.value) return
  try {
    if (mode.value === 'scope') {
      if (!scopeReady.value) return
      const safeName = [currentSchool.value.name, currentYear.value?.name, currentCourse.value?.name, currentBranch.value?.class_name || '公共题库', currentPhase.value?.name]
        .filter(Boolean).join('-').replace(/[\\/:*?"<>|]/g, '_')
      await api.downloadExportScope(store.scope, `exam-questions-${safeName}.json`)
    } else {
      const group = classesOfSchool.value.find((item) => item.id === targetClassId.value)
      const safeName = `${currentSchool.value.name}-${group?.name || '公共题库'}`.replace(/[\\/:*?"<>|]/g, '_')
      await api.downloadExportSchool(currentSchool.value.id, `exam-questions-${safeName}.json`, targetClassId.value)
    }
  } catch (err) {
    error.value = err.message
  }
}

async function downloadBackup() {
  try {
    await api.downloadBackup()
  } catch (err) {
    error.value = err.message
  }
}

async function restore(event) {
  const file = event.target.files?.[0]
  if (!file) return
  if (
    !window.confirm(
      '恢复会替换当前题库与分类：备份里没有的题目会被删除，这些题目的学习进度一并消失。\n' +
        '账号、其余题目的进度和模拟成绩不受影响。确定继续？',
    )
  ) {
    if (restoreInput.value) restoreInput.value.value = ''
    return
  }
  restoring.value = true
  error.value = ''
  restoreResult.value = null
  try {
    const res = await api.restore(file)
    await loadTaxonomy()
    restoreResult.value = { restored: res.restored, removed: res.removed }
    notify(`题库已恢复：${res.restored} 题，删除 ${res.removed} 题`)
  } catch (err) {
    error.value = err.message
  } finally {
    restoring.value = false
    if (restoreInput.value) restoreInput.value.value = ''
  }
}
</script>

<template>
  <div class="import-panel">
    <section class="panel">
      <h2 class="panel-title">导入题目</h2>
      <p class="search-help">
        带学年、课程和范围的题包可按公共题库或班级导入，缺少的下级分类自动新建；不带分类的题目请选择「导入当前范围」。
        支持 JSON / CSV / XLSX / HTML，<strong>支持一次选择或拖拽多个文件并发分析上传</strong>（最多 {{ DEFAULT_IMPORT_CONCURRENCY }} 路并发）。
        同一范围内题干重复会自动跳过，不同范围可重复导入。
      </p>
      <div class="form-actions">
        <label>导入方式
          <select v-model="mode" :disabled="uploading">
            <option value="package">按文件分类导入</option>
            <option value="scope">导入当前范围</option>
          </select>
        </label>
        <template v-if="mode === 'package'">
          <label>目标学校
            <select v-model="schoolId" :disabled="uploading">
              <option :value="null" disabled>请选择学校</option>
              <option v-for="school in store.taxonomy.schools" :key="school.id" :value="school.id">{{ school.name }}</option>
            </select>
          </label>
          <label>目标班级
            <select v-model="targetClassId" :disabled="uploading || !currentSchool">
              <option :value="null">公共题库</option>
              <option v-for="group in classesOfSchool" :key="group.id" :value="group.id">{{ group.name }}</option>
            </select>
          </label>
        </template>
        <span v-else>{{ scopeLabel }}</span>
      </div>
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
            accept=".json,.csv,.xlsx,.html,.htm"
            :disabled="uploading || !canImport"
            @change="onFile"
          />
          <button class="secondary-button" :disabled="mode === 'package' ? !canImport : !scopeReady" @click="downloadScopeExport">
            导出当前范围
          </button>
        </div>
        <p class="search-help">可一次多选或拖拽多个题库文件到此处，系统将并发分析并逐个显示结果。</p>
      </div>
      <p v-if="error" class="message error" role="alert">{{ error }}</p>

      <div v-if="batchTasks.length > 1 || (batchTasks.length === 1 && batchTasks[0].status !== 'done')" class="batch-status-panel" role="status">
        <div class="batch-summary-row">
          <span v-if="uploading">
            并发分析上传中：已完成 {{ batchSummary.done + batchSummary.failed }} / {{ batchSummary.total }}（{{ batchProgressPercent }}%）
          </span>
          <span v-else>
            共处理 {{ batchSummary.total }} 个文件：成功 {{ batchSummary.done }}，失败 {{ batchSummary.failed }}；
            共导入 {{ batchSummary.imported }} 题，跳过 {{ batchSummary.skipped }} 题<template v-if="batchSummary.created">，新建 {{ batchSummary.created }} 个分类</template>。
          </span>
          <div class="batch-actions">
            <button v-if="hasFailedTasks && !uploading" type="button" class="secondary-button" @click="retryFailedBatch">重试失败文件</button>
            <button v-if="!uploading" type="button" class="quiet-button" @click="clearBatchTasks">清空记录</button>
          </div>
        </div>
        <div class="progress-bar" role="presentation"><span :style="{ width: batchProgressPercent + '%' }"></span></div>
        <ul class="batch-task-list">
          <li v-for="task in batchTasks" :key="task.id" class="batch-task-row" :class="`is-${task.status}`">
            <div class="batch-task-head">
              <strong class="batch-task-name">{{ task.name }}</strong>
              <span class="batch-status-badge" :class="`is-${task.status}`">{{ taskStatusLabel(task.status) }}</span>
            </div>
            <p v-if="task.status === 'done' && task.result" class="batch-task-meta">
              共 {{ task.result.total }} 条：导入 {{ task.result.imported }}，跳过 {{ task.result.skipped }}
              <template v-if="task.result.created"> · 新建 {{ task.result.created }} 个分类</template>
            </p>
            <p v-else-if="task.status === 'error'" class="batch-task-error">{{ task.error }}</p>
            <details v-if="task.status === 'done' && task.result?.skipped_items?.length">
              <summary>查看跳过的题目（{{ task.result.skipped_items.length }}）</summary>
              <ul class="preview-list">
                <li v-for="item in task.result.skipped_items" :key="item.index">
                  第 {{ item.index }} 题：{{ item.stem }}
                </li>
              </ul>
            </details>
          </li>
        </ul>
        <p v-if="!uploading && batchSummary.imported > 0 && batchScopeTarget">
          <RouterLink class="secondary-button" to="/" @click="openImportedBranch(batchScopeTarget)">去背题</RouterLink>
        </p>
      </div>

      <div v-else-if="result" class="message ok" role="status">
        <p>
          共 {{ result.total }} 条：导入 {{ result.imported }}，跳过 {{ result.skipped }}（同一范围已存在相同题干）。
          <template v-if="result.created">新建 {{ result.created }} 个分类。</template>
          目标：{{ resultTarget }}。
        </p>
        <details v-if="result.skipped_items?.length">
          <summary>查看跳过的题目（{{ result.skipped_items.length }}）</summary>
          <ul class="preview-list">
            <li v-for="item in result.skipped_items" :key="item.index">
              第 {{ item.index }} 题：{{ item.stem }}
            </li>
          </ul>
        </details>
        <p><RouterLink class="secondary-button" to="/" @click="openImportedBranch()">去背题</RouterLink></p>
      </div>
    </section>

    <DocxImportPanel />

    <section class="panel">
      <h2 class="panel-title">粘贴 JSON / HTML / 文本导入</h2>
      <p class="search-help">
        每道题以「1. 题干」开始，选项用「A. 文本」，答案写「答案：A；C」；从网页复制的内容可直接粘贴。
      </p>
      <textarea
        v-model="pasted"
        @input="preview = null"
        class="paste-area"
        rows="8"
        placeholder="1. TCP 工作在 OSI 模型的哪一层？&#10;A. 传输层&#10;B. 网络层&#10;答案：A"
      />
      <div class="form-actions">
        <button class="secondary-button" :disabled="!pasted.trim()" @click="parsePasted">解析预览</button>
        <button class="search-button" :disabled="!preview || uploading || !canImport" @click="importPasted">导入解析结果</button>
      </div>
      <div v-if="preview" class="preview">
        <p class="search-help">
          识别 {{ preview.rows.length }} 题，跳过 {{ preview.skipped }} 个无效段落。
        </p>
        <p v-if="preview.duplicates" class="search-help">
          其中 {{ preview.duplicates }} 条题干在本段内容中重复，导入时同一范围会自动跳过。
        </p>
        <ul class="preview-list">
          <li v-for="(row, i) in preview.rows.slice(0, 5)" :key="i">
            <span class="type-chip">{{ TYPE_LABELS[row.type] || row.type }}</span>
            <span v-if="row.subtype" class="state-badge">{{ getSubtypeLabel(row.subtype, row.type) }}</span>
            <span v-if="row.language && row.language !== 'text'" class="state-badge">{{ getLanguageLabel(row.language) }}</span>
            {{ row.stem || row.content || row.题目 }}
          </li>
        </ul>
      </div>
    </section>

    <section class="panel">
      <h2 class="panel-title">备份与恢复</h2>
      <p class="search-help">
        备份下载完整 SQLite 快照（含账号、进度与成绩），可用于整体兜底。恢复只替换题库与分类：
        备份里没有的题目会被删除，这些题目的进度一并消失；账号、其余题目的进度和模拟成绩不受影响。
      </p>
      <div class="form-actions">
        <button class="secondary-button" :disabled="restoring" @click="downloadBackup">下载备份</button>
        <label class="secondary-button">
          {{ restoring ? '恢复中…' : '选择备份文件' }}
          <input
            ref="restoreInput"
            type="file"
            accept=".db,application/octet-stream"
            class="sr-only"
            :disabled="restoring"
            @change="restore"
          />
        </label>
      </div>
      <p v-if="restoreResult" class="message ok" role="status">
        已恢复 {{ restoreResult.restored }} 题，删除 {{ restoreResult.removed }} 题。
      </p>
    </section>
  </div>
</template>
