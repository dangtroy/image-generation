import io
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

import pytest

HOME = Path(tempfile.mkdtemp())
os.environ["REMIGE_STUDIO_HOME"] = str(HOME)
for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
    os.environ.pop(name, None)
os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"
sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent)]

import fake_gemini  # noqa: E402

server = fake_gemini.serve()
os.environ["GOOGLE_GEMINI_BASE_URL"] = "http://127.0.0.1:%d" % server.server_address[1]

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from studio import config, db  # noqa: E402
from studio.app import app  # noqa: E402

SECRET = "AIzaTestSecret123"
client = TestClient(app, base_url="http://localhost:4747")


@pytest.fixture(autouse=True)
def fresh():
    (HOME / ".env").write_text("GEMINI_API_KEY=%s\n" % SECRET)
    config.save_key(None)
    fake_gemini.requests.clear()


def generate(prompt="feather crest", **extra):
    body = {"prompt": prompt, "model": "gemini-3.1-flash-image", "aspect": "4:5", "size": "2K", "count": 1, **extra}
    reply = client.post("/api/generations", json=body)
    assert reply.status_code == 200, reply.text
    return finish(reply.json())


def finish(images):
    ids = ",".join(str(i["id"]) for i in images)
    for _ in range(200):
        now = client.get("/api/images/status?ids=" + ids).json()
        if all(i["status"] != "pending" for i in now):
            return now
        time.sleep(0.05)
    raise AssertionError("still pending")


def png(size=(40, 30), fmt="PNG"):
    out = io.BytesIO()
    Image.effect_noise(size, 60).convert("RGB").save(out, fmt)
    return out.getvalue()


def upload(data, name="ref.png"):
    return client.post("/api/refs", files=[("files", (name, data, "image/png"))])


def test_text_to_image_sends_ratio_and_resolution():
    images = generate(count=3)
    assert [i["status"] for i in images] == ["done"] * 3
    assert len(fake_gemini.requests) == 3
    sent = fake_gemini.requests[0]
    assert "gemini-3.1-flash-image" in sent["path"] and sent["key"] == SECRET
    assert sent["body"]["generationConfig"]["imageConfig"] == {"aspectRatio": "4:5", "imageSize": "2K"}
    assert client.get(images[0]["thumb"]).status_code == 200


def test_auto_ratio_is_left_to_the_model():
    generate(aspect="auto")
    assert fake_gemini.requests[0]["body"]["generationConfig"]["imageConfig"] == {"imageSize": "2K"}


def test_editing_with_several_references_and_regenerate():
    refs = [upload(png()).json()[0]["id"], upload(png(fmt="GIF"), "b.gif").json()[0]["id"]]
    image = generate(refs=refs)[0]
    parts = fake_gemini.requests[0]["body"]["contents"][0]["parts"]
    assert len(parts) == 3 and parts[-1]["text"].startswith("feather crest")
    assert {p["inlineData"]["mimeType"] for p in parts[:2]} == {"image/png"}
    again = finish(client.post("/api/images/%d/regenerate" % image["id"]).json())[0]
    assert again["id"] != image["id"] and [r["id"] for r in again["refs"]] == refs


def test_result_can_be_reference_and_download_is_original():
    image = generate()[0]
    ref = client.post("/api/images/%d/reference" % image["id"]).json()
    assert generate(refs=[ref["id"]])[0]["status"] == "done"
    reply = client.get("/api/images/%d/download" % image["id"])
    assert "attachment" in reply.headers["content-disposition"]
    assert reply.content == next(config.IMAGES.glob("remige-%05d.*" % image["id"])).read_bytes()


def test_large_reference_is_scaled_before_sending():
    data = png((3600, 3600))
    assert len(data) > 6 * 1024 * 1024
    generate(refs=[upload(data).json()[0]["id"]])
    sent = fake_gemini.requests[0]["body"]["contents"][0]["parts"][0]["inlineData"]
    assert sent["mimeType"] == "image/jpeg"


def test_bad_upload():
    assert upload(b"not an image").status_code == 400


@pytest.mark.parametrize("prompt,kind,phrase", [
    ("freetier", "billing", "same Google project as your credit"),
    ("blocked", "blocked", "safety filter"),
    ("textonly", "empty", "Which bird?"),
])
def test_failures_explain_themselves(prompt, kind, phrase):
    image = generate(prompt)[0]
    assert image["status"] == "failed" and image["error_kind"] == kind and phrase in image["error"]
    assert len(fake_gemini.requests) == 1


def test_options_are_validated():
    base = {"prompt": "x", "model": "gemini-3-pro-image", "aspect": "1:1", "size": "1K", "count": 1}
    for change in ({"size": "512"}, {"aspect": "8:1"}, {"model": "nope"}, {"prompt": "  "}):
        assert client.post("/api/generations", json={**base, **change}).status_code == 400
    assert client.post("/api/generations", json={**base, "count": 9}).status_code == 422
    assert not fake_gemini.requests


def test_save_delete_restore_and_purge():
    image = generate()[0]
    path = "/api/images/%d" % image["id"]
    assert client.patch(path, json={"saved": True}).json()["saved"]
    assert image["id"] in [i["id"] for i in client.get("/api/images?view=saved").json()["images"]]
    client.delete(path)
    assert client.post(path + "/regenerate").status_code == 404
    assert client.post(path + "/restore").json()["saved"]
    client.delete(path)
    db.init()
    assert not list(config.IMAGES.glob("remige-%05d.*" % image["id"]))


def test_projects():
    project = client.post("/api/projects", json={"name": "Drop 01"}).json()["id"]
    image = generate(project_id=project)[0]
    assert len(client.get("/api/images?view=project&project=%d" % project).json()["images"]) == 1
    client.delete("/api/projects/%d" % project)
    kept = client.get("/api/images/status?ids=%d" % image["id"]).json()[0]
    assert kept["project_id"] is None and kept["status"] == "done"


def test_paging():
    generate(count=5)
    first = client.get("/api/images?limit=2").json()
    second = client.get("/api/images?limit=2&before=%d" % first["images"][-1]["id"]).json()
    assert first["more"] and second["images"][0]["id"] < first["images"][-1]["id"]


def test_interrupted_jobs_are_marked_on_restart():
    image = generate()[0]
    with db.connect() as conn:
        conn.execute("UPDATE images SET status='pending' WHERE id=?", (image["id"],))
    db.init()
    assert client.get("/api/images/status?ids=%d" % image["id"]).json()[0]["error_kind"] == "interrupted"


def test_key_never_reaches_the_browser_and_env_is_untouched():
    before = (HOME / ".env").read_bytes()
    assert client.put("/api/settings/key", json={"key": "AIzaOther"}).json() == {"key_source": "settings"}
    assert "AIzaOther" not in client.get("/api/state").text and SECRET not in client.get("/api/state").text
    assert oct(config.SETTINGS_FILE.stat().st_mode & 0o777) == "0o600"
    assert (HOME / ".env").read_bytes() == before
    assert client.delete("/api/settings/key").json() == {"key_source": ".env"}
    for path in ("/.env", "/files/images/../../settings.json", "/files/images/%2e%2e/settings.json", "/%2e%2e/%2e%2e/.env"):
        assert client.get(path).status_code == 404


def test_bad_key_is_refused_and_missing_key_is_reported():
    assert client.put("/api/settings/key", json={"key": "BAD"}).status_code == 400
    assert config.find_key()[1] == ".env"
    (HOME / ".env").write_text("GEMINI_API_KEY=your_api_key_here\n")
    assert client.get("/api/state").json()["key_source"] is None
    assert client.post("/api/settings/check").json()["ok"] is False


@pytest.mark.parametrize("line", [
    "GEMINI_API_KEY=abc", "export GEMINI_API_KEY='abc'", '\ufeffGEMINI_API_KEY = "abc" # mine', "GOOGLE_API_KEY=abc # mine",
])
def test_env_formats(line):
    (HOME / ".env").write_text("# c\n" + line if not line.startswith("\ufeff") else line, encoding="utf-8")
    assert config.find_key() == ("abc", ".env")


def test_other_websites_are_refused():
    assert client.get("/api/state", headers={"host": "evil.example"}).status_code == 403
    assert client.post("/api/projects", json={"name": "x"}, headers={"origin": "https://evil.example"}).status_code == 403


def test_tee_artwork_exports_as_print_file():
    image = generate(model="gemini-3-pro-image", size="4K", tee="dark")[0]
    sent = fake_gemini.requests[0]["body"]["contents"][0]["parts"][-1]["text"]
    assert "pure black" in sent and "Artwork: feather crest\n" in sent
    assert image["prompt"] == "feather crest" and image["tee"] == "dark"
    again = finish(client.post("/api/images/%d/regenerate" % image["id"]).json())[0]
    assert again["tee"] == "dark"

    reply = client.get("/api/images/%d/print?size=front" % image["id"])
    art = Image.open(io.BytesIO(reply.content))
    assert art.mode == "RGBA" and round(art.info["dpi"][0]) == 300
    assert art.width <= 3600 and art.height <= 4800 and (art.width == 3600 or art.height == 4800)
    assert art.getpixel((0, art.height - 1))[3] == 0 and art.getchannel("A").getextrema()[1] == 255
    assert "print-" in reply.headers["content-disposition"]


def test_knock_out_leaves_no_halo():
    from studio import printfile
    ink, back = (230, 60, 40), (0, 0, 0)
    image = Image.new("RGB", (100, 100), back)
    image.paste(ink, (20, 20, 80, 80))
    image.paste(back, (40, 40, 60, 60))  # a hole inside the art, like the middle of an O
    image.paste((23, 6, 4), (19, 20, 20, 80))  # 10% blended edge
    out = printfile.knock_out(image)
    assert out.getpixel((50, 50))[3] == 0 and out.getpixel((30, 30)) == ink + (255,)
    on_black = Image.alpha_composite(Image.new("RGBA", out.size, (0, 0, 0, 255)), out)
    assert max(abs(a - b) for a, b in zip(on_black.getpixel((19, 50)), (23, 6, 4))) <= 2


def test_uneven_background_is_refused_but_can_be_kept():
    image = generate(size="512")[0]
    noisy = next(config.IMAGES.glob("remige-%05d.*" % image["id"]))
    noisy.write_bytes(png((400, 500)))
    path = "/api/images/%d/print" % image["id"]
    assert client.get(path).status_code == 422
    assert Image.open(io.BytesIO(client.get(path + "?remove=false").content)).mode == "RGB"


def test_older_library_is_upgraded():
    with db.connect() as conn:
        for name in db.ADDED_COLUMNS:
            conn.execute("ALTER TABLE generations DROP COLUMN " + name)
        conn.execute("DROP TABLE styles")
    db.init()
    assert generate(tee="light")[0]["tee"] == "light"


def sent_parts(at=0):
    return fake_gemini.requests[at]["body"]["contents"][0]["parts"]


def make_style(n):
    refs = [upload(png((20 + i, 20))).json()[0]["id"] for i in range(n)]
    return client.post("/api/styles", json={"name": "Crests", "guide": "Bold linework.", "refs": refs}).json()["id"]


@pytest.mark.parametrize("model,limit", [("gemini-3.1-flash-image", 6), ("gemini-3-pro-image", 3)])
def test_style_board_steers_generation(model, limit):
    style = make_style(8)
    content = upload(png((90, 90))).json()[0]["id"]
    assert generate(model=model, style_id=style, refs=[content])[0]["status"] == "done"
    parts = sent_parts()
    assert len(parts) == 1 + limit + 1
    text = parts[-1]["text"]
    assert "images 2 to %d as style references" % (limit + 1) in text
    assert "Bold linework." in text and "\n\nfeather crest\n" in text


def test_style_never_exceeds_reference_limit():
    refs = [upload(png((50 + i, 20))).json()[0]["id"] for i in range(14)]
    generate(style_id=make_style(3), refs=refs)
    assert len(sent_parts()) == 15 and "style references" not in sent_parts()[-1]["text"]


def test_style_is_described_edited_and_deleted():
    style = make_style(2)
    saved = next(x for x in client.get("/api/state").json()["styles"] if x["id"] == style)
    ids = [r["id"] for r in saved["refs"]]
    guide = client.post("/api/styles/describe", json={"refs": ids}).json()["guide"]
    assert guide.startswith("Bold single-weight") and "gemini-3.8-flash" in fake_gemini.requests[-1]["path"]
    client.put("/api/styles/%d" % style, json={"name": "New", "guide": guide, "refs": ids[:1]})
    image = generate(style_id=style)[0]
    client.delete("/api/styles/%d" % style)
    again = finish(client.post("/api/images/%d/regenerate" % image["id"]).json())[0]
    assert again["status"] == "done"
    assert client.post("/api/styles", json={"name": "Empty"}).status_code == 400


def test_import_then_iterate_keeps_the_family_together():
    data = png((300, 200))
    reply = client.post("/api/import", files=[("files", ("My sketch.png", data, "image/png"))])
    imported = reply.json()[0]
    assert imported["status"] == "done" and imported["imported"] and imported["prompt"] == "My sketch"
    path = "/api/images/%d" % imported["id"]
    assert client.get(path + "/download").content == data
    assert client.post(path + "/regenerate").status_code == 400

    options = {"model": "gemini-3.1-flash-image", "size": "1K"}
    first = finish(client.post(path + "/iterate", json={"mode": "change", "prompt": "make it green", "count": 2, **options}).json())
    assert len(sent_parts()) == 2 and "Change: make it green\n" in sent_parts()[-1]["text"]
    second = finish(client.post("/api/images/%d/iterate" % first[0]["id"], json={"mode": "similar", "count": 1, **options}).json())[0]
    assert second["status"] == "done" and "same collection" in sent_parts(2)[-1]["text"]
    expected = [imported["id"], *sorted(i["id"] for i in first), second["id"]]
    for member in (imported["id"], second["id"]):
        assert [i["id"] for i in client.get("/api/images/%d/family" % member).json()] == expected
    assert client.post(path + "/iterate", json={"mode": "change", "prompt": " ", "count": 1, **options}).status_code == 400


def test_iterating_keeps_shape_and_tee_background():
    image = generate(aspect="1:4", tee="light")[0]
    path = "/api/images/%d/iterate" % image["id"]
    body = {"mode": "change", "prompt": "bolder", "count": 1, "size": "1K"}
    finish(client.post(path, json={**body, "model": "gemini-3.1-flash-image"}).json())
    assert fake_gemini.requests[1]["body"]["generationConfig"]["imageConfig"]["aspectRatio"] == "1:4"
    assert "pure white" not in sent_parts(1)[-1]["text"] and "solid white (#FFFFFF)" in sent_parts(1)[-1]["text"]
    changed = finish(client.post(path, json={**body, "model": "gemini-3-pro-image"}).json())[0]
    assert changed["aspect"] == "auto" and changed["tee"] == "light"


@pytest.mark.parametrize("prompt,mode,expected", [
    ("a feather", None, "must contain no text"),
    ("a feather. No text, no other objects.", None, "must contain no text"),
    ('crest with "REMIGE" below', None, 'exactly: "REMIGE"'),
    ("crest that says REMIGE", None, "only the wording described"),
    ("thicker lines", "change", "Do not add any new text"),
    ("remove the text", "change", "Do not add any new text"),
    ('remove the word "SMASH"', "change", "Do not add any new text"),
    ("a feather", "similar", "must contain no text"),
])
def test_wording_is_off_unless_asked_for(prompt, mode, expected):
    from studio import gemini
    for tee in (None, "dark"):
        assert expected in gemini.compose(prompt, tee, mode).split("\n\n")[-1]


FLASH = "gemini-3.1-flash-image"


def shoot(**extra):
    body = {"scenes": ["courtside"], "light": "flash", "model": FLASH, "aspect": "4:5", "size": "1K", "count": 1, **extra}
    reply = client.post("/api/shoots", json=body)
    assert reply.status_code == 200, reply.text
    return finish(reply.json())


def test_shoot_makes_every_shot_and_lists_only_lifestyle():
    art = generate()[0]
    product = upload(png(), "tee.png").json()[0]["id"]
    photos = shoot(scenes=["courtside", "food"], count=2, refs=[product], direction="rainy night")
    assert sorted(p["scene"] for p in photos) == ["courtside", "courtside", "food", "food"]
    listed = [i["id"] for i in client.get("/api/images?view=lifestyle").json()["images"]]
    assert listed[:4] == sorted((p["id"] for p in photos), reverse=True) and art["id"] not in listed
    texts = [sent_parts(n)[-1]["text"] for n in range(1, 5)]
    assert all("garment in image 1" in t and "Also: rainy night" in t for t in texts)
    assert all("must contain no text" not in t and "already printed on the garment" in t for t in texts)
    assert sum("restaurant" in t for t in texts) == 2


@pytest.mark.parametrize("bad", [{"scenes": []}, {"scenes": ["moon"]}, {"light": "disco"}, {"count": 5}, {"size": "9K"}])
def test_shoot_rejects_bad_choices(bad):
    body = {"scenes": ["grip"], "light": "flash", "model": FLASH, "aspect": "4:5", "size": "1K", "count": 1, **bad}
    assert client.post("/api/shoots", json=body).status_code in (400, 422)
    assert not fake_gemini.requests


def test_photo_is_graded_and_the_original_is_kept():
    photo = shoot()[0]
    path = "/api/images/%d/download" % photo["id"]
    graded, original = client.get(path), client.get(path + "?ungraded=true")
    assert graded.headers["content-type"] == "image/jpeg" and original.headers["content-type"] == "image/png"
    assert Image.open(io.BytesIO(graded.content)).size == Image.open(io.BytesIO(original.content)).size
    assert "no graphic and no logo" in sent_parts()[-1]["text"]


def test_follow_ups_use_the_ungraded_photo_and_resend_the_product():
    import base64
    product = upload(png(), "tee.png").json()[0]["id"]
    photo = shoot(refs=[product])[0]
    original = client.get("/api/images/%d/download?ungraded=true" % photo["id"]).content
    body = {"mode": "change", "prompt": "crop closer", "count": 1, "model": FLASH, "size": "1K", "style_id": None}
    first = finish(client.post("/api/images/%d/iterate" % photo["id"], json=body).json())[0]
    assert first["scene"] == "courtside" and len(sent_parts(1)) == 3
    sent = sent_parts(1)[0]["inlineData"]["data"].replace("-", "+").replace("_", "/")  # SDKs use the URL-safe alphabet
    assert base64.b64decode(sent) == original
    text = sent_parts(1)[-1]["text"]
    assert "Change: crop closer" in text and "garment in image 2" in text
    finish(client.post("/api/images/%d/iterate" % first["id"], json={**body, "mode": "similar", "prompt": ""}).json())
    assert len(sent_parts(2)) == 3 and "different frame" in sent_parts(2)[-1]["text"]
    again = finish(client.post("/api/images/%d/regenerate" % photo["id"]).json())[0]
    assert again["scene"] == "courtside" and again["light"] == "flash"


def test_grade_matches_the_brand_book(monkeypatch):
    from studio import lifestyle
    monkeypatch.setattr(lifestyle, "GRAIN", 0)

    def grade(*rgb):
        return lifestyle.finish(Image.new("RGB", (64, 64), rgb)).getpixel((9, 9))

    def spread(rgb):
        return max(rgb) - min(rgb)
    black, white = grade(0, 0, 0), grade(255, 255, 255)
    assert min(black) > 8 and black[2] > black[0]          # lifted and slightly cool
    assert 235 < max(white) < 255 and white[0] > white[2]  # soft and slightly warm
    assert spread(grade(180, 40, 40)) > 0.8 * 140           # reds stay
    assert spread(grade(40, 60, 180)) < 0.8 * 140           # everything else calms down
    lifestyle.CUBE.write_text("LUT_3D_SIZE 2\n" + "\n".join("0.5 0.5 0.5" for _ in range(8)))
    try:
        assert grade(255, 0, 0) == (128, 128, 128)
        lifestyle.CUBE.write_text("not a lut")
        assert grade(0, 0, 0) == black
    finally:
        lifestyle.CUBE.unlink()


def test_each_reference_is_sent_with_its_job():
    ids = [upload(png(), "%d.png" % n).json()[0]["id"] for n in range(3)]
    roles = {"style": [ids[1]], "composition": [ids[2]], "product": [ids[1]]}
    image = generate(refs=[ids[0]], roles=roles)[0]
    parts = sent_parts()
    text = parts[-1]["text"]
    assert len(parts) == 4  # an image with two jobs is only sent once
    assert "Style, from image 2:" in text and "Composition, from image 3:" in text and "Product, from image 2:" in text
    assert text.index("Style, from") < text.index("feather crest") < text.index("must contain no text")
    assert image["roles"] == roles
    finish(client.post("/api/images/%d/regenerate" % image["id"]).json())
    assert sent_parts(1)[-1]["text"] == text
    finish(client.post("/api/images/%d/iterate" % image["id"], json={"mode": "similar", "count": 1, "model": FLASH, "size": "1K"}).json())
    assert "has a job" not in sent_parts(2)[-1]["text"]
    generate()
    assert "has a job" not in sent_parts(3)[-1]["text"]


def test_roles_are_limited():
    ids = [upload(png(), "%d.png" % n).json()[0]["id"] for n in range(2)]
    body = {"prompt": "x", "model": FLASH, "aspect": "1:1", "size": "1K", "count": 1}
    assert client.post("/api/generations", json={**body, "roles": {"composition": ids}}).status_code == 400
    assert client.post("/api/generations", json={**body, "roles": {"mood": ids}}).status_code == 422
    assert client.post("/api/generations", json={**body, "roles": {"style": ["missing"]}}).status_code == 400


def test_a_saved_style_leaves_room_for_the_picked_one():
    board = [upload(png(), "b%d.png" % n).json()[0]["id"] for n in range(5)]
    style = client.post("/api/styles", json={"name": "Board", "guide": "ink", "refs": board}).json()["id"]
    picked = upload(png(), "p.png").json()[0]["id"]
    generate(model="gemini-3-pro-image", size="1K", style_id=style, roles={"style": [picked]})
    assert len(sent_parts()) == 1 + 1 + 2  # Pro takes three style references in all
    assert "images 2 to 3 as style references" in sent_parts()[-1]["text"]
