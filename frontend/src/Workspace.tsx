import { useEffect, useState } from "react";
import {
  ArrowRight,
  ClipboardList,
  Users,
  FileUp,
  Headphones,
  Check,
  Plus,
  RefreshCw,
  ShieldCheck,
  LockKeyhole,
  CalendarClock,
  Files,
  AudioLines,
} from "lucide-react";
import { api } from "./api";
import { Wave } from "./Wave";
import "./workspace.css";

type Version = { id: string; version: number; filename: string };
type Person = { id: string; name: string; versions: Version[] };
type Task = {
  phase?: { label: string; step: number };
  id: string;
  candidate_name: string;
  position: string;
  status: string;
  duration: number;
  total: number;
  created: number;
  scheduled_at: number;
  deadline: number;
  mode: string;
  resume_version: number;
  score?: number;
};
const toolConditions: Record<string, string> = {
  get_plan_state: "考察阶段和快速演练可查当前考点，不返回后续题目。",
  record_note: "仅追加本轮评分依据，限 300 字，主题须与当前阶段一致。",
  advance_phase: "只允许进入相邻阶段。考察阶段需覆盖达标、题目用尽或到时。",
  end_interview: "正常收尾、主动结束或整场到时，均在生成报告后关闭场次。",
};

const dataLabels: Record<string, string> = {
  get_candidate_profile: "候选人基本信息",
  get_resume: "简历技能",
  get_job_description: "岗位描述",
  get_interview_history: "历史问答",
  get_evaluations: "评分记录",
};

type Access = {
  enabled: boolean;
  model_agents: string[];
  resource_type: string;
  agents: string[];
  blocked: string[];
  scope: string;
  side_effect: string;
};
type Props = {
  role: string;
  name: string;
  busy: string;
  onAccounts: () => Promise<void>;
  onStart: (id: string) => void;
  onReport: (s: any) => void;
  onAudit: (task: Task) => void;
  onTest: () => void;
};
const defaults = {
  use_resume: true,
  position: "Python 后端开发工程师",
  experience: "应届生",
  count: 5,
  duration: 30,
  style: "专业",
  difficulty: "进阶",
  mode: "local",
  jd: "",
  focus: "专业基础、项目经验和解决问题的能力",
  rubric: "结合实际案例，关注个人贡献、方案取舍和可核实的结果。",
  weights: [40, 30, 30],
  scheduled_at: "",
};
const when = (t: number) =>
  new Date(t).toLocaleString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
const status: Record<string, string> = {
  published: "待开始",
  active: "进行中",
  done: "已完成",
};

export function TaskDetails({ task }: { task: any }) {
  const c = task.setup;
  return (
    <details className="locked" open={task.status !== "done"}>
      <summary>
        面试设置 ·{" "}
        {task.resume_version ? "简历 V" + task.resume_version : "历史任务"}
      </summary>
      <p>
        {task.candidate_name}　{c.position} · {c.experience} · {c.style} ·{" "}
        {c.difficulty} · {c.count} 题{" "}
        {c.duration && " · " + c.duration + " 分钟"} ·{" "}
        {c.mode === "live" ? "在线模型" : "本地演练"}
      </p>
      <p>
        {task.resume_filename}　
        {c.scheduled_at ? "可开始时间 " + when(c.scheduled_at) : "发布后可开始"}
      </p>
      <p>
        简历技能提取　
        {c.use_resume === false ? "不授权" : "按规划 Agent 权限判断"}
      </p>
      {c.jd && <p>岗位描述　{c.jd}</p>}
      {c.focus && <p>考察重点　{c.focus}</p>}
      {c.rubric && <p>评分标准　{c.rubric}</p>}
      {c.weights && <p>准确性 / 清晰度 / 深度　{c.weights.join("% / ")}%</p>}
    </details>
  );
}

export function Workspace(p: Props) {
  const hr = p.role === "hr",
    candidate = p.role === "candidate";
  const [page, go] = useState("tasks"),
    [tasks, setTasks] = useState<Task[]>([]),
    [people, setPeople] = useState<Person[]>([]),
    [info, setInfo] = useState<any>(),
    [uid, person] = useState(""),
    [rid, version] = useState(""),
    [text, edit] = useState(""),
    [filename, file] = useState(""),
    [name, rename] = useState(""),
    [cfg, set] = useState(defaults),
    [details, inspect] = useState<any>(),
    [error, fail] = useState(""),
    [notice, tell] = useState(""),
    [pending, wait] = useState(false);
  const [, tick] = useState(0);
  useEffect(() => {
    const next = tasks
      .flatMap((t) =>
        t.status === "active"
          ? [t.deadline]
          : t.status === "published"
            ? [t.scheduled_at]
            : [],
      )
      .filter((t) => t > Date.now());
    if (!next.length) return;
    const timer = setTimeout(
      () => tick((n) => n + 1),
      Math.min(2147483647, Math.min(...next) - Date.now() + 100),
    );
    return () => clearTimeout(timer);
  });
  const selected = people.find((a) => a.id === uid);
  const pick = (a?: Person) => {
    person(a?.id || "");
    version(a?.versions[0]?.id || "");
    file("");
    edit("");
    tell("");
  };
  const loading = pending || !!p.busy;
  async function action(fn: () => Promise<void>) {
    if (loading) return;
    fail("");
    tell("");
    wait(true);
    try {
      await fn();
    } catch (e: any) {
      fail(e.message);
      window.scrollTo(0, 0);
    } finally {
      wait(false);
    }
  }
  async function reload() {
    const [list, status, accounts] = await Promise.all([
      api("interviews"),
      api("status"),
      hr ? api("hr/candidates") : Promise.resolve([]),
    ]);
    setTasks(list);
    setInfo(status);
    setPeople(accounts);
    if (!info) {
      set({ ...defaults, mode: status.default_mode });
      pick(accounts.find((a: Person) => a.versions.length) || accounts[0]);
    }
  }
  useEffect(() => {
    void action(reload);
  }, []);
  const move = (to: string) => {
    go(to);
    fail("");
    tell("");
    inspect(null);
    window.scrollTo(0, 0);
  };
  const create = () => {
    set({ ...defaults, mode: info.default_mode });
    move("new");
  };
  const patch = (values: Partial<typeof defaults>) =>
    set({ ...cfg, ...values });
  const sum = cfg.weights.reduce((a, b) => a + b, 0);
  const upload = (f: File) =>
    action(async () => {
      if (f.size > 5 * 1024 * 1024)
        throw new Error("文件超过 5 MB，请选择更小的文件。");
      const result = await api(
        "hr/extract?filename=" +
          encodeURIComponent("resume." + f.name.split(".").pop()),
        f,
      );
      file(f.name);
      edit(result.content);
      tell("已提取文字，请核对后保存。");
    });
  const save = () =>
    action(async () => {
      const result = await api("hr/candidates/" + uid + "/resumes", {
        filename: filename || "粘贴文本",
        content: text,
      });
      version(result.id);
      await reload();
      edit("");
      file("");
      tell(
        "已为 " +
          selected?.name +
          " 保存简历 V" +
          result.version +
          "，可以创建面试了。",
      );
    });
  const publish = () =>
    action(async () => {
      await api("interviews", {
        ...cfg,
        scheduled_at: cfg.scheduled_at
          ? new Date(cfg.scheduled_at).getTime()
          : null,
        candidate_id: uid,
        resume_id: rid,
      });
      await reload();
      move("tasks");
      tell("已发布给 " + selected?.name + "。切换到该候选人身份即可进入面试。");
    });
  const choose = (
    <label>
      候选人
      <select
        value={uid}
        onChange={(e) => pick(people.find((a) => a.id === e.target.value))}
      >
        {people.map((a) => (
          <option key={a.id} value={a.id}>
            {a.name}
          </option>
        ))}
      </select>
    </label>
  );
  const versions = (
    <label>
      简历版本
      <select
        value={rid}
        disabled={!selected?.versions.length}
        onChange={(e) => {
          version(e.target.value);
          edit("");
          file("");
          tell("");
        }}
      >
        {!selected?.versions.length && <option value="">尚未上传简历</option>}
        {selected?.versions.map((v) => (
          <option key={v.id} value={v.id}>
            V{v.version} · {v.filename}
          </option>
        ))}
      </select>
    </label>
  );
  const tasksPanel = (
    <div className="panel listPanel">
      <div className="sectiontitle">
        <h2>
          {candidate ? "我的面试" : "面试任务"}{" "}
          <small>{tasks.length}</small>
        </h2>
        <button type="button" disabled={loading} onClick={() => action(reload)}>
          <RefreshCw size={15} />
          刷新
        </button>
      </div>
      {info && !tasks.length && (
        <div className="empty">
          <ClipboardList size={32} />
          <h3>
            {candidate
              ? "暂无分配给你的面试"
              : "还没有面试任务"}
          </h3>
          <p>
            {candidate
              ? "收到招聘团队通知后，请刷新列表。"
              : "先为候选人保存简历，再设置岗位、题量和评分标准。"}
          </p>
          {hr && (
            <button className="primary" onClick={() => move("people")}>
              <FileUp size={17} />
              前往候选人档案
            </button>
          )}
        </div>
      )}
      {tasks.map((t) => {
        const done = t.status === "done",
          future = t.status === "published" && t.scheduled_at > Date.now(),
          elapsed =
            t.status === "active" && t.deadline && t.deadline <= Date.now();
        return (
          <div key={t.id} className="taskItem">
            <span className="initial">
              {candidate ? (
                <AudioLines size={22} />
              ) : (
                t.candidate_name.slice(0, 1)
              )}
            </span>
            <div className="taskName">
              <strong>
                {!candidate && t.candidate_name + " · "}
                {t.position}
              </strong>
              <small>
                {t.status === "active" && t.phase && `${t.phase.label} · `}
                {t.total} 道主问题
                {t.duration ? " · " + t.duration + " 分钟" : ""} ·{" "}
                {t.mode === "local" ? "本地演练" : "在线模型"}
                {hr && t.resume_version ? " · 简历 V" + t.resume_version : ""}
              </small>
              <small>
                {t.scheduled_at
                  ? "可开始时间 " + when(t.scheduled_at)
                  : "发布于 " + when(t.created)}
              </small>
            </div>
            <span className={"badge " + t.status}>
              {elapsed ? "已到时" : status[t.status]}
              {hr && done && t.score != null ? " · " + t.score + " 分" : ""}
            </span>
            {candidate ? (
              !done && (
                <button
                  className="primary"
                  disabled={loading || future}
                  onClick={() => p.onStart(t.id)}
                >
                  {future
                    ? "未到时间"
                    : elapsed
                      ? "结束面试"
                      : t.status === "active"
                        ? "继续面试"
                        : "开始面试"}
                </button>
              )
            ) : (
              <div className="taskActions">
                <button
                  className="ghost"
                  disabled={loading}
                  onClick={() => p.onAudit(t)}
                >
                  调用记录
                </button>
                <button
                  className="ghost"
                  disabled={loading}
                  onClick={() => action(async () => {
                    const data = await api("interviews/" + t.id);
                    if (data.status === "done") p.onReport(data);
                    else inspect(data);
                  })}
                >
                  {done ? "查看报告" : "查看设置"}
                </button>
              </div>
            )}
          </div>
        );
      })}
      {details && (
        <div className="overlay" onClick={() => inspect(null)}>
          <div className="modal detailBox" onClick={(e) => e.stopPropagation()}>
            <TaskDetails task={details} />
            <button className="primary" onClick={() => inspect(null)}>
              关闭
            </button>
          </div>
        </div>
      )}
    </div>
  );
  function renderAccess(group: "tools" | "operations") {
    return Object.entries<Access>(info?.[group] ?? {})
      .filter(([, entry]) => group === "tools" || entry.side_effect === "none")
      .map(([tool, entry]) => (
        <div className="capability" key={tool}>
          <div>
            <strong>{group === "tools" ? tool : dataLabels[tool] ?? tool}</strong>
            <small>
              {entry.scope} · {entry.resource_type} · {entry.side_effect}
            </small>
            {group === "tools" && <small>{toolConditions[tool]}</small>}
          </div>
          <div>
            {!entry.enabled && <small>预留 · 未启用</small>}
            {entry.agents.map((actor) =>
              entry.side_effect === "none" ? (
                <label key={actor}>
                  <input
                    type="checkbox"
                    disabled={loading || !entry.enabled}
                    checked={entry.enabled && !entry.blocked.includes(actor)}
                    onChange={(event) => {
                      const enabled = event.target.checked;
                      void action(async () =>
                        setInfo(await api("hr/access", { actor, tool, enabled })),
                      );
                    }}
                  />
                  {actor}
                  {group === "tools" &&
                    (entry.model_agents.includes(actor) ? " · 模型及流程" : " · 流程")}
                </label>
              ) : (
                <small key={actor}>
                  {actor}
                  {entry.model_agents.includes(actor) ? " · 模型可申请" : " · 流程"}
                </small>
              ),
            )}
          </div>
        </div>
      ));
  }

  return (
    <div className="work">
      {hr && (
        <div className="workHead">
          <div className="switcher">
            <button
              data-on={page === "tasks"}
              disabled={loading}
              onClick={() => move("tasks")}
            >
              <ClipboardList size={17} />
              面试任务
            </button>
            <button
              data-on={page === "people"}
              disabled={loading}
              onClick={() => move("people")}
            >
              <Users size={17} />
              候选人档案
            </button>
            <button
              data-on={page === "permissions"}
              disabled={loading}
              onClick={() => move("permissions")}
            >
              <ShieldCheck size={17} />
              工具权限
            </button>
          </div>
          {page !== "new" && (
            <button
              className="primary"
              disabled={loading || !info}
              onClick={create}
            >
              <Plus size={17} />
              新建面试
            </button>
          )}
        </div>
      )}
      {error && (
        <div className="alert" role="alert">
          {error}
        </div>
      )}
      {(notice || p.busy) && (
        <div className="notice" role="status">
          {p.busy || notice}
        </div>
      )}
      {candidate && (
        <>
          <section className="poster welcome">
            <Wave />
            <div className="eyebrow">
              <i /> 语音面试
            </div>
            <h2>{p.name}，你好</h2>
            <p>
              面试开始前，请在安静的环境中测试麦克风。也可以直接输入文字作答。
            </p>
            <button onClick={p.onTest} disabled={loading}>
              <Headphones size={18} />
              测试麦克风
            </button>
          </section>
          {tasksPanel}
        </>
      )}
      {hr && page === "tasks" && (
        <>
          <div className="poster overview">
            <Wave />
            <div className="eyebrow">
              <i /> HR 工作台
            </div>
            <div className="numbers">
              {Object.entries(status).map(([k, v]) => (
                <div key={k}>
                  <strong>{tasks.filter((t) => t.status === k).length}</strong>
                  {v}
                </div>
              ))}
            </div>
          </div>
          {tasksPanel}
        </>
      )}
      {hr && page === "people" && (
        <div className="archive">
          <section className="panel side">
            <h2>候选人</h2>
            <form
              className="add"
              onSubmit={(e) => {
                e.preventDefault();
                void action(async () => {
                  const a = await api("hr/candidates", { name });
                  await reload();
                  pick({ ...a, versions: [] });
                  rename("");
                  await p.onAccounts();
                });
              }}
            >
              <input
                aria-label="候选人姓名"
                placeholder="输入候选人姓名"
                value={name}
                maxLength={32}
                onChange={(e) => rename(e.target.value)}
              />
              <button
                className="primary"
                disabled={loading || !name.trim()}
                aria-label="添加候选人"
              >
                <Plus size={18} />
              </button>
            </form>
            {people.map((a) => (
              <button
                className="who"
                key={a.id}
                data-on={a.id === uid}
                disabled={loading}
                onClick={() => pick(a)}
              >
                {a.name}
                <small>
                  {a.versions.length ? "V" + a.versions[0].version : "缺少简历"}
                </small>
              </button>
            ))}
          </section>
          <fieldset disabled={loading} className="panel resume">
            <div className="sectiontitle">
              <h2>{selected?.name} · 简历档案</h2>
              {rid && (
                <button className="ghost" onClick={create}>
                  创建面试
                  <ArrowRight size={16} />
                </button>
              )}
            </div>
            {rid && (
              <div className="version">
                {versions}
                <button
                  className="ghost"
                  onClick={() =>
                    action(async () => {
                      const v = await api(
                        "hr/candidates/" + uid + "/resumes/" + rid,
                      );
                      edit(v.content);
                      file(v.filename);
                      tell(
                        "正在查看 V" + v.version + "，修改后会另存为新版本。",
                      );
                    })
                  }
                >
                  查看内容
                </button>
              </div>
            )}
            <label className="upload">
              <FileUp size={23} />
              <strong>上传简历</strong>
              <small>PDF（有文字层，最多 20 页）、DOCX、TXT · 5 MB 以内</small>
              <input
                aria-label="上传简历"
                type="file"
                accept=".txt,.pdf,.docx"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  e.target.value = "";
                  if (f) void upload(f);
                }}
              />
            </label>
            <label>
              {filename || "简历正文"}
              <textarea
                placeholder="在这里核对提取的内容，或直接粘贴简历文本。"
                maxLength={20000}
                value={text}
                onChange={(e) => edit(e.target.value)}
              />
            </label>
            <div className="actions">
              <small>仅保存核对后的文本 · {text.length} / 20000</small>
              <button
                className="primary"
                disabled={!text.trim() || !uid}
                onClick={save}
              >
                <Check size={17} />
                保存新版本
              </button>
            </div>
          </fieldset>
        </div>
      )}
      {hr && page === "new" && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void publish();
          }}
        >
          <fieldset className="panel create" disabled={loading}>
            <h2>新建面试</h2>
            <div className="fields">
              {choose}
              {versions}
            </div>
            <label>
              <input
                type="checkbox"
                checked={cfg.use_resume}
                onChange={(e) => patch({ use_resume: e.target.checked })}
              />{" "}
              允许后端提取简历技能供规划使用
            </label>
            <small>
              模型只接收匹配的技能标签。取消后仍保留 HR 选定的简历版本。
            </small>
            {!rid && (
              <button
                type="button"
                className="ghost"
                onClick={() => move("people")}
              >
                <Files size={16} />
                先上传简历
              </button>
            )}
            <div className="fields">
              <label>
                应聘岗位
                <input
                  required
                  maxLength={60}
                  value={cfg.position}
                  onChange={(e) => patch({ position: e.target.value })}
                />
              </label>
              <label>
                经验要求
                <input
                  required
                  maxLength={30}
                  value={cfg.experience}
                  onChange={(e) => patch({ experience: e.target.value })}
                />
              </label>
            </div>
            <label>
              岗位描述（JD）
              <textarea
                maxLength={3000}
                placeholder="岗位职责、技术要求和业务背景"
                value={cfg.jd}
                onChange={(e) => patch({ jd: e.target.value })}
              />
            </label>
            <h3>
              <CalendarClock size={18} />
              面试安排
            </h3>
            <div className="fields four">
              <label>
                面试风格
                <select
                  value={cfg.style}
                  onChange={(e) => patch({ style: e.target.value })}
                >
                  {["亲和", "专业", "严格"].map((x) => (
                    <option key={x}>{x}</option>
                  ))}
                </select>
              </label>
              <label>
                难度
                <select
                  value={cfg.difficulty}
                  onChange={(e) => patch({ difficulty: e.target.value })}
                >
                  {["基础", "进阶", "挑战"].map((x) => (
                    <option key={x}>{x}</option>
                  ))}
                </select>
              </label>
              <label>
                主问题数量
                <select
                  value={cfg.count}
                  onChange={(e) => patch({ count: +e.target.value })}
                >
                  {[1, 2, 3, 4, 5, 6, 7, 8].map((x) => (
                    <option value={x} key={x}>
                      {x} 题 · {x < 3 ? "快速演练" : "六阶段面试"}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                时长（分钟）
                <input
                  type="number"
                  required
                  min={5}
                  max={60}
                  value={cfg.duration || ""}
                  onChange={(e) => patch({ duration: +e.target.value })}
                />
              </label>
            </div>
            <div className="fields">
              <label>
                最早开始时间（不填则立即开放）
                <input
                  type="datetime-local"
                  value={cfg.scheduled_at}
                  onChange={(e) => patch({ scheduled_at: e.target.value })}
                />
              </label>
              <label>
                面试引擎
                <select
                  value={cfg.mode}
                  onChange={(e) => patch({ mode: e.target.value })}
                >
                  <option value="local">本地演练 · 示例评分</option>
                  <option disabled={!info.configured} value="live">
                    {info.model}
                    {!info.configured && " · 未配置密钥"}
                  </option>
                </select>
              </label>
            </div>
            <h3>
              <ShieldCheck size={18} />
              考察与评分
            </h3>
            <div className="fields">
              <label>
                考察重点
                <textarea
                  required
                  maxLength={500}
                  value={cfg.focus}
                  onChange={(e) => patch({ focus: e.target.value })}
                />
              </label>
              <label>
                评分标准
                <textarea
                  required
                  maxLength={1000}
                  value={cfg.rubric}
                  onChange={(e) => patch({ rubric: e.target.value })}
                />
              </label>
            </div>
            <div className="fields four">
              {["准确性", "清晰度", "深度"].map((label, i) => (
                <label key={label}>
                  {label}（%）
                  <input
                    type="number"
                    required
                    min={0}
                    max={100}
                    value={cfg.weights[i]}
                    onChange={(e) =>
                      patch({
                        weights: cfg.weights.map((x, j) =>
                          i === j ? +e.target.value : x,
                        ),
                      })
                    }
                  />
                </label>
              ))}
              <strong>
                合计 {sum}%{sum !== 100 && "，须为 100%"}
              </strong>
            </div>
            <small>
              {cfg.count < 3
                ? "快速演练只进行主问题和追问。"
                : "六阶段面试另含开场和候选人提问，这两轮不计分。"}
              {cfg.mode === "live"
                ? "在线模式可能向配置的模型服务发送技能标签、岗位和问答内容，请使用已获授权的数据。"
                : "本地演练使用示例问题和固定评分逻辑，适合验证流程与权限。"}{" "}
            </small>
            <div className="actions">
              <small>
                <LockKeyhole size={14} /> 发布后锁定候选人、简历版本与面试设置
              </small>
              <button
                className="primary"
                disabled={!rid || sum !== 100 || !cfg.position.trim()}
              >
                发布面试
                <ArrowRight size={17} />
              </button>
            </div>
          </fieldset>
        </form>
      )}
      {hr && page === "permissions" && (
        <section className="panel permissions">
          <div className="sectiontitle">
            <h2>工具注册表</h2>
            <small>
              {!info
                ? "正在连接策略服务…"
                : info.pdp
                  ? "OPA · " + info.pdp
                  : "授权服务不可用"}
            </small>
          </div>
          <p>
            在线面试中，模型按角色申请工具。笔记可跳过，推进和结束在模型未申请时由后端发起。所有调用都要通过授权，HR 只能调整只读权限。
          </p>
          <div data-access="tools">{renderAccess("tools")}</div>
          <details data-access="operations">
            <summary>后端数据读取权限</summary>
            <p>这些数据由后端函数读取。关闭必需的读取权限会阻止对应流程。</p>
            {renderAccess("operations")}
          </details>
        </section>
      )}
    </div>
  );
}
