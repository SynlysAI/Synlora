"""协作 Bot 运行契约的版本与安全摘要测试。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker, ValidationError as SchemaValidationError
from pydantic import ValidationError
from yuxi.services.bot_collaboration_contract import (
    CapabilityRef,
    COLLABORATION_CONTRACT_SCHEMA,
    ConfirmationBinding,
    DeliveryRef,
    ExecutionAttemptRef,
    FindingRef,
    InteractionRef,
    ProposalRef,
    ResourceRef,
    RunContractRevision,
    ScopeResolution,
    TaskBrief,
    ThreadRef,
    TurnRef,
    collaboration_digest,
)

DATA_DIR = Path(__file__).parents[2] / "data" / "bot-contracts"
SCHEMA_PATH = DATA_DIR / "bot-collaboration.v1.json"
VECTOR_PATH = DATA_DIR / "vectors" / "bot-collaboration.v1.json"
MODELS = {
    "CapabilityRef": CapabilityRef,
    "ResourceRef": ResourceRef,
    "DeliveryRef": DeliveryRef,
    "ScopeResolution": ScopeResolution,
    "TaskBrief": TaskBrief,
    "ThreadRef": ThreadRef,
    "TurnRef": TurnRef,
    "FindingRef": FindingRef,
    "ProposalRef": ProposalRef,
    "ExecutionAttemptRef": ExecutionAttemptRef,
    "ConfirmationBinding": ConfirmationBinding,
    "InteractionRef": InteractionRef,
    "RunContractRevision": RunContractRevision,
}


def _json(path: Path) -> dict:
    """读取契约快照。"""
    return json.loads(path.read_text(encoding="utf-8"))


def _vector() -> dict:
    """返回共享运行契约正例。"""
    return _shared_vectors()["run-contract-valid"]


def _shared_vectors() -> dict[str, dict]:
    """返回可独立复制的共享向量，避免用例修改相同时相互污染。"""
    accepted = {item["name"]: item["payload"] for item in _json(VECTOR_PATH)["vectors"] if item["expect"] == "accept"}
    vectors = {}
    for item in _json(VECTOR_PATH)["vectors"]:
        payload = json.loads(json.dumps(accepted[item["payload_ref"]])) if "payload_ref" in item else item["payload"]
        if "mutate" in item:
            _mutate(payload, item["mutate"])
        vectors[item["name"]] = payload
    return vectors


def _mutate(payload: dict, mutation: dict) -> None:
    """执行共享向量中有限的正负输入变换。"""
    parts = [part.replace("~1", "/").replace("~0", "~") for part in mutation["path"].split("/")[1:]]
    parent = payload
    for part in parts[:-1]:
        parent = parent[int(part)] if isinstance(parent, list) else parent[part]
    key = parts[-1]
    if mutation["op"] == "replace":
        if isinstance(parent, list):
            parent[int(key)] = mutation["value"]
        else:
            parent[key] = mutation["value"]
    elif mutation["op"] == "add":
        parent[key] = mutation["value"]
    elif mutation["op"] == "remove":
        if isinstance(parent, list):
            del parent[int(key)]
        else:
            del parent[key]
    else:
        raise AssertionError(f"unsupported vector mutation: {mutation['op']}")


def _is_rfc3339(value: object) -> bool:
    """拒绝没有显式时区的时间，保持跨服务期限语义一致。"""
    if not isinstance(value, str):
        return True
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return parsed.tzinfo is not None


FORMAT_CHECKER = FormatChecker()
FORMAT_CHECKER.checkers["date-time"] = (_is_rfc3339, ValueError)


def _schema_validator(schema: dict, definition: str) -> Draft202012Validator:
    """用 Plane 拥有的规范 Schema 校验一项公共定义。"""
    if definition == "RunContractRevision":
        return Draft202012Validator(schema, format_checker=FORMAT_CHECKER)
    scoped = {
        "$schema": schema["$schema"],
        "$defs": schema["$defs"],
        "$ref": f"#/$defs/{definition}",
    }
    return Draft202012Validator(scoped, format_checker=FORMAT_CHECKER)


def _confirmation(**updates) -> ConfirmationBinding:
    payload = {
        "run_id": "run-example",
        "contract_revision": 1,
        "action_key": "report.submit",
        "capability": {"capability_id": "plane.report.submit", "version": "1"},
        "input_digest": "a" * 64,
        "target": {
            "provider": "plane",
            "kind": "report",
            "object_id": "report-example",
            "version": "4",
        },
        "delivery": {
            "provider": "synlora",
            "kind": "DOMAIN_OBJECT",
            "object_id": "report-example",
            "version": "4",
        },
        "policy_revision": "policy-3",
        "rule_version": "weekly-write.v1",
        "operation_id": "operation-example",
        "expires_at": "2026-12-31T08:00:00Z",
        **updates,
    }
    return ConfirmationBinding.model_validate(payload)


def test_shared_run_contract_vector_round_trips():
    vector = _vector()
    parsed = RunContractRevision.model_validate(vector)

    assert parsed.schema_id == COLLABORATION_CONTRACT_SCHEMA
    assert parsed.canonical_payload() == vector
    assert len(parsed.digest()) == 64


def test_contract_digest_ignores_unordered_context_lists():
    """能力、关系与范围对象的排列不改变同一授权上下文的摘要。"""
    first = _vector()
    second = json.loads(json.dumps(first))
    first["capabilities"].append({"capability_id": "plane.report.save_draft", "version": "1"})
    first["task"]["scope"]["relation_modes"].append("viewer")
    first["task"]["scope"]["objects"].append(
        {
            "provider": "plane",
            "kind": "project",
            "object_id": "project-other",
            "version": "2",
        }
    )
    second = json.loads(json.dumps(first))
    second["capabilities"].reverse()
    second["task"]["scope"]["relation_modes"].reverse()
    second["task"]["scope"]["objects"].reverse()

    assert RunContractRevision.model_validate(first).digest() == RunContractRevision.model_validate(second).digest()


def test_python_models_match_canonical_schema_fields():
    """两侧模型不能各自新增、删除或改名协议字段。"""
    schema = _json(SCHEMA_PATH)

    for definition, model in MODELS.items():
        contract = schema if definition == "RunContractRevision" else schema["$defs"][definition]
        fields = {field.alias or name: field.is_required() for name, field in model.model_fields.items()}

        assert set(fields) == set(contract["properties"])
        assert {name for name, required in fields.items() if required} == set(contract.get("required", []))


@pytest.mark.parametrize(
    "vector",
    _json(VECTOR_PATH)["vectors"],
    ids=lambda item: item["name"],
)
def test_shared_vectors_match_python_and_canonical_models(vector: dict):
    """Plane Schema 与 Synlora Pydantic 模型对共享输入作出一致判断。"""
    schema = _json(SCHEMA_PATH)
    payload = _shared_vectors()[vector["name"]]
    validator = _schema_validator(schema, vector["definition"])
    model = MODELS[vector["definition"]]

    if vector["expect"] == "accept":
        validator.validate(payload)
        model.model_validate(payload)
    else:
        with pytest.raises(SchemaValidationError):
            validator.validate(payload)
        with pytest.raises(ValidationError):
            model.model_validate(payload)


def test_shared_digest_vectors_match_canonical_json():
    """两端必须对同一 UTF-8 规范 JSON 得到相同 SHA-256。"""
    for item in _json(VECTOR_PATH)["digest_vectors"]:
        assert collaboration_digest(item["payload"]) == item["sha256"]


def test_collaboration_digest_normalizes_equivalent_timezones():
    """等价时刻换用不同偏移不能改变确认或契约摘要。"""
    utc = _confirmation(expires_at="2026-12-31T08:00:00Z")
    offset = _confirmation(expires_at=datetime(2026, 12, 31, 16, tzinfo=timezone(timedelta(hours=8))).isoformat())

    assert utc.canonical_payload()["expires_at"] == "2026-12-31T08:00:00Z"
    assert utc.digest() == offset.digest()
    assert utc.binding_digest() == offset.binding_digest()


def test_contract_rejects_unknown_fields_and_credentials():
    vector = _vector()
    vector["provider_url"] = "https://example.invalid"

    with pytest.raises(ValidationError):
        RunContractRevision.model_validate(vector)

    vector = _vector()
    vector["task"]["delivery"]["token"] = "not-a-secret"
    with pytest.raises(ValidationError):
        RunContractRevision.model_validate(vector)


def test_confirmation_digest_covers_security_binding_but_not_labels():
    base = _confirmation()
    target_changed = _confirmation(
        target={
            "provider": "plane",
            "kind": "report",
            "object_id": "report-example",
            "version": "5",
        }
    )
    capability_changed = _confirmation(capability={"capability_id": "plane.report.submit", "version": "2"})
    delivery_changed = _confirmation(
        delivery={
            "provider": "synlora",
            "kind": "THREAD_ARTIFACT",
            "object_id": "artifact-example",
            "version": "1",
        }
    )

    assert base.binding_digest() != target_changed.binding_digest()
    assert base.binding_digest() != capability_changed.binding_digest()
    assert base.binding_digest() != delivery_changed.binding_digest()
    assert base.binding_digest() == _confirmation().binding_digest()


def test_contract_rejects_naive_expiry_and_duplicate_capabilities():
    vector = _vector()
    vector["expires_at"] = "2026-12-31T08:00:00"
    with pytest.raises(ValidationError):
        RunContractRevision.model_validate(vector)


def test_finding_contract_requires_evidence():
    with pytest.raises(ValidationError):
        FindingRef.model_validate(
            {
                "finding_id": "finding-example",
                "subject": {
                    "provider": "plane",
                    "kind": "project",
                    "object_id": "project-example",
                    "version": "1",
                },
                "evidence_refs": [],
            }
        )

    vector = _vector()
    vector["capabilities"].append(dict(vector["capabilities"][0]))
    with pytest.raises(ValidationError):
        RunContractRevision.model_validate(vector)
