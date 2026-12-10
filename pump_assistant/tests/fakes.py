import asyncio
import json

from pump_assistant.vision import VisionResult


class FakeXAI:
    def __init__(self):
        self.sent = []
        self.incoming = asyncio.Queue()
        self.conversation_id = "conv_test"
        self.connected_resume = None
        self.closed = False

    async def connect(self, conversation_id=None):
        self.connected_resume = conversation_id
        if conversation_id:
            self.conversation_id = conversation_id

    async def send(self, payload):
        self.sent.append(payload)

    async def recv(self):
        item = await self.incoming.get()
        if item is None:
            raise ConnectionError("closed")
        return item

    async def close(self):
        self.closed = True

    def texts(self):
        return json.dumps(self.sent)


class FlakyXAI:
    def __init__(self, inner, *, delay=0.0, drop_after=None):
        self.inner = inner
        self.delay = delay
        self.drop_after = drop_after
        self.sends = 0

    async def connect(self, conversation_id=None):
        if self.delay:
            await asyncio.sleep(self.delay)
        await self.inner.connect(conversation_id)

    async def send(self, payload):
        if self.delay:
            await asyncio.sleep(self.delay)
        self.sends += 1
        if self.drop_after is not None and self.sends >= self.drop_after:
            raise ConnectionError("simulated packet loss")
        await self.inner.send(payload)

    async def recv(self):
        if self.delay:
            await asyncio.sleep(self.delay)
        return await self.inner.recv()

    async def close(self):
        await self.inner.close()

    @property
    def conversation_id(self):
        return self.inner.conversation_id

    @property
    def connected_resume(self):
        return self.inner.connected_resume


class ScriptedVision:
    def __init__(self, clock=None, text="Gauge reads 50 psi.", relevant=True):
        self.provider = "xai"
        self.model = "grok-4.7"
        self.clock = clock
        self.text = text
        self.relevant = relevant
        self.calls = 0
        self.modes = []

    async def describe(self, request):
        self.calls += 1
        self.modes.append(request.mode)
        if self.clock:
            self.clock.advance(0.2)
        say = self.text if self.relevant else ""
        return VisionResult(
            text=self.text,
            relevant=self.relevant and bool(self.text),
            say=say,
            provider=self.provider,
            model=self.model,
        )


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds
