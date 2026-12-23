# 依赖审计：升级可修复公告，按公告 ID 忽略无修复项

状态：implemented
类型：process
Owner：.github/workflows/dependency-audit.yml

## 问题

`Dependency Supply Chain Audit` 自 2026-12-14 起三个 job 全部失败，原因是锁文件中的依赖被新披露的安全公告命中，与任何具体提交无关。Node 侧 `vite` 与 `parse5`、`probe-image-size` 有修复版本；Python 侧 `orjson 3.12.0` 的 4 条 GHSA（含 PYSEC 别名共 8 条）与 `Pillow 13.0.0` 的 1 条 GHSA 在 `uv audit` 中均显示 `No fix versions available`，且两者已是各自最新版本。

## 决策

有修复版本的公告一律升级依赖，不配置忽略。`docs/` 通过 `pnpm-workspace.yaml` 中已有的 `vitepress>vite` override 把 vite 钉到 `7.3.8`；`web/` 把 `probe-image-size` 升到 `7.5.0`，并新增 `parse5: 8.1.1` override。

无修复版本的 9 条公告在 `Audit locked Python vulnerabilities` 步骤按公告 ID 用 `--ignore` 逐条忽略，不按包名整体忽略。每个 ID 旁边注释对应的包、公告和没有修复版本的原因，并写明复查日期 2027-01-21；到期后重新执行不带 ignore 的 `uv audit`，上游发布修复版本就升级并删除对应 `--ignore`。`Exercise Python audit negative control` 继续用 `aiohttp 3.14.1` 的 `GHSA-cq5v-8q36-5273` 证明审计仍然生效，aiohttp 与该 ID 不得进入 ignore 名单。

### 实现方案

`docs/pnpm-workspace.yaml` 与 `web/pnpm-workspace.yaml` 拥有各自锁文件的解析约束，`pnpm-lock.yaml` 只保存解析结果，不写入 registry 地址。`docs` 的 vitepress 1.6.4 依赖 `vite ^5.4.14`，vite 版本完全由 `vitepress>vite` override 决定；`web` 的 cheerio 1.0.0（最新 1.2.0 亦然）要求 `parse5 ^7.3.0`、`parse5-htmlparser2-tree-adapter ^7.1.0`、`parse5-parser-stream ^7.1.2`，没有支持 parse5 8 的版本，因此只把 `parse5` 顶到 `8.1.1`，adapter 与 parser-stream 保留 7.x。

`.github/workflows/dependency-audit.yml` 拥有审计命令与 ignore 名单。`uv audit` 把 GHSA 与同 CVE 的 PYSEC 条目并列输出，忽略 GHSA 后对应 PYSEC 条目随之消失；名单同时包含 PYSEC ID，保证 uv 改变去重行为时仍然生效，代价是 4 条 `does not match any vulnerability` 警告。`packages/yuxi-cli` 的锁文件不含 orjson 与 Pillow，其审计步骤保持无 ignore。

## 替代方案

- 升级 orjson 与 Pillow 到修复版本。否决：`uv audit` 显示 `No fix versions available`，orjson 3.13.0 与 Pillow 13.0.0 仍在受影响范围。
- 用 `--ignore-until-fixed` 代替 `--ignore`。否决：上游发布修复版本后该公告会被自动放行并让 CI 变红，但不会要求同步升级依赖，版本会停留在受影响区间；显式 `--ignore` 加复查日期能保证升级与删除名单在同一变更中完成。
- 在 CI 中按包名整体忽略 orjson 与 Pillow。否决：会掩盖这两个包将来新披露的公告。
- 把 cheerio、`parse5-htmlparser2-tree-adapter`、`parse5-parser-stream` 与 `domhandler` 一并升到 8.x。否决：cheerio 没有支持 parse5 8 的发布版本，跨越多个大版本引入的变更面远大于修复公告所需。

## 后果

- `web` 的 cheerio 在 `parse5 8.1.1` 下运行于 peer 声明之外；override 使 cheerio 的 peer 声明失效，`pnpm install` 不会对这种不匹配发出警告，因此无法依靠安装输出发现兼容性问题。cheerio 只使用 `parse`、`parseFragment`、`serializeOuter` 与 adapter 对象，这些接口在 8.x 中保持不变。cheerio 发布支持 parse5 8 的版本后应删除 `parse5` override。
- `markmap-lib`、`markmap-html-parser`、`markmap-view` 0.18.x 已被上游标记为 deprecated，本次只同步锁文件中的元数据，不升级到 `@markmap/*` 1.0。
- ignore 名单是会过期的维护表面；2027-01-21 之后必须复查，否则 CI 会在上游发布修复版本后继续放行受影响的依赖。

## 验证

- `docs/`：`pnpm audit --audit-level=high --prod --registry=https://registry.npmjs.org` 退出码 0；锁文件仅 vite 7.3.7 → 7.3.8 相关条目变化，无 registry 地址。
- `docs/`：`pnpm run build` 因 `product/agent-market-prototype.md` 与 `2026-12-21-agent-market-and-capability-summary.md` 的 2 个死链在 `origin/develop` 基线上同样失败；临时设置 `ignoreDeadLinks: true` 后 client + server bundle、页面渲染与 sitemap 全部通过，配置随后还原。
- `web/`：`pnpm audit --audit-level=high --prod --registry=https://registry.npmjs.org` 退出码 0，剩余 1 low + 4 moderate 未达阈值；`pnpm build`、`pnpm run lint:check`、`pnpm run test:unit`（467 个用例）均通过。
- `web/`：用 Node 直接走 `markmap-lib` 的 `Transformer.transform` 与 cheerio `load` 入口，内联 HTML、实体、中文与 emoji 均正确解析和序列化；独立 Reviewer 用文档、畸形嵌套、void 元素、实体、SVG、template、重复属性、fragment 与 table 上下文对比 parse5 7.3.0 与 8.1.1 的 cheerio 输出，逐字节一致。
- `backend/`：`uv audit --locked --no-dev` 复现 9 条、退出码 1；加 9 个 `--ignore` 后退出码 0。uv 0.11.15 与 CI 使用的 0.12.6 结果一致，`uv audit --script scripts/dependency-audit-fixtures/vulnerable.py` 仍以非 0 退出并输出 `aiohttp 3.14.1` 与 `GHSA-cq5v-8q36-5273`。
- `backend/`：注入 CI 同款 `WEB_SEARCH_PROVIDER=doubao` 与假 API key 后 `uv run --frozen --group test pytest test/unit -m "not slow" -q` 3119 个用例通过。
- 未验证：`docs/pnpm run build` 在修复死链前的正式构建；CI 的 `Dependency Supply Chain Audit` 三个 job 与 `Ruff Format Check`。
