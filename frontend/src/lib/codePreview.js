import { canStaticPreview } from './questionTypes.js'

const HTML_START = /^(?:<!doctype\s+html\s*>|<html[\s>])/i
const SCRIPT_TAG = /<script(?:[\s/>]|$)/i
const TAGS = new Set(`address article aside b blockquote br button caption code dd details div dl dt em fieldset figcaption figure footer form h1 h2 h3 h4 h5 h6 header hr i img input label legend li main nav ol optgroup option p pre section select small span strong summary table tbody td textarea tfoot th thead tr ul a`.split(' '))
const ATTRS = new Set(`id class style title lang dir role alt width height for type name value placeholder checked selected disabled readonly multiple size rows cols colspan rowspan open`.split(' '))
const PLACEHOLDER_COLORS = ['#dbeafe', '#fce7f3', '#dcfce7', '#fef3c7']

export function splitCodeAnswer(answer) {
  const source = (answer || '').trim()
  const files = /^index\.html[\t ]*\r?\n([\s\S]+?)\r?\n[\t ]*style\.css[\t ]*\r?\n([\s\S]+)$/i.exec(source)
  const html = files ? files[1].trim() : source
  if (!HTML_START.test(html) || SCRIPT_TAG.test(html)) return null
  return { html, css: files ? files[2].trim() : '' }
}

export function buildStaticPreview(answer) {
  const files = splitCodeAnswer(answer)
  if (!files) return null

  // Templates parse inertly, so even discarded resources never load in the host.
  const source = document.createElement('template')
  source.innerHTML = files.html
  const output = document.createElement('template')
  const styles = []
  const images = new Map()
  let hasMissingAssets = false

  function addStyle(css) {
    if (/<\/style/i.test(css)) return
    if (/\burl\s*\(|@import\b/i.test(css)) hasMissingAssets = true
    styles.push(css)
  }

  function copy(node, target) {
    if (node.nodeType === 3) {
      target.append(document.createTextNode(node.data))
      return
    }
    if (node.nodeType !== 1 || node.namespaceURI !== 'http://www.w3.org/1999/xhtml') return
    const tag = node.localName
    if (tag === 'style') return addStyle(node.textContent)
    if (tag === 'link' && node.rel.toLowerCase() === 'stylesheet') {
      if (!files.css || node.getAttribute('href') !== 'style.css') hasMissingAssets = true
      return
    }
    if (!TAGS.has(tag)) return

    const element = document.createElement(tag)
    for (const { name, value } of node.attributes) {
      if (!ATTRS.has(name) || (name === 'type' && tag === 'input' && value.toLowerCase() === 'file')) continue
      if (name === 'style' && /\burl\s*\(/i.test(value)) hasMissingAssets = true
      element.setAttribute(name, value)
    }
    if (tag === 'img') {
      hasMissingAssets = true
      const key = node.getAttribute('src') || node.getAttribute('alt') || ''
      if (!images.has(key)) images.set(key, images.size)
      const index = images.get(key)
      // Keep the img element so authored layout selectors still match, without loading any image URL.
      element.style.backgroundColor = PLACEHOLDER_COLORS[index % PLACEHOLDER_COLORS.length]
      element.style.aspectRatio = '640 / 300'
      if (!element.hasAttribute('alt')) element.alt = `图片 ${index + 1}（占位）`
      target.append(element)
      return
    }
    if (tag === 'button') element.setAttribute('type', 'button')
    target.append(element)
    for (const child of node.childNodes) copy(child, element)
  }

  for (const node of source.content.childNodes) copy(node, output.content)
  addStyle(files.css)
  const policy = "default-src 'none'; style-src 'unsafe-inline'; img-src 'none'; form-action 'none'; base-uri 'none'"
  const srcdoc = `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="${policy}"><meta name="viewport" content="width=device-width, initial-scale=1"><style>${styles.join('\n')}</style></head><body>${output.innerHTML}</body></html>`
  return { srcdoc, hasMissingAssets }
}

export function staticPreviewUnavailableReason(question, revealed, preview) {
  if (!revealed || preview) return ''
  if (!canStaticPreview(question, true)) return ''
  if (!String(question?.answer || '').trim()) return ''
  return '仅完整 HTML 文档（不含 <script>）支持静态预览'
}
