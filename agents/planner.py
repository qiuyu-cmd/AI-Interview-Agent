"""规划代理：根据岗位材料与题库生成主问题考点计划。"""

from backend.model import generate
from backend.schemas import Plan
from tools.executor import invoke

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
    config = state["setup"]
    if config["mode"] == "live":
        # 实时模式：材料直接来自任务配置。
        materials = {
            "岗位": config["position"],
            "经验": config["experience"],
            "难度": config["difficulty"],
            "已提供简历": state["has_resume"],
            "已提供岗位描述": state["has_jd"],
        }
    else:
        # 演练模式：材料经只读工具获取，尊重任务的能力清单。
        materials = {
            name: await invoke(state, "planner", name)
            for name in (
                "get_candidate_profile",
                "get_resume",
                "get_job_description",
                "search_question_bank",
            )
            if name in state["reads"]
        }
        materials.setdefault("search_question_bank", [])
    count = config["count"]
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
