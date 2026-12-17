// 使用已登录开发环境：playwright-cli -s=<session> run-code --filename=web/test/browser/toolApprovalCompactPanel.js
// 文件内容由 CLI 作为函数表达式执行，不添加前导分号。
//
// 覆盖移动端 compact 布局：审批弹窗出现时自动收起状态/科研空间侧栏，审批未处理时
// 不能重新打开侧栏，拒绝/允许按钮可点击。通过拦截 checkpoint state 返回伪造的
// human_approval_required，不依赖真实模型；脚本自建并清理测试对话。
// prettier-ignore
async (page) => {
  const check = (condition, message) => {
    if (!condition) throw new Error(message)
  }
  const web = 'http://localhost:5173'
  await page.setViewportSize({ width: 390, height: 844 })
  const fakeState = {
    agent_state: {},
    interrupt: {
      status: 'human_approval_required',
      run_id: 'fake-run-id',
      approval: {
        action_requests: [{ name: 'execute', args: { command: 'echo approval-test' } }],
        review_configs: [{ action_name: 'execute' }]
      }
    }
  }

  const createThread = async () =>
    page.evaluate(async () => {
      const { apiPost } = await import('/src/apis/base.js')
      const data = await apiPost('/api/chat/thread', {
        request_id: crypto.randomUUID(),
        agent_id: 'default-chatbot',
        title: '审批弹窗回归测试',
        metadata: {}
      })
      return data.id
    })

  const deleteThread = async (threadId) =>
    page.evaluate(async (id) => {
      const { apiDelete } = await import('/src/apis/base.js')
      try {
        await apiDelete(`/api/chat/thread/${id}`)
      } catch {
        // 清理失败不改变回归结论，测试对话可手工删除。
      }
    }, threadId)

  const runScenario = async (threadId, panelTrigger, panelVisibleSelector) => {
    let release
    const gate = new Promise((resolve) => (release = resolve))
    const handler = async (route) => {
      await gate
      await route.fulfill({ json: fakeState })
    }
    await page.route(`**/api/chat/thread/${threadId}/state*`, handler)

    try {
      await page.goto(`${web}/agent/${threadId}`)
      await page.waitForTimeout(1500)
      // checkpoint 响应仍被 gate 阻塞，此时审批尚未出现，先打开侧栏复现真实场景。
      await page.locator(panelTrigger).first().click()
      await page.waitForTimeout(500)
      const openedBeforeApproval = await page.locator(panelVisibleSelector).count()
      check(openedBeforeApproval === 1, `测试前置失败：侧栏未打开 ${panelTrigger}`)

      release()
      await page.waitForSelector('.approval-modal', { timeout: 30000 })
      await page.waitForTimeout(1000)

      const openAfterApproval = await page.locator(panelVisibleSelector).count()
      check(openAfterApproval === 0, `审批到达后侧栏未自动收起：${panelVisibleSelector}`)
      check(
        !(await page.evaluate(() => document.querySelector('.chat-main').hasAttribute('inert'))),
        '审批弹窗可见时 chat-main 仍为 inert'
      )
      const approveHit = await page.evaluate(() => {
        const btn = document.querySelector('.approval-modal .btn-approve')
        const rect = btn.getBoundingClientRect()
        return (
          document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2) === btn
        )
      })
      check(approveHit, '允许按钮被其他元素遮挡')
      const rejectHit = await page.evaluate(() => {
        const btn = document.querySelector('.approval-modal .btn-reject')
        const rect = btn.getBoundingClientRect()
        return (
          document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2) === btn
        )
      })
      check(rejectHit, '拒绝按钮被其他元素遮挡')

      // 审批未处理时重新点击入口不应重新打开侧栏。
      await page.locator(panelTrigger).first().click()
      await page.waitForTimeout(500)
      const reopened = await page.locator(panelVisibleSelector).count()
      check(reopened === 0, `审批未处理时侧栏仍可重新打开：${panelVisibleSelector}`)

      return { openedBeforeApproval, openAfterApproval, reopened, approveHit, rejectHit }
    } finally {
      release()
      await page.unroute(`**/api/chat/thread/${threadId}/state*`, handler)
    }
  }

  const threads = []
  try {
    const stateThread = await createThread()
    threads.push(stateThread)
    const fileThread = await createThread()
    threads.push(fileThread)
    const state = await runScenario(
      stateThread,
      'button[aria-label="状态"]',
      '#agent-state-panel.is-visible'
    )
    const file = await runScenario(
      fileThread,
      'button[aria-label="科研空间"]',
      '#agent-file-panel.is-visible'
    )
    return { state, file }
  } finally {
    for (const threadId of threads) {
      try {
        await deleteThread(threadId)
      } catch {
        // 清理失败不改变回归结论，测试对话可手工删除。
      }
    }
  }
}
