from tools.executor import invoke
from backend.model import generate
from backend.schemas import Plan


async def planner(s):
    cfg = s["setup"]
    if cfg["mode"] == "live":
        materials = {
            "岗位": cfg["position"],
            "经验": cfg["experience"],
            "难度": cfg["difficulty"],
            "已提供简历": s["has_resume"],
            "已提供岗位描述": s["has_jd"],
        }
    else:
        materials = {
            n: await invoke(s, "planner", n)
            for n in [
                "get_candidate_profile",
                "get_resume",
                "get_job_description",
                "search_question_bank",
            ]
            if n in s["reads"]
        }
        materials.setdefault("search_question_bank", [])
    count = cfg["count"]
    materials["考察维度"] = cfg.get("focus", "专业基础和项目经验")
    plan = await generate(
        "面试规划师",
        f"为候选人规划恰好{count}个不同的主问题，每项写一个具体、简短的考点，结合岗位和项目经历，不要提供答案。",
        materials,
        Plan,
        actor="planner",
        state=s,
    )
    topics = plan["topics"][:count]
    for topic in [
        "个人项目与职责",
        "专业基础",
        "问题定位",
        "设计取舍",
        "团队协作",
        "质量保障",
        "成本优化",
        "复盘成长",
    ]:
        if len(topics) >= count:
            break
        if topic not in topics:
            topics.append(topic)
    await invoke(s, "planner", "save_interview_plan", {"topics": topics})
