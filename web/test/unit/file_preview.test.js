import assert from 'node:assert/strict'
import test, { after, before } from 'node:test'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'

let server
let utils

before(async () => {
  server = await createServer({
    root: fileURLToPath(new URL('../..', import.meta.url)),
    server: { middlewareMode: true },
    appType: 'custom'
  })
  utils = await server.ssrLoadModule('/src/utils/file_preview.js')
})

after(async () => {
  await server?.close()
})

const jsonResponse = (payload, filename = '') => ({
  headers: {
    get: (name) =>
      name === 'content-type'
        ? 'application/json'
        : name === 'x-yuxi-preview-filename'
          ? encodeURIComponent(filename)
          : ''
  },
  json: async () => payload
})

test('zip 与旧版 Office 按扩展名和内容类型映射到 archive/office', () => {
  assert.equal(utils.getPreviewTypeByPath('materials.ZIP'), 'archive')
  assert.equal(utils.getPreviewTypeByContentType('application/zip'), 'archive')
  assert.equal(utils.getPreviewTypeByPath('scan.tiff'), 'image')
  for (const name of ['task.doc', 'task.xls', 'task.ppt', 'task.docx', 'task.xlsx', 'task.pptx']) {
    assert.equal(utils.getPreviewTypeByPath(name), 'office')
  }
  assert.equal(utils.getPreviewTypeByPath('scan.opju'), 'unsupported')
})

test('archive 载荷保持 ready 且不提供下载，文本与原件仍可下载', async () => {
  const archive = await utils.normalizePreviewResponse(
    jsonResponse(
      {
        content: null,
        preview_type: 'archive',
        supported: true,
        message: '',
        truncated: true,
        limit: 500,
        entries: [{ name: 'run.csv', size: 8, is_dir: false }]
      },
      'materials.zip'
    ),
    { path: 'materials.zip' }
  )
  assert.equal(archive.status, 'ready')
  assert.equal(archive.previewType, 'archive')
  assert.equal(archive.previewFileName, 'materials.zip')
  assert.deepEqual(archive.entries, [{ name: 'run.csv', size: 8, is_dir: false }])
  assert.equal(archive.truncated, true)
  assert.equal(utils.canDownloadPreview(archive), false)
  assert.equal(utils.canDownloadPreview({ ...archive, previewUrl: 'blob:x' }), false)

  const unsupported = await utils.normalizePreviewResponse(
    jsonResponse(
      { content: null, preview_type: 'archive', supported: false, message: '压缩包已损坏' },
      'x.zip'
    ),
    { path: 'x.zip' }
  )
  assert.equal(unsupported.status, 'unsupported')
  assert.equal(utils.canDownloadPreview(unsupported), false)

  assert.equal(utils.canDownloadPreview({ previewType: 'text', content: 'a,b\n' }), true)
  assert.equal(utils.canDownloadPreview({ previewType: 'text', content: '' }), false)
  assert.equal(utils.canDownloadPreview({ previewType: 'pdf', previewUrl: 'blob:x' }), true)
})
