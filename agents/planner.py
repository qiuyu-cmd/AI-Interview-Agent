"""规划代理：根据获准的岗位材料和技能标签生成主问题考点计划。"""

from backend.model import generate
from backend.schemas import Plan
from tools.executor import invoke

PLANNING_INPUTS = {
    "get_candidate_profile": "岗位信息",
    "get_resume": "简历技能",
    "get_job_description": "岗位描述",
}

# 模型产出的考点不足时，按顺序用这些兜底维度补齐。
FALLBACK_TOPICS = (
    "个人项目与职责",
    "专业基础",
    "问题定位",
    "设计取舍",
    "团队协作",
    "质量保障",
    "成本优化",
    "复盘成长",
)


async def planner(state):
    """让工作流按授权注入规划材料，模型不能自主检索简历。"""
    config = state["setup"]
    materials = {}
    for name, label in PLANNING_INPUTS.items():
        if name not in state["reads"]:
            continue
        if name == "get_resume" and not state["has_resume"]:
            continue
        if name == "get_job_description" and not state["has_jd"]:
            continue
        materials[label] = await invoke(state, "planner", name)
    count = config["count"]
    materials["题量"] = count
    materials["考察维度"] = config.get("focus", "专业基础和项目经验")
    plan = await generate(
        "面试规划师",
        f"为候选人规划恰好{count}个不同的主问题，每项写一个具体、简短的考点，结合岗位和项目经历，不要提供答案。",
        materials,
        Plan,
        actor="planner",
        state=state,
    )
    topics = plan["topics"][:count]
    for topic in FALLBACK_TOPICS:
        if len(topics) >= count:
            break
        if topic not in topics:
            topics.append(topic)
    await invoke(state, "planner", "save_interview_plan", {"topics": topics})
