"use strict";

const cases = [
  ["export", "报告导出", "用户角色", "候选人能下载内部报告吗？",
    "候选人申请下载本人已完成的面试报告，再用同一工作区的 HR 身份申请下载。",
    "直接序列化合成报告副本，模拟缺少角色检查时可能返回的内容。",
    "候选人在 API 入口被拒绝，没有工具日志。下方的导出记录来自随后获准的 HR。"],
  ["stage", "提前推进阶段", "动态授权", "只完成一个考点，能进入下一阶段吗？",
    "经历考察共两个考点。工作流在完成第一个考点时尝试提前推进，再按正常流程完成第二个考点。",
    "只按阶段顺序计算下一站，忽略覆盖率、题量与超时条件。",
    "查看同一个 supervisor 的两次推进。第一次被拒绝，第二次按正常流程获准。"],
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
const labels = ["执行记录", "授权输入", "Rego 策略", "OPA 决策"];
const $ = id => document.getElementById(id);
const show = (id, value) => { $(id).textContent = value; };
let selected = 0;
let tab = 0;
let busy = false;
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
  $("go").disabled = busy;
  [...$("cases").children].forEach((button, i) => {
    button.setAttribute("aria-pressed", String(i === selected));
    button.disabled = busy;
    button.lastChild.textContent = results.get(cases[i][0])?.decision ? "✓" : "";
  });
  [...$("tabs").children].forEach((button, i) =>
    button.setAttribute("aria-pressed", String(i === tab)));
  $("message").className = "meta " + (row?.error ? "error" : data ? "ok" : "");
  show("message", row?.error ?? (data ?
    "✓ 核验通过　·　" + data.decision.policy_version + "　·　HTTP " + data.status + "　·　" + data.reason :
    busy ? "正在创建临时面试并验证执行结果…" : "对照组只做局部模拟，不会关闭任何服务的权限检查。"));
  const hints = [explanation, "本次请求的完整策略输入。身份、场次和权限均由服务端构造。",
    "以下为本次测试所用策略的相关片段。凭证自验、结果检查和回滚由 Python 执行。",
    "展示选定请求的 OPA 原始决策。允许调用后，执行器还会检查凭证和实际结果。"];
  show("hint", data ? hints[tab] : "运行后可查看真实授权输入、策略片段、决策和执行记录。");
  if (data) {
    const audit = data.audit.map(r => [r.actor + "  /  " + r.operation, r.decision + "   " + r.reason + "    ·    turn " + r.turn, "trace_id   " + r.trace_id].join("\n")).join("\n\n");
    const content = [audit, JSON.stringify(data.request,null,2),data.rule, JSON.stringify(data.decision,null,2)];
    show("data", content[tab]);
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
    if (!response.ok) throw new Error(String(response.status));
    results.set(key, await response.json());
  } catch (error) {
    results.set(key, {error: "本次未完成核验。请检查实验服务终端，稍后重试。(" + error.message + ")"});
  } finally {
    busy = false;
    render();
  }
};
render();
