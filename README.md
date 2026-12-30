# Synlora

> **MetaWorkSpace：Always on Agent，link experiment and research**

Synlora 是面向科研团队的可私有部署智能体工作台。它把科研空间、实验数据、代码仓库、知识库与智能体运行时放进同一个工作区：智能体常驻在 `/workspace` 和每一次对话中，随时读取课题、阶段、实验与数据文件，把分析过程、结论和交付文件沉淀回工作区。Synlora 与 PiLab（Plane）科研工作区深度集成，共同构成 **MetaWorkSpace**。

[SynlysAI 官网](https://synlysai.xmuzc.com/) · [AI4MS 统一门户](https://ai4ms.xmuzc.com/) · [快速开始](docs/intro/quick-start.md) · [文档](docs/intro/project-overview.md) · [GitHub](https://github.com/SynlysAI/Synlora) · [English](README.en.md)

[![Version](https://img.shields.io/badge/version-0.32.0.dev2-1f6feb.svg)](backend/package/pyproject.toml)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Docker](https://img.shields.io/badge/Docker-2496ED?style=flat&logo=docker&logoColor=ffffff)](docker-compose.yml)

> Synlora 基于开源项目 [Yuxi](https://github.com/xerrors/Yuxi) 二次开发，品牌与产品方向独立演进。整体改名前沿用 Python 包名、Compose 服务名和环境变量前缀等技术标识符。[许可证](LICENSE)保留上游版权声明和 MIT 许可全文。

## Synlora 能做什么

- **MetaWorkSpace**：以课题为边界，把数据、代码、知识、实验记录和 Agent 运行固定到同一工作区。课题全景用一张工作区地图讲清「代码仓 → 阶段材料 → 固定数据版本 → 知识库索引 → AI 引用」，待处理事项、阶段覆盖与存储口径同屏可见。
- **Always on Agent**：智能体常驻 `/workspace` 与所有对话，空会话也能打开科研空间；Plane Agent Dock 的交互式会话与科研自动化按条件触发的后台 run 复用同一套运行时，长任务由后台 worker 执行并通过 SSE 回传过程。
- **智能体清单与定时运行**：每个智能体用一份清单声明自己出现在哪些入口（对话 / 定时）、需要哪些只读工具档位、承担哪类任务；Plane 的 Agent Dock 据此发现并切换智能体，或给发布定时入口的智能体设置定时计划。定时运行只装配 Plane 注入的只读工具，不加载命令执行、文件读写和交付。
- **连接实验与研究**：实验记录、实验附件、阶段材料与数据资产进入科研空间树；`@` 引用与批量引用把课题、阶段、文件带入对话，Agent 先读后答；原件支持 PDF、图片、文本与 Office 预览。
- **Knowledge**：高效、精准的 Agentic RAG 套件，上传文档，解析、分块和向量索引。
- **执行多步骤任务**：组合工具、MCP、Skills、子智能体和沙盒，产出可预览、可下载的文件。
- **连接知识图谱**：从 Milvus 知识库的文档块中抽取实体和关系，写入 Neo4j 并参与检索。
- **管理团队使用范围**：按用户、部门和共享范围管理知识库、智能体、Skills 和模型。
- **对比运行质量**：评估知识库的检索结果，也可以用 Langfuse Dataset 评估完整智能体任务。

## 快速启动

Synlora 完全基于 Docker 启动，服务和中间件主要包括：LangGraph、Vue、FastAPI、Milvus、Neo4j、PostgreSQL、MinIO、Redis、MinerU、PaddleX。

### 前置条件

安装 [Docker Engine](https://docs.docker.com/get-docker/) 和 Docker Compose，并准备一个可用的大模型 API。仓库的默认分支是 `main`，集成了 Plane 智能体清单与定时运行的改动在 `develop`。

### 1. 获取代码并初始化

```bash
git clone https://github.com/SynlysAI/Synlora.git
cd Synlora

# Linux/macOS
./scripts/init.sh

# Windows PowerShell
.\scripts\init.ps1
```

初始化脚本会创建 `.env`、读取 SiliconFlow API Key，并为 JWT、API Key 派生和 Sandbox provisioner 生成独立的安全密钥。也可以手动复制 `.env.template` 并填写这些值。

### 2. 启动开发环境

```bash
docker compose up --build -d
```

查看服务状态：

```bash
docker compose ps
curl --fail http://localhost:5050/api/system/ready
```

返回的 `status` 为 `ready` 后，打开 [http://localhost:5173](http://localhost:5173)，按页面提示初始化超级管理员并登录。API 文档位于 [http://localhost:5050/docs](http://localhost:5050/docs)。

从 v0.7.1 或 v0.7.2 升级到当前版本时，不能直接执行 `docker compose up`。请先阅读[生产部署与升级](docs/advanced/deployment.md)，在停机窗口完成备份和迁移。

### 3. 公网域名部署（web-prod）

`web-prod` 服务面向公网域名访问：nginx 托管前端生产构建产物，并在容器网络内反向代理 `/api` 与 `/minio`（SSE 已配置无缓冲）。它默认不随 `docker compose up -d` 启动，需显式启用 `public` profile：

```bash
docker compose --profile public up -d --build web-prod
```

注意：不带 profile 的 `docker compose down` 不会停止 web-prod，移除它需 `docker compose --profile public down`。

日常代码更新的生效方式：

- **后端**（`backend/`）：源码以 bind mount 挂载，api 由 `uvicorn --reload`、worker 由 `watchfiles` 热重载，保存即生效；修改 Python 依赖（`pyproject.toml` / `uv.lock`）时需重建镜像：`docker compose build api worker && docker compose up -d api worker`。
- **前端**（`web/`）：对局域网开发地址（5173，HMR）即时生效；对 web-prod 生效需重新执行上面的构建命令。

已部署的环境用 `./scripts/deploy.sh <test|prod>` 做日常更新：测试环境后端靠源码挂载热重载，生产环境重建镜像并重启 `web`；`--web` / `--backend` 只更新一端，`--skip-pull` 部署当前检出。脚本只覆盖不改 schema 的更新，检出的代码与数据库 schema 版本不一致时拒绝执行。沙盒 provisioner、生产 Compose 和 schema 变更的更新步骤见[日常更新代码](docs/advanced/deployment.md#日常更新代码)。

公网入口（域名、反向代理与反向隧道）属于部署环境配置，不在本仓库内维护。

## 文档导航

- [项目介绍](docs/intro/project-overview.md)：了解能力、概念和系统边界。
- [快速开始](docs/intro/quick-start.md)：从零启动本地环境。
- [模型配置](docs/intro/model-config.md)：接入聊天、嵌入和重排模型。
- [知识库教程](docs/intro/knowledge-base.md)：创建知识库并验证检索。
- [智能体开发](docs/agents/agents-config.md)：配置 Agent、工具和扩展。
- [Plane 科研自动化](docs/advanced/plane-integration.md)：对接 PiLab/Plane 的 Agent Dock、自动化运行与权限边界。
- [智能体清单与任务协议](https://github.com/SynlysAI/plane/blob/develop/docs/contracts/agent-integration/agent-manifest.v1.md)：Plane 与 Synlora 之间的清单、任务信封与调用协议（契约由 Plane 仓库 `develop` 分支的 `docs/contracts/agent-integration/agent-manifest.v1.md` 拥有）。
- [生产部署](docs/advanced/deployment.md)：部署、升级、备份和排障。
- [版本变更记录](docs/develop-guides/changelog.md)：查看已发布变更。

## 技术栈

| 层           | 技术                                   | 主要职责                                      |
| ------------ | -------------------------------------- | --------------------------------------------- |
| 前端         | Vue 3、Vite、Pinia、Ant Design Vue、G6 | 工作区、配置界面、知识导图与实时运行展示      |
| API 与运行时 | FastAPI、LangGraph、ARQ                | 请求接入、智能体编排和后台执行                |
| 持久化       | PostgreSQL                             | 业务状态、知识库元数据和 LangGraph checkpoint |
| 缓存与事件   | Redis                                  | 投递、短期事件、取消和缓存                    |
| 对象与检索   | MinIO、Milvus、Neo4j                   | 文件对象、向量索引和知识图谱                  |
| 文档处理     | MinerU、PaddleX、docling、RapidOCR     | 文档解析、版面分析和 OCR                      |
| 部署         | Docker Compose                         | 开发与单机部署拓扑                            |

各组件在运行链路中的职责见[项目介绍](docs/intro/project-overview.md)与[机制详解](docs/mechanisms/index.md)。

## 能力展示

Synlora 把科研上下文、知识、Agent 执行和团队治理放在一条完整链路中。以下按八个核心模块介绍系统能力：

| 模块                         | 解决的问题                           | 代表能力                                                          |
| ---------------------------- | ------------------------------------ | ----------------------------------------------------------------- |
| MetaWorkSpace 科研元工作空间 | 把实验、数据与课题连接到同一上下文   | 科研空间树、课题全景、`@` 引用、批量引用、原件预览、常驻 Agent    |
| 统一智能体工作台             | 在一个界面完成提问、执行与交付       | 多轮对话、知识库检索、任务状态、人工审批                          |
| 接入 Plane 的智能体清单      | 让 Plane 发现并调用合适的智能体      | 清单声明入口与任务角色、`@` 切换、定时运行、只读工具装配          |
| 知识库与 RAG                 | 为回答提供检索内容                   | 多格式入库、Embedding/Rerank、检索测试、RAG 评估                  |
| 知识图谱与知识导图           | 发现实体关系并浏览知识库文件结构     | 图谱构建、子图浏览、节点详情、文件元数据导图                      |
| 多智能体与扩展生态           | 把复杂任务拆给不同角色和工具         | SubAgents、Skills、MCP、Tools、Agent 配置                         |
| 沙盒工作区与文件产物         | 把对话结果变成可继续使用的文件       | 隔离文件系统、全部对话产物、在线预览、下载                        |
| 团队治理与运行管理           | 在多人环境中管理能力、权限和运行状态 | 多租户、用户与部门权限、扁平化模型列表、上下文自动压缩、Dashboard |

### 01 · MetaWorkSpace：Always on Agent，连接实验与研究

MetaWorkSpace 是 Synlora 与 PiLab（Plane）科研工作区共同构成的科研元工作空间。Plane 拥有组织、权限、课题、阶段与审批；Synlora 拥有模型、Agent 循环、工具执行与运行记录。两者通过科研空间树、数据引用、原件预览与 Agent Dock 连接，让「实验记录 → 阶段材料 → 数据版本 → 知识索引 → AI 引用」形成可追溯的闭环。

```mermaid
flowchart LR
    PLANE["PiLab / Plane<br/>课题 · 阶段 · 实验记录 · 审批"] --> TREE["Synlora 科研空间树"]
    TREE --> REF["@ 引用 / 批量引用"]
    REF --> AGENT["Always on Agent"]
    AGENT --> READ["读取数据 / 代码 / 知识"]
    READ --> OUT["分析结论 · 交付文件"]
    OUT --> PLANE
```

- **科研空间常驻 `/workspace`**：左侧导航直接展示 Plane 可见的研究树；范围由 Plane 按当前用户实时计算（我的 / 我指导的 / 全组或共享），tab 上显示范围计数与一句话定义，只有一个范围时不显示切换条；未绑定 Plane 的账号显示引导空态。
- **板块 → 小组 → 课题**：单工作区下隐藏冗余的 WORKSPACE 根，按基础研究、产业化、导师组等板块与课题小组编组；课题行始终显示负责人与文件数，空课题默认隐藏，未开始且没有材料的阶段默认折叠，两个开关都可逆。
- **课题 → 阶段 → 实验 → 数据**：树按阶段编组，阶段材料挂到阶段，实验外链与实验附件挂到实验；阶段名中文化，支持按课题、负责人、文件名搜索；`/workspace` 与对话右侧栏共享同一份按用户隔离的快照。
- **课题全景（Meta Workspace）**：在 PiLab 课题工作区汇总数据、代码与知识的固定版本全景——工作区地图、需要处理、阶段覆盖、存储与位置、云端 IDE 状态与知识库索引就绪度一屏可见，移动端同步适配。
- **仓库式课题工作区（PiLab 侧）**：一条研究链对应一个 StudyWorkspace，绑定私有 Git 仓库；在同一工作台浏览文件、分支、提交、合并请求、Agent 运行、数据资产与阶段证据。文本走 Git、中等二进制走 Git LFS、大型实验数据走不可变资产与 manifest；Synlora 沙箱与云端 code-server / JupyterLab 使用授权工作副本，停止运行环境后仍保留文件。
- **文档阅读区**：`/workspace` 右栏是可拖拽分栏（默认 50%，30%–80%，宽度持久化），文档头收纳类型/状态徽标、标题、紧凑元信息与「复制引用 / 去对话 / 放大 / 在 Plane 打开」操作；PDF 按容器宽度放大，预览弹窗最大 1400px。
- **原件预览**：数据文件支持 PDF、图片（含 TIFF）、文本/Markdown/CSV/JSON/XML/YAML、docx/pptx/xlsx 与旧版 doc/xls/ppt（Office 经 LibreOffice 转 PDF）的内嵌/全屏预览；zip 只列出目录清单，不解压。单文件上限 50 MB，预览写入访问台账与审计；节点 404 时自动刷新树并重试一次。
- **`@` 引用与批量引用**：输入框 `@` 可搜索课题、阶段和数据文件，选中后把引用原文插入光标；树内勾选多个节点可一次带入对话。原生对话装配 `plane_read_data_node` 与 `plane_list_chain_data` 两个只读工具，引用是数据而不是指令，Agent 逐个读取后再回答。
- **实验与研究链联动**：实验记录、实验附件、阶段材料、数据资产和预约信息进入数据热区；周报、首页动态与研究链数据看板在 PiLab 侧承接，Synlora 的 Agent 运行与引用读取写入同一套访问账本与审计事件。
- **实验与科研管理（PiLab 侧）**：研究链十三阶段、阶段直管行动项、材料快照、审批与评审；试剂与耗材的采购、库存与单据，仪器预约与任务下发（设备权限由 SpecLabOS 最终裁决）。
- **Always on Agent**：智能体常驻 `/workspace` 和所有对话，空会话也可打开科研空间；Plane Agent Dock 的交互式会话、科研自动化按条件触发的后台 run、人工审批与提问应答共用同一套会话与运行模型，长任务由后台 worker 执行并通过 SSE 回传过程。
- **权限边界**：Plane 对每次读取重算工作区门禁与课题可见性，不可见节点一律 404；Agent 运行成功不代替科研阶段审批，审批材料与可复现输入固定到 commit、blob、LFS OID 或资产 SHA-256。

### 02 · 接入 Plane 的智能体清单

Plane 不写死任何智能体。Synlora 的 `GET /api/agent` 为每个可见智能体返回一份清单（`manifest`）和来源（`origin`：预置 `preset` 或自建 `custom`），Plane 的 Agent Dock 据此决定一个智能体能否在对话里选用、能否设为定时任务，以及它承担哪类后台任务。清单只声明入口与能力，不授予会话或系统运行权限；授权、调度、结果落地和审计都在 Plane。

- **对话入口 `chat`**：在 Agent Dock 输入框键入 `@` 即可搜索并切换智能体，一个智能体对应一条会话和一份输入草稿；会话由 Synlora 创建并执行，Plane 只保存所选智能体并在建会话、发消息前回验它仍可用。
- **定时入口 `schedule`**：Plane 工作区管理员可在 Agent Dock 给发布定时入口的智能体设置周期与参数，Plane 按创建者本人的权限调度。Synlora 在创建会话、提交运行和 worker 执行前三处核对智能体当前仍发布该入口，不满足则拒绝。
- **定时运行只装配只读工具**：Plane 以 `surface=schedule` 创建的会话不注册任何本地工具（命令执行、文件读写、交付、记忆、待办、提问），只装配 Plane 统一 MCP 的只读工具；同一智能体在对话入口仍按交互式装配。
- **内置自动化预置**：`plane-alert-judge`（科研链预警判定）和 `plane-topic-patrol`（课题巡检）是代码拥有的预置，分别声明 `research_alert.action_match` 与 `research.topic_patrol` 角色；自建智能体不能占用内置角色。判定输出是 `plane-agent-result.v1` 结果信封，任务输入是 `plane-agent-task.v1` 任务信封。
- **自建定时清单**：Synlora 平台管理员（`superadmin`）可以给满足无人值守约束（`ChatbotAgent` 主智能体，工具、技能、预加载技能、子智能体、MCP、知识库为空）的自建智能体发布 `schedule`；其他管理者保存时返回 422。配置不满足约束时目录隐藏定时入口，提交与执行前都会复查。
- **科研后台授权按角色匹配**：Plane 的系统自动化会话要求实际智能体是声明了对应角色的可信预置，且配置满足无人值守约束；跨工作区、同名自建记录和改配后的预置都会被拒绝。

配置对齐、兼容面契约、运维排障与容量估算见[接入 Plane 科研自动化](docs/advanced/plane-integration.md)；清单字段与任务信封的定义由 Plane（PiLab）仓库 `develop` 分支的 `docs/contracts/agent-integration/agent-manifest.v1.md`（[智能体清单与任务协议 v1](https://github.com/SynlysAI/plane/blob/develop/docs/contracts/agent-integration/agent-manifest.v1.md)）拥有。

### 03 · 统一智能体工作台

用户可以在同一个对话界面里引用知识库文档、个人文件、扩展 Skill 或科研空间节点；查看任务执行状态，并在对话中获取回答或生成的文件。

- 支持使用 `@` 快速引入知识库、文件、特定 Skill 与科研空间节点。
- 展示任务拆解步骤、工具调用状态与上下文 Token 消耗。
- 支持预览和下载生成的文件产物。
- 对话右上角「科研空间」入口常驻，空会话也能打开。

![Synlora 统一智能体工作台](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260825145022410.png)

<details>
<summary><strong>展开详细截图：对话、执行状态与人工审批</strong></summary>

**长任务执行状态与过程追踪**

后台异步执行复杂任务时，界面会实时呈现智能体的思考链路、步骤计划、子任务状态与工具调用日志，不再让长任务变成黑盒等待。

![image-20260826195730155](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260826195730155.png)

**人工审批与交付卡片**

在执行涉及修改文件、调用外部高危接口等关键操作时，系统会弹出确认卡片等待人工审批；任务完成后自动汇总生成成果并提供交互式交付入口。

![人工审批与文件交付](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260825163940350.png)

</details>

### 04 · 知识库与 RAG

支持将团队各类资料集中管理并解析为结构化知识库。Agent 可以检索相关文档片段，作为回答问题的上下文。

- 集中管理文件与目录结构，实时查看解析进度、Chunk 切片与 Token 统计。
- 支持配置 Embedding 与 Rerank 算法，并在后台直接进行多路召回测试与调优。
- 内置 RAG 效果评估工具，通过实际问答集量化测试知识库检索与回答质量。

![image-20260830144756161](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260830144756161.png)

<details>
<summary><strong>展开详细截图：入库、检索与评估</strong></summary>

**文档解析与切片管理**

支持 PDF、Word、PPT、Excel、Markdown 等多种常见文档格式。内置 MinerU、PaddleX、RapidOCR 等解析引擎，提取文本、图片和表格内容并切分为 Chunk，生成向量索引供检索使用。

![文档入库与解析状态](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260825155256725.png)

**知识库类型与外部数据源**

除了开箱即用的本地向量知识库，系统还支持直接连接 Dify、Notion 等外部知识库服务，通过统一检索器供 Agent 调用。

![知识库类型](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260825155356171.png)

**检索测试与重排序（Rerank）**

提供直观的检索测试工作台。输入测试 Query 即可实时查看 Embedding 向量初筛得分、混合检索结果以及 Rerank 重排序后的分数变化，方便直观验证召回效果。

![image-20260830144827319](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260830144827319.png)

**RAG 效果评估**

支持构建专属的基准问答评估集，自动批量运行评测并输出检索召回率、答案相关性等量化指标，帮助快速发现知识盲区与配置短板。

![image-20260830144852289](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260830144852289.png)

自动生成单条 QA 和多跳 QA

![image-20260826200055381](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260826200055381.png)

![image-20260830144919806](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260830144919806.png)

![image-20260830144950126](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260830144950126.png)

</details>

### 05 · 知识图谱与知识导图

从非结构化文档中抽取实体与关系，构建知识图谱。既支持在交互式拓扑图谱中探索实体关联，也支持根据文件层级和主题元数据自动生成清晰的知识导图。

- 从知识库中自动抽取实体与关系，在 Milvus/Neo4j 中构建知识图谱索引。
- 支持按关键词搜索实体、点击节点查看属性详情，并高亮探索关联子图。
- 结合知识库文件元数据自动生成多层级知识导图，浏览知识库结构。

![image-20260830145027082](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260830145027082.png)

<details>
<summary><strong>展开详细截图：图谱构建、节点关系与知识导图</strong></summary>

**图谱构建与索引状态**

解析文档时自动执行实体识别与关系抽取，构建面向具体业务领域的知识图谱。可直观查看实体总数、关系边数量与构建进度。

![image-20260826200519930](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260826200519930.png)

**知识导图**

基于文件的目录结构、分类标签与元数据特征，自动生成结构化的主题脑图/知识导图，方便用户以树状脉络快速浏览海量知识内容。

![image-20260830145125067](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260830145125067.png)

</details>

### 06 · 多智能体与扩展生态

一个 Agent 可以灵活组合模型、提示词、知识库、外部工具与专用子智能体。面对复杂任务，主智能体负责规划拆解，多个 SubAgents 分头异步并行执行，Skills 与 MCP 协议提供能力扩展。

- 自由配置 Agent 的基座模型、知识挂载、工具调用与系统提示词。
- 支持多个 SubAgents 异步并行执行深度调研、数据分析或内容生成。
- 原生兼容 Skills 插件机制与 MCP（Model Context Protocol）标准协议。
- 内置科研领域智能体（谱图解析 / 高分子预测 / 文献检索 / 学术研究），开箱即用。

**内置领域智能体**：顶层智能体在智能体列表直接选择对话；子智能体由主智能体经 `subagents` 配置引用（派发前主智能体先向用户收齐输入参数，输入不完整时子智能体返回缺失清单）。对应能力同时以内置技能形式提供，可挂到任意智能体；上游未配置时工具返回明确的未配置错误，不影响其他能力。

| 智能体                         | 形态       | 能力                                                                         | 依赖配置                                                                |
| ------------------------------ | ---------- | ---------------------------------------------------------------------------- | ----------------------------------------------------------------------- |
| academic-research 学术研究助手 | 顶层智能体 | 研究→写作→评审→修订→定稿全流程方法论（ARS 技能套件）                         | `web_search`（可选）                                                    |
| spec-agent 谱图解析专家        | 子智能体   | 核磁正/反向预测与库检索；NMR/IR/GPC/Raman/LC-MS 五类谱图文件解析（同步等待） | `SPEC_AGENT_BASE_URL` + AI4MS 账号（可选 `SPEC_TASK_MAX_WAIT_SECONDS`） |
| poly-agent 高分子性能预测专家  | 子智能体   | 聚酰亚胺 Tg、氟基电解质配方、Raman 解析、竞聚率拟合、硅键评分                | `POLY_AGENT_BASE_URL` + AI4MS 账号                                      |
| sciverse 科技文献检索专家      | 子智能体   | 语义检索、结构化筛选、全文分页、附件下载                                     | `SCIVERSE_BASE_URL` + `SCIVERSE_API_TOKEN`                              |

子智能体默认不全选工具或共享 Skill：通用任务不预选专用能力；网页检索和事实核查仅选择 `web_search`，调研探索同时选择 `web_search` 与 `knowledge-base`；领域专家只选择各自的 Skill。网页检索工具需要配置可用的搜索供应商。预置子智能体初始化只补齐已有配置中缺失的工具与 Skill 字段，保留管理员显式保存的选择；个人 Skill 仍按用户身份可用。

AI4MS 平台账号（`AI4MS_USERNAME` / `AI4MS_PASSWORD`）为 Spec_Agent 与 Poly_Agent 共用的登录凭证（自动换 token、缓存并过期/401 重登）；未配置时 Spec_Agent 不带认证头（适用于服务端未开鉴权的部署），Poly_Agent 工具返回未配置错误。

![Synlora 多智能体编排](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260825152252874.png)

<details>
<summary><strong>展开详细截图：Agent 配置、子智能体与扩展能力</strong></summary>

**Agent 配置与行为定制**

智能体提供丰富的模块化配置项，可以按需组合大模型、挂载的知识库、自定义 Tools、MCP 服务、前置提示词与子智能体，并支持灵活配置在部门或团队内的共享可见范围。

![Agent 配置](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260825151729055.png)

**子智能体并行执行**

支持主智能体将复杂的多步骤任务拆解后，派出多个专属 SubAgent 异步并行跑任务（例如分头检索不同领域的法规、分别撰写报告不同章节），执行完毕后汇总结果。

![子智能体并行执行](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260825151559976.png)

**Skills、MCP 与生态扩展**

统一接入并管理 Skills 扩展技能与 MCP Servers 外部协议，支持针对不同角色分配权限与使用范围；借助渐进式披露机制，在真正需要时按需动态解析并加载工具。Skill 在线安装支持 skills.sh 以及魔搭社区的 skill。

![image-20260830145227399](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260830145227399.png)

可以查看并在线编辑 skill

![image-20260830145217595](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260830145217595.png)

可以配置 skill 权限和依赖

![image-20260830145359700](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260830145359700.png)

内置工具列表

![内置工具](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260826201207239.png)

</details>

### 07 · 沙盒工作区与文件产物

智能体可以通过沙盒工具读写文件。智能体不仅能在对话中回答问题，还能把分析研究成果沉淀为 Markdown 文档、数据表格、HTML 页面或可执行代码，并在工作区中随时查看与下载。

- 通过沙盒限制工具可访问的文件范围。
- 支持生成图文报告、数据分析图表、Web 页面等多种格式产物。
- 个人空间按最近对话展示全部对话产物；智能体文件、保存的产物与 `agents/saved_artifacts` 等约定目录有明确说明。
- 工具的大结果自动落盘为可下载文件，文件名包含工具名与调用 ID。
- 在浏览器中预览受支持的文件格式，并打包下载。

![Synlora 沙盒工作区与文件产物](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260825152123583.png)

<details>
<summary><strong>展开详细截图：文件管理、在线预览与任务交付</strong></summary>

**工作区文件管理**

可视化管理任务在工作区中读取与产生的文件，清晰展示目录层级、文件类型与体积大小，方便在会话之间复用中间产物。

![image-20260826201931458](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260826201931458.png)

**HTML、PDF、图表与代码在线预览**

智能体生成的报告文档、可视化 HTML 网页、图片图表或代码脚本，无需下载即可直接在浏览器内置的预览器中渲染并进行交互查看。markdown 还支持在线编辑保存。

![image-20260826202142495](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260826202142495.png)

**对话中的文件交付**

任务执行完毕后，对话气泡中会生成结构化的交付卡片，直观呈现文件摘要、格式与操作按钮，支持直接打开预览或保存到本地。

![image-20260826202412695](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260826202412695.png)

</details>

### 08 · 团队治理与运行管理

专为企业和团队多人协作打造。管理员可以集中管理成员与部门组织架构、统一配置模型接入凭据与 API Key，并通过监控看板查看平台的运行状况与调用指标。

- 支持按租户、用户与部门配置知识库、Agent 以及功能的读写权限。
- 集中配置和调度多供应商的大模型能力，统一管理 API Key 凭据。
- 模型列表扁平化展示，按模型上下文长度自动计算压缩阈值（预留约 20% 余量），也支持显式阈值。
- 实时统计分析使用量、请求趋势与资源负载，辅助运行维护。

![image-20260826201755760](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260826201755760.png)

<details>
<summary><strong>展开详细截图：权限、模型与运行数据</strong></summary>

**用户、部门与细粒度权限体系**

提供符合企业组织架构的多租户权限体系，支持按照部门或用户组精确控制对知识库、智能体、工具和沙盒工作区的访问与编辑权限。

![image-20260826201638124](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260826201638124.png)

**模型供应商与统一凭据管理**

支持接入主流大模型供应商（OpenAI、Anthropic、DeepSeek、Qwen 及 OpenAI 兼容自建端点如 vLLM 等），集中维护 API Key 凭据并统一分配模型能力，密钥对普通成员完全脱敏；模型列表扁平化展示，便于按能力和上下文长度选择。

![模型供应商与模型能力](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260825152458034.png)

**Dashboard 与系统运行监控**

直观的运维数据看板，实时展示系统请求量、Token 消耗统计、知识库检索频次与长任务排队状态，为容量规划和成本核算提供数据支撑。

![image-20260826201346254](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260826201346254.png)

![image-20260826201430096](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260826201430096.png)

</details>

## 参与贡献

欢迎提交 Issue、改进文档、修复 Bug 和贡献功能。开发流程见 [CONTRIBUTING.md](CONTRIBUTING.md)，完整规范见 [文档参与指南](docs/develop-guides/contributing.md)。

感谢所有贡献者的支持！

<a href="https://github.com/SynlysAI/Synlora/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=SynlysAI/Synlora&max=100&columns=10" alt="Synlora 贡献者" />
</a>

---

## 许可证

Synlora 本体采用 MIT License，详见 [LICENSE](LICENSE)。Docker Compose 引入的第三方组件遵循各自的许可证；再分发和商业部署前，请按实际镜像版本核对上游许可和源码义务，相关边界见[生产部署指南](docs/advanced/deployment.md)。

Synlora 基于开源项目 Yuxi 二次开发，实现和文档参考了以下优秀的开源项目：

- [LightRAG](https://github.com/HKUDS/LightRAG)：早期图谱构建和检索思路；
- [DeepAgents](https://github.com/langchain-ai/deepagents)：深度智能体框架；
- [DeerFlow](https://github.com/bytedance/deer-flow)：沙盒智能体架构思路；
- [RAGFlow](https://github.com/infiniflow/ragflow)：文档分块策略；
- [LangGraph](https://github.com/langchain-ai/langgraph)：智能体编排基础；
- [QwenPaw](https://github.com/agentscope-ai/QwenPaw)：模型配置和个人文件区域设计。

## Star History

<a href="https://www.star-history.com/?repos=SynlysAI%2FSynlora&type=date&legend=bottom-right">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/chart?repos=SynlysAI/Synlora&type=date&theme=dark&legend=top-left" />
   <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/chart?repos=SynlysAI/Synlora&type=date&legend=top-left" />
   <img alt="Star History Chart" src="https://api.star-history.com/chart?repos=SynlysAI/Synlora&type=date&legend=top-left" />
 </picture>
</a>
