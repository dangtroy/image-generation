const $ = (id) => document.getElementById(id);

/* Build elements without ever treating prompts or file names as HTML. */
function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "class") el.className = value;
    else if (key === "style") Object.assign(el.style, value);
    else el.setAttribute(key, value === true ? "" : value);
  }
  el.append(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false));
  return el;
}

const ICONS = {
  camera: "M2 5h2.500l1-1.800h5l1 1.800H14v7.800H2zM8 6.800a2.200 2.200 0 1 0 0 4.400 2.200 2.200 0 0 0 0-4.400",
  plus: "M8 3v10M3 8h10", clock: "M8 14A6 6 0 1 0 8 2a6 6 0 0 0 0 12M8 5v3.200l2 1.300",
  bookmark: "M4 2.500h8v11L8 10.500l-4 3z", folder: "M2 4.500V12.500h12V5.500H8L6.500 3.500H2z",
  sliders: "M2 5h7M12 5h2M2 11h2M7 11h7M10.500 3.500v3M5.500 9.500v3", close: "M4 4l8 8M12 4l-8 8",
  download: "M8 2.500v8M4.800 7.500L8 10.700l3.200-3.200M3 13.500h10", redo: "M13 8a5 5 0 1 1-1.500-3.600L13 6M13 2.500V6H9.500",
  image: "M2.500 3h11v10h-11zM2.500 11l3.500-3.500 3 3 1.500-1.500 3 3M10.500 6h.01", up: "M8 10.500v-8M4.800 5.500L8 2.300l3.200 3.200M3 13.500h10", swatch: "M2.500 2.500h4.500v4.500h-4.500zM9 2.500h4.500v4.500H9zM2.500 9h4.500v4.500h-4.500zM9 9h4.500v4.500H9z", shirt: "M6 2.500L2 4.500l1 3 1.500-.5v6.500h7V7l1.500.5 1-3-4-2a2 2 0 0 1-4 0z", trash: "M3 4.500h10M6 4.500V3h4v1.500M4.500 4.500l.5 9h6l.5-9",
  left: "M10 3L5 8l5 5", right: "M6 3l5 5-5 5", menu: "M2.500 4.500h11M2.500 8h11M2.500 11.500h11", edit: "M3 13l.6-2.800L10.800 3l2.200 2.200-7.200 7.200z",
};
function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 16 16"); svg.setAttribute("class", "i"); svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(svg.namespaceURI, "path");
  path.setAttribute("d", ICONS[name]); svg.append(path);
  return svg;
}
const iconBtn = (name, label, onclick, extra = {}) =>
  h("button", { type: "button", class: "icon-btn", title: label, "aria-label": label, onclick, ...extra }, icon(name));

async function api(path, options = {}) {
  const init = { method: options.method || "GET" };
  if (options.form) init.body = options.form;
  else if (options.body !== undefined) { init.body = JSON.stringify(options.body); init.headers = { "Content-Type": "application/json" }; }
  let reply;
  try { reply = await fetch("/api" + path, init); }
  catch { throw new Error("The studio isn't running. Open it again, then retry."); }
  const data = await reply.json().catch(() => null);
  if (!reply.ok) throw new Error(typeof data?.detail === "string" ? data.detail : "That didn't work. Check the settings and try again.");
  return data;
}

/* ---------- state ---------- */
let app = null;                       // server state: models, projects, defaults
let view = { name: "recent" };        // recent | lifestyle | saved | project
let images = [];
let hasMore = false;
let refs = [];
let roles = {};                       // references with a job: { style: [], composition: [], product: [] }
let uploading = 0;
let opts = null;                      // model, aspect, size, count
let mode = "art";                     // which composer is showing: art, or photo for lifestyle
let decks = {};                       // each composer keeps its own text, references and options
let target = null;                    // project id new images go into
let viewing = null;                   // image id open in the viewer
let family = [];                      // every version related to the open image
let change = "";                      // half-typed change request in the viewer
let versions = 2;
const startedAt = new Map();

const model = (id = opts?.model) => app.models.find((m) => m.id === id);
const modelName = (id) => id === "import" ? "Imported" : model(id)?.name || id;
const findImage = (id) => family.find((i) => i.id === id) || images.find((i) => i.id === id);
const date = (iso, long) => new Date(iso).toLocaleString(undefined, long
  ? { dateStyle: "medium", timeStyle: "short" } : { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });

function toast(text, action) {
  const box = $("toasts");
  // A modal dialog covers everything else, so toasts move inside the open one.
  (document.querySelector("dialog[open]") || document.body).append(box);
  const item = h("div", { class: "toast" }, h("span", {}, text));
  if (action) item.append(h("button", { type: "button", onclick: () => { item.remove(); action.run(); } }, action.label));
  box.append(item);
  setTimeout(() => item.remove(), action ? 9000 : 5000);
}
const guard = (fn) => async (...args) => { try { return await fn(...args); } catch (e) { toast(e.message); } };

/* ---------- draft (survives a refresh) ---------- */
function saveDraft() {
  decks[mode] = { prompt: $("prompt").value, refs, opts, roles };
  try { localStorage.setItem("draft", JSON.stringify(decks)); } catch { /* private mode */ }
}
function loadDraft() {
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem("draft")) || {}; } catch { /* unreadable draft */ }
  const art = saved.art || (saved.opts ? saved : {}), photo = saved.photo || {};   // earlier versions kept one draft
  const fill = (deck, base) => ({ prompt: deck.prompt || "", refs: deck.refs || [], roles: { style: [], composition: [], product: [], ...deck.roles }, opts: { ...base, ...(model(deck.opts?.model) ? deck.opts : {}) } });
  const shoot = fill(photo, { model: app.models[0].id, aspect: "4:5", size: "1K", count: 1, light: app.lights[0].id, scenes: [app.scenes[0].id] });
  shoot.opts.scenes = shoot.opts.scenes.filter((id) => app.scenes.some((s) => s.id === id));
  if (!app.lights.some((l) => l.id === shoot.opts.light)) shoot.opts.light = app.lights[0].id;
  return { art: fill(art, app.defaults), photo: shoot };
}
function useDeck(name) {
  mode = name;
  $("prompt").value = decks[name].prompt; ({ refs, opts, roles } = decks[name]);
  $("composer").classList.toggle("photo", mode === "photo");
  $("composer").setAttribute("aria-label", mode === "photo" ? "Create lifestyle photos" : "Create artwork");
  for (const el of document.querySelectorAll("[data-for]")) el.hidden = el.dataset.for !== mode;
  $("prompt").placeholder = mode === "photo" ? "Anything specific for this shoot? Leave it empty to follow the brand book." : artHint;
  document.querySelector("label[for=prompt]").textContent = mode === "photo" ? "Direction" : "Prompt";
  drawOptions(); drawRefs();
}
const artHint = $("prompt").placeholder;
const maxRefs = (deck = mode) => deck === "photo" ? app.max_product_photos : app.max_refs;
const refName = (deck = mode) => deck === "photo" ? "product photos" : "reference images";
const sceneName = (img) => app.scenes.find((s) => s.id === img.scene)?.name;

/* ---------- sidebar ---------- */
function navItem(iconName, label, isCurrent, onclick, count) {
  return h("button", { type: "button", class: "nav-item", "aria-current": isCurrent ? "page" : null, onclick },
    icon(iconName), h("span", {}, label), count ? h("small", {}, String(count)) : null);
}
function drawSidebar() {
  $("nav-views").replaceChildren(
    navItem("clock", "Recent generations", view.name === "recent", () => go({ name: "recent" })),
    navItem("camera", "Lifestyle", view.name === "lifestyle", () => go({ name: "lifestyle" })),
    navItem("bookmark", "Saved artwork", view.name === "saved", () => go({ name: "saved" }), app.saved));
  $("nav-projects").replaceChildren(...(app.projects.length
    ? app.projects.map((p) => navItem("folder", p.name, view.name === "project" && view.id === p.id, () => go({ name: "project", id: p.id }), p.count))
    : [h("p", {}, "Group artwork by drop or collection.")]));
  $("nav-styles").replaceChildren(
    ...app.styles.map((s) => navItem("swatch", s.name, false, () => { toggleMenu(false); styleDialog(s); }, s.refs.length)),
    navItem("plus", "New style", false, () => { toggleMenu(false); styleDialog(); }));
  if (opts && mode === "art" && !app.styles.some((s) => s.id === opts.style_id)) opts.style_id = null;
  $("style").replaceChildren(h("option", { value: "" }, "No style"),
    ...app.styles.map((s) => h("option", { value: s.id }, s.name)), h("option", { value: "new" }, "New style…"));
  $("style").value = opts?.style_id ?? "";
  $("key-notice").hidden = Boolean(app.key_source);
  $("target").replaceChildren(h("option", { value: "" }, "No project"),
    ...app.projects.map((p) => h("option", { value: p.id }, p.name)));
  $("target").value = target ?? "";
}
async function refreshState() { app = await api("/state"); drawSidebar(); drawHead(); }
function toggleMenu(open) {
  $("sidebar").classList.toggle("open", open); $("scrim").hidden = !open; $("menu").setAttribute("aria-expanded", open);
}
const currentProject = () => app.projects.find((p) => p.id === view.id);

function drawHead() {
  const project = view.name === "project" ? currentProject() : null;
  $("view-title").textContent = project?.name || { saved: "Saved artwork", lifestyle: "Lifestyle photos" }[view.name] || "Recent generations";
  $("view-actions").replaceChildren(...(project ? [
    iconBtn("edit", "Rename project", () => nameDialog(project)),
    iconBtn("trash", "Delete project", () => confirmDeleteProject(project)),
  ] : []), h("button", { type: "button", class: "btn quiet", onclick: () => $("import-file").click() }, icon("up"), "Import"));
}
const importFiles = guard(async (files) => {
  files = [...files].filter((f) => f.type.startsWith("image/"));
  if (!files.length) return toast("Only images can be imported.");
  toast(`Importing ${files.length} image${files.length > 1 ? "s" : ""}.`);
  const project = view.name === "project" ? view.id : null;
  for (const file of files) {
    const form = new FormData(); form.append("files", file);
    if (project) form.append("project_id", project);
    try { await api("/import", { method: "POST", form }); } catch (e) { toast(e.message); }
  }
  if (["saved", "lifestyle"].includes(view.name)) await go({ name: "recent" }); else await loadImages();
  await refreshState();
});
const go = guard(async (next) => {
  toggleMenu(false);
  view = next;
  if (view.name === "project") target = view.id;
  const wanted = view.name === "lifestyle" ? "photo" : "art";
  if (wanted !== mode) { saveDraft(); useDeck(wanted); }
  images = [];
  drawSidebar(); drawHead();
  await loadImages();
  $("gallery").scrollTop = 0;
});

/* ---------- composer ---------- */
function choice(name, value, checked, content, cls) {
  return h("label", { class: cls }, h("input", { type: "radio", name, value, checked, "aria-label": name + " " + value }), ...content);
}
function ratioShape(ratio) {
  const [w, x] = ratio === "auto" ? [1, 1] : ratio.split(":").map(Number);
  const scale = Math.min(26 / w, 20 / x);
  return h("i", {}, h("b", { style: { width: Math.max(4, w * scale) + "px", height: Math.max(4, x * scale) + "px" } }));
}
function drawOptions() {
  const m = model();
  if (opts.aspect !== "auto" && !m.ratios.includes(opts.aspect)) opts.aspect = "1:1";
  if (!(opts.size in m.sizes)) opts.size = "1K";
  // Keep keyboard focus on the choice that was just made.
  const focused = document.activeElement?.closest?.(".choices") ? document.activeElement : null;
  $("models").replaceChildren(...app.models.map((x) => choice("model", x.id, x.id === opts.model, [h("span", {}, x.name), h("small", {}, x.hint)])));
  $("ratios").replaceChildren(...["auto", ...m.ratios].map((r) => choice("aspect", r, r === opts.aspect, [ratioShape(r), h("span", {}, r === "auto" ? "Auto" : r)], r === "auto" ? "auto" : null)));
  // Plain object keys like "512" sort first, which is the order we want.
  $("sizes").replaceChildren(...Object.keys(m.sizes).map((s) => choice("size", s, s === opts.size, [s === "512" ? "512px" : s])));
  $("counts-label").textContent = mode === "photo" ? "Takes of each shot" : "Variations";
  $("counts").replaceChildren(...(mode === "photo" ? [1, 2, 3, 4] : [1, 2, 3, 4, 5, 6, 7, 8]).map((n) => choice("count", n, n === opts.count, [String(n)])));
  if (mode === "photo") {
    $("lights").replaceChildren(...app.lights.map((l) => choice("light", l.id, l.id === opts.light, [l.name])));
    if (!$("shots").contains(document.activeElement)) $("shots").replaceChildren(...app.scenes.map((s) => h("label", {},
      h("input", { type: "checkbox", name: "scene", value: s.id, checked: opts.scenes.includes(s.id) }), h("span", {}, s.name), h("small", {}, s.group))));
  }
  $("tees").replaceChildren(...[["", "Anything"], ["dark", "Dark tee"], ["light", "Light tee"]].map(([v, t]) => choice("tee", v, v === (opts.tee || ""), [t])));
  $("tee-hint").hidden = !opts.tee;
  if (focused) document.querySelector(`input[name="${focused.name}"]:checked`)?.focus();
  drawGenerate();
}
function drawGenerate() {
  const photo = mode === "photo", number = opts.count * (photo ? opts.scenes.length : 1), noun = photo ? "photo" : "image";
  $("generate-label").textContent = uploading ? "Adding " + (photo ? "product photos" : "references") : number ? `Generate ${number} ${noun}${number > 1 ? "s" : ""}` : "Choose a shot";
  $("cost").textContent = number ? `About $${(model().sizes[opts.size] * number).toFixed(2)} on your Google account` : "";
  $("generate").disabled = uploading > 0 || !number || (!photo && !$("prompt").value.trim()) || !app.key_source;
}
function drawRefs() {
  $("refs").replaceChildren(
    ...refs.map((r) => h("div", { class: "ref" }, h("img", { src: r.url, alt: r.name, title: r.name }),
      h("button", { type: "button", "aria-label": "Remove " + r.name, onclick: () => { refs = refs.filter((x) => x !== r); drawRefs(); } }, icon("close")))),
    ...Array.from({ length: uploading }, () => h("div", { class: "ref loading" })));
  $("add-refs").replaceChildren(icon("image"), mode === "photo" ? (refs.length ? `Product photos ${refs.length}/${maxRefs()}` : "Add product photos") : refs.length ? `References ${refs.length}/${maxRefs()}` : "Add references");
  drawRoles(); drawGenerate(); saveDraft();
}
const ROLES = { style: ["Style", "Linework, colors, texture"], composition: ["Composition", "Layout, scale, empty space"], product: ["Product", "What the design shows"] };
function drawRoles() {
  $("roles").replaceChildren(...Object.entries(ROLES).map(([role, [name, hint]]) => h("div", { class: "role" },
    h("button", { type: "button", class: "pick", "aria-label": `Choose a design for ${name.toLowerCase()}`, onclick: () => pickDialog(role) },
      h("span", {}, name, h("small", {}, hint)), icon("plus")),
    roles[role].map((r) => h("div", { class: "ref" }, h("img", { src: r.url, alt: r.name, title: r.name }),
      h("button", { type: "button", "aria-label": `Remove from ${name.toLowerCase()}`, onclick: () => { roles[role] = roles[role].filter((x) => x !== r); drawRefs(); } }, icon("close")))))));
}
function giveRole(role, list) {
  const into = mode === "art" ? roles : decks.art.roles, most = app.max_roles[role];
  // Past the limit the oldest pick makes way, so choosing again simply swaps it.
  into[role] = [...into[role].filter((r) => !list.some((x) => x.id === r.id)), ...list].slice(-most);
  drawRefs();
}
function pickDialog(role) {
  const name = ROLES[role][0], grid = h("div", { class: "picker" }), older = h("button", { type: "button", class: "btn quiet", hidden: true }, "Show older");
  const use = guard(async (img) => { giveRole(role, [await api(`/images/${img.id}/reference`, { method: "POST" })]); $("sheet").close(); });
  let shown = 0;
  const load = guard(async (before) => {
    const turn = ++shown, [where, id] = from.value.split(":");
    const data = await api(`/images?view=${where}` + (id ? `&project=${id}` : "") + (before ? `&before=${before}` : ""));
    if (turn !== shown) return;
    const tiles = data.images.filter((i) => i.status === "done").map((i) => h("button", { type: "button", title: i.prompt, "aria-label": "Use " + (i.prompt || "this design").slice(0, 100), onclick: () => use(i) }, h("img", { src: i.thumb, alt: "", loading: "lazy" })));
    if (before) grid.append(...tiles); else grid.replaceChildren(...(tiles.length ? tiles : [h("p", {}, "Nothing here yet. Upload an image instead.")]));
    older.hidden = !data.more; older.onclick = () => load(data.images.at(-1).id);
  });
  const from = h("select", { id: "pick-from", "aria-label": "Show designs from", onchange: () => load() }, h("option", { value: "recent" }, "All designs"), h("option", { value: "saved" }, "Saved artwork"),
    ...app.projects.map((p) => h("option", { value: "project:" + p.id }, p.name)));
  if (view.name === "project") from.value = "project:" + view.id;
  $("role-file").onchange = guard(async (e) => {
    const form = new FormData(); [...e.target.files].slice(0, app.max_roles[role]).forEach((f) => form.append("files", f)); e.target.value = "";
    giveRole(role, await api("/refs", { method: "POST", form })); $("sheet").close();
  });
  sheet(`Choose the ${name.toLowerCase()}`, h("div", { class: "pick-bar" }, from, h("button", { type: "button", class: "btn", onclick: () => $("role-file").click() }, icon("up"), "Upload")), grid, older);
  $("sheet").classList.add("wide");
  load();
}
function attach(list, deck = mode) {
  const into = deck === mode ? refs : decks[deck].refs;   // an upload can finish after switching areas
  const fresh = list.filter((r) => !into.some((x) => x.id === r.id));
  const room = maxRefs(deck) - into.length;
  into.push(...fresh.slice(0, room));
  if (fresh.length > room) toast(`You can use up to ${maxRefs(deck)} ${refName(deck)}.`);
  drawRefs();
}
const upload = guard(async (files) => {
  files = [...files].filter((f) => f.type.startsWith("image/"));
  if (!files.length) return toast("Reference files need to be images.");
  const deck = mode, room = maxRefs() - refs.length;
  if (files.length > room) toast(`You can use up to ${maxRefs()} ${refName()}.`);
  files = files.slice(0, room);
  uploading += files.length; drawRefs();
  const results = await Promise.all(files.map(async (file) => {
    const form = new FormData(); form.append("files", file);
    try { return await api("/refs", { method: "POST", form }); } catch (e) { toast(e.message); return []; }
  }));
  uploading -= files.length;
  attach(results.flat(), deck);
});
function clearPrompt() {
  const before = { text: $("prompt").value, refs, roles };
  if (!before.text && !refs.length && !Object.values(roles).flat().length) return;
  $("prompt").value = ""; refs = []; roles = { style: [], composition: [], product: [] }; drawRefs(); $("prompt").focus();
  toast("Prompt cleared.", { label: "Undo", run: () => { $("prompt").value = before.text; refs = before.refs; roles = before.roles; drawRefs(); } });
}
function addStarted(list) {
  list.forEach((i) => startedAt.set(i.id, Date.now()));
  const shown = view.name === "recent" || (view.name === "lifestyle" && list[0].scene) || (view.name === "project" && list[0].project_id === view.id);
  if (shown) images = [...list, ...images];
  drawGrid(); poll();
  return shown;
}
const generate = guard(async () => {
  if ($("generate").disabled) return;
  $("generate").disabled = true;
  try {
    const text = $("prompt").value, shared = { ...opts, refs: refs.map((r) => r.id), project_id: target };
    const list = mode === "photo" ? await api("/shoots", { method: "POST", body: { direction: text, ...shared } })
      : await api("/generations", { method: "POST", body: { prompt: text, ...shared, roles: Object.fromEntries(Object.entries(roles).map(([k, v]) => [k, v.map((r) => r.id)])) } });
    if (mode === "art") api("/settings/defaults", { method: "PUT", body: opts }).catch(() => {});
    if (!addStarted(list)) await go(target ? { name: "project", id: target } : { name: "recent" });
    if (matchMedia("(max-width: 760px)").matches) $("gallery").scrollIntoView({ behavior: "smooth" });
    else $("gallery").scrollTop = 0;
  } finally { drawGenerate(); }
});

/* ---------- gallery ---------- */
const listPath = (before) => `/images?view=${view.name}` + (view.id ? `&project=${view.id}` : "") + (before ? `&before=${before}` : "");
async function loadImages() {
  const asked = view;
  const data = await api(listPath());
  if (asked !== view) return;           // switched away while loading
  images = data.images; hasMore = data.more;
  drawGrid(); poll();
}
function ratioOf(img) {
  if (img.width) return img.width / img.height;
  if (img.aspect === "auto") return 1;
  const [w, x] = img.aspect.split(":").map(Number);
  return w / x;
}
function tile(img) {
  const frame = h("div", { class: "frame", style: { aspectRatio: String(ratioOf(img)) } });
  if (img.status === "pending") {
    frame.append(h("div", { class: "pending", "data-timer": img.id }, "Generating"));
  } else if (img.status === "failed") {
    const fix = { key: ["Open settings", openSettings], billing: ["Check billing", () => window.open("https://aistudio.google.com/api-keys", "_blank", "noopener")] }[img.error_kind];
    frame.append(h("div", { class: "failed" }, h("p", {}, img.error),
      h("div", {}, fix && h("button", { type: "button", class: "btn", onclick: fix[1] }, fix[0]),
        h("button", { type: "button", class: "btn", onclick: () => retry(img) }, "Try again"),
        h("button", { type: "button", class: "btn quiet", onclick: () => remove(img) }, "Dismiss"))));
  } else {
    frame.append(
      h("button", { type: "button", class: "open", "aria-label": "Open image: " + (img.prompt || sceneName(img) || "").slice(0, 100), onclick: () => openViewer(img.id) },
        h("img", { src: img.thumb, alt: "", loading: "lazy" })),
      img.saved && h("span", { class: "kept", title: "Saved" }, icon("bookmark")),
      h("div", { class: "bar" },
        iconBtn("bookmark", img.saved ? "Remove from saved" : "Save", () => toggleSaved(img), { "aria-pressed": String(img.saved) }),
        iconBtn("image", "Use as reference", () => useAsReference(img)),
        !img.imported && iconBtn("redo", "Regenerate", () => regenerate(img)),
        iconBtn("download", "Download original", () => download(img)),
        iconBtn("trash", "Delete", () => remove(img))));
  }
  return h("article", { class: "tile" }, frame,
    h("div", { class: "cap" }, h("span", {}, sceneName(img) || modelName(img.model)), h("time", { datetime: img.created_at }, date(img.created_at))));
}
let columnCount = 0;
function drawGrid() {
  const grid = $("grid");
  // Shortest-column masonry: newest stays top left, every image keeps its shape.
  const width = grid.clientWidth || 800;
  columnCount = Math.max(width < 420 ? 1 : 2, Math.min(6, Math.round(width / 290)));
  const columns = Array.from({ length: columnCount }, () => ({ el: h("div", { class: "col" }), height: 0 }));
  for (const img of images) {
    const shortest = columns.reduce((a, b) => (b.height < a.height - 0.001 ? b : a));
    shortest.el.append(tile(img));
    shortest.height += 1 / ratioOf(img) + 0.15;
  }
  grid.replaceChildren(...columns.map((c) => c.el));
  $("more").hidden = !hasMore;
  $("empty").hidden = images.length > 0;
  if (!images.length) {
    const [title, text] = {
      recent: ["Nothing here yet", "Write a prompt and generate. Every image you make shows up here and stays on this computer."],
      lifestyle: ["No lifestyle photos yet", "Add photos of the product, pick your shots, and generate. Each photo follows the brand book and is finished with Grade 01."],
      saved: ["No saved artwork", "Save the images worth keeping and they'll collect here."],
      project: ["This project is empty", "New images go here while the project is open. You can also move existing ones in from the image viewer."],
    }[view.name];
    $("empty").replaceChildren(h("h2", {}, title), h("p", {}, text));
  }
  tick();
}
function tick() {
  for (const el of document.querySelectorAll("[data-timer]")) {
    const img = images.find((i) => i.id === Number(el.dataset.timer));
    if (!img) continue;
    const from = startedAt.get(img.id) || Date.parse(img.created_at);
    el.textContent = `Generating, ${Math.max(0, Math.round((Date.now() - from) / 1000))}s`;
  }
}
setInterval(tick, 1000);

let polling = false;
async function poll() {
  if (polling) return;
  polling = true;
  try {
    for (;;) {
      const ids = [...new Set([...images, ...family].filter((i) => i.status === "pending").map((i) => i.id))];
      if (!ids.length) break;
      await new Promise((r) => setTimeout(r, 1200));
      let fresh;
      try { fresh = await api("/images/status?ids=" + ids.join(",")); } catch { continue; }
      const finished = fresh.filter((i) => i.status !== "pending");
      if (finished.length) {
        finished.forEach(replaceImage);
        drawGrid(); showFinished(finished);
        await refreshState().catch(() => {});
      }
    }
  } finally { polling = false; }
}
function replaceImage(img) {
  const at = images.findIndex((i) => i.id === img.id);
  if (at >= 0) images[at] = img;
  const kin = family.findIndex((i) => i.id === img.id);
  if (kin >= 0) family[kin] = img;
}

/* ---------- image actions ---------- */
const toggleSaved = guard(async (img) => {
  const fresh = await api("/images/" + img.id, { method: "PATCH", body: { saved: !img.saved } });
  replaceImage(fresh);
  if (view.name === "saved" && !fresh.saved && viewing === null) images = images.filter((i) => i.id !== img.id);
  drawGrid(); await refreshState();
  if (viewing === img.id) drawViewer();
});
const useAsReference = guard(async (img) => {
  const ref = await api(`/images/${img.id}/reference`, { method: "POST" });
  if ($("viewer").open) $("viewer").close();
  attach([ref]);
  $("prompt").focus();
  toast(mode === "photo" ? "Added to the product photos." : "Added as a reference. Describe what to change.");
});
const useFor = guard(async (img, role) => {
  const ref = await api(`/images/${img.id}/reference`, { method: "POST" });
  $("viewer").close();
  if (mode === "photo") await go({ name: "recent" });
  giveRole(role, [ref]);
  $("prompt").focus();
  toast(`Using it for ${role}. Describe the new design.`);
});
const shootIt = guard(async (img) => {
  const ref = await api(`/images/${img.id}/reference`, { method: "POST" });
  $("viewer").close();
  await go({ name: "lifestyle" });
  attach([ref]);
  toast("Added to the product photos. Pick your shots.");
});
const regenerate = guard(async (img) => {
  const list = await api(`/images/${img.id}/regenerate`, { method: "POST" });
  if ($("viewer").open) $("viewer").close();
  if (!addStarted(list)) toast("Regenerating. The new image will be in Recent generations.");
  else $("gallery").scrollTop = 0;
});
const retry = guard(async (img) => {
  const list = await api(`/images/${img.id}/regenerate`, { method: "POST" });
  await api("/images/" + img.id, { method: "DELETE" });
  images = images.filter((i) => i.id !== img.id);
  addStarted(list);
});
function download(img, query = "") { h("a", { href: `/api/images/${img.id}/download${query}`, download: "" }).click(); }
const remove = guard(async (img) => {
  await api("/images/" + img.id, { method: "DELETE" });
  const at = images.findIndex((i) => i.id === img.id);
  images = images.filter((i) => i.id !== img.id);
  family = family.filter((i) => i.id !== img.id);
  if (viewing === img.id) {
    const from = Math.max(at, 0);
    const near = [...family].reverse().find((i) => i.status === "done")
      || images.slice(from).concat(images.slice(0, from).reverse()).find((i) => i.status === "done");
    if (near) show(near.id); else $("viewer").close();
  }
  drawGrid(); await refreshState();
  if (img.status !== "done") return;
  toast("Image deleted.", { label: "Undo", run: guard(async () => {
    await api(`/images/${img.id}/restore`, { method: "POST" });
    await loadImages(); await refreshState();
    if (viewing) await loadFamily();
  }) });
});
const moveTo = guard(async (img, id) => {
  replaceImage(await api("/images/" + img.id, { method: "PATCH", body: { project_id: id } }));
  await refreshState();
  toast(id ? `Moved to ${app.projects.find((p) => p.id === id).name}.` : "Removed from project.");
});
const reusePrompt = guard(async (img) => {
  if (img.scene) {
    $("viewer").close();
    await go({ name: "lifestyle" });
    // A follow-up's first reference is the photo it came from, not the product.
    decks.photo = { prompt: img.mode === "change" ? "" : img.prompt, refs: img.refs.slice(img.mode ? 1 : 0), roles, opts: { ...opts, model: img.model, aspect: img.aspect, size: img.size, light: img.light, scenes: [img.scene] } };
    useDeck("photo");
    return;
  }
  if (mode === "photo") await go({ name: "recent" });
  $("prompt").value = img.prompt;
  const busy = Object.values(img.roles).flat();
  refs = img.refs.filter((r) => !busy.includes(r.id));
  roles = Object.fromEntries(Object.keys(ROLES).map((k) => [k, img.refs.filter((r) => img.roles[k]?.includes(r.id))]));
  if (img.imported) refs = [];
  else opts = { model: img.model, aspect: img.aspect, size: img.size, tee: img.tee, count: opts.count, style_id: img.style_id };
  $("viewer").close(); drawSidebar(); drawOptions(); drawRefs(); $("prompt").focus();
});

/* ---------- viewer ---------- */
const viewable = () => images.filter((i) => i.status === "done");
function openViewer(id) { change = ""; family = []; show(id); if (!$("viewer").open) $("viewer").showModal(); }
function show(id) { viewing = id; drawViewer(); if (!family.some((i) => i.id === id)) { family = []; drawStrip(); loadFamily(); } }
const loadFamily = guard(async () => {
  const asked = viewing, data = await api(`/images/${asked}/family`);
  if (asked !== viewing) return;
  family = data; drawStrip(); poll();
});
function drawStrip() {
  $("strip").replaceChildren(...(family.length < 2 ? [] : family.map((v, n) => {
    if (v.status === "pending") return h("div", { class: "wait", title: "Generating" });
    if (v.status === "failed") return h("button", { type: "button", class: "bad", title: v.error, onclick: () => toast(v.error) }, "Failed");
    return h("button", { type: "button", title: n ? v.prompt : "Original", "aria-label": n ? `Version ${n}: ${v.prompt}` : "Original", "aria-current": v.id === viewing ? "true" : null, onclick: () => show(v.id) }, h("img", { src: v.thumb, alt: "" }));
  })));
}
function showFinished(finished) {
  if (viewing === null) return;
  drawStrip();
  const failed = finished.find((i) => i.status === "failed" && family.some((f) => f.id === i.id));
  if (failed) toast(failed.error);
  // Jump to the first new version, unless the person moved on or is mid-sentence.
  const ready = finished.find((i) => i.status === "done" && awaited.includes(i.id));
  if (ready && viewing === awaitedFrom && !change) { awaited = []; show(ready.id); drawStrip(); }
}
let awaited = [], awaitedFrom = null;
const iterate = guard(async (img, mode) => {
  // A change keeps the image's own look, so the chosen style only shapes new designs.
  const list = await api(`/images/${img.id}/iterate`, { method: "POST", body: {
    mode, prompt: change, count: versions, model: opts.model, size: opts.size, style_id: mode === "similar" ? opts.style_id : null } });
  change = ""; awaited = list.map((i) => i.id); awaitedFrom = img.id;
  family = [...family, ...[...list].reverse()];
  addStarted(list); drawViewer();
  $("strip").scrollLeft = $("strip").scrollWidth;
});
function step(by) {
  const list = viewable(), next = list[list.findIndex((i) => i.id === viewing) + by];
  if (next) { change = ""; show(next.id); }
}
function drawViewer() {
  const list = viewable(), at = list.findIndex((i) => i.id === viewing), img = findImage(viewing);
  if (!img) return $("viewer").close();
  drawStrip();
  const canvas = h("div", { class: "canvas" });
  canvas.append(h("img", { src: img.url, alt: img.prompt.slice(0, 200), title: "Click to switch between fit and full size", onclick: () => canvas.classList.toggle("full") }));
  $("stage").replaceChildren(canvas);
  if (at > 0) $("stage").append(iconBtn("left", "Previous image", () => step(-1), { class: "icon-btn step prev" }));
  if (at >= 0 && at < list.length - 1) $("stage").append(iconBtn("right", "Next image", () => step(1), { class: "icon-btn step next" }));

  const facts = [["Model", modelName(img.model)], ["Created", date(img.created_at, true)], ["Pixels", `${img.width} × ${img.height}`],
    ...(img.imported ? [] : [["Aspect ratio", img.aspect === "auto" ? "Auto" : img.aspect], ["Resolution", img.size === "512" ? "512px" : img.size]])];
  const usedStyle = app.styles.find((s) => s.id === img.style_id);
  if (usedStyle) facts.push(["Style", usedStyle.name]);
  if (img.scene) facts.unshift(["Shot", sceneName(img) || "Retired shot"], ["Light", app.lights.find((l) => l.id === img.light)?.name || ""]);
  const price = (model().sizes[opts.size] * versions).toFixed(2);
  const wanted = h("textarea", { id: "change", rows: 2, maxlength: 20000, placeholder: img.scene ? "Crop in closer, turn them away from the camera" : "Thicker lines, drop the text, make it two colors", oninput: (e) => { change = e.target.value; apply.disabled = !change.trim(); } });
  wanted.value = change;
  const apply = h("button", { type: "button", class: "btn primary", disabled: !change.trim(), onclick: () => iterate(img, "change") }, "Make changes");
  wanted.addEventListener("keydown", (e) => { if ((e.metaKey || e.ctrlKey) && e.key === "Enter" && change.trim()) { e.preventDefault(); iterate(img, "change"); } });
  const howMany = h("div", { class: "choices segments", role: "group", "aria-label": "Versions", onchange: (e) => { versions = Number(e.target.value); drawViewer(); } },
    [1, 2, 4, 8].map((n) => choice("versions", n, n === versions, [String(n)])));
  const board = h("select", { id: "to-style", onchange: (e) => addToStyle(img, e.target.value) }, h("option", { value: "" }, "Choose a style"),
    ...app.styles.map((s) => h("option", { value: s.id }, s.name)), h("option", { value: "new" }, "New style from this image…"));
  const button = (name, label, run, cls = "") => h("button", { type: "button", class: "btn " + cls, onclick: run }, name && icon(name), label);
  const project = h("select", { id: "move", onchange: (e) => moveTo(img, Number(e.target.value) || null) },
    h("option", { value: "" }, "No project"), ...app.projects.map((p) => h("option", { value: p.id }, p.name)));
  project.value = img.project_id ?? "";
  $("details").replaceChildren(
    h("div", { class: "details-head" }, h("span", {}, at >= 0 ? `${at + 1} of ${list.length}${hasMore ? "+" : ""}` : "Earlier version"), iconBtn("close", "Close", () => $("viewer").close())),
    h("p", { class: "prompt" }, img.prompt || (img.scene && !img.mode ? sceneName(img) : "More like the original")),
    h("div", { class: "iterate" }, h("label", { class: "sr", for: "change" }, "What should change?"), wanted, howMany,
      h("div", { class: "pair" }, apply, h("button", { type: "button", class: "btn", onclick: () => iterate(img, "similar") }, "More like this")),
      h("p", { class: "hint" }, `${versions} version${versions > 1 ? "s" : ""} with ${modelName(opts.model)} at ${opts.size === "512" ? "512px" : opts.size}, about $${price}`)),
    img.refs.length ? h("div", { class: "refs" }, img.refs.map((r) => h("img", { src: r.url, alt: "Reference: " + r.name, title: Object.keys(ROLES).filter((k) => img.roles[k]?.includes(r.id)).map((k) => ROLES[k][0]).join(" and ") || r.name }))) : "",
    h("dl", {}, facts.map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
    !img.scene ? h("div", {}, h("p", { class: "lead" }, "Start a new design with its"), h("div", { class: "trio" },
      Object.entries(ROLES).map(([role, [name]]) => h("button", { type: "button", class: "btn", onclick: () => useFor(img, role) }, name)))) : "",
    h("div", { class: "actions" },
      img.scene && button("image", "Use as reference", () => useAsReference(img)), img.scene ? button("download", "Ungraded copy", () => download(img, "?ungraded=true")) : button("shirt", "Print file", () => printDialog(img)),
      button("download", "Download", () => download(img)), button("bookmark", img.saved ? "Unsave" : "Save", () => toggleSaved(img)),
      !img.imported && button("redo", "Regenerate", () => regenerate(img)), !img.imported && button("edit", img.scene ? "Reuse setup" : "Reuse prompt", () => reusePrompt(img)),
      !img.scene && button("camera", "Lifestyle shot", () => shootIt(img)),
      button("trash", "Delete image", () => remove(img), "quiet danger wide")),
    h("div", { class: "filing" }, h("div", { class: "field" }, h("label", { for: "to-style" }, "Add to style"), board),
      h("div", { class: "field" }, h("label", { for: "move" }, "Project"), project)));
}
$("viewer").addEventListener("close", () => { viewing = null; family = []; document.body.append($("toasts")); if (view.name === "saved") loadImages().catch(() => {}); });
$("viewer").addEventListener("keydown", (e) => {
  if (e.target.matches("select, textarea, input")) return;
  if (e.key === "ArrowLeft") step(-1);
  if (e.key === "ArrowRight") step(1);
});

/* ---------- dialogs ---------- */
function sheet(title, ...content) {
  $("sheet").classList.remove("wide");
  $("sheet").replaceChildren(h("div", { class: "sheet-head" }, h("h2", {}, title), iconBtn("close", "Close", () => $("sheet").close())), ...content);
  $("sheet").setAttribute("aria-label", title);
  if (!$("sheet").open) $("sheet").showModal();
}
$("sheet").addEventListener("close", () => document.body.append($("toasts")));
function nameDialog(project) {
  const input = h("input", { class: "input", id: "project-name", maxlength: 80, required: true, autocomplete: "off", value: project?.name || "", placeholder: "Summer drop, tee graphics" });
  sheet(project ? "Rename project" : "New project", h("form", { class: "field", onsubmit: guard(async (e) => {
    e.preventDefault();
    if (!input.value.trim()) return;
    if (project) { await api("/projects/" + project.id, { method: "PATCH", body: { name: input.value } }); await refreshState(); }
    else { const made = await api("/projects", { method: "POST", body: { name: input.value } }); await refreshState(); await go({ name: "project", id: made.id }); }
    $("sheet").close();
  }) }, h("label", { for: "project-name" }, "Name"), input,
    h("div", { class: "row end" }, h("button", { type: "submit", class: "btn primary" }, project ? "Rename" : "Create project"))));
  input.focus(); input.select();
}
function confirmDeleteProject(project) {
  sheet(`Delete “${project.name}”?`, h("p", {}, "The images stay in Recent generations. Only the project is removed."),
    h("div", { class: "row end" }, h("button", { type: "button", class: "btn", onclick: () => $("sheet").close() }, "Keep project"),
      h("button", { type: "button", class: "btn danger", onclick: guard(async () => {
        await api("/projects/" + project.id, { method: "DELETE" });
        if (target === project.id) target = null;
        $("sheet").close(); await refreshState(); await go({ name: "recent" });
      }) }, "Delete project")));
}
function openSettings() {
  const input = h("input", { class: "input", id: "key", type: "password", autocomplete: "off", spellcheck: "false", placeholder: "Paste a key from Google AI Studio" });
  const status = h("p", { class: "state", role: "status" });
  const say = (text, good) => { status.textContent = text; status.className = "state " + (good === undefined ? "" : good ? "good" : "bad"); };
  const where = { ".env": "Using the key in your project's .env file.", settings: "Using a key you added here.", environment: "Using a key from your computer's environment variables." };
  const external = (url, text) => h("a", { href: url, target: "_blank", rel: "noopener" }, text);
  sheet("Settings",
    h("section", {}, h("h3", {}, "Google API key"), h("p", {}, app.key_source ? where[app.key_source] : "No key found yet. "),
      h("form", { onsubmit: async (e) => {
        e.preventDefault();
        if (!input.value.trim()) return;
        say("Checking the key with Google");
        try { await api("/settings/key", { method: "PUT", body: { key: input.value } }); await refreshState(); drawGenerate(); openSettings(); toast("Key saved."); }
        catch (err) { say(err.message, false); }
      } }, h("label", { class: "sr", for: "key" }, "API key"),
        h("div", { class: "row" }, input, h("button", { type: "submit", class: "btn" }, app.key_source ? "Replace" : "Save key"))),
      h("div", { class: "row" },
        app.key_source && h("button", { type: "button", class: "btn", onclick: async () => {
          say("Checking with Google");
          try { const r = await api("/settings/check", { method: "POST" }); say(r.message, r.ok); } catch (err) { say(err.message, false); }
        } }, "Check connection"),
        app.key_source === "settings" && h("button", { type: "button", class: "btn quiet", onclick: guard(async () => { await api("/settings/key", { method: "DELETE" }); await refreshState(); drawGenerate(); openSettings(); }) }, "Remove this key")),
      status),
    h("section", {}, h("h3", {}, "Billing"), h("p", {}, "Image models have no free quota, so the key's Google project needs billing. ",
      external("https://aistudio.google.com/api-keys", "Check your key's billing tier"), ".")),
    h("section", {}, h("h3", {}, "Your files"), h("p", {}, "Original images are kept on this computer in:", h("code", {}, app.library))));
}

const addToStyle = guard(async (img, value) => {
  if (!value) return;
  const ref = await api(`/images/${img.id}/reference`, { method: "POST" });
  if (value === "new") return styleDialog(null, [ref]);
  const style = app.styles.find((s) => s.id === Number(value)), ids = style.refs.map((r) => r.id);
  if (!ids.includes(ref.id)) {
    if (ids.length >= app.max_style_images) { drawViewer(); return toast(`A style holds up to ${app.max_style_images} images. Remove one first.`); }
    await api("/styles/" + style.id, { method: "PUT", body: { name: style.name, guide: style.guide, refs: [...ids, ref.id] } });
    await refreshState();
  }
  drawViewer(); toast(`Added to ${style.name}.`);
});
function styleDialog(style, start = []) {
  let board = style ? [...style.refs] : start, busy = 0;
  const max = app.max_style_images;
  const name = h("input", { class: "input", id: "style-name", maxlength: 80, autocomplete: "off", value: style?.name || "", placeholder: "Vintage court crests" });
  const guide = h("textarea", { class: "input", id: "style-guide", rows: 6, maxlength: 6000, placeholder: "Filled in from your images when you save. Edit it any time to add rules, like “never use gradients”." });
  guide.value = style?.guide || "";
  const picker = h("input", { type: "file", accept: "image/*", multiple: true, hidden: true, onchange: (e) => { add([...e.target.files]); e.target.value = ""; } });
  const grid = h("div"), status = h("p", { class: "state", role: "status" });
  const say = (text, bad) => { status.textContent = text; status.className = "state " + (bad ? "bad" : ""); };
  const read = h("button", { type: "button", class: "btn quiet", onclick: () => describe() }, "Rewrite from images");
  const save = h("button", { type: "submit", class: "btn primary" }, "Save style");
  const draw = () => {
    grid.className = board.length || busy ? "board" : "board-empty";
    grid.replaceChildren(...(board.length || busy ? [
      ...board.map((r) => h("div", { class: "ref" }, h("img", { src: r.url, alt: r.name }),
        h("button", { type: "button", "aria-label": "Remove " + r.name, onclick: () => { board = board.filter((x) => x !== r); draw(); } }, icon("close")))),
      ...Array.from({ length: busy }, () => h("div", { class: "ref loading" }))]
      : [h("p", {}, "Drop in 5 to 15 images you love. They can come from anywhere.")]));
    read.disabled = !board.length || busy > 0; save.disabled = busy > 0;
  };
  const merge = (list) => { for (const r of list) if (board.length < max && !board.some((x) => x.id === r.id)) board.push(r); };
  async function add(files) {
    files = files.filter((f) => f.type.startsWith("image/"));
    const room = max - board.length;
    if (files.length > room) say(`A style holds up to ${max} images.`, true);
    files = files.slice(0, Math.max(0, room)); busy += files.length; draw();
    await Promise.all(files.map(async (file) => {
      const form = new FormData(); form.append("files", file);
      try { merge(await api("/refs", { method: "POST", form })); } catch (e) { say(e.message, true); }
      busy--; draw();
    }));
  }
  async function addSaved() {
    try {
      const list = (await api("/images?view=saved")).images.filter((i) => i.status === "done").slice(0, max);
      if (!list.length) return say("You haven't saved any artwork yet.", true);
      for (const i of list) merge([await api(`/images/${i.id}/reference`, { method: "POST" })]);
      draw();
    } catch (e) { say(e.message, true); }
  }
  async function describe() {
    save.disabled = read.disabled = true; say("Studying your images");
    try { guide.value = (await api("/styles/describe", { method: "POST", body: { refs: board.map((r) => r.id) } })).guide; say(""); return true; }
    catch (e) { say(e.message, true); return false; }
    finally { draw(); }
  }
  const form = h("form", { onsubmit: async (e) => {
    e.preventDefault();
    if (!name.value.trim()) { say("Give the style a name.", true); return name.focus(); }
    // If the images can't be read, they still work as references without a written guide.
    const written = guide.value.trim() || !board.length || await describe();
    try {
      const saved = await api(style ? "/styles/" + style.id : "/styles", { method: style ? "PUT" : "POST", body: { name: name.value, guide: guide.value, refs: board.map((r) => r.id) } });
      opts.style_id = saved.id; await refreshState(); drawGenerate(); saveDraft(); $("sheet").close();
      if (viewing) drawViewer();
      toast(written ? `“${name.value.trim()}” is on for new images.` : "Style saved without a written guide. Open it to try again.");
    } catch (err) { say(err.message, true); }
  } },
    h("div", { class: "field" }, h("label", { for: "style-name" }, "Name"), name),
    h("div", { class: "field" }, h("label", {}, "Images you like"), grid, picker,
      h("div", { class: "board-actions" }, h("button", { type: "button", class: "btn", onclick: () => picker.click() }, icon("up"), "Add images"),
        h("button", { type: "button", class: "btn quiet", onclick: addSaved }, "Add saved artwork"))),
    h("div", { class: "field" }, h("div", { class: "split" }, h("label", { for: "style-guide" }, "Style guide"), read), guide),
    status,
    h("div", { class: "row split" }, style ? h("button", { type: "button", class: "btn quiet danger", onclick: guard(async () => {
      await api("/styles/" + style.id, { method: "DELETE" }); $("sheet").close(); await refreshState();
      toast("Style deleted.", { label: "Undo", run: guard(async () => { await api("/styles", { method: "POST", body: { name: style.name, guide: style.guide, refs: style.refs.map((r) => r.id) } }); await refreshState(); }) });
    }) }, "Delete style") : h("span"), save));
  form.addEventListener("dragover", (e) => { e.preventDefault(); e.stopPropagation(); });
  form.addEventListener("drop", (e) => { e.preventDefault(); e.stopPropagation(); add([...e.dataTransfer.files]); });
  sheet(style ? "Edit style" : "New style", form);
  $("sheet").classList.add("wide");
  $("sheet").addEventListener("close", () => { if (viewing) drawViewer(); }, { once: true });
  draw(); name.focus();
}
function printDialog(img) {
  let size = "front", remove = true, shirt = img.tee || "dark", url = null, turn = 0;
  const proof = h("div", { class: "proof" }), facts = h("p", { class: "state", role: "status" });
  const save = h("button", { type: "button", class: "btn primary", onclick: () => h("a", { href: path(false), download: "" }).click() }, "Download print file");
  const path = (preview) => `/api/images/${img.id}/print?size=${size}&remove=${remove}` + (preview ? "&preview=true" : "");
  async function draw() {
    const mine = ++turn;
    proof.className = "proof " + shirt; proof.replaceChildren("Preparing the print file"); facts.textContent = ""; save.disabled = true;
    try {
      const reply = await fetch(path(true));
      if (!reply.ok) throw new Error((await reply.json()).detail);
      const info = JSON.parse(reply.headers.get("X-Print")), blob = await reply.blob();
      if (mine !== turn) return;
      if (url) URL.revokeObjectURL(url);
      url = URL.createObjectURL(blob);
      proof.replaceChildren(h("img", { src: url, alt: "Print preview" }));
      const sharp = info.native_dpi >= 200;
      facts.className = "state " + (sharp ? "good" : "bad");
      facts.textContent = `${info.width_in} × ${info.height_in} in at 300 DPI. ` + (info.native_dpi >= 300 ? "Full detail at this size."
        : `The artwork itself has ${info.native_dpi} DPI of real detail, ${sharp ? "which prints well." : "so it may print soft. " + (img.size === "4K" ? "Use a smaller print size, or ask for artwork that fills the frame." : "Generate it at 4K.")}`);
      save.disabled = false;
    } catch (e) { if (mine === turn) proof.replaceChildren(e.message || "Couldn't prepare the print file."); }
  }
  const group = (label, name, options, current, set) => h("fieldset", { onchange: (e) => { set(e.target.value); draw(); } }, h("legend", {}, label),
    h("div", { class: "choices segments" }, options.map(([v, t]) => choice(name, v, v === current, [t]))));
  sheet("Export for print", proof,
    group("Print size, up to", "print-size", [["front", "Front 12×16"], ["oversized", "Oversized 15×18"], ["chest", "Chest 4×4"]], size, (v) => { size = v; }),
    group("Background", "print-back", [["yes", "Transparent"], ["no", "Keep"]], "yes", (v) => { remove = v === "yes"; }),
    group("Preview on", "print-shirt", [["dark", "Dark tee"], ["light", "Light tee"]], shirt, (v) => { shirt = v; }),
    facts, h("div", { class: "row end" }, save));
  $("sheet").addEventListener("close", () => { turn++; if (url) URL.revokeObjectURL(url); }, { once: true });
  draw();
}

/* ---------- wiring ---------- */
$("menu").append(icon("menu"));
$("new-project").append(icon("plus"), h("span", {}, "New project"));
$("open-settings").append(icon("sliders"), h("span", {}, "Settings"));
$("menu").onclick = () => toggleMenu(true);
$("scrim").onclick = () => toggleMenu(false);
$("new-project").onclick = () => { toggleMenu(false); nameDialog(); };
$("open-settings").onclick = () => { toggleMenu(false); openSettings(); };
$("notice-settings").onclick = openSettings;
$("shortcut").textContent = /Mac|iPhone|iPad/.test(navigator.platform) ? "⌘↵" : "Ctrl ↵";
$("prompt").addEventListener("input", () => { drawGenerate(); saveDraft(); });
$("clear").onclick = clearPrompt;
$("add-refs").onclick = () => $("file").click();
$("file").onchange = (e) => { upload(e.target.files); e.target.value = ""; };
$("import-file").onchange = (e) => { importFiles(e.target.files); e.target.value = ""; };
$("style").onchange = (e) => {
  if (e.target.value === "new") { e.target.value = opts.style_id ?? ""; return styleDialog(); }
  opts.style_id = Number(e.target.value) || null; saveDraft();
};
$("target").onchange = (e) => { target = Number(e.target.value) || null; };
$("composer").addEventListener("submit", (e) => { e.preventDefault(); generate(); });
$("composer").addEventListener("change", (e) => {
  const { name, value } = e.target;
  if (name === "scene") {
    opts.scenes = [...$("shots").querySelectorAll(":checked")].map((box) => box.value);
    drawGenerate(); return saveDraft();
  }
  if (!["model", "aspect", "size", "count", "tee", "light"].includes(name)) return;
  opts[name] = name === "count" ? Number(value) : value || null;
  // One 4K image at a time: finals cost the most, so extra copies are a choice.
  if (name === "tee" && value) Object.assign(opts, { model: "gemini-3-pro-image", aspect: "4:5", size: "4K", count: 1 });
  drawOptions(); saveDraft();
});
document.addEventListener("keydown", (e) => {
  if ((e.metaKey || e.ctrlKey) && e.key === "Enter" && !document.querySelector("dialog[open]")) { e.preventDefault(); generate(); }
  if (e.key === "Escape") toggleMenu(false);
});
$("prompt").addEventListener("paste", (e) => {
  const files = [...e.clipboardData.files];
  if (files.length) { e.preventDefault(); upload(files); }
});
const hasFiles = (e) => e.dataTransfer?.types.includes("Files");
// Files dropped on the gallery join the library; anywhere else they become references.
const overGallery = (e) => Boolean(e.target.closest?.("#gallery"));
function markDrop(where) { $("dropzone").classList.toggle("dragging", where === "refs"); $("gallery").classList.toggle("dragging", where === "library"); }
addEventListener("dragover", (e) => {
  if (!hasFiles(e)) return;
  e.preventDefault();
  if (!document.querySelector("dialog[open]")) markDrop(overGallery(e) ? "library" : "refs");
});
addEventListener("dragleave", (e) => { if (!e.relatedTarget) markDrop(null); });
addEventListener("drop", (e) => {
  markDrop(null);
  if (!hasFiles(e)) return;
  e.preventDefault();
  if (document.querySelector("dialog[open]")) return;
  (overGallery(e) ? importFiles : upload)(e.dataTransfer.files);
});
$("more").onclick = guard(async () => {
  const asked = view, data = await api(listPath(images.at(-1).id));
  if (asked !== view) return;
  images.push(...data.images); hasMore = data.more; drawGrid();
});
new ResizeObserver(() => {
  const width = $("grid").clientWidth;
  const next = Math.max(width < 420 ? 1 : 2, Math.min(6, Math.round(width / 290)));
  if (columnCount && width && next !== columnCount) drawGrid();
}).observe($("gallery"));

(async () => {
  try {
    app = await api("/state");
    decks = loadDraft();
    useDeck("art");
    drawSidebar(); drawHead();
    await loadImages();
  } catch (e) { toast(e.message); }
})();
