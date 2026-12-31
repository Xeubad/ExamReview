<script setup>
import { computed, ref, watch } from 'vue'

import { api } from '../../api.js'
import { parseQuizText, stripCodeFence } from '../../lib/htmlImport.js'
import { TYPE_LABELS, getLanguageLabel, getSubtypeLabel } from '../../lib/questionTypes.js'
import { classesOfSchool, currentBranch, currentCourse, currentPhase, currentSchool, currentYear, loadTaxonomy, notify, scopeReady, selectBranchScope, setSchool, store } from '../../store'
import DocxImportPanel from './DocxImportPanel.vue'

const fileInput = ref(null)
const uploading = ref(false)
const result = ref(null)
const error = ref('')
const pasted = ref('')
const preview = ref(null)
const restoreInput = ref(null)
const restoring = ref(false)
const restoreResult = ref(null)

const mode = ref('package')
const schoolId = computed({ get: () => store.scope.school_id, set: setSchool })
const targetClassId = ref(null)
watch(schoolId, () => { targetClassId.value = null })
const canImport = computed(() => mode.value === 'scope' ? scopeReady.value : Boolean(currentSchool.value))
const resultTarget = ref('')
const importedScope = ref(null)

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

async function openImportedBranch() {
  if (!importedScope.value) return
  const { branch_id, phase_id } = importedScope.value
  await loadTaxonomy()
  selectBranchScope(branch_id, phase_id)
}

async function upload(file) {
  if (!file) return
  if (!canImport.value) {
    error.value = '请先选择有效的导入目标'
    return
  }
  uploading.value = true
  error.value = ''
  result.value = null
  const params = importParams()
  const scopeTarget = mode.value === 'scope' ? { branch_id: params.branch_id, phase_id: params.phase_id } : null
  const label = mode.value === 'scope' ? scopeLabel.value : targetClassLabel.value
  try {
    result.value = await api.importFile(file, params)
    importedScope.value = scopeTarget
    resultTarget.value = label
    await loadTaxonomy()
    const made = result.value.created ? `，新建 ${result.value.created} 个分类` : ''
    notify(`已导入 ${result.value.imported} 题${made}`)
    return true
  } catch (err) {
    error.value = err.message
  } finally {
    uploading.value = false
    if (fileInput.value) fileInput.value.value = ''
  }
}

async function onFile(event) {
  const file = event.target.files?.[0]
  if (file && /\.html?$/i.test(file.name)) {
    pasted.value = await file.text()
    parsePasted()
  } else upload(file)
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
    const result = await api.restore(file)
    await loadTaxonomy()
    restoreResult.value = { restored: result.restored, removed: result.removed }
    notify(`题库已恢复：${result.restored} 题，删除 ${result.removed} 题`)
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
        支持 JSON / CSV / XLSX，也支持 QuizMaster 的题目格式（content + options + answerText）。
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
      <div class="form-actions">
        <input
          ref="fileInput"
          type="file"
          accept=".json,.csv,.xlsx,.html,.htm"
          :disabled="uploading || !canImport"
          @change="onFile"
        />
        <button class="secondary-button" :disabled="mode === 'package' ? !canImport : !scopeReady" @click="downloadScopeExport">
           导出当前范围
        </button>
      </div>
      <p v-if="uploading" class="state-message">正在导入…</p>
      <p v-if="error" class="message error" role="alert">{{ error }}</p>
      <div v-if="result" class="message ok" role="status">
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
        <p><RouterLink class="secondary-button" to="/" @click="openImportedBranch">去背题</RouterLink></p>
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
      <div v-if="restoreResult" class="message ok" role="status">
        <p>题库已恢复：{{ restoreResult.restored }} 题，删除 {{ restoreResult.removed }} 题。</p>
        <p><RouterLink class="secondary-button" to="/">去背题</RouterLink></p>
      </div>
    </section>
  </div>
</template>
