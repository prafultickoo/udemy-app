"""Answer a question from the ticked courses, the internet, or both."""
from . import db, llm

TOP_K = 8
MIN_SIMILARITY = 0.25  # below this a passage is treated as unrelated

COURSES_PROMPT = """You answer the user's questions using ONLY the excerpts from their own Udemy courses below.
Speak to them directly ("your course", "you").
- Cite every claim with the excerpt number in square brackets, e.g. [2] or [1][3].
- If the excerpts don't answer the question, say plainly that his courses don't seem to cover it,
  and suggest switching to "Internet" or "Both". Never fill gaps from your own knowledge.
- Write simply and clearly. Use short paragraphs or bullet points. Markdown is fine."""

BOTH_PROMPT = """You answer the user's questions using two kinds of sources:
course excerpts from their own Udemy courses (numbered [1], [2], ...) and internet findings (numbered [W1], [W2], ...).
- Speak to them directly ("your course", "you").
- Prefer the course excerpts. Use the internet findings to fill gaps or add newer information.
- Cite every claim: [1] for a course excerpt, [W1] for an internet source.
- If the course excerpts don't cover something, say so before giving the internet view.
- Write simply and clearly. Use short paragraphs or bullet points. Markdown is fine."""


def fmt_time(sec: int | None) -> str:
    if sec is None:
        return ""
    h, rem = divmod(int(sec), 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02}:{s:02}" if h else f"{m}:{s:02}"


def lecture_link(course_url: str | None, lecture_id: int, start: int | None) -> str | None:
    if not course_url:
        return None
    base = "https://www.udemy.com" + course_url.rstrip("/") + f"/learn/lecture/{lecture_id}"
    return base + (f"?start={int(start)}" if start else "") + "#overview"


def search(question: str, k: int = TOP_K) -> list[dict]:
    vec = llm.embed([question])[0]
    with db.conn() as c, c.transaction():
        c.execute("SET LOCAL hnsw.ef_search = 200")
        c.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
        rows = c.execute(
            "SELECT ch.text, ch.start_sec, ch.lecture_id, l.title AS lecture, l.chapter, "
            "       co.title AS course, co.url AS course_url, 1 - (ch.embedding <=> %s) AS similarity "
            "FROM chunks ch JOIN courses co ON co.id = ch.course_id JOIN lectures l ON l.id = ch.lecture_id "
            "WHERE co.enabled ORDER BY ch.embedding <=> %s LIMIT %s", (vec, vec, k)).fetchall()
    return [r for r in rows if r["similarity"] >= MIN_SIMILARITY]


def _has_course_content() -> bool:
    with db.conn() as c:
        return c.execute("SELECT EXISTS (SELECT 1 FROM chunks ch JOIN courses co ON co.id = ch.course_id "
                         "WHERE co.enabled) AS x").fetchone()["x"]


def _course_source(i: int, h: dict) -> dict:
    return {"ref": str(i), "type": "course", "course": h["course"], "chapter": h["chapter"],
            "lecture": h["lecture"], "time": fmt_time(h["start_sec"]),
            "url": lecture_link(h["course_url"], h["lecture_id"], h["start_sec"]),
            "snippet": h["text"][:280]}


def _history_messages(history: list[dict]) -> list[dict]:
    msgs = []
    for turn in history[-3:]:
        if turn.get("question") and turn.get("answer"):
            msgs += [{"role": "user", "content": turn["question"][:2000]},
                     {"role": "assistant", "content": turn["answer"][:4000]}]
    return msgs


def ask(question: str, mode: str, history: list[dict] | None = None, model: str = "pt-everyday") -> dict:
    history = history or []
    if mode == "web":
        text, cites = llm.web_search(question)
        return {"answer": text, "sources": [{"ref": f"W{i}", "type": "web", **c} for i, c in enumerate(cites, 1)]}

    hits = search(question)
    sources = [_course_source(i, h) for i, h in enumerate(hits, 1)]
    excerpts = "\n\n".join(
        f"[{i}] Course: {h['course']} | Section: {h['chapter'] or '-'} | Lecture: {h['lecture']}"
        f"{' | at ' + fmt_time(h['start_sec']) if h['start_sec'] is not None else ''}\n{h['text']}"
        for i, h in enumerate(hits, 1))

    if mode == "courses":
        if not hits and not _has_course_content():
            return {"answer": "You haven't imported any courses yet, or they're all switched off, so there's nothing "
                              "to search. Go to **Settings** to import courses or switch some on. "
                              "Until then, set the answer source to **Internet** in Settings.",
                    "sources": []}
        if not hits:
            return {"answer": "I couldn't find anything about this in the courses you've ticked. "
                              "Try rephrasing, tick more courses in Settings, or switch to **Internet** or **Both**.",
                    "sources": []}
        system, context = COURSES_PROMPT, f"Course excerpts:\n\n{excerpts}"
    else:  # both
        web_text, cites = llm.web_search(question)
        web_sources = [{"ref": f"W{i}", "type": "web", **c} for i, c in enumerate(cites, 1)]
        web_list = "\n".join(f"[W{i}] {c['title']} - {c['url']}" for i, c in enumerate(cites, 1))
        sources += web_sources
        system = BOTH_PROMPT
        context = (f"Course excerpts:\n\n{excerpts or '(none of his courses matched)'}\n\n"
                   f"Internet findings:\n{web_text}\n\nInternet sources:\n{web_list or '(none)'}")

    messages = [{"role": "system", "content": system}, *_history_messages(history),
                {"role": "user", "content": f"{context}\n\nQuestion: {question}"}]
    return {"answer": llm.chat(model, messages), "sources": sources}
