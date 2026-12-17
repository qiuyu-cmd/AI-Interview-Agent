"""语音房间 job。浏览器可以控制播放，但不能注入语音或工具调用。

音频链路：候选人麦克风 → STT 识别 → 工作流答题 → TTS 播报。
所有状态变更都经 adapter（即授权 API），worker 本身无写入路径。
"""

import asyncio
import contextlib
import json
import logging
import time

from livekit import rtc
from livekit.agents import Agent, AgentSession
from livekit.agents.voice.room_io import RoomOptions

from database import store

from .adapter import InterviewAdapter
from .stt import Recognizer
from .tts import frames, synthesize

STT_SAMPLE_RATE = 16_000  # 识别器采样率
STT_MIN_BUFFER = 3_200  # 累积到该字节数才喂给识别器
METER_INTERVAL = 0.18  # 音量上报间隔（秒）
FINISH_DELAY = 0.24  # finish 命令后的等待尾巴（秒）
WAIT_PARTICIPANT_TIMEOUT = 40  # 等待候选人入房超时（秒）
MAX_SESSION_SECONDS = 3_600  # 单房间最长存活时间（秒）


class Worker:
    """一个语音房间的完整生命周期管理。"""

    def __init__(self, ctx):
        self.ctx = ctx
        self.room = ctx.room
        self.adapter = InterviewAdapter(ctx.job.room.name)
        self.session = AgentSession()
        self.done = asyncio.Event()
        self.running = set()
        self.reply = None  # 当前播报任务
        self.rec = None  # 当前识别器
        self.ready = self.auto = self.busy = False
        self.commands = asyncio.Lock()  # 串行处理控制命令
        self.rec_lock = asyncio.Lock()  # 保护识别器缓冲区
        self.counter = 0  # 播报版本号，用于打断判定
        self.turn = 0

    def spawn(self, fn):
        """启动后台任务并跟踪，任务结束后自动清理。"""
        task = asyncio.create_task(fn)
        self.running.add(task)
        task.add_done_callback(self.running.discard)
        return task

    async def send(self, event, text=""):
        """向候选人推送一个控制事件。"""
        if self.done.is_set():
            return
        await self.room.local_participant.publish_data(
            json.dumps(dict(event=event, text=text), ensure_ascii=False).encode(),
            reliable=True,
            destination_identities=["candidate"],
            topic="interview",
        )

    async def stop_speech(self):
        """打断当前播报：版本号自增使旧播报的后续步骤全部失效。"""
        self.counter += 1
        if self.reply and not self.reply.done():
            self.reply.cancel()
            with contextlib.suppress(Exception):
                await self.session.interrupt()
        self.reply = None

    async def speak(self, text, number):
        """合成并播报一段文本；播报前校验版本号防止过期播报。"""
        try:
            await self.send("speaking")
            pcm = await synthesize(text)
            if self.counter != number:
                return  # 已被更新的打断取代
            handle = self.session.say(
                text,
                audio=frames(pcm),
                allow_interruptions=True,
                add_to_chat_ctx=False,
            )
            await handle.wait_for_playout()
            if self.counter == number:
                await self.send("spoken")
        except Exception:
            await self.send("tts_error")

    def play(self, state):
        """只播报服务端保存的问题或结束语，客户端不能指定朗读内容。"""
        text = (
            state["question"]
            if state["status"] == "active"
            else state.get("closing_message")
        )
        if text:
            self.reply = self.spawn(self.speak(text, self.counter))

    async def finish(self, rec):
        """收尾一轮识别：取最终文本并经授权 API 提交答案。"""
        if rec is None or self.rec is not rec:
            return
        self.rec = None
        async with self.rec_lock:
            text = (await asyncio.to_thread(rec.finish)).strip()
        if not self.auto or not text:
            await self.send("final", text)
            return
        self.busy = True
        try:
            await self.send("processing", text)
            state = await self.adapter.answer(text, self.turn)
            # 只报告快照状态变化；续跑与报告数据一律走授权 API。
            await self.send("updated", state["status"])
            # 结束语由前端收到完成快照后统一发起，避免自动模式重复播报。
            if state["status"] == "active":
                self.play(state)
        except Exception as exc:
            logging.warning("automatic turn failed %s", type(exc).__name__)
            await self.send("turn_error", text)
        finally:
            self.busy = False

    async def listen(self, track):
        """消费候选人音频轨道：缓冲、识别、上报音量与部分结果。"""
        stream = rtc.AudioStream(track, sample_rate=STT_SAMPLE_RATE, num_channels=1)
        meter = 0
        try:
            async for event in stream:
                rec = self.rec
                if rec is None:
                    continue
                before = rec.partial
                data = bytes(event.frame.data)
                async with self.rec_lock:
                    if rec is not self.rec:
                        continue
                    if len(rec.buf) + len(data) < STT_MIN_BUFFER:
                        rec.buf.extend(data)
                        continue
                    if not await asyncio.to_thread(rec.feed, data):
                        continue
                if rec is not self.rec:
                    continue
                if time.monotonic() - meter > METER_INTERVAL:
                    meter = time.monotonic()
                    self.spawn(self.send("meter", str(rec.level)))
                # 检测到说话起始且正在播报：打断（barge-in）。
                if rec.onset and self.reply and not self.reply.done():
                    await self.stop_speech()
                    await self.send("listening")
                if rec is not self.rec:
                    continue
                if before != rec.partial:
                    await self.send("partial", rec.partial)
                if self.auto and rec.ended():
                    self.spawn(self.finish(rec))
        finally:
            await stream.aclose()

    async def command(self, packet):
        """处理候选人发来的控制命令。只认 candidate 身份与 interview 主题。"""
        if (
            not packet.participant
            or packet.participant.identity != "candidate"
            or packet.topic != "interview"
            or not self.ready
        ):
            return
        try:
            data = json.loads(packet.data)
            if not isinstance(data, dict):
                return
            op = data.get("op")
            async with self.commands:
                if op == "ping":
                    await self.send("ready")
                if self.busy:
                    return
                if op in ("say", "stop"):
                    self.rec = None
                    await self.stop_speech()
                if op == "say":
                    self.play(self.adapter.read())
                if op == "listen":
                    if self.rec:
                        return
                    state = self.adapter.read()
                    if state["status"] != "active":
                        return
                    self.turn = len(state["answers"])
                    self.auto = data.get("auto") is True
                    barge = self.auto and data.get("barge") is True
                    if not barge:
                        await self.stop_speech()
                    self.rec = await asyncio.to_thread(Recognizer)
                    if not barge or not self.reply or self.reply.done():
                        await self.send("listening")
                if op == "finish":
                    rec = self.rec
                    await asyncio.sleep(FINISH_DELAY)
                    self.spawn(self.finish(rec))
        except store.Conflict:
            await self.send("offline")
            self.done.set()
        except (ValueError, TypeError):
            return  # 畸形命令静默丢弃

    async def run(self):
        """房间主循环：挂事件 → 启动会话 → 等候选人 → 收尾清理。"""

        @self.room.on("track_subscribed")
        def subscribed(track, pub, participant):
            if (
                participant.identity == "candidate"
                and track.kind == rtc.TrackKind.KIND_AUDIO
            ):
                self.spawn(self.listen(track))

        @self.room.on("data_received")
        def data(packet):
            self.spawn(self.command(packet))

        @self.room.on("participant_disconnected")
        def left(p):
            if p.identity == "candidate":
                self.done.set()

        @self.room.on("disconnected")
        def disconnected(*args):
            self.done.set()

        try:
            await self.ctx.connect()
            await self.session.start(
                agent=Agent(instructions="只播报已生成的面试问题。"),
                room=self.room,
                room_options=RoomOptions(
                    audio_input=False,
                    video_input=False,
                    text_input=False,
                    text_output=False,
                    participant_identity="candidate",
                    close_on_disconnect=False,
                ),
                record=False,
            )
            self.ready = True
            async with asyncio.timeout(WAIT_PARTICIPANT_TIMEOUT):
                await self.ctx.wait_for_participant(identity="candidate")
            await self.send("ready")
            await asyncio.wait_for(self.done.wait(), MAX_SESSION_SECONDS)
        except TimeoutError:
            pass
        finally:
            self.done.set()
            tasks = list(self.running)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            store.unbind(self.adapter.sid, self.adapter.room)
            await self.session.aclose()
            self.ctx.shutdown("interview closed")
