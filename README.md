# GitHub Quick Uploader

A modern, dark-themed PySide6 desktop app for uploading a single file or an entire project folder to GitHub, either into an existing repository or a brand-new one.

The whole application lives in one file, `github_uploader.py`.

## Features

- Browser login via GitHub OAuth **Device Flow** (no backend server needed)
- Fallback login via an existing **GitHub CLI** session (`gh auth token`)
- Fallback login via a **Personal Access Token**
- Credentials stored in the OS keyring, with a `0600` config file fallback
- Repository picker with search and refresh
- Upload a **project folder** (recursive, with editable ignore rules) or a **single file**
- Create **new repositories** (public or private) and upload into them
- Creates or updates files via the GitHub Contents API (handles existing file `sha`)
- Background worker threads, live progress, live color-coded log, and **Cancel**
- Rate-limit handling with automatic backoff, plus clear error messages

## Requirements

- Python 3.9 or newer
- A GitHub account
- Internet access

Python packages:

- `PySide6` (GUI)
- `requests` (GitHub REST API)
- `keyring` (optional, but recommended for secure token storage)

## Installation

```bash
python -m venv .venv
# macOS / Linux
source .venv/bin/activate
# Windows (PowerShell)
.venv\Scripts\Activate.ps1

pip install PySide6 requests keyring
```

## Running the App

```bash
python github_uploader.py
```

On first launch you will see the **Sign in to GitHub** screen. Later launches go straight to the workspace, using your saved token.

## Setting Up GitHub Authentication

You have three ways to sign in. The first one is recommended.

### Option 1: Browser login with Device Flow (recommended)

Device Flow needs a GitHub OAuth App Client ID. This is a one-time setup for whoever distributes the app.

1. Go to **GitHub → Settings → Developer settings → OAuth Apps → New OAuth App**
   (direct link: <https://github.com/settings/developers>).
2. Fill in:
   - **Application name:** GitHub Quick Uploader
   - **Homepage URL:** any valid URL, for example `https://github.com`
   - **Authorization callback URL:** any valid URL (not used by Device Flow)
3. After creating the app, tick **Enable Device Flow** and save.
4. Copy the **Client ID**. It looks like `Ov23li...`. (A client secret is not needed.)
5. Provide the Client ID in one of two ways:
   - Edit the constant near the top of `github_uploader.py`:
     ```python
     GITHUB_CLIENT_ID = "Ov23liXXXXXXXXXXXX"
     ```
   - Or set an environment variable before launching:
     ```bash
     # macOS / Linux
     export GITHUB_CLIENT_ID="Ov23liXXXXXXXXXXXX"
     # Windows (PowerShell)
     $env:GITHUB_CLIENT_ID="Ov23liXXXXXXXXXXXX"
     ```

When you click **Continue with GitHub**, the app:

1. Requests a short device code from GitHub.
2. Copies the code to your clipboard (you can turn this off).
3. Opens the GitHub verification page in your browser.
4. Polls GitHub until you approve the request, then stores the token.

The requested scopes are `repo` and `read:user`.

### Option 2: GitHub CLI session

If you already use the [GitHub CLI](https://cli.github.com/), run this once:

```bash
gh auth login
```

Then click **Use GitHub CLI session (gh)** in the app. The app reads the token with `gh auth token`.

### Option 3: Personal Access Token

Create a token at <https://github.com/settings/tokens>. A classic token needs the `repo` scope. A fine-grained token needs read and write access to **Contents** and **Administration** (required to create repositories). Paste it into the token field and click **Use token**.

## Using the App

After signing in you will see two workflow cards.

### Mode 1: Add a file to an existing repository

1. Choose **Add to existing repository**.
2. In the left panel, search for and select a repository. Click **Refresh** if your repo list is out of date.
3. Under **Source**, choose either:
   - **Project folder**: pick a folder. The app scans it recursively and applies the ignore rules. Use **Edit ignore rules** to change them.
   - **Single file**: pick one file.
4. Optionally enter a **target subfolder** (for example `apk_patcher/` or `src/tools`).
5. Optionally enter a **branch**. If you leave it empty, the repository's default branch is used.
6. Write a **commit message**.
7. Click **Upload to GitHub**. The log shows each file as `[OK]`, `[SKIP]`, or `[FAIL]`.

### Mode 2: Add a file to a new repository

1. Choose **Add to new repository**.
2. Enter a **repository name**. Only letters, numbers, dots, hyphens and underscores are allowed.
3. Optionally add a **description**.
4. Choose **Public** or **Private**.
5. Optionally tick **Initialize with README.md**.
6. Choose a folder or single file, set the subfolder, and write a commit message.
7. Click **Upload to GitHub**. When the upload completes, the left panel shows a link to the new repository.

## Ignore Rules

Default ignore patterns:

```
.git/   __pycache__/   *.pyc   node_modules/   .venv/   venv/
.DS_Store   *.keystore   .idea/   .vscode/   Thumbs.db
```

Rules follow a gitignore-like syntax:

- `name/` ignores a directory with that name anywhere in the tree.
- `*.ext` ignores matching file names anywhere.
- `dir/file.txt` matches a path relative to the project root.

## Limitations

- The GitHub Contents API accepts files up to **100 MB**. Larger files are skipped with a `[SKIP]` message.
- Files over 50 MB produce a `[WARN]` before upload.
- Each file is committed separately, so a large folder creates many commits. Repositories with many files take a while to upload, because GitHub rate limits apply.
- Binary files are sent as base64, which works for any file type.

## Troubleshooting

| Problem | Fix |
| --- | --- |
| "No GitHub OAuth Client ID configured" | Set `GITHUB_CLIENT_ID` as described above. |
| Device code expires | Click **Continue with GitHub** again. Codes last about 15 minutes. |
| "Repository not found" | The token may lack access to that repository. Re-check its scopes. |
| "Branch does not exist" | Enter an existing branch name, or leave the field empty. |
| Rate limit reached | The app waits and retries automatically. For very long waits, try again later. |
| Keyring error on Linux | Install a secret service backend (for example `gnome-keyring`), or rely on the file fallback. |

## Security Notes

- Tokens are stored in the OS keyring when available. Otherwise they are written to `~/.config/github-quick-uploader/config.json` with `0600` permissions.
- Use **Sign out** in the header to delete the stored token.
- Only grant the scopes you need.

## Project Layout

```
github_uploader.py   # the whole application
README.md            # this file
```
