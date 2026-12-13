import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

const treeUtils = await import('../../src/utils/planeTree.js')

const CHAIN = '22222222-2222-4222-8222-222222222222'
const OTHER = '33333333-3333-4333-8333-333333333333'

function fixture() {
  return [
    { node_id: 'workspace:w', type: 'WORKSPACE', label: '公共工作区', children: [`chain:${CHAIN}`, `chain:${OTHER}`] },
    {
      node_id: `chain:${CHAIN}`,
      type: 'CHAIN',
      label: '课题 A',
      parent_id: 'workspace:w',
      plane_object: { id: CHAIN },
      children: [
        'stage:s1',
        'stage:s2',
        'stage_material:m1',
        'experiment:e1',
        'external_asset:x1',
        'experiment_attachment:att1',
        'asset:a1',
        'chain_upload:u1',
        'reservation:r1',
        'stage_material:orphan'
      ],
      data: { owner_name: '王同学', status: 'ACTIVE' }
    },
    {
      node_id: 'stage:s1',
      type: 'STAGE',
      label: 'LITERATURE_REVIEW',
      parent_id: `chain:${CHAIN}`,
      plane_object: { id: 's1' },
      data: { stage_code: 'LITERATURE_REVIEW', sort_order: 1, status: 'APPROVED' }
    },
    {
      node_id: 'stage:s2',
      type: 'STAGE',
      label: '选题',
      parent_id: `chain:${CHAIN}`,
      plane_object: { id: 's2' },
      data: { stage_code: 'TOPIC_SELECTION', sort_order: 2, status: 'NOT_STARTED' }
    },
    {
      node_id: 'stage:s3',
      type: 'STAGE',
      label: '开题',
      parent_id: `chain:${CHAIN}`,
      plane_object: { id: 's3' },
      data: { stage_code: 'OPENING', sort_order: 6, status: 'IN_PROGRESS' }
    },
    {
      node_id: 'stage_material:m1',
      type: 'STAGE_MATERIAL',
      label: 'paper.pdf',
      parent_id: `chain:${CHAIN}`,
      data: { stage_id: 's1', readiness: 'L2_READABLE' }
    },
    {
      node_id: 'stage_material:orphan',
      type: 'STAGE_MATERIAL',
      label: 'README.md',
      parent_id: `chain:${CHAIN}`,
      data: { stage_id: 'gone', readiness: 'L0_STORAGE' }
    },
    {
      node_id: 'experiment:e1',
      type: 'EXPERIMENT',
      label: '实验 #1',
      parent_id: `chain:${CHAIN}`,
      plane_object: { id: 'e1' }
    },
    {
      node_id: 'external_asset:x1',
      type: 'EXTERNAL_ASSET',
      label: 'nmr.csv',
      parent_id: `chain:${CHAIN}`,
      data: { experiment_id: 'e1' }
    },
    {
      node_id: 'experiment_attachment:att1',
      type: 'EXPERIMENT_ATTACHMENT',
      label: 'note.txt',
      parent_id: `chain:${CHAIN}`,
      data: { experiment_id: 'e1', readiness: 'L2_READABLE' }
    },
    {
      node_id: 'asset:a1',
      type: 'ASSET',
      label: 'run.csv',
      parent_id: `chain:${CHAIN}`,
      data: { readiness: 'L1_SEARCHABLE' }
    },
    { node_id: 'chain_upload:u1', type: 'CHAIN_UPLOAD', label: 'up.pdf', parent_id: `chain:${CHAIN}` },
    { node_id: 'reservation:r1', type: 'RESERVATION', label: '预约 · 设备', parent_id: `chain:${CHAIN}` },
    {
      node_id: `chain:${OTHER}`,
      type: 'CHAIN',
      label: '课题 B',
      parent_id: 'workspace:w',
      plane_object: { id: OTHER },
      children: [],
      data: { owner_name: '李同学' }
    }
  ]
}

const find = (list, title) => list.find((node) => node.title === title)
const titles = (list) => list.map((node) => node.title)

test('展示树把材料挂到阶段、把实验数据挂到实验，并折叠未开始的空阶段', () => {
  const tree = treeUtils.buildResearchTree(fixture(), { scope: 'group' })
  const root = tree[0]
  assert.equal(root.title, '公共工作区')
  // 非「我的」范围：课题按负责人排序。
  assert.deepEqual(titles(root.children), ['课题 B', '课题 A'])
  const chain = find(root.children, '课题 A')
  assert.equal(chain.kind, 'chain')
  assert.deepEqual(titles(chain.children), ['文献调研', '开题', '未开始的阶段', '实验记录', '数据文件', '课题上传', '仪器预约', '阶段材料'])

  const literature = find(chain.children, '文献调研')
  assert.equal(literature.kind, 'stage')
  assert.equal(literature.count, 1)
  assert.deepEqual(titles(literature.children), ['paper.pdf'])

  const pending = find(chain.children, '未开始的阶段')
  assert.deepEqual(titles(pending.children), ['选题'])

  const experiments = find(chain.children, '实验记录')
  // 分组计数是组内条目数（一条实验记录），不是其下数据文件数。
  assert.equal(experiments.count, 1)
  const experiment = find(experiments.children, '实验 #1')
  assert.deepEqual(titles(experiment.children), ['nmr.csv', 'note.txt'])

  // 孤儿材料（阶段已不在树里）归入「阶段材料」而不是丢失。
  assert.deepEqual(titles(find(chain.children, '阶段材料').children), ['README.md'])
  // 数据文件计数：材料 2 + 外链 1 + 附件 1 + 资产 1 + 上传 1。
  assert.equal(chain.count, 6)
})

test('显示未开始阶段时不再折叠，空分组不渲染', () => {
  const tree = treeUtils.buildResearchTree(fixture(), { showPendingStages: true })
  const chain = find(tree[0].children, '课题 A')
  assert.equal(find(chain.children, '未开始的阶段'), undefined)
  assert.deepEqual(titles(chain.children).slice(0, 3), ['文献调研', '选题', '开题'])

  const bare = [{ node_id: 'workspace:w', type: 'WORKSPACE', label: 'W', children: [] }]
  assert.deepEqual(titles(treeUtils.buildResearchTree(bare)), ['W'])
})

test('搜索保留命中路径的祖先并给出需要展开的节点', () => {
  const tree = treeUtils.buildResearchTree(fixture())
  const hit = treeUtils.filterResearchTree(tree, 'nmr')
  assert.equal(hit.tree.length, 1)
  assert.deepEqual(titles(hit.tree[0].children[0].children[0].children), ['实验 #1'])
  assert.deepEqual(hit.expandKeys, [`experiment:e1`, `chain:${CHAIN}:experiments`, `chain:${CHAIN}`, 'workspace:w'])

  const owner = treeUtils.filterResearchTree(tree, '李同学')
  assert.deepEqual(titles(owner.tree[0].children), ['课题 B'])

  assert.deepEqual(treeUtils.filterResearchTree(tree, '不存在的词').tree, [])
  assert.equal(treeUtils.filterResearchTree(tree, '').tree, tree)
})

test('引用文本：数据节点带 node 句柄，课题与阶段带范围句柄，其余节点不可引用', () => {
  const nodes = fixture()
  const byId = new Map(nodes.map((node) => [node.node_id, node]))
  const material = byId.get('stage_material:m1')
  material.data.asset_id = 'a9'
  material.data.version = 2
  // node 是解析句柄；新引用不再重复携带 asset_id。
  assert.equal(treeUtils.formatPlaneDataMention(material), '[数据: paper.pdf | node=stage_material:m1 | version=2]')
  assert.equal(treeUtils.formatPlaneDataMention(byId.get('external_asset:x1')), '[数据: nmr.csv | node=external_asset:x1]')
  assert.equal(treeUtils.formatPlaneScopeMention(byId.get(`chain:${CHAIN}`)), `[课题: 课题 A | chain=${CHAIN}]`)
  assert.equal(
    treeUtils.formatPlaneScopeMention(byId.get('stage:s1')),
    `[阶段: 文献调研 | chain=${CHAIN} | stage=LITERATURE_REVIEW]`
  )
  assert.equal(treeUtils.planeNodeMention(byId.get('experiment:e1')), '')
  assert.equal(treeUtils.planeNodeMention(byId.get('reservation:r1')), '')
  assert.equal(treeUtils.planeNodeMention(byId.get('workspace:w')), '')
  assert.equal(treeUtils.isPlaneAssetNode(byId.get('experiment_attachment:att1')), true)

  byId.get('asset:a1').label = 'a]b|c.pdf'
  assert.equal(treeUtils.formatPlaneDataMention(byId.get('asset:a1')), '[数据: a b c.pdf | node=asset:a1]')
})

test('引用解析：切分消息、识别不可解析的旧引用、删除 chip 对应原文', () => {
  const text = '请看 [数据: a.pdf | node=asset:1 | version=3] 和 [课题: X | chain=c] 以及 [数据: 旧 | asset_id=o | version=2]'
  const segments = treeUtils.splitPlaneReferenceSegments(text)
  assert.equal(segments.filter((segment) => segment.kind === 'plane').length, 3)
  assert.equal(segments.map((segment) => segment.text || segment.raw).join(''), text)

  const references = treeUtils.parsePlaneReferences(text)
  assert.deepEqual(
    references.map((reference) => [reference.kind, reference.resolvable]),
    [['data', true], ['chain', true], ['data', true]]
  )
  assert.equal(references[0].nodeId, 'asset:1')
  assert.equal(references[0].version, '3')
  assert.equal(references[1].chainId, 'c')

  const removed = treeUtils.removePlaneReference(text, references[0].raw)
  assert.equal(removed, '请看 和 [课题: X | chain=c] 以及 [数据: 旧 | asset_id=o | version=2]')
  // 没有可识别字段的方括号只是普通文字。
  assert.deepEqual(treeUtils.parsePlaneReferences('普通消息 [数据: 见附件]'), [])
  assert.deepEqual(treeUtils.splitPlaneReferenceSegments('普通消息 [数据: 见附件]').map((s) => s.kind), ['text'])
})

test('状态与就绪度只用用户文案，阶段代码兜底成中文', () => {
  assert.deepEqual(treeUtils.planeStageStatus('IN_PROGRESS'), { label: '进行中', tone: 'blue' })
  assert.deepEqual(treeUtils.planeStageStatus('APPROVED'), { label: '已通过', tone: 'green' })
  assert.equal(treeUtils.planeStageStatus('UNKNOWN').label, '')
  assert.deepEqual(treeUtils.planeReadiness('L2_READABLE'), { label: 'AI 可读', tone: 'teal' })
  assert.equal(treeUtils.planeReadiness('L0_STORAGE').label, '仅存储')
  assert.equal(treeUtils.planeReadiness('L9_NOPE').label, '')
  assert.equal(treeUtils.planeNodeTitle({ type: 'STAGE', label: 'OPENING', data: { stage_code: 'OPENING' } }), '开题')
  assert.equal(treeUtils.planeNodeTitle({ type: 'STAGE', label: '自定义阶段名', data: { stage_code: 'OPENING' } }), '自定义阶段名')
  assert.equal(treeUtils.planeChainUrl('http://plane.test:3300/', 'public', 'abc'), 'http://plane.test:3300/public/research/chains/abc')
  assert.equal(treeUtils.planeChainUrl('', 'public', 'abc'), '')
})

test('对话空会话也能打开科研空间：入口不依赖线程，文件入口改名为科研空间', () => {
  const source = readFileSync(new URL('../../src/components/AgentChatComponent.vue', import.meta.url), 'utf8')
  assert.match(source, /Boolean\(currentChatId\.value\) \|\| Boolean\(configStore\.config\?\.plane_workspace_tree_enabled\)/)
  assert.match(source, /title="科研空间"/)
  assert.doesNotMatch(source, /title="查看文件"/)
  assert.match(source, /<PlaneReferenceTray/)
  assert.match(source, /appendPlaneReferenceTexts\(\[planeNodeMention\(node\)\]\)/)
})

test('树内「带入对话」按钮在两个入口都有监听：对话里写入输入框，工作区带着引用跳到对话', () => {
  const tree = readFileSync(new URL('../../src/components/PlaneTreeComponent.vue', import.meta.url), 'utf8')
  const panel = readFileSync(new URL('../../src/components/AgentPanel.vue', import.meta.url), 'utf8')
  const space = readFileSync(new URL('../../src/components/workspace/ResearchSpacePanel.vue', import.meta.url), 'utf8')
  // 按钮只发出 quote-node；行选中是另一条通道，不能互相替代。
  assert.match(tree, /@click\.stop="emit\('quote-node', node\.planeNode\)"/)
  assert.doesNotMatch(tree, /emit\('select-node', node\.planeNode\)/)
  assert.match(panel, /@quote-node="\(node\) => emit\('select-plane-node', node\)"/)
  assert.match(space, /@quote-node="quoteNode"/)
  const handler = space.slice(space.indexOf('const quoteNode = (node) =>'), space.indexOf('const copyValue'))
  assert.match(handler, /router\.push\(\{ name: 'AgentComp', query: \{ \.\.\.route\.query, prefill: mention \} \}\)/)
  // 分组与「未开始的阶段」是包装节点：选中不应把空节点送进详情面板。
  assert.match(tree, /if \(data\?\.planeNode\) emit\('select-node', data\.planeNode\)/)
})

test('对话右侧栏只有一个分区时不再重复「文件」标题，科研空间树走共享 store', () => {
  const source = readFileSync(new URL('../../src/components/AgentPanel.vue', import.meta.url), 'utf8')
  const sections = readFileSync(new URL('../../src/utils/agentPanelSections.js', import.meta.url), 'utf8')
  assert.match(sections, /title: '科研空间'/)
  assert.match(source, /v-if="hasExtraSections" class="panel-header side-panel__header"/)
  assert.match(source, /'tree-toolbar--header': !hasExtraSections/)
  const treeUsage = source.slice(source.indexOf('<PlaneTreeComponent'), source.indexOf('/>', source.indexOf('<PlaneTreeComponent')))
  assert.match(treeUsage, /:uid="userStore\.uid"/)
  // 选中行只查看；只有「带入对话」按钮才把引用写进输入框。
  assert.match(treeUsage, /@quote-node="\(node\) => emit\('select-plane-node', node\)"/)
  assert.doesNotMatch(treeUsage, /@select-node=/)
  assert.match(treeUsage, /compact/)
  assert.doesNotMatch(treeUsage, /:tree-data=/)
  assert.match(source, /:disabled="scope\.key === 'thread' && !threadId"/)
})

test('工作区侧栏收敛为科研空间与个人空间，上传入口只在个人空间出现', () => {
  const source = readFileSync(new URL('../../src/components/workspace/WorkspaceSidebar.vue', import.meta.url), 'utf8')
  assert.match(source, /v-if="activeKey !== 'research'" class="sidebar-actions"/)
  assert.match(source, /<span>个人空间<\/span>/)
  assert.match(source, /<span>全部文件<\/span>/)
  assert.match(source, /<span>智能体文件<\/span>/)
  assert.match(source, /<span>保存的产物<\/span>/)
  assert.doesNotMatch(source, /快速访问/)
  assert.doesNotMatch(source, /<span>个人文件<\/span>/)
  const view = readFileSync(new URL('../../src/views/WorkspaceView.vue', import.meta.url), 'utf8')
  assert.match(view, /return '个人空间'/)
})

test('科研空间 store 复用快照、按 viewer 回退范围并记住手动选择', async () => {
  const { createServer } = await import('vite')
  const memory = new Map()
  globalThis.localStorage = {
    getItem: (key) => memory.get(key) ?? null,
    setItem: (key, value) => memory.set(key, String(value)),
    removeItem: (key) => memory.delete(key)
  }
  const STUB_ID = '\0stub-plane-api'
  // 模块命名空间不可写：用插件把 store 依赖的 API 模块替换为可注入的桩。
  const server = await createServer({
    server: { middlewareMode: true, hmr: false },
    appType: 'custom',
    logLevel: 'error',
    plugins: [
      {
        name: 'stub-plane-api',
        // 先于 Vite 自带的解析器拿到别名后的绝对路径。
        enforce: 'pre',
        resolveId(source) {
          return /\/src\/apis\/plane_api(\.js)?$/.test(source) ? STUB_ID : null
        },
        load(id) {
          return id === STUB_ID
            ? 'export const planeApi = { getResearchSpaceTree: (params) => globalThis.__planeTreeStub(params) }'
            : null
        }
      }
    ]
  })
  try {
    const { useResearchSpaceStore } = await server.ssrLoadModule('/src/stores/researchSpace.js')
    const { createPinia, setActivePinia } = await import('pinia')
    setActivePinia(createPinia())

    const calls = []
    const payload = (scope, version) => ({
      scope,
      tree_version: version,
      nodes: [],
      viewer: {
        scopes: [{ value: 'mine', label: '我的' }, { value: 'group', label: '全组' }],
        default_scope: 'group'
      }
    })
    globalThis.__planeTreeStub = async ({ scope, refresh }) => {
      calls.push({ scope, refresh })
      return payload(scope || 'mine', calls.length)
    }

    const research = useResearchSpaceStore()
    // 首次拿到数据前不猜测范围：不能先闪出固定的三个 tab。
    assert.deepEqual(research.scopes, [])
    assert.equal(await research.ensureLoaded({ uid: 'u1' }), true)
    // 没有记忆时跟随 Plane 的默认范围：服务端先按默认返回「我的」，随后带默认范围重取一次。
    assert.equal(research.scope, 'group')
    assert.deepEqual(research.scopes.map((scope) => scope.value), ['mine', 'group'])
    assert.deepEqual(calls.map((call) => call.scope), [undefined, 'group'])
    assert.equal(research.loading, false)

    // 快照仍在有效期内：不重复请求。
    const before = calls.length
    assert.equal(await research.ensureLoaded({ uid: 'u1' }), true)
    assert.equal(calls.length, before)

    // 手动切换并记住；不在可用范围内的范围被拒绝。
    assert.equal(await research.setScope('mine', { uid: 'u1' }), true)
    assert.equal(research.scope, 'mine')
    assert.equal(memory.get('yuxi_plane_scope:u1'), 'mine')
    assert.equal(await research.setScope('mentoring', { uid: 'u1' }), false)

    // 强制刷新绕过前端复用窗口。
    calls.length = 0
    await research.refresh({ uid: 'u1' })
    assert.deepEqual(calls, [{ scope: 'mine', refresh: true }])

    // 记住的范围后来不可用：带着旧范围请求一次后，回到 Plane 给的默认范围重取。
    calls.length = 0
    globalThis.__planeTreeStub = async ({ scope }) => {
      calls.push({ scope })
      const viewer = { scopes: [{ value: 'group', label: '全组' }], default_scope: 'group' }
      return { ...payload(scope, 9), viewer }
    }
    assert.equal(await research.ensureLoaded({ uid: 'u1', force: true }), true)
    assert.equal(research.scope, 'group')
    assert.deepEqual(calls.map((call) => call.scope), ['mine', 'group'])

    // Plane 未返回 viewer（旧版本）：回落为三个固定范围，不触发默认范围回退。
    globalThis.__planeTreeStub = async () => ({ scope: 'mine', tree_version: 1, nodes: [] })
    await research.refresh({ uid: 'u2' })
    assert.deepEqual(research.scopes.map((scope) => scope.value), ['mine', 'mentoring', 'group'])
    assert.equal(research.scope, 'group')

    // 换号：上一个人的快照必须作废并按新用户重取，不能复用缓存。
    calls.length = 0
    globalThis.__planeTreeStub = async ({ scope }) => {
      calls.push({ scope })
      return payload(scope || 'mine', 20)
    }
    assert.equal(await research.ensureLoaded({ uid: 'someone-else' }), true)
    assert.equal(research.ownerUid, 'someone-else')
    assert.equal(calls.length, 2)

    // /workspace 批量引用通过共享 store 传递多条引用；换号时必须清空。
    research.setPendingReferences(['[数据: A | node=asset:1]', '', '[课题: B | chain=c1]'])
    assert.deepEqual(research.pendingReferences, ['[数据: A | node=asset:1]', '[课题: B | chain=c1]'])
    research.clearPendingReferences()
    assert.deepEqual(research.pendingReferences, [])
    research.setPendingReferences(['[阶段: C | chain=c1 | stage=OPENING]'])

    research.reset()
    assert.equal(research.hasData, false)
    assert.deepEqual(research.scopes, [])
    assert.equal(research.scope, '')
    assert.deepEqual(research.pendingReferences, [])

    // 请求失败：错误留在 store 里，下一次加载可重试。
    globalThis.__planeTreeStub = async () => {
      throw new Error('network down')
    }
    assert.equal(await research.refresh({ uid: 'u2' }), false)
    assert.equal(research.error, 'network down')
    assert.equal(research.loading, false)
  } finally {
    delete globalThis.localStorage
    delete globalThis.__planeTreeStub
    await server.close()
  }
})
