import React, { useState, useEffect, useRef } from "react";
import { TestMic, InputPanel } from "./Microphone";
import { createRoot } from "react-dom/client";
import {
  AudioLines,
  ArrowLeft,
  Clock3,
  Mic,
  MicOff,
  Volume2,
  Square,
  Pause,
  Play,
  Download,
  Send,
  SkipForward,
  Check,
  X,
  RotateCcw,
} from "lucide-react";
import type { Voice } from "./voice";
import { Wave } from "./Wave";
import "./style.css";
import { api } from "./api";
import { Workspace, TaskDetails } from "./Workspace";

type Config = {
  position: string;
  difficulty: string;
  count: number;
  experience: string;
  style: string;
  duration?: number;
  jd: string;
  mode: string;
};
const phaseLabels = {
  opening: "破冰开场",
  experience: "经历深挖",
  skills: "岗位能力",
  behavioral: "行为面试",
  qa: "候选人提问",
  closing: "结束致谢",
} as const;
type PhaseName = keyof typeof phaseLabels;
type PhaseProgress = {
  name: PhaseName;
  label: string;
  step: number;
  started_at: number;
  limit_ms: number;
  covered: number;
  total: number;
  coverage: number | null;
};
const closingTimeoutMs = 30_000;
const audioDrainMs = 400;
const phaseReasons: Record<string, string> = {
  covered: "完成",
  completed: "完成",
  exhausted: "有跳过",
  timeout: "阶段到时",
  manual_end: "主动结束",
  deadline: "面试到时",
};
type Turn = {
  phase?: PhaseName;
  index: number;
  question: string;
  answer: string;
  followup: boolean;
  evaluation: any;
};
type Interview = {
  phase?: PhaseProgress;
  phase_history?: (PhaseProgress & { reason: string; elapsed_ms: number })[];
  closing_message?: string;
  id: string;
  deadline?: number;
  candidate_name?: string;
  task_id?: string;
  user_id?: string;
  created: number;
  setup: Config;
  status: string;
  index: number;
  question: string;
  answers: Turn[];
  followup: boolean;
  report: any;
};
const ic = { size: 17, strokeWidth: 1.9 };
const labels: Record<string, string> = {
  planner: "面试规划",
  interviewer: "面试官",
  evaluator: "回答评估",
  supervisor: "流程调度",
  reporter: "报告生成",
  session_service: "会话服务",
};
function Timer({ start, end }: { start: number; end?: number }) {
  const [now, tick] = useState(Date.now());
  useEffect(() => {
    const t = setInterval(() => tick(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  const n = Math.max(0, Math.ceil((end ? end - now : now - start) / 1000));
  return (
    <span className="timer">
      <Clock3 {...ic} />
      {end && "剩余 "}
      {String(Math.floor(n / 60)).padStart(2, "0")}:
      {String(n % 60).padStart(2, "0")}
    </span>
  );
}
function PhaseTrack({ phase }: { phase: PhaseProgress }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const interval = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(interval);
  }, []);
  const remaining = Math.ceil((phase.started_at + phase.limit_ms - now) / 1000);
  return (
    <div className="phase-track">
      <ol aria-label="面试阶段">
        {Object.entries(phaseLabels).map(([name, label], index) => (
          <li
            key={name}
            data-past={index + 1 < phase.step}
            aria-current={phase.name === name ? "step" : undefined}
          >
            {label}
          </li>
        ))}
      </ol>
      <div className="phase-details">
        <span>
          {phase.total
            ? `本阶段已覆盖 ${phase.covered} / ${phase.total} 个考点`
            : "本轮不计分"}
        </span>
        <span>
          {remaining > 0
            ? `本阶段剩余 ${Math.floor(remaining / 60)}:${String(remaining % 60).padStart(2, "0")}`
            : "提交后进入下一阶段"}
        </span>
      </div>
    </div>
  );
}

function App() {
  const [view, change] = useState("home"),
    [session, setSession] = useState<Interview | null>(null);
  const [busy, setBusy] = useState(""),
    [error, setError] = useState("");
  const [audit, setAudit] = useState<any>(null),
    [calls, setCalls] = useState<any[]>([]);
  const [draft, setDraft] = useState(""),
    [auto, setAuto] = useState(false),
    [sound, setSound] = useState("offline"),
    [paused, pause] = useState(false);
  const [confirmEnd, confirm] = useState(false),
    [testOpen, setTestOpen] = useState(false);
  const [track, setTrack] = useState<MediaStreamTrack>();
  const [remote, setRemote] = useState<{ at: number; level: number }>();
  const lastDraft = useRef("");
  const micBusy = useRef(false);
  const [allowBarge, setBarge] = useState(false);
  const bargeEnabled = useRef(false);
  bargeEnabled.current = allowBarge;
  const ref = useRef<Voice | null>(null),
    current = useRef<Interview | null>(null),
    talk = useRef(false),
    timer = useRef(0),
    last = useRef<HTMLDivElement>(null);
  const running = useRef(false);
  const [profile, setProfile] = useState<{
    user_id: string;
    role: string;
    accounts: { id: string; name: string; role: string }[];
  }>();
  const autoWorking = useRef(false);
  async function login(id?: string) {
    try {
      const user = await api("session", id ? { user_id: id } : undefined);
      setProfile(user);
      navigate("home");
    } catch (e: any) {
      setError(e.message);
    }
  }
  current.current = session;
  talk.current = auto;
  useEffect(() => {
    void login();
    return () => ref.current?.close();
  }, []);
  useEffect(() => {
    last.current?.scrollIntoView({ block: "nearest" });
  }, [session, busy]);
  useEffect(() => {
    if (!audit) return;
    const refresh = () =>
      api("interviews/" + audit.id + "/traces")
        .then(setCalls)
        .catch(() => {});
    refresh();
    const id = setInterval(refresh, 1600);
    return () => clearInterval(id);
  }, [audit]);
  const disconnect = () => {
    clearTimeout(timer.current);
    ref.current?.close();
    ref.current = null;
    setSound("offline");
  };
  function complete(next: Interview) {
    current.current = next;
    setSession(next);
    setAuto(false);
    talk.current = false;
    change("completed");
    clearTimeout(timer.current);
    const voice = ref.current;
    if (!next.closing_message || !voice?.ready) {
      disconnect();
      return;
    }
    // 收到结束语播放完成事件后再断开，失败或断网也不会阻塞完成页。
    timer.current = window.setTimeout(disconnect, closingTimeoutMs);
    void voice.speak().catch(() => {
      if (ref.current === voice) disconnect();
    });
  }
  function navigate(where: string) {
    setAuto(false);
    setBarge(false);
    disconnect();
    setTestOpen(false);
    setAudit(null);
    setError("");
    setDraft("");
    pause(false);
    confirm(false);
    current.current = null;
    setSession(null);
    change(where);
  }
  async function changeDevice(id: string) {
    setError("");
    const v = ref.current;
    if (v && sound === "listening") {
      await v.changeDevice(id);
      setTrack(v.microphone);
      setRemote(undefined);
    }
  }
  async function connect(s: Interview) {
    disconnect();
    setSound("joining");
    const voiceModule = await import("./voice").catch(() => null);
    if (!voiceModule) {
      setSound("offline");
      setError("语音组件加载失败，请刷新后从我的面试重新进入。");
      return;
    }
    const { Voice } = voiceModule;
    if (current.current?.id !== s.id || current.current?.status !== "active")
      return;
    const v = new Voice((event, text) => {
      if (ref.current !== v) return;
      if (current.current?.status === "done") {
        if (event === "spoken") {
          clearTimeout(timer.current);
          timer.current = window.setTimeout(disconnect, audioDrainMs);
        } else if (["offline", "blocked", "tts_error"].includes(event)) {
          disconnect();
        }
        return;
      }
      if (event === "ready") {
        setSound("speaking");
        void v.speak();
      }
      if (event === "speaking" || event === "listening") {
        clearTimeout(timer.current);
        setSound(event);
      }
      if (
        event === "speaking" &&
        talk.current &&
        bargeEnabled.current &&
        !running.current
      )
        void listen(true);
      if (event === "spoken") {
        if (!talk.current || running.current) setSound("idle");
        else if (bargeEnabled.current && v.microphone?.enabled)
          setSound("listening");
        else {
          // Leave room for the final WebRTC playback buffer before opening input.
          clearTimeout(timer.current);
          timer.current = window.setTimeout(() => {
            if (ref.current !== v || running.current) return;
            if (talk.current) void listen();
            else setSound("idle");
          }, 320);
        }
      }
      if (event === "processing") {
        void v.mute();
        setDraft(text);
        autoWorking.current = true;
        running.current = true;
        setSound("idle");
        setBusy("正在分析语音回答…");
      }
      if (event === "updated") {
        if (text === "active") setSound("speaking");
        autoWorking.current = false;
        running.current = false;
        setBusy("");
        setDraft("");
        lastDraft.current = "";
        void api("interviews/" + s.id)
          .then((next) => {
            if (ref.current !== v) return;
            setSession(next);
            current.current = next;
            if (next.status === "done") {
              complete(next);
            }
          })
          .catch(() => setError("未能刷新本轮结果，请进入我的面试查看。"));
      }
      if (
        event === "turn_error" ||
        (event === "offline" && autoWorking.current)
      ) {
        running.current = false;
        autoWorking.current = false;
        setBusy("");
        setAuto(false);
        setSound("idle");
        if (text) setDraft(text);
        setError("自动处理未完成，已保留回答。可校对后重新提交。");
      }
      if (event === "meter") setRemote({ at: Date.now(), level: Number(text) });
      if (event === "partial") setDraft(lastDraft.current + text);
      if (event === "final") {
        void v.mute();
        setSound("idle");
        const full = lastDraft.current + text;
        setDraft(full);
        if (!text) setError("没有识别出文字，请换一支麦克风再试，或输入文字。");
        if (talk.current) setAuto(false);
      }
      if (event === "offline") {
        disconnect();
        setError("语音连接中断，可重连语音或继续文字面试。");
      }
      if (event === "blocked" || event === "tts_error") {
        if (talk.current) {
          setAuto(false);
          void stop();
        }
        setSound("idle");
        setError("播报暂不可用，请点击重播或阅读文字。");
      }
    });
    ref.current = v;
    try {
      await v.connect(s.id);
    } catch {
      if (v === ref.current) {
        disconnect();
        setError("语音连接失败，请使用文字或重新连接。");
      }
    }
  }
  async function listen(barge = false) {
    clearTimeout(timer.current);
    const v = ref.current;
    if (!v?.ready || micBusy.current) return;
    micBusy.current = true;
    setError("");
    setRemote(undefined);
    lastDraft.current =
      document.querySelector<HTMLTextAreaElement>(".dialogue textarea")
        ?.value || "";
    try {
      if (barge) lastDraft.current = "";
      if (lastDraft.current) {
        talk.current = false;
        setAuto(false);
      }
      await v.listen(talk.current, barge);
      if (ref.current !== v) return;
      setTrack(v.microphone);
      if (!barge) setSound("listening");
    } catch (e: any) {
      if (ref.current !== v) return;
      await v.mute().catch(() => {});
      setError(
        e.name === "NotAllowedError"
          ? "请在浏览器中允许麦克风访问，也可以直接输入文字。"
          : "麦克风暂不可用，请切换上方的输入设备后重试。",
      );
      setSound("idle");
    } finally {
      micBusy.current = false;
    }
  }
  async function stop() {
    clearTimeout(timer.current);
    if (ref.current?.ready) {
      await ref.current.send("stop").catch(() => {});
      await ref.current.mute().catch(() => {});
      setSound("idle");
    }
  }
  async function display(s: Interview) {
    setSession(s);
    current.current = s;
    setDraft("");
    pause(false);
    setError("");
    setCalls([]);
    if (s.status === "done") {
      disconnect();
      change("completed");
    } else {
      change("room");
      void connect(s);
    }
  }
  async function start(id: string) {
    if (running.current) return;
    running.current = true;
    setBusy("正在规划面试问题…");
    setError("");
    try {
      await display(await api("interviews/" + id + "/start", {}));
    } catch (e: any) {
      setError(e.message);
    } finally {
      running.current = false;
      setBusy("");
    }
  }
  async function submit(answer: string, end = false) {
    const s = current.current;
    if (!s || running.current || (!end && !answer.trim())) return;
    confirm(false);
    running.current = true;
    setBusy(end ? "正在整理面试报告…" : "正在分析回答…");
    setError("");
    try {
      await stop();
      const next = await api(
        "interviews/" + s.id + (end ? "/end" : "/answer"),
        end ? {} : { answer, turn: s.answers.length },
      );
      setSession(next);
      current.current = next;
      setDraft("");
      if (next.status === "done") {
        complete(next);
      } else if (ref.current?.ready) {
        setSound("speaking");
        void ref.current.speak();
      }
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy("");
      running.current = false;
    }
  }
  const timeoutSent = useRef("");
  useEffect(() => {
    if (
      view !== "room" ||
      !session?.deadline ||
      busy ||
      timeoutSent.current === session.id
    )
      return;
    const id = setTimeout(
      () => {
        if (!running.current && current.current?.id === session.id) {
          timeoutSent.current = session.id;
          void submit("", true);
        }
      },
      Math.max(0, session.deadline - Date.now()),
    );
    return () => clearTimeout(id);
  }, [session, view, busy]);
  const status: Record<string, string> = {
    joining: "正在连接语音",
    idle: "等待回答",
    listening: "正在倾听",
    speaking: "正在提问",
    offline: "文字模式",
  };
  const s = session;
  return (
    <>
      <header>
        <div className="bar">
          <button
            className="brand"
            disabled={!!busy}
            onClick={() => navigate("home")}
          >
            <span>
              <AudioLines size={25} />
            </span>
            回声面试
          </button>
          <div className="account">
            <i />
            <span>模拟身份</span>
            <select
              value={profile?.user_id || "alice"}
              aria-label="模拟身份"
              disabled={!!busy || view === "room"}
              onChange={(e) => void login(e.target.value)}
            >
              {profile?.accounts.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name} ·{" "}
                  {a.role === "candidate" ? "候选人" : a.role.toUpperCase()}
                </option>
              ))}
            </select>
          </div>
        </div>
      </header>
      <main>
        {error && (
          <div className="alert">
            {error}
            <button onClick={() => setError("")}>
              <X size={17} />
            </button>
          </div>
        )}

        {view === "home" && profile && (
          <Workspace
            key={profile.user_id}
            role={profile.role}
            name={
              profile.accounts.find((a) => a.id === profile.user_id)?.name || ""
            }
            busy={busy}
            onAccounts={async () => setProfile(await api("session"))}
            onStart={start}
            onTest={() => setTestOpen(true)}
            onAudit={(task) => {
              setCalls([]);
              setAudit(task);
            }}
            onReport={(data) => {
              setSession(data);
              change("report");
            }}
          />
        )}
        {testOpen && <TestMic close={() => setTestOpen(false)} />}
        {view === "completed" && (
          <section className="panel finish">
            <Check size={36} />
            <h2>面试已完成</h2>
            {s?.phase && <strong className="closing-label">{s.phase.label}</strong>}
            <p>{s?.closing_message || "感谢参与，回答已提交给招聘团队。"}</p>
            <button className="primary" onClick={() => navigate("home")}>
              返回我的面试
            </button>
          </section>
        )}
        {s && (view === "room" || view === "report") && (
          <>
            <div className="toprow">
              <button disabled={!!busy} onClick={() => navigate("home")}>
                <ArrowLeft {...ic} />
                返回面试列表
              </button>
              {view === "room" && s.deadline && (
                <span>离开或暂停不会停止计时</span>
              )}
            </div>
            {view === "room" && (
              <section className="room">
                <div className="poster live">
                  <div className="sectiontitle">
                    <div className="eyebrow">
                      <i /> AI 面试官
                    </div>
                    <Timer start={s.created} end={s.deadline} />
                  </div>
                  <Wave
                    active={
                      !paused && (sound === "speaking" || sound === "listening")
                    }
                  />
                  <p>{paused ? "已暂停" : busy || status[sound]}</p>
                  <h3>{s.setup.position}</h3>
                  <div className="controls">
                    <button
                      disabled={!!busy || paused || !ref.current?.ready}
                      onClick={() => {
                        void stop().then(() => ref.current?.speak());
                      }}
                    >
                      <Volume2 {...ic} />
                      重播
                    </button>
                    <button
                      disabled={!!busy}
                      onClick={() => {
                        void stop();
                        pause(!paused);
                      }}
                    >
                      {paused ? (
                        <>
                          <Play {...ic} />
                          继续
                        </>
                      ) : (
                        <>
                          <Pause {...ic} />
                          暂停
                        </>
                      )}
                    </button>
                    <button
                      disabled={!!busy}
                      onClick={() => {
                        void stop();
                        setAuto(false);
                        confirm(true);
                      }}
                    >
                      <Square size={13} />
                      结束
                    </button>
                  </div>
                </div>
                <div className="panel dialogue">
                  <div className="sectiontitle">
                    <strong>
                      {s.phase && `阶段 ${s.phase.step} / 6 · ${s.phase.label}`}
                      {(!s.phase || s.phase.total > 0) &&
                        `${s.phase ? " · " : ""}第 ${s.index + 1} / ${s.setup.count} 题`}
                      {s.followup ? " · 追问" : ""}
                    </strong>
                    <button
                      disabled={!!busy || paused}
                      onClick={() => void submit("（跳过）")}
                    >
                      {s.phase?.name === "qa" ? "没有问题" : "跳过本题"}
                      <SkipForward size={14} />
                    </button>
                  </div>
                  {s.phase ? (
                    <PhaseTrack phase={s.phase} />
                  ) : (
                    <div className="progress">
                      <div style={{ width: ((s.index + 1) / s.setup.count) * 100 + "%" }} />
                    </div>
                  )}
                  <div className="messages">
                    {s.answers.map((a, i) => (
                      <React.Fragment key={i}>
                        <div className="q">{a.question}</div>
                        <div className="a">{a.answer}</div>
                      </React.Fragment>
                    ))}
                    <div className="q" ref={last}>
                      <b>面试官</b>
                      {s.question}
                    </div>
                  </div>
                  <InputPanel
                    track={sound === "listening" ? track : undefined}
                    remote={remote}
                    change={changeDevice}
                    text={!!draft}
                  />
                  <textarea
                    disabled={!!busy || paused || sound === "listening"}
                    maxLength={5000}
                    placeholder={
                      sound === "listening"
                        ? "正在听你说话…"
                        : s.phase?.name === "qa"
                          ? "请说出或输入一个问题，也可以选择「没有问题」"
                          : "用语音作答，或在这里输入回答…"
                    }
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                  />
                  <div className="actions">
                    <button
                      className="ghost"
                      disabled={!!busy || paused || sound === "joining"}
                      onClick={() =>
                        sound === "offline"
                          ? void connect(s)
                          : sound === "listening"
                            ? void ref.current?.send("finish")
                            : void listen()
                      }
                    >
                      {sound === "listening" ? (
                        <>
                          <MicOff {...ic} />
                          回答完毕
                        </>
                      ) : sound === "offline" ? (
                        <>
                          <RotateCcw {...ic} />
                          重连语音
                        </>
                      ) : (
                        <>
                          <Mic {...ic} />
                          语音回答
                        </>
                      )}
                    </button>
                    <button
                      className="primary"
                      disabled={
                        !!busy ||
                        !draft.trim() ||
                        paused ||
                        sound === "listening"
                      }
                      onClick={() => void submit(draft)}
                    >
                      {s.phase?.name === "qa" ? "提交问题" : "提交回答"}
                      <Send size={15} />
                    </button>
                  </div>
                  <label className="auto">
                    <input
                      type="checkbox"
                      checked={auto}
                      disabled={
                        !!busy ||
                        (!auto && (sound === "listening" || !!draft.trim()))
                      }
                      onChange={(e) => {
                        const enabled = e.target.checked;
                        setAuto(enabled);
                        talk.current = enabled;
                        if (enabled && !paused && ref.current?.ready) {
                          if (sound === "idle") void listen();
                          else if (sound === "speaking" && allowBarge)
                            void listen(true);
                        }
                        if (!enabled && sound === "listening") void stop();
                        if (!enabled && sound === "speaking" && allowBarge)
                          void ref.current?.mute();
                      }}
                    />
                    自动接话与提交
                    <span>
                      {auto
                        ? allowBarge
                          ? "可语音打断 · 停顿约 1.5 秒提交"
                          : "播完后开麦 · 停顿约 1.5 秒提交"
                        : "语音结束后可校对文字"}
                    </span>
                  </label>
                  {auto && (
                    <label className="auto">
                      <input
                        type="checkbox"
                        checked={allowBarge}
                        disabled={
                          !!busy || (sound === "speaking" && allowBarge)
                        }
                        onChange={(e) => {
                          setBarge(e.target.checked);
                          if (
                            e.target.checked &&
                            sound === "speaking" &&
                            !paused
                          )
                            void listen(true);
                        }}
                      />
                      允许语音打断<span>建议戴耳机时开启</span>
                    </label>
                  )}
                </div>
              </section>
            )}
            {view === "report" && profile?.role === "hr" && (
              <ReportPage s={s} restart={() => navigate("home")} />
            )}
            {confirmEnd && (
              <div className="overlay">
                <div className="modal">
                  <h3>结束本次面试？</h3>
                  <p>结束后无法继续作答，HR 将收到面试报告。</p>
                  <div className="actions">
                    <button onClick={() => confirm(false)}>继续面试</button>
                    <button
                      className="primary"
                      onClick={() => void submit("", true)}
                    >
                      确认结束
                    </button>
                  </div>
                </div>
              </div>
            )}
          </>
        )}
        {audit && profile?.role === "hr" && (
          <div className="overlay" onClick={() => setAudit(null)}>
            <aside onClick={(e) => e.stopPropagation()}>
              <div className="sectiontitle">
                <h3>调用记录</h3>
                <button onClick={() => setAudit(null)}>
                  <X />
                </button>
              </div>
              <p>本场面试 · 最近的调用在上方</p>
              <details className="context-info">
                <summary>身份与调用上下文</summary>
                <div>用户　{audit.user_id}</div>
                <div>
                  会话　<code>{audit.id}</code>
                </div>
                <div>
                  任务　<code>{calls[0]?.task_id || "暂无"}</code>
                </div>
                <div>
                  Trace　<code>{calls[0]?.trace_id || "暂无"}</code>
                </div>
              </details>
              {calls.map((c) => (
                <div className="trace" key={c.id}>
                  <span className={c.kind}>
                    {c.kind === "agent"
                      ? "Agent"
                      : c.kind === "approval"
                        ? "历史审批"
                        : c.kind === "operation"
                          ? "业务"
                          : "工具"}
                  </span>
                  <div>
                    <strong>
                      {c.kind === "agent" ? labels[c.actor] : c.operation}
                    </strong>
                    {c.decision && (
                      <small>
                        {c.decision} · {c.reason} · {c.policy_version}
                      </small>
                    )}
                    {Array.isArray(c.allowed_fields) && (
                      <small>
                        {c.operation === "get_interview_history"
                          ? "问答字段权限"
                          : "评价字段权限"} · {c.allowed_fields.join("、") || "无"}
                      </small>
                    )}
                    {c.parent && (
                      <small>
                        {c.original_user} / {c.parent} → {c.actor} · 版本{" "}
                        {c.resource_version?.slice(0, 10)}
                      </small>
                    )}
                    {c.scope && (
                      <small>
                        {c.scope} ·{" "}
                        {c.source === "model"
                          ? "模型选用"
                          : c.operation === "export_report"
                            ? "HR 导出"
                            : "流程调用"}
                      </small>
                    )}
                    {c.trace_id && (
                      <small title={c.trace_id}>
                        Trace {c.trace_id.slice(0, 10)} · {c.user_id}
                      </small>
                    )}
                    <small>
                      {labels[c.actor] || c.actor} ·{" "}
                      {new Date(c.at).toLocaleTimeString()} · {c.elapsed} ms
                    </small>
                  </div>
                  <b>
                    {c.decision === "approval_required"
                      ? "曾需审批"
                      : c.decision === "deny"
                        ? "拒绝"
                        : c.status === "ok"
                          ? "成功"
                          : "失败"}
                  </b>
                </div>
              ))}
            </aside>
          </div>
        )}
      </main>
    </>
  );
}
function ReportPage({ s, restart }: { s: Interview; restart: () => void }) {
  const r = s.report;
  const [waiting, setWaiting] = useState(false);
  const [error, setError] = useState("");
  const action = async () => {
    setWaiting(true);
    setError("");
    const base = "interviews/" + s.id;
    try {
      const reply = await fetch("/api/" + base + "/export", { method: "POST" });
      if (!reply.ok) {
        const body = await reply.json().catch(() => null);
        throw new Error(body?.detail || "报告下载失败，请稍后重试。");
      }
      const href = URL.createObjectURL(await reply.blob());
      const a = document.createElement("a");
      a.href = href;
      a.download = "interview.json";
      a.click();
      setTimeout(() => URL.revokeObjectURL(href), 5000);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setWaiting(false);
    }
  };
  return (
    <section className="panel report">
      <div className="sectiontitle">
        <h2>{s.candidate_name || "候选人"} · 面试报告</h2>
        <button className="ghost" disabled={waiting} onClick={action}>
          <Download {...ic} />
          {waiting ? "下载中…" : "下载报告"}
        </button>
      </div>
      {error && <p className="alert">{error}</p>}
      <div className="summary">
        <div className="score">
          {r.score ?? "—"}
          <small>{r.score == null ? "暂无评分" : "综合得分"}</small>
        </div>
        <div>
          <h3>{s.setup.position}</h3>
          <p>{r.summary}</p>
        </div>
      </div>
      <div className="dims">
        {Object.entries({
          accuracy: "准确性",
          clarity: "清晰度",
          depth: "回答深度",
        }).map(([k, v]) => (
          <div key={k}>
            {v} <b>{r.dimensions[k] ?? "—"}</b>
            <div className="progress">
              <div style={{ width: (r.dimensions[k] || 0) + "%" }} />
            </div>
          </div>
        ))}
      </div>
      {[
        ["表现亮点", r.strengths],
        ["练习建议", r.improvements],
      ].map(
        ([t, l]) =>
          l.length > 0 && (
            <div key={t}>
              <h3>{t}</h3>
              {l.map((x: string, i: number) => (
                <p key={i}>
                  {i + 1}. {x}
                </p>
              ))}
            </div>
          ),
      )}
      <TaskDetails task={s} />
      {s.phase_history && (
        <>
          <h3>阶段回顾</h3>
          {s.phase_history.map((stage) => (
            <div key={stage.name} className="phase-review">
              <strong>{stage.label}</strong>
              <span>{stage.total ? `覆盖 ${stage.covered} / ${stage.total} 个考点` : "不计分"}</span>
              <span>{Math.round(stage.elapsed_ms / 1000)} 秒</span>
              <span>{phaseReasons[stage.reason]}</span>
            </div>
          ))}
        </>
      )}
      <h3>逐题回顾</h3>
      {s.answers.map((a, i) => (
        <details key={i}>
          <summary>
            {a.phase && phaseLabels[a.phase]}
            {a.evaluation && ` 第 ${a.index + 1} 题`}{a.followup ? " · 追问" : ""}　{a.question}
          </summary>
          <p>{a.phase === "qa" ? "候选人提问" : "候选人回答"}　{a.answer}</p>
          {a.evaluation ? (
            <>
              <p>
                准确性 {a.evaluation.accuracy}　清晰度 {a.evaluation.clarity}　深度{" "}
                {a.evaluation.depth}
              </p>
              <p>评分依据　{a.evaluation.evidence}</p>
              <p>改进方向　{a.evaluation.suggestion}</p>
            </>
          ) : (
            <p>本轮不计分</p>
          )}
        </details>
      ))}
      <button className="primary restart" onClick={restart}>
        <RotateCcw {...ic} />
        返回面试列表
      </button>
    </section>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
