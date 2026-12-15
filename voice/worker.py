"""Room job. The browser can control playback but cannot supply speech or tool calls."""

import asyncio, contextlib, json, time, logging
from livekit import rtc
from livekit.agents import Agent, AgentSession
from livekit.agents.voice.room_io import RoomOptions
from .stt import Recognizer
from .tts import frames, synthesize
from .adapter import InterviewAdapter
from database import store


class Worker:
    def __init__(self, ctx):
        self.ctx = ctx
        self.room = ctx.room
        self.adapter = InterviewAdapter(ctx.job.room.name)
        self.session = AgentSession()
        self.done = asyncio.Event()
        self.running = set()
        self.reply = None
        self.rec = None
        self.ready = self.auto = self.busy = False
        self.commands = asyncio.Lock()
        self.rec_lock = asyncio.Lock()
        self.counter = 0
        self.turn = 0

    def spawn(self, fn):
        task = asyncio.create_task(fn)
        self.running.add(task)
        task.add_done_callback(self.running.discard)
        return task

    async def send(self, event, text=""):
        if self.done.is_set():
            return
        await self.room.local_participant.publish_data(
            json.dumps(dict(event=event, text=text), ensure_ascii=False).encode(),
            reliable=True,
            destination_identities=["candidate"],
            topic="interview",
        )

    async def stop_speech(self):
        self.counter += 1
        if self.reply and not self.reply.done():
            self.reply.cancel()
            with contextlib.suppress(Exception):
                await self.session.interrupt()
        self.reply = None

    async def speak(self, text, number):
        try:
            await self.send("speaking")
            pcm = await synthesize(text)
            if self.counter != number:
                return
            handle = self.session.say(
                text, audio=frames(pcm), allow_interruptions=True, add_to_chat_ctx=False
            )
            await handle.wait_for_playout()
            if self.counter == number:
                await self.send("spoken")
        except Exception:
            await self.send("tts_error")

    def play(self, state):
        if state["status"] == "active":
            self.reply = self.spawn(self.speak(state["question"], self.counter))

    async def finish(self, rec):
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
            # Only report that a snapshot changed. Resume/report data comes from the authorized API.
            await self.send("updated", state["status"])
            self.play(state)
        except Exception as e:
            logging.warning("automatic turn failed %s", type(e).__name__)
            await self.send("turn_error", text)
        finally:
            self.busy = False

    async def listen(self, track):
        stream = rtc.AudioStream(track, sample_rate=16000, num_channels=1)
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
                    if len(rec.buf) + len(data) < 3200:
                        rec.buf.extend(data)
                        continue
                    if not await asyncio.to_thread(rec.feed, data):
                        continue
                if rec is not self.rec:
                    continue
                if time.monotonic() - meter > 0.18:
                    meter = time.monotonic()
                    self.spawn(self.send("meter", str(rec.level)))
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
                    await asyncio.sleep(0.24)
                    self.spawn(self.finish(rec))
        except store.Conflict:
            await self.send("offline")
            self.done.set()
        except (ValueError, TypeError):
            return

    async def run(self):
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
            async with asyncio.timeout(40):
                await self.ctx.wait_for_participant(identity="candidate")
            await self.send("ready")
            await asyncio.wait_for(self.done.wait(), 3600)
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
