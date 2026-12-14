import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

function readSource(relativePath) {
  return readFileSync(new URL(relativePath, import.meta.url), 'utf8')
}

test('个人空间侧栏提供「对话产物」入口并指向 projects 目录', () => {
  const sidebar = readSource('../../src/components/workspace/WorkspaceSidebar.vue')

  assert.match(sidebar, /const conversationArtifactsPath = '\/projects'/)
  assert.match(sidebar, /quickAccessPaths = \[conversationArtifactsPath, savedArtifactsPath, agentsPath\]/)
  assert.match(sidebar, /<span>对话产物<\/span>/)
  assert.match(sidebar, /isSameOrChildPath\(currentPath, conversationArtifactsPath\)[\s\S]*?@click="\$emit\('select-path', conversationArtifactsPath\)"/)
})

test('个人空间文件列表显示后端下发的标题与说明，并接受自定义空状态', () => {
  const list = readSource('../../src/components/workspace/WorkspaceFileList.vue')

  assert.match(list, /row\.title \|\| row\.name/)
  assert.match(list, /v-if="entryDescription\(row\)"[\s\S]*?\{\{ entryDescription\(row\) \}\}/)
  assert.match(list, /conversation_updated_at \? `更新于 \$\{formatRelativeTime\(row\.conversation_updated_at\)\}` : ''/)
  assert.match(list, /emptyText: \{ type: String, default: '当前文件夹为空' \}/)
})

test('个人空间视图为对话产物与保存的产物提供解释性空状态和面包屑标签', () => {
  const view = readSource('../../src/views/WorkspaceView.vue')

  assert.match(view, /projects: '对话产物'/)
  assert.match(view, /还没有保存的产物/)
  assert.match(view, /交付物卡片/)
  assert.match(view, /还没有对话产物/)
  assert.match(view, /:empty-text="workspaceEmptyText"/)
  assert.match(view, /不是智能体定义/)
  assert.match(view, /skills\//)
  assert.match(view, /Object\.hasOwn\(WORKSPACE_BREADCRUMB_LABELS, segment\)/)
  assert.match(view, /directoryTitles\.value\[comparablePath\(path\)\]/)
})

test('对话目录树使用后端标题、按真实目录名识别 outputs/uploads，并在顶部说明工作目录位置', () => {
  const panel = readSource('../../src/components/AgentPanel.vue')

  assert.match(panel, /const rawName = buildDisplayName\(fullPath\)[\s\S]{0,80}const title = entry\?\.title \|\| rawName/)
  assert.match(panel, /PREFETCH_DIRECTORY_NAMES\.includes\(node\.rawName\)/)
  assert.match(panel, /HIDE_WHEN_EMPTY_NAMES\.includes\(node\.rawName\)/)
  assert.match(panel, /workdir_path/)
  assert.match(panel, /个人空间<span[\s\S]*?threadWorkdirPath\.startsWith\('projects\/'\)[\s\S]*?› 对话产物/)
  assert.match(panel, /nodeTooltip\(node\)/)
})
