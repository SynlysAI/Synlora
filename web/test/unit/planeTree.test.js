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

test('@ 引用项按课题、阶段、文件排序；外部链接不提供预览', async () => {
  const server = await createServer({
    server: { middlewareMode: true, hmr: false },
    appType: 'custom'
  })
  try {
    const { buildPlaneMentionItems, isPlanePreviewableNode } = await server.ssrLoadModule(
      '/src/utils/planeTree.js'
    )
    const chain = {
      node_id: 'chain:c1',
      type: 'CHAIN',
      label: '课题 A',
      plane_object: { id: 'c1' },
      parent_id: 'workspace:w',
      data: { owner_name: '王同学' }
    }
    const stage = {
      node_id: 'stage:s1',
      type: 'STAGE',
      label: '选题',
      parent_id: 'chain:c1',
      plane_object: { id: 's1' },
      data: { stage_code: 'TOPIC_SELECTION' }
    }
    const asset = {
      node_id: 'asset:a1',
      type: 'ASSET',
      label: 'XRD.csv',
      parent_id: 'chain:c1',
      data: { asset_id: 'a1', version: 3 }
    }
    const material = {
      node_id: 'stage_material:m1',
      type: 'STAGE_MATERIAL',
      label: 'paper.pdf',
      parent_id: 'chain:c1',
      data: { stage_id: 's1' }
    }
    const external = {
      node_id: 'external_asset:x1',
      type: 'EXTERNAL_ASSET',
      label: '外链',
      parent_id: 'chain:c1',
      data: { access: { kind: 'EXTERNAL_REFERENCE' } }
    }

    const items = buildPlaneMentionItems([asset, external, material, stage, chain])
    assert.deepEqual(items.map((item) => item.kind), ['chain', 'stage', 'data', 'data', 'data'])
    assert.equal(items[0].label, '课题 A')
    assert.equal(items[0].description, '课题 · 王同学')
    assert.equal(items[1].description, '阶段 · 课题 A')
    const dataItems = items.filter((item) => item.kind === 'data')
    assert.deepEqual(
      dataItems.map((item) => item.label).sort(),
      ['XRD.csv', 'paper.pdf', '外链'].sort()
    )
    assert.equal(dataItems.find((item) => item.label === 'paper.pdf').description, '阶段材料 · 选题')

    assert.equal(isPlanePreviewableNode(asset), true)
    assert.equal(isPlanePreviewableNode(material), true)
    assert.equal(isPlanePreviewableNode(external), false)
    assert.equal(isPlanePreviewableNode(chain), false)
  } finally {
    await server.close()
  }
})
