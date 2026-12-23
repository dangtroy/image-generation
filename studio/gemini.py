"""Everything that talks to Google's Gemini API."""
from __future__ import annotations

import json
import re
import time
import warnings

warnings.filterwarnings("ignore", category=FutureWarning, module=r"google\..*")

from google import genai  # noqa: E402
from google.genai import errors, types  # noqa: E402

TIMEOUT_MS = 300_000
RETRY_DELAYS = (2, 6)
TRANSIENT = {408, 500, 502, 503, 504}
KEYS_URL = "https://aistudio.google.com/api-keys"


TEE_BRIEF = (
    "Create a T-shirt print graphic. Show only the artwork itself, flat and front-on, large and centered, "
    "with nothing cut off and a small clear margin on all sides. The background must be one completely flat, "
    "solid, pure {color} that reaches every edge, with no gradient, texture, vignette, shadow or frame. "
    "Do not show a T-shirt, garment, person or mockup. Keep edges crisp.\n\nArtwork: "
)
TEE_COLORS = {"dark": "black (#000000)", "light": "white (#FFFFFF)"}


CHANGE_BRIEF = (
    "Edit the first image. Make the change below and keep everything else the same: "
    "composition, drawing style, colors, lettering and background.\n\nChange: "
)
SIMILAR_BRIEF = (
    "The first image is a design I like. Create a new design that belongs in the same collection: "
    "the same drawing technique, line quality, palette, texture and mood, but a clearly different "
    "composition and idea. Do not copy it."
)
READER_MODELS = ("gemini-3.8-flash", "gemini-flash-latest")
READER_BRIEF = (
    "These images show the graphic style a designer wants. Write a style guide that an image model can follow "
    "to make NEW artwork in the same style. Describe only what the images share: drawing or print technique, "
    "line quality, level of detail, color palette, texture and wear, composition and use of space, "
    "era and mood. Ignore any words, lettering, logos or watermarks in the images and do not mention them. Be concrete and visual. Do not describe the subject of any one image, and do not name artists, "
    "brands or logos. End with one line starting with 'Avoid:' listing what would break the style. "
    "Plain text, under 150 words, no headings or bullet symbols."
)


QUOTED = re.compile(r'"([^"\n]{1,120})"|“([^”\n]{1,120})”')
NO_TEXT = re.compile(r"\b(?:no|without|remove|drop|delete|avoid|never)\b[^.,;\n]*", re.I)
WANTS_TEXT = re.compile(r"\b(?:text|words?|wording|letters|lettering|typography|slogan|says|saying|reads|monogram|numerals?|jersey number)\b", re.I)


def wording(prompt: str) -> str:
    """The quoted words a prompt asks for, ready to list, or nothing."""
    allowed = prompt if QUOTED.search(NO_TEXT.sub("", prompt)) else ""
    return ", ".join('"%s"' % (a or b) for a, b in QUOTED.findall(allowed))


def text_rule(prompt: str, mode=None) -> str:
    """Image models love inventing words, so wording is off unless the prompt asks for it."""
    quoted = wording(prompt)
    if quoted:
        return "The only wording allowed is exactly: %s. Spell it exactly. Add no other text, letters or numbers." % quoted
    if WANTS_TEXT.search(NO_TEXT.sub("", prompt)):
        return "Include only the wording described above. Add no other text, letters or numbers."
    if mode == "change":
        return "Do not add any new text, letters, numbers, logos, signatures or watermarks."
    return (
        "The image must contain no text of any kind: no words, letters, numbers, captions, labels, logos, signatures "
        "or watermarks. If a reference image or the style guide includes lettering, leave it out."
    )


ROLE_BRIEFS = {
    "style": "Style, from %s: match the drawing or print technique, line weight, shading method, palette, texture and level of detail exactly, "
             "as if the same artist made it.",
    "composition": "Composition, from %s: match the layout only, meaning where things sit, their scale, direction and pose, the overall "
                   "silhouette and the empty space.",
    "product": "Product, from %s: this is the thing to show. Keep its shape, construction, proportions and identifying details accurate.",
}


def role_brief(roles: dict) -> str:
    """What to take from each reference. `roles` maps a role to 1-based image numbers."""
    lines = [
        ROLE_BRIEFS[role] % ("image " + " and ".join(str(n) for n in roles[role]))
        for role in ROLE_BRIEFS if roles.get(role)]
    if not lines:
        return ""
    return "\n".join(
        ["Each reference image below has a job. Take only what its line says and leave everything else in it behind, including its "
         "subject unless it is the product, and any wording."] + lines +
        ["Combine them into one new, coherent design of what is described below. Do not copy or collage the references."])


def compose(prompt: str, tee=None, mode=None, guide: str = "", content_count: int = 0, style_count: int = 0, roles=None) -> str:
    """Build the full instruction. The short prompt the person typed is what gets stored and shown."""
    parts = []
    if style_count:
        first = content_count + 1
        which = "image %d" % first if style_count == 1 else "images %d to %d" % (first, content_count + style_count)
        parts.append(
            "Use %s as style references only. Match their drawing technique, line quality, palette, texture and "
            "composition. Do not copy their subjects, wording or logos." % which)
    if guide:
        parts.append("Style guide: " + guide)
    parts.append(role_brief(roles or {}))
    if mode == "change":
        if tee:
            parts.append("This is an isolated T-shirt graphic. Keep the background one flat, solid %s." % TEE_COLORS[tee])
        parts += [CHANGE_BRIEF + prompt, text_rule(prompt, mode)]
        return "\n\n".join(p for p in parts if p)
    if mode == "similar":
        parts.append(SIMILAR_BRIEF)
    # The tee color doubles as the background, so removing it lets the shirt show through.
    parts.append(TEE_BRIEF.format(color=TEE_COLORS[tee]) + prompt if tee else
                 "Direction: " + prompt if mode == "similar" and prompt else prompt)
    parts.append(text_rule(prompt))
    return "\n\n".join(p for p in parts if p)


def describe_style(key: str, references) -> str:
    """Have a text model look at the board and write down what the images have in common."""
    contents = [types.Part.from_bytes(data=data, mime_type=mime) for data, mime in references]
    contents.append(types.Part.from_text(text=READER_BRIEF))
    client = _client(key)
    for position, model in enumerate(READER_MODELS):
        try:
            response = client.models.generate_content(model=model, contents=contents)
        except Exception as exc:  # noqa: BLE001
            problem = explain(exc)
            if problem.kind == "model" and position + 1 < len(READER_MODELS):
                continue
            raise problem from exc
        text = (response.text or "").strip()
        if text:
            return text
        raise StudioError("empty", "Google couldn't describe these images. Write the style guide yourself, or try different images.")


class StudioError(Exception):
    """A failure with a message that tells the person what to do."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind
        self.message = message


def _client(key: str) -> genai.Client:
    return genai.Client(api_key=key, http_options=types.HttpOptions(timeout=TIMEOUT_MS))


def build_config(aspect: str, size: str) -> types.GenerateContentConfig:
    ratio = None if aspect == "auto" else aspect
    options = {}
    if "image_size" in types.ImageConfig.model_fields:
        image = types.ImageConfig(aspect_ratio=ratio, image_size=size)
    else:
        # google-genai 1.47 has no image_size field, though the API accepts it.
        image = types.ImageConfig(aspect_ratio=ratio)
        options["http_options"] = types.HttpOptions(
            timeout=TIMEOUT_MS,
            extra_body={"generationConfig": {"imageConfig": {"imageSize": size}}},
        )
    return types.GenerateContentConfig(
        response_modalities=["TEXT", "IMAGE"], image_config=image, **options
    )


def explain(exc: Exception) -> StudioError:
    """Turn an SDK or network failure into something actionable."""
    if isinstance(exc, StudioError):
        return exc
    if not isinstance(exc, errors.APIError):
        name = type(exc).__name__.lower()
        if "timeout" in name:
            return StudioError("network", "Google took too long to answer. Try again, or use a smaller size.")
        if "connect" in name or "network" in name or "protocol" in name:
            return StudioError("network", "Couldn't reach Google. Check your internet connection and try again.")
        return StudioError("unknown", "Something went wrong while generating (%s). Try again." % type(exc).__name__)

    code = exc.code
    detail = exc.message or ""
    try:
        blob = (json.dumps(exc.details) + " " + detail).lower()
    except (TypeError, ValueError):
        blob = detail.lower()

    if "api_key_invalid" in blob or "api key not valid" in blob or "api key expired" in blob or code == 401:
        return StudioError("key", "Google rejected the API key. Add a valid one in Settings.")
    if code == 429:
        if re.search(r"free_?-?tier", blob):
            if re.search(r"limit: 0\b", blob):
                return StudioError(
                    "billing",
                    "Google still treats this API key as free tier, and this model has no free quota. "
                    "The key has to belong to the same Google project as your credit.",
                )
            return StudioError("billing", "You've used up the free tier quota for this model. Turn on billing for this key's project, or wait for the reset.")
        if any(word in blob for word in ("prepay", "credits are depleted", "credit balance", "spending cap", "spend cap")):
            return StudioError("billing", "Your Google credit has run out or hit its spending cap. Top it up in AI Studio.")
        if "perday" in blob:
            return StudioError("quota", "You've reached today's limit for this model. Try the other model, or wait until tomorrow.")
        wait = re.search(r'"retrydelay": "(\d+)', blob)
        when = "in about %s seconds" % wait.group(1) if wait else "in a minute"
        return StudioError("rate", "Google is limiting how fast you can generate. Try again %s." % when)
    if "billing" in blob and code in (400, 403):
        return StudioError("billing", "Google needs billing turned on for this API key's project.")
    if code == 403:
        return StudioError("key", "This API key isn't allowed to use this model. Check its restrictions in AI Studio.")
    if code == 404:
        return StudioError("model", "This model isn't available to your API key.")
    if code in TRANSIENT:
        return StudioError("busy", "Google's image service is busy. Try again in a moment.")
    return StudioError("request", "Google couldn't run this request: %s" % (detail[:300] or "no details given"))


def _reason(value) -> str:
    return getattr(value, "value", str(value or ""))


def _refusal(response) -> StudioError:
    feedback = getattr(response, "prompt_feedback", None)
    if feedback and feedback.block_reason:
        return StudioError("blocked", "Google's safety filter blocked this prompt. Reword it and try again.")
    candidate = (response.candidates or [None])[0]
    reason = _reason(candidate.finish_reason) if candidate else ""
    if "RECITATION" in reason:
        return StudioError("blocked", "The result was too close to existing work, so Google withheld it. Make the prompt more specific.")
    if any(word in reason for word in ("SAFETY", "PROHIBITED", "BLOCKLIST", "SPII")):
        return StudioError("blocked", "Google's safety filter withheld this image. Reword the prompt or change the reference.")
    parts = (candidate.content.parts if candidate and candidate.content else None) or []
    said = " ".join(p.text.strip() for p in parts if p.text and not p.thought)
    if said:
        return StudioError("empty", "The model replied with text and no image: “%s”" % said[:240])
    return StudioError("empty", "The model returned no image. Try again, or describe the artwork in more detail.")


def generate_image(key: str, model: str, prompt: str, aspect: str, size: str, references) -> tuple[bytes, str]:
    """Create one image. `references` is a list of (bytes, mime type)."""
    contents = [types.Part.from_bytes(data=data, mime_type=mime) for data, mime in references]
    contents.append(types.Part.from_text(text=prompt))
    config = build_config(aspect, size)
    client = _client(key)

    attempt = 0
    while True:
        try:
            response = client.models.generate_content(model=model, contents=contents, config=config)
            break
        except Exception as exc:  # noqa: BLE001 - every failure is translated for the UI
            problem = explain(exc)
            if problem.kind not in ("busy", "rate") or attempt >= len(RETRY_DELAYS):
                raise problem from exc
            time.sleep(RETRY_DELAYS[attempt])
            attempt += 1

    for candidate in response.candidates or []:
        for part in (candidate.content.parts if candidate.content else None) or []:
            # Pro can return draft "thought" images; only the final one counts.
            if part.inline_data and part.inline_data.data and not part.thought:
                return part.inline_data.data, part.inline_data.mime_type or "image/png"
    raise _refusal(response)


def check_key(key: str, model: str) -> None:
    """Free check that the key works and can see the model. Doesn't prove billing is active."""
    client = _client(key)  # held in a variable: the SDK closes a client as soon as it's garbage collected
    try:
        client.models.get(model=model)
    except Exception as exc:  # noqa: BLE001
        raise explain(exc) from exc
