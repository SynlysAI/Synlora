import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

const source = readFileSync(
  new URL('../../src/components/common/PdfPreview.vue', import.meta.url),
  'utf8'
)

test('PDF 渲染使用 pdf.js legacy 构建，兼容旧内核手机浏览器', () => {
  assert.match(source, /import\('pdfjs-dist\/legacy\/build\/pdf\.mjs'\)/)
  assert.match(source, /import\('pdfjs-dist\/legacy\/build\/pdf\.worker\.min\.mjs\?url'\)/)
  // 现代构建直接调用 Math.sumPrecise、URL.parse 等新 API，旧内核会在渲染阶段失败。
  assert.doesNotMatch(source, /import\('pdfjs-dist'\)/)
  assert.doesNotMatch(source, /'pdfjs-dist\/build\//)
})

test('PDF 页面渲染失败时显示错误与重试，取消的重绘不算错误', () => {
  const render = source.slice(
    source.indexOf('const renderSinglePage'),
    source.indexOf('const renderAllPages')
  )
  assert.match(
    render,
    /if \(err\?\.name !== 'RenderingCancelledException'\) \{[\s\S]*?error\.value = 'PDF 页面渲染失败，请重试'[\s\S]*?\n {4}\}/
  )
  const renderAll = source.slice(
    source.indexOf('const renderAllPages'),
    source.indexOf('const loadPdf')
  )
  // 首页失败后不再继续渲染剩余页面。
  assert.match(renderAll, /!error\.value/)
  assert.match(source, /class="pdf-retry-button"[\s\S]*?@click="loadPdf"/)
})
