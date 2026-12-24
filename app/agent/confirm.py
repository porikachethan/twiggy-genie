import re

YES = ["yes", "y", "yep", "yeah", "yup", "ok", "okay", "sure", "confirm", "confirmed", "proceed",
       "go ahead", "place it", "place order", "place the order", "order it", "do it",
       "haan", "han", "ji", "theek hai", "thik hai", "kar do", "order kar do", "हाँ", "हां"]
FILLER = ["please", "pls", "thanks", "thank you", "genie", "bhai"]
_alt = lambda xs: "|".join(re.escape(x) for x in sorted(xs, key=len, reverse=True))
_ALL = re.compile(rf"(?:(?:{_alt(YES + FILLER)})(?:\s+|$))+")
_YES = re.compile(rf"(?:^|\s)(?:{_alt(YES)})(?=\s|$)")

def is_yes(text: str) -> bool:
    if "?" in text:
        return False
    t = " ".join(re.sub(r"[,.!;]+", " ", text.lower()).split())
    return bool(_ALL.fullmatch(t) and _YES.search(t))