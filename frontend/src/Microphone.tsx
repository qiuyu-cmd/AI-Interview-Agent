import { useState, useEffect } from "react";
import { Mic, ChevronDown } from "lucide-react";

export function sourceId() {
  return localStorage.getItem("interview_mic") || "default";
}
export function captureOptions(id: string) {
  return {
    ...(id === "default" ? {} : { deviceId: { exact: id } }),
    echoCancellation: true,
    autoGainControl: true,
    noiseSuppression: false,
    channelCount: 1,
  };
}
type Props = {
  track?: MediaStreamTrack;
  remote?: { at: number; level: number };
  change: (id: string) => Promise<void>;
  testing?: boolean;
  text?: boolean;
};
export function InputPanel({ track, remote, change, testing, text }: Props) {
  const [devices, setDevices] = useState<MediaDeviceInfo[]>([]);
  const [device, select] = useState(sourceId);
  const [level, setLevel] = useState(0);
  const [warning, warn] = useState("");
  const [problem, error] = useState("");
  const [switching, setSwitching] = useState(false);
  useEffect(() => {
    const media = navigator.mediaDevices;
    if (!media) return;
    async function refresh() {
      try {
        const inputs = (await media.enumerateDevices()).filter(
          (d) => d.kind === "audioinput" && d.deviceId,
        );
        setDevices(inputs);
        if (inputs.length && !inputs.some((i) => i.deviceId === sourceId())) {
          localStorage.removeItem("interview_mic");
          select("default");
        }
      } catch {}
    }
    void refresh();
    media.addEventListener("devicechange", refresh);
    return () => media.removeEventListener("devicechange", refresh);
  }, [track]);
  useEffect(() => {
    warn("");
    setLevel(0);
    if (!track) return;
    const ctx = new AudioContext();
    void ctx.resume().catch(() => {});
    const node = ctx.createMediaStreamSource(new MediaStream([track]));
    const meter = ctx.createAnalyser();
    meter.fftSize = 2048;
    node.connect(meter);
    const samples = new Float32Array(meter.fftSize);
    let last = Date.now();
    const handle = window.setInterval(() => {
      meter.getFloatTimeDomainData(samples);
      let energy = 0;
      for (const v of samples) energy += v * v;
      const rms = Math.sqrt(energy / samples.length);
      const pct = Math.max(
        0,
        Math.min(100, (20 * Math.log10(rms + 1e-7) + 70) * 1.67),
      );
      setLevel(Math.round(pct));
      if (rms > 0.0015) last = Date.now();
      warn(
        track.readyState === "ended" || track.muted
          ? "麦克风已断开或被系统静音，请切换设备。"
          : Date.now() - last > 3500
            ? "输入音量很低，请检查静音或切换上方麦克风。"
            : "",
      );
    }, 100);
    return () => {
      clearInterval(handle);
      node.disconnect();
      void ctx.close();
    };
  }, [track]);
  async function pick(id: string) {
    setSwitching(true);
    error("");
    try {
      await change(id);
      localStorage.setItem("interview_mic", id);
      select(id);
    } catch {
      error("未能启用这支麦克风，请换一个输入设备。");
    } finally {
      setSwitching(false);
    }
  }
  const backend = remote && Date.now() - remote.at < 2200 ? remote.level : -1;
  const [started, setStarted] = useState(0);
  useEffect(() => {
    setStarted(Date.now());
  }, [track]);
  const [clock, tick] = useState(Date.now());
  useEffect(() => {
    if (track) {
      const t = setInterval(() => tick(Date.now()), 500);
      return () => clearInterval(t);
    }
  }, [track]);
  const delay = clock - started;
  let note = "";
  if (track && delay > 4200 && !testing && !text) {
    if (backend < 0)
      note = "语音后端未收到音频，请退出本场后从面试记录重新进入。";
    else if (!warning)
      note = "已收到音频，请用普通话说一个完整句子，再点「回答完毕」。";
  }
  return (
    <div className="mic-panel">
      <div className="mic-picker">
        <Mic size={15} />
        <select
          aria-label="输入麦克风"
          value={device}
          disabled={switching}
          onChange={(e) => void pick(e.target.value)}
        >
          <option value="default">
            {devices.find((d) => d.deviceId === "default")?.label ||
              "系统默认麦克风"}
          </option>
          {devices
            .filter((d) => d.deviceId !== "default")
            .map((d, i) => (
              <option value={d.deviceId} key={d.deviceId}>
                {d.label || "麦克风 " + (i + 1)}
              </option>
            ))}
        </select>
        <ChevronDown size={15} />
      </div>
      {track && (
        <div className="mic-levels">
          <span>麦克风</span>
          <meter aria-label="麦克风音量" min={0} max={100} value={level} />
          {!testing && (
            <>
              <span>后端</span>
              {backend < 0 ? (
                <span>等待音频</span>
              ) : (
                <meter
                  aria-label="后端音量"
                  min={0}
                  max={100}
                  value={backend}
                />
              )}
            </>
          )}
        </div>
      )}
      {(problem || warning || note) && (
        <div className="mic-notice" role="status">
          {problem || warning || note}
        </div>
      )}
    </div>
  );
}
export function TestMic({ close }: { close: () => void }) {
  const [track, setTrack] = useState<MediaStreamTrack>();
  const [problem, setProblem] = useState("");
  const [device, setDevice] = useState(sourceId);
  useEffect(() => {
    let ended = false;
    let stream: MediaStream | undefined;
    setProblem("");
    setTrack(undefined);
    navigator.mediaDevices
      .getUserMedia({ audio: captureOptions(device) })
      .then((s) => {
        if (ended) {
          s.getTracks().forEach((t) => t.stop());
          return;
        }
        stream = s;
        setTrack(s.getAudioTracks()[0]);
      })
      .catch((e) => {
        if (!ended)
          setProblem(
            e.name === "NotAllowedError"
              ? "请允许此网站访问麦克风。"
              : "设备不可用，请换一个输入设备。",
          );
      });
    return () => {
      ended = true;
      stream?.getTracks().forEach((t) => t.stop());
    };
  }, [device]);
  useEffect(() => {
    const t = setTimeout(close, 30000);
    return () => clearTimeout(t);
  }, []);
  return (
    <div className="overlay">
      <div className="modal">
        <h3>测试麦克风</h3>
        <p>
          请说几句话，观察音量条是否跳动。测试只在浏览器内进行，30
          秒后自动关闭。
        </p>
        <InputPanel
          testing
          track={track}
          change={async (id) => setDevice(id)}
        />
        {problem && <p>{problem}</p>}
        <button className="primary" onClick={close}>
          结束测试
        </button>
      </div>
    </div>
  );
}
