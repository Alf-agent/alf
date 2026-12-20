"""Documents, spreadsheets, presentations and charts."""
import html
import json
import re
from .core import as_list, safe, tool
from .deps import need

# ---------------------------------------------------------------- documents
def parse_md(content):
    blocks = []
    for line in content.splitlines():
        s = line.rstrip()
        if not s.strip(): continue
        m = re.match(r"^(#{1,3})\s+(.*)", s)
        if m: blocks.append((f"h{len(m.group(1))}", m.group(2)))
        elif re.match(r"^\s*[-*]\s+", s): blocks.append(("li", re.sub(r"^\s*[-*]\s+", "", s)))
        else: blocks.append(("p", s))
    return blocks


_RAW_EXT = (".json", ".csv", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".env", ".sh", ".py", ".js", ".ts", ".css", ".xml", ".sql", ".log", ".gitignore", ".dockerignore", ".editorconfig")


@tool("Create a document. Format chosen by extension: .md .txt .html .docx .pdf (Markdown content). For plain-text/config files (.gitignore, .env, .json, .yaml, .toml, .py, .css, ...) or files with no extension the content is written exactly as given.",
      path=("string", "Output path, e.g. docs/report.docx"), title=("string", "Document title"), content=("string", "Markdown content"))
def create_document(path, title, content):
    f = safe(path); f.parent.mkdir(parents=True, exist_ok=True); ext = f.suffix.lower()
    if ext in (".md", ".txt"):
        f.write_text(f"# {title}\n\n{content}\n" if ext == ".md" else f"{title}\n\n{content}\n", encoding="utf-8")
    elif ext == ".html":
        try:
            import markdown; body = markdown.markdown(str(content).replace("&", "&amp;").replace("<", "&lt;"))   # no raw HTML / <script> from content
        except ImportError:
            body = "<pre>" + html.escape(content) + "</pre>"
        t = html.escape(str(title))
        f.write_text(f"<!doctype html><meta charset='utf-8'><title>{t}</title><body><h1>{t}</h1>{body}</body>", encoding="utf-8")
    elif ext == ".docx":
        need("docx"); from docx import Document
        d = Document(); d.add_heading(title, 0)
        for k, t in parse_md(content):
            if k.startswith("h"): d.add_heading(t, int(k[1]))
            elif k == "li": d.add_paragraph(t, style="List Bullet")
            else: d.add_paragraph(t)
        d.save(f)
    elif ext == ".pdf":
        need("reportlab")
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
        from xml.sax.saxutils import escape
        st = getSampleStyleSheet(); items = [Paragraph(escape(title), st["Title"]), Spacer(1, 12)]
        for k, t in parse_md(content):
            style = {"h1": "Heading1", "h2": "Heading2", "h3": "Heading3"}.get(k, "BodyText")
            items.append(Paragraph(("• " if k == "li" else "") + escape(t), st[style]))
        SimpleDocTemplate(str(f)).build(items)
    elif ext in _RAW_EXT or f.name.startswith(".") or not ext:
        f.write_text(content.rstrip("\n") + "\n", encoding="utf-8")
    else:
        return "ERROR: unsupported extension (use .md .txt .html .docx .pdf, or a plain-text file such as .gitignore .json .csv .yaml .toml .py .css)"
    return f"created {path}"


@tool("Create a spreadsheet (.xlsx or .csv) from rows. rows is a JSON list of lists; first row is the header.",
      path=("string", "Output path"), rows=("string", "JSON list of lists"))
def create_spreadsheet(path, rows):
    data = json.loads(rows) if isinstance(rows, str) else rows
    f = safe(path); f.parent.mkdir(parents=True, exist_ok=True)
    if f.suffix.lower() == ".csv":
        import csv
        with open(f, "w", newline="", encoding="utf-8") as fh: csv.writer(fh).writerows(data)
    else:
        need("openpyxl"); from openpyxl import Workbook
        wb = Workbook(); ws = wb.active
        for r in data: ws.append(r)
        wb.save(f)
    return f"created {path} ({len(data)} rows)"


@tool("Create a PowerPoint (.pptx). slides is a JSON list like [{\"title\":\"...\",\"bullets\":[\"...\"]}].",
      path=("string", "Output .pptx path"), slides=("string", "JSON list of slides"))
def create_presentation(path, slides):
    need("pptx"); from pptx import Presentation
    data = json.loads(slides) if isinstance(slides, str) else slides
    prs = Presentation()
    for s in data:
        sl = prs.slides.add_slide(prs.slide_layouts[1])
        sl.shapes.title.text = s.get("title", "")
        tf = sl.placeholders[1].text_frame; bullets = s.get("bullets", [])
        tf.text = bullets[0] if bullets else ""
        for b in bullets[1:]: tf.add_paragraph().text = b
    f = safe(path); f.parent.mkdir(parents=True, exist_ok=True); prs.save(f)
    return f"created {path} ({len(data)} slides)"


@tool("Create a chart image (PNG) with matplotlib.", path=("string", "Output .png path"), kind=("string", "bar | line | pie"),
      title=("string", "Chart title"), labels=("array", "Category labels"), values=("array", "Numeric values"))
def create_chart(path, kind, title, labels, values):
    need("matplotlib"); import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
    labels, vals = as_list(labels), [float(v) for v in as_list(values)]
    fig, ax = plt.subplots(figsize=(8, 5))
    {"bar": lambda: ax.bar(labels, vals), "line": lambda: ax.plot(labels, vals, marker="o"),
     "pie": lambda: ax.pie(vals, labels=labels, autopct="%1.0f%%")}.get(kind, lambda: ax.bar(labels, vals))()
    ax.set_title(title); fig.tight_layout()
    f = safe(path); f.parent.mkdir(parents=True, exist_ok=True); fig.savefig(f, dpi=150); plt.close(fig)
    return f"created {path}"
