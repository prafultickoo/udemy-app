"""End-to-end tests against a real pgvector Postgres (TEST_DATABASE_URL), with the AI calls faked."""
import io
import json
import os
import time

import numpy as np
import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="needs TEST_DATABASE_URL")

TOPICS = ["python lists", "pandas dataframes", "leadership feedback"]


def fake_vec(text: str) -> np.ndarray:
    """Points each text at the topic it mentions, so search results are predictable."""
    v = np.zeros(1536, dtype=np.float32)
    for i, t in enumerate(TOPICS):
        if t in text.lower():
            v[i] = 1.0
    v[1535] = 0.1
    return v / np.linalg.norm(v)


@pytest.fixture()
def client(monkeypatch):
    os.environ.update(DATABASE_URL=os.environ["TEST_DATABASE_URL"], APP_PASSWORD="pw-test",
                      SESSION_SECRET="s" * 32, LITELLM_BASE_URL="http://unused", LITELLM_APP_KEY="unused",
                      BASE_PATH="/courses")
    from fastapi.testclient import TestClient

    from courses import app as appmod, db, llm
    monkeypatch.setattr(appmod, "BASE", "/courses")
    monkeypatch.setattr(llm, "embed", lambda texts: [fake_vec(t) for t in texts])
    monkeypatch.setattr(llm, "chat", lambda model, messages, max_tokens=1500: f"[{model}] " + messages[-1]["content"])
    monkeypatch.setattr(llm, "web_search", lambda q: ("Web says hi [1]", [{"title": "Site", "url": "https://example.com/a"}]))
    monkeypatch.setattr(llm, "budget", lambda: {"spent": 0.5, "limit": 15, "resets_at": None})
    monkeypatch.setattr(llm, "ping", lambda: True)
    with TestClient(appmod.app, base_url="https://testserver") as c:
        with db.conn() as conn:
            conn.execute("TRUNCATE courses, lectures, chunks, settings CASCADE")
        yield c


def login(c):
    r = c.post("/login", data={"password": "pw-test"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/courses/"
    c.cookies.set("courses_session", r.cookies["courses_session"])


def export(*courses):
    return ("files", ("udemy-export-1.json", io.BytesIO(json.dumps({"format": "udemy-export-v1", "courses": list(courses)}).encode()), "application/json"))


def course(cid, title, topic, slug):
    vtt = "WEBVTT\n\n" + "\n\n".join(f"00:0{i}:00.000 --> 00:0{i}:05.000\nPart {i} about {topic}." for i in range(3))
    return {"id": cid, "title": title, "url": f"/course/{slug}/", "image": None,
            "lectures": [{"id": cid * 10 + 1, "chapter": "Basics", "title": f"Intro to {topic}", "position": 1, "kind": "video", "vtt": vtt},
                         {"id": cid * 10 + 2, "chapter": "Basics", "title": "Reading", "position": 2, "kind": "article", "text": f"<p>Notes on {topic}</p>"}]}


def wait(c, job):
    for _ in range(50):
        s = c.get(f"/api/jobs/{job}").json()
        if s["status"] != "running":
            return s
        time.sleep(0.1)
    raise AssertionError("import did not finish")


def test_login_required(client):
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/api/courses").status_code == 401
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/courses/login"
    r = client.post("/login", data={"password": "nope"}, follow_redirects=False)
    assert r.headers["location"] == "/courses/login?error=wrong"
    client.cookies.set("courses_session", "forged.value.sig")
    assert client.get("/api/courses").status_code == 401


def test_import_toggle_and_ask(client):
    login(client)
    r = client.post("/api/import", files=[export(course(1, "Python Bootcamp", "python lists", "py"),
                                                  course(2, "Data with Pandas", "pandas dataframes", "pd"))])
    s = wait(client, r.json()["job"])
    assert s["status"] == "done", s
    courses = client.get("/api/courses").json()
    assert [c["title"] for c in courses] == ["Data with Pandas", "Python Bootcamp"]
    assert all(c["enabled"] and c["lectures"] == 2 and c["passages"] == 2 for c in courses)

    res = client.post("/api/ask", json={"question": "How do python lists work?", "mode": "courses"}).json()
    assert res["sources"][0]["course"] == "Python Bootcamp"
    assert res["sources"][0]["url"].startswith("https://www.udemy.com/course/py/learn/lecture/")
    assert all(s["course"] == "Python Bootcamp" for s in res["sources"])  # unrelated pandas course filtered out
    assert res["answer"].startswith("[pt-everyday]") and "Python Bootcamp" in res["answer"]

    # switch the Python course off: its passages are no longer searched
    assert client.post("/api/courses/1", json={"enabled": False}).json() == {"ok": True}
    res = client.post("/api/ask", json={"question": "How do python lists work?", "mode": "courses"}).json()
    assert res["sources"] == [] and "couldn't find" in res["answer"]

    # re-importing keeps the off setting and replaces the content
    wait(client, client.post("/api/import", files=[export(course(1, "Python Bootcamp v2", "python lists", "py"))]).json()["job"])
    c1 = next(c for c in client.get("/api/courses").json() if c["id"] == 1)
    assert c1["title"] == "Python Bootcamp v2" and not c1["enabled"] and c1["passages"] == 2


def test_web_and_both_modes(client):
    login(client)
    wait(client, client.post("/api/import", files=[export(course(1, "Python Bootcamp", "python lists", "py"))]).json()["job"])
    res = client.post("/api/ask", json={"question": "python lists news", "mode": "web"}).json()
    assert res == {"answer": "Web says hi [1]", "sources": [{"ref": "W1", "type": "web", "title": "Site", "url": "https://example.com/a"}]}
    res = client.post("/api/ask", json={"question": "python lists news", "mode": "both"}).json()
    assert [s["ref"] for s in res["sources"]][-1] == "W1" and res["sources"][0]["type"] == "course"
    assert "Internet findings" in res["answer"] and "[W1] Site" in res["answer"]


def test_settings_and_bad_input(client):
    login(client)
    assert client.get("/api/settings").json()["default_mode"] == "courses"
    assert client.post("/api/settings", json={"default_mode": "both", "answer_model": "pt-best"}).json()["answer_model"] == "pt-best"
    assert client.post("/api/settings", json={"answer_model": "gpt-anything"}).status_code == 400
    assert client.post("/api/ask", json={"question": "x", "mode": "nope"}).status_code == 400
    assert client.post("/api/ask", json={"question": "  ", "mode": "web"}).status_code == 400
    bad = ("files", ("x.json", io.BytesIO(b'{"hello": 1}'), "application/json"))
    assert client.post("/api/import", files=[bad]).status_code == 400
    bm = client.get("/api/bookmarklet").text
    assert bm.startswith("javascript:") and "__HAVE__" not in bm


def test_login_can_be_switched_off(client, monkeypatch):
    from courses import app as appmod
    monkeypatch.setattr(appmod, "LOGIN_REQUIRED", False)
    assert client.get("/api/courses").status_code == 200
    r = client.get("/login", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/courses/"
    assert 'style="display:none"' in client.get("/settings").text


def test_empty_library_says_so(client):
    login(client)
    res = client.post("/api/ask", json={"question": "python lists?", "mode": "courses"}).json()
    assert "haven't imported any courses" in res["answer"] and res["sources"] == []
