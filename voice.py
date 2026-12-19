"""AssemblyAI transcription + simple spoken-sale parser."""
import os
import re
import tempfile
from difflib import get_close_matches

import assemblyai as aai


def transcribe(audio_bytes: bytes, api_key: str) -> str:
    if not api_key:
        raise RuntimeError("Add your AssemblyAI API key in the sidebar.")
    aai.settings.api_key = api_key
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        f.write(audio_bytes)
        path = f.name
    try:
        transcript = aai.Transcriber().transcribe(path)
    finally:
        os.remove(path)
    if transcript.status == aai.TranscriptStatus.error:
        raise RuntimeError(transcript.error)
    return transcript.text or ""


NUMBER_WORDS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "fifteen": 15, "twenty": 20, "thirty": 30, "fifty": 50, "hundred": 100,
}
CREDIT_WORDS = ("credit", "owe", "owes", "owing", "debt", "borrow", "pay later", "pay back")
STOP = {"credit", "cash", "the", "a", "an", "me", "him", "her", "them", "customer", "today", "and"}


def _digits(text: str) -> str:
    def sub(m):
        return str(NUMBER_WORDS[m.group(0)])
    return re.sub(r"\b(" + "|".join(NUMBER_WORDS) + r")\b", sub, text)


def parse_sale(text: str, product_names: list[str]) -> dict:
    """Best-effort parse of e.g. 'sold 3 rice and 2 bread to Ade on credit'.
    Returns {'lines': [(product, qty)], 'customer': str, 'credit': bool}.
    The user always reviews this before it is saved."""
    t = _digits(text.lower().replace(",", " "))
    lines = []
    for name in product_names:
        n = name.lower()
        m = re.search(r"(\d+)\s+(?:[a-z]+\s+){0,2}?" + re.escape(n), t)
        if m:
            lines.append((name, int(m.group(1))))
        elif n in t:
            lines.append((name, 1))
    # fuzzy fallback for single-word products the transcriber misheard
    if not lines:
        for word in re.findall(r"[a-z]+", t):
            hit = get_close_matches(word, [p.lower() for p in product_names], n=1, cutoff=0.8)
            if hit:
                name = next(p for p in product_names if p.lower() == hit[0])
                if name not in [l[0] for l in lines]:
                    lines.append((name, 1))
    customer = ""
    lowered = [p.lower() for p in product_names]
    for cand in re.findall(r"\b(?:to|for|by)\s+([a-z]+)", t):
        if cand not in STOP and cand not in lowered:
            customer = cand.title()
            break
    credit = any(w in t for w in CREDIT_WORDS)
    return {"lines": lines, "customer": customer, "credit": credit}
