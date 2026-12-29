import pytest

from .conftest import tagnames


def test_note_crud(client, cap):
    it = cap("Remember the milk #groceries", title="Shopping")
    assert it["title"] == "Shopping" and it["kind"] == "note" and it["processing_status"] == "ready"
    assert tagnames(it) == {"web", "note", "groceries"}
    assert {t["name"]: t["auto"] for t in it["tags"]} == {"web": True, "note": True, "groceries": False}
    assert client.get(f"/api/v1/items/{it['id']}").json()["body"].startswith("Remember")
    p = client.patch(f"/api/v1/items/{it['id']}", json={"body": "New body #errands", "title": "T2"}).json()
    assert p["title"] == "T2" and "errands" in tagnames(p) and "groceries" in tagnames(p)
    assert client.patch("/api/v1/items/999", json={"title": "x"}).status_code == 404
    assert client.get("/api/v1/items/999").status_code == 404
    assert client.post("/api/v1/capture", json={}).status_code == 422


def test_title_defaults_to_first_line(cap):
    assert cap("first line\nsecond line")["title"] == "first line"


@pytest.mark.parametrize("kw,expected", [
    (dict(text="hi"), {"web", "note"}),
    (dict(text="hi", source="shortcut"), {"shortcut", "note"}),
    (dict(text="hi", source="email"), {"email", "note"}),
    (dict(text="hi", source="telegram"), {"telegram", "note"}),
    (dict(url="https://example.org/a"), {"web", "link"}),
    (dict(url="https://www.youtube.com/watch?v=abc"), {"web", "link", "youtube"}),
    (dict(url="https://youtu.be/abc"), {"web", "link", "youtube"}),
    (dict(url="https://www.tiktok.com/@a/video/1"), {"web", "link", "tiktok"}),
    (dict(url="https://www.instagram.com/reel/x/"), {"web", "link", "instagram"}),
    (dict(text="- a\n- b"), {"web", "checklist"}),
])
def test_auto_tags(cap, monkeypatch, kw, expected):
    monkeypatch.setattr("backend.media.process_video_link", lambda *a, **k: {"text": "", "error": "x"})
    monkeypatch.setattr("backend.media.link_preview", lambda u: {"text": ""})
    assert {t["name"] for t in cap(**kw)["tags"] if t["auto"]} == expected


@pytest.mark.parametrize("fname,mime,tag", [("a.png", "image/png", "image"), ("a.m4a", "audio/mp4", "voice"),
                                            ("a.mp4", "video/mp4", "video"), ("a.pdf", "application/pdf", "file"),
                                            ("a.csv", "text/csv", "file")])
def test_auto_tags_for_uploads(client, monkeypatch, fname, mime, tag):
    monkeypatch.setattr("backend.media.extract_pdf", lambda p: "")
    r = client.post("/api/v1/capture?sync=true", files={"file": (fname, b"data", mime)}, data={"source": "shortcut"})
    assert r.status_code == 201
    assert tagnames(r.json()) == {"shortcut", tag}
    assert r.json()["kind"] == tag


def test_manual_tags_via_json_and_form(client):
    a = client.post("/api/v1/capture?sync=true", json={"text": "x", "tags": ["Alpha", "#beta"]}).json()
    assert {"alpha", "beta"} <= tagnames(a)
    b = client.post("/api/v1/capture?sync=true", data={"text": "y #gamma", "tags": "delta,epsilon"}).json()
    assert {"gamma", "delta", "epsilon"} <= tagnames(b)
    assert client.post("/api/v1/capture", json={"text": "x", "tags": ["bad tag!"]}).status_code in (201, 422)


def test_url_fragment_is_not_a_hashtag(cap):
    assert "section" not in tagnames(cap("see https://x.org/page#section and C# stuff"))


def test_no_tag_filter(client, cap):
    cap("untagged")
    cap("tagged #foo")
    items = client.get("/api/v1/items?no_tag=true").json()["items"]
    assert [i["body"] for i in items] == ["untagged"]
    assert len(client.get("/api/v1/items?tag=foo").json()["items"]) == 1
    assert len(client.get("/api/v1/items?tag=%23FOO").json()["items"]) == 1


def test_pin_done_archive(client, cap):
    a, b = cap("a"), cap("b")
    client.patch(f"/api/v1/items/{a['id']}", json={"pinned": True})
    assert [i["id"] for i in client.get("/api/v1/items").json()["items"]] == [a["id"], b["id"]]
    assert len(client.get("/api/v1/items?pinned=true").json()["items"]) == 1
    client.patch(f"/api/v1/items/{b['id']}", json={"done": True})
    assert [i["id"] for i in client.get("/api/v1/items?done=true").json()["items"]] == [b["id"]]
    client.patch(f"/api/v1/items/{a['id']}", json={"archived": True})
    assert [i["id"] for i in client.get("/api/v1/items").json()["items"]] == [b["id"]]
    assert [i["id"] for i in client.get("/api/v1/items?archived=true").json()["items"]] == [a["id"]]
    assert client.patch(f"/api/v1/items/{a['id']}", json={"pinned": None}).status_code == 422


def test_trash_restore_and_purge(client, cap, state):
    a = cap("trash me")
    f = client.post("/api/v1/capture?sync=true", files={"file": ("n.txt", b"hello", "text/plain")}).json()
    assert client.delete(f"/api/v1/items/{a['id']}").json()["purged_after_days"] == 30
    assert client.get("/api/v1/items").json()["items"][0]["id"] == f["id"]
    assert [i["id"] for i in client.get("/api/v1/items?trash=true").json()["items"]] == [a["id"]]
    assert client.post(f"/api/v1/items/{a['id']}/restore").status_code == 200
    assert client.post(f"/api/v1/items/{a['id']}/restore").status_code == 404
    assert client.get("/api/v1/items?trash=true").json()["items"] == []
    # 30-day auto purge removes the row and the file on disk
    client.delete(f"/api/v1/items/{f['id']}")
    state.repo.x("UPDATE items SET deleted_at='2020-01-01T00:00:00+00:00' WHERE id=?", f["id"])
    state.repo.soft_delete(1, a["id"])
    state.purge_trash()
    assert client.get(f"/api/v1/items/{f['id']}").status_code == 404
    assert client.get(f"/api/v1/items/{a['id']}").status_code == 200  # recent trash survives
    assert list(state.settings.upload_dir.iterdir()) == []
    # permanent delete
    assert client.delete(f"/api/v1/items/{a['id']}/permanent").status_code == 200
    assert client.get(f"/api/v1/items/{a['id']}").status_code == 404


def test_tags_api(client, cap):
    it = cap("hello #work")
    tags = {t["name"]: t for t in client.get("/api/v1/tags").json()["tags"]}
    assert tags["work"]["count"] == 1 and tags["web"]["count"] == 1
    assert client.post("/api/v1/tags", json={"name": "Ideas", "color": "#ff0000"}).json()["name"] == "ideas"
    assert client.post("/api/v1/tags", json={"name": "ideas"}).status_code == 409
    assert client.post("/api/v1/tags", json={"name": "x", "color": "red"}).status_code == 422
    tid = tags["work"]["id"]
    r = client.patch(f"/api/v1/tags/{tid}", json={"name": "job", "color": "#00ff00"}).json()
    assert r["name"] == "job" and r["color"] == "#00ff00"
    assert len(client.get("/api/v1/items?tag=job").json()["items"]) == 1
    assert client.patch(f"/api/v1/tags/{tid}", json={"name": "ideas"}).status_code == 409
    assert client.delete(f"/api/v1/tags/{tid}").status_code == 200
    assert client.get(f"/api/v1/items/{it['id']}").status_code == 200  # item kept
    assert "job" not in tagnames(client.get(f"/api/v1/items/{it['id']}").json())
    assert client.delete(f"/api/v1/tags/{tid}").status_code == 404


# ---------- checklists ----------
def test_dash_lines_become_checklist(cap):
    it = cap("- eggs\n- [x] milk\n* bread")
    assert it["kind"] == "checklist" and "checklist" in tagnames(it)
    assert [(c["text"], c["done"]) for c in it["checklist"]] == [("eggs", False), ("milk", True), ("bread", False)]
    assert cap("- just one")["kind"] == "note"  # a single dash line stays a note
    assert cap("a\n- b")["kind"] == "note"
    assert cap("one\ntwo", kind="checklist")["kind"] == "checklist"


def test_checklist_ops(client, cap):
    it = cap("- a\n- b")
    base = f"/api/v1/items/{it['id']}/checklist"
    a = it["checklist"][0]["id"]
    assert client.post(f"{base}/{a}/toggle").json()["checklist"][0]["done"] is True
    assert client.post(f"{base}/{a}/toggle").json()["checklist"][0]["done"] is False
    assert client.patch(f"{base}/{a}", json={"text": "A!", "done": True}).json()["checklist"][0] == \
        {"id": a, "text": "A!", "done": True, "position": 0, "parent_id": None}
    added = client.post(base, json={"text": "c"}).json()
    assert [c["text"] for c in added["checklist"]] == ["A!", "b", "c"]
    assert client.delete(f"{base}/{a}").json()["checklist"][0]["text"] == "b"
    assert client.post(f"{base}/9999/toggle").status_code == 404
    note = cap("plain")
    assert client.post(f"/api/v1/items/{note['id']}/checklist", json={"text": "x"}).status_code == 422


def test_convert_note_checklist_roundtrip(client, cap):
    n = cap("line one\nline two\n- line three")
    c = client.post(f"/api/v1/items/{n['id']}/convert", json={"to": "checklist"}).json()
    assert c["kind"] == "checklist" and [x["text"] for x in c["checklist"]][:2] == ["line one", "line two"]
    assert "checklist" in tagnames(c) and "note" not in tagnames(c)
    client.post(f"/api/v1/items/{n['id']}/checklist/{c['checklist'][0]['id']}/toggle")
    back = client.post(f"/api/v1/items/{n['id']}/convert", json={"to": "note"}).json()
    assert back["kind"] == "note" and back["checklist"] == []
    assert back["body"].splitlines()[0] == "- [x] line one"
    assert "note" in tagnames(back)
    assert client.post(f"/api/v1/items/{n['id']}/convert", json={"to": "pdf"}).status_code == 422


def _hits(client, q):
    return [i["id"] for i in client.get("/api/v1/items", params={"q": q}).json()["items"]]


def test_search_follows_note_edit(client, cap):
    it = cap("zebracrossing xylophone")
    assert it["id"] in _hits(client, "zebracrossing")
    assert client.patch(f"/api/v1/items/{it['id']}?sync=true", json={"title": "T", "body": "quokkaparade festival"}).status_code == 200
    assert it["id"] in _hits(client, "quokkaparade")
    assert it["id"] not in _hits(client, "zebracrossing")


def test_search_follows_checklist_rename(client, cap):
    it = cap("- a\n- b")
    base = f"/api/v1/items/{it['id']}/checklist"
    assert client.patch(f"{base}/{it['checklist'][0]['id']}?sync=true", json={"text": "marmalade"}).status_code == 200
    assert it["id"] in _hits(client, "marmalade")
