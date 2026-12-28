from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from yuxi.agents.presets import discover_agent_presets
from yuxi.storage.postgres.models_business import Agent
from yuxi.repositories.agent_repository import (
    AgentRepository,
    DEFAULT_AGENT_BACKEND_ID,
    SUB_AGENT_BACKEND_ID,
)


class CollectingDb:
    def __init__(self):
        self.added: list = []
        self.commit = AsyncMock()
        self.refresh = AsyncMock()

    def add(self, item):
        self.added.append(item)


@pytest.mark.asyncio
async def test_discovered_presets_creates_orchestrator_and_subagents(monkeypatch):
    db = CollectingDb()
    repo = AgentRepository(db)

    async def get_by_slug(_slug):
        return None

    monkeypatch.setattr(repo, "get_by_slug", get_by_slug)

    for preset in discover_agent_presets():
        if preset.slug != "default-chatbot":
            await repo.ensure_preset(preset)

    created = {agent.slug: agent for agent in db.added}
    assert set(created) == {
        "general-purpose",
        "web-search",
        "deep-research",
        "research-explorer",
        "fact-verifier",
        "spec-agent",
        "poly-agent",
        "sciverse",
        "academic-research",
        "plane-alert-judge",
        "plane-topic-patrol",
        "plane-experiment-watch",
        "plane-gfz-patrol",
        "plane-data-analyst",
        "plane-weekly-report",
    }

    explorer = created["research-explorer"]
    verifier = created["fact-verifier"]
    assert explorer.backend_id == SUB_AGENT_BACKEND_ID and explorer.is_subagent is True
    assert verifier.backend_id == SUB_AGENT_BACKEND_ID and verifier.is_subagent is True

    # Synlora 迁移：三个领域子智能体 + 一个顶层智能体
    for slug in ("spec-agent", "poly-agent", "sciverse"):
        assert created[slug].backend_id == SUB_AGENT_BACKEND_ID
        assert created[slug].is_subagent is True
    academic = created["academic-research"]
    assert academic.backend_id == DEFAULT_AGENT_BACKEND_ID and academic.is_subagent is False
    assert academic.config_json["context"]["tools"] == ["web_search"]
    assert created["spec-agent"].config_json["context"]["preload_skills"] == ["spec-nmr", "spec-spectra"]
    # Plane 自动化 preset 以主智能体落库且零能力
    judge = created["plane-alert-judge"]
    assert judge.backend_id == DEFAULT_AGENT_BACKEND_ID and judge.is_subagent is False
    assert judge.config_json["context"] == {
        "system_prompt": judge.config_json["context"]["system_prompt"],
        "tools": [],
        "skills": [],
        "subagents": [],
    }
    # Plane 数据分析 preset 同样以主智能体落库且零能力：数据工具由会话 grant 运行时注入
    analyst = created["plane-data-analyst"]
    assert analyst.backend_id == DEFAULT_AGENT_BACKEND_ID and analyst.is_subagent is False
    assert analyst.config_json["context"] == {
        "system_prompt": analyst.config_json["context"]["system_prompt"],
        "tools": [],
        "skills": [],
        "subagents": [],
    }

    orchestrator = created["deep-research"]
    assert orchestrator.backend_id == DEFAULT_AGENT_BACKEND_ID
    assert orchestrator.is_subagent is False
    assert orchestrator.is_default is False
    context = orchestrator.config_json["context"]
    assert context["subagents"] == ["research-explorer", "fact-verifier"]
    assert context["skills"] == ["deep-research"]
    assert context["system_prompt"].strip()


@pytest.mark.asyncio
async def test_discovered_presets_is_idempotent(monkeypatch):
    db = CollectingDb()
    repo = AgentRepository(db)
    discovered = {preset.slug: preset for preset in discover_agent_presets()}

    async def get_by_slug(slug):
        return SimpleNamespace(slug=slug, config_json={"context": discovered[slug].context.copy()})

    monkeypatch.setattr(repo, "get_by_slug", get_by_slug)

    for preset in discovered.values():
        if preset.slug != "default-chatbot":
            await repo.ensure_preset(preset)

    assert db.added == []
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_judge_preset_upgrades_shipped_prompt_but_keeps_admin_edits(monkeypatch):
    judge = next(preset for preset in discover_agent_presets() if preset.slug == "plane-alert-judge")
    current = judge.context["system_prompt"]
    shipped = judge.superseded_system_prompts[0]

    def existing(prompt):
        agent = Agent(slug="plane-alert-judge", backend_id=DEFAULT_AGENT_BACKEND_ID)
        agent.config_json = {"context": {"system_prompt": prompt, "tools": [], "skills": [], "subagents": []}}
        return agent

    # 仍使用已发布旧版人设：升级到当前版本，其余 context 保持不变。
    stale = existing(shipped)
    db = CollectingDb()
    repo = AgentRepository(db)

    async def get_stale(_slug):
        return stale

    monkeypatch.setattr(repo, "get_by_slug", get_stale)
    upgraded = await repo.ensure_preset(judge, created_by="preset-upgrade")
    assert upgraded.config_json["context"]["system_prompt"] == current
    assert upgraded.config_json["context"]["tools"] == []
    assert upgraded.updated_by == "preset-upgrade"
    assert db.commit.await_count == 1

    # 后台改过的提示词不被覆盖。
    edited_prompt = shipped + "\n（管理员补充）"
    edited = existing(edited_prompt)
    db = CollectingDb()
    repo = AgentRepository(db)

    async def get_edited(_slug):
        return edited

    monkeypatch.setattr(repo, "get_by_slug", get_edited)
    untouched = await repo.ensure_preset(judge)
    assert untouched.config_json["context"]["system_prompt"] == edited_prompt
    assert db.commit.await_count == 0
