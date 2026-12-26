"""PDF report for a case (ReportLab). Reads only the case folder."""
from __future__ import annotations

import io
import os
import re

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Image as RLImage
from reportlab.platypus import KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

from .i18n import say, strings, t
from .models import load_config
from .pipeline import Case, _subtraction_summary
from .render import lesion_crop
from .rules import part_axis, recist_axis

GRID_BASE = [("GRID", (0, 0), (-1, -1), 0.4, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8ecf0")),
             ("FONTSIZE", (0, 0), (-1, -1), 8), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3)]

# The PDF's built-in fonts have Latin letters only. For other scripts a TrueType font from this machine is embedded:
# the first of these that exists, or the files named in config.json as "report_font" and "report_font_bold".
FONTS = {
    "cyrillic": [("/usr/share/fonts/dejavu-sans-fonts/DejaVuSans.ttf", "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans-Bold.ttf"),
                 ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
                 ("/usr/share/fonts/liberation-sans/LiberationSans-Regular.ttf", "/usr/share/fonts/liberation-sans/LiberationSans-Bold.ttf"),
                 ("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf")],
    "han": [("/usr/share/fonts/google-droid-sans-fonts/DroidSansFallbackFull.ttf", None), ("/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf", None),
            ("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc", None), ("/usr/share/fonts/wqy-microhei/wqy-microhei.ttc", None)],
}


def _fonts(lang: str) -> tuple[str, str] | None:
    """The names of a regular and a bold font that have this language's letters, or None if this machine has none."""
    script = strings(lang).get("lang.script", "latin")
    if script == "latin":
        return "Helvetica", "Helvetica-Bold"
    cfg = load_config()
    wanted = ([(cfg["report_font"], cfg.get("report_font_bold"))] if cfg.get("report_font") else []) + FONTS.get(script, [])
    for regular, bold in wanted:
        if os.path.exists(regular):
            try:
                names = []
                for path, name in ((regular, f"ra-{script}"), (bold if bold and os.path.exists(bold) else regular, f"ra-{script}-bold")):
                    if name not in pdfmetrics.getRegisteredFontNames():
                        pdfmetrics.registerFont(TTFont(name, path))
                    names.append(name)
                pdfmetrics.registerFontFamily(names[0], normal=names[0], bold=names[1], italic=names[0], boldItalic=names[1])   # so that <b> in a paragraph finds the bold file
                return names[0], names[1]
            except Exception:   # a font file ReportLab cannot read: try the next one
                continue
    return None


def _fmt(v, nd=1):
    return "-" if v is None else f"{v:.{nd}f}"


def _fu_cell(les, lang):
    f = les.get("followup")
    if not f:
        return "-"
    st = f.get("status")
    if st in ("gone", "too_small", "not_found"):
        return t(f"status.{st}", lang)
    if st == "proposed":
        return f"{_fmt(les.get('followup_proposed_mm'))} ({t('status.proposed', lang)})"
    return _fmt(les.get("followup_mm")) + (HAND if les.get("followup_by_hand") else "")


HAND = " *"  # marks a diameter the physician drew by hand


def _hand_note(lesions, lang):
    """The footnote for hand-drawn diameters, with what the tool's outline gave where there is one."""
    notes = []
    for l in lesions:
        for k in ("baseline", "followup"):
            if l.get(k + "_by_hand"):
                tool = l.get(k + "_tool_mm")
                notes.append(f"{l['id']} {t('ui.' + k, lang).lower()}" + (f" ({t('report.tool_gave', lang, mm=_fmt(tool))})" if tool is not None else ""))
    return f"{HAND.strip()} {t('report.by_hand', lang)}{t('punct.colon', lang)}" + t("punct.semi", lang).join(notes) + t("punct.period", lang) if notes else ""


def _img(pil, width_mm):
    buf = io.BytesIO()
    pil.save(buf, format="PNG")
    buf.seek(0)
    return RLImage(buf, width=width_mm * mm, height=width_mm * mm)


_LATIN = re.compile(r"[\x20-\x7e\u00a0-\u00ff]+")   # spaces too: the Chinese font has none
_MARKUP = re.compile(r"(<[^>]+>|&\w+;)")


def _runs(text: str):
    """The text cut into runs of Latin letters, digits and signs (True) and runs of anything else (False)."""
    at = 0
    for m in _LATIN.finditer(text):
        if m.start() > at:
            yield False, text[at:m.start()]
        yield True, m.group(0)
        at = m.end()
    if at < len(text):
        yield False, text[at:]


def _mixed(text: str, latin: str) -> str:
    """Paragraph text for a font that has no Latin letters or digits (the Chinese one): those runs are set in the
    Latin font. Markup (<b>, <br/>, &nbsp;) is left as it is."""
    out = []
    for piece in _MARKUP.split(str(text)):
        if _MARKUP.fullmatch(piece):
            out.append(piece)
        else:
            out += [f'<font name="{latin}">{run}</font>' if is_latin else run for is_latin, run in _runs(piece)]
    return "".join(out)


def _fit(rows, widths, give, font, size=8, pad=7):
    """Column widths in which no word of the table is broken in two. The widths were set for English; a column
    too narrow for the longest word of its heading or cells is widened, and column `give`, the one that holds
    running text, gets narrower by as much (it keeps at least 60% of its width; past that the widths stay as
    they were for the columns still asking)."""
    need = list(widths)
    for row in rows:
        for i, cell in enumerate(row):
            text = re.sub(r"<[^>]+>", " ", getattr(cell, "text", None) or str(cell)).replace("&nbsp;", " ")
            for word in text.split():
                need[i] = max(need[i], pdfmetrics.stringWidth(word, font, size) + pad)
    spare = widths[give] * 0.4
    for i in sorted(range(len(widths)), key=lambda i: need[i] - widths[i]):
        extra = need[i] - widths[i]
        if i == give or extra <= 0:
            need[i] = widths[i]
        elif extra <= spare:
            spare -= extra
        else:
            need[i] = widths[i]
    need[give] = widths[give] - (widths[give] * 0.4 - spare)
    return need


def _word(group, word, lang):
    """A word the tool may know (an organ, a match kind) in the report's language; as it is if the language does not have it."""
    return strings(lang).get(f"{group}.{word}", str(word))


def _said(obj, field, lang):
    """A sentence the engine wrote: in the report's language if it was stored with its key, else as stored."""
    return say(obj[field + "_m"], lang) if obj.get(field + "_m") else str(obj.get(field) or "")


def _type(les, lang):
    return t("type.node" if les["type"] == "node" else "type.other", lang)


def _lesion_rows(lesions, lang, P):
    rows = [[P(t(k, lang)) for k in ("col.id", "col.organ", "col.type", "col.axis", "col.baseline", "col.followup", "col.change", "col.volume", "col.match")]]
    for l in lesions:
        rows.append([l["id"], P(_word("organ", l["organ"], lang)), P(_type(l, lang)), P(t("axis.short" if l["type"] == "node" else "axis.long", lang)),
                     _fmt(l.get("baseline_mm")) + (HAND if l.get("baseline_by_hand") else ""), P(_fu_cell(l, lang)), _fmt(l.get("change_pct")), _fmt(l.get("volume_change_pct")),
                     P(_word("match", l["match"], lang) + t("punct.colon", lang) + _said(l, "match_how", lang))])
    return rows


def write_report(case_dir: str, lang: str = "en", out: str | None = None) -> str:
    case = Case(case_dir)
    d = case.data
    out = out or os.path.join(case_dir, "report.pdf")
    fonts, no_font = _fonts(lang), None
    if fonts is None:   # no font on this machine has this language's letters: the report is written in English and says so
        no_font, lang, fonts = t("lang.name", lang), "en", ("Helvetica", "Helvetica-Bold")
    regular, bold = fonts
    T = lambda key, **a: say({"k": key, "a": a}, lang)
    cjk = {"wordWrap": "CJK"} if strings(lang).get("lang.script") == "han" else {}
    ss = getSampleStyleSheet()
    body = ParagraphStyle("body", parent=ss["BodyText"], fontName=regular, **cjk)
    title = ParagraphStyle("title", parent=ss["Title"], fontName=bold, **cjk)
    head = ParagraphStyle("head", parent=ss["Heading3"], fontName=bold, **cjk)
    small = ParagraphStyle("small", parent=body, fontSize=8, leading=10)
    warn = ParagraphStyle("warn", parent=body, fontSize=9, leading=11, textColor=colors.HexColor("#8a1c1c"), borderColor=colors.HexColor("#8a1c1c"),
                          borderWidth=0.8, borderPadding=4)
    big = ParagraphStyle("big", parent=title, fontSize=18, alignment=0)
    han = strings(lang).get("lang.script") == "han"   # the Chinese font has no Latin letters or digits: those are set in Helvetica
    mix = (lambda x: _mixed(x, "Helvetica")) if han and regular != "Helvetica" else str
    Para = lambda text, style: Paragraph(mix(text), style)
    GRID = TableStyle(GRID_BASE + [("FONTNAME", (0, 0), (-1, -1), "Helvetica" if han else regular)])   # bare cells hold numbers and names only; words are paragraphs
    P = lambda s: Para(str(s), small)
    fit = (lambda rows, widths, give: widths) if han else (lambda rows, widths, give: _fit(rows, widths, give, regular))   # Chinese breaks between any two characters
    H = lambda key: Para(t(key, lang), head)
    cap1 = lambda x: x[:1].upper() + x[1:]
    stop = lambda x: cap1(x) + ("" if x[-1:] in ".?!\u3002\uff1f\uff01" else t("punct.period", lang))
    el = [Para(f"{t('report.title', lang)} - {t('report.draft', lang)}", title),
          Para(T("report.case_line", label=d["meta"].get("label") or d["case_id"], id=d["case_id"], when=d.get("updated", d["created"])), small),
          Spacer(1, 3 * mm), Para(t("report.disclaimer", lang), warn), Spacer(1, 3 * mm)]
    if no_font:
        el += [Para(f"This report is in English: no font with the letters of {no_font} was found on this machine (see report_font in the README).", small), Spacer(1, 2 * mm)]

    el.append(H("report.scans"))
    rows = [[""] + [P(t(k, lang)) for k in ("report.scan.format", "report.scan.size", "report.scan.voxel", "report.scan.thickness", "report.scan.date")]]
    for k in ("baseline", "followup"):
        s = d["scans"][k]
        src = t("report.scan.thick_missing" if "not in the file" in s["slice_thickness_source"] else "report.scan.thick_file", lang)
        rows.append([P(t(f"ui.{k}", lang)), s["format"], " x ".join(map(str, s["size"])), " x ".join(f"{v:.2f}" for v in s["spacing_mm"]),
                     P(f"{s['slice_thickness_mm']:g} ({src})"), s["meta"].get("StudyDate", "-")])
    el.append(Table(rows, style=GRID, colWidths=fit(rows, [24 * mm, 16 * mm, 32 * mm, 34 * mm, 50 * mm, 22 * mm], 4)))

    el.append(H("report.compat"))
    rows = [[P(t(k, lang)) for k in ("report.compat.check", "report.compat.result", "report.compat.detail")]]
    rows += [[P(_said(c, "item", lang)), P(t("report.level." + c["level"], lang)),
              P(_said(c, "text", lang) + (t("punct.period", lang) + t("punct.gap", lang) + stop(_said(c, "why", lang)) if c.get("why") else ""))] for c in d["compatibility"]]
    tb = Table(rows, style=GRID, colWidths=fit(rows, [38 * mm, 22 * mm, 118 * mm], 2))
    for i, c in enumerate(d["compatibility"], start=1):
        if c["level"] == "warning":
            tb.setStyle(TableStyle([("BACKGROUND", (1, i), (1, i), colors.HexColor("#f6c6c6"))]))
        elif c["level"] == "note":
            tb.setStyle(TableStyle([("BACKGROUND", (1, i), (1, i), colors.HexColor("#fbeeb8"))]))
    el.append(tb)

    targets = [l for l in d["lesions"] if l.get("target")]
    widths = [13 * mm, 21 * mm, 17 * mm, 23 * mm, 17 * mm, 23 * mm, 15 * mm, 17 * mm, 34 * mm]
    el.append(H("report.targets"))
    tg = d["targets"]
    el.append(Para(t("report.confirmed", lang, who=tg["confirmed_by"], when=tg["confirmed_at"]) if tg.get("confirmed") else t("report.not_confirmed", lang),
                        small if tg.get("confirmed") else warn))
    el.append(Spacer(1, 2 * mm))
    if targets:
        rows = _lesion_rows(targets, lang, P)
        el.append(Table(rows, style=GRID, colWidths=fit(rows, widths, 8), repeatRows=1))
        if _hand_note(targets, lang):
            el.append(Para(_hand_note(targets, lang), small))
    for p in tg.get("problems_m") or tg.get("problems", []):
        el.append(Para(T("report.check", what=say(p, lang)), warn))
    r = d["response_preview"]
    el.append(H("report.sum"))
    el.append(Table([[P(t(k, lang)) for k in ("col.baseline", "col.followup", "report.sum.nadir", "report.sum.vs_baseline", "report.sum.vs_nadir", "report.sum.targets", "report.sum.unmeasured")],
                     [_fmt(r.get("baseline_sum_mm")), _fmt(r.get("followup_sum_mm")), _fmt(r.get("nadir_sum_mm")), _fmt(r.get("change_vs_baseline_pct")),
                      _fmt(r.get("change_vs_nadir_pct")), r.get("n_targets", 0), r.get("n_unmeasured", 0)]], style=GRID))
    el.append(H("report.category"))
    cat = r.get("category")
    el.append(Para((f"{cat} - {t('cat.' + cat, lang)}" if cat else "-") + ("" if tg.get("confirmed") else f" &nbsp;({t('ui.not_confirmed', lang)})"), big))
    el.append(Para(T("report.why", reason=stop(_said(r, "reason", lang) or "-")) + t("punct.gap", lang) + t("report.rules", lang), small))

    if targets:
        el.append(PageBreak())
        el.append(H("report.images"))
        for l in targets:
            cells = []
            for k in ("baseline", "followup"):
                side = l.get(k)
                if side and side.get("parts"):
                    axis = recist_axis(l)
                    part = max(side["parts"], key=lambda p: (part_axis(p, axis) or part_axis(p, "long") or {"mm": 0})["mm"])
                    cells.append(_img(lesion_crop(case, k, part, "lung" if "lung" in l["organ"] else "soft", axis=axis), 62))
                else:
                    cells.append(P(_fu_cell(l, lang) if k == "followup" else "-"))
            fu = l.get("followup") or {}
            cap = P(f"<b>{l['id']}</b> {_word('organ', l['organ'], lang)}, {_type(l, lang)}<br/>{T('report.cap.baseline', mm=_fmt(l.get('baseline_mm')) + (HAND if l.get('baseline_by_hand') else ''))}<br/>"
                    + (T("report.cap.followup", mm=_fu_cell(l, lang)) if fu.get("status") == "measured" else f"{t('ui.followup', lang)}{t('punct.colon', lang)}{_fu_cell(l, lang)}")
                    + f"<br/>{T('report.cap.change', pct=_fmt(l.get('change_pct')))}<br/><font color='#c81ea0'>{t('axis.long', lang)}</font><br/>"
                    f"<font color='#2a8a2a'>{t('axis.short', lang)}</font>" + (f"<br/>{HAND.strip()} {t('report.by_hand', lang)}" if l.get('baseline_by_hand') or l.get('followup_by_hand') else ""))
            el.append(Table([[cap, cells[0], cells[1]]], colWidths=[42 * mm, 66 * mm, 66 * mm], style=TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")])))
            el.append(Spacer(1, 2 * mm))

    el.append(PageBreak())
    news = [l for l in d["lesions"] if l["id"] in d["new_lesion_candidates"]]
    el.append(H("report.new"))
    el.append(Para(t("report.new_note", lang), small))
    if news:
        news = [l for l in news if l.get("followup") and l["followup"].get("parts")]
        size = lambda l: l["followup"]["long_mm"] if l["followup"]["long_mm"] is not None else (l["followup"]["short_mm"] or 0)
        mark = lambda l: HAND if l["followup"].get("by_hand") else ""
        news.sort(key=lambda l: -size(l))
        rows = [[P(t(k, lang)) for k in ("col.id", "col.organ", "report.new.long", "report.new.volume", "report.new.slice")]]
        rows += [[l["id"], P(_word("organ", l["organ"], lang)), _fmt(l["followup"]["long_mm"]) + mark(l), _fmt(l["followup"]["volume_mm3"], 0), l["followup"]["parts"][0]["slice"] + 1] for l in news[:20]]
        el.append(Table(rows, style=GRID, repeatRows=1))
        if any(mark(l) for l in news[:20]):
            el.append(Para(f"{HAND.strip()} {t('report.by_hand', lang)}{t('punct.period', lang)}", small))
        if len(news) > 20:
            el.append(P(T("report.new.more", n=len(news) - 20)))
        pics = [_img(lesion_crop(case, "followup", l["followup"]["parts"][0], "lung" if "lung" in l["organ"] else "soft", px=260, axis=recist_axis(l)), 42) for l in news[:4]]
        el.append(Spacer(1, 2 * mm))
        el.append(Table([pics, [P(l["id"]) for l in news[:4]]]))
    else:
        el.append(P(t("report.new_none", lang)))

    others = [l for l in d["lesions"] if not l.get("target") and l["id"] not in d["new_lesion_candidates"]]
    el.append(H("report.others"))
    el.append(P(T("report.others.count", n=len(others), counts=t("punct.comma", lang).join(T("job.count", n=v, what=_word("match", k, lang)) for k, v in d["counts"].items() if v))))
    if others:
        rows = _lesion_rows(others[:25], lang, P)
        el.append(Table(rows, style=GRID, colWidths=fit(rows, widths, 8), repeatRows=1))
        if len(others) > 25:
            el.append(P(T("report.more", n=len(others) - 25)))
    # from the outlines as they are now: the physician may have changed them since lesions were last matched
    s = _subtraction_summary(case, save=False)
    el.append(H("report.subtraction"))
    if s is None:
        el.append(P(t("report.sub.none", lang)))
    elif not (s["baseline_only_mm3"] or s["both_mm3"] or s["followup_only_mm3"]):
        el.append(P(T("report.sub.no_outlines", file=s["image"])))
    else:
        files = [s["image"]] + ([s["mask"]] if os.path.exists(case.path("mask_change.nii.gz")) else [])
        el.append(P(T("report.sub.volumes", b=f"{s['baseline_only_mm3'] / 1000:.1f}", both=f"{s['both_mm3'] / 1000:.1f}", f=f"{s['followup_only_mm3'] / 1000:.1f}", files="; ".join(files))))
    el.append(H("report.models"))
    if d["models"]:
        el.append(Table([[P(t(k, lang)) for k in ("report.model.name", "report.model.license", "report.model.note")]]
                        + [[P(_word("model.name", m["id"], lang) if m.get("id") and f"model.name.{m['id']}" in strings(lang) else m["name"]), P(m["license"]),
                            P(_word("model.note", m["id"], lang) if m.get("id") and f"model.note.{m['id']}" in strings(lang) else m["note"])] for m in d["models"]],
                        style=GRID, colWidths=[50 * mm, 45 * mm, 83 * mm]))
    else:
        el.append(P(t("report.model.none_hand" if not any(l[k] and l[k].get("labels") for l in d["lesions"] for k in ("baseline", "followup")) else "report.model.none_given", lang)))
    el.append(KeepTogether([H("report.limits"), P(t("report.limits_text", lang)), Spacer(1, 8 * mm), Para(t("report.signature", lang), body)]))

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFillColor(colors.grey)
        x, line = 15 * mm, f"{t('app.draft_banner', lang)}  |  {d['case_id']}  |  {T('report.page', n=doc.page)}"
        for is_latin, run in (_runs(line) if han else [(False, line)]):
            font = "Helvetica" if is_latin else regular
            canvas.setFont(font, 7)
            canvas.drawString(x, 8 * mm, run)
            x += canvas.stringWidth(run, font, 7)
        canvas.restoreState()

    SimpleDocTemplate(out, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=14 * mm, bottomMargin=14 * mm,
                      title=f"{t('report.title', lang)} - {d['case_id']}").build(el, onFirstPage=footer, onLaterPages=footer)
    return out
