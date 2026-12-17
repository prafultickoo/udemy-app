"""All AI calls go through LiteLLM with this app's own key (courses-app, $15 / 30 days)."""
import base64
import os

import httpx
import numpy as np

EMBED_MODEL = "openai/text-embedding-3-small"
WEB_MODEL = "openai/gpt-5-search-api"
ANSWER_MODELS = {"pt-everyday": "Everyday (balanced)", "pt-best": "Best (slower, costs more)", "pt-fast": "Fast (cheapest)"}


class BudgetError(RuntimeError):
    pass


def _client() -> httpx.Client:
    return httpx.Client(base_url=os.environ["LITELLM_BASE_URL"], timeout=180,
                        headers={"Authorization": "Bearer " + os.environ["LITELLM_APP_KEY"]})


def _post(path: str, body: dict) -> dict:
    with _client() as c:
        r = c.post(path, json=body)
    if r.status_code in (400, 429) and "budget" in r.text.lower():
        raise BudgetError("This month's AI budget for the app is used up. It resets automatically.")
    r.raise_for_status()
    return r.json()


def _vector(e) -> np.ndarray:
    """Embeddings come back as base64 (much smaller and faster than JSON numbers); accept plain lists too."""
    if isinstance(e, str):
        return np.frombuffer(base64.b64decode(e), dtype=np.float32).copy()
    return np.array(e, dtype=np.float32)


def embed(texts: list[str]) -> list[np.ndarray]:
    data = _post("/embeddings", {"model": EMBED_MODEL, "input": texts, "encoding_format": "base64"})["data"]
    return [_vector(d["embedding"]) for d in sorted(data, key=lambda d: d["index"])]


def chat(model: str, messages: list[dict], max_tokens: int = 1500) -> str:
    r = _post("/chat/completions", {"model": model, "messages": messages, "max_tokens": max_tokens})
    return r["choices"][0]["message"]["content"] or ""


def web_search(question: str) -> tuple[str, list[dict]]:
    """Ask the web-search model. Returns (answer text, [{title, url}]) with duplicate links removed."""
    prompt = f"{question}\n\n(Answer clearly and simply in under about 250 words. Use short bullet points where helpful.)"
    r = _post("/chat/completions", {"model": WEB_MODEL, "messages": [{"role": "user", "content": prompt}]})
    msg = r["choices"][0]["message"]
    seen, cites = set(), []
    for a in msg.get("annotations") or []:
        uc = a.get("url_citation") or {}
        url = (uc.get("url") or "").replace("?utm_source=openai", "").replace("&utm_source=openai", "")
        if url and url not in seen:
            seen.add(url)
            cites.append({"title": uc.get("title") or url, "url": url})
    return msg.get("content") or "", cites


def budget() -> dict:
    with _client() as c:
        r = c.get("/key/info")
    r.raise_for_status()
    info = r.json()["info"]
    return {"spent": round(info.get("spend") or 0, 4), "limit": info.get("max_budget"),
            "resets_at": info.get("budget_reset_at")}


def ping() -> bool:
    with _client() as c:
        return c.get("/health/liveliness", timeout=5).status_code == 200
