import assert from 'node:assert/strict'
import test from 'node:test'

import {
  ALLOWED_LANGUAGES,
  LANGUAGE_LABELS,
  MAIN_TYPES,
  SUBTYPE_LABELS,
  TYPE_LABELS,
  canStaticPreview,
  getAllowedSubtypes,
  getLanguageLabel,
  getSubtypeLabel,
  isCodeReviewEligible,
  isValidSubtypeForType,
  normalizeLanguage,
  normalizeSubtype,
} from './questionTypes.js'

test('defines all six main types with Chinese labels', () => {
  assert.deepEqual(MAIN_TYPES, ['single', 'multiple', 'judgment', 'fill', 'qa', 'code'])
  for (const type of MAIN_TYPES) {
    assert.ok(TYPE_LABELS[type], `missing label for ${type}`)
  }
})

test('exposes allowed subtypes per main type', () => {
  assert.deepEqual(getAllowedSubtypes('code'), ['program_reading', 'programming', 'code_general'])
  assert.deepEqual(getAllowedSubtypes('qa'), [
    'sql_query',
    'calculation',
    'application',
    'short_answer',
    'general',
  ])
  for (const type of ['single', 'multiple', 'judgment', 'fill', 'unknown']) {
    assert.deepEqual(getAllowedSubtypes(type), [])
  }
})

test('validates subtype against main type', () => {
  assert.equal(isValidSubtypeForType('code', 'program_reading'), true)
  assert.equal(isValidSubtypeForType('code', 'sql_query'), false)
  assert.equal(isValidSubtypeForType('qa', 'sql_query'), true)
  assert.equal(isValidSubtypeForType('qa', 'programming'), false)
  assert.equal(isValidSubtypeForType('fill', ''), true)
  assert.equal(isValidSubtypeForType('fill', 'general'), false)
  assert.equal(isValidSubtypeForType('single', ''), true)
  assert.equal(isValidSubtypeForType('single', 'short_answer'), false)
})

test('normalizes subtype safely without guessing from chapter text', () => {
  assert.equal(normalizeSubtype('code', 'programming'), 'programming')
  assert.equal(normalizeSubtype('code', ''), 'code_general')
  assert.equal(normalizeSubtype('code', 'sql_query'), 'code_general')
  assert.equal(normalizeSubtype('qa', 'calculation'), 'calculation')
  assert.equal(normalizeSubtype('qa', ''), 'general')
  assert.equal(normalizeSubtype('qa', 'program_reading'), 'general')
  assert.equal(normalizeSubtype('fill', 'general'), '')
  assert.equal(normalizeSubtype('single', 'programming'), '')
})

test('normalizes language and exposes labels', () => {
  assert.deepEqual(ALLOWED_LANGUAGES, ['c', 'sql', 'html', 'css', 'text'])
  for (const lang of ALLOWED_LANGUAGES) {
    assert.ok(LANGUAGE_LABELS[lang])
  }
  assert.equal(normalizeLanguage('C', 'programming'), 'c')
  assert.equal(normalizeLanguage(' SQL ', 'sql_query'), 'sql')
  assert.equal(normalizeLanguage('', 'sql_query'), 'sql')
  assert.equal(normalizeLanguage('', 'programming'), 'text')
  assert.equal(normalizeLanguage('python', 'programming'), 'text')
  assert.equal(getLanguageLabel('html'), 'HTML')
  assert.equal(getLanguageLabel(''), '纯文本')
})

test('resolves subtype labels with fallback', () => {
  assert.equal(getSubtypeLabel('program_reading', 'code'), SUBTYPE_LABELS.program_reading)
  assert.equal(getSubtypeLabel('', 'code'), SUBTYPE_LABELS.code_general)
  assert.equal(getSubtypeLabel('', 'qa'), SUBTYPE_LABELS.general)
  assert.equal(getSubtypeLabel('bad', 'qa'), SUBTYPE_LABELS.general)
  assert.equal(getSubtypeLabel('', 'fill'), '')
})

test('identifies code review eligible questions', () => {
  assert.equal(isCodeReviewEligible({ type: 'code', subtype: 'programming' }), true)
  assert.equal(isCodeReviewEligible({ type: 'code', subtype: 'program_reading' }), true)
  assert.equal(isCodeReviewEligible({ type: 'code', subtype: '' }), true)
  assert.equal(isCodeReviewEligible({ type: 'qa', subtype: 'sql_query' }), true)
  assert.equal(isCodeReviewEligible({ type: 'qa', subtype: 'calculation' }), false)
  assert.equal(isCodeReviewEligible({ type: 'qa', subtype: 'general' }), false)
  assert.equal(isCodeReviewEligible({ type: 'single', subtype: '' }), false)
})

test('allows static preview only after reveal and only for html or css', () => {
  assert.equal(canStaticPreview({ type: 'code', language: 'html' }, false), false)
  assert.equal(canStaticPreview({ type: 'code', language: 'css' }, false), false)
  assert.equal(canStaticPreview({ type: 'code', language: 'html' }, true), true)
  assert.equal(canStaticPreview({ type: 'code', language: 'CSS' }, true), true)
  assert.equal(canStaticPreview({ type: 'code', language: 'c' }, true), false)
  assert.equal(canStaticPreview({ type: 'qa', language: 'sql' }, true), false)
  assert.equal(canStaticPreview({ type: 'code', language: 'text' }, true), false)
  assert.equal(canStaticPreview({ type: 'code', language: '' }, true), false)
  assert.equal(canStaticPreview(null, true), false)
})
