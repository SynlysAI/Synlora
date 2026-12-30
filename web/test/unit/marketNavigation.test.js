import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import test from 'node:test'

const readSource = (path) => readFileSync(new URL(`../../src/${path}`, import.meta.url), 'utf8')

test('全局只保留一个市场入口，旧模板路径只承载已移除实例', () => {
  const layout = readSource('layouts/AppLayout.vue')
  const router = readSource('router/index.js')
  assert.equal((layout.match(/name: '市场'/g) || []).length, 1)
  assert.match(router, /path: '\/market'[\s\S]*name: 'MarketComp'/)
  assert.match(router, /path: ':listing_id'[\s\S]*name: 'MarketDetail'/)
  assert.match(router, /path: '\/bots\/archived'[\s\S]*BotArchiveView/)
  assert.match(router, /path: '\/bot-templates',\s*redirect: '\/bots\/archived'/)
  assert.doesNotMatch(router, /BotTemplatesView/)
  assert.equal(existsSync(new URL('../../src/views/BotTemplatesView.vue', import.meta.url)), false)
})

test('市场详情只保留决策信息和无配置正文的唯一主操作', () => {
  const detail = readSource('views/MarketDetailView.vue')
  const view = readSource('views/MarketView.vue')
  assert.match(detail, /它能做什么/)
  assert.match(detail, /使用时会发生什么/)
  assert.match(detail, /不会随作品复制/)
  assert.doesNotMatch(detail, /系统提示词|提示词正文|temperature|install_count/)
  assert.doesNotMatch(view, /安装量|评分|待审核/)
  assert.doesNotMatch(view, /分享现有作品/)
  assert.match(view, /loading && !listings\.length/)
  assert.match(view, /delete query\.share/)
  assert.match(view, /query: \{ from: browsePath \}/)
  assert.match(detail, /复制并编辑/)
  assert.match(detail, /启用 Bot/)
})

test('来源分享一次填写作品价值与范围，不要求填写提示词或配置', () => {
  const dialog = readSource('components/market/MarketShareDialog.vue')
  const shareConfig = readSource('components/ShareConfigForm.vue')
  assert.match(dialog, /一句职责/)
  assert.match(dialog, /使用示例 <small>可选<\/small>/)
  assert.match(dialog, /scope-keys="\['read_scope'\]"/)
  assert.match(dialog, /会话、事项、记忆、运行记录和登录凭证不会随作品复制/)
  assert.match(dialog, /取消分享只会停止新的发现和使用，已经创建的副本和实例不会被收回/)
  assert.doesNotMatch(dialog, /提示词正文/)
  assert.match(shareConfig, /marketApi\.listShareOptions\(\)/)
  assert.doesNotMatch(shareConfig, /apiAdminGet|getUserAccessOptions|getDepartments\(\)/)
})
