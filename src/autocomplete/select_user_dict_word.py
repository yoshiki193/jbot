import logging
import unicodedata
import discord
from services.voicevox_service import VoiceVoxService

logger = logging.getLogger(__name__)

MAX_CHOICES = 25
MAX_NAME_LENGTH = 100

def _normalize(text: str) -> str:
    # VOICEVOX は surface を全角に変換して保存するため、半角入力でも一致させる
    return unicodedata.normalize("NFKC", text).lower()

class SelectUserDictWord:
    def __init__(self, voicevox: VoiceVoxService):
        self.voicevox = voicevox

    async def select_word(self, interaction: discord.Interaction, current: str):
        try:
            words = await self.voicevox.get_user_dict()
        except Exception:
            logger.exception("failed to fetch user dict")
            return []

        current = _normalize(current)
        choices = []
        for word_uuid, word in words.items():
            surface = word["surface"]
            pronunciation = word["pronunciation"]
            if current not in _normalize(surface) and current not in _normalize(pronunciation):
                continue
            name = f"{surface}（{pronunciation}）優先度: {word['priority']}"
            choices.append(discord.app_commands.Choice(name = name[:MAX_NAME_LENGTH], value = word_uuid))
            if len(choices) >= MAX_CHOICES:
                break
        return choices
