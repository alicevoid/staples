"""The newspaper's feedback form at paper.pvc.tools/f/<issue date>.

Each answer is added to the vault note projects-ai/newspaper/feedback/<issue date>.md, where
agents read it. Standard library only, so the stock Python image runs it from a ConfigMap.
Authelia guards the route; the form does not record who answered.
"""

import html
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

FOLDER = Path(os.environ.get("FEEDBACK_DIR", "/feedback"))
PORT = int(os.environ.get("PORT", "8080"))
MAX_BODY = 64 * 1024
MAX_FIELD = 4000

RATINGS = [
    ("news", "News relevance", "Did the stories matter to you?"),
    ("sources", "Source mix", "The right outlets, in the right balance?"),
    ("structure", "Paper structure", "Sections, their order, how the pages flow."),
    ("readability", "Readability", "Type, columns, spacing."),
    ("panels", "Panels", "Weather, homelab, of the day."),
    ("print", "Print quality", "Ink, smearing, folding."),
    ("overall", "Overall", ""),
]
COMMENTS = [
    ("format", "Format comments", "Layout, type, page design."),
    ("sources", "Source comments", "Outlets to add, drop or trust less."),
    ("stories", "Story comments", "A story you liked, or want more of."),
    ("panels", "Panel comments", "Weather, homelab, of the day."),
    ("print", "Print comments", "Ink, paper, folding."),
    ("other", "Other comments", "Anything else."),
]
ISSUE = re.compile(r"\d{4}-\d{2}-\d{2}")
WRITING = threading.Lock()  # one save at a time: each rewrites the whole note

STYLE = """
@font-face { font-family: "Newsreader"; src: url("/fonts/Newsreader.ttf"); font-weight: 200 800; }
@font-face { font-family: "Libre Franklin"; src: url("/fonts/LibreFranklin-SemiBold.otf"); font-weight: 600; }
@font-face { font-family: "Libre Franklin"; src: url("/fonts/LibreFranklin-ExtraBold.otf"); font-weight: 800; }
:root { --ink: #111; --paper: #f7f5ef; --faint: #555; --field: #fffdf8;
  --body: "Newsreader", Georgia, serif; --label: "Libre Franklin", "Helvetica Neue", Arial, sans-serif; }
@media (prefers-color-scheme: dark) { :root { --ink: #e8e6e1; --paper: #161514; --faint: #a39f97; --field: #1f1e1c; } }
html { background: var(--paper); color: var(--ink); -webkit-text-size-adjust: 100%; }
body { font: 19px/1.45 var(--body); max-width: 36em; margin: 0 auto; padding: 16px 16px 48px; }
.masthead { display: flex; justify-content: space-between; font: 600 12px var(--label); text-transform: uppercase;
  letter-spacing: 0.06em; border-bottom: 2px solid var(--ink); padding-bottom: 4px; margin-bottom: 20px; }
.masthead a { color: inherit; text-decoration: none; }
h1 { font: 800 30px/1.1 var(--label); margin: 4px 0 8px; }
h2 { font: 800 15px var(--label); text-transform: uppercase; letter-spacing: 0.06em;
  border-top: 2px solid var(--ink); padding-top: 6px; margin: 28px 0 4px; }
.note { color: var(--faint); font-size: 16px; margin: 0 0 8px; }
fieldset { border: 0; border-bottom: 1px solid var(--faint); margin: 0; padding: 12px 0; }
legend { font: 800 17px var(--label); padding: 0; }
.hint { display: block; color: var(--faint); font-size: 15px; margin-bottom: 6px; }
.scale { display: flex; gap: 6px; }
.scale label { flex: 1; }
.scale input { position: absolute; opacity: 0; }
.scale span { display: block; text-align: center; font: 800 18px/44px var(--label); border: 2px solid var(--ink);
  border-radius: 6px; background: var(--field); }
.scale input:checked + span { background: var(--ink); color: var(--paper); }
.scale input:focus-visible + span { outline: 3px solid var(--faint); outline-offset: 2px; }
.scale .skip span { font: 600 13px/44px var(--label); }
label.comment { display: block; padding: 12px 0 0; font: 800 17px var(--label); }
label.comment .hint { font: 15px var(--body); margin: 2px 0 0; }
textarea { box-sizing: border-box; width: 100%; min-height: 4.5em; margin-top: 4px; padding: 8px;
  font: 17px/1.4 var(--body); color: var(--ink); background: var(--field); border: 1px solid var(--ink); border-radius: 4px; }
button { margin-top: 24px; width: 100%; font: 800 18px var(--label); padding: 14px; color: var(--paper);
  background: var(--ink); border: 0; border-radius: 6px; }
.saved { font: 600 16px var(--label); border: 2px solid var(--ink); padding: 10px 12px; border-radius: 6px; }
"""


def today() -> str:
    return time.strftime("%Y-%m-%d")


def note_path(issue: str) -> Path:
    return FOLDER / f"{issue}.md"


def answers(issue: str) -> int:
    path = note_path(issue)
    return path.read_text().count("\n## Answer ") if path.exists() else 0


def page(title: str, body: str) -> bytes:
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex">'
        f"<title>{html.escape(title)}</title><style>{STYLE}</style></head><body>"
        '<header class="masthead"><a href="/">The paper</a><span>Feedback</span></header>'
        f"{body}</body></html>"
    ).encode()


def form(issue: str, saved: bool) -> bytes:
    n = answers(issue)
    parts = [f"<h1>How was the {html.escape(issue)} issue?</h1>"]
    if saved:
        parts.append('<p class="saved">Thank you. Your answer is saved. You can send another one below.</p>')
    elif n:
        parts.append(f'<p class="note">{n} answer{"s" * (n != 1)} saved for this issue already. A new one adds to them.</p>')
    parts.append('<p class="note">Every field is optional.</p>')
    parts.append(f'<form method="post" action="/f/{issue}"><h2>Ratings, 1 to 5</h2>')
    for key, label, hint in RATINGS:
        scale = "".join(f'<label><input type="radio" name="r_{key}" value="{i}"><span>{i}</span></label>' for i in range(1, 6))
        skip = f'<label class="skip"><input type="radio" name="r_{key}" value="" checked><span>Skip</span></label>'
        hint_html = f'<span class="hint">{html.escape(hint)}</span>' if hint else ""
        parts.append(f'<fieldset><legend>{html.escape(label)}</legend>{hint_html}<div class="scale">{scale}{skip}</div></fieldset>')
    parts.append("<h2>Comments</h2>")
    for key, label, hint in COMMENTS:
        parts.append(
            f'<label class="comment">{html.escape(label)}<span class="hint">{html.escape(hint)}</span>'
            f'<textarea name="c_{key}" maxlength="{MAX_FIELD}" spellcheck="true" autocorrect="on" autocapitalize="sentences"></textarea></label>'
        )
    parts.append("<button type=\"submit\">Send</button></form>")
    return page(f"Feedback · {issue}", "".join(parts))


def markdown(issue: str, fields: dict[str, str], at: time.struct_time) -> str:
    """One answer as a note section. Comments are kept as written; they are Alice's own."""
    stamp = time.strftime("%H:%M on %Y-%m-%d", at)
    lines = [f"\n## Answer at {stamp}\n"]
    scores = [(label, fields.get(f"r_{key}", "")) for key, label, _ in RATINGS]
    scored = [(label, s) for label, s in scores if s in {"1", "2", "3", "4", "5"}]
    if scored:
        lines += ["| Rating | Score |", "| --- | --- |"] + [f"| {label} | {s} / 5 |" for label, s in scored] + [""]
    for key, label, _ in COMMENTS:
        text = fields.get(f"c_{key}", "").replace("\r\n", "\n").strip()[:MAX_FIELD]
        if text:
            lines += [f"**{label}.** {text}", ""]
    return "\n".join(lines) if len(lines) > 1 else ""


def save(issue: str, fields: dict[str, str]) -> None:
    path = note_path(issue)
    at = time.localtime()
    if path.exists():
        text = path.read_text()
    else:
        text = (
            f"---\ntype: feedback\nissue: {issue}\ncreated: {time.strftime('%Y-%m-%d', at)}\n"
            f"summary: Alice's answers on the {issue} issue, from the form at paper.pvc.tools/f/{issue}\n---\n\n"
            f"# Feedback on the {issue} issue\n"
        )
    # Write a whole new file and rename it, so the vault sync never reads half an answer.
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(text + markdown(issue, fields, at))
    os.replace(tmp, path)


class Handler(BaseHTTPRequestHandler):
    server_version = "paper-feedback"

    def send(self, status: int, body: bytes = b"", location: str | None = None) -> None:
        self.send_response(status)
        if location:
            self.send_header("Location", location)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def issue(self) -> str | None:
        parts = urlsplit(self.path).path.strip("/").split("/")
        if parts[0] != "f" or len(parts) > 2:
            return None
        if len(parts) == 1 or not parts[1]:
            return ""
        return parts[1] if ISSUE.fullmatch(parts[1]) else None

    def do_GET(self) -> None:
        if self.path == "/healthz":
            return self.send(200, b"ok")
        issue = self.issue()
        if issue is None:
            return self.send(404, page("Not found", "<h1>No such page.</h1>"))
        if issue == "":
            return self.send(303, location=f"/f/{today()}")
        self.send(200, form(issue, "saved=1" in (urlsplit(self.path).query or "")))

    def do_POST(self) -> None:
        issue = self.issue()
        if not issue:
            return self.send(404, page("Not found", "<h1>No such page.</h1>"))
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            return self.send(413, page("Too long", "<h1>That answer is too long to save.</h1>"))
        fields = {k: v[0] for k, v in parse_qs(self.rfile.read(length).decode("utf-8", "replace")).items()}
        if not markdown(issue, fields, time.localtime()):
            return self.send(303, location=f"/f/{issue}")  # nothing filled in: nothing to save
        with WRITING:
            save(issue, fields)
        self.send(303, location=f"/f/{issue}?saved=1")

    def log_message(self, fmt: str, *args) -> None:
        # Paths and status only; form bodies never reach the log. Probes would drown the rest.
        if self.path == "/healthz":
            return
        print(f"{self.command} {urlsplit(self.path).path} {args[1] if len(args) > 1 else ''}", flush=True)


if __name__ == "__main__":
    FOLDER.mkdir(parents=True, exist_ok=True)
    ThreadingHTTPServer(("", PORT), Handler).serve_forever()
