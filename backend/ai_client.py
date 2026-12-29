"""Optional OpenAI-compatible client. Off by default; never silently falls back to another provider."""
import re

import httpx

SYSTEM = ("You answer questions using ONLY the user's saved notes below. Cite the notes you used inline as [id]. "
          "If the notes do not contain the answer, say so.")


class AIError(RuntimeError):
    pass


def build_context(items: list[dict], max_chars=1500) -> tuple[str, list[int]]:
    """local_only items are dropped here as a second line of defence (retrieval also excludes them)."""
    ok = [i for i in items if not i["local_only"]]
    ctx = "\n\n".join(f"[{i['id']}] {i['title']}\n{(i['body'] + ' ' + i['content'] + ' ' + ' '.join(c['text'] for c in i['checklist']))[:max_chars]}"
                      for i in ok)
    return ctx, [i["id"] for i in ok]


def chat(cfg: dict, messages: list[dict]) -> str:
    if not cfg.get("enabled") or not cfg.get("base_url") or not cfg.get("model"):
        raise AIError("AI is not enabled/configured")
    headers = {"Authorization": f"Bearer {cfg['api_key']}"} if cfg.get("api_key") else {}
    try:
        r = httpx.post(cfg["base_url"].rstrip("/") + "/chat/completions", headers=headers, timeout=120,
                       json={"model": cfg["model"], "messages": messages, "temperature": 0.2})
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]
    except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
        raise AIError(f"AI provider error: {type(e).__name__}") from e  # no response body/secret in message


def ask(repo, uid: int, cfg: dict, question: str, items: list[dict]) -> dict:
    ctx, ids = build_context(items)
    provider = f"{cfg.get('provider', 'openai-compatible')}:{cfg.get('model', '')}"
    if not ids:
        return {"answer": "I couldn't find anything relevant in your library.", "cited_item_ids": [], "context_item_ids": []}
    try:
        ans = chat(cfg, [{"role": "system", "content": SYSTEM + "\n\nNOTES:\n" + ctx}, {"role": "user", "content": question}])
    except AIError:
        repo.audit_ai(uid, provider, "ask", ids, False)
        raise
    repo.audit_ai(uid, provider, "ask", ids, True)
    cited = [i for i in dict.fromkeys(int(x) for x in re.findall(r"\[(\d+)\]", ans)) if i in ids]
    return {"answer": ans, "cited_item_ids": cited, "context_item_ids": ids}
