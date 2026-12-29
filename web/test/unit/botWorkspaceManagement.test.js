import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

const panel = readFileSync(
  new URL('../../src/components/bots/BotWorkspaceBindingPanel.vue', import.meta.url),
  'utf8'
)
const templates = readFileSync(
  new URL('../../src/views/BotTemplatesView.vue', import.meta.url),
  'utf8'
)
const createDialog = readFileSync(
  new URL('../../src/components/bots/BotCreateDialog.vue', import.meta.url),
  'utf8'
)
const settingsView = readFileSync(
  new URL('../../src/views/BotSettingsView.vue', import.meta.url),
  'utf8'
)

test('工作区动作只在请求期间禁用，并沿用未完成操作的原编号与版本', () => {
  assert.doesNotMatch(panel, /:disabled="actionBusy"/)
  assert.equal((panel.match(/:disabled="Boolean\(actionBusy\)"/g) || []).length, 4)
  assert.match(panel, /if \(operation\?\.request_id\) return operation\.request_id/)
  assert.match(
    panel,
    /if \(Number\.isInteger\(operation\?\.expected_revision\)\) return operation\.expected_revision/
  )
  assert.match(
    panel,
    /getWorkspaceManagement\(\s*workspaceId\.value,\s*props\.instance\.instance_id\s*\)/
  )
})

test('模板库复用统一创建弹窗，工作区选项以实时可管理工作区为准', () => {
  assert.match(templates, /<BotCreateDialog/)
  assert.doesNotMatch(templates, /enableState/)
  assert.match(createDialog, /botApi\.listManageableWorkspaces\(\)/)
  assert.match(
    createDialog,
    /sourceMode\.value === 'template' && manageableWorkspaces\.value\.length > 0/
  )
  assert.match(createDialog, /option\.value === 'workspace' && !canCreateInWorkspace/)
})

test('导入现有智能体按 slug 读取详情，模板职责只读且已应用草稿直达实例', () => {
  assert.match(createDialog, /getAgentDetail\(agent\.agent_id \|\| agent\.slug \|\| agent\.id\)/)
  assert.match(createDialog, /<textarea[\s\S]*?:disabled="definitionLocked"/)
  assert.match(createDialog, /storedDraft\?\.applied_instance_id/)
})

test('失去管理员的工作区所有者默认进入只读工作区面板', () => {
  assert.match(settingsView, /visibleModules\.value\[0\]\?\.id \|\| 'profile'/)
})

test('下架尚未确认阻断时显示进行中状态，不误报已禁止新运行', () => {
  assert.match(panel, /unpublish_pending: '下架进行中'/)
  assert.match(panel, /unpublish_incomplete: '已禁止新运行，下架未完成'/)
  assert.doesNotMatch(panel, /blocking === true/)
})
