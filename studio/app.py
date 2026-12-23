"""Local web server for the studio."""
from __future__ import annotations

import hashlib
import io
import json
import logging
import random
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Literal, Optional
from urllib.parse import urlsplit

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps
from pydantic import BaseModel, Field

from . import config, db, gemini, lifestyle, printfile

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
    style_id: Optional[int] = None
    roles: Dict[Literal["style", "composition", "product"], List[str]] = Field(default_factory=dict)


class ShootIn(BaseModel):
    scenes: List[str] = Field(min_length=1, max_length=len(lifestyle.SCENES))
    light: str
    direction: str = Field(default="", max_length=20000)
    model: str
    aspect: str
    size: str
    count: int = Field(ge=1, le=lifestyle.MAX_TAKES)  # takes of each shot
    refs: List[str] = Field(default_factory=list, max_length=lifestyle.MAX_PRODUCT_PHOTOS)
    project_id: Optional[int] = None


class IterateIn(BaseModel):
    mode: Literal["change", "similar"]
    prompt: str = Field(default="", max_length=20000)
    model: str
    size: str
    count: int = Field(ge=1, le=config.MAX_VARIATIONS)
    style_id: Optional[int] = None


class StyleIn(BaseModel):
    name: str = Field(max_length=80)
    guide: str = Field(default="", max_length=6000)
    refs: List[str] = Field(default_factory=list, max_length=config.MAX_STYLE_IMAGES)


class DescribeIn(BaseModel):
    refs: List[str] = Field(min_length=1, max_length=config.MAX_STYLE_IMAGES)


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


IMPORTED = "import"  # stored as the model of images brought in from elsewhere
IMAGE_SQL = (
    "SELECT i.*, g.prompt, g.model, g.aspect, g.size, g.refs, g.tee, "
    "g.style_id, g.mode, g.parent_id, g.root_id, g.scene, g.light, g.roles FROM images i "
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
            "style_id": row["style_id"], "mode": row["mode"], "imported": row["model"] == IMPORTED,
            "scene": row["scene"], "light": row["light"], "graded": bool(row["ungraded"]),
            "roles": json.loads(row["roles"] or "{}"),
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


def get_refs(conn, ids) -> list:
    rows = [conn.execute("SELECT * FROM refs WHERE id=?", (i,)).fetchone() for i in ids]
    if not all(rows):
        raise HTTPException(400, "A reference image is missing. Add it again.")
    return rows


def get_style(conn, style_id: Optional[int]):
    return conn.execute("SELECT * FROM styles WHERE id=?", (style_id,)).fetchone() if style_id else None


def source_file(row):
    """The file to build on. For photos that's the one before the grade, so the grade never stacks."""
    return config.IMAGES / (row["ungraded"] or row["file"])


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


def read_upload(data: bytes, name: str) -> tuple:
    """Open an uploaded image. Formats Google can't take are converted to PNG."""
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
    return image, data, mime


def read_files(files: List[UploadFile]):
    for upload in files:
        data = upload.file.read(MAX_UPLOAD + 1)
        name = upload.filename or "Pasted image"
        if len(data) > MAX_UPLOAD:
            raise HTTPException(413, "“%s” is over 40 MB. Use a smaller file." % name)
        yield data, name


def store_reference(conn, data: bytes, name: str) -> dict:
    ref_id = hashlib.sha256(data).hexdigest()[:20]
    row = conn.execute("SELECT * FROM refs WHERE id=?", (ref_id,)).fetchone()
    if row:
        return ref_out(row)
    image, data, mime = read_upload(data, name)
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
            ref_ids = json.loads(row["refs"])
            refs = get_refs(conn, ref_ids)
            style = get_style(conn, row["style_id"])
            looks = [i for i in json.loads(style["refs"]) if i not in ref_ids] if style else []
            roles = {role: [ref_ids.index(i) + 1 for i in ids] for role, ids in json.loads(row["roles"] or "{}").items()}
            room = min(config.MODELS_BY_ID[row["model"]]["style_refs"] - len(roles.get("style", [])), config.MAX_REFERENCES - len(refs))
            # A different handful from the board each time, so variations don't all lean on the same few.
            looks = get_refs(conn, random.sample(looks, min(len(looks), room)))
        if row["scene"]:
            prompt = lifestyle.compose(row["prompt"], row["scene"], row["light"], row["mode"], len(refs))
        else:
            prompt = gemini.compose(
                row["prompt"], row["tee"], row["mode"], style["guide"] if style else "", len(refs), len(looks), roles)
        key, _ = config.find_key()
        if not key:
            raise gemini.StudioError("key", "No API key found. Add one in Settings.")
        data, mime = gemini.generate_image(
            key, row["model"], prompt, row["aspect"], row["size"],
            [load_reference(r) for r in refs + looks],
        )
        # Keep Google's bytes exactly as delivered, even if a preview can't be made.
        filename = "remige-%05d.%s" % (image_id, EXTENSIONS.get(mime, "png"))
        (config.IMAGES / filename).write_bytes(data)
        image = Image.open(io.BytesIO(data))
        ungraded = None
        if row["scene"]:
            image = lifestyle.finish(image)
            ungraded, filename, mime = filename, "remige-%05d-grade01.jpg" % image_id, "image/jpeg"
            image.save(config.IMAGES / filename, "JPEG", quality=95, subsampling=0)
        make_thumb(image, config.THUMBS / ("%d.webp" % image_id))
        with db.connect() as conn:
            conn.execute(
                "UPDATE images SET status='done', file=?, mime=?, width=?, height=?, ungraded=? WHERE id=?",
                (filename, mime, image.width, image.height, ungraded, image_id),
            )
    except Exception as exc:  # noqa: BLE001 - a job must always end in a visible state
        problem = gemini.explain(exc)
        log.warning("Image %s failed: %s (%s)", image_id, problem.kind, type(exc.__cause__ or exc).__name__)
        with db.connect() as conn:
            conn.execute(
                "UPDATE images SET status='failed', error=?, error_kind=? WHERE id=?",
                (problem.message, problem.kind, image_id),
            )


def insert(conn, table: str, **values) -> int:
    sql = "INSERT INTO %s (%s) VALUES (%s)" % (table, ", ".join(values), ", ".join("?" * len(values)))
    return conn.execute(sql, list(values.values())).lastrowid


def start(refs: list, project_id: Optional[int], count: int, **details) -> list:
    """Queue `count` images. `details` are generation columns: prompt, model, aspect, size and so on."""
    if not config.find_key()[0]:
        raise HTTPException(409, "Add your Google API key in Settings first.")
    with db.connect() as conn:
        check_project(conn, project_id)
        get_refs(conn, refs)
        stamp = db.now()
        generation = insert(conn, "generations", refs=json.dumps(refs), created_at=stamp, **details)
        ids = [
            insert(conn, "images", generation_id=generation, project_id=project_id, created_at=stamp)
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
    roles = {role: list(dict.fromkeys(ids)) for role, ids in body.roles.items() if ids}
    for role, ids in roles.items():
        if len(ids) > config.ROLES[role]:
            raise HTTPException(400, "Pick up to %d for %s." % (config.ROLES[role], role))
    refs = list(dict.fromkeys(body.refs + [i for ids in roles.values() for i in ids]))
    if len(refs) > config.MAX_REFERENCES:
        raise HTTPException(400, "You can use up to %d reference images in total." % config.MAX_REFERENCES)
    return start(
        refs, body.project_id, body.count, prompt=prompt, model=body.model, aspect=body.aspect, size=body.size,
        tee=body.tee, style_id=body.style_id, roles=json.dumps(roles) if roles else None)


@app.post("/api/shoots")
def create_shoot(body: ShootIn):
    """Lifestyle photos: every chosen shot, with the same product, light and settings."""
    scenes = list(dict.fromkeys(body.scenes))
    if body.light not in lifestyle.LIGHTS_BY_ID or any(s not in lifestyle.SCENES_BY_ID for s in scenes):
        raise HTTPException(400, "Unknown shot or light.")
    check_options(body.model, body.aspect, body.size)
    images = []
    for scene in scenes:
        images = start(
            list(dict.fromkeys(body.refs)), body.project_id, body.count, prompt=body.direction.strip(), model=body.model,
            aspect=body.aspect, size=body.size, scene=scene, light=body.light) + images
    return images


@app.post("/api/images/{image_id}/regenerate")
def regenerate(image_id: int):
    with db.connect() as conn:
        row = get_image(conn, image_id)
    if row["model"] == IMPORTED:
        raise HTTPException(400, "Imported images can't be regenerated. Use “More like this”.")
    same = ("prompt", "model", "aspect", "size", "tee", "style_id", "mode", "parent_id", "root_id", "scene", "light", "roles")
    return start(json.loads(row["refs"]), row["project_id"], 1, **{name: row[name] for name in same})


@app.post("/api/images/{image_id}/iterate")
def iterate(image_id: int, body: IterateIn):
    """Make new versions of an image: a specific change, or fresh designs in the same look."""
    prompt = body.prompt.strip()
    if body.mode == "change" and not prompt:
        raise HTTPException(400, "Say what to change first.")
    with db.connect() as conn:
        row = get_image(conn, image_id)
        if row["status"] != "done":
            raise HTTPException(400, "That image isn't finished yet.")
        imported = row["model"] == IMPORTED
        # Keep the shape of what's being changed, unless the chosen model can't make it.
        aspect = row["aspect"]
        if aspect not in config.MODELS_BY_ID.get(body.model, {"ratios": []})["ratios"]:
            aspect = "auto"
        check_options(body.model, aspect, body.size)
        source = store_reference(conn, source_file(row).read_bytes(), row["file"])
        products = []
        if row["scene"]:
            # Send the product photos again so the garment doesn't drift. A follow-up's own first image is its source.
            products = json.loads(row["refs"])[1 if row["mode"] else 0:]
        if body.mode == "similar" and not prompt and not imported and row["mode"] != "change":
            prompt = row["prompt"]
    return start(
        [source["id"]] + products, row["project_id"], body.count, prompt=prompt, model=body.model, aspect=aspect,
        size=body.size, tee=row["tee"], style_id=None if row["scene"] else body.style_id, mode=body.mode,
        scene=row["scene"], light=row["light"],
        parent_id=image_id, root_id=row["root_id"] or image_id)


@app.get("/api/images/{image_id}/family")
def family(image_id: int):
    """Every version that grew out of the same first image, oldest first."""
    with db.connect() as conn:
        root = get_image(conn, image_id)["root_id"] or image_id
        rows = conn.execute(
            IMAGE_SQL + "WHERE i.deleted=0 AND (i.id=? OR g.root_id=?) ORDER BY i.id", (root, root)).fetchall()
        return images_out(conn, rows)


@app.post("/api/import")
def import_images(files: List[UploadFile] = File(...), project_id: Optional[int] = Form(None)):
    """Bring in artwork made elsewhere, so it can be browsed and iterated on like the rest."""
    ids = []
    with db.connect() as conn:
        check_project(conn, project_id)
        for data, name in read_files(files):
            image, data, mime = read_upload(data, name)
            stamp = db.now()
            generation = insert(
                conn, "generations", prompt=name.rsplit(".", 1)[0][:200], model=IMPORTED, aspect="auto", size="",
                refs="[]", created_at=stamp)
            image_id = insert(conn, "images", generation_id=generation, project_id=project_id, created_at=stamp)
            filename = "remige-%05d.%s" % (image_id, EXTENSIONS[mime])
            (config.IMAGES / filename).write_bytes(data)
            make_thumb(image, config.THUMBS / ("%d.webp" % image_id))
            width, height = ImageOps.exif_transpose(image).size
            conn.execute(
                "UPDATE images SET status='done', file=?, mime=?, width=?, height=? WHERE id=?",
                (filename, mime, width, height, image_id))
            ids.append(image_id)
        return images_out(conn, [get_image(conn, i) for i in reversed(ids)])


# ---------- images ----------

@app.get("/api/images")
def list_images(view: str = "recent", project: Optional[int] = None, before: Optional[int] = None, limit: int = 60):
    where, args = ["i.deleted=0"], []
    if view == "saved":
        where.append("i.saved=1")
    elif view == "lifestyle":
        where.append("g.scene IS NOT NULL")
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
        return store_reference(conn, source_file(row).read_bytes(), row["file"])


@app.get("/api/images/{image_id}/download")
def download(image_id: int, ungraded: bool = False):
    with db.connect() as conn:
        row = get_image(conn, image_id)
    if row["status"] != "done":
        raise HTTPException(400, "That image isn't finished yet.")
    if ungraded and row["ungraded"]:
        return FileResponse(source_file(row), filename=row["ungraded"])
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
    with db.connect() as conn:
        return [store_reference(conn, data, name) for data, name in read_files(files)]


# ---------- styles ----------

def style_values(conn, body: StyleIn) -> tuple:
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "Give the style a name.")
    refs = list(dict.fromkeys(body.refs))
    get_refs(conn, refs)
    if not refs and not body.guide.strip():
        raise HTTPException(400, "Add some images you like, or describe the style.")
    return name, body.guide.strip(), json.dumps(refs)


def styles_out(conn) -> list:
    return [
        {"id": r["id"], "name": r["name"], "guide": r["guide"], "refs": [ref_out(x) for x in get_refs(conn, json.loads(r["refs"]))]}
        for r in conn.execute("SELECT * FROM styles ORDER BY id DESC").fetchall()
    ]


@app.post("/api/styles")
def create_style(body: StyleIn):
    with db.connect() as conn:
        name, guide, refs = style_values(conn, body)
        return {"id": insert(conn, "styles", name=name, guide=guide, refs=refs, created_at=db.now())}


@app.put("/api/styles/{style_id}")
def update_style(style_id: int, body: StyleIn):
    with db.connect() as conn:
        if not get_style(conn, style_id):
            raise HTTPException(404, "That style no longer exists.")
        conn.execute("UPDATE styles SET name=?, guide=?, refs=? WHERE id=?", (*style_values(conn, body), style_id))
    return {"id": style_id}


@app.delete("/api/styles/{style_id}")
def delete_style(style_id: int):
    with db.connect() as conn:
        conn.execute("DELETE FROM styles WHERE id=?", (style_id,))
    return {"ok": True}


@app.post("/api/styles/describe")
def describe_style(body: DescribeIn):
    key, _ = config.find_key()
    if not key:
        raise HTTPException(409, "Add your Google API key in Settings first.")
    with db.connect() as conn:
        rows = get_refs(conn, body.refs)
    # The previews are plenty for reading a style, and keep the request small.
    images = [((config.REFS / (r["id"] + ".webp")).read_bytes(), "image/webp") for r in rows]
    try:
        return {"guide": gemini.describe_style(key, images)}
    except gemini.StudioError as exc:
        raise HTTPException(502, exc.message)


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
        styles = styles_out(conn)
        saved = conn.execute("SELECT COUNT(*) FROM images WHERE saved=1 AND deleted=0").fetchone()[0]
    # Only where the key came from is ever sent to the browser, never the key.
    return {
        "app": "remige-studio", "models": config.MODELS, "defaults": config.get_defaults(), "projects": projects,
        "styles": styles, "saved": saved, "key_source": source, "library": str(config.IMAGES), "max_refs": config.MAX_REFERENCES,
        "max_style_images": config.MAX_STYLE_IMAGES, "max_product_photos": lifestyle.MAX_PRODUCT_PHOTOS, "max_roles": config.ROLES,
        "scenes": [{"id": s[0], "name": s[1], "group": s[2]} for s in lifestyle.SCENES],
        "lights": [{"id": x[0], "name": x[1]} for x in lifestyle.LIGHTS],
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
