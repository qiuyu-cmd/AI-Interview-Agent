import { Room, RoomEvent, Track } from "livekit-client";
import { captureOptions, sourceId } from "./Microphone";

export class Voice {
  room = new Room({ adaptiveStream: true });
  audio?: HTMLMediaElement;
  timer = 0;
  ready = false;
  closed = false;
  constructor(private notify: (event: string, text: string) => void) {}
  async connect(id: string) {
    const r = await fetch("/api/interviews/" + id + "/voice", {
      method: "POST",
    });
    if (!r.ok) throw new Error("语音服务暂不可用");
    const { url, token } = await r.json();
    if (this.closed) return;
    const room = this.room;
    room.on(RoomEvent.TrackSubscribed, (track, _pub, participant) => {
      if (
        track.kind === Track.Kind.Audio &&
        participant.identity === "interviewer"
      ) {
        this.audio = track.attach();
        document.body.appendChild(this.audio);
        this.audio.play().catch(() => this.notify("blocked", ""));
      }
    });
    room.on(RoomEvent.DataReceived, (payload, p, _kind, topic) => {
      if (this.closed || p?.identity !== "interviewer" || topic !== "interview")
        return;
      const { event, text } = JSON.parse(new TextDecoder().decode(payload));
      if (event === "ready") {
        if (this.ready) return;
        this.ready = true;
        clearInterval(this.timer);
      }
      this.notify(event, text);
    });
    room.on(RoomEvent.ParticipantDisconnected, (p) => {
      if (!this.closed && p.identity === "interviewer")
        this.notify("offline", "");
    });
    room.on(RoomEvent.Disconnected, () => {
      if (!this.closed) this.notify("offline", "");
    });
    await room.connect(url, token);
    await room.startAudio().catch(() => {});
    if (this.closed) {
      await room.disconnect();
      return;
    }
    let ticks = 0;
    if (!this.ready)
      this.timer = window.setInterval(() => {
        if (++ticks > 36) {
          clearInterval(this.timer);
          this.notify("offline", "");
          return;
        }
        void this.send("ping").catch(() => {});
      }, 700);
  }
  async send(op: string, params: object = {}) {
    if (this.closed) return;
    await this.room.localParticipant.publishData(
      new TextEncoder().encode(JSON.stringify({ op, ...params })),
      {
        reliable: true,
        topic: "interview",
        destinationIdentities: ["interviewer"],
      },
    );
  }
  get microphone() {
    return this.room.localParticipant.getTrackPublication(
      Track.Source.Microphone,
    )?.audioTrack?.mediaStreamTrack;
  }
  async changeDevice(id: string) {
    const ok = await this.room.switchActiveDevice(
      "audioinput",
      id,
      id !== "default",
    );
    if (!ok) throw new Error("Unavailable");
  }
  async listen(auto: boolean, barge = false) {
    await this.room.startAudio().catch(() => {});
    const id = sourceId();
    if (this.microphone) await this.changeDevice(id);
    await this.room.localParticipant.setMicrophoneEnabled(
      true,
      captureOptions(id),
    );
    if (!this.microphone) throw new Error("No microphone");
    await this.send("listen", { auto, barge });
  }
  mute() {
    return this.room.localParticipant.setMicrophoneEnabled(false);
  }
  async speak() {
    await this.room.startAudio().catch(() => {});
    await this.send("say");
  }
  close() {
    this.closed = true;
    clearInterval(this.timer);
    this.audio?.remove();
    void this.room.disconnect();
  }
}
