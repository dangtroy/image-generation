# REMIGE AI Design Studio

A private, local studio for generating and editing REMIGE artwork with Google's Nano Banana image models.

## Install or update

Paste this into Terminal once. It adds the studio to `~/Downloads/remige-nano-banana-studio` and opens it:

```bash
curl -fsSL https://raw.githubusercontent.com/dangtroy/image-generation/claude/amazing-ritchie-tr1vdi/install.sh | bash
```

It only adds `studio/` and `REMIGE Studio.command` (plus any missing `.gitignore` lines). Your `.env`, `scripts/` and other files are not changed. For a different folder, end the command with `| bash -s -- "/path/to/folder"`.

After that, double-click **REMIGE Studio.command** to start. Close its window to quit.

## Getting the look you want

- **Take from your designs:** pick one design for its style, another for its composition, and another for the product, then describe the new design. Pick from your library or upload. The same buttons are under any open image.
- **Saved style:** a board of up to 20 images you like. The studio studies them, writes a style guide you can edit, and sends both with every new image while the style is on. Your best results can be added to it from the image viewer.
- **Import:** drop images from anywhere onto the gallery to browse and iterate on them.
- **Make changes / More like this:** open any image to change one thing, or to get fresh designs in the same look. Every version stays in the strip under the image.

## Print-ready tees

Set **Artwork for** to Dark tee or Light tee. That switches to Nano Banana Pro, 4:5 and 4K, and asks for isolated artwork on a flat background. Then open the image and choose **Print file** for a transparent, 300 DPI PNG at real print size.

## Lifestyle photos

Open **Lifestyle**, add photos of the product, tick the shots you want and generate. You can also open any artwork and choose **Lifestyle shot**. Flat artwork is shown printed on the back of a washed-black tee.

The shot list, light and photo rules follow the REMIGE brand book and live in `studio/lifestyle.py`. Every photo is finished with Grade 01 on your computer. Google's own file is kept too, under **Ungraded copy**. To use your exact grade file, put `REMIGE Grade 01.cube` in the `library` folder.

## Where things live

| | |
|---|---|
| API key | Your existing `.env` (`GEMINI_API_KEY` or `GOOGLE_API_KEY`), or one added in Settings |
| Original images | `library/images/` |
| History and projects | `library/studio.db` |

`library/` and `.env` are ignored by git. The studio only answers on this computer, and the key is only ever sent to Google.

## "Free tier" error

The credit and the API key must be on the same Google project. Open [AI Studio API keys](https://aistudio.google.com/api-keys), find the project your key belongs to, and check its billing tier. If the credit is on another project, create a key there and paste it in Settings.

## Development

```bash
pip install -r studio/requirements.txt pytest httpx
pytest
```

Tests run against `tests/fake_gemini.py`, so they never call Google or cost anything.
