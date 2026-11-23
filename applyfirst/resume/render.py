"""HTML for a one-page resume, and HTML to PDF through a headless Chrome, Edge or Chromium.

The design is deliberately plain: one column, real text, standard headings on their own line,
no tables, no images, no icons, no text boxes. That is what applicant tracking systems parse.
"""
from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HEADINGS = {
    "experience": "Experience", "projects": "Projects", "education": "Education",
    "skills": "Technical Skills", "other": "Activities and Other",
}

CSS = """
  @page { size: Letter; margin: 0.5in 0.6in; }
  * { box-sizing: border-box; }
  body { font-family: "Calibri","Carlito",Arial,"Liberation Sans","Helvetica Neue",sans-serif;
         font-size: 10pt; line-height: 1.22; color:#000; margin:0;
         font-variant-ligatures: none; -webkit-print-color-adjust: exact; }
  h1 { font-size: 19pt; letter-spacing:.02em; margin:0 0 2pt 0; font-weight:700; }
  .contact { font-size: 9.2pt; margin: 0 0 6pt 0; }
  h2 { font-size: 10pt; font-weight:700; letter-spacing:.06em; text-transform:uppercase;
       margin: 7pt 0 2pt 0; padding-bottom:1pt; border-bottom:1px solid #000; }
  h3 { font-size: 10pt; font-weight:700; margin: 4.5pt 0 0 0; display:flex;
       justify-content:space-between; gap: 8pt; }
  h3 .d { font-weight:400; font-style:italic; white-space:nowrap; }
  .sub { font-size: 9.2pt; font-style:italic; margin:0 0 2pt 0; }
  ul { margin: 2pt 0 0 0; padding-left: 15pt; }
  li { margin: 0 0 1pt 0; }
  p { margin: 0 0 2pt 0; }
  a { color:#000; text-decoration:none; }
  .letter { font-size: 11pt; line-height: 1.35; }
  .letter p { margin: 0 0 9pt 0; }
"""


def esc(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _link_text(url: str) -> str:
    return re.sub(r"^https?://(www\.)?", "", url or "").rstrip("/")


def contact_parts(profile: dict) -> list[tuple[str, str]]:
    """[(text, href or '')] in the order they print."""
    loc = profile.get("location") or {}
    place = ", ".join(x for x in (loc.get("city"), loc.get("region")) if x)
    links = profile.get("links") or {}
    parts = [(place, ""), (profile.get("phone", ""), ""),
             (profile.get("email", ""), f"mailto:{profile.get('email')}" if profile.get("email") else "")]
    for key in ("linkedin", "github", "portfolio"):
        u = links.get(key) or ""
        if u:
            parts.append((_link_text(u), u if u.startswith("http") else f"https://{u}"))
    return [(t, h) for t, h in parts if t]


def full_name(profile: dict) -> str:
    n = profile.get("name") or {}
    first = n.get("preferred") or n.get("first") or ""
    return " ".join(x for x in (first, n.get("last") or "") if x).strip()


def profile_education(profile: dict) -> list[dict]:
    """Education from the profile, as entries, used only when the bank holds none."""
    out = []
    for i, e in enumerate(profile.get("education") or []):
        dates = " - ".join(x for x in (e.get("start", ""), "Present" if e.get("current") and not e.get("end")
                                       else e.get("end", "")) if x)
        degree = ", ".join(x for x in (e.get("degree", ""), e.get("field", "")) if x)
        if not (e.get("school") or degree):
            continue
        out.append({"id": f"P{i + 1}", "section": "education", "title": degree, "org": e.get("school", ""),
                    "dates": dates, "tags": [], "bullets": [], "selected": [], "relevance": 0,
                    "base_rank": i, "pinned": True})
    return out


def heading_parts(entry: dict, style: str = "classic") -> tuple[str, str, str, str]:
    """(left, sub, dates, link-free) pieces of an entry's heading line.

    Education leads with the school and puts the degree under it; every other section leads with
    the role or project name followed by the organisation."""
    if style == "house":
        return house_heading_parts(entry)
    if entry["section"] == "education":
        return entry["org"] or entry["title"], entry["title"] if entry["org"] else "", entry["dates"], ""
    left = ", ".join(x for x in (entry["title"], entry["org"]) if x)
    return left, "", entry["dates"], ""


def structural_strings(profile: dict, chosen: list[dict], skills: list[tuple[str, list[str]]],
                       style: str = "classic") -> list[str]:
    """Every non-bullet string the template may print: headings, contact line, entry headings,
    skill terms. Provenance tells a CLAIM (a bullet) from STRUCTURE with this list."""
    if style == "house":
        return house_structural_strings(profile, chosen, skills)
    out = [full_name(profile)] + [t for t, _ in contact_parts(profile)] + list(HEADINGS.values())
    out += [profile.get("phone", ""), profile.get("email", "")]
    for e in chosen:
        out += [e["title"], e["org"], e["dates"]] + list(heading_parts(e)[:3])
    for label, items in skills:
        out += [label] + items
    return [s for s in out if s and len(s.strip()) > 1]


def render_html(profile: dict, chosen: list[dict], skills: list[tuple[str, list[str]]],
                education_first: bool = False, style: str = "classic") -> str:
    if style == "house":
        return render_house_html(profile, chosen, skills)
    name = full_name(profile) or "Resume"
    out = ["<!doctype html>", '<html lang="en">', "<head>", '<meta charset="utf-8">',
           f"<title>{esc(name)} - Resume</title>", f"<style>{CSS}</style>", "</head>", "<body>",
           f"<h1>{esc(name)}</h1>"]
    bits = []
    for text, href in contact_parts(profile):
        bits.append(f'<a href="{esc(href)}">{esc(text)}</a>' if href else esc(text))
    if bits:
        out.append('<p class="contact">' + " &nbsp;|&nbsp; ".join(bits) + "</p>")

    def emit(section: str) -> None:
        members = [p for p in chosen if p["section"] == section]
        if not members:
            return
        out.append(f"<h2>{HEADINGS[section]}</h2>")
        for e in members:
            left, sub, dates, _ = heading_parts(e)
            d = f'<span class="d">{esc(dates)}</span>' if dates else ""
            if left or d:
                out.append(f"<h3><span>{esc(left)}</span>{d}</h3>")
            if sub:
                out.append(f'<p class="sub">{esc(sub)}</p>')
            if e["selected"]:
                out.append("<ul>")
                out.extend(f"  <li>{esc(b['text'])}</li>" for b in e["selected"])
                out.append("</ul>")

    def emit_skills() -> None:
        if not skills:
            return
        out.append(f"<h2>{HEADINGS['skills']}</h2>")
        for label, items in skills:
            out.append(f"<p><strong>{esc(label)}:</strong> {esc(', '.join(items))}</p>")

    order = (["education", "experience", "projects"] if education_first
             else ["experience", "projects", "education"])
    for s in order:
        emit(s)
    emit_skills()
    emit("other")
    out += ["</body>", "</html>"]
    return "\n".join(out)


# --------------------------------------------------------------------------- house style
# apply.resume_style = "house": centred name over a contact line of links, title-case headings
# over a navy rule, organisation + location on one row and role + dates on the next, Garamond.
# Experience, Projects, Skills & Awards, Education. The classic style above stays the default.

STYLES = ("classic", "house")
HOUSE_HEADINGS = {
    "experience": "Experience", "projects": "Projects", "education": "Education",
    "skills": "Skills & Awards", "other": "Awards",
}
HOUSE_ORDER = ["experience", "projects", "skills", "education"]
SKILL_GROUP_ORDER = ["languages", "frameworks & tools", "concepts"]

CSS_HOUSE = """
  :root { --navy: #1f2a68; }
  @page { size: Letter; margin: 0.45in 0.6in 0.4in 0.6in; }
  * { margin: 0; padding: 0; box-sizing: border-box; }
  html { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
  body { font-family: "EB Garamond", Garamond, "Adobe Garamond Pro", Georgia, serif; font-size: 13px;
         line-height: 1.2; color: #000; background: #fff; font-variant-ligatures: none;
         font-kerning: none; font-feature-settings: "liga" 0, "clig" 0, "dlig" 0, "kern" 0; }
  .hdr { text-align: center; margin-bottom: 12px; }
  h1 { font-size: 30px; font-weight: 700; line-height: 1.1; margin-bottom: 3px; }
  .contact { font-size: 13.4px; }
  .contact a { color: #000; text-decoration: underline; }
  section { margin-top: 8px; }
  h2 { font-size: 18px; font-weight: 400; border-bottom: 1.3px solid var(--navy);
       padding-bottom: 2px; margin-bottom: 5px; }
  .entry { margin-bottom: 5px; break-inside: avoid; }
  .row { display: flex; justify-content: space-between; align-items: baseline; gap: 12px; }
  .org { font-weight: 700; font-size: 14.2px; }
  .loc { font-size: 13.4px; white-space: nowrap; }
  .role { font-style: italic; }
  .dates { font-style: italic; font-weight: 700; white-space: nowrap; padding-right: 3px; }
  .pname { font-weight: 700; font-size: 13.8px; }
  ul { margin: 2px 0 0 0; padding-left: 38px; }
  li { margin-bottom: 1.5px; padding-left: 2px; }
  .skill { margin-bottom: 1.5px; }
  h2, .row, .pname { break-after: avoid; }
  a { color: #000; }
  .letter { font-size: 15px; line-height: 1.35; }
  .letter p { margin: 0 0 10px 0; }
"""


def location(entry: dict) -> str:
    """The place printed at the right of an entry, from a `loc:` tag. Empty when untagged."""
    for t in entry.get("tags") or []:
        if t.lower().startswith("loc:"):
            return t[4:].strip()
    return ""


def resume_contact(profile: dict) -> list[tuple[str, str]]:
    """[(text, href)] for the resume header: phone | email | LinkedIn | Github."""
    links = profile.get("links") or {}
    phone = re.sub(r"^\+1[\s-]*", "", profile.get("phone", "") or "")
    email = profile.get("email", "")
    parts = [(phone, ""), (email, f"mailto:{email}" if email else "")]
    for key, label in (("linkedin", "LinkedIn"), ("github", "Github"), ("portfolio", "Portfolio")):
        u = links.get(key) or ""
        if u:
            parts.append((label, u if u.startswith("http") else f"https://{u}"))
    return [(t, h) for t, h in parts if t]


def house_heading_parts(entry: dict) -> tuple[str, str, str, str]:
    """(top-left, bottom-left, dates, top-right) of an entry's heading rows.

    Experience and Education lead with the organisation (bold) and put the role or degree
    under it in italics; Projects print their name alone."""
    if entry["section"] == "projects":
        return entry["title"] or entry["org"], "", entry["dates"], ""
    top = entry["org"] or entry["title"]
    sub = entry["title"] if entry["org"] else ""
    return top, sub, entry["dates"], location(entry)


def _award_lines(chosen: list[dict]) -> list[str]:
    out = []
    for e in chosen:
        if e["section"] != "other":
            continue
        if e["selected"]:
            out += [b["text"] for b in e["selected"]]
        elif (e.get("text") or "").strip():
            out.append(e["text"].strip())
    return out


def skill_groups(skills: list[tuple[str, list[str]]]) -> list[tuple[str, list[str]]]:
    def key(item):
        label = item[0].lower()
        return SKILL_GROUP_ORDER.index(label) if label in SKILL_GROUP_ORDER else len(SKILL_GROUP_ORDER)
    return sorted(skills, key=key)


def house_structural_strings(profile: dict, chosen: list[dict], skills: list[tuple[str, list[str]]]) -> list[str]:
    """Every non-bullet string the template may print: headings, contact line, entry headings,
    skill terms. Provenance tells a CLAIM (a bullet) from STRUCTURE with this list."""
    out = [full_name(profile)] + [t for t, _ in resume_contact(profile)] + list(HOUSE_HEADINGS.values())
    out += [t for t, _ in contact_parts(profile)]
    out += [profile.get("phone", ""), profile.get("email", ""), "Awards", "Awards:"]
    for e in chosen:
        out += [e["title"], e["org"], e["dates"], location(e)] + list(house_heading_parts(e))
    for label, items in skills:
        out += [label, label + ":"] + items
    out += _award_lines(chosen)
    return [s for s in out if s and len(s.strip()) > 1]


def _bullet_html(text: str, labelled: bool) -> str:
    """Education bullets written 'Label: rest' print the label in bold."""
    m = re.match(r"^([A-Z][A-Za-z &/]{1,30}):\s+(.*)$", text) if labelled else None
    if m:
        return f"<li><b>{esc(m.group(1))}:</b> {esc(m.group(2))}</li>"
    return f"<li>{esc(text)}</li>"


def render_house_html(profile: dict, chosen: list[dict], skills: list[tuple[str, list[str]]],
                education_first: bool = False) -> str:
    """The house one-page resume: Experience, Projects, Skills & Awards, Education."""
    name = full_name(profile) or "Resume"
    out = ["<!doctype html>", '<html lang="en">', "<head>", '<meta charset="utf-8">',
           f"<title>{esc(name)} - Resume</title>", f"<style>{CSS_HOUSE}</style>", "</head>", "<body>",
           '<div class="hdr">', f"<h1>{esc(name)}</h1>"]
    bits = [f'<a href="{esc(h)}">{esc(t)}</a>' if h else f"<span>{esc(t)}</span>"
            for t, h in resume_contact(profile)]
    if bits:
        out.append('<div class="contact">' + " | ".join(bits) + "</div>")
    out.append("</div>")

    def row(left: str, right: str, lcls: str, rcls: str) -> str:
        return (f'<div class="row"><span class="{lcls}">{esc(left)}</span>'
                f'<span class="{rcls}">{esc(right)}</span></div>')

    def emit(section: str) -> None:
        members = [p for p in chosen if p["section"] == section]
        if not members:
            return
        out.append(f"<section><h2>{HOUSE_HEADINGS[section]}</h2>")
        for e in members:
            top, sub, dates, loc = house_heading_parts(e)
            out.append('<div class="entry">')
            if section == "projects":
                out.append(f'<div class="pname">{esc(top)}</div>')
            else:
                out.append(row(top, loc, "org", "loc"))
                if sub or dates:
                    out.append(row(sub, dates, "role", "dates"))
            if e["selected"]:
                out.append("<ul>")
                out.extend(_bullet_html(b["text"], section == "education") for b in e["selected"])
                out.append("</ul>")
            out.append("</div>")
        out.append("</section>")

    def emit_skills() -> None:
        awards = _award_lines(chosen)
        if not skills and not awards:
            return
        out.append(f"<section><h2>{HOUSE_HEADINGS['skills']}</h2>")
        for label, items in skill_groups(skills):
            out.append(f'<div class="skill"><b>{esc(label)}:</b> {esc(", ".join(items))}</div>')
        for a in awards:
            out.append(f'<div class="skill"><b>Awards:</b> {esc(a)}</div>')
        out.append("</section>")

    for s in HOUSE_ORDER:
        emit_skills() if s == "skills" else emit(s)
    out += ["</body>", "</html>"]
    return "\n".join(out)


def render_letter_html(profile: dict, header_lines: list[str], paragraphs: list[str]) -> str:
    name = full_name(profile) or "Cover letter"
    out = ["<!doctype html>", '<html lang="en">', "<head>", '<meta charset="utf-8">',
           f"<title>{esc(name)} - Cover Letter</title>", f"<style>{CSS}</style>", "</head>",
           '<body class="letter">', f"<h1>{esc(name)}</h1>"]
    bits = [esc(t) for t, _ in contact_parts(profile)]
    if bits:
        out.append('<p class="contact">' + " &nbsp;|&nbsp; ".join(bits) + "</p>")
    out.append("<p>&nbsp;</p>")
    for line in header_lines:
        out.append(f"<p>{esc(line)}</p>")
    for para in paragraphs:
        out.append(f"<p>{esc(para)}</p>")
    out += ["</body>", "</html>"]
    return "\n".join(out)


def estimate_lines(chosen: list[dict], skills: list[tuple[str, list[str]]]) -> float:
    """A rough count of printed lines, used to fit the page when no browser can measure it."""
    n = 4.0
    seen = set()
    for e in chosen:
        if e["section"] not in seen:
            seen.add(e["section"])
            n += 2
        n += 1.4 + (1 if e["section"] == "education" and e["title"] and e["org"] else 0)
        n += sum(max(1, math.ceil(len(b["text"]) / 100)) for b in e["selected"])
    if skills:
        n += 2 + len(skills)
    return n


PAGE_LINES = 58.0        # measured: a Letter page holds about 59 to 66 on this estimate


# --------------------------------------------------------------------------- browser


def browser_candidates() -> list[str]:
    env = os.environ.get("APPLYFIRST_BROWSER")
    out = [env] if env else []
    pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
    pf86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
    local = os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))
    out += [
        rf"{pf}\Google\Chrome\Application\chrome.exe",
        rf"{pf86}\Google\Chrome\Application\chrome.exe",
        rf"{local}\Google\Chrome\Application\chrome.exe",
        rf"{pf86}\Microsoft\Edge\Application\msedge.exe",
        rf"{pf}\Microsoft\Edge\Application\msedge.exe",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        str(Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    ]
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
                 "microsoft-edge", "microsoft-edge-stable", "chrome", "msedge"):
        w = shutil.which(name)
        if w:
            out.append(w)
    return out


def find_browser() -> str | None:
    for p in browser_candidates():
        if p and os.path.exists(p):
            return p
    return None


NO_BROWSER_NOTE = ("No Chrome, Edge or Chromium was found on this computer, so the resume was saved "
                   "as an HTML file instead of a PDF. Install Chrome or Edge (or set APPLYFIRST_BROWSER "
                   "to its path) to get a PDF.")


def render_pdf(html_path: str, pdf_path: str) -> tuple[bool, str]:
    browser = find_browser()
    if not browser:
        return False, NO_BROWSER_NOTE
    html_path, pdf_path = os.path.abspath(html_path), os.path.abspath(pdf_path)
    if os.path.exists(pdf_path):
        os.remove(pdf_path)
    url = Path(html_path).as_uri()
    # A throwaway profile: with the user's own Chrome already open, a headless launch on the
    # default profile hands off to that window and exits without printing anything.
    with tempfile.TemporaryDirectory(prefix="applyfirst-chrome-") as prof:
        cmd = [browser, "--headless", "--disable-gpu", "--no-pdf-header-footer", "--no-first-run",
               "--disable-extensions", f"--user-data-dir={prof}", f"--print-to-pdf={pdf_path}", url]
        if sys.platform.startswith("linux") and hasattr(os, "geteuid") and os.geteuid() == 0:
            cmd.insert(2, "--no-sandbox")
        try:
            subprocess.run(cmd, capture_output=True, timeout=120)
        except subprocess.TimeoutExpired:
            if not os.path.exists(pdf_path):
                return False, "The browser did not finish printing the PDF in time."
        except OSError as e:
            return False, f"Could not start the browser: {e}"
    if not os.path.exists(pdf_path):
        return False, "The browser ran but produced no PDF."
    return True, ""


def page_count(pdf_path: str) -> int:
    import pypdf
    return len(pypdf.PdfReader(pdf_path).pages)


def pdf_text(pdf_path: str) -> str:
    """Text as a parser would read it. Empty string when nothing can be extracted."""
    try:
        import pypdf
        pages = pypdf.PdfReader(pdf_path).pages
        # Layout mode rebuilds lines from where words sit on the page. Chrome on macOS writes
        # each word as its own text run, which the plain mode returns one word per line.
        try:
            text = "\n".join((p.extract_text(extraction_mode="layout") or "") for p in pages)
            text = "\n".join(re.sub(r"[ \t]{2,}", "  ", ln).strip() for ln in text.splitlines())
            text = re.sub(r"\n{3,}", "\n\n", text)
        except TypeError:   # an old pypdf without layout mode
            text = ""
        return text or "\n".join((p.extract_text() or "") for p in pages)
    except Exception:  # noqa: BLE001  a corrupt file reads as empty, and the caller says so
        return ""
