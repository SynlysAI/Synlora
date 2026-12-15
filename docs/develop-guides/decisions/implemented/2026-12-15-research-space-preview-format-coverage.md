# 科研空间预览格式补齐：旧版 Office、zip 清单与 TIFF

状态：implemented
类型：feature
Owner：backend/package/yuxi/utils/filepreview.py

## 问题

对生产科研树只读盘点（Plane 库 241 个未删除 study，按逻辑资产取最新版本）：701 个 pdf、29 个 docx、
5 个 pptx、1 个 xlsx、4 个 png、16 个 md、15 个 txt 均可预览；`.doc` 3 个资产 + 4 个课题上传（任务书、
中期检查表、预开题报告）、`.zip` 27 个资产（课程材料，10 个 >50 MB）、`.opju` 1 个全部被 Plane 原件
端点以 `415 unsupported_media_type` 拒绝。Synlora 侧 Office 转换集合只有 OOXML；TIFF 虽未出现在生产，
但当前会按 `image/tiff` 原样直出，浏览器无法渲染。

排查还发现 Plane 的 `validate_office_container` 对 `.doc/.xls/.ppt` 从未跑通：`_OfficeContainerReader`
缺少 `closed` 属性，olefile 0.47 打开目录流前探测 `fp.closed` 时抛 `AttributeError`，且不在捕获元组内。
生产真实 `.doc` 在内存里补上该属性后校验为 True，伪造字节为 False。

## 决策

### 实现方案

分工：格式识别与渲染由 `yuxi/utils/filepreview.py` 拥有，Office 转 PDF 与缓存由
`yuxi/workspace/preview.py` 拥有，Plane 原件白名单与容器校验由 Plane 的
`synlora_data_nodes.py`、`research/utils/files.py` 与 `preview/service.py` 拥有，前端清单由
`web/src/components/common/ArchivePreview.vue` 与 `web/src/utils/file_preview.js` 拥有。

**旧版 Office。** `.doc/.xls/.ppt` 加入 Synlora 的 Office→PDF 集合，与 docx 走同一条 LibreOffice 路径，
工作区、知识库与 Plane 三处预览同时生效。Plane 白名单追加对应 MS Office MIME，并继续按
`WordDocument` / `Workbook`|`Book` / `PowerPoint Document` 流校验真实 OLE 容器；`_OfficeContainerReader`
改为公共的 `BoundedContainerReader` 并补 `closed = False`，让该校验真正执行。

**zip 只列目录。** Plane 白名单放行 `application/zip`，`validate_content` 只解析中央目录。两仓库都用同一个
思路给 `zipfile` 一个累计读取量有硬预算的字节视图（2 MiB，含 EOCD 尾部扫描）：EOCD 的条目数只用来在
解析前给出准确原因（ZIP64、超过 2000 条），它可以被伪造，真正的内存边界是读取预算，超出即按目录过大/
损坏拒绝。随后最多展示 500 条 `{name, size, is_dir}`，未打 UTF-8 标志的条目名按 cp437→gb18030 还原中文；
注释与尾部多余字节与 `zipfile` 口径一致，照常接受。不解压、不提供包内文件；`canDownloadPreview` 只对
拿到原件字节或可另存为文本的正文开放下载，archive 载荷与空正文不再出现「下载」。超过 50 MB 的 zip 仍由
Plane 以 413 拒绝，Synlora 在保留 Plane 原因的同时始终追加「请在 Plane 中下载原件」。

**TIFF 转 PNG。** Plane 白名单放行 `image/tiff`，`validate_content` 用 PIL 校验格式、像素 ≤ 40M 与
`verify()`（不解码像素）。Synlora 用 Pillow 取首帧：16 位整型（含大端 `I;16B`）按 1/256、浮点按 0..1
线性压到 8 位后编码为 PNG；解码失败、像素超限或数据截断返回「不支持」提示。

文本解码、zip 目录解析与 TIFF 转码都是 CPU 密集操作，`preview_workspace_file` 与知识库预览改为
`asyncio.to_thread(render_preview, …)`，不阻塞事件循环。Plane 自身预览器对 zip/TIFF 仍为 unsupported。

## 替代方案

- **zip 下载直通或暂不支持**：下载直通只给按钮不给信息，暂不支持则 27 个课程材料包仍无任何反馈；
  改为列目录，10 个 >50 MB 的大包维持提示。
- **TIFF 等出现真实需求再做**：生产暂无样本，但浏览器不渲染且改动只依赖已有 Pillow，用户选择本期一并支持。
- **由 Plane 把旧版 Office/TIFF 转成 PDF/PNG 再下发**：Plane 的 document-converter 服务于自己的预览缓存，
  让它承担 Synlora 的格式职责会扩大契约面；Synlora 已有 LibreOffice 与 Pillow。
- **同时放开 HTML/SVG**：Plane 契约为活动内容安全明确排除，本次不改。
- **`.opju` 支持**：OriginLab 私有格式没有开源渲染器，维持不支持。

## 后果

- 知识库与工作区文件预览同时获得 `.doc/.xls/.ppt` 转 PDF、zip 清单与 TIFF 转 PNG；api 镜像继续依赖
  LibreOffice 与 Pillow，不新增依赖。
- ZIP64、超过 2000 条或中央目录超过 2 MiB 的压缩包拒绝预览；清单按中央目录顺序展示，不排序。
- `canDownloadPreview` 顺带修掉了既有行为：不支持/空正文不再提供一个下载空文本的按钮。
- 依赖 Plane 11.84.0 的白名单；旧版 Plane 对这些格式仍返回 415，Synlora 显示「格式不支持」。
  Plane 侧顺带修复了旧版 Office 上传校验抛 `AttributeError` 的既有缺陷。

## 验证

- 后端定向：`pytest test/unit/utils/test_filepreview.py test/unit/knowledge/test_office_pdf_preview.py
  test/unit/services/test_plane_data_preview_service.py test/unit/services/test_workspace_service.py
  test/unit/routers/test_plane_workspace_preview_router.py test/unit/config/test_preview_owner_boundaries.py`
  65 passed（本机有 soffice；无则 64 passed、1 skipped）：旧版 Office 作用域与真实 LibreOffice `.doc` 转 PDF、zip 清单
  （UTF-8/GBK 名、截断、注释与尾部字节、伪造 EOCD、目录预算、extract version 255、ZIP64、损坏）、
  TIFF（RGB/`I;16`/`I;16B`/浮点/调色板、多页取首帧、截断与超限）、Plane 服务层真实渲染管线、
  archive JSON 响应头与 413 引导文案。
- 负向控制：去掉 `_BoundedReader` 后伪造 EOCD 用例以 `supported is True` 失败；去掉异常元组里的
  `NotImplementedError` 后 extract version 255 用例以 `NotImplementedError` 逃出失败。
- 全量 `pytest test/unit -m "not slow"`：2950 passed，1 个既有无关失败
  `test_builtin_discovery.py::test_builtin_skill_tool_dependencies_resolve`（`deep-research 依赖未注册的工具
  web_search`，本机无 web_search provider，与本改动无关）。
- Plane：`test_files.py` + `test_synlora_data_nodes.py` 145 passed；去掉 `closed = False` 后 `.doc` 用例以
  `AttributeError` 失败；把 zip 分支换回普通 `BytesIO` 后伪造 EOCD 用例以 `DID NOT RAISE` 失败。
- 前端：`file_preview.test.js`、`archivePreview.test.js` 覆盖类型映射、archive 载荷 ready 且不可下载、
  清单渲染与截断提示；`pnpm run lint:check`、`pnpm run test:unit`（456 passed）、`pnpm run build` 通过。
- Not run：`test/integration/api/test_plane_data_preview_api.py` 需要运行中的 Compose 栈与沙盒凭证，
  本机未启动；真实页面验证待测试环境部署 Plane 11.84.0 与 Synlora 0.20.0.dev1 后补充。
