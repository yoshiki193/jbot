import re

# 文末（。！？ 改行）の直後で区切る。記号は前の文に残す
SENTENCE_END = re.compile(r"(?<=[。．！？!?\n])")
# 文が長すぎるときの次の区切り候補（読点・カンマ・空白）
CLAUSE_END = re.compile(r"(?<=[、，,　 ])")

def split_text(text: str, max_chars: int) -> list[str]:
    """読み上げ用に、文の区切りを優先して max_chars 以下の塊に分ける。

    1 回の合成に渡す文字数を抑え、VOICEVOX の VRAM 使用量の山を小さくするため。
    """
    chunks: list[str] = []
    current = ""
    for piece in _pieces(text, max_chars):
        if current and len(current) + len(piece) > max_chars:
            chunks.append(current)
            current = ""
        current += piece
    if current:
        chunks.append(current)
    return [chunk.strip() for chunk in chunks if chunk.strip()]

def _pieces(text: str, max_chars: int) -> list[str]:
    """max_chars 以下の断片に分ける（文 → 読点 → 文字数の順に細かくする）。"""
    pieces: list[str] = []
    for sentence in SENTENCE_END.split(text):
        if len(sentence) <= max_chars:
            pieces.append(sentence)
            continue
        for clause in CLAUSE_END.split(sentence):
            for start in range(0, len(clause), max_chars):
                pieces.append(clause[start:start + max_chars])
    return pieces
