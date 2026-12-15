# PDF 预览改用 pdf.js legacy 构建并显式暴露渲染失败

状态：implemented
类型：bug-fix
Owner：web/src/components/common/PdfPreview.vue

## 问题

手机浏览器（华为等自带浏览器，内核落后桌面 Chrome）打开科研空间、工作区与知识库里的 PDF 时，
页面卡片尺寸和页码都正常，但每一页都是空白。桌面 Chromium 上同一组件渲染正常。

原因有两层：`PdfPreview.vue` 动态导入的是 pdfjs-dist 6.2 的现代构建，它直接调用
`Promise.withResolvers`、`URL.parse`、`Math.sumPrecise`、`Uint8Array.fromBase64` 等 API 且不做特性检测，
旧内核在 worker 内解析页面资源时抛错；而 `renderSinglePage` 捕获渲染异常后只写 `console.error`，
用户看到的是一张尺寸正确却没有内容的画布，没有任何提示或重试入口。

## 决策

### 实现方案

- `PdfPreview.vue` 改为导入 `pdfjs-dist/legacy/build/pdf.mjs` 与 `legacy/build/pdf.worker.min.mjs?url`。
  legacy 构建是 pdf.js 面向旧浏览器的官方发布物，内置上述 API 的 polyfill；`GlobalWorkerOptions.workerSrc`、
  `cMapUrl: '/assets/pdfjs-cmaps/'` 与 HiDPI 缩放逻辑不变。工作区、知识库、科研空间三处 PDF 预览共用该组件，
  一处改动同时生效。
- `renderSinglePage` 捕获非 `RenderingCancelledException` 的渲染失败时写入
  `error = 'PDF 页面渲染失败，请重试'`，`renderAllPages` 据此停止后续页面；错误视图新增「重试」按钮，
  重新走 `loadPdf()`。尺寸变化触发的取消仍按取消处理，不算错误。
- 科研空间「放大」弹窗（`PlaneNodePreviewModal.vue`）在紧凑布局占满视口：`width: 100vw`、`centered=false`、
  body 高度取 `--app-viewport-height`（无则 `100dvh`）并带安全区 padding，关闭 antd 自带的 X，
  只保留工具栏的「关闭」——此前 X 在手机上正好盖住「关闭」；紧凑布局下工具栏按钮高度提升到 40px。
  桌面仍为 94vw / 86vh / maxWidth 1400px 居中。

## 替代方案

- 保留现代构建、自行引入 core-js polyfill：需要持续追赶 pdf.js 对新 API 的使用，且 Vite 只转译语法不注入
  polyfill，每个新 API 都是一次线上回归。
- 不改构建，只在错误提示里要求升级浏览器：用户无法在自带浏览器上升级内核，PDF 预览在手机上持续不可用。

## 后果

- 懒加载的 pdf.js 主库从 836KB 增至 1012KB，worker 从 1262KB 增至 1312KB（约 +50KB）；仅在首次打开 PDF 时下载。
- 渲染失败从静默空白变成可见错误与重试，便于真机排查；旧内核上的实际修复效果仍需真机回归。
- 「放大」弹窗在手机上占满视口，工具栏「复制引用 / 下载 / 关闭」保持可用；桌面布局不变，仅移除了与「关闭」重叠的右上角 X。

## 验证

- [单元测试](../../../../web/test/unit/pdfPreviewRender.test.js)断言组件只导入 legacy 构建且不再引用现代构建路径，
  并断言渲染失败分支写入错误、循环停止、错误视图提供重试；把导入改回 `pdfjs-dist` 即失败。
- [响应式浏览器用例](../../../../web/test/browser/responsiveWeb.js)用 2 页带文字与色块的 PDF 夹具走科研树 →
  详情 → 「放大」：先断言详情内嵌预览有内容，再在 390×844 下断言弹窗占满视口（宽高与位置）、`getImageData` 采样存在 alpha>0 的非白像素且未进入错误视图（只看 RGB 会把未绘制的透明画布误判为有内容）；切到 1440×900 断言恢复
  94vw 居中且页面仍可见；再切回手机关闭。
- 旧能力不存在：`pdfjs-dist` 现代构建的动态导入路径与 `import('pdfjs-dist')` 不再出现在组件源码中。
  重新引入条件：pdf.js 提供按特性检测自动回退的现代构建，且目标浏览器基线明确包含手机自带浏览器内核。
- 真机（华为浏览器、iOS Safari）未在本机验证；部署后需用同一 PDF 在手机上回归，若仍失败错误视图会给出明确原因。
