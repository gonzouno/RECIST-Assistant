"""Every language file against the English one: the same texts, the same {values}, the count forms its language needs.

    python checks/check_locales.py [language ...]      (all languages in recist_assistant/locales when none is named)
"""
import json
import os
import re
import sys

HERE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "recist_assistant", "locales")
FORMS = {"en": ["one", "other"], "es": ["one", "other"], "ru": ["one", "few", "many", "other"], "zh": ["other"]}   # the count forms a language uses (CLDR), for whole numbers
ALL = ("one", "few", "many", "other", "two", "zero")
SAME = ("lang.script",)                   # not sentences
SCRIPT = {"ru": "[\u0400-\u04ff]", "zh": "[\u4e00-\u9fff]", "es": "[A-Za-z]"}
values = lambda s: sorted(set(re.findall(r"\{(\w+)\}", s)))
edge = lambda s: (len(s) - len(s.lstrip(" ")), len(s) - len(s.rstrip(" ")))


def base(key):
    for f in ALL:
        if key.endswith("_" + f):
            return key[: -len(f) - 1], f
    return key, None


en = json.load(open(os.path.join(HERE, "en.json")))
counted = {base(k)[0] for k in en if base(k)[1] and base(k)[0] + "_other" in en and base(k)[0] + "_one" in en}   # a counted text has both forms in English
langs = sys.argv[1:] or sorted(f[:-5] for f in os.listdir(HERE) if f.endswith(".json") and f != "en.json")
bad = 0
for lang in langs:
    path, problems = os.path.join(HERE, lang + ".json"), []
    try:
        tr = json.load(open(path))
    except (OSError, ValueError) as e:
        print(f"{lang}: cannot be read: {e}"); bad += 1; continue
    forms = FORMS.get(lang, ["one", "other"])
    want = {}
    for k, v in en.items():
        b, f = base(k)
        if b in counted and f:
            for form in forms:
                want[f"{b}_{form}"] = en[b + "_other"]
        else:
            want[k] = v
    for k, src in want.items():
        if k not in tr:
            problems.append(f"missing: {k}"); continue
        v = tr[k]
        if not isinstance(v, str) or (v == "" and src != "" and not k.startswith("punct.")):
            problems.append(f"empty: {k}"); continue
        b, f = base(k)
        ok_values = values(v) == values(src) or (b in counted and f == "one" and set(values(v)) <= set(values(src)) and set(values(src)) - set(values(v)) <= {"n"})
        if not ok_values:
            problems.append(f"values differ: {k}: {values(src)} in English, {values(v)} here")
        if lang != "zh" and edge(v) != edge(src) and not k.startswith("punct."):
            problems.append(f"spaces at the ends differ: {k}: {src!r} -> {v!r}")
        if src.count("\n") != v.count("\n"):
            problems.append(f"line breaks differ: {k}")
        if src.count("&nbsp;") != v.count("&nbsp;") or src.count("___") != v.count("___"):
            problems.append(f"&nbsp; or the signature lines differ: {k}")
    extra = [k for k in tr if k not in want]
    problems += [f"not in the English file: {k}" for k in extra]
    same = [k for k, src in want.items() if k in tr and tr[k] == src and len(src) > 14 and " " in src and k not in SAME and not k.startswith(("model.name.", "punct."))]
    script = SCRIPT.get(lang)
    foreign = [k for k, src in want.items() if script and k in tr and len(src) > 14 and " " in src and not re.search(script, tr[k]) and not k.startswith("model.name.")]
    problems += [f"left in English: {k}" for k in sorted(set(same) | set(foreign))]
    print(f"{lang}: {len(want)} texts expected, {len(tr)} present, {len(problems)} problems")
    for p in problems[:60]:
        print("   ", p)
    bad += bool(problems)
print("all language files are complete" if not bad else f"{bad} language file(s) need work")
sys.exit(1 if bad else 0)
