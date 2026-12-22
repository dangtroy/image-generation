# REMIGE AI Design Studio

A private, local studio for generating and editing REMIGE artwork with Google's Nano Banana image models.

## Install or update

Paste this into Terminal once. It adds the studio to `~/Downloads/remige-nano-banana-studio` and opens it:

```bash
curl -fsSL https://raw.githubusercontent.com/dangtroy/image-generation/claude/amazing-ritchie-tr1vdi/install.sh | bash
```

It only adds `studio/` and `REMIGE Studio.command` (plus any missing `.gitignore` lines). Your `.env`, `scripts/` and other files are not changed. For a different folder, end the command with `| bash -s -- "/path/to/folder"`.

After that, double-click **REMIGE Studio.command** to start. Close its window to quit.

## Print-ready tees

Set **Artwork for** to Dark tee or Light tee. That switches to Nano Banana Pro, 4:5 and 4K, and asks for isolated artwork on a flat background. Then open the image and choose **Export for print** for a transparent, 300 DPI PNG at real print size.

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
