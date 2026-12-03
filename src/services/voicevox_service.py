import asyncio
import logging
import time
import aiohttp

logger = logging.getLogger(__name__)

class VoiceVoxService:
    SPEAKERS_CACHE_TTL = 600

    def __init__(self, base_url: str, timeout: float = 30):
        self.base_url = base_url
        self.timeout = aiohttp.ClientTimeout(total = timeout)
        self.session: aiohttp.ClientSession | None = None
        self._speakers: list[dict] | None = None
        self._speakers_fetched_at = 0.0
        # 合成を同時に走らせると VRAM の使用量が重なるため 1 件ずつ処理する
        self._synthesis_lock = asyncio.Semaphore(1)

    async def start(self):
        if self.session is None:
            self.session = aiohttp.ClientSession(timeout = self.timeout)

    async def close(self):
        if self.session is not None:
            await self.session.close()
            self.session = None

    async def _audio_query(self, text: str, speaker: int) -> dict:
        async with self.session.post(
            f"{self.base_url}/audio_query",
            params = {"text": text, "speaker": speaker}
        ) as resp:
            resp.raise_for_status()
            return await resp.json()

    async def synthesize(self, text: str, speaker: int, speed_scale: float = 1.0) -> bytes:
        async with self._synthesis_lock:
            started = time.monotonic()
            query = await self._audio_query(text, speaker)
            query["speedScale"] = speed_scale
            queried = time.monotonic()
            async with self.session.post(
                f"{self.base_url}/synthesis",
                params = {"speaker": speaker},
                json = query
            ) as resp:
                resp.raise_for_status()
                wav = await resp.read()
            finished = time.monotonic()
        logger.info(
            "synthesize: speaker=%s chars=%d audio_query=%.2fs synthesis=%.2fs",
            speaker, len(text), queried - started, finished - queried
        )
        return wav

    async def get_speakers(self) -> list[dict]:
        now = time.monotonic()
        if self._speakers is None or now - self._speakers_fetched_at > self.SPEAKERS_CACHE_TTL:
            async with self.session.get(f"{self.base_url}/speakers") as resp:
                resp.raise_for_status()
                self._speakers = await resp.json()
            self._speakers_fetched_at = now
        return self._speakers

    async def get_style_names(self, speaker_name: str) -> list[str]:
        for speaker in await self.get_speakers():
            if speaker["name"] == speaker_name:
                return [style["name"] for style in speaker["styles"]]
        return []

    async def find_style_id(self, speaker_name: str, style_name: str) -> int | None:
        for speaker in await self.get_speakers():
            if speaker["name"] == speaker_name:
                for style in speaker["styles"]:
                    if style["name"] == style_name:
                        return style["id"]
        return None

    async def add_user_dict_word(
        self,
        surface: str,
        pronunciation: str,
        accent_type: int | None = None,
        priority: int | None = None
    ) -> bool:
        try:
            if accent_type is None:
                # 登録後の読み（pronunciation）から推定する。
                # surface の元の読みを使うと拍数が合わず 422 になることがある
                query = await self._audio_query(pronunciation, 0)
                accent_phrases = query.get("accent_phrases") or []
                if not accent_phrases:
                    return False
                accent_type = accent_phrases[0]["accent"]

            payload = {
                "surface": surface,
                "pronunciation": pronunciation,
                "accent_type": accent_type
            }
            if priority is not None:
                payload["priority"] = priority
            async with self.session.post(f"{self.base_url}/user_dict_word", params = payload) as resp:
                if resp.status != 200:
                    logger.warning("user dict registration failed: status=%s body=%s", resp.status, await resp.text())
                    return False
            return True
        except (aiohttp.ClientError, asyncio.TimeoutError):
            logger.exception("user dict registration failed: surface=%s", surface)
            return False

    async def get_user_dict(self) -> dict[str, dict]:
        """登録済み単語を {word_uuid: word} で返す。"""
        async with self.session.get(f"{self.base_url}/user_dict") as resp:
            resp.raise_for_status()
            return await resp.json()

    async def update_user_dict_word_priority(self, word_uuid: str, priority: int) -> dict | None:
        """単語の優先度を変更し、変更後の単語を返す。失敗時は None。"""
        try:
            word = (await self.get_user_dict()).get(word_uuid)
            if word is None:
                return None

            # PUT は surface / pronunciation / accent_type が必須のため既存値を引き継ぐ
            payload = {
                "surface": word["surface"],
                "pronunciation": word["pronunciation"],
                "accent_type": word["accent_type"],
                "priority": priority
            }
            async with self.session.put(f"{self.base_url}/user_dict_word/{word_uuid}", params = payload) as resp:
                if resp.status != 204:
                    logger.warning("user dict update failed: status=%s body=%s", resp.status, await resp.text())
                    return None
            return {**word, "priority": priority}
        except (aiohttp.ClientError, asyncio.TimeoutError):
            logger.exception("user dict update failed: uuid=%s", word_uuid)
            return None

    async def delete_user_dict_word(self, word_uuid: str) -> dict | None:
        """単語を削除し、削除した単語を返す。失敗時は None。"""
        try:
            word = (await self.get_user_dict()).get(word_uuid)
            if word is None:
                return None

            async with self.session.delete(f"{self.base_url}/user_dict_word/{word_uuid}") as resp:
                if resp.status != 204:
                    logger.warning("user dict deletion failed: status=%s body=%s", resp.status, await resp.text())
                    return None
            return word
        except (aiohttp.ClientError, asyncio.TimeoutError):
            logger.exception("user dict deletion failed: uuid=%s", word_uuid)
            return None
