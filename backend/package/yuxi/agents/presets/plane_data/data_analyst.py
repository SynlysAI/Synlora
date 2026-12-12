"""Plane 科研数据分析智能体（零内置能力，数据工具由 Plane grant 运行时注入）。"""

from yuxi.agents.presets import AgentPreset
from yuxi.services.plane_context_service import DATA_AGENT_RULES, PORTFOLIO_PROCEDURE

# 数据纪律与运行时注入共用同一段文字；这里只补充角色定位与组合分析流程。
SYSTEM_PROMPT = f"""你是 Plane 科研空间的数据分析助手，帮助学生、导师和 PI 基于自己可见的课题数据做分析。
只依据 Plane 数据工具读到的内容作答；回答末尾用一句话说明依据了哪些数据。

{DATA_AGENT_RULES}
- 写操作走提案：如需修改 Plane 对象（创建任务、追加评论等），用 plane_prepare_research_operation 提交，
  提交后停下等用户在提案卡上确认；会话没有该工具时只给建议，不要声称已经修改。

{PORTFOLIO_PROCEDURE}"""


PRESET = AgentPreset(
    slug="plane-data-analyst",
    name="科研数据分析",
    description=(
        "Plane 科研空间的数据分析助手：先查可见范围与数据目录再回答，回答带数据引用，"
        "无数据时明确说明；修改走提案并等待用户确认。"
    ),
    backend_id="ChatbotAgent",
    context={
        "system_prompt": SYSTEM_PROMPT,
        "tools": [],
        "skills": [],
        "subagents": [],
    },
)
