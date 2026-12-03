import asyncio
import io
import logging
import wave
import discord
from services.text_splitter import split_text
from services.voicevox_service import VoiceVoxService

logger = logging.getLogger(__name__)

FFMPEG_BEFORE_OPTIONS = "-fflags nobuffer -flags low_delay -probesize 32 -analyzeduration 0"
CONNECT_WAIT_SECONDS = 10
# 1 回の合成に渡す最大文字数。長文は分割して先頭から順に再生する
MAX_CHARS_PER_SYNTHESIS = 40

def _wav_seconds(wav: bytes) -> float:
    try:
        with wave.open(io.BytesIO(wav)) as w:
            return w.getnframes() / w.getframerate()
    except (wave.Error, EOFError):
        return -1.0

class AudioPlayer:
    """1 ギルド分の読み上げキュー。

    合成は投稿と同時に並列で始め、再生は投稿順に 1 件ずつ行う。
    """

    def __init__(self, vc: discord.VoiceClient, voicevox: VoiceVoxService):
        self.vc = vc
        self.voicevox = voicevox
        self.connected_at = discord.utils.utcnow()
        self.last_active_at = self.connected_at
        self._queue: asyncio.Queue[asyncio.Task[bytes]] = asyncio.Queue()
        self._current: asyncio.Task[bytes] | None = None
        self._worker = asyncio.create_task(self._run())

    def enqueue(self, text: str, speaker: int, speed_scale: float = 1.0):
        self.last_active_at = discord.utils.utcnow()
        for chunk in split_text(text, MAX_CHARS_PER_SYNTHESIS):
            self._queue.put_nowait(asyncio.create_task(self.voicevox.synthesize(chunk, speaker, speed_scale)))

    def clear(self):
        while True:
            try:
                task = self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            task.cancel()
            self._queue.task_done()

        if self._current is not None:
            self._current.cancel()
        if self.vc.is_playing():
            self.vc.stop()

    async def wait_until_idle(self, timeout: float):
        try:
            await asyncio.wait_for(self._queue.join(), timeout)
        except asyncio.TimeoutError:
            pass

    async def close(self):
        self._worker.cancel()
        self.clear()
        try:
            await self._worker
        except asyncio.CancelledError:
            pass

    async def _run(self):
        while True:
            task = await self._queue.get()
            self._current = task
            try:
                loop = asyncio.get_running_loop()
                dequeued = loop.time()
                await asyncio.wait([task])
                if task.cancelled():
                    continue
                if task.exception() is not None:
                    logger.error("synthesis failed", exc_info = task.exception())
                    continue
                ready = loop.time()
                wav = task.result()
                await self._play(wav)
                logger.info(
                    "playback: guild=%s wait_synthesis=%.2fs play=%.2fs audio=%.2fs backlog=%d",
                    self.vc.guild.id, ready - dequeued, loop.time() - ready, _wav_seconds(wav), self._queue.qsize()
                )
            except asyncio.CancelledError:
                task.cancel()
                raise
            except Exception:
                logger.exception("playback failed: guild=%s", self.vc.guild.id)
            finally:
                self._current = None
                self._queue.task_done()

    async def _wait_connected(self, timeout: float) -> bool:
        """discord.py の自動再接続が終わるのを待つ。"""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while not self.vc.is_connected():
            if loop.time() >= deadline:
                return False
            await asyncio.sleep(0.5)
        return True

    async def _play(self, wav: bytes):
        if not await self._wait_connected(CONNECT_WAIT_SECONDS):
            logger.warning("playback skipped, voice not connected: guild=%s", self.vc.guild.id)
            return

        loop = asyncio.get_running_loop()
        finished = asyncio.Event()

        def after(error: Exception | None):
            if error:
                logger.error("playback error: %s", error)
            loop.call_soon_threadsafe(finished.set)

        source = discord.FFmpegPCMAudio(
            io.BytesIO(wav),
            pipe = True,
            before_options = FFMPEG_BEFORE_OPTIONS
        )
        try:
            self.vc.play(source, after = after)
        except Exception:
            source.cleanup()
            raise
        await finished.wait()
