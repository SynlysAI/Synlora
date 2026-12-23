# 依赖审计：升级 pypdf、wcmatch 并 override domutils 到 4.1.2

状态：implemented
类型：bug-fix
Owner：web/pnpm-workspace.yaml

## 问题

2026-12-23 新披露的 4 条公告命中 `Dependency Supply Chain Audit`：`backend` 的 pypdf 6.21.4（GHSA-vxwm-8m4v-3m2w，high）与 wcmatch 11.2（GHSA-5fhc-4v76-7q52，medium ReDoS），以及 `web` 经 `markmap-lib → markmap-html-parser → cheerio@1.0.0` 传递引入的 domutils 3.2.2（GHSA-42h4-gpjh-8xhf 与 GHSA-67qx-9g9r-35qr，high）。前两项上游已有修复版本；domutils 的修复版本 4.x 是 ESM only 并移除了 deprecated 导出，而 cheerio 最新 1.2.0 仍依赖 `domutils ^3.2.2`，没有已发布版本支持 4.x。

## 决策

有修复版本的公告一律升级，不新增忽略。`backend/package/pyproject.toml` 把 `pypdf` 下限提到 `>=7.2.0`、`wcmatch` 提到 `>=13.0.0`，`uv lock` 解析到 pypdf 7.4.2、wcmatch 13.0.2（连带 bracex 3.4）。`web/pnpm-workspace.yaml` 新增 `domutils: 4.1.2` override，锁文件新增 domutils 4.1.2、dom-serializer 3.2.0、domhandler 6.0.1、domelementtype 3.0.0 四个条目；entities 9.0.0 在基线已存在，本次只新增对它的引用。

### 实现方案

本记录跨越两个事实 Owner：`backend/package/pyproject.toml` 拥有 Python 依赖约束，`web/pnpm-workspace.yaml` 拥有 Node 锁文件的解析约束；审计命令与忽略名单仍由 `.github/workflows/dependency-audit.yml` 拥有，本次未改。

`backend/package/pyproject.toml` 拥有 Python 依赖约束，`backend/uv.lock` 只保存解析结果；pypdf 的唯一 consumer 是 `yuxi.knowledge.parser.unified.pdfreader`，调用 `PdfReader` 与 `page.extract_text(extraction_mode="plain")`，这两个接口在 7.x 中保持不变。wcmatch 在仓库代码内没有直接 import，但仍是真实依赖：`deepagents 0.7.9` 声明 `wcmatch>=11.0`，13.0.2 满足该约束。`packages/yuxi-cli/uv.lock` 不含这两个包，无需改动。

`web/pnpm-workspace.yaml` 的 overrides 拥有 Node 锁文件的解析约束。domutils 4.1.2 不再 re-export `isTag`，而 cheerio-select 2.1.0 与 css-select 5.2.2 的 adapter 依赖 `DomUtils.isTag`，因此任何直接 `import 'cheerio'` 的 CSS 选择器调用在 4.1.2 下都会抛 `adapter.isTag is not a function`。本次接受这个不兼容，依据是运行时边界：`markmap-html-parser` 0.18.11 的 ESM 与 CJS 入口都只导入 `markmap-common`，把 cheerio-slim（含 parse5、htmlparser2、domutils 3.x、dom-serializer 2.x）整体内联进自己的 bundle；`web/src` 没有直接 import cheerio、domutils 或 htmlparser2。所以 `web/src/components/MindMapSection.vue` 的 `Transformer.transform` 路径在运行时不会加载 `.pnpm/domutils` 的任何版本，override 只改变锁文件与审计结果，不改变运行时行为。

## 替代方案

- 不 override domutils，改为忽略两条 GHSA。否决：上游已有修复版本 4.1.0+，与「有修复就升级、不新增忽略」的既定规则冲突。
- 把 cheerio 升到 1.2.0。否决：1.2.0 仍依赖 `domutils ^3.2.2`，公告仍然命中。
- 把 markmap 升到 `@markmap/*` 1.0。否决：上游整体迁移到新包名与 API，变更面远大于修复公告所需，且 PR #25 已明确不在范围内。
- 在 CI 中 `pnpm audit --ignore` 这两条公告。否决：理由同第一条。

## 后果

- `backend` 的 PDF 解析运行在 pypdf 7.x；`pdfreader` 的输出在 6.21.4 与 7.4.2 下逐字一致，加密文件仍抛 `FileNotDecryptedError`。
- `web` 的 cheerio 1.0.0 在 domutils 4.1.2 下运行于 peer 声明之外，且 CSS 选择器路径确定不兼容；当前没有 consumer 会触发，但这是一个潜伏的运行时边界。将来若有代码直接 import cheerio，或 markmap 升级后改为真正依赖 `cheerio` 包而非内联，必须同步把 cheerio/domutils 一起升级或删除 override，不能只升 markmap。cheerio 发布支持 domutils 4 的版本后应删除 `domutils` override。
- 本次没有新增忽略名单，PR #25 的 9 条无修复公告与复查日期 2027-01-21 保持不变。

## 验证

- `backend/`：`uv lock` 用 CI 同款 uv 0.12.6 生成，diff 仅 pypdf、wcmatch、bracex 三个包与两处 `requires-dist`；`uv sync --locked --group test` 与 `uv sync --frozen --group test` 均退出码 0。`uv audit --locked --no-dev` 不带 ignore 复现 9 条（全部为 PR #25 已知的 orjson/Pillow 无修复项，pypdf 与 wcmatch 的两条已消失）；CI 同款带 9 个 `--ignore` 的命令输出 `Found no known vulnerabilities`、退出码 0；`uv audit --script scripts/dependency-audit-fixtures/vulnerable.py` 仍以退出码 1 失败并输出 `aiohttp 3.14.1 has` 与 `GHSA-cq5v-8q36-5273`。`packages/yuxi-cli` 下 `uv audit --locked --no-dev` 退出码 0。
- `backend/`：注入 `WEB_SEARCH_PROVIDER=doubao` 与假 API key 后 `uv run --frozen --group test pytest test/unit -m "not slow" -q` 3119 个用例通过。用 pypdf 手工构造含英文、数字与空白页的 PDF，分别在 pypdf 6.21.4 与 7.4.2 下调用与 `pdfreader` 相同的 `extract_text(extraction_mode="plain")` 表达式，输出逐字一致；加密 PDF 在两个版本下均抛 `FileNotDecryptedError`。
- `web/`：`pnpm install --frozen-lockfile`、`pnpm build`、`pnpm run lint:check`、`pnpm run test:unit`（467 个用例）均退出码 0；`pnpm audit --audit-level=high --prod` 退出码 0，剩余 1 low + 4 moderate 未达阈值。锁文件 diff 为 domutils 3.2.2 → 4.1.2、新增 dom-serializer 3.2.0 / domhandler 6.0.1 / domelementtype 3.0.0 三个条目，以及对基线已有的 entities 9.0.0 的新引用，无 registry 地址。
- `web/`：用 Node 走 `markmap-lib` 的 `Transformer.transform`，对内联 HTML、实体、中文、emoji、畸形嵌套、table、SVG、void 元素、script、空输入等 11 组用例，在 domutils 3.2.2 与 4.1.2 下的输出 JSON 逐字节一致；`require.cache` 显示 transform 过程未加载任何 `domutils`、`cheerio`、`dom-serializer`、`htmlparser2` 模块。在 domutils 4.1.2 下直接调用 cheerio 的 `find`、`children`、`is`、`closest`、`html` 均抛 `adapter.isTag is not a function`，证实不兼容边界存在且未被 markmap 路径触发。domutils 3.2.2 与 4.1.2 两次 `pnpm build` 的 `MindMapSection` chunk sha256 完全相同。
- 仓库级：`python3 scripts/verify_engineering_contracts.py` 通过（82 decisions）；`python3 -m unittest scripts.test_verify_engineering_contracts` 64/64 通过；`git diff --check` 通过。
- CI：PR #27 的 9 个 check 全部通过，包括 `Python vulnerabilities and licenses`、`Node.js production vulnerabilities (web)`、`Node.js production vulnerabilities (docs)` 三个审计 job，以及 `Backend unit tests`、`Lint, unit and production build`、`Durable Task worker path`、`PostgreSQL, readiness and deterministic Agent path`、`PowerShell security environment contract`、`Owner-local decisions and gate wiring`。
- 独立 Review：已在 PR #27 由不继承开发上下文的 Reviewer 在隔离 worktree 中对 a6fb0c43 与 develop 0da48afc 完成，无阻断问题。Reviewer 独立复现了 `uv lock --check`、不带 ignore 的 `uv audit` 只剩 9 条 orjson/Pillow、带 9 个 ignore 为 0 且负向控制仍失败、web audit 基线 2 high → head 0 high、domutils 运行时加载 0 个相关模块且 11 组输入输出逐字节一致、MindMapSection chunk sha256 相同、直接调用 cheerio 抛 `adapter.isTag is not a function`、真实 `pdfreader` 在 pypdf 6.21.4 与 7.4.2 下的输出与异常类型一致，以及 backend 3119 / web 467 / gate 82 decisions 64 单测通过。
