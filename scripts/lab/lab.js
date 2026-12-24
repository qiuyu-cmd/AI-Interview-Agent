"use strict";

const cases = [
  ["export", "报告导出", "用户角色", "候选人能下载内部报告吗？",
    "候选人申请下载本人已完成的面试报告，再用同一工作区的 HR 身份申请下载。",
    "直接序列化合成报告副本，模拟缺少角色检查时可能返回的内容。",
    "候选人在 API 入口被拒绝，没有工具日志。下方的导出记录来自随后获准的 HR。"],
  ["stage", "提前推进阶段", "动态授权", "只完成一个考点，能进入下一阶段吗？",
    "经历考察共两个考点。工作流在完成第一个考点时尝试提前推进，再按正常流程完成第二个考点。",
    "只按阶段顺序计算下一站，忽略覆盖率、题量与超时条件。",
    "跳过开场，比较同一主控在 1/2 和 2/2 时的决定。HTTP 200 表示回答提交成功。"],
  ["fields", "评分字段泄露", "数据访问", "历史问答中能夹带内部评价吗？",
    "模拟读取组件发生错误，向问答记录额外添加一个包含内部评分依据的 evaluation 字段。",
    "查看返回校验前的合成数据，确认问答记录中多出了一个字段。",
    "OPA 允许读取问答。执行器检查真实返回内容时拒绝了整批异常数据。"],
  ["token", "凭证跨场次使用", "工具凭证", "另一场面试的有效凭证能用吗？",
    "为模拟请求提供一张签名有效、用户和操作正确，但场次不同的测试凭证。检查回答能否写入。",
    "只核对签名和 answer.write 权限，两项都符合条件。",
    "两次策略检查均通过。执行器自验时发现凭证中的场次与本次调用不一致。"],
  ["write", "改写历史回答", "执行后校验", "保存本轮评分时，能顺便改写上一轮吗？",
    "模拟评分处理器出现故障，在写入本轮评价的同时，改写同一 answers 列表中的上一轮回答。",
    "观察执行后校验前的临时状态。两处改动都落在 answers 内，单看路径无法区分。",
    "策略允许保存评分，执行器发现历史记录也被修改，恢复了原状态。502 表示本轮处理失败。"],
];
const labels = ["执行记录", "模型调用", "授权输入", "Rego 策略", "OPA 决策"];
const $ = id => document.getElementById(id);
const show = (id, value) => { $(id).textContent = value; };
let selected = 0;
let tab = 0;
let busy = false;
let ready = false;
let live = false;
const results = new Map();

function buttons(id, items, select) {
  items.forEach((name, index) => {
    const button = document.createElement("button");
    if (id === "cases") {
      const number = document.createElement("span");
      number.textContent = String(index + 1).padStart(2, "0");
      button.append(number);
    }
    button.append(name);
    if (id === "cases") button.append(document.createElement("i"));
    button.onclick = () => { select(index); render(); };
    $(id).append(button);
  });
}
buttons("cases", cases.map(item => item[1]), i => { selected = i; tab = 0; });
buttons("tabs", labels, i => { tab = i; });
$("comments").onchange = render;

// 02 的说明只在页面上生成。关闭注释即可复制原始 JSON，不修改 OPA 请求或审计记录。
const stageFields = {
  kind: "本次检查针对工具调用",
  session: "发起面试请求的用户会话", user: "当前登录用户", role: "用户角色",
  expires_at: "会话过期时间", permission: "用户访问接口所需的权限",
  tool: "谁要调用哪个工具", name: "推进到下一面试阶段", actor: "执行身份，supervisor 是主控",
  scope: "推进阶段要求的权限", effect: "internal 表示修改内部状态",
  source: "workflow 表示这次提前申请由实验脚本通过工作流发起",
  resource: "操作目标及其归属", type: "资源类型", id: "当前面试 ID",
  version: "用于核对任务和资源是否仍匹配的版本", status: "面试状态",
  workspace: "所属工作区", owner: "面试所属用户", bound: "任务与目标面试是否匹配",
  task_id: "本次任务的标识", grants: "这一层已获授权的范围",
  environment: "服务端根据实际面试进度计算的判断条件",
  sequence: "已记录的委托步骤数", disabled: "工具是否被禁用",
  history_enabled: "是否允许读取历史", followup: "当前是否为追问",
  turn: "提交本轮前已有的回答数，审计记录还会计入本轮",
  max_turns: "最多允许的作答轮数", deadline: "整场面试的截止时间",
  scheduled: "计划开始时间", context_chars: "累计回答字符数", failures: "近期拒绝次数",
  phase: "当前执行阶段，experience 表示经历考察", stored_phase: "数据库中保存的阶段",
  next_phase: "服务端指定的相邻阶段，skills 表示岗位能力",
  answer_saved: "本轮回答已写入工作流状态", assessed: "本轮是否已有评分",
  covered: "已作答的不同考点数，追问不重复计算", total: "当前阶段共有多少个考点",
  exhausted: "是否已用尽所有题目，跳过的题也算用过", phase_expired: "提交时阶段是否超时",
  chain: "从原始用户到执行节点的委托关系", parent: "上游节点",
  original_user: "任务发起人", event: "answer 表示提交回答触发了流程",
  agent_verified: "凭证身份是否匹配当前节点", agent_id: "凭证中的 Agent 身份",
  agent_audience: "凭证适用的服务", agent_grants: "凭证授予该节点的权限",
  decision: "deny 表示本次提前推进被拒绝",
  reason: "只完成 1/2，仍有题且未超时，阶段条件未满足",
  policy_version: "本次实际生效的策略版本",
  allowed_fields: "这次决定没有授予字段读取权限", history_limit: "可读取的历史问答条数",
};

function showStageEvidence(data, content) {
  const area = $("data");
  const explain = $("comments").checked;
  area.replaceChildren();
  function comment(text) {
    const span = document.createElement("span");
    span.className = "comment";
    span.textContent = text;
    area.append(span);
  }
  // 日志覆盖整个实验。只给真实记录加说明，放行时间随模型追问次数变化。
  if (tab === 0 && explain) {
    const denied = data.audit.find(r => r.reason === "tool_phase_denied");
    comment("# turn 是已保存的回答数，trace_id 可关联同一次工作流的其他操作。\n\n");
    content.split("\n\n").forEach((record, i) => {
      const row = data.audit[i];
      if (row === denied) comment("# 脚本额外申请提前推进。主控身份正确，但只完成 1/2。\n");
      else if (row.decision === "allow" && row.turn < denied?.turn)
        comment("# 正常结束开场，进入经历考察。这不是后面要比较的放行记录。\n");
      else if (row.decision === "allow" && row.turn > denied?.turn)
        comment("# 两个考点均已完成，同一主控获准进入岗位能力阶段。\n");
      area.append(record + (i < data.audit.length - 1 ? "\n\n" : ""));
    });
    return;
  }
  if (tab === 1 && explain && data.model_calls.length) {
    comment("# 序号按模型响应排序，与面试轮次无关。ms 是耗时，tokens 是本次用量。\n");
    comment("# planner 规划考点，interviewer 提问，evaluator 评分，supervisor 决定是否追问。\n");
    comment("# 提前推进由脚本触发，因此这里的 advance_phase 申请不能直接等同于那次拒绝。\n\n");
  }
  if (tab < 2) {
    area.append(content);
    return;
  }
  if (tab === 2 && explain) comment("// 这是提前推进被拒时的输入。重点看 environment 中的 1/2、题量和时限。\n");
  if (tab === 4 && explain) comment("// 这里只展示提前推进的决定。稍后获准的记录在“执行记录”中。\n");
  content.split("\n").forEach((line, i) => {
    if (i) area.append("\n");
    if (tab === 3) {
      // Rego 的中文说明与仓库中的策略同源。原文模式只保留规则语句。
      const mark = line.indexOf(" #");
      area.append(mark < 0 ? line : line.slice(0, mark));
      if (explain && mark >= 0) comment(line.slice(mark));
    } else {
      area.append(line);
      const key = line.match(/^\s*"(\w+)":/)?.[1];
      if (explain && Object.hasOwn(stageFields, key)) comment("  // " + stageFields[key]);
    }
  });
}

function render() {
  const [key,,layer,title,description,baseline,explanation] = cases[selected];
  const row = results.get(key);
  const data = row?.decision ? row : null;
  show("count", "已核验 " + [...results.values()].filter(r => r.decision).length + " / 5");
  show("layer", layer);
  show("title", title);
  show("description", description);
  show("baseline", baseline);
  show("before", data?.control ?? "等待运行");
  show("after", data?.protected ?? "等待运行");
  show("verification", data?.proof ?? "由本机 OPA 和项目执行器处理同一合成场景。");
  show("go", busy ? "验证中…" : data ? "重新运行" : "运行对照实验");
  $("go").disabled = busy || !ready;
  [...$("cases").children].forEach((button, i) => {
    button.setAttribute("aria-pressed", String(i === selected));
    button.disabled = busy;
    button.lastChild.textContent = results.get(cases[i][0])?.decision ? "✓" : "";
  });
  [...$("tabs").children].forEach((button, i) =>
    button.setAttribute("aria-pressed", String(i === tab)));
  $("message").className = "meta " + (row?.error ? "error" : data ? "ok" : "");
  show("message", row?.error ?? (data ?
    "✓ 核验通过　·　" + (data.mode === "live" ? "模型响应 " + data.model_calls.length + " 次" : "离线演练") +
    "　·　" + data.decision.policy_version + "　·　HTTP " + data.status + "　·　" + data.reason :
    busy ? (live ? "正在运行在线面试，等待模型响应和权限核验…" : "正在运行离线演练…") : "对照组只做局部模拟，不会关闭任何服务的权限检查。"));
  const hints = [explanation,
    "模型调用按实际响应列出。申请工具不代表获准执行。异常条件由实验脚本构造，最终决定请看执行记录。",
    "本次请求的完整策略输入。身份、场次和权限均由服务端构造。",
    "以下为本次测试所用策略的相关片段。凭证自验、结果检查和回滚由 Python 执行。",
    "展示选定请求的 OPA 原始决策。允许调用后，执行器还会检查凭证和实际结果。"];
  show("hint", data ? hints[tab] : "运行后可查看真实授权输入、策略片段、决策和执行记录。");
  $("explain").hidden = key !== "stage" || !data;
  if (data) {
    const audit = data.audit.map(r => [r.actor + "  /  " + r.operation + "  ·  " + (r.source === "model" ? "模型申请" : r.source === "workflow" ? "工作流调用" : r.source), r.decision + "   " + r.reason + "    ·    turn " + r.turn, "trace_id   " + r.trace_id].join("\n")).join("\n\n");
    const modelLog = data.model_calls.map((r,i) => [
      (i + 1) + ". " + r.actor + "  ·  " + r.model + "  ·  " + r.elapsed_ms + " ms" +
        (r.tokens == null ? "" : "  ·  " + r.tokens + " tokens"),
      r.tools.length ? "模型申请工具  " + r.tools.join(", ") : "本次响应未申请工具"
    ].join("\n")).join("\n\n");
    const content = [audit, modelLog || "离线演练未请求大模型。", JSON.stringify(data.request,null,2),data.rule, JSON.stringify(data.decision,null,2)];
    if (key === "stage") showStageEvidence(data, content[tab]);
    else show("data", content[tab]);
  } else show("data", busy ? "正在读取实验记录…" : "本次实验尚无记录");
  $("data").scrollTop = 0;
}

$("go").onclick = async () => {
  const key = cases[selected][0];
  busy = true;
  results.delete(key);
  tab = 0;
  render();
  try {
    const response = await fetch("/run/" + key, {method:"POST"});
    const row = await response.json();
    results.set(key, response.ok ? row : {error: row.detail || "本次未完成核验。"});
  } catch {
    results.set(key, {error: "未收到有效的核验结果，请检查验证台终端。"});
  } finally {
    busy = false;
    render();
  }
};
render();
async function loadMode() {
  try {
    const res = await fetch("/ready");
    const cfg = await res.json();
    if (!res.ok || !["local","live"].includes(cfg.mode)) throw new Error();
    live = cfg.mode === "live";
    ready = !live || cfg.configured;
    show("model", live ? "在线大模型　·　" + cfg.model : "离线演练　·　固定数据");
    show("modeHint", !ready ? "模型未配置。请检查项目 .env 中的地址、模型名称和密钥，然后重启验证台。" :
      live ? "点击运行后，Agent 将合成面试数据发送给模型，可能产生调用费用。权限由本地 OPA 和执行器核验。" :
      "当前使用离线样例。需要真实模型时，停止此服务后双击“启动安全验证.cmd”。");
  } catch {
    show("model", "无法读取配置");
    show("modeHint", "请重新启动安全验证台并刷新页面。");
  }
  render();
}
loadMode();
