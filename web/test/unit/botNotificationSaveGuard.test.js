import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

import { createRenderer, h, nextTick } from 'vue'
import { compileScript, parse } from 'vue/compiler-sfc'
import { createServer } from 'vite'

const makeNode = (type) => {
  const node = {
    type,
    children: [],
    props: {},
    style: {},
    parent: null,
    text: '',
    value: '',
    checked: false
  }
  node.addEventListener = () => {}
  node.removeEventListener = () => {}
  return node
}

const renderer = createRenderer({
  createElement: makeNode,
  createText: (text) => ({ ...makeNode('text'), text }),
  createComment: (text) => ({ ...makeNode('comment'), text }),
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

const find = (node, predicate) => {
  if (predicate(node)) return node
  for (const child of node.children || []) {
    const match = find(child, predicate)
    if (match) return match
  }
  return undefined
}

const textContent = (node) =>
  [node.text, ...(node.children || []).map((child) => textContent(child))].join('')

const flush = async () => {
  await nextTick()
  await new Promise((resolve) => setTimeout(resolve, 0))
  await nextTick()
}

test('失效成员仍在选择中时保存被阻止且不调用更新接口', async () => {
  const source = readFileSync(
    new URL('../../src/components/bots/BotSettingsPanel.vue', import.meta.url),
    'utf8'
  )
  const component = compileScript(parse(source).descriptor, {
    id: 'bot-notification-save-guard-test',
    inlineTemplate: true
  }).content
  const stubs = {
    '@/components/BotAvatar.vue': 'bot-avatar-stub',
    '@/components/bots/BotAvatarPicker.vue': 'bot-avatar-picker-stub',
    '@/components/bots/BotNotificationResolution.vue': 'bot-notification-resolution-stub',
    '@/components/bots/BotNotificationSelector.vue': 'bot-notification-selector-stub',
    '@/components/bots/BotUnattendedApprovalStatus.vue': 'bot-unattended-approval-stub'
  }
  const server = await createServer({
    server: { middlewareMode: true, hmr: false },
    appType: 'custom',
    plugins: [
      {
        name: 'notification-save-guard-api',
        enforce: 'pre',
        resolveId(id) {
          if (id === 'virtual:notification-save-api') return `\0${id}`
          if (
            id === '@/apis/bot_api' ||
            id.endsWith('/src/apis/bot_api') ||
            id.endsWith('/src/apis/bot_api.js')
          ) {
            return '\0virtual:notification-save-api'
          }
        },
        load(id) {
          if (id === '\0virtual:notification-save-api') return 'export const botApi = {}'
        }
      },
      {
        name: 'notification-save-guard-components',
        enforce: 'pre',
        resolveId(id) {
          if (id === 'virtual:bot-settings-panel-guard') return `\0${id}`
          for (const [path, name] of Object.entries(stubs)) {
            const suffix = path.slice(2)
            if (
              id === path ||
              id.endsWith(`/src/${suffix}`) ||
              id.endsWith(`/src/${suffix.replace(/\.vue$/, '')}`)
            ) {
              return `\0virtual:${name}`
            }
          }
        },
        load(id) {
          if (id === '\0virtual:bot-settings-panel-guard') return component
          if (id === '\0virtual:bot-notification-selector-stub') {
            return `
              import { h } from 'vue'
              export default {
                props: ['modelValue'],
                emits: ['update:modelValue'],
                setup(props, { emit }) {
                  return () => h('button', {
                    type: 'button',
                    class: 'notification-selector-stub',
                    onClick: () => emit('update:modelValue', {
                      ...(props.modelValue || {}),
                      include_owner: true
                    })
                  }, 'selector')
                }
              }
            `
          }
          if (id.startsWith('\0virtual:bot-')) {
            return `
              import { h } from 'vue'
              export default {
                setup() {
                  return () => h('div', { class: 'component-stub' })
                }
              }
            `
          }
        }
      }
    ]
  })

  let app
  try {
    const { default: BotSettingsPanel } = await server.ssrLoadModule(
      'virtual:bot-settings-panel-guard'
    )
    const { botApi } = await server.ssrLoadModule('virtual:notification-save-api')
    const badUserId = '33333333-3333-4333-8333-333333333333'
    const instance = {
      instance_id: 'bot-notification-guard',
      revision: 1,
      visibility: 'personal',
      owner_uid: 'u1',
      can_manage: true,
      plane_workspace: { workspace_id: 'ws-1' },
      notification: {
        recipients: {
          mode: 'users',
          roles: [],
          user_ids: [badUserId],
          include_owner: false
        },
        escalation: { enabled: false, after_hours: 24, mode: 'owner', roles: [] },
        limits: { daily_cap: 5, cooldown_hours: 24 }
      },
      bot: { capabilities: { roles: [], requires_tools: [] }, surfaces: [] },
      display: { name: '通知测试' }
    }
    let resolveCalls = 0
    let updateCalls = 0
    botApi.getDefinition = async () => ({
      editable: true,
      origin: 'custom',
      bot: instance.bot,
      context: {}
    })
    botApi.listScopeOptions = async () => ({ units: [], requestable_units: [] })
    botApi.getGovernance = async () => ({ scope: { pending: false } })
    botApi.getNotificationSettings = async () => ({
      available: true,
      directory: {
        members: [{ user_id: badUserId, display_name: '已退出成员' }],
        selectors: [
          { key: 'owner', label: 'Bot 启用者', kind: 'dynamic', subject_required: false },
          { key: 'users', label: '指定成员', kind: 'members', subject_required: false }
        ],
        roles: []
      },
      current: {
        recipients: {
          available: true,
          enabled: true,
          recipients: [],
          skipped: [
            {
              user_id: badUserId,
              display_name: '已退出成员',
              reason: '已不是当前工作区成员',
              reason_code: 'workspace_membership_inactive'
            }
          ]
        },
        escalation: { available: true, enabled: false, recipients: [], skipped: [] }
      }
    })
    botApi.resolveNotificationSelection = async () => {
      resolveCalls += 1
      return {
        resolution: {
          available: true,
          recipients: [],
          skipped: [
            {
              user_id: badUserId,
              display_name: '已退出成员',
              reason: '已不是当前工作区成员',
              reason_code: 'workspace_membership_inactive'
            }
          ]
        }
      }
    }
    botApi.updateInstance = async () => {
      updateCalls += 1
      return instance
    }

    const host = makeNode('root')
    app = renderer.createApp(() =>
      h(BotSettingsPanel, {
        instance,
        projection: null,
        canManage: true,
        section: 'notifications'
      })
    )
    app.mount(host)
    await flush()
    await flush()

    const selector = find(host, (node) => node.props.class === 'notification-selector-stub')
    assert.ok(selector)
    selector.props.onClick()
    await nextTick()
    const form = find(host, (node) => node.type === 'form')
    assert.ok(form)
    await form.props.onSubmit({ preventDefault() {} })
    await flush()

    assert.equal(resolveCalls, 1)
    assert.equal(updateCalls, 0)
    assert.match(textContent(host), /已失去资格/)
    assert.match(textContent(host), /不会改投其他人/)
  } finally {
    app?.unmount()
    await server.close()
  }
})
