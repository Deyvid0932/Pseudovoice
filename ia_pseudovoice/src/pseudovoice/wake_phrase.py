from difflib import SequenceMatcher
import re
import unicodedata


def normalize(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text.casefold())
    folded = "".join(char for char in folded if not unicodedata.combining(char))
    return " ".join(re.findall(r"[^\W_]+", folded))


def _phonetic_es(word: str) -> str:
    """Normalize common Spanish/English Whisper phonetic confusions for wake words."""
    w = word.replace("ll", "y").replace("v", "b").replace("z", "s")
    w = w.replace("ce", "se").replace("ci", "si").replace("ch", "y")
    if w.startswith(("j", "g", "y", "h")):
        w = "y" + w[1:]
    w = w.replace("h", "")
    return re.sub(r"(.)\1+", r"\1", w)


def _token_matches(spoken: str, target: str) -> bool:
    if spoken == target:
        return True
    p_spoken = _phonetic_es(spoken)
    p_target = _phonetic_es(target)
    if p_spoken == p_target:
        return True
    max_len = max(len(p_spoken), len(p_target))
    min_len = min(len(p_spoken), len(p_target))
    if max_len == 0:
        return False
    if min_len <= 3:
        if max_len - min_len > 1:
            return False
        return SequenceMatcher(None, p_spoken, p_target).ratio() >= 0.75
    if max_len - min_len > 2:
        return False
    return SequenceMatcher(None, p_spoken, p_target).ratio() >= 0.78


def match_wake_phrase(text: str, phrase: str, characters: list[dict]) -> dict:
    normalized = normalize(text)
    prefix = normalize(phrase)
    if not prefix or not normalized:
        return {"character_id": None, "remaining_text": ""}
    spoken_tokens = normalized.split()
    prefix_tokens = prefix.split()
    exact_matches = []
    fuzzy_matches = []
    for character in characters:
        name = normalize(character["name"])
        if not name:
            continue
        name_tokens = name.split()
        # Avoid forcing "oye jarvis jarvis" if the user already included the character name in the phrase
        if len(prefix_tokens) > len(name_tokens) and prefix_tokens[-len(name_tokens):] == name_tokens:
            cmd_tokens = prefix_tokens
        else:
            cmd_tokens = prefix_tokens + name_tokens
        cmd_len = len(cmd_tokens)
        if len(spoken_tokens) < cmd_len:
            continue
        head = spoken_tokens[:cmd_len]
        if head == cmd_tokens:
            exact_matches.append((cmd_len, character["id"]))
        elif all(_token_matches(s, t) for s, t in zip(head, cmd_tokens)):
            fuzzy_matches.append((cmd_len, character["id"]))
    matches = exact_matches or fuzzy_matches
    if not matches:
        return {"character_id": None, "remaining_text": ""}
    longest = max(length for length, _ in matches)
    candidates = {identity for length, identity in matches if length == longest}
    if len(candidates) != 1:
        return {"character_id": None, "remaining_text": ""}
    words = list(re.finditer(r"[^\W_]+", text))
    remainder = text[words[longest - 1].end():].lstrip(" ,.!?:;—-") if len(words) >= longest else ""
    return {"character_id": candidates.pop(), "remaining_text": remainder}
