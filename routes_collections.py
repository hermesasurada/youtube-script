"""라우트: 영상 모음 — 채널 팝업 '영상 모음' 탭 자료(/collections/members)와 공개 사본 렌더(/collection/<slug>/public-render).

모음 페이지(/collections, /collection/<slug>, /collection/<slug>/items)는 2026-12-09 사용자 지시로 지웠다.
"""
from flask import abort, render_template
from yt_web import app
import collection_publish
import collections_view
import yt_core


@app.route("/collections/members")
def collections_members():
    """이력 화면 채널 팝업의 '영상 모음' 탭(2026-11-22) — 모음마다 이름과 이력 id 목록, 행사 시작일 최신순."""
    out = []
    for slug in collections_view.newest_first():
        c = collections_view.COLLECTIONS[slug]
        data = collections_view.items(slug) or {}
        ids = [it["item_id"] for d in data.get("days", []) for it in d["items"] if it.get("item_id")]
        out.append({"slug": slug, "title": c["title"], "subtitle": c.get("subtitle", ""), "item_ids": ids})
    return yt_core._json({"collections": out})


@app.route("/collection/<slug>/public-render")
def collection_public_render(slug):
    # 공개 사본용(collection_publish.py가 헤드리스 크롬으로 연다) — 공개로 지정한 모음만
    if slug not in collection_publish.public_slugs():
        abort(404)
    return render_template("collection_render.html", payload=collection_publish.render_payload(slug))
