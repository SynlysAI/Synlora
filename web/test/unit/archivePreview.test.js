import assert from 'node:assert/strict'
import test from 'node:test'
import { readFileSync } from 'node:fs'
import { compileScript, parse } from 'vue/compiler-sfc'
import { createRenderer, h, nextTick } from 'vue'
import { createServer } from 'vite'

const makeNode = (type) => {
  const node = { type, children: [], props: {}, style: {}, parent: null, text: '' }
  return node
}

const renderer = createRenderer({
  createElement: makeNode,
  createText(text) {
    return { ...makeNode('text'), text }
  },
  createComment(text) {
    return { ...makeNode('comment'), text }
  },
  insert(child, parent, anchor = null) {
    child.parent = parent
    const index = anchor ? parent.children.indexOf(anchor) : -1
    if (index < 0) parent.children.push(child)
    else parent.children.splice(index, 0, child)
  },
  remove(child) {
    const index = child.parent?.children.indexOf(child) ?? -1
    if (index >= 0) child.parent.children.splice(index, 1)
  },
  setText(node, text) {
    node.text = text
  },
  setElementText(node, text) {
    node.text = text
    node.children = []
  },
  parentNode: (node) => node.parent,
  nextSibling: (node) => node.parent?.children[node.parent.children.indexOf(node) + 1] || null,
  patchProp(node, key, _oldValue, value) {
    node.props[key] = value
  }
})

const textContent = (node) =>
  [node.text, ...(node.children || []).map((child) => textContent(child))].join('')

test('压缩包清单渲染条目与大小，截断和空包各有提示', async () => {
  const server = await createServer({
    server: { middlewareMode: true, hmr: false },
    appType: 'custom',
    plugins: [
      {
        name: 'archive-preview-test',
        enforce: 'pre',
        resolveId(id) {
          // 图标组件依赖 Vite 的 ?url 资源注入，SSR 测试里换成只占位的桩。
          if (
            id === '@/components/common/FileTypeIcon.vue' ||
            id.endsWith('/src/components/common/FileTypeIcon.vue')
          ) {
            return '\0virtual:file-type-icon-stub.js'
          }
          if (id === 'virtual:archive-preview-test') return `\0${id}`
        },
        load(id) {
          if (id === '\0virtual:file-type-icon-stub.js') {
            return `import { h } from 'vue'
              export default {
                props: { name: String, isDir: Boolean, folderVariant: String, size: Number },
                render() { return h('i', { class: 'file-type-icon-stub', 'data-name': this.name }) }
              }`
          }
          if (id !== '\0virtual:archive-preview-test') return
          const source = readFileSync(
            new URL('../../src/components/common/ArchivePreview.vue', import.meta.url),
            'utf8'
          )
          const { descriptor } = parse(source)
          return compileScript(descriptor, { id: 'archive-preview-test', inlineTemplate: true })
            .content
        }
      }
    ]
  })

  try {
    const { default: ArchivePreview } = await server.ssrLoadModule('virtual:archive-preview-test')
    const mount = async (props) => {
      const host = makeNode('root')
      const app = renderer.createApp(() => h(ArchivePreview, props))
      app.mount(host)
      await nextTick()
      return textContent(host)
    }

    const listing = await mount({
      entries: [
        { name: '材料/run.csv', size: 8, is_dir: false },
        { name: 'empty/', size: 0, is_dir: true }
      ],
      truncated: true,
      limit: 500
    })
    assert.match(listing, /材料\/run\.csv/)
    assert.match(listing, /8 B/)
    assert.match(listing, /empty\//)
    assert.match(listing, /仅显示前 500 项，完整内容请下载后查看/)

    const complete = await mount({ entries: [{ name: 'a.pdf', size: 1536, is_dir: false }] })
    assert.match(complete, /1\.5 KB/)
    assert.doesNotMatch(complete, /仅显示前/)

    const empty = await mount({ entries: [] })
    assert.match(empty, /压缩包内没有文件/)
  } finally {
    await server.close()
  }
})
