"""Local web server for the studio."""
from __future__ import annotations

import hashlib
import io
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from typing import List, Literal, Optional
from urllib.parse import urlsplit

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps
from pydantic import BaseModel, Field

from . import config, db, gemini, printfile

log = logging.getLogger("studio")
workers = ThreadPoolExecutor(max_workers=4, thread_name_prefix="generate")

EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
FORMATS = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}
MAX_UPLOAD = 40 * 1024 * 1024
SEND_LIMIT = 6 * 1024 * 1024  # larger references are scaled down before sending
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}

app = FastAPI(title="REMIGE Studio", docs_url=None, redoc_url=None, openapi_url=None)
db.init()


@app.middleware("http")
async def local_only(request: Request, call_next):
    """Stop other websites open in the browser from reaching the studio."""
    host = request.headers.get("host", "")
    if re.sub(r":\d+$", "", host) not in LOCAL_HOSTS:
        return JSONResponse({"detail": "The studio only answers on this computer."}, 403)
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD") and origin and urlsplit(origin).netloc != host:
        return JSONResponse({"detail": "Request came from another site."}, 403)
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    if not request.url.path.startswith("/files/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


# ---------- shapes ----------

class GenerateIn(BaseModel):
    prompt: str = Field(max_length=20000)
    model: str
    aspect: str
    size: str
    count: int = Field(ge=1, le=config.MAX_VARIATIONS)
    refs: List[str] = Field(default_factory=list, max_length=config.MAX_REFERENCES)
    project_id: Optional[int] = None
    tee: Optional[Literal["dark", "light"]] = None


class ImagePatch(BaseModel):
    saved: Optional[bool] = None
    project_id: Optional[int] = None


class ProjectIn(BaseModel):
    name: str = Field(max_length=80)


class DefaultsIn(BaseModel):
    model: str
    aspect: str
    size: str
    count: int = Field(ge=1, le=config.MAX_VARIATIONS)


class KeyIn(BaseModel):
    key: str = Field(max_length=500)


IMAGE_SQL = (
    "SELECT i.*, g.prompt, g.model, g.aspect, g.size, g.refs, g.tee FROM images i "
    "JOIN generations g ON g.id = i.generation_id "
)


def ref_out(row) -> dict:
    return {"id": row["id"], "name": row["name"], "url": "/files/refs/" + row["id"] + ".webp"}


def images_out(conn, rows) -> list:
    wanted = {ref for row in rows for ref in json.loads(row["refs"])}
    known = {}
    if wanted:
        marks = ",".join("?" * len(wanted))
        for ref in conn.execute("SELECT * FROM refs WHERE id IN (%s)" % marks, list(wanted)):
            known[ref["id"]] = ref_out(ref)
    result = []
    for row in rows:
        done = row["status"] == "done"
        result.append({
            "id": row["id"], "status": row["status"], "error": row["error"], "error_kind": row["error_kind"],
            "project_id": row["project_id"], "saved": bool(row["saved"]), "created_at": row["created_at"],
            "width": row["width"], "height": row["height"], "prompt": row["prompt"], "model": row["model"],
            "aspect": row["aspect"], "size": row["size"], "tee": row["tee"],
            "refs": [known[r] for r in json.loads(row["refs"]) if r in known],
            "url": "/files/images/" + row["file"] if done else None,
            "thumb": "/files/thumbs/%d.webp" % row["id"] if done else None,
        })
    return result


def get_image(conn, image_id: int, deleted: int = 0):
    row = conn.execute(IMAGE_SQL + "WHERE i.id=? AND i.deleted=?", (image_id, deleted)).fetchone()
    if not row:
        raise HTTPException(404, "That image no longer exists.")
    return row


def check_project(conn, project_id: Optional[int]) -> None:
    if project_id and not conn.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone():
        raise HTTPException(404, "That project no longer exists.")


def check_options(model: str, aspect: str, size: str) -> None:
    spec = config.MODELS_BY_ID.get(model)
    if not spec:
        raise HTTPException(400, "Unknown model.")
    if aspect != "auto" and aspect not in spec["ratios"]:
        raise HTTPException(400, "%s doesn't support %s." % (spec["name"], aspect))
    if size not in spec["sizes"]:
        raise HTTPException(400, "%s doesn't support %s." % (spec["name"], size))


# ---------- images on disk ----------

def make_thumb(image: Image.Image, path) -> None:
    small = ImageOps.exif_transpose(image)
    small.thumbnail((900, 1800))
    if small.mode not in ("RGB", "RGBA"):
        small = small.convert("RGBA")
    small.save(path, "WEBP", quality=84)


def load_reference(row) -> tuple:
    data = (config.REFS / row["file"]).read_bytes()
    if len(data) <= SEND_LIMIT:
        return data, row["mime"]
    image = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
    image.thumbnail((3072, 3072))
    out = io.BytesIO()
    if image.mode in ("RGBA", "LA", "P"):
        image.convert("RGBA").save(out, "WEBP", quality=95)
        return out.getvalue(), "image/webp"
    image.convert("RGB").save(out, "JPEG", quality=95)
    return out.getvalue(), "image/jpeg"


def store_reference(conn, data: bytes, name: str) -> dict:
    ref_id = hashlib.sha256(data).hexdigest()[:20]
    row = conn.execute("SELECT * FROM refs WHERE id=?", (ref_id,)).fetchone()
    if row:
        return ref_out(row)
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except Exception:
        raise HTTPException(400, "Couldn't read “%s”. Use a PNG, JPG or WebP image." % name)
    mime = FORMATS.get(image.format or "")
    if not mime:
        out = io.BytesIO()
        image.convert("RGBA").save(out, "PNG")
        data, mime = out.getvalue(), "image/png"
    filename = "%s.original.%s" % (ref_id, EXTENSIONS[mime])
    (config.REFS / filename).write_bytes(data)
    make_thumb(image, config.REFS / (ref_id + ".webp"))
    conn.execute(
        "INSERT OR IGNORE INTO refs (id, name, file, mime, width, height) VALUES (?,?,?,?,?,?)",
        (ref_id, name[:200], filename, mime, image.width, image.height),
    )
    return ref_out(conn.execute("SELECT * FROM refs WHERE id=?", (ref_id,)).fetchone())


# ---------- generation ----------

def run_job(image_id: int) -> None:
    try:
        with db.connect() as conn:
            row = conn.execute(IMAGE_SQL + "WHERE i.id=?", (image_id,)).fetchone()
            if not row or row["deleted"]:
                return
            refs = [conn.execute("SELECT * FROM refs WHERE id=?", (r,)).fetchone() for r in json.loads(row["refs"])]
        key, _ = config.find_key()
        if not key:
            raise gemini.StudioError("key", "No API key found. Add one in Settings.")
        data, mime = gemini.generate_image(
            key, row["model"], gemini.with_tee_brief(row["prompt"], row["tee"]), row["aspect"], row["size"], [load_reference(r) for r in refs]
        )
        # Keep Google's bytes exactly as delivered, even if a preview can't be made.
        filename = "remige-%05d.%s" % (image_id, EXTENSIONS.get(mime, "png"))
        (config.IMAGES / filename).write_bytes(data)
        image = Image.open(io.BytesIO(data))
        make_thumb(image, config.THUMBS / ("%d.webp" % image_id))
        with db.connect() as conn:
            conn.execute(
                "UPDATE images SET status='done', file=?, mime=?, width=?, height=? WHERE id=?",
                (filename, mime, image.width, image.height, image_id),
            )
    except Exception as exc:  # noqa: BLE001 - a job must always end in a visible state
        problem = gemini.explain(exc)
        log.warning("Image %s failed: %s (%s)", image_id, problem.kind, type(exc.__cause__ or exc).__name__)
        with db.connect() as conn:
            conn.execute(
                "UPDATE images SET status='failed', error=?, error_kind=? WHERE id=?",
                (problem.message, problem.kind, image_id),
            )


def start(prompt, model, aspect, size, refs, project_id, count, tee) -> list:
    if not config.find_key()[0]:
        raise HTTPException(409, "Add your Google API key in Settings first.")
    with db.connect() as conn:
        check_project(conn, project_id)
        for ref in refs:
            if not conn.execute("SELECT 1 FROM refs WHERE id=?", (ref,)).fetchone():
                raise HTTPException(400, "A reference image is missing. Add it again.")
        stamp = db.now()
        generation = conn.execute(
            "INSERT INTO generations (prompt, model, aspect, size, refs, tee, created_at) VALUES (?,?,?,?,?,?,?)",
            (prompt, model, aspect, size, json.dumps(refs), tee, stamp),
        ).lastrowid
        ids = [
            conn.execute(
                "INSERT INTO images (generation_id, project_id, created_at) VALUES (?,?,?)",
                (generation, project_id, stamp),
            ).lastrowid
            for _ in range(count)
        ]
        rows = conn.execute(IMAGE_SQL + "WHERE i.generation_id=? ORDER BY i.id DESC", (generation,)).fetchall()
        result = images_out(conn, rows)
    for image_id in ids:
        workers.submit(run_job, image_id)
    return result


@app.post("/api/generations")
def create_generation(body: GenerateIn):
    prompt = body.prompt.strip()
    if not prompt:
        raise HTTPException(400, "Write a prompt first.")
    check_options(body.model, body.aspect, body.size)
    return start(prompt, body.model, body.aspect, body.size, list(dict.fromkeys(body.refs)), body.project_id, body.count, body.tee)


@app.post("/api/images/{image_id}/regenerate")
def regenerate(image_id: int):
    with db.connect() as conn:
        row = get_image(conn, image_id)
    return start(row["prompt"], row["model"], row["aspect"], row["size"], json.loads(row["refs"]), row["project_id"], 1, row["tee"])


# ---------- images ----------

@app.get("/api/images")
def list_images(view: str = "recent", project: Optional[int] = None, before: Optional[int] = None, limit: int = 60):
    where, args = ["i.deleted=0"], []
    if view == "saved":
        where.append("i.saved=1")
    elif view == "project":
        where.append("i.project_id=?")
        args.append(project)
    if before:
        where.append("i.id<?")
        args.append(before)
    limit = max(1, min(limit, 200))
    with db.connect() as conn:
        rows = conn.execute(
            IMAGE_SQL + "WHERE " + " AND ".join(where) + " ORDER BY i.id DESC LIMIT ?", args + [limit + 1]
        ).fetchall()
        return {"images": images_out(conn, rows[:limit]), "more": len(rows) > limit}


@app.get("/api/images/status")
def image_status(ids: str):
    wanted = [int(i) for i in ids.split(",") if i.isdigit()][:200]
    if not wanted:
        return []
    with db.connect() as conn:
        rows = conn.execute(
            IMAGE_SQL + "WHERE i.deleted=0 AND i.id IN (%s)" % ",".join("?" * len(wanted)), wanted
        ).fetchall()
        return images_out(conn, rows)


@app.patch("/api/images/{image_id}")
def update_image(image_id: int, body: ImagePatch):
    with db.connect() as conn:
        get_image(conn, image_id)
        if body.saved is not None:
            conn.execute("UPDATE images SET saved=? WHERE id=?", (int(body.saved), image_id))
        if "project_id" in body.model_fields_set:
            check_project(conn, body.project_id)
            conn.execute("UPDATE images SET project_id=? WHERE id=?", (body.project_id, image_id))
        return images_out(conn, [get_image(conn, image_id)])[0]


@app.delete("/api/images/{image_id}")
def delete_image(image_id: int):
    with db.connect() as conn:
        get_image(conn, image_id)
        conn.execute("UPDATE images SET deleted=1 WHERE id=?", (image_id,))
    return {"ok": True}


@app.post("/api/images/{image_id}/restore")
def restore_image(image_id: int):
    with db.connect() as conn:
        get_image(conn, image_id, deleted=1)
        conn.execute("UPDATE images SET deleted=0 WHERE id=?", (image_id,))
        return images_out(conn, [get_image(conn, image_id)])[0]


@app.post("/api/images/{image_id}/reference")
def image_to_reference(image_id: int):
    with db.connect() as conn:
        row = get_image(conn, image_id)
        if row["status"] != "done":
            raise HTTPException(400, "That image isn't finished yet.")
        return store_reference(conn, (config.IMAGES / row["file"]).read_bytes(), row["file"])


@app.get("/api/images/{image_id}/download")
def download(image_id: int):
    with db.connect() as conn:
        row = get_image(conn, image_id)
    if row["status"] != "done":
        raise HTTPException(400, "That image isn't finished yet.")
    return FileResponse(config.IMAGES / row["file"], media_type=row["mime"], filename=row["file"])


@app.get("/api/images/{image_id}/print")
def print_file(image_id: int, size: Literal["front", "oversized", "chest"] = "front", remove: bool = True, preview: bool = False):
    with db.connect() as conn:
        row = get_image(conn, image_id)
    if row["status"] != "done":
        raise HTTPException(400, "That image isn't finished yet.")
    image = Image.open(config.IMAGES / row["file"])
    try:
        art, info = printfile.build(image, size, remove)
    except printfile.NotFlat:
        raise HTTPException(422, "The background isn't one flat color, so it can't be removed cleanly. Generate with Dark tee or Light tee on, or keep the background.")
    if preview:
        art.thumbnail((900, 900))
        out = io.BytesIO()
        art.save(out, "WEBP", quality=88)
        return Response(out.getvalue(), media_type="image/webp", headers={"X-Print": json.dumps(info)})
    name = "remige-%05d-print-%gx%gin.png" % (image_id, info["width_in"], info["height_in"])
    return Response(printfile.encode(art), media_type="image/png", headers={"Content-Disposition": 'attachment; filename="%s"' % name})


@app.post("/api/refs")
def upload_refs(files: List[UploadFile] = File(...)):
    if len(files) > config.MAX_REFERENCES:
        raise HTTPException(400, "You can use up to %d reference images." % config.MAX_REFERENCES)
    result = []
    with db.connect() as conn:
        for upload in files:
            data = upload.file.read(MAX_UPLOAD + 1)
            name = upload.filename or "Pasted image"
            if len(data) > MAX_UPLOAD:
                raise HTTPException(413, "“%s” is over 40 MB. Use a smaller file." % name)
            result.append(store_reference(conn, data, name))
    return result


# ---------- projects ----------

def project_name(body: ProjectIn) -> str:
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "Give the project a name.")
    return name


@app.post("/api/projects")
def create_project(body: ProjectIn):
    name = project_name(body)
    with db.connect() as conn:
        new_id = conn.execute("INSERT INTO projects (name, created_at) VALUES (?,?)", (name, db.now())).lastrowid
    return {"id": new_id, "name": name, "count": 0}


@app.patch("/api/projects/{project_id}")
def rename_project(project_id: int, body: ProjectIn):
    with db.connect() as conn:
        check_project(conn, project_id)
        conn.execute("UPDATE projects SET name=? WHERE id=?", (project_name(body), project_id))
    return {"ok": True}


@app.delete("/api/projects/{project_id}")
def delete_project(project_id: int):
    with db.connect() as conn:
        check_project(conn, project_id)
        conn.execute("DELETE FROM projects WHERE id=?", (project_id,))
    return {"ok": True}


# ---------- settings ----------

@app.get("/api/state")
def state():
    source = config.find_key()[1]
    with db.connect() as conn:
        projects = [dict(r) for r in conn.execute(
            "SELECT p.id, p.name, COUNT(i.id) AS count FROM projects p "
            "LEFT JOIN images i ON i.project_id=p.id AND i.deleted=0 AND i.status='done' "
            "GROUP BY p.id ORDER BY p.id DESC")]
        saved = conn.execute("SELECT COUNT(*) FROM images WHERE saved=1 AND deleted=0").fetchone()[0]
    # Only where the key came from is ever sent to the browser, never the key.
    return {
        "app": "remige-studio", "models": config.MODELS, "defaults": config.get_defaults(), "projects": projects,
        "saved": saved, "key_source": source, "library": str(config.IMAGES), "max_refs": config.MAX_REFERENCES,
    }


@app.put("/api/settings/defaults")
def set_defaults(body: DefaultsIn):
    check_options(body.model, body.aspect, body.size)
    config.save_defaults(body.model_dump())
    return config.get_defaults()


@app.put("/api/settings/key")
def set_key(body: KeyIn):
    key = body.key.strip()
    if not key or re.search(r"\s", key) or not key.isascii():
        raise HTTPException(400, "That doesn't look like an API key. Copy it again from Google AI Studio.")
    try:
        gemini.check_key(key, config.get_defaults()["model"])
    except gemini.StudioError as exc:
        if exc.kind == "key":
            raise HTTPException(400, "Google rejected that key, so it wasn't saved. Copy it again from Google AI Studio.")
    config.save_key(key)
    return {"key_source": "settings"}


@app.delete("/api/settings/key")
def remove_key():
    config.save_key(None)
    return {"key_source": config.find_key()[1]}


@app.post("/api/settings/check")
def check_connection():
    key, _ = config.find_key()
    if not key:
        return {"ok": False, "message": "No API key found."}
    try:
        gemini.check_key(key, config.get_defaults()["model"])
    except gemini.StudioError as exc:
        return {"ok": False, "message": exc.message}
    return {"ok": True, "message": "Google accepted your key. Billing is only confirmed when you generate an image."}


app.mount("/files/images", StaticFiles(directory=config.IMAGES))
app.mount("/files/thumbs", StaticFiles(directory=config.THUMBS))
app.mount("/files/refs", StaticFiles(directory=config.REFS))
app.mount("/", StaticFiles(directory=config.STATIC, html=True))
