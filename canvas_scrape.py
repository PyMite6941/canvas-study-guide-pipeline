"""Read a Canvas module's real course material straight from the Canvas API (works for any course).

  python canvas_scrape.py courses                          list your courses (id, code, name)
  python canvas_scrape.py modules <course>                 list a course's modules and items
  python canvas_scrape.py pull <course> <module> --out sources/x.md [--guide-dir inbox]

<course> is a course id or a short name from pipeline.config.json. <module> is a module number
("1" matches "Module 1" / "Unit 1" / "1. ...", or the 1st module), or part of its name.

Saves the text of every page, assignment description, discussion prompt and readable file
(docx/pdf/txt) in the module, in order, plus the course files those pages link to (textbook
chapters, transcripts, text versions of interactives) under "## Linked file: ...". Quizzes are never opened. A file that looks like the
module's study guide is not mixed into the source: with --guide-dir it is downloaded there instead.

Auth: CANVAS_API_TOKEN if set, otherwise the browser sign-in saved by refresh_cookie_pw.py.
The login is only sent to your own Canvas site and is never printed.
"""
from __future__ import annotations

import html
import io
import json
import os
import re

import guard
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CLINE = Path.home() / ".cline" / "data" / "settings" / "cline_mcp_settings.json"
GUIDE_NAME = re.compile(r"study\s*guide|guided\s*notes|review\s*sheet|note\s*sheet", re.I)


def cfg() -> dict:
    p = ROOT / "pipeline.config.json"
    return json.loads(p.read_text(encoding="utf-8-sig")) if p.exists() else {}


def base_url() -> str:
    b = cfg().get("canvas_base_url", "")
    if not b or "yourschool" in b:
        raise SystemExit("Set canvas_base_url in pipeline.config.json (run Start Here.bat)")
    return b.rstrip("/")


def auth_headers() -> dict:
    tok = os.environ.get("CANVAS_API_TOKEN", "").strip()
    if tok:
        return {"Authorization": f"Bearer {tok}"}
    try:
        env = json.loads(CLINE.read_text(encoding="utf-8-sig"))["mcpServers"]["canvas"]["transport"]["env"]
        cookie = str(env.get("CANVAS_COOKIE", ""))
    except Exception:
        cookie = ""
    if not cookie:
        raise SystemExit("No Canvas login saved - sign in to Canvas in Chrome, then run: python refresh_cookie_pw.py")
    return {"Cookie": cookie}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # API calls must not follow a redirect to the login page (= expired session);
        # file downloads legitimately redirect to the file host, without our login headers.
        if "/login" in newurl:
            return None
        return urllib.request.Request(newurl, headers={"User-Agent": "canvas-study-helper"})


OPENER = urllib.request.build_opener(_NoRedirect)


def get(path_or_url: str, raw: bool = False):
    url = path_or_url if path_or_url.startswith("http") else base_url() + path_or_url
    host_ok = urllib.parse.urlparse(url).netloc == urllib.parse.urlparse(base_url()).netloc
    hdrs = {"Accept": "application/json", "User-Agent": "canvas-study-helper"}
    if host_ok:
        hdrs.update(auth_headers())  # never send the login anywhere but your Canvas site
    for attempt in range(4):  # ride out short network drops (Wi-Fi hiccups, resets)
        try:
            with OPENER.open(urllib.request.Request(url, headers=hdrs), timeout=60) as r:
                body = r.read()
                link = r.headers.get("Link", "")
            break
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303, 401):
                raise SystemExit("Canvas login expired - sign in to Canvas in Chrome, then run: python refresh_cookie_pw.py --force")
            if e.code in (429, 500, 502, 503, 504) and attempt < 3:
                time.sleep(5 * (attempt + 1)); continue
            raise
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
            if attempt == 3:
                raise
            time.sleep(5 * (attempt + 1))
    if raw:
        return body
    data = json.loads(body.decode("utf-8").removeprefix("while(1);"))
    if isinstance(data, list):
        m = re.search(r'<([^>]+)>;\s*rel="next"', link)
        if m:
            data += get(m.group(1))
    return data


def course_id(c: str) -> str:
    if str(c).isdigit():
        return str(c)
    v = (cfg().get("courses") or {}).get(c)
    if isinstance(v, dict):
        v = v.get("id")
    if not v:
        raise SystemExit(f"Unknown course '{c}' - use a course id or a name from pipeline.config.json")
    return str(v)


# ------------------------------------------------------------------ html -> text
class _Text(HTMLParser):
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table", "ul", "ol", "section", "blockquote"}

    def __init__(self):
        super().__init__()
        self.out: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag in ("h1", "h2", "h3", "h4"):
            self.out.append("\n\n" + "#" * min(4, int(tag[1]) + 2) + " ")
        elif tag == "li":
            self.out.append("\n- ")
        elif tag in ("td", "th"):
            self.out.append(" | ")
        elif tag == "img":
            alt = dict(attrs).get("alt") or ""
            if alt.strip() and len(alt) > 15:
                self.out.append(f" [image: {alt.strip()}] ")
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def html_text(h: str) -> str:
    p = _Text()
    p.feed(h or "")
    t = html.unescape("".join(p.out)).replace("\xa0", " ")
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r" *\n *", "\n", t)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def file_text(name: str, data: bytes) -> str:
    ext = name.lower().rsplit(".", 1)[-1]
    if ext == "docx":
        import docx
        return docx_text(docx.Document(io.BytesIO(data)))
    if ext == "pdf":
        from pypdf import PdfReader
        return "\n".join((pg.extract_text() or "") for pg in PdfReader(io.BytesIO(data)).pages)
    if ext in ("txt", "md", "html", "htm"):
        t = data.decode("utf-8", "replace")
        return html_text(t) if ext.startswith("htm") else t
    return ""


def docx_text(d) -> str:
    """Paragraphs and tables of a Word document, in document order."""
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    out = []
    for el in d.element.body.iterchildren():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = Paragraph(el, d)
            t = p.text.strip()
            if t:
                out.append(("## " if p.style.name.lower().startswith("heading") else "") + t)
        elif tag == "tbl":
            for row in Table(el, d).rows:
                cells, seen = [], []
                for c in row.cells:
                    if any(c._tc is x for x in seen):  # a merged cell repeats the same element
                        continue
                    seen.append(c._tc)
                    cells.append(" ".join(c.text.split()))
                if any(cells):
                    out.append("| " + " | ".join(cells) + " |")
    return "\n\n".join(out)


# ------------------------------------------------------------------ modules
def find_module(cid: str, want: str) -> dict:
    mods = get(f"/api/v1/courses/{cid}/modules?per_page=100")
    want = want.strip()
    if want.isdigit():
        n = int(want)
        pat = re.compile(rf"^\s*(module|unit|week|chapter|lesson|topic|part)?\s*0*{n}(\b|[:.)\-\s])", re.I)
        hits = [m for m in mods if pat.search(m["name"])]
        if hits:
            return hits[0]
        if 1 <= n <= len(mods):
            return mods[n - 1]
    else:
        hits = [m for m in mods if want.lower() in m["name"].lower()]
        if hits:
            return hits[0]
    names = "\n  ".join(m["name"] for m in mods)
    raise SystemExit(f"No module '{want}' in course {cid}. Modules:\n  {names}")


READABLE = ("docx", "pdf", "txt", "md", "html", "htm")
MAX_LINKED_BYTES = 40_000_000


def reading_links(body: str) -> list[str]:
    """Links to public reading sites the user allowed ("reading_sites" in pipeline.config.json)."""
    sites = [d.lower().lstrip(".") for d in cfg().get("reading_sites", [])]
    out = []
    for href in re.findall(r'<a[^>]+href="(https?://[^"#]+)', body or ""):
        host = urllib.parse.urlparse(html.unescape(href)).netloc.lower()
        if any(host == d or host.endswith("." + d) for d in sites):
            out.append(html.unescape(href))
    return list(dict.fromkeys(out))


def file_content_links(cid: str, body: str) -> list[tuple[str, str]]:
    """Old-style /file_contents/course files/<folder>/<name> links: (url, file name).
    Students cannot list folders, so these are downloaded straight from the Canvas host."""
    out = []
    for path in re.findall(rf'/courses/{cid}/file_contents/([^"?#<>]+)', body or ""):
        path = html.unescape(path)
        out.append((f"{base_url()}/courses/{cid}/file_contents/{path}", urllib.parse.unquote(path).rsplit("/", 1)[-1]))
    return list(dict.fromkeys(out))


def linked_file_ids(cid: str, body: str) -> list[str]:
    return list(dict.fromkeys(re.findall(rf"/courses/{cid}/files/(\d+)", body or "")))


def pull(cid: str, module: str, out: Path, guide_dir: Path | None) -> int:
    mod = find_module(cid, module)
    items = get(f"/api/v1/courses/{cid}/modules/{mod['id']}/items?per_page=100")
    parts = [f"# {mod['name']}\n"]
    stats = {"pages": 0, "files": 0, "assignments": 0, "skipped": 0, "linked": 0}
    linked: list[str] = []
    readings: list[str] = []
    content_links: list[tuple[str, str]] = []
    seen_files: set[str] = set()
    for it in items:
        kind, title = it.get("type"), it.get("title", "")
        try:
            if kind == "SubHeader":
                parts.append(f"\n## {title}\n")
            elif kind == "Page":
                pg = get(f"/api/v1/courses/{cid}/pages/{it['page_url']}")
                linked += linked_file_ids(cid, pg.get("body", ""))
                content_links += file_content_links(cid, pg.get("body", ""))
                readings += reading_links(pg.get("body", ""))
                parts.append(f"\n## {title}\n\n{html_text(pg.get('body', ''))}\n"); stats["pages"] += 1
            elif kind == "Assignment":
                a = get(f"/api/v1/courses/{cid}/assignments/{it['content_id']}")
                linked += linked_file_ids(cid, a.get("description", ""))
                content_links += file_content_links(cid, a.get("description", ""))
                if a.get("description"):
                    parts.append(f"\n## {title}\n\n{html_text(a['description'])}\n"); stats["assignments"] += 1
            elif kind == "Discussion":
                d = get(f"/api/v1/courses/{cid}/discussion_topics/{it['content_id']}")
                parts.append(f"\n## {title}\n\n{html_text(d.get('message', ''))}\n"); stats["pages"] += 1
            elif kind == "File":
                seen_files.add(str(it["content_id"]))
                f = get(f"/api/v1/courses/{cid}/files/{it['content_id']}")
                name = f.get("display_name") or f.get("filename", "")
                if (GUIDE_NAME.search(name) or GUIDE_NAME.search(title)) and not guard.SECTION.search(name + ' ' + title):
                    if guide_dir:
                        guide_dir.mkdir(parents=True, exist_ok=True)
                        (guide_dir / name).write_bytes(get(f["url"], raw=True))
                        print(f"  study guide file -> {guide_dir / name}")
                    continue
                if name.lower().rsplit(".", 1)[-1] in READABLE:
                    t = file_text(name, get(f["url"], raw=True))
                    if t.strip():
                        parts.append(f"\n## {title}\n\n{t.strip()}\n"); stats["files"] += 1
            else:  # Quiz, ExternalTool, ExternalUrl: not course text (quizzes are never opened)
                stats["skipped"] += 1
        except SystemExit:
            raise
        except Exception as e:  # one broken item should not lose the whole module
            print(f"  could not read '{title}': {e}", file=sys.stderr)
    # files the pages link to: textbook chapters, transcripts, text versions of interactives
    for fid in dict.fromkeys(linked):
        if fid in seen_files:
            continue
        seen_files.add(fid)
        try:
            f = get(f"/api/v1/courses/{cid}/files/{fid}")
            name = f.get("display_name") or f.get("filename", "")
            if GUIDE_NAME.search(name) and not guard.SECTION.search(name):
                if guide_dir:
                    guide_dir.mkdir(parents=True, exist_ok=True)
                    (guide_dir / name).write_bytes(get(f["url"], raw=True))
                    print(f"  study guide file -> {guide_dir / name}")
                continue
            if name.lower().rsplit(".", 1)[-1] not in READABLE or (f.get("size") or 0) > MAX_LINKED_BYTES:
                continue
            t = file_text(name, get(f["url"], raw=True))
            if t.strip():
                parts.append(f"\n## Linked file: {name}\n\n{t.strip()}\n"); stats["linked"] += 1
        except SystemExit:
            raise
        except Exception as e:
            print(f"  could not read linked file {fid}: {e}", file=sys.stderr)
    for url, name in dict.fromkeys(content_links):
        try:
            if GUIDE_NAME.search(name) and not guard.SECTION.search(name):
                if guide_dir:
                    guide_dir.mkdir(parents=True, exist_ok=True)
                    (guide_dir / name).write_bytes(get(url, raw=True))
                    print(f"  study guide file -> {guide_dir / name}")
                continue
            if name.lower().rsplit(".", 1)[-1] not in READABLE:
                continue
            data = get(url, raw=True)
            if len(data) > MAX_LINKED_BYTES:
                continue
            t = file_text(name, data)
            if t.strip():
                parts.append(f"\n## Linked file: {name}\n\n{t.strip()}\n"); stats["linked"] += 1
        except SystemExit:
            raise
        except Exception as e:
            print(f"  could not read linked file {name}: {e}", file=sys.stderr)
    # public readings the course links to, only from sites listed in "reading_sites"
    for url in dict.fromkeys(readings):
        try:
            page = get(url, raw=True).decode("utf-8", "replace")
            m = re.search(r"<(article|main)[^>]*>(.*?)</\1>", page, re.S | re.I)
            t = html_text(m.group(2) if m else page)
            title = re.search(r"<title>(.*?)</title>", page, re.S | re.I)
            if len(t) > 500:
                parts.append(f"\n## Linked file: {html.unescape(title.group(1)).strip() if title else url}\n\n{t}\n"); stats["linked"] += 1
        except SystemExit:
            raise
        except Exception as e:
            print(f"  could not read reading {url}: {e}", file=sys.stderr)
    text = "\n".join(parts).strip() + "\n"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"{mod['name']}: {stats['pages']} pages, {stats['assignments']} assignments, {stats['files']} files "
          f"+ {stats['linked']} linked files ({stats['skipped']} quiz/link items skipped) -> {out} ({len(text)} chars)")
    return len(text)


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__); return 0
    cmd = argv[0]
    if cmd == "courses":
        for c in get("/api/v1/courses?per_page=100&enrollment_state=active"):
            if c.get("name"):
                print(f"{c['id']:>8}  {c.get('course_code', ''):<20} {c['name']}")
    elif cmd == "modules":
        cid = course_id(argv[1])
        for m in get(f"/api/v1/courses/{cid}/modules?per_page=100&include[]=items"):
            print(f"{m['position']:>3}. {m['name']}  ({m.get('items_count', 0)} items)")
    elif cmd == "pull":
        args = argv[1:]
        out = Path(args[args.index("--out") + 1]) if "--out" in args else None
        gd = Path(args[args.index("--guide-dir") + 1]) if "--guide-dir" in args else None
        pos = [a for i, a in enumerate(args) if not a.startswith("--") and (i == 0 or args[i - 1] not in ("--out", "--guide-dir"))]
        if len(pos) < 2 or not out:
            raise SystemExit("usage: canvas_scrape.py pull <course> <module> --out FILE [--guide-dir DIR]")
        return 0 if pull(course_id(pos[0]), pos[1], out, gd) > 300 else 2
    else:
        print(__doc__); return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
