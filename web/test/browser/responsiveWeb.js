// playwright-cli -s=synlora-responsive run-code --filename=web/test/browser/responsiveWeb.js
// prettier-ignore
async (page, screenshot = async () => {}) => {
  const origin = 'http://localhost:5173'
  // 夹具路径相对仓库根：请在仓库根目录启动 playwright-cli。
  const FIXTURES = 'web/test/browser/fixtures'
  const document = {
    name: '响应式文件预览验收与特别长的研究记录文件名称.md',
    path: '/响应式文件预览验收与特别长的研究记录文件名称.md',
    is_dir: false,
    size: 120
  }
  const agent = { id: 'default-chatbot', name: '科研助手', is_builtin: true }
  const thread = { id: 'responsive-thread', title: '移动端对话验收', agent_id: agent.id }
  const researchFile = {
    node_id: 'asset:responsive',
    type: 'ASSET',
    label: '科研目录验收.md',
    parent_id: 'chain:responsive',
    data: { readiness: 'L2_READABLE' }
  }
  const researchPdf = {
    node_id: 'asset:responsive-pdf',
    type: 'ASSET',
    label: '科研验收.pdf',
    parent_id: 'chain:responsive',
    data: { readiness: 'L2_READABLE' }
  }
  const runId = 'responsive-run'
  const todos = Array.from({ length: 24 }, (_, index) => ({
    id: String(index),
    content: '研究待办 ' + (index + 1),
    status: 'pending'
  }))
  let submittedMessage
  let terminal = false
  let resumeStream
  let completeRun
  const streamReady = new Promise((resolve) => { resumeStream = resolve })
  const runCompleted = new Promise((resolve) => { completeRun = resolve })
  let role = 'user'
  await page.context().route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname
    if (path === '/api/system/health') {
      await route.fulfill({ json: { status: 'ok' } })
      return
    }
    if (path === '/api/system/info') {
      await route.fulfill({ json: { organization: { name: 'Synlora', avatar: '/favicon.svg' } } })
      return
    }
    if (path === '/api/system/config') {
      await route.fulfill({ json: {
        plane_workspace_tree_enabled: true, plane_data_reference_enabled: true
      } })
      return
    }
    if (path === '/api/v1/plane/research-space') {
      await route.fulfill({ json: { nodes: [
        { node_id: 'chain:responsive', type: 'CHAIN', label: '科研验收课题' },
        researchFile,
        researchPdf
      ], scope: 'mine' } })
      return
    }
    if (path.startsWith('/api/v1/plane/data-nodes/')) {
      // 节点 ID 里的冒号在路径中被编码为 %3A。
      if (decodeURIComponent(path).includes(researchPdf.node_id)) {
        await route.fulfill({
          path: `${FIXTURES}/pdf-render-sample.pdf`,
          contentType: 'application/pdf'
        })
        return
      }
      await route.fulfill({ contentType: 'text/markdown', body: '# 科研文件\n科研文件预览正文' })
      return
    }
    if (path === '/api/auth/me') {
      await route.fulfill({
        json: { id: 1, uid: 'responsive-test', username: '页面验收', role }
      })
      return
    }
    if (path === '/api/chat/threads' || path === '/api/projects') {
      await route.fulfill({ json: path === '/api/chat/threads' && submittedMessage ? [thread] : [] })
      return
    }
    if (path === '/api/chat/thread' || path === '/api/chat/thread/' + thread.id) {
      await route.fulfill({ json: thread })
      return
    }
    if (path === '/api/agent/runs' && route.request().method() === 'POST') {
      submittedMessage = route.request().postDataJSON()
      await route.fulfill({ json: { run_id: runId, status: 'dispatched' } })
      return
    }
    if (path === '/api/agent/runs/' + runId + '/events') {
      await streamReady
      const event = {
        payload: { chunk: {
          status: 'loading',
          stream_event: {
            type: 'message_delta', message_id: 'assistant', content: '横屏后继续接收流式消息'
          }
        } }
      }
      await route.fulfill({
        contentType: 'text/event-stream',
        body: 'id: 1-0\nevent: message\ndata: ' + JSON.stringify(event) + '\n\n'
      })
      return
    }
    if (path === '/api/agent/runs/' + runId) {
      await runCompleted
      await route.fulfill({ json: { run: { id: runId, status: 'completed' } } })
      return
    }
    if (path === '/api/chat/thread/' + thread.id + '/history') {
      await route.fulfill({ json: {
        thread,
        runs: terminal ? [{ id: runId, status: 'completed' }] : [],
        history: terminal ? [
          { id: 'user', type: 'human', content: submittedMessage.query, run_id: runId },
          { id: 'assistant', type: 'ai', content: '移动端最终回答', run_id: runId }
        ] : []
      } })
      return
    }
    if (path === '/api/chat/thread/' + thread.id + '/state') {
      await route.fulfill({ json: { agent_state: { todos: terminal ? todos : [] } } })
      return
    }
    if (path === '/api/agent' || path === '/api/agent/default-chatbot') {
      await route.fulfill({ json: path === '/api/agent' ? { agents: [agent] } : { agent } })
      return
    }
    if (path === '/api/workspace/tree') {
      await route.fulfill({ json: { entries: [document] } })
      return
    }
    if (path === '/api/workspace/file') {
      await route.fulfill({ contentType: 'text/markdown', body: '# 研究记录\n文件预览正文' })
      return
    }
    if (path === '/api/workspace/search') {
      await route.fulfill({ json: { entries: [document] } })
      return
    }
    await route.fulfill({ json: {} })
  })
  const assertFits = async () => {
    const { clientWidth, scrollWidth } = await page.locator('html').evaluate((element) => ({
      clientWidth: element.clientWidth,
      scrollWidth: element.scrollWidth
    }))
    if (scrollWidth > clientWidth) {
      throw new Error('页面横向溢出：' + scrollWidth + ' > ' + clientWidth)
    }
  }

  // pdf.js 真正画出内容：画布由 pdf.js 设定尺寸、存在 alpha>0 的非白像素，且没有进入错误视图。
  // 只看 RGB 会把尚未绘制的透明画布（RGBA 全 0）误判成有内容。
  const assertPdfRendered = async (scope) => {
    await page.locator(`${scope} canvas.pdf-canvas`).first().waitFor()
    await page.waitForFunction((selector) => {
      const canvas = window.document.querySelector(selector)
      if (!canvas?.style.width || canvas.width < 200 || canvas.height < 200) return false
      const { width, height } = canvas
      const data = canvas.getContext('2d').getImageData(0, 0, width, height).data
      let ink = 0
      for (let y = 0; y < height && ink < 200; y += 4) {
        for (let x = 0; x < width; x += 4) {
          const offset = (y * width + x) * 4
          if (data[offset + 3] > 0 && (data[offset] < 200 || data[offset + 1] < 200 || data[offset + 2] < 200)) ink += 1
        }
      }
      return ink >= 200
    }, `${scope} canvas.pdf-canvas`)
    const errorView = page.locator(`${scope} .pdf-error-view`)
    if (await errorView.count()) throw new Error('PDF 预览进入错误视图：' + (await errorView.innerText()))
  }
  await page.setViewportSize({ width: 320, height: 700 })
  await page.goto(origin + '/login')
  await page.getByPlaceholder('UID或手机号').fill('responsive-test')
  await page.getByLabel('密码', { exact: true }).fill('fixture-password')
  await assertFits()
  await screenshot('phone-login')
  await page.addInitScript(() => localStorage.setItem('user_token', 'responsive-test'))
  await page.goto(origin + '/agent')
  await page.locator('.app-layout').waitFor()
  await assertFits()
  const menu = page.getByRole('button', { name: '打开导航' })
  const composer = page.locator('.mention-editor[contenteditable="true"]')
  await composer.fill('横屏前输入的草稿')
  const assertComposerFits = async (bottom = page.viewportSize().height) => {
    const editor = await composer.boundingBox()
    const send = await page.getByRole('button', { name: '发送消息' }).boundingBox()
    if (!editor || !send || editor.x < 0 || send.x + send.width > page.viewportSize().width
      || send.y + send.height > bottom + 1) {
      throw new Error('输入区或发送按钮超出可见区域')
    }
  }
  await page.waitForFunction(() => window.document.querySelector('.app-layout--phone'))
  await assertComposerFits()
  await page.evaluate(() => {
    const viewport = window.visualViewport
    Object.defineProperty(viewport, 'height', { configurable: true, value: 480 })
    Object.defineProperty(viewport, 'offsetTop', { configurable: true, value: 64 })
    viewport.dispatchEvent(new Event('resize'))
  })
  await page.waitForFunction(() => {
    const box = window.document.querySelector('.app-layout')?.getBoundingClientRect()
    return box?.height === 480 && box?.top === 64
  })
  await assertComposerFits(544)
  await page.evaluate(() => {
    delete window.visualViewport.height
    delete window.visualViewport.offsetTop
    window.visualViewport.dispatchEvent(new Event('resize'))
  })
  await page.setViewportSize({ width: 844, height: 390 })
  await menu.waitFor()
  await assertFits()
  if ((await composer.textContent()) !== '横屏前输入的草稿') {
    throw new Error('旋转屏幕后草稿丢失')
  }
  await composer.fill('第一行\n第二行\n第三行\n第四行\n第五行')
  await page.evaluate(() => {
    const viewport = window.visualViewport
    Object.defineProperty(viewport, 'height', { configurable: true, value: 200 })
    viewport.dispatchEvent(new Event('resize'))
  })
  await page.waitForFunction(() => window.document.querySelector('.app-layout')?.clientHeight === 200)
  await assertComposerFits(200)
  await page.evaluate(() => {
    delete window.visualViewport.height
    window.visualViewport.dispatchEvent(new Event('resize'))
  })
  await composer.fill('横屏前输入的草稿')
  await page.setViewportSize({ width: 390, height: 844 })
  await assertComposerFits()
  const greetingOffset = await page.locator('.chat-greeting-input h1').evaluate((heading) => {
    const title = heading.getBoundingClientRect()
    const content = heading.closest('.chat-main').getBoundingClientRect()
    const dock = heading.closest('.chat-main').querySelector('.bottom').getBoundingClientRect()
    return title.top + title.height / 2 - (content.top + dock.top) / 2
  })
  if (Math.abs(greetingOffset) > 8) {
    throw new Error('手机欢迎语偏离正文中心：' + Math.round(greetingOffset) + 'px')
  }
  await screenshot('phone-chat')
  const streamRequest = page.waitForRequest('**/api/agent/runs/' + runId + '/events?*')
  await page.getByRole('button', { name: '发送消息' }).click()
  await streamRequest
  if (submittedMessage.query !== '横屏前输入的草稿' || submittedMessage.thread_id !== thread.id) {
    throw new Error('发送请求与草稿或当前会话不匹配')
  }
  await page.setViewportSize({ width: 844, height: 390 })
  resumeStream()
  await page.getByText('横屏后继续接收流式消息', { exact: true }).waitFor()
  terminal = true
  completeRun()
  await page.getByText('移动端最终回答', { exact: true }).waitFor()
  const stateEntry = page.getByRole('button', { name: '状态', exact: true })
  await stateEntry.focus()
  await page.keyboard.press('Enter')
  const statePanel = page.locator('#agent-state-panel')
  const closeState = statePanel.getByRole('button', { name: '返回对话' })
  await page.waitForFunction(() => window.document.activeElement?.getAttribute('aria-label') === '返回对话')
  const lastTodo = statePanel.getByText('研究待办 24', { exact: true })
  await lastTodo.scrollIntoViewIfNeeded()
  const [todoBox, panelBox] = await Promise.all([lastTodo.boundingBox(), statePanel.boundingBox()])
  if (todoBox.y + todoBox.height > panelBox.y + panelBox.height) {
    throw new Error('状态列表最后一项无法滚动到可见范围')
  }
  await closeState.press('Escape')
  await page.waitForFunction(() => window.document.activeElement?.getAttribute('aria-label') === '状态')
  const fileEntry = page.getByRole('button', { name: '科研空间', exact: true })
  await fileEntry.press('Enter')
  await page.locator('#agent-file-panel').getByRole('button', { name: '返回对话' }).press('Escape')
  await page.waitForFunction(() => window.document.activeElement?.classList.contains('file-entry-btn'))
  await menu.click()
  const navigation = page.getByRole('dialog', { name: '导航' })
  await navigation.getByText('页面验收', { exact: true }).scrollIntoViewIfNeeded()
  await navigation.getByText('页面验收', { exact: true }).click()
  await page.getByText('切换到深色模式', { exact: true }).click()
  await page.waitForFunction(() => localStorage.getItem('theme') === 'dark')
  await screenshot('phone-landscape-dark')
  await navigation.getByRole('button', { name: 'Close' }).click()
  await navigation.waitFor({ state: 'hidden' })
  await page.setViewportSize({ width: 390, height: 844 })
  await menu.click()
  await navigation.waitFor()
  await page.waitForFunction(() => window.document.activeElement?.closest('[aria-labelledby]'))
  await page.keyboard.press('Escape')
  await navigation.waitFor({ state: 'hidden' })
  await page.waitForFunction(() => window.document.activeElement?.getAttribute('aria-label') === '打开导航')
  await menu.click()
  await navigation.getByRole('link', { name: '科研空间' }).waitFor()
  await page.waitForFunction(() => window.document.activeElement?.closest('[aria-labelledby]'))
  if (await navigation.getByRole('link', { name: '数据总览' }).count()) {
    throw new Error('给普通用户展示了数据总览')
  }
  await screenshot('phone-navigation')
  await navigation.getByRole('link', { name: '科研空间' }).click()
  await page.waitForURL('**/workspace')
  await navigation.waitFor({ state: 'hidden' })
  await assertFits()
  const researchRow = page.getByText(researchFile.label, { exact: true })
  await page.getByRole('button', { name: '搜索科研空间' }).click()
  const researchSearch = page.getByRole('searchbox', { name: '搜索科研空间' })
  await researchSearch.fill(researchFile.label)
  await researchRow.click()
  const researchDetail = page.locator('.research-space-detail')
  await researchDetail.getByText('科研文件预览正文').waitFor()
  await page.waitForFunction(() => window.document.activeElement?.getAttribute('aria-label') === '返回文件列表')
  await page.keyboard.press('Escape')
  await researchDetail.waitFor({ state: 'hidden' })
  await researchRow.click()
  await researchDetail.getByText('科研文件预览正文').waitFor()
  await page.waitForFunction(() => {
    const detail = window.document.querySelector('.research-space-detail')
    return detail && !detail.getAnimations().length
  })
  const detailBox = await researchDetail.boundingBox()
  for (const action of await researchDetail.locator('.detail-actions button').all()) {
    const box = await action.boundingBox()
    if (!box || box.x < detailBox.x || box.x + box.width > detailBox.x + detailBox.width) {
      throw new Error('科研详情操作被裁切')
    }
  }
  await screenshot('phone-research-preview')
  await researchDetail.getByRole('button', { name: '返回文件列表' }).click()
  await researchRow.waitFor()
  // PDF：先看详情内嵌预览（用户最初看到空白的路径），再「放大」——手机上必须占满视口，
  // 且 pdf.js 真正画出内容（旧内核空白页回归）。
  const researchSearchToggle = page.getByRole('button', { name: '搜索科研空间' })
  if ((await researchSearchToggle.getAttribute('aria-expanded')) !== 'true') {
    await researchSearchToggle.click()
  }
  await researchSearch.fill(researchPdf.label)
  await page.getByText(researchPdf.label, { exact: true }).click()
  await researchDetail.getByRole('button', { name: '放大' }).waitFor()
  await assertPdfRendered('.research-space-detail')
  await researchDetail.getByRole('button', { name: '放大' }).click()
  const pdfModal = page.locator('.plane-node-preview-modal')
  await assertPdfRendered('.plane-node-preview-modal')
  await page.waitForFunction(() => {
    const modal = window.document.querySelector('.plane-node-preview-modal .ant-modal')
    return modal && !modal.getAnimations().length
  })
  const pdfModalBox = await pdfModal.locator('.ant-modal').boundingBox()
  if (!pdfModalBox || Math.abs(pdfModalBox.x) > 1 || Math.abs(pdfModalBox.y) > 1
    || Math.abs(pdfModalBox.width - 390) > 1 || Math.abs(pdfModalBox.height - 844) > 1) {
    throw new Error('手机上 PDF 放大弹窗没有占满视口：' + JSON.stringify(pdfModalBox))
  }
  await assertFits()
  await screenshot('phone-pdf-preview')
  // 同一弹窗转到桌面：恢复 94vw 垂直居中、86vh 高，重绘后页面仍可见。
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.waitForFunction(() => {
    const canvas = window.document.querySelector('.plane-node-preview-modal canvas.pdf-canvas')
    return canvas && parseFloat(canvas.style.width) > 1000
  })
  await assertPdfRendered('.plane-node-preview-modal')
  const desktopPdfBox = await pdfModal.locator('.ant-modal').boundingBox()
  if (!desktopPdfBox || Math.abs(desktopPdfBox.width - 1440 * 0.94) > 1
    || Math.abs(desktopPdfBox.y + desktopPdfBox.height / 2 - 450) > 1
    || desktopPdfBox.height < 900 * 0.86) {
    throw new Error('桌面上 PDF 放大弹窗没有恢复居中限宽：' + JSON.stringify(desktopPdfBox))
  }
  await screenshot('desktop-pdf-preview')
  await page.setViewportSize({ width: 390, height: 844 })
  await page.waitForFunction(() => {
    const canvas = window.document.querySelector('.plane-node-preview-modal canvas.pdf-canvas')
    return canvas && parseFloat(canvas.style.width) < 500
  })
  await assertPdfRendered('.plane-node-preview-modal')
  const pdfModalBoxAgain = await pdfModal.locator('.ant-modal').boundingBox()
  if (!pdfModalBoxAgain || Math.abs(pdfModalBoxAgain.width - 390) > 1 || Math.abs(pdfModalBoxAgain.height - 844) > 1) {
    throw new Error('切回手机后 PDF 放大弹窗没有占满视口：' + JSON.stringify(pdfModalBoxAgain))
  }
  await pdfModal.locator('.preview-actions').getByRole('button', { name: '关闭' }).click()
  await pdfModal.waitFor({ state: 'hidden' })
  await researchDetail.getByRole('button', { name: '返回文件列表' }).click()
  await researchRow.waitFor()
  await page.getByRole('button', { name: '文件来源' }).click()
  const sources = page.getByRole('dialog', { name: '文件来源' })
  await sources.getByRole('button', { name: '全部文件' }).click()
  await sources.waitFor({ state: 'hidden' })
  await page.getByText(document.name, { exact: true }).click()
  const preview = page.getByRole('dialog', { name: '文件预览' })
  await preview.getByText('文件预览正文', { exact: true }).waitFor()
  await assertFits()
  await screenshot('phone-file-preview')
  await page.setViewportSize({ width: 844, height: 390 })
  await preview.getByText('文件预览正文', { exact: true }).waitFor()
  await preview.getByRole('button', { name: '编辑' }).click()
  const draft = '旋转后继续编辑的内容'
  await preview.locator('textarea').fill(draft)
  await page.setViewportSize({ width: 1440, height: 900 })
  const desktopEditor = page.locator('.workspace-preview-panel textarea')
  await desktopEditor.waitFor()
  if ((await desktopEditor.inputValue()) !== draft) throw new Error('切回桌面后丢失文件编辑草稿')
  await page.setViewportSize({ width: 844, height: 390 })
  await preview.locator('textarea').waitFor()
  if ((await preview.locator('textarea').inputValue()) !== draft) {
    throw new Error('切回手机后丢失文件编辑草稿')
  }
  await page.setViewportSize({ width: 1440, height: 900 })
  await desktopEditor.waitFor()
  const desktopSidebar = page.locator('.app-layout > .header')
  await desktopSidebar.getByRole('link', { name: '新建对话' }).click()
  await page.waitForURL('**/agent')
  await page.setViewportSize({ width: 390, height: 844 })
  await menu.waitFor()
  await preview.waitFor({ state: 'hidden' })
  await menu.click()
  await navigation.getByRole('link', { name: '科研空间' }).click()
  await page.waitForURL('**/workspace')
  await page.setViewportSize({ width: 844, height: 390 })
  await preview.getByText('文件预览正文', { exact: true }).waitFor()
  await preview.getByRole('button', { name: '关闭预览' }).click()
  await preview.waitFor({ state: 'hidden' })
  await page.getByText(document.name, { exact: true }).waitFor()
  const searchTrigger = page.locator('.compact-navigation').getByRole('button', { name: '搜索' })
  await searchTrigger.click()
  const search = page.getByRole('dialog', { name: '搜索对话' })
  await search.waitFor()
  const searchBox = await search.evaluate((element) => ({
    width: element.offsetWidth, height: element.offsetHeight
  }))
  if (searchBox.width < 840 || searchBox.height < 380) {
    throw new Error('手机横屏搜索没有充满视口')
  }
  await page.waitForFunction(() => {
    const overlay = window.document.querySelector('.global-search-overlay')
    return overlay && getComputedStyle(overlay).opacity === '1' && !overlay.getAnimations().length
  })
  await screenshot('phone-landscape-search')
  for (let index = 0; index < 14; index += 1) {
    await page.keyboard.press('Tab')
    const focusedInside = await search.evaluate((element) =>
      element.contains(window.document.activeElement))
    if (!focusedInside) throw new Error('搜索弹层的焦点移到了背景')
  }
  await page.keyboard.press('Escape')
  await search.waitFor({ state: 'hidden' })
  await page.waitForFunction(() => window.document.activeElement?.getAttribute('aria-label') === '搜索')
  await searchTrigger.click()
  const fileTab = search.getByRole('tab', { name: '文件' })
  await fileTab.press('Enter')
  await page.getByRole('textbox', { name: '搜索文件' }).fill('预览')
  await page.getByRole('button', { name: /响应式文件预览验收/ }).click()
  await preview.getByText('文件预览正文', { exact: true }).waitFor()

  await page.goto(origin + '/dashboard')
  await page.waitForURL('**/agent')
  await page.goto(origin + '/extensions')
  await page.setViewportSize({ width: 320, height: 700 })
  await menu.click()
  await navigation.getByText('页面验收', { exact: true }).click()
  await page.getByRole('menuitem', { name: '设置', exact: true }).click()
  const closeSettings = page.getByRole('button', { name: '关闭设置' })
  await closeSettings.waitFor()
  await assertFits()
  await closeSettings.click()
  await closeSettings.waitFor({ state: 'hidden' })
  for (const width of [320, 390, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 })
    if (width < 768) await page.locator('.app-layout--phone .compact-navigation').waitFor()
    else if (width < 1024) await page.locator('.compact-navigation--rail').waitFor()
    else await desktopSidebar.waitFor()
    await assertFits()
  }
  await screenshot('desktop-extensions')
  role = 'admin'
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto(origin + '/agent-manage')
  await page.getByRole('heading', { name: '智能体管理', exact: true }).waitFor()
  await assertFits()
  await menu.click()
  if (await navigation.getByRole('link', { name: '数据总览' }).count()) {
    throw new Error('普通管理员的导航显示了数据总览')
  }
  role = 'superadmin'
  await page.goto(origin + '/dashboard')
  await page.getByRole('heading', { name: '数据总览' }).waitFor()
  await assertFits()
  await menu.click()
  await navigation.getByRole('link', { name: '数据总览' }).waitFor()
}
