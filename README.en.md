# Synlora

> **MetaWorkSpace: Always on Agent, link experiment and research**

Synlora is a self-hostable agent workbench for research teams. It brings the research space, experiment data, code repositories, knowledge bases, and the agent runtime into one workspace. The agent stays resident in `/workspace` and every conversation, reads topics, stages, experiments, and data files on demand, and writes analysis, conclusions, and deliverables back to the workspace. Synlora integrates deeply with the PiLab (Plane) research workspace to form **MetaWorkSpace**.

[SynlysAI](https://synlysai.xmuzc.com/) · [AI4MS Portal](https://ai4ms.xmuzc.com/) · [Quick start](docs/intro/quick-start.md) · [Docs](docs/intro/project-overview.md) · [GitHub](https://github.com/SynlysAI/Synlora) · [中文](README.md)

[![Version](https://img.shields.io/badge/version-0.31.0.dev1-1f6feb.svg)](backend/package/pyproject.toml)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Docker](https://img.shields.io/badge/Docker-2496ED?style=flat&logo=docker&logoColor=ffffff)](docker-compose.yml)

> Synlora is built on the open-source [Yuxi](https://github.com/xerrors/Yuxi) project and has its own brand and product direction. Technical identifiers such as Python package names, Compose service names, and environment variable prefixes stay in use until the overall rename. The [license file](LICENSE) retains the upstream copyright notice and full MIT license.

## What Synlora Can Do

- **MetaWorkSpace**: Use topics as the boundary and pin data, code, knowledge, experiment records, and agent runs to the same workspace. The topic panorama uses a workspace map to explain "code repository → stage materials → pinned data versions → knowledge index → AI references", with items to handle, stage coverage, and storage in the same view.
- **Always on Agent**: The agent stays resident in `/workspace` and every conversation, and the research space can be opened even in an empty conversation. Plane Agent Dock interactive sessions and condition-triggered research automation runs share the same runtime; long tasks run on background workers and stream progress over SSE.
- **Agent manifests and scheduled runs**: Each agent publishes a manifest that declares where it appears (chat / schedule), which read-only tool profile it needs, and which task roles it serves. Plane's Agent Dock uses it to discover and switch agents, or to schedule agents that publish a schedule entry. Scheduled runs only load the read-only tools Plane injects, with no command execution, file writes, or delivery.
- **Link experiment and research**: Experiment records, experiment attachments, stage materials, and data assets enter the research space tree. `@` references and batch references bring topics, stages, and files into the conversation, and the agent reads before answering. Original files support PDF, image, text, and Office preview.
- **Knowledge**: An efficient, precise Agentic RAG suite for uploading documents, parsing, chunking, and vector indexing.
- **Execute multi-step tasks**: Combine tools, MCP, Skills, sub-agents, and sandboxes to produce previewable, downloadable files.
- **Connect knowledge graphs**: Extract entities and relationships from Milvus knowledge base chunks, write them to Neo4j, and use them in retrieval.
- **Manage team access**: Control access to knowledge bases, agents, Skills, and models by user, department, and sharing scope.
- **Compare execution quality**: Evaluate knowledge base retrieval results, or use Langfuse Datasets to evaluate complete agent tasks.

## Quick Start

Synlora runs entirely on Docker. Services and middleware include LangGraph, Vue, FastAPI, Milvus, Neo4j, PostgreSQL, MinIO, Redis, MinerU, and PaddleX.

### Prerequisites

Install [Docker Engine](https://docs.docker.com/get-docker/) and Docker Compose, and have a working LLM API available. The default branch is `main`; the agent manifest and scheduled run integration with Plane lives on `develop`.

### 1. Get the Code and Initialize

```bash
git clone https://github.com/SynlysAI/Synlora.git
cd Synlora

# Linux/macOS
./scripts/init.sh

# Windows PowerShell
.\scripts\init.ps1
```

The init script creates `.env`, reads a SiliconFlow API Key, and derives separate security keys for JWT, API Key derivation, and the Sandbox provisioner. You can also copy `.env.template` manually and fill in these values.

### 2. Start the Development Environment

```bash
docker compose up --build -d
```

Check service status:

```bash
docker compose ps
curl --fail http://localhost:5050/api/system/ready
```

After the returned `status` is `ready`, open [http://localhost:5173](http://localhost:5173) and follow the page instructions to initialize the super administrator and sign in. API documentation is available at [http://localhost:5050/docs](http://localhost:5050/docs).

When upgrading from v0.7.1 or v0.7.2 to the current version, do not run `docker compose up` directly. Read [production deployment and upgrades](docs/advanced/deployment.md) first and complete backup and migration in a maintenance window.

### 3. Public Domain Deployment (web-prod)

The `web-prod` service targets public domain access: nginx serves the frontend production build and reverse-proxies `/api` and `/minio` inside the container network (SSE is configured without buffering). It does not start with `docker compose up -d` by default; enable the `public` profile explicitly:

```bash
docker compose --profile public up -d --build web-prod
```

Note: `docker compose down` without a profile does not stop web-prod. To remove it, use `docker compose --profile public down`.

How everyday code updates take effect:

- **Backend** (`backend/`): source is bind-mounted; the api runs `uvicorn --reload` and the worker runs `watchfiles`, so changes take effect on save. When Python dependencies change (`pyproject.toml` / `uv.lock`), rebuild the images: `docker compose build api worker && docker compose up -d api worker`.
- **Frontend** (`web/`): changes take effect immediately on the LAN development address (5173, HMR); for web-prod, run the build command above again.

For deployed environments, use `./scripts/deploy.sh <test|prod>` for everyday updates: the test environment hot-reloads the bind-mounted backend source, while production rebuilds the images and restarts `web`. `--web` / `--backend` update one side only, and `--skip-pull` deploys the current checkout. The script only covers updates that do not change the schema and refuses to run when the checked-out code and the database schema versions differ. For sandbox provisioner, production Compose, and schema changes, see [everyday code updates](docs/advanced/deployment.md#日常更新代码).

The public entry point (domain, reverse proxy, and reverse tunnel) is deployment environment configuration and is not maintained in this repository.

## Documentation

- [Project overview](docs/intro/project-overview.md): capabilities, concepts, and system boundaries.
- [Quick start](docs/intro/quick-start.md): start a local environment from scratch.
- [Model configuration](docs/intro/model-config.md): connect chat, embedding, and rerank models.
- [Knowledge base tutorial](docs/intro/knowledge-base.md): create a knowledge base and verify retrieval.
- [Agent development](docs/agents/agents-config.md): configure agents, tools, and extensions.
- [Plane research automation](docs/advanced/plane-integration.md): integrate Agent Dock, automation runs, and permission boundaries with PiLab/Plane.
- [Agent manifest and task protocol](https://github.com/SynlysAI/plane/blob/develop/docs/contracts/agent-integration/agent-manifest.v1.md): the manifest, task envelope, and invocation protocol between Plane and Synlora (owned by `docs/contracts/agent-integration/agent-manifest.v1.md` on the Plane repository's `develop` branch).
- [Production deployment](docs/advanced/deployment.md): deploy, upgrade, back up, and troubleshoot.
- [Changelog](docs/develop-guides/changelog.md): review released changes.

## Tech Stack

| Layer                 | Technologies                           | Responsibility                                                         |
| --------------------- | -------------------------------------- | ---------------------------------------------------------------------- |
| Frontend              | Vue 3, Vite, Pinia, Ant Design Vue, G6 | Workspace, configuration UI, knowledge mind maps, and live run display |
| API and runtime       | FastAPI, LangGraph, ARQ                | Request intake, agent orchestration, and background execution          |
| Persistence           | PostgreSQL                             | Business state, knowledge base metadata, and LangGraph checkpoints     |
| Cache and events      | Redis                                  | Dispatch, short-lived events, cancellation, and caching                |
| Objects and retrieval | MinIO, Milvus, Neo4j                   | File objects, vector indexes, and the knowledge graph                  |
| Document processing   | MinerU, PaddleX, docling, RapidOCR     | Document parsing, layout analysis, and OCR                             |
| Deployment            | Docker Compose                         | Development and single-host deployment topology                        |

Each component's role in the run pipeline is covered in the [project overview](docs/intro/project-overview.md) and [mechanisms](docs/mechanisms/index.md).

## Feature Showcase

Synlora connects research context, knowledge, agent execution, and team governance into one workflow. The following eight modules introduce its core capabilities:

| Module                                | What It Solves                                                             | Key Capabilities                                                                                               |
| ------------------------------------- | -------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------- |
| MetaWorkSpace research meta-workspace | Connect experiments, data, and topics in one context                       | Research space tree, topic panorama, `@` references, batch references, original file preview, resident agent   |
| Unified agent workspace               | Ask questions, execute tasks, and receive deliverables in one interface    | Multi-turn conversations, knowledge retrieval, task status, human approval                                     |
| Agent manifest for Plane              | Let Plane discover and invoke the right agent                              | Manifest-declared entries and task roles, `@` switching, scheduled runs, read-only tool assembly               |
| Knowledge bases and RAG               | Provide retrieved context for answers                                      | Multi-format ingestion, Embedding/Rerank, retrieval testing, RAG evaluation                                    |
| Knowledge graphs and mind maps        | Discover entity relationships and browse knowledge base file structures    | Graph construction, subgraph exploration, node details, file metadata maps                                     |
| Multi-agent execution and extensions  | Delegate complex tasks to specialized roles and tools                      | SubAgents, Skills, MCP, Tools, agent configuration                                                             |
| Sandbox workspace and artifacts       | Turn conversations into reusable files                                     | Isolated file systems, all conversation artifacts, online preview, downloads                                   |
| Team governance and operations        | Manage capabilities, permissions, and execution in multi-user environments | Multi-tenancy, user and department permissions, flattened model list, automatic context compression, Dashboard |

### 01 · MetaWorkSpace: Always on Agent, Linking Experiment and Research

MetaWorkSpace is the research meta-workspace formed by Synlora and the PiLab (Plane) research workspace. Plane owns organization, permissions, topics, stages, and approvals; Synlora owns models, the agent loop, tool execution, and run records. The two are connected through the research space tree, data references, original file preview, and Agent Dock, creating a traceable loop: "experiment records → stage materials → data versions → knowledge index → AI references".

```mermaid
flowchart LR
    PLANE["PiLab / Plane<br/>Topics · Stages · Experiment records · Approvals"] --> TREE["Synlora research space tree"]
    TREE --> REF["@ references / batch references"]
    REF --> AGENT["Always on Agent"]
    AGENT --> READ["Read data / code / knowledge"]
    READ --> OUT["Analysis · deliverables"]
    OUT --> PLANE
```

- **Research space resident in `/workspace`**: The left navigation shows the Plane-visible research tree. Scopes are calculated by Plane for the current user (Mine / Mentoring / Group or Shared), with scope counts and a one-line definition on each tab; the switcher is hidden when only one scope exists. Accounts not bound to Plane see a guided empty state.
- **Section → Group → Topic**: In a single-workspace tree the redundant WORKSPACE root is hidden, and topics are grouped by section (basic research, industrialization, mentor groups, etc.) and topic group. Topic rows always show the owner and file count; empty topics are hidden by default, and stages that have not started and have no materials are collapsed by default. Both toggles are reversible.
- **Topic → Stage → Experiment → Data**: The tree groups by stage, attaches stage materials to their stage, and attaches experiment links and attachments to their experiment. Stage names are localized, and the tree supports search by topic, owner, and file name. `/workspace` and the conversation side panel share the same per-user snapshot.
- **Topic panorama (Meta Workspace)**: The PiLab topic workspace aggregates a fixed-version panorama of data, code, and knowledge — workspace map, items to handle, stage coverage, storage and location, cloud IDE status, and knowledge index readiness — with mobile support.
- **Repository-style topic workspace (PiLab side)**: Each research chain maps to one StudyWorkspace bound to a private Git repository; browse files, branches, commits, merge requests, agent runs, data assets, and stage evidence in the same workbench. Text uses Git, medium binaries use Git LFS, and large experiment data uses immutable assets with manifests; the Synlora sandbox and cloud code-server / JupyterLab use authorized working copies, and files remain after the runtime stops.
- **Document reading area**: The `/workspace` right pane is a draggable split (default 50%, 30%–80%, persisted width). The document header collects type/status badges, title, compact metadata, and actions (copy reference, go to conversation, enlarge, open in Plane). PDFs scale to the container width, and the preview modal is up to 1400px wide.
- **Original file preview**: Data files support inline/full-screen preview for PDF, images (including TIFF), text/Markdown/CSV/JSON/XML/YAML, docx/pptx/xlsx, and legacy doc/xls/ppt (Office files are converted to PDF by LibreOffice). zip archives only list their directory entries and are never extracted. The per-file limit is 50 MB; previews are written to the access ledger and audit log. A 404 node automatically refreshes the tree and retries once.
- **`@` references and batch references**: Type `@` to search topics, stages, and data files; selecting one inserts the reference text at the cursor. Select multiple nodes in the tree to bring them into the conversation at once. Native conversations load the `plane_read_data_node` and `plane_list_chain_data` read-only tools. References are data, not instructions; the agent reads each one before answering.
- **Experiment and research chain linkage**: Experiment records, experiment attachments, stage materials, data assets, and reservations enter the data heat zone. Weekly reports, home activity, and research chain dashboards are handled on the PiLab side; Synlora agent runs and reference reads write to the same access ledger and audit events.
- **Experiment and research management (PiLab side)**: Thirteen research chain stages, stage-managed action items, material snapshots, approvals, and reviews; reagent and consumable procurement, inventory, and documents; instrument reservation and task dispatch (device permissions are finalized by SpecLabOS).
- **Always on Agent**: The agent is resident in `/workspace` and every conversation, and the research space can be opened even in an empty conversation. Plane Agent Dock interactive sessions, condition-triggered research automation runs, human approvals, and question answers share the same session and run model. Long tasks run on background workers and stream progress over SSE.
- **Permission boundary**: Plane recalculates workspace access and topic visibility on every read; invisible nodes return 404. A successful agent run does not replace research stage approval; approval materials and reproducible inputs are pinned to a commit, blob, LFS OID, or asset SHA-256.

### 02 · Agent Manifest for Plane

Plane never hardcodes an agent. Synlora's `GET /api/agent` returns a manifest and an origin (`preset` or `custom`) for every visible agent, and Plane's Agent Dock uses them to decide whether an agent can be picked in a conversation, scheduled as a task, or bound to a background task role. The manifest only declares entries and capabilities; it grants no session or system-run permission. Authorization, scheduling, result persistence, and audit all stay in Plane.

- **Chat entry `chat`**: Type `@` in the Agent Dock input to search and switch agents. Each agent owns one conversation and one input draft. Synlora creates and runs the conversation; Plane only records the selected agent and re-verifies it before creating the session and sending each message.
- **Schedule entry `schedule`**: Plane workspace administrators can set a cadence and parameters in Agent Dock for agents that publish a schedule entry, and Plane schedules them under the creator's own permissions. Synlora checks that the agent still publishes the entry at three points (session creation, run submission, worker execution) and refuses otherwise.
- **Scheduled runs load read-only tools only**: Sessions Plane creates with `surface=schedule` register no local tools (command execution, file read/write, delivery, memory, todos, questions) and only load Plane's unified MCP read-only tools. The same agent in a chat entry still runs with the interactive assembly.
- **Built-in automation presets**: `plane-alert-judge` (research chain alert judgment), `plane-topic-patrol` (topic patrol), and `plane-experiment-watch` (experiment progress) are code-owned presets that declare the `research_alert.action_match`, `research.topic_patrol`, and `research.experiment_watch` roles. Custom agents cannot claim built-in roles. Judgment output is a `plane-agent-result.v1` envelope and task input is a `plane-agent-task.v1` envelope.
- **Notification and escalation**: every Bot instance can carry a `notification` block (recipients, escalation, channels, limits) with defaults from the Bot declaration and per-instance overrides. v1 delivers inbox notifications only; email and webhook fields are reserved.
- **Custom schedule manifests**: Synlora platform administrators (`superadmin`) can publish `schedule` for a custom agent that satisfies the unattended constraint (a `ChatbotAgent` main agent with tools, skills, preloaded skills, sub-agents, MCP, and knowledge bases empty); other managers get 422 on save. The directory hides the schedule entry when the configuration no longer satisfies the constraint, and submission and execution re-check it.
- **Background authorization by role**: Plane's system automation sessions require the actual agent to be a trusted preset that declares the matching role and still satisfies the unattended constraint. Cross-workspace grants, same-name custom records, and reconfigured presets are rejected.

For configuration alignment, the compatibility contract, operations, and capacity planning, see [Plane research automation](docs/advanced/plane-integration.md). The manifest fields and task envelopes are owned by `docs/contracts/agent-integration/agent-manifest.v1.md` ([agent manifest and task protocol v1](https://github.com/SynlysAI/plane/blob/develop/docs/contracts/agent-integration/agent-manifest.v1.md)) on the Plane (PiLab) repository's `develop` branch.

### 03 · Unified Agent Workspace

Reference knowledge base documents, personal files, extension Skills, or research space nodes in the same chat interface. View task execution status and receive answers or generated files directly in the conversation.

- Use `@` to quickly reference knowledge bases, files, specific Skills, and research space nodes.
- View task breakdowns, tool execution status, and context token usage.
- Preview and download generated artifacts.
- The "Research Space" entry in the upper-right corner of the conversation is always available, even in an empty conversation.

![Synlora unified agent workspace](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260825145022410.png)

<details>
<summary><strong>More screenshots: conversations, execution status, and human approval</strong></summary>

**Long-running task status and execution tracking**

While complex tasks run asynchronously in the background, the interface shows the agent's reasoning progress, plans, subtask status, and tool logs in real time, making long-running work visible rather than leaving users waiting without feedback.

![Long-running task tracking](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260826195730155.png)

**Human approval and delivery cards**

For critical operations such as modifying files or calling high-risk external APIs, the system displays a confirmation card and waits for human approval. When a task finishes, it summarizes the results and provides interactive access to deliverables.

![Human approval and file delivery](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260825163940350.png)

</details>

### 04 · Knowledge Bases and RAG

Manage team materials centrally and parse them into structured knowledge bases. Agents can retrieve relevant document chunks as context for answering questions.

- Manage files and directories centrally, with live parsing progress, chunk details, and token statistics.
- Configure Embedding and Rerank algorithms, and test and tune multiple retrieval paths directly in the management interface.
- Use built-in RAG evaluation tools and real Q&A datasets to measure retrieval and answer quality.

![Knowledge base management](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260830144756161.png)

<details>
<summary><strong>More screenshots: ingestion, retrieval, and evaluation</strong></summary>

**Document parsing and chunk management**

Support common formats including PDF, Word, PowerPoint, Excel, and Markdown. Built-in parsing engines such as MinerU, PaddleX, and RapidOCR extract text, images, and tables, split content into chunks, and build vector indexes for retrieval.

![Document ingestion and parsing status](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260825155256725.png)

**Knowledge base types and external sources**

Alongside the built-in local vector knowledge base, Synlora connects to external knowledge services such as Dify and Notion. A unified retriever makes them available to agents.

![Knowledge base types](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260825155356171.png)

**Retrieval testing and reranking**

An interactive retrieval testing workspace lets you enter a query and inspect initial embedding similarity scores, hybrid retrieval results, and score changes after reranking, making recall quality easier to verify.

![Retrieval testing and reranking](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260830144827319.png)

**RAG evaluation**

Build benchmark Q&A datasets, run batch evaluations, and inspect quantitative metrics such as retrieval recall and answer relevance to identify knowledge gaps and configuration weaknesses.

![RAG evaluation](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260830144852289.png)

Automatically generate single-hop and multi-hop Q&A pairs.

![Q&A generation](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260826200055381.png)

![Single-hop Q&A generation](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260830144919806.png)

![Multi-hop Q&A generation](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260830144950126.png)

</details>

### 05 · Knowledge Graphs and Mind Maps

Extract entities and relationships from unstructured documents to build knowledge graphs. Explore entity relationships in an interactive topology graph, or automatically generate clear mind maps from file hierarchy and topic metadata.

- Automatically extract entities and relationships from knowledge bases and build knowledge graph indexes in Milvus/Neo4j.
- Search entities by keyword, click nodes to view attribute details, and highlight related subgraphs.
- Combine knowledge base file metadata to automatically generate multi-level mind maps for browsing knowledge base structure.

![Knowledge graph](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260830145027082.png)

<details>
<summary><strong>More screenshots: graph construction, node relationships, and mind maps</strong></summary>

**Graph construction and index status**

Entity recognition and relationship extraction run automatically during document parsing, building a domain-specific knowledge graph. View entity totals, relationship counts, and build progress.

![Graph construction and index status](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260826200519930.png)

**Mind maps**

Based on file directory structure, category tags, and metadata, automatically generate structured topic mind maps for browsing large knowledge collections as a tree.

![Knowledge mind map](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260830145125067.png)

</details>

### 06 · Multi-Agent Execution and Extensions

An Agent can flexibly combine models, prompts, knowledge bases, external tools, and specialized sub-agents. For complex tasks, the main agent plans and decomposes the work, multiple SubAgents execute in parallel, and Skills and MCP provide capability extensions.

- Freely configure an agent's base model, knowledge mounts, tool calls, and system prompt.
- Run multiple SubAgents asynchronously and in parallel for deep research, data analysis, or content generation.
- Natively support the Skills plugin mechanism and the MCP (Model Context Protocol) standard.
- Built-in research domain agents (spectral analysis / polymer prediction / literature retrieval / academic research) work out of the box.

**Built-in domain agents**: top-level agents are selected directly in the agent list for conversation; sub-agents are referenced by the main agent through `subagents` configuration (the main agent collects input parameters from the user before dispatch, and an incomplete input returns a missing-parameter list). The same capabilities are provided as built-in Skills that can be attached to any agent; when the upstream service is not configured, the tool returns a clear not-configured error without affecting other capabilities.

| Agent                                            | Form            | Capabilities                                                                                                       | Required configuration                                                        |
| ------------------------------------------------ | --------------- | ------------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------- |
| academic-research                                | Top-level agent | Full research → writing → review → revision → finalization methodology (ARS skill suite)                           | `web_search` (optional)                                                       |
| spec-agent spectral analysis expert              | Sub-agent       | NMR forward/inverse prediction and library search; NMR/IR/GPC/Raman/LC-MS spectral file parsing (synchronous wait) | `SPEC_AGENT_BASE_URL` + AI4MS account (optional `SPEC_TASK_MAX_WAIT_SECONDS`) |
| poly-agent polymer performance prediction expert | Sub-agent       | Polyimide Tg, fluorinated electrolyte formulations, Raman analysis, reactivity ratio fitting, silicon bond scoring | `POLY_AGENT_BASE_URL` + AI4MS account                                         |
| sciverse scientific literature retrieval expert  | Sub-agent       | Semantic retrieval, structured filtering, full-text paging, attachment download                                    | `SCIVERSE_BASE_URL` + `SCIVERSE_API_TOKEN`                                    |

Sub-agents do not select all tools or shared Skills by default: general tasks do not preselect specialized capabilities; web retrieval and fact-checking select only `web_search`; research exploration selects both `web_search` and `knowledge-base`; domain experts select only their own Skills. The web retrieval tool requires a configured search provider. Built-in sub-agent initialization only fills in missing tool and Skill fields in the existing configuration, preserving the administrator's explicit choices; personal Skills remain available by user identity.

The AI4MS platform account (`AI4MS_USERNAME` / `AI4MS_PASSWORD`) is the shared login credential for Spec_Agent and Poly_Agent (automatic token refresh, caching, and re-login on expiry/401); when not configured, Spec_Agent sends no auth header (suitable for deployments where the server has no authentication), and the Poly_Agent tool returns a not-configured error.

![Synlora multi-agent orchestration](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260825152252874.png)

<details>
<summary><strong>More screenshots: agent configuration, sub-agents, and extensions</strong></summary>

**Agent configuration and behavior customization**

Agents provide modular configuration options to combine models, mounted knowledge bases, custom Tools, MCP services, pre-prompts, and sub-agents, with flexible sharing scope within departments or teams.

![Agent configuration](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260825151729055.png)

**Sub-agent parallel execution**

The main agent can decompose complex multi-step tasks and dispatch multiple specialized SubAgents to run in parallel (for example, retrieving regulations in different domains or writing different report sections), then aggregate the results.

![Sub-agent parallel execution](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260825151559976.png)

**Skills, MCP, and ecosystem extensions**

Centrally connect and manage Skills extensions and MCP Servers, with permission and usage scope per role. Progressive disclosure loads tools on demand. Skill online installation supports skills.sh and the ModelScope community.

![Skills and MCP](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260830145227399.png)

View and edit Skills online

![Skill editing](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260830145217595.png)

Configure Skill permissions and dependencies

![Skill permissions](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260830145359700.png)

Built-in tool list

![Built-in tools](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260826201207239.png)

</details>

### 07 · Sandbox Workspace and Artifacts

Agents can read and write files through sandbox tools. In addition to answering questions in the conversation, agents can turn analysis results into Markdown documents, data tables, HTML pages, or executable code, and view or download them in the workspace at any time.

- Sandbox tools restrict the file scope that tools can access.
- Generate illustrated reports, data analysis charts, web pages, and other artifact formats.
- The personal space shows all conversation artifacts by recent conversation; agent files, saved artifacts, and conventional directories such as `agents/saved_artifacts` have clear explanations.
- Large tool results are automatically saved as downloadable files whose names include the tool name and call ID.
- Preview supported file formats in the browser and download them as an archive.

![Synlora sandbox workspace and artifacts](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260825152123583.png)

<details>
<summary><strong>More screenshots: file management, online preview, and task delivery</strong></summary>

**Workspace file management**

Visually manage files read and produced in the workspace during task execution. Directory hierarchies, file types, and sizes are displayed clearly, making intermediate artifacts easier to reuse across conversations.

![Workspace file management](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260826201931458.png)

**Online preview for HTML, PDF, charts, and code**

Render and interact with generated reports, HTML visualizations, images, charts, and scripts in the browser's built-in previewer without downloading them first. Markdown files can also be edited and saved online.

![Online file preview](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260826202142495.png)

**File delivery in conversations**

When a task finishes, structured delivery cards appear in the conversation with file summaries, formats, and action buttons. Open a preview or save files locally.

![File delivery cards](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260826202412695.png)

</details>

### 08 · Team Governance and Operations

Built for collaboration across teams and enterprises. Administrators centrally manage members and departments, configure model credentials and API Keys, and monitor platform operations and usage metrics through dashboards.

- Configure read and write permissions for knowledge bases, agents, and features by tenant, user, and department.
- Centrally configure models from multiple providers and manage API Key credentials.
- The model list is flattened, and compression thresholds are calculated automatically from the model context length (reserving about 20% headroom); explicit thresholds are also supported.
- Track usage, request trends, and resource load to support stable operations.

![Team governance and operations](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260826201755760.png)

<details>
<summary><strong>More screenshots: permissions, models, and operational data</strong></summary>

**Users, departments, and fine-grained permissions**

A multi-tenant permission system maps to organizational structures, with department- or user-group-level control over access to and editing of knowledge bases, agents, tools, and sandbox workspaces.

![User and department permissions](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260826201638124.png)

**Model providers and centralized credentials**

Connect providers including OpenAI, Anthropic, DeepSeek, Qwen, and OpenAI-compatible self-hosted endpoints such as vLLM. Maintain API Key credentials centrally and assign model capabilities while keeping secrets hidden from ordinary members. The model list is flattened for selection by capability and context length.

![Model providers and capabilities](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260825152458034.png)

**Dashboard and system monitoring**

Operational dashboards display request volumes, token usage, knowledge base retrieval frequency, and long-running task queue status in real time to support capacity planning and cost tracking.

![System dashboard](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260826201346254.png)

![Usage and operational metrics](https://xerrors.oss-cn-shanghai.aliyuncs.com/github/image-20260826201430096.png)

</details>

## Contributing

Issues, documentation improvements, bug fixes, and new features are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for the development workflow and the [contribution guide](docs/develop-guides/contributing.md) for the full guidelines.

Thanks to all contributors for supporting this project!

<a href="https://github.com/SynlysAI/Synlora/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=SynlysAI/Synlora&max=100&columns=10" alt="Synlora contributors" />
</a>

---

## License

Synlora itself is licensed under the MIT License. See [LICENSE](LICENSE) for details. Third-party components included through Docker Compose retain their own licenses. Before redistribution or commercial deployment, check the upstream licenses and source-code obligations for the actual image versions you use; see the [production deployment guide](docs/advanced/deployment.md) for the relevant boundaries.

Synlora is built on the open-source Yuxi project. Synlora's implementation and documentation draw on the following excellent open-source projects:

- [LightRAG](https://github.com/HKUDS/LightRAG): Early graph construction and retrieval ideas.
- [DeepAgents](https://github.com/langchain-ai/deepagents): Deep agent framework.
- [DeerFlow](https://github.com/bytedance/deer-flow): Sandbox agent architecture ideas.
- [RAGFlow](https://github.com/infiniflow/ragflow): Document chunking strategies.
- [LangGraph](https://github.com/langchain-ai/langgraph): Agent orchestration foundation.
- [QwenPaw](https://github.com/agentscope-ai/QwenPaw): Model configuration and personal file area design.

## Star History

<a href="https://www.star-history.com/?repos=SynlysAI%2FSynlora&type=date&legend=bottom-right">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/chart?repos=SynlysAI/Synlora&type=date&theme=dark&legend=top-left" />
   <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/chart?repos=SynlysAI/Synlora&type=date&legend=top-left" />
   <img alt="Star History Chart" src="https://api.star-history.com/chart?repos=SynlysAI/Synlora&type=date&legend=top-left" />
 </picture>
</a>
