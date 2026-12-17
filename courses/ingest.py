"""Turn an export file (made by the in-browser exporter) into searchable chunks.

Export format ("udemy-export-v1"):
  {"format": "udemy-export-v1",
   "courses": [{"id", "title", "url", "image",
                "lectures": [{"id", "chapter", "title", "position", "kind": "video"|"article",
                              "vtt": "WEBVTT ..." | "text": "<p>article html</p>"}]}]}
"""
import html
import re
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser

from . import db, llm

TARGET_WORDS = 180
OVERLAP_WORDS = 40
EMBED_BATCH = 96
EMBED_PARALLEL = 4  # batches sent to the AI service at the same time

_TIME = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})\s*-->")
_TAG = re.compile(r"<[^>]+>")


def parse_vtt(vtt: str) -> list[tuple[int, str]]:
    """WebVTT text -> [(start_second, text)], dropping cue numbers and repeated lines."""
    segments, start, last = [], None, None
    for raw in vtt.splitlines():
        line = raw.strip()
        m = _TIME.search(line)
        if m:
            h, mnt, s = int(m.group(1) or 0), int(m.group(2)), int(m.group(3))
            start = h * 3600 + mnt * 60 + s
            continue
        if start is None or not line or line.isdigit() or line.startswith(("NOTE", "WEBVTT")):
            continue
        text = html.unescape(_TAG.sub("", line)).strip()
        if text and text != last:
            segments.append((start, text))
            last = text
    return segments


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag in ("p", "br", "li", "h1", "h2", "h3", "h4", "pre", "div"):
            self.parts.append("\n")


def html_to_text(markup: str) -> str:
    p = _Text()
    p.feed(markup or "")
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", "".join(p.parts))).strip()


def chunk_segments(segments: list[tuple[int | None, str]]) -> list[tuple[int | None, str]]:
    """Group short timed segments into ~TARGET_WORDS chunks that overlap by ~OVERLAP_WORDS."""
    chunks, cur = [], []
    words = 0
    for seg in segments:
        cur.append(seg)
        words += len(seg[1].split())
        if words >= TARGET_WORDS:
            chunks.append((cur[0][0], " ".join(t for _, t in cur)))
            keep, kw = [], 0
            for s in reversed(cur):
                n = len(s[1].split())
                if kw + n > OVERLAP_WORDS:
                    break
                keep.insert(0, s)
                kw += n
            cur, words = keep, kw
    if cur and (not chunks or words > OVERLAP_WORDS):
        chunks.append((cur[0][0], " ".join(t for _, t in cur)))
    return chunks


def article_segments(text: str) -> list[tuple[None, str]]:
    words = text.split()
    return [(None, " ".join(words[i:i + 30])) for i in range(0, len(words), 30)]


def lecture_chunks(lecture: dict) -> list[tuple[int | None, str]]:
    if lecture.get("vtt"):
        return chunk_segments(parse_vtt(lecture["vtt"]))
    if lecture.get("text"):
        return chunk_segments(article_segments(html_to_text(lecture["text"])))
    return []


def validate(export: dict) -> list[dict]:
    if not isinstance(export, dict) or export.get("format") != "udemy-export-v1":
        raise ValueError("This isn't an export file from the Udemy exporter.")
    courses = export.get("courses")
    if not isinstance(courses, list):
        raise ValueError("The export file has no courses in it.")
    for c in courses:
        if not isinstance(c.get("id"), int) or not c.get("title"):
            raise ValueError("A course in the export file is missing its id or title.")
    return courses


def import_course(course: dict, progress=lambda msg: None) -> dict:
    """Replace one course's lectures and chunks. Keeps the course's on/off setting if it existed."""
    rows = []  # (lecture_id, start_sec, text, embed_text)
    for lec in course.get("lectures", []):
        header = f"Course: {course['title']}\nSection: {lec.get('chapter') or ''}\nLecture: {lec.get('title') or ''}\n\n"
        for start, text in lecture_chunks(lec):
            rows.append((lec["id"], start, text, header + text))

    batches = [[r[3] for r in rows[i:i + EMBED_BATCH]] for i in range(0, len(rows), EMBED_BATCH)]
    done = 0

    def embed_batch(texts):
        nonlocal done
        out = llm.embed(texts)
        done += len(texts)
        progress(f"{course['title']}: indexing {done} of {len(rows)} passages")
        return out

    with ThreadPoolExecutor(EMBED_PARALLEL) as pool:
        vectors = [v for batch in pool.map(embed_batch, batches) for v in batch]

    with db.conn() as c, c.transaction():
        c.execute("INSERT INTO courses (id, title, url, image) VALUES (%s, %s, %s, %s) "
                  "ON CONFLICT (id) DO UPDATE SET title = EXCLUDED.title, url = EXCLUDED.url, "
                  "image = EXCLUDED.image, imported_at = now()",
                  (course["id"], course["title"], course.get("url"), course.get("image")))
        c.execute("DELETE FROM lectures WHERE course_id = %s", (course["id"],))
        with c.cursor() as cur:
            cur.executemany("INSERT INTO lectures (id, course_id, chapter, title, position, kind) "
                            "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO NOTHING",
                            [(l["id"], course["id"], l.get("chapter"), l.get("title") or "Untitled",
                              l.get("position") or 0, l.get("kind") or "video")
                             for l in course.get("lectures", [])])
            cur.executemany("INSERT INTO chunks (course_id, lecture_id, start_sec, text, embedding) "
                            "VALUES (%s, %s, %s, %s, %s)",
                            [(course["id"], r[0], r[1], r[2], v) for r, v in zip(rows, vectors)])
    return {"course": course["title"], "lectures": len(course.get("lectures", [])), "passages": len(rows)}
