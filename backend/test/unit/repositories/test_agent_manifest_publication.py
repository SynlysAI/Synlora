"""清单对外发布规则：哪些记录可以暴露预置任务角色。"""

from __future__ import annotations

import pytest

from yuxi.repositories import agent_repository
from yuxi.storage.postgres.models_business import Agent

pytestmark = pytest.mark.unit

SCHEMA = "synlora-agent-manifest.v1"
JUDGE = "plane-alert-judge"
ROLE = "research_alert.action_match"
HIDDEN = {"schema": SCHEMA, "surfaces": []}
LEGACY_SCHEDULE = {
    "schema": SCHEMA,
    "surfaces": ["schedule"],
    "task": {"requires_tools": ["research.read"], "roles": [ROLE]},
}


def _preset_row(**changes) -> Agent:
    """构造启动登记的判定预置记录，按需覆盖单项。"""
    values = {
        "slug": JUDGE,
        "backend_id": "ChatbotAgent",
        "is_subagent": False,
        "created_by": None,
        "config_json": {"context": {}},
    }
    return Agent(**{**values, **changes})


def _published(agent: Agent) -> dict:
    return agent_repository._public_manifest(agent).model_dump(mode="json", by_alias=True, exclude_none=True)


def test_shipped_preset_publishes_its_task_role():
    published = _published(_preset_row())

    assert published["surfaces"] == ["schedule"]
    assert published["task"]["roles"] == [ROLE]


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"created_by": "member"}, id="user-created"),
        pytest.param({"backend_id": "SubAgentBackend"}, id="other-backend"),
        pytest.param({"is_subagent": True}, id="subagent"),
        pytest.param({"config_json": {"context": {"tools": ["ask_user_question"]}}}, id="configured-capability"),
    ],
)
def test_untrusted_or_unqualified_preset_rows_publish_no_task(changes):
    assert _published(_preset_row(**changes)) == HIDDEN


def test_subagent_definitions_never_publish_a_task_role():
    general_purpose = _preset_row(slug="general-purpose", backend_id="SubAgentBackend", is_subagent=True)

    assert _published(general_purpose) == HIDDEN


def test_custom_agent_publishes_only_its_own_chat_declaration():
    custom = _preset_row(slug="custom", created_by="member")
    assert _published(custom) == {"schema": SCHEMA, "surfaces": ["chat"]}

    custom.config_json = {"context": {}, "manifest": {"schema": SCHEMA, "surfaces": []}}
    assert _published(custom) == HIDDEN


def test_legacy_custom_schedule_falls_back_to_chat():
    custom = _preset_row(slug="custom", created_by="member")
    custom.config_json = {"context": {}, "manifest": LEGACY_SCHEDULE}

    assert _published(custom) == {"schema": SCHEMA, "surfaces": ["chat"]}


def test_hidden_manifest_is_reported_once_per_record_and_reason(monkeypatch):
    """目录每次读取都会序列化全部可见智能体，同一隐藏原因不能反复刷告警。"""
    monkeypatch.setattr(agent_repository, "_warned", set(), raising=False)
    captured: list[str] = []
    sink_id = agent_repository.logger.add(lambda message: captured.append(str(message)), level="WARNING")
    try:
        for _ in range(2):
            _published(_preset_row(config_json={"context": {"tools": ["ask_user_question"]}}))
            legacy = _preset_row(slug="custom", created_by="member")
            legacy.config_json = {"context": {}, "manifest": LEGACY_SCHEDULE}
            _published(legacy)
    finally:
        agent_repository.logger.remove(sink_id)

    assert len(captured) == 2


@pytest.mark.parametrize(
    "changes, expected",
    [
        pytest.param({}, "preset", id="shipped-preset"),
        pytest.param({"slug": "default-chatbot"}, "preset", id="default-agent"),
        pytest.param({"created_by": "member"}, "custom", id="user-created-with-preset-slug"),
        pytest.param({"backend_id": "SubAgentBackend", "is_subagent": True}, "custom", id="other-backend"),
        pytest.param({"slug": "my-agent"}, "custom", id="unknown-slug"),
    ],
)
def test_origin_marks_shipped_preset_records_and_everything_else_custom(changes, expected):
    """目录条目的来源：启动登记且未被改配的预置记录是 preset，其余都是 custom。"""
    assert agent_repository.agent_origin(_preset_row(**changes)) == expected


def test_topic_patrol_preset_publishes_chat_and_schedule():
    """课题巡检预置发布两个入口：Dock 对话列表与定时配置都靠它。"""
    published = _published(_preset_row(slug="plane-topic-patrol"))

    assert published["surfaces"] == ["chat", "schedule"]
    assert published["task"]["roles"] == ["research.topic_patrol"]
    assert published["task"]["result_kind"] == "findings"
    assert published["schedule"]["default"] == {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"}
    assert set(published["schedule"]["params_schema"]["properties"]) == {
        "lookback_days",
        "max_stages_per_chain",
        "grace_hours",
    }
    assert "approved" not in published["schedule"]


def test_custom_agent_cannot_claim_topic_patrol_role():
    """自建智能体占用课题巡检角色时被拒绝，角色只属于代码拥有的预置。"""
    manifest = {
        "schema": SCHEMA,
        "surfaces": ["chat", "schedule"],
        "task": {"requires_tools": ["research.read"], "roles": ["research.topic_patrol"]},
    }
    with pytest.raises(agent_repository.AgentManifestError):
        agent_repository._parse_custom_manifest(
            manifest, actor_role="superadmin", backend_id="ChatbotAgent", context={}
        )
