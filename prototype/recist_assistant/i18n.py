"""Text lookup for the review page and the report. One JSON file per language in locales/; English is the fallback."""
from __future__ import annotations

import json
import os
import re

_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "locales")
_cache: dict[str, dict] = {}


def available() -> list[str]:
    return sorted(f[:-5] for f in os.listdir(_DIR) if f.endswith(".json"))


def strings(lang: str = "en") -> dict:
    if lang not in _cache:
        base = json.load(open(os.path.join(_DIR, "en.json")))
        path = os.path.join(_DIR, f"{lang}.json")
        if lang != "en" and os.path.exists(path):
            base.update(json.load(open(path)))
        _cache[lang] = base
    return _cache[lang]


def forget():
    """Read the language files again on next use."""
    _cache.clear()
    _back.clear()


def t(key: str, lang: str = "en", **fmt) -> str:
    text = strings(lang).get(key, key)
    return text.format(**fmt) if fmt else text


# ---- sentences the engine writes -------------------------------------------------------------------------------
# The engine words its findings in English, but each sentence also keeps its key and its values, so the page and
# the report can say the same thing in another language. A sentence travels as {"k": key, "a": {values}}; a value
# may itself be a sentence. Several sentences in a row travel as {"j": [sentences], "s": "semi"} (joined by the
# language's own semicolon; "s": "" joins them as they are). English is always made from the same templates, in
# en.json, so the two cannot drift apart.

_FORMS = {  # which form of a counted text a language uses for the count n
    "en": lambda n: "one" if n == 1 else "other",
    "es": lambda n: "one" if n == 1 else "other",
    "ru": lambda n: "other" if n != int(n) else "one" if n % 10 == 1 and n % 100 != 11 else "few" if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else "many",
    "zh": lambda n: "other",
}


class Msg(str):
    """An English sentence that also knows how it was made (.m), see M() and J()."""
    m: dict | str = ""


def _msg(m) -> Msg:
    out = Msg(say(m)); out.m = m
    return out


def M(key: str, **values) -> Msg:
    """The sentence with this key, with its values filled in."""
    m: dict = {"k": key}
    if values:
        m["a"] = {k: (v.m if isinstance(v, Msg) else v) for k, v in values.items()}
    return _msg(m)


def W(group: str, word: str) -> Msg:
    """A word the tool may know (an organ, a match kind): translated if the language has it, else shown as it is."""
    return _msg({"k": f"{group}.{word}", "d": str(word)})


def J(parts, sep: str = "semi") -> Msg:
    """Several sentences in a row. Empty ones are left out."""
    parts = [p for p in parts if p]
    return _msg({"j": [(p.m if isinstance(p, Msg) else str(p)) for p in parts], "s": sep})


def m_of(text):
    """What to store next to a sentence so it can be said in another language (None for plain text)."""
    return text.m if isinstance(text, Msg) else None


def put(d: dict, field: str, text) -> None:
    """Store a sentence in d[field] (English) and, if it has one, its key and values in d[field + "_m"]."""
    d[field] = str(text)
    if isinstance(text, Msg):
        d[field + "_m"] = text.m
    else:
        d.pop(field + "_m", None)


def say(m, lang: str = "en") -> str:
    """A sentence, as stored by M(), J() or W() (or plain text, given back as it is), in the given language."""
    if m is None:
        return ""
    if isinstance(m, str):
        return m
    T = strings(lang)
    if "j" in m:
        sep = T.get("punct." + m["s"], "; ") if m.get("s") else ""
        return sep.join(x for x in (say(p, lang) for p in m["j"]) if x)
    a = {k: say(v, lang) if isinstance(v, (dict, list)) else v for k, v in (m.get("a") or {}).items()}
    key, tpl = m["k"], None
    if key in T:
        tpl = T[key]
    elif "n" in a:
        try:
            form = _FORMS.get(lang, _FORMS["en"])(float(a["n"]))
        except (TypeError, ValueError):
            form = "other"
        tpl = T.get(f"{key}_{form}", T.get(f"{key}_other"))
    if tpl is None:
        return str(m.get("d", key))
    return re.sub(r"\{(\w+)\}", lambda g: str(a[g.group(1)]) if g.group(1) in a else g.group(0), tpl)


_back: dict[str, list] = {}


def back(text: str, prefix: str):
    """The key and values of an English sentence written before sentences carried them (cases stored by an older
    version), found by matching it against the English templates whose key starts with prefix. None if none fits."""
    if prefix not in _back:
        pats = []
        for key, tpl in strings("en").items():
            if key.startswith(prefix):
                pat = re.sub(r"\\\{(\w+)\\\}", lambda g: f"(?P<{g.group(1)}>.*?)", re.escape(tpl))
                pats.append((tpl.count("{"), key, re.compile(pat)))
        _back[prefix] = sorted(pats, key=lambda p: p[0])   # a sentence without values is tried before one with
    for _, key, pat in _back[prefix]:
        g = pat.fullmatch(text)
        if g:
            m: dict = {"k": key}
            if g.groupdict():
                m["a"] = dict(g.groupdict())
            return m
    return None
