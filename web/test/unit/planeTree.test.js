import assert from 'node:assert/strict'
import test from 'node:test'
import { createServer } from 'vite'

test('Plane 扁平节点转换成树并识别资产节点', async () => {
  const server = await createServer({
    server: { middlewareMode: true, hmr: false },
    appType: 'custom'
  })
  try {
    const { buildResearchTree, formatPlaneDataMention, isPlaneAssetNode } = await server.ssrLoadModule(
      '/src/utils/planeTree.js'
    )
    const nodes = [
      {
        node_id: 'student:1',
        type: 'STUDENT',
        label: '学生 A',
        parent_id: null,
        children: ['chain:1']
      },
      {
        node_id: 'chain:1',
        type: 'CHAIN',
        label: '课题 A',
        parent_id: 'student:1',
        children: ['asset:1']
      },
      {
        node_id: 'asset:1',
        type: 'ASSET',
        label: 'XRD.csv',
        parent_id: 'chain:1',
        children: [],
        data: { asset_id: 'a1', version: 3 }
      }
    ]

    // 顶层没有 WORKSPACE 时按载荷原样成树；资产节点归入课题下的「数据文件」分组。
    const tree = buildResearchTree(nodes)
    assert.equal(tree.length, 1)
    assert.equal(tree[0].key, 'student:1')
    assert.equal(tree[0].children[0].key, 'chain:1')
    const group = tree[0].children[0].children[0]
    assert.equal(group.kind, 'group')
    assert.equal(group.title, '数据文件')
    assert.equal(group.children[0].key, 'asset:1')
    assert.equal(group.children[0].isLeaf, true)

    assert.equal(isPlaneAssetNode(nodes[2]), true)
    assert.equal(isPlaneAssetNode(nodes[0]), false)
    assert.equal(formatPlaneDataMention(nodes[2]), '[数据: XRD.csv | node=asset:1 | version=3]')

    const childrenOnly = [
      { node_id: 'root', label: 'Root', children: ['child'] },
      { node_id: 'child', label: 'Child', children: [] }
    ]
    const childrenTree = buildResearchTree(childrenOnly)
    assert.equal(childrenTree.length, 1)
    assert.equal(childrenTree[0].children[0].key, 'child')

    const cyclic = [
      { node_id: 'a', label: 'A', children: ['b'] },
      { node_id: 'b', label: 'B', children: ['a'] }
    ]
    const cyclicTree = buildResearchTree(cyclic)
    assert.equal(cyclicTree.length, 0)

    const unresolved = [
      { node_id: 'root', label: 'Root', children: [] },
      { node_id: 'a', label: 'A', children: ['missing'], parent_id: 'root' }
    ]
    const unresolvedTree = buildResearchTree(unresolved)
    assert.equal(unresolvedTree.length, 1)
    assert.equal(unresolvedTree[0].children[0].key, 'a')
  } finally {
    await server.close()
  }
})
