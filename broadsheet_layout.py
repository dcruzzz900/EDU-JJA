"""Broadsheet on A3 (or larger) landscape: DATA PROVIDER, PAGINATION PLANNER and the ReportLab drawing of the planned pages.

database -> Result Engine (build_broadsheet_data) -> prepare() -> plan() -> verify() -> page renderer -> print / PDF

Layout only.  Nothing here queries the database, calculates a mark, or changes the order of students or subjects: prepare()
turns the engine's finished rows into an immutable set of strings keyed by student and subject IDs, and plan() only
decides which of them go on which page.  Both renderers (templates/broadsheet_print.html for Print and browser-made PDF,
draw_pdf() when no browser is available) draw the same planned pages with the same millimetre sizes and line breaks.
"""
from __future__ import annotations

import hashlib
import io
import os
from dataclasses import dataclass

from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas as pdfcanvas

MARGIN = 8.0
FOOTER_H = 6.0
PT = 0.3528                                                                 # millimetres per point
# Landscape (width, height) in mm, smallest first. All subjects go across ONE sheet: text shrinks first, then the paper grows.
PAPERS = (("A3", 420.0, 297.0), ("A2", 594.0, 420.0), ("A1", 841.0, 594.0), ("A0", 1189.0, 841.0))
MIN_SCALE = 0.66                                                            # 9 pt x 0.66 = about 6 pt, the smallest we print


class LayoutError(Exception):
    """A broadsheet that cannot be laid out completely. The text is shown to the person; nothing partial is produced."""


@dataclass(frozen=True)
class Group:
    """An indivisible set of columns: one subject (CA1, CA2, [CA3,] Exam, Total) or the summary at the end."""
    key: object                 # subject id, or "summary"
    title: str
    heads: tuple
    widths: tuple
    title_lines: tuple = ()

    @property
    def width(self):
        return sum(self.widths)


@dataclass(frozen=True)
class Student:
    id: int
    number: int                 # serial number across the whole broadsheet
    admission: str
    name: str
    cells: tuple                # ((group key, (values...)), ...) in subject order, summary last


def text_mm(text, size, bold=False):
    return stringWidth(str(text), "Helvetica-Bold" if bold else "Helvetica", size) * PT * 1.03


def use_direct_pdf() -> bool:
    """Draw with ReportLab instead of a browser: PDF_CLASS_ENGINE=simple, or (on "auto") an instance under 900 MB."""
    engine = (os.environ.get("PDF_CLASS_ENGINE") or "auto").strip().lower()
    if engine != "auto":
        return engine == "simple"
    for path in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            with open(path) as fh:
                raw = fh.read().strip()
        except OSError:
            continue
        return raw.isdigit() and int(raw) < 900 * 1024 * 1024
    return False


def wrap(text, width, size, bold=False):
    """Explicit line breaks, so the browser and the PDF break a long name or subject in exactly the same place."""
    lines, line = [], ""
    for word in str(text).split() or [""]:
        trial = f"{line} {word}".strip()
        if text_mm(trial, size, bold) <= width:
            line = trial
            continue
        if line:
            lines.append(line)
        while len(word) > 1 and text_mm(word, size, bold) > width:          # a single word wider than the column
            cut = len(word)
            while cut > 1 and text_mm(word[:cut], size, bold) > width:
                cut -= 1
            lines.append(word[:cut])
            word = word[cut:]
        line = word
    return tuple(lines + [line])


def _shown(value):
    return "-" if value is None or value == "" else str(value)


def prepare(*, rs, class_row, term, subjects, rows, student_name, use_ca3):
    """The one read-only dataset for an export: strings only, in the engine's order, keyed by IDs."""
    if not term or not term["name"] or not term["session_name"]:
        raise LayoutError("The academic session or term is missing, so the broadsheet cannot be headed correctly.")
    if not rows:
        raise LayoutError("There are no students in this class to print.")
    subject_ids = [s["id"] for s in subjects]
    if len(set(subject_ids)) != len(subject_ids) or any(i is None for i in subject_ids):
        raise LayoutError("The class's subject list is inconsistent (a subject is missing or listed twice).")
    heads = ("1st CA", "2nd CA") + (("3rd CA",) if use_ca3 else ()) + ("Exam", "Total")          # the broadsheet's own labels
    students, seen = [], set()
    for number, row in enumerate(rows, 1):
        student = row["student"]
        sid = student["id"]
        if sid is None or sid in seen:
            raise LayoutError("A student record is invalid or listed twice, so the broadsheet was not produced.")
        seen.add(sid)
        cells = []
        for subject_id in subject_ids:
            mark = row["scores"].get(subject_id)
            if mark is None:
                raise LayoutError("The score data is incomplete for one or more students. Please reload and try again.")
            total = _shown(mark["total"]) + (f" ({mark['grade']})" if mark["grade"] != "-" else "")
            values = (_shown(mark["ca1"]), _shown(mark["ca2"])) + ((_shown(mark["ca3"]),) if use_ca3 else ()) + (_shown(mark["exam"]), total)
            cells.append((subject_id, values))
        cells.append(("summary", (_shown(row["total"]), _shown(row["average"]), _shown(row.get("position")))))
        students.append(Student(sid, number, _shown(student["admission_no"]), student_name(student), tuple(cells)))
    names = [(s["id"], s["name"], heads) for s in subjects] + [("summary", "Overall", ("Total", "Average", "Position"))]
    category = class_row["category"] if "category" in class_row.keys() else None
    arm = class_row["arm"] if "arm" in class_row.keys() else None
    class_label = class_row["name"] + (f" {arm}" if arm and arm.lower() not in class_row["name"].lower() else "") + (f" ({category})" if category else "")
    header = {"school": rs.get("school_name") or "", "motto": rs.get("tagline") or "", "contact": rs.get("contact") or "",
              "title": "BROADSHEET", "line": f"{term['session_name']}  ·  {term['name']}  ·  Class: {class_label}"}
    return {"header": header, "students": tuple(students), "subjects": tuple(names), "class": class_label,
            "session": term["session_name"], "term": term["name"], "accent": rs.get("accent") or "#0b2a6f"}


def plan(data, scale=1.0):
    """The smallest paper that takes every subject side by side at a readable size. Deterministic for the same data and scale."""
    wanted = max(0.85, min(1.3, float(scale or 1.0)))
    steps = [wanted]
    while steps[-1] > MIN_SCALE:
        steps.append(max(MIN_SCALE, round(steps[-1] - 0.02, 2)))
    for paper in PAPERS:
        for k in steps:
            try:
                layout = _plan_on(data, k, *paper)
            except LayoutError:
                continue
            if layout["meta"]["horizontal_pages"] == 1:
                return layout
    return _plan_on(data, MIN_SCALE, *PAPERS[-1])          # more subjects than even A0 holds: split, never drop any


def _plan_on(data, k, paper, page_w, page_h):
    """Which students and which subject groups go on each page of this paper at this text scale."""
    content_w, content_h = page_w - 2 * MARGIN, page_h - 2 * MARGIN - 1.0
    size, line_h = 9.0 * k, 3.9 * k
    students = data["students"]
    adm_w = min(34 * k, max(20 * k, max(text_mm(s.admission, size) for s in students) + 3))
    fixed = (("S/N", 10 * k), ("Adm. No.", adm_w), ("Student Name", 58 * k))
    room = content_w - sum(w for _h, w in fixed)
    groups = []
    for position, (key, title, heads) in enumerate(data["subjects"]):
        widths = []
        for i, head in enumerate(heads):
            longest = max(text_mm(s.cells[position][1][i], size, True) for s in students)
            widths.append(max(longest + 1.4, text_mm(head, size, True) + 1.4, (10.5 if key != "summary" else 15) * k))
        group = Group(key, title, tuple(heads), tuple(widths))
        if group.width > room:
            raise LayoutError(f"The columns for {title} are too wide to fit on an {paper} page.")
        groups.append(Group(key, title, group.heads, group.widths, wrap(title, group.width - 2, size, True)))
    across, current, used = [], [], 0.0
    for group in groups:
        if current and used + group.width > room + 0.01:
            across.append(tuple(current))
            current, used = [], 0.0
        current.append(group)
        used += group.width
    across.append(tuple(current))

    contact_lines = wrap(data["header"]["contact"], content_w - 60, 9 * k) if data["header"]["contact"] else ()
    header_h = (25 + 4 * len(contact_lines) + (4 if data["header"]["motto"] else 0)) * k
    title_h = max(len(g.title_lines) for g in groups) * line_h + 2.2
    sub_h = 6.0 * k
    body_h = content_h - header_h - title_h - sub_h - FOOTER_H
    down, block, filled = [], [], 0.0
    for s in students:
        name_lines, adm_lines = wrap(s.name, fixed[2][1] - 2, size), wrap(s.admission, adm_w - 2, size)
        height = max(6.2 * k, max(len(name_lines), len(adm_lines)) * line_h + 1.6)
        if height > body_h:
            raise LayoutError(f"There is not enough space on an {paper} page for one student's row.")
        if block and filled + height > body_h:
            down.append(tuple(block))
            block, filled = [], 0.0
        block.append({"student": s, "name": name_lines, "admission": adm_lines, "height": round(height, 3)})
        filled += height
    down.append(tuple(block))

    total = len(down) * len(across)
    pages = []
    for v, block in enumerate(down, 1):                       # reading order: a group of students across all subjects, then the next
        for h, section in enumerate(across, 1):
            pages.append({"number": len(pages) + 1, "v": v, "h": h, "groups": section, "rows": block,
                          "footer": f"Page {len(pages) + 1} of {total}  ·  Students {block[0]['student'].number}-{block[-1]['student'].number} of {len(students)}"
                                    f"{f'  ·  Subject section {h} of {len(across)}' if len(across) > 1 else ''}"})
    fingerprint = hashlib.sha256(repr((data["header"], students, data["subjects"], k)).encode("utf-8")).hexdigest()[:12]
    meta = {"document_id": fingerprint, "session": data["session"], "term": data["term"], "class": data["class"], "paper": paper, "page_w": page_w, "page_h": page_h,
            "orientation": "landscape", "horizontal_pages": len(across), "vertical_pages": len(down), "total_pages": total}
    layout = {"pages": pages, "fixed": fixed, "size": round(size, 2), "line_h": round(line_h, 3), "header_h": round(header_h, 3),
              "title_h": round(title_h, 3), "sub_h": round(sub_h, 3), "scale": k, "contact_lines": contact_lines, "meta": meta}
    verify(data, layout)
    return layout


def verify(data, layout):
    """Every student and subject exactly once across the pages, in the original order. Otherwise nothing is produced."""
    pages, across = layout["pages"], layout["meta"]["horizontal_pages"]
    students = [r["student"].id for p in pages if p["h"] == 1 for r in p["rows"]]
    subjects = [g.key for p in pages if p["v"] == 1 for g in p["groups"]]
    same = all([r["student"].id for r in p["rows"]] == [r["student"].id for r in pages[(p["v"] - 1) * across]["rows"]] for p in pages)
    if students != [s.id for s in data["students"]] or subjects != [s[0] for s in data["subjects"]] or not same:
        raise LayoutError("The pages did not add up to the whole broadsheet, so it was not produced.")


def cell_values(row, group):
    return dict(row["student"].cells)[group.key]


def draw_pdf(data, layout, logo_path=None):
    """The same planned pages drawn with ReportLab (used when no browser is available to print the HTML pages)."""
    out = io.BytesIO()
    page_w, page_h = layout["meta"]["page_w"], layout["meta"]["page_h"]
    content_w = page_w - 2 * MARGIN
    c = pdfcanvas.Canvas(out, pagesize=(page_w * mm, page_h * mm), invariant=1)
    c.setTitle(f"Broadsheet - {data['class']} - {data['session']} {data['term']}")
    accent = colors.HexColor(data["accent"])
    size, line_h, k = layout["size"], layout["line_h"], layout["scale"]
    y_of = lambda top: (page_h - MARGIN - top) * mm

    def centred(text, top, points, bold=False, colour=colors.black):
        c.setFillColor(colour)
        c.setFont("Helvetica-Bold" if bold else "Helvetica", points)
        c.drawCentredString(page_w / 2 * mm, y_of(top), text)

    def box(x, top, w, h, lines, bold=False, align="center", fill=None, colour=colors.black):
        c.setStrokeColor(colors.HexColor("#777777"))
        c.setLineWidth(0.4)
        if fill is not None:
            c.setFillColor(fill)
        c.rect((MARGIN + x) * mm, y_of(top + h), w * mm, h * mm, stroke=1, fill=1 if fill is not None else 0)
        c.setFillColor(colour)
        c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        first = top + (h - len(lines) * line_h) / 2 + line_h * 0.78
        for i, line in enumerate(lines):
            if align == "left":
                c.drawString((MARGIN + x + 1) * mm, y_of(first + i * line_h), line)
            else:
                c.drawCentredString((MARGIN + x + w / 2) * mm, y_of(first + i * line_h), line)

    for page in layout["pages"]:
        head = data["header"]
        if logo_path:
            try:
                c.drawImage(logo_path, MARGIN * mm, y_of(22 * k), 22 * k * mm, 22 * k * mm, preserveAspectRatio=True, mask="auto")
            except Exception:
                pass                                            # an unreadable logo must not lose the marks
        top = 6 * k
        centred(head["school"], top, 17 * k, True, accent)
        if head["motto"]:
            top += 5 * k
            centred(head["motto"], top, 10 * k)
        for line in layout["contact_lines"]:
            top += 4 * k
            centred(line, top, 9 * k)
        top += 7 * k
        centred(head["title"], top, 13 * k, True, accent)
        top += 5.5 * k
        centred(head["line"], top, 10 * k, True)

        table_w = sum(w for _h, w in layout["fixed"]) + sum(g.width for g in page["groups"])
        x0, y = (content_w - table_w) / 2, layout["header_h"]
        x = x0
        for title, w in layout["fixed"]:
            box(x, y, w, layout["title_h"] + layout["sub_h"], [title], True, fill=accent, colour=colors.white)
            x += w
        for g in page["groups"]:
            box(x, y, g.width, layout["title_h"], list(g.title_lines), True, fill=accent, colour=colors.white)
            sx = x
            for label, w in zip(g.heads, g.widths):
                box(sx, y + layout["title_h"], w, layout["sub_h"], [label], True, fill=accent, colour=colors.white)
                sx += w
            x += g.width
        y += layout["title_h"] + layout["sub_h"]
        for row in page["rows"]:
            s, h = row["student"], row["height"]
            widths = [w for _h, w in layout["fixed"]]
            box(x0, y, widths[0], h, [str(s.number)])
            box(x0 + widths[0], y, widths[1], h, list(row["admission"]), align="left")
            box(x0 + widths[0] + widths[1], y, widths[2], h, list(row["name"]), align="left")
            x = x0 + sum(widths)
            for g in page["groups"]:
                for i, (value, w) in enumerate(zip(cell_values(row, g), g.widths)):
                    box(x, y, w, h, [value], bold=g.heads[i] == "Total")
                    x += w
            y += h
        c.setFont("Helvetica", 8)
        c.setFillColor(colors.HexColor("#444444"))
        c.drawRightString((page_w - MARGIN) * mm, (MARGIN + 1.5) * mm, page["footer"])
        c.showPage()
    c.save()
    out.seek(0)
    return out
