#!/usr/bin/env python3
"""
GitHub Quick Uploader (v3)
==========================

A PySide6 desktop app to:
  * upload a single file or a project folder to an existing GitHub repository,
  * create a new repository and upload into it,
  * restructure an existing repository (move files/folders atomically).

Session persistence: the token is stored in the OS keyring when available,
otherwise encrypted with Windows DPAPI (Windows) or stored with 0600 permissions
(POSIX) in the user's app data directory.

Single-file deliverable: all code lives in this file.

Dependencies: PySide6, requests, keyring (optional, recommended)
Run:          python github_uploader.py
"""

from __future__ import annotations

import base64
import ctypes
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import time
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import quote

import requests
from PySide6.QtCore import Qt, QThread, Signal, Slot
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

try:
    import keyring  # type: ignore
except Exception:  # keyring is optional
    keyring = None


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

APP_NAME = "GitHub Quick Uploader"
KEYRING_SERVICE = "github-quick-uploader"
KEYRING_USER = "github-token"

# Register an OAuth App at https://github.com/settings/developers, enable
# "Device Flow", and put its Client ID here (or set GITHUB_CLIENT_ID).
GITHUB_CLIENT_ID = os.environ.get("GITHUB_CLIENT_ID", "Ov23liAjBwU2pnYIGqQA")
GITHUB_OAUTH_SCOPES = "repo read:user"

GITHUB_API = "https://api.github.com"
GITHUB_DEVICE_CODE_URL = "https://github.com/login/device/code"
GITHUB_ACCESS_TOKEN_URL = "https://github.com/login/oauth/access_token"

NET_TIMEOUT = (15, 45)  # (connect, read) seconds
MAX_RETRIES = 4
WARN_FILE_BYTES = 50 * 1024 * 1024
MAX_FILE_BYTES = 100 * 1024 * 1024  # Contents API limit
TREE_CHUNK = 300  # tree entries per Git Data API request


def _config_dir() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "GitHubQuickUploader"
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "github_quick_uploader"


CONFIG_DIR = _config_dir()
SESSION_FILE = CONFIG_DIR / "session.json"
LEGACY_CONFIG_FILE = Path.home() / ".config" / "github-quick-uploader" / "config.json"

DEFAULT_IGNORES = [
    ".git/",
    "__pycache__/",
    "*.pyc",
    "node_modules/",
    ".venv/",
    "venv/",
    ".DS_Store",
    "*.keystore",
    ".idea/",
    ".vscode/",
    "Thumbs.db",
]


# ---------------------------------------------------------------------------
# Theme
# ---------------------------------------------------------------------------

class Theme:
    BG = "#0b0d12"
    SURFACE = "#12151c"
    CARD = "#171b24"
    CARD_HOVER = "#1d2230"
    BORDER = "#252b38"
    BORDER_STRONG = "#333a4b"
    TEXT = "#e6e9f0"
    TEXT_DIM = "#9aa3b5"
    TEXT_MUTED = "#6b7487"
    ACCENT = "#7c5cff"
    ACCENT_HOVER = "#8f74ff"
    ACCENT_PRESSED = "#6a4bef"
    SUCCESS = "#3ddc97"
    WARNING = "#ffb84d"
    DANGER = "#ff5c7a"
    INFO = "#4cc9f0"

    @classmethod
    def stylesheet(cls) -> str:
        return f"""
        * {{
            font-family: "Inter", "Segoe UI", "SF Pro Text", "Helvetica Neue", Arial;
            font-size: 13px;
            color: {cls.TEXT};
        }}
        QMainWindow, QWidget#root {{
            background: {cls.BG};
        }}
        QDialog {{
            background: {cls.CARD};
        }}
        QFrame#card {{
            background: {cls.CARD};
            border: 1px solid {cls.BORDER};
            border-radius: 14px;
        }}
        QFrame#header {{
            background: {cls.SURFACE};
            border-bottom: 1px solid {cls.BORDER};
        }}
        QLabel#title {{
            font-size: 22px;
            font-weight: 700;
            color: {cls.TEXT};
        }}
        QLabel#h2 {{
            font-size: 16px;
            font-weight: 600;
        }}
        QLabel#subtitle {{
            color: {cls.TEXT_DIM};
            font-size: 13px;
        }}
        QLabel#muted {{
            color: {cls.TEXT_MUTED};
            font-size: 12px;
        }}
        QLabel#sectionLabel {{
            color: {cls.TEXT_DIM};
            font-size: 11px;
            font-weight: 600;
            letter-spacing: 1px;
        }}
        QLabel#stepActive {{
            color: {cls.TEXT};
            font-weight: 600;
        }}
        QLabel#stepDone {{
            color: {cls.SUCCESS};
            font-weight: 600;
        }}
        QLabel#stepIdle {{
            color: {cls.TEXT_MUTED};
        }}
        QLineEdit, QPlainTextEdit, QTextEdit, QComboBox {{
            background: {cls.SURFACE};
            border: 1px solid {cls.BORDER};
            border-radius: 9px;
            padding: 8px 10px;
            selection-background-color: {cls.ACCENT};
        }}
        QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus {{
            border: 1px solid {cls.ACCENT};
        }}
        QComboBox::drop-down {{
            border: none;
            width: 24px;
        }}
        QComboBox QAbstractItemView {{
            background: {cls.CARD};
            border: 1px solid {cls.BORDER_STRONG};
            selection-background-color: {cls.ACCENT};
            outline: none;
            padding: 4px;
        }}
        QListWidget, QTreeWidget {{
            background: {cls.SURFACE};
            border: 1px solid {cls.BORDER};
            border-radius: 10px;
            padding: 4px;
            outline: none;
        }}
        QListWidget::item, QTreeWidget::item {{
            padding: 6px 8px;
            border-radius: 7px;
        }}
        QListWidget::item:hover, QTreeWidget::item:hover {{
            background: {cls.CARD_HOVER};
        }}
        QListWidget::item:selected, QTreeWidget::item:selected {{
            background: {cls.ACCENT};
            color: white;
        }}
        QPushButton {{
            background: {cls.CARD_HOVER};
            border: 1px solid {cls.BORDER_STRONG};
            border-radius: 9px;
            padding: 8px 16px;
            font-weight: 500;
        }}
        QPushButton:hover {{
            background: #252b3a;
            border-color: #434b60;
        }}
        QPushButton:pressed {{
            background: #1a1f2b;
        }}
        QPushButton:disabled {{
            color: {cls.TEXT_MUTED};
            background: {cls.SURFACE};
            border-color: {cls.BORDER};
        }}
        QPushButton#primary {{
            background: {cls.ACCENT};
            border: 1px solid {cls.ACCENT};
            color: white;
            font-weight: 600;
        }}
        QPushButton#primary:hover {{
            background: {cls.ACCENT_HOVER};
            border-color: {cls.ACCENT_HOVER};
        }}
        QPushButton#primary:pressed {{
            background: {cls.ACCENT_PRESSED};
        }}
        QPushButton#primary:disabled {{
            background: #2a2550;
            border-color: #2a2550;
            color: {cls.TEXT_MUTED};
        }}
        QPushButton#danger {{
            background: transparent;
            border: 1px solid #4a2630;
            color: {cls.DANGER};
        }}
        QPushButton#danger:hover {{
            background: #2a1620;
        }}
        QPushButton#ghost {{
            background: transparent;
            border: 1px solid transparent;
            color: {cls.TEXT_DIM};
            padding: 6px 10px;
        }}
        QPushButton#ghost:hover {{
            color: {cls.TEXT};
            background: {cls.CARD_HOVER};
        }}
        QPushButton#modeCard {{
            background: {cls.CARD};
            border: 1px solid {cls.BORDER};
            border-radius: 14px;
            padding: 22px;
            text-align: left;
        }}
        QPushButton#modeCard:hover {{
            background: {cls.CARD_HOVER};
            border-color: {cls.ACCENT};
        }}
        QRadioButton, QCheckBox {{
            spacing: 8px;
            color: {cls.TEXT_DIM};
        }}
        QRadioButton::indicator, QCheckBox::indicator {{
            width: 16px;
            height: 16px;
        }}
        QRadioButton::indicator {{
            width: 14px;
            height: 14px;
            border-radius: 8px;
            border: 1px solid {cls.BORDER_STRONG};
            background: {cls.SURFACE};
        }}
        QRadioButton::indicator:checked {{
            background: {cls.ACCENT};
            border: 4px solid {cls.SURFACE};
        }}
        QCheckBox::indicator {{
            width: 14px;
            height: 14px;
            border-radius: 4px;
            border: 1px solid {cls.BORDER_STRONG};
            background: {cls.SURFACE};
        }}
        QCheckBox::indicator:checked {{
            background: {cls.ACCENT};
            border: 1px solid {cls.ACCENT};
        }}
        QComboBox::down-arrow {{
            width: 0px;
            height: 0px;
            border-left: 5px solid transparent;
            border-right: 5px solid transparent;
            border-top: 6px solid {cls.TEXT_DIM};
            margin-right: 10px;
        }}
        QRadioButton:checked, QCheckBox:checked {{
            color: {cls.TEXT};
        }}
        QProgressBar {{
            background: {cls.SURFACE};
            border: 1px solid {cls.BORDER};
            border-radius: 7px;
            height: 10px;
            text-align: center;
            color: transparent;
        }}
        QProgressBar::chunk {{
            background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                stop:0 {cls.ACCENT}, stop:1 {cls.INFO});
            border-radius: 6px;
        }}
        QPlainTextEdit#console {{
            background: #080a0f;
            border: 1px solid {cls.BORDER};
            border-radius: 12px;
            font-family: "JetBrains Mono", "Cascadia Code", "Consolas", "Menlo", monospace;
            font-size: 12px;
            padding: 10px;
        }}
        QScrollArea {{
            background: transparent;
            border: none;
        }}
        QScrollArea > QWidget > QWidget {{
            background: transparent;
        }}
        QScrollBar:vertical {{
            background: transparent;
            width: 10px;
            margin: 2px;
        }}
        QScrollBar::handle:vertical {{
            background: {cls.BORDER_STRONG};
            border-radius: 4px;
            min-height: 30px;
        }}
        QScrollBar::handle:vertical:hover {{
            background: #4a5268;
        }}
        QScrollBar::add-line, QScrollBar::sub-line {{
            height: 0;
        }}
        QScrollBar::add-page, QScrollBar::sub-page {{
            background: none;
        }}
        QToolTip {{
            background: {cls.CARD};
            color: {cls.TEXT};
            border: 1px solid {cls.BORDER_STRONG};
            padding: 6px;
        }}
        """


def rgba(hex_color: str, alpha: float) -> str:
    """Qt stylesheets read #AARRGGBB, so translucent colors must use rgba()."""
    h = hex_color.lstrip("#")
    return f"rgba({int(h[0:2], 16)}, {int(h[2:4], 16)}, {int(h[4:6], 16)}, {alpha})"


def style_chip(label: QLabel, text: str, color: str) -> None:
    label.setText(text)
    label.setStyleSheet(
        f"background: {rgba(color, 0.14)}; color: {color}; border: 1px solid {rgba(color, 0.35)};"
        " border-radius: 10px; padding: 0px 10px; font-size: 11px; font-weight: 600;"
    )


def make_chip(text: str, color: str) -> QLabel:
    lbl = QLabel()
    lbl.setFixedHeight(24)
    lbl.setAlignment(Qt.AlignCenter)
    style_chip(lbl, text, color)
    return lbl


def add_shadow(widget: QWidget, blur: int = 28, alpha: int = 90) -> None:
    eff = QGraphicsDropShadowEffect(widget)
    eff.setBlurRadius(blur)
    eff.setOffset(0, 6)
    eff.setColor(QColor(0, 0, 0, alpha))
    widget.setGraphicsEffect(eff)


def card(margin: int = 20) -> QFrame:
    frame = QFrame()
    frame.setObjectName("card")
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(margin, margin, margin, margin)
    lay.setSpacing(12)
    return frame


def section_label(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("sectionLabel")
    return lbl


# ---------------------------------------------------------------------------
# Models and exceptions
# ---------------------------------------------------------------------------

class GitHubError(Exception):
    """A GitHub API problem with a user-friendly message."""


class GitHubAuthError(GitHubError):
    """Token missing, invalid, expired or revoked (HTTP 401)."""


class CancelledError(Exception):
    """Raised when the user cancels a long-running operation."""


class AuthError(Exception):
    """Login-flow problem with a user-friendly message."""


@dataclass
class Account:
    login: str
    name: str = ""
    avatar_url: str = ""


@dataclass
class RepoInfo:
    full_name: str
    owner: str
    name: str
    private: bool
    default_branch: str
    html_url: str
    description: str = ""
    updated_at: str = ""


@dataclass
class UploadItem:
    local_path: Path
    repo_path: str
    size: int


@dataclass
class TreeEntry:
    path: str
    mode: str
    type: str  # "blob" or "commit" (submodule)
    sha: str
    size: Optional[int] = None


@dataclass
class TreeSnapshot:
    full_name: str
    branch: str
    commit_sha: str
    tree_sha: str
    entries: List[TreeEntry]
    truncated: bool


@dataclass
class PlannedMove:
    old: str
    new: str
    entry: TreeEntry


@dataclass
class MovePlan:
    moves: List[PlannedMove] = field(default_factory=list)
    conflicts: List[str] = field(default_factory=list)
    overwrites: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Networking helpers
# ---------------------------------------------------------------------------

def _sleep_interruptible(seconds: float, cancel_check: Callable[[], bool]) -> None:
    end = time.time() + seconds
    while time.time() < end:
        if cancel_check():
            raise CancelledError()
        time.sleep(0.25)


def make_resilient_session() -> requests.Session:
    """Session that honours system proxy settings and retries transient errors.

    POST is not in allowed_methods for status-code retries, so object creation
    (blobs/trees/commits) is never duplicated; connection errors are still retried.
    """
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry

    session = requests.Session()
    session.trust_env = True
    retry = Retry(
        total=3,
        connect=3,
        read=2,
        backoff_factor=1.5,
        status_forcelist=(502, 503, 504),
        allowed_methods=frozenset(["GET", "PUT", "DELETE", "HEAD", "OPTIONS"]),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=4, pool_maxsize=8)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def network_error_message(exc: Optional[BaseException]) -> str:
    text = str(exc).lower() if exc else ""
    if "timed out" in text or "timeout" in text:
        return "اتصال به github.com زمان‌بر شد. اینترنت، VPN یا پروکسی را بررسی کنید و دوباره تلاش کنید."
    if "proxy" in text:
        return "خطای پروکسی. تنظیمات پروکسی یا VPN را بررسی کنید."
    return f"Network error talking to GitHub: {exc}"


# ---------------------------------------------------------------------------
# Session persistence
# ---------------------------------------------------------------------------

if sys.platform == "win32":
    class _DataBlob(ctypes.Structure):
        _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def _dpapi(data: bytes, protect: bool) -> bytes:
        """Encrypt/decrypt with Windows DPAPI (bound to the current Windows user)."""
        buf = ctypes.create_string_buffer(data, len(data))
        blob_in = _DataBlob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        blob_out = _DataBlob()
        crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
        fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
        if not fn(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)):
            raise OSError("Windows DPAPI call failed")
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(blob_out.pbData)  # type: ignore[attr-defined]
else:
    def _dpapi(data: bytes, protect: bool) -> bytes:  # pragma: no cover
        raise OSError("DPAPI is only available on Windows")


class TokenStore:
    """Persists the token (keyring first) and account metadata between launches.

    Backends recorded in session.json as token_backend:
      keyring -> token lives in the OS keyring
      dpapi   -> token encrypted with Windows DPAPI (Windows fallback)
      file    -> token in a 0600 file (POSIX fallback)
    """

    @staticmethod
    def _read_meta() -> dict:
        for path in (SESSION_FILE, LEGACY_CONFIG_FILE):
            if path.exists():
                try:
                    return json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    return {}
        return {}

    @staticmethod
    def _write_meta(meta: dict) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        tmp = SESSION_FILE.with_suffix(".tmp")
        if tmp.exists():
            tmp.unlink()
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(meta, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, SESSION_FILE)
        if os.name == "posix":
            os.chmod(SESSION_FILE, 0o600)

    @classmethod
    def save(cls, token: str, account: Account) -> str:
        meta = {
            "version": 2,
            "login": account.login,
            "name": account.name,
            "avatar_url": account.avatar_url,
        }
        backend: Optional[str] = None
        if keyring is not None:
            try:
                keyring.set_password(KEYRING_SERVICE, KEYRING_USER, token)
                backend = "keyring"
            except Exception:
                backend = None
        if backend is None and sys.platform == "win32":
            try:
                meta["token_dpapi"] = base64.b64encode(_dpapi(token.encode("utf-8"), True)).decode("ascii")
                backend = "dpapi"
            except OSError:
                backend = None
        if backend is None:
            meta["token"] = token
            backend = "file"
        meta["token_backend"] = backend
        cls._write_meta(meta)
        return backend

    @classmethod
    def load(cls) -> Optional[Tuple[str, dict]]:
        meta = cls._read_meta()
        backend = meta.get("token_backend") or ("file" if meta.get("token") else None)
        token: Optional[str] = None
        try:
            if backend == "keyring" and keyring is not None:
                token = keyring.get_password(KEYRING_SERVICE, KEYRING_USER)
            elif backend == "dpapi" and meta.get("token_dpapi"):
                token = _dpapi(base64.b64decode(meta["token_dpapi"]), False).decode("utf-8")
            elif backend == "file":
                token = meta.get("token")
        except Exception:
            token = None
        if not token and keyring is not None:
            try:
                token = keyring.get_password(KEYRING_SERVICE, KEYRING_USER)
            except Exception:
                token = None
        if not token:
            return None
        return token.strip(), meta

    @staticmethod
    def clear() -> None:
        if keyring is not None:
            try:
                keyring.delete_password(KEYRING_SERVICE, KEYRING_USER)
            except Exception:
                pass
        for path in (SESSION_FILE, LEGACY_CONFIG_FILE):
            try:
                if path.exists():
                    path.unlink()
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Login helpers (gh CLI and OAuth Device Flow)
# ---------------------------------------------------------------------------

def gh_cli_token() -> Optional[str]:
    if shutil.which("gh") is None:
        return None
    try:
        out = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=10)
        token = out.stdout.strip()
        return token if out.returncode == 0 and token else None
    except (subprocess.SubprocessError, OSError):
        return None


class DeviceFlow:
    """GitHub OAuth Device Flow (no backend server required)."""

    def __init__(self, client_id: str):
        self.client_id = client_id
        self.session = make_resilient_session()

    def start(self) -> dict:
        try:
            resp = self.session.post(
                GITHUB_DEVICE_CODE_URL,
                headers={"Accept": "application/json"},
                data={"client_id": self.client_id, "scope": GITHUB_OAUTH_SCOPES},
                timeout=NET_TIMEOUT,
            )
        except requests.RequestException as exc:
            raise AuthError(network_error_message(exc)) from exc
        if not resp.ok:
            raise AuthError(f"Could not start device login (HTTP {resp.status_code}).")
        data = resp.json()
        if "error" in data:
            raise AuthError(data.get("error_description", data["error"]))
        return data

    def poll(self, device_code: str, interval: int, expires_in: int,
             cancel_check: Callable[[], bool]) -> str:
        deadline = time.time() + expires_in
        wait = max(interval, 5)
        network_failures = 0
        while time.time() < deadline:
            _sleep_interruptible(wait, cancel_check)
            try:
                resp = self.session.post(
                    GITHUB_ACCESS_TOKEN_URL,
                    headers={"Accept": "application/json"},
                    data={
                        "client_id": self.client_id,
                        "device_code": device_code,
                        "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                    },
                    timeout=NET_TIMEOUT,
                )
                data = resp.json()
                network_failures = 0
            except requests.RequestException as exc:
                network_failures += 1
                if network_failures >= 6:
                    raise AuthError(network_error_message(exc)) from exc
                wait = min(wait + 5, 30)
                continue
            except ValueError:
                network_failures += 1
                if network_failures >= 6:
                    raise AuthError("پاسخ نامعتبر از github.com دریافت شد. پروکسی یا VPN را بررسی کنید.")
                continue

            if "access_token" in data:
                return data["access_token"]
            err = data.get("error")
            if err == "authorization_pending":
                continue
            if err == "slow_down":
                wait = int(data.get("interval", wait + 5))
                continue
            if err == "expired_token":
                raise AuthError("The login code expired. Please try again.")
            if err == "access_denied":
                raise AuthError("Authorization was denied in the browser.")
            raise AuthError(data.get("error_description", "Unknown device-flow error."))
        raise AuthError("The login code expired. Please try again.")


# ---------------------------------------------------------------------------
# Path utilities
# ---------------------------------------------------------------------------

def normalize_repo_dir(text: str) -> str:
    """Normalize a user-entered repository path: forward slashes, no edge slashes.

    Returns "" for the repository root. Rejects '.' and '..' segments.
    """
    text = (text or "").strip().replace("\\", "/")
    segments = [s.strip() for s in text.split("/") if s.strip()]
    if any(s in (".", "..") for s in segments):
        raise ValueError("Paths may not contain '.' or '..' segments.")
    return "/".join(segments)


def join_repo_path(*parts: str) -> str:
    cleaned = []
    for p in parts:
        p = (p or "").replace("\\", "/").strip("/")
        if p:
            cleaned.append(p)
    return "/".join(cleaned)


def relative_repo_path(file_path: Path, root: Path) -> str:
    """Exact relative path under root, always with forward slashes."""
    return file_path.relative_to(root).as_posix().strip("/")


def is_path_ignored(rel: str, patterns: Iterable[str], is_dir: bool) -> bool:
    """gitignore-like matching. 'name/' matches a directory name anywhere;
    'a/b' matches a relative path; '*.ext' matches a name anywhere."""
    rel = rel.strip("/")
    segments = rel.split("/")
    name = segments[-1]
    dir_segments = segments if is_dir else segments[:-1]
    for raw in patterns:
        pat = raw.strip()
        if not pat or pat.startswith("#"):
            continue
        if pat.endswith("/"):
            if any(fnmatch.fnmatch(s, pat.rstrip("/")) for s in dir_segments):
                return True
        elif "/" in pat:
            if fnmatch.fnmatch(rel, pat.lstrip("/")):
                return True
        elif fnmatch.fnmatch(name, pat):
            return True
    return False


def build_upload_plan(root: Path, ignores: List[str], subfolder: str,
                      cancel_check: Callable[[], bool]) -> List[UploadItem]:
    """Map every non-ignored file under root to its exact repository path.

    repo_path = <subfolder> / <path relative to root>
    e.g. root/patches/base.py with subfolder 'apk_patcher' -> 'apk_patcher/patches/base.py'
    """
    prefix = normalize_repo_dir(subfolder)
    items: List[UploadItem] = []
    for dirpath, dirnames, filenames in os.walk(root):
        if cancel_check():
            raise CancelledError()
        dir_rel = Path(dirpath).relative_to(root).as_posix()
        dir_rel = "" if dir_rel == "." else dir_rel
        dirnames[:] = [
            d for d in dirnames
            if not is_path_ignored(join_repo_path(dir_rel, d), ignores, is_dir=True)
        ]
        for fname in filenames:
            file_path = Path(dirpath) / fname
            rel = relative_repo_path(file_path, root)
            if is_path_ignored(rel, ignores, is_dir=False):
                continue
            try:
                size = file_path.stat().st_size
            except OSError:
                continue
            items.append(UploadItem(file_path, join_repo_path(prefix, rel), size))
    items.sort(key=lambda i: i.repo_path.lower())
    return items


def resolve_single_file_path(filename: str, target: str) -> str:
    """Single-file target rules:
    - empty target           -> <filename> at repository root
    - target ends in filename -> target is the full file path (respected as-is)
    - otherwise              -> <target>/<filename>
    """
    target = normalize_repo_dir(target)
    if not target:
        return filename
    if target.split("/")[-1] == filename:
        return target
    return f"{target}/{filename}"


def validate_repo_name(name: str) -> Optional[str]:
    if not name:
        return "Repository name is required."
    if len(name) > 100:
        return "Repository name must be 100 characters or fewer."
    if not re.fullmatch(r"[A-Za-z0-9._-]+", name):
        return "Use only letters, numbers, dots, hyphens and underscores."
    if name in (".", ".."):
        return "Repository name cannot be '.' or '..'."
    return None


def human_size(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def compute_move_plan(entries: List[TreeEntry], selected: List[str],
                      dest_folder: str, overwrite: bool) -> MovePlan:
    """Plan moving selected files/folders into dest_folder (pure function).

    A selected folder keeps its name: moving 'old_dir' to 'new_parent' yields
    'new_parent/old_dir/...'. Nested selections are merged into their parent.
    Existing blob SHAs are reused, so no content is re-uploaded.
    """
    plan = MovePlan()
    try:
        dest = normalize_repo_dir(dest_folder)
    except ValueError as exc:
        plan.errors.append(str(exc))
        return plan

    files: Dict[str, TreeEntry] = {e.path: e for e in entries}
    dirs = set()
    for p in files:
        parts = p.split("/")
        for i in range(1, len(parts)):
            dirs.add("/".join(parts[:i]))

    cleaned = sorted({s.strip("/") for s in selected if s.strip("/")}, key=len)
    tops: List[str] = []
    for s in cleaned:
        if any(s == t or s.startswith(t + "/") for t in tops):
            continue
        tops.append(s)

    for src in tops:
        name = src.split("/")[-1]
        if dest == src or dest.startswith(src + "/"):
            plan.errors.append(f"Cannot move '{src}' into itself or into its own subfolder.")
            continue
        if src in files:
            members = [src]
        elif src in dirs:
            members = [p for p in files if p.startswith(src + "/")]
        else:
            plan.errors.append(f"'{src}' does not exist in the repository.")
            continue
        for old in sorted(members):
            if src in files:
                new = join_repo_path(dest, name)
            else:
                new = join_repo_path(dest, name, old[len(src) + 1:])
            if new == old:
                continue
            plan.moves.append(PlannedMove(old=old, new=new, entry=files[old]))

    if not plan.moves and not plan.errors:
        plan.errors.append("Nothing to move: the files are already in the destination.")

    moved_old = {m.old for m in plan.moves}
    seen: Dict[str, str] = {}
    for m in plan.moves:
        if m.new in seen:
            plan.errors.append(f"Two files would end up at '{m.new}'.")
        seen[m.new] = m.old
        parts = m.new.split("/")
        for i in range(1, len(parts)):
            anc = "/".join(parts[:i])
            if anc in files and anc not in moved_old:
                plan.errors.append(f"Cannot create folder '{anc}/': a file with that name exists.")
        if m.new in dirs:
            plan.errors.append(f"Cannot write '{m.new}': a folder with that name exists.")
        elif m.new in files and m.new not in moved_old:
            (plan.overwrites if overwrite else plan.conflicts).append(m.new)
    return plan


# ---------------------------------------------------------------------------
# GitHub API client
# ---------------------------------------------------------------------------

def _repo_from_json(r: dict) -> RepoInfo:
    return RepoInfo(
        full_name=r["full_name"],
        owner=r["owner"]["login"],
        name=r["name"],
        private=bool(r.get("private")),
        default_branch=r.get("default_branch") or "main",
        html_url=r.get("html_url", ""),
        description=r.get("description") or "",
        updated_at=r.get("updated_at") or "",
    )


def _quote_path(path: str) -> str:
    return "/".join(quote(seg) for seg in path.split("/") if seg)


class GitHubClient:
    def __init__(self, token: str, cancel_check: Optional[Callable[[], bool]] = None):
        self.token = token
        self.cancel_check = cancel_check or (lambda: False)
        self.session = make_resilient_session()
        self.session.headers.update({
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "GitHub-Quick-Uploader",
        })

    # -- low level -----------------------------------------------------------

    @staticmethod
    def _is_rate_limited(resp: requests.Response) -> bool:
        if resp.headers.get("X-RateLimit-Remaining") == "0":
            return True
        if resp.headers.get("Retry-After"):
            return True
        return "rate limit" in resp.text.lower()

    @staticmethod
    def _rate_wait(resp: requests.Response, attempt: int) -> int:
        retry_after = resp.headers.get("Retry-After")
        if retry_after:
            return max(1, int(float(retry_after)))
        reset = resp.headers.get("X-RateLimit-Reset")
        if reset:
            return max(1, int(reset) - int(time.time()))
        return min(2 ** attempt * 5, 60)

    def _request(self, method: str, url: str, **kwargs) -> requests.Response:
        kwargs.setdefault("timeout", NET_TIMEOUT)
        last_exc: Optional[Exception] = None
        for attempt in range(MAX_RETRIES):
            if self.cancel_check():
                raise CancelledError()
            try:
                resp = self.session.request(method, url, **kwargs)
            except requests.RequestException as exc:
                last_exc = exc
                _sleep_interruptible(min(2 ** attempt, 15), self.cancel_check)
                continue

            if resp.status_code in (403, 429) and self._is_rate_limited(resp):
                wait = self._rate_wait(resp, attempt)
                if attempt == MAX_RETRIES - 1 or wait > 900:
                    raise GitHubError(
                        f"GitHub rate limit reached. Try again in about {max(1, wait // 60)} min."
                    )
                _sleep_interruptible(wait, self.cancel_check)
                continue

            if resp.status_code >= 500 and attempt < MAX_RETRIES - 1:
                _sleep_interruptible(min(2 ** attempt, 15), self.cancel_check)
                continue
            return resp
        raise GitHubError(network_error_message(last_exc))

    @staticmethod
    def _raise_for(resp: requests.Response, context: str) -> None:
        if resp.ok:
            return
        try:
            msg = resp.json().get("message", resp.text)
        except ValueError:
            msg = resp.text
        if resp.status_code == 401:
            raise GitHubAuthError("Your GitHub session is invalid or was revoked. Please sign in again.")
        if resp.status_code == 403:
            raise GitHubError(f"{context}: access denied; the token may lack permission ({msg}).")
        if resp.status_code == 404:
            raise GitHubError(f"{context}: not found (check the name and that the token can access it).")
        if resp.status_code == 409:
            raise GitHubError(f"{context}: conflict ({msg}).")
        if resp.status_code == 422:
            raise GitHubError(f"{context}: rejected by GitHub ({msg}).")
        raise GitHubError(f"{context}: HTTP {resp.status_code} ({msg}).")

    # -- account and repositories -------------------------------------------

    def get_account(self) -> Account:
        resp = self._request("GET", f"{GITHUB_API}/user")
        self._raise_for(resp, "Could not load account")
        data = resp.json()
        return Account(
            login=data.get("login", ""),
            name=data.get("name") or "",
            avatar_url=data.get("avatar_url") or "",
        )

    def list_repos(self, progress: Optional[Callable[[int], None]] = None) -> List[RepoInfo]:
        repos: List[RepoInfo] = []
        url = f"{GITHUB_API}/user/repos"
        params = {"per_page": 100, "sort": "updated",
                  "affiliation": "owner,collaborator,organization_member"}
        page = 1
        while True:
            params["page"] = page
            resp = self._request("GET", url, params=params)
            self._raise_for(resp, "Could not load repositories")
            batch = resp.json()
            if not batch:
                break
            repos.extend(_repo_from_json(r) for r in batch)
            if progress:
                progress(len(repos))
            if len(batch) < 100:
                break
            page += 1
        return repos

    def create_repo(self, name: str, description: str, private: bool, auto_init: bool) -> RepoInfo:
        payload = {"name": name, "description": description, "private": private, "auto_init": auto_init}
        resp = self._request("POST", f"{GITHUB_API}/user/repos", json=payload)
        if resp.status_code == 422:
            try:
                errors = resp.json().get("errors", [])
                if any(e.get("message") == "name already exists on this account" for e in errors):
                    raise GitHubError(f"A repository named '{name}' already exists on your account.")
            except ValueError:
                pass
        self._raise_for(resp, "Could not create repository")
        return _repo_from_json(resp.json())

    def get_repo(self, full_name: str) -> RepoInfo:
        resp = self._request("GET", f"{GITHUB_API}/repos/{full_name}")
        self._raise_for(resp, f"Repository {full_name}")
        return _repo_from_json(resp.json())

    def branch_exists(self, full_name: str, branch: str) -> bool:
        resp = self._request("GET", f"{GITHUB_API}/repos/{full_name}/branches/{quote(branch, safe='/')}")
        return resp.status_code == 200

    # -- Contents API (single-file uploads) ----------------------------------

    def get_file_sha(self, full_name: str, path: str, branch: str) -> Optional[str]:
        resp = self._request(
            "GET",
            f"{GITHUB_API}/repos/{full_name}/contents/{_quote_path(path)}",
            params={"ref": branch},
        )
        if resp.status_code == 404:
            return None
        self._raise_for(resp, f"Checking {path}")
        data = resp.json()
        return data.get("sha") if isinstance(data, dict) else None

    def put_file(self, full_name: str, repo_path: str, content: bytes,
                 message: str, branch: str, sha: Optional[str]) -> None:
        payload = {
            "message": message,
            "content": base64.b64encode(content).decode("ascii"),
            "branch": branch,
        }
        if sha:
            payload["sha"] = sha
        resp = self._request(
            "PUT",
            f"{GITHUB_API}/repos/{full_name}/contents/{_quote_path(repo_path)}",
            json=payload,
        )
        self._raise_for(resp, f"Uploading {repo_path}")

    def initialize_empty_repo(self, full_name: str, branch: str) -> None:
        """Empty repositories need a first commit before branch-based writes work reliably."""
        self.put_file(full_name, "README.md",
                      f"# {full_name.split('/')[-1]}\n".encode("utf-8"),
                      "Initial commit", branch, None)

    # -- Git Data API (tree reads and atomic commits) -----------------------

    def get_head(self, full_name: str, branch: str) -> Tuple[str, str]:
        """Return (commit_sha, tree_sha) of the branch head."""
        ref = quote(branch, safe="/")
        resp = self._request("GET", f"{GITHUB_API}/repos/{full_name}/git/ref/heads/{ref}")
        if resp.status_code == 404:
            raise GitHubError(
                f"Branch '{branch}' not found in {full_name}. If the repository is empty, upload a file first."
            )
        self._raise_for(resp, f"Reading branch {branch}")
        commit_sha = resp.json()["object"]["sha"]
        resp = self._request("GET", f"{GITHUB_API}/repos/{full_name}/git/commits/{commit_sha}")
        self._raise_for(resp, "Reading commit")
        return commit_sha, resp.json()["tree"]["sha"]

    def load_tree(self, full_name: str, branch: str) -> TreeSnapshot:
        commit_sha, tree_sha = self.get_head(full_name, branch)
        resp = self._request(
            "GET",
            f"{GITHUB_API}/repos/{full_name}/git/trees/{tree_sha}",
            params={"recursive": "1"},
        )
        self._raise_for(resp, "Loading file tree")
        data = resp.json()
        entries = [
            TreeEntry(path=e["path"], mode=e["mode"], type=e["type"], sha=e["sha"], size=e.get("size"))
            for e in data.get("tree", [])
            if e.get("type") in ("blob", "commit")
        ]
        return TreeSnapshot(full_name, branch, commit_sha, tree_sha, entries, bool(data.get("truncated")))

    def create_tree(self, full_name: str, base_tree: str, entries: List[dict]) -> str:
        payload = {"tree": entries, "base_tree": base_tree}
        resp = self._request("POST", f"{GITHUB_API}/repos/{full_name}/git/trees", json=payload)
        self._raise_for(resp, "Creating tree")
        return resp.json()["sha"]

    def create_commit(self, full_name: str, message: str, tree_sha: str, parent_sha: str) -> str:
        payload = {"message": message, "tree": tree_sha, "parents": [parent_sha]}
        resp = self._request("POST", f"{GITHUB_API}/repos/{full_name}/git/commits", json=payload)
        self._raise_for(resp, "Creating commit")
        return resp.json()["sha"]

    def update_ref(self, full_name: str, branch: str, commit_sha: str) -> None:
        ref = quote(branch, safe="/")
        resp = self._request(
            "PATCH",
            f"{GITHUB_API}/repos/{full_name}/git/refs/heads/{ref}",
            json={"sha": commit_sha, "force": False},
        )
        if resp.status_code in (409, 422):
            raise GitHubError(
                "The branch changed while the move was running (not a fast-forward). "
                "Nothing was changed. Reload the file tree and try again."
            )
        self._raise_for(resp, "Updating branch")


# ---------------------------------------------------------------------------
# Worker threads
# ---------------------------------------------------------------------------

_LIVE_WORKERS: set = set()  # strong references until each thread has finished


class BaseWorker(QThread):
    log = Signal(str, str)            # message, level: info|ok|skip|warn|fail
    progress = Signal(int, int, str)  # done, total, current item
    finished_ok = Signal(object)
    failed = Signal(str)
    auth_lost = Signal()

    def __init__(self):
        super().__init__()
        self._cancel = False
        _LIVE_WORKERS.add(self)
        self.finished.connect(lambda w=self: _LIVE_WORKERS.discard(w))

    def cancel(self) -> None:
        self._cancel = True

    def is_cancelled(self) -> bool:
        return self._cancel

    def fail(self, exc: BaseException) -> None:
        if isinstance(exc, GitHubAuthError):
            self.auth_lost.emit()
            self.failed.emit(str(exc))
        elif isinstance(exc, CancelledError):
            self.failed.emit("Operation cancelled.")
        elif isinstance(exc, (GitHubError, AuthError, ValueError)):
            self.failed.emit(str(exc))
        else:
            self.failed.emit(f"Unexpected error: {exc}")


class AuthWorker(BaseWorker):
    device_code_ready = Signal(str, str)  # user_code, verification_uri
    account_ready = Signal(str, object)   # token, Account

    def __init__(self, mode: str, token: Optional[str] = None):
        super().__init__()
        self.mode = mode
        self.token = token

    def run(self) -> None:
        try:
            if self.mode == "device":
                if not GITHUB_CLIENT_ID or GITHUB_CLIENT_ID.endswith("REPLACE_ME"):
                    raise AuthError(
                        "No GitHub OAuth Client ID is configured. Set GITHUB_CLIENT_ID "
                        "or use the gh CLI / token option."
                    )
                flow = DeviceFlow(GITHUB_CLIENT_ID)
                data = flow.start()
                self.device_code_ready.emit(data["user_code"], data["verification_uri"])
                token = flow.poll(
                    data["device_code"],
                    int(data.get("interval", 5)),
                    int(data.get("expires_in", 900)),
                    self.is_cancelled,
                )
            elif self.mode == "gh":
                token = gh_cli_token()
                if not token:
                    raise AuthError("No GitHub CLI session found. Run 'gh auth login' first.")
            elif self.mode == "pat":
                token = (self.token or "").strip()
                if not token:
                    raise AuthError("Please paste a Personal Access Token.")
            else:
                raise AuthError("Unknown login mode.")

            account = GitHubClient(token, self.is_cancelled).get_account()
            self.account_ready.emit(token, account)
        except Exception as exc:  # noqa: BLE001
            self.fail(exc)


class SessionVerifyWorker(BaseWorker):
    verified = Signal(object)  # Account
    revoked = Signal(str)
    offline = Signal(str)

    def __init__(self, token: str):
        super().__init__()
        self.token = token

    def run(self) -> None:
        try:
            account = GitHubClient(self.token, self.is_cancelled).get_account()
            self.verified.emit(account)
        except GitHubAuthError as exc:
            self.revoked.emit(str(exc))
        except CancelledError:
            pass
        except Exception as exc:  # noqa: BLE001
            self.offline.emit(str(exc))


class RepoLoadWorker(BaseWorker):
    def __init__(self, token: str):
        super().__init__()
        self.token = token

    def run(self) -> None:
        try:
            self.log.emit("Loading repositories…", "info")
            repos = GitHubClient(self.token, self.is_cancelled).list_repos(
                progress=lambda n: self.log.emit(f"  …{n} repositories loaded", "info")
            )
            self.finished_ok.emit(repos)
        except Exception as exc:  # noqa: BLE001
            self.fail(exc)


class ScanWorker(BaseWorker):
    scanned = Signal(object)

    def __init__(self, root: Path, ignores: List[str], subfolder: str):
        super().__init__()
        self.root = root
        self.ignores = ignores
        self.subfolder = subfolder

    def run(self) -> None:
        try:
            items = build_upload_plan(self.root, self.ignores, self.subfolder, self.is_cancelled)
            self.scanned.emit(items)
        except CancelledError:
            return  # superseded by a newer scan; stay silent
        except Exception as exc:  # noqa: BLE001
            self.fail(exc)


class UploadWorker(BaseWorker):
    repo_created = Signal(object)

    def __init__(self, token: str, mode: str, repo_full_name: str,
                 new_repo_opts: Optional[dict], source: Path, is_folder: bool,
                 ignores: List[str], subfolder: str, commit_message: str, branch: str):
        super().__init__()
        self.token = token
        self.mode = mode  # "existing" | "new"
        self.repo_full_name = repo_full_name
        self.new_repo_opts = new_repo_opts or {}
        self.source = source
        self.is_folder = is_folder
        self.ignores = ignores
        self.subfolder = subfolder
        self.commit_message = commit_message
        self.branch = branch

    def run(self) -> None:
        client = GitHubClient(self.token, self.is_cancelled)
        try:
            if self.mode == "new":
                opts = self.new_repo_opts
                self.log.emit(f"Creating repository {opts['name']}…", "info")
                repo = client.create_repo(
                    opts["name"], opts.get("description", ""),
                    opts.get("private", True), opts.get("auto_init", False),
                )
                self.repo_created.emit(repo)
                self.log.emit(f"[OK] Repository created: {repo.html_url}", "ok")
                if not opts.get("auto_init", False):
                    self.log.emit("Creating initial commit (empty repositories need one first)…", "info")
                    client.initialize_empty_repo(repo.full_name, repo.default_branch)
                full_name = repo.full_name
                branch = self.branch or repo.default_branch
            else:
                repo = client.get_repo(self.repo_full_name)
                full_name = repo.full_name
                branch = self.branch or repo.default_branch
                if not client.branch_exists(full_name, branch):
                    raise GitHubError(f"Branch '{branch}' does not exist in {full_name}.")

            if self.is_folder:
                self.log.emit(f"Scanning {self.source}…", "info")
                items = build_upload_plan(self.source, self.ignores, self.subfolder, self.is_cancelled)
            else:
                repo_path = resolve_single_file_path(self.source.name, self.subfolder)
                items = [UploadItem(self.source, repo_path, self.source.stat().st_size)]

            if not items:
                raise GitHubError("No files to upload (everything was ignored or the folder is empty).")

            total = len(items)
            self.log.emit(f"{total} file(s) → {full_name} @ {branch}", "info")
            for item in items:
                self.log.emit(f"[PLAN] {item.local_path}  →  {item.repo_path}", "info")

            ok = skipped = failed = 0
            for idx, item in enumerate(items, start=1):
                if self.is_cancelled():
                    self.log.emit(f"[WARN] Cancelled. {ok} uploaded, {total - idx + 1} not uploaded.", "warn")
                    raise CancelledError()
                self.progress.emit(idx - 1, total, item.repo_path)

                if item.size > MAX_FILE_BYTES:
                    self.log.emit(f"[SKIP] {item.repo_path}: larger than GitHub's 100 MB limit.", "skip")
                    skipped += 1
                    continue
                if item.size > WARN_FILE_BYTES:
                    self.log.emit(f"[WARN] {item.repo_path} is {human_size(item.size)}.", "warn")

                try:
                    content = item.local_path.read_bytes()
                except OSError as exc:
                    self.log.emit(f"[FAIL] {item.repo_path}: cannot read file ({exc}).", "fail")
                    failed += 1
                    continue

                try:
                    sha = client.get_file_sha(full_name, item.repo_path, branch)
                    client.put_file(
                        full_name, item.repo_path, content,
                        self.commit_message or f"Upload {item.repo_path}",
                        branch, sha,
                    )
                    self.log.emit(f"[OK] {'Updated' if sha else 'Added'}: {item.repo_path}", "ok")
                    ok += 1
                except GitHubAuthError:
                    raise
                except GitHubError as exc:
                    self.log.emit(f"[FAIL] {item.repo_path}: {exc}", "fail")
                    failed += 1
                self.progress.emit(idx, total, item.repo_path)

            self.finished_ok.emit({
                "repo": full_name, "branch": branch, "ok": ok,
                "skipped": skipped, "failed": failed,
                "url": f"https://github.com/{full_name}",
            })
        except Exception as exc:  # noqa: BLE001
            self.fail(exc)


class TreeWorker(BaseWorker):
    """Loads a repository's file tree. Emits finished_ok(TreeSnapshot)."""

    def __init__(self, token: str, full_name: str, branch: str):
        super().__init__()
        self.token = token
        self.full_name = full_name
        self.branch = branch

    def run(self) -> None:
        try:
            self.log.emit(f"Loading file tree for {self.full_name} @ {self.branch}…", "info")
            snap = GitHubClient(self.token, self.is_cancelled).load_tree(self.full_name, self.branch)
            self.finished_ok.emit(snap)
        except Exception as exc:  # noqa: BLE001
            self.fail(exc)


class RestructureWorker(BaseWorker):
    """Moves files atomically via Git Data API: tree -> commit -> ref update."""

    def __init__(self, token: str, full_name: str, branch: str, selected: List[str],
                 dest_folder: str, overwrite: bool, commit_message: str):
        super().__init__()
        self.token = token
        self.full_name = full_name
        self.branch = branch
        self.selected = selected
        self.dest_folder = dest_folder
        self.overwrite = overwrite
        self.commit_message = commit_message

    def run(self) -> None:
        client = GitHubClient(self.token, self.is_cancelled)
        try:
            snap = client.load_tree(self.full_name, self.branch)
            if snap.truncated:
                raise GitHubError(
                    "The repository tree is too large for an atomic move through the API "
                    "(listing truncated). Move smaller folders instead."
                )
            plan = compute_move_plan(snap.entries, self.selected, self.dest_folder, self.overwrite)
            if plan.errors:
                raise GitHubError("; ".join(plan.errors))
            if plan.conflicts:
                shown = ", ".join(plan.conflicts[:10]) + (" …" if len(plan.conflicts) > 10 else "")
                raise GitHubError(
                    f"Destination already has files: {shown}. Enable overwrite or choose another folder."
                )

            self.log.emit(
                f"Plan: {len(plan.moves)} file(s) to move, {len(plan.overwrites)} to overwrite.", "info"
            )
            for m in plan.moves:
                self.log.emit(f"[PLAN] {m.old}  →  {m.new}", "info")
            for p in plan.overwrites:
                self.log.emit(f"[WARN] Overwriting {p}", "warn")

            if self.is_cancelled():
                raise CancelledError()

            tree_entries: List[dict] = []
            for m in plan.moves:  # create at new paths, reusing existing blob SHAs
                tree_entries.append({"path": m.new, "mode": m.entry.mode,
                                     "type": m.entry.type, "sha": m.entry.sha})
            for m in plan.moves:  # remove old paths (sha null deletes)
                tree_entries.append({"path": m.old, "mode": m.entry.mode,
                                     "type": m.entry.type, "sha": None})

            tree_sha = snap.tree_sha
            for i in range(0, len(tree_entries), TREE_CHUNK):
                if self.is_cancelled():
                    raise CancelledError()
                chunk = tree_entries[i:i + TREE_CHUNK]
                tree_sha = client.create_tree(self.full_name, tree_sha, chunk)
                self.progress.emit(min(i + TREE_CHUNK, len(tree_entries)), len(tree_entries), "building tree")

            if self.is_cancelled():
                raise CancelledError()
            commit_sha = client.create_commit(self.full_name, self.commit_message, tree_sha, snap.commit_sha)

            # Point of no return: nothing above changed the branch.
            client.update_ref(self.full_name, self.branch, commit_sha)

            for m in plan.moves:
                self.log.emit(f"[OK] Moved {m.old}  →  {m.new}", "ok")
            self.finished_ok.emit({
                "moved": len(plan.moves),
                "commit": commit_sha,
                "url": f"https://github.com/{self.full_name}/commit/{commit_sha}",
            })
        except CancelledError:
            self.log.emit("[WARN] Cancelled. The branch was not changed.", "warn")
            self.failed.emit("Cancelled.")
        except Exception as exc:  # noqa: BLE001
            self.fail(exc)


# ---------------------------------------------------------------------------
# Reusable widgets
# ---------------------------------------------------------------------------

class StepIndicator(QWidget):
    def __init__(self, steps: List[str]):
        super().__init__()
        self._labels: List[Tuple[QLabel, QLabel]] = []
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        for i, text in enumerate(steps):
            dot = QLabel(str(i + 1))
            dot.setFixedSize(22, 22)
            dot.setAlignment(Qt.AlignCenter)
            lbl = QLabel(text)
            lbl.setObjectName("stepIdle")
            lay.addWidget(dot)
            lay.addWidget(lbl)
            self._labels.append((dot, lbl))
            if i < len(steps) - 1:
                line = QFrame()
                line.setFixedSize(28, 1)
                line.setStyleSheet(f"background:{Theme.BORDER};")
                lay.addWidget(line)
        lay.addStretch(1)
        self.set_state(0)

    def set_state(self, index: int) -> None:
        for i, (dot, lbl) in enumerate(self._labels):
            if i < index:
                dot.setStyleSheet(f"background:{Theme.SUCCESS}; color:#06140d; border-radius:11px;"
                                  " font-size:11px; font-weight:700;")
                dot.setText("✓")
                lbl.setObjectName("stepDone")
            elif i == index:
                dot.setStyleSheet(f"background:{Theme.ACCENT}; color:white; border-radius:11px;"
                                  " font-size:11px; font-weight:700;")
                dot.setText(str(i + 1))
                lbl.setObjectName("stepActive")
            else:
                dot.setStyleSheet(f"background:{Theme.CARD_HOVER}; color:{Theme.TEXT_MUTED};"
                                  " border-radius:11px; font-size:11px; font-weight:600;")
                dot.setText(str(i + 1))
                lbl.setObjectName("stepIdle")
            lbl.style().unpolish(lbl)
            lbl.style().polish(lbl)


class LogConsole(QPlainTextEdit):
    COLORS = {
        "info": Theme.TEXT_DIM,
        "ok": Theme.SUCCESS,
        "skip": Theme.WARNING,
        "warn": Theme.WARNING,
        "fail": Theme.DANGER,
    }

    def __init__(self):
        super().__init__()
        self.setObjectName("console")
        self.setReadOnly(True)
        self.setMaximumBlockCount(5000)
        self.setLineWrapMode(QPlainTextEdit.NoWrap)

    def append_line(self, text: str, level: str = "info") -> None:
        ts = time.strftime("%H:%M:%S")
        color = self.COLORS.get(level, Theme.TEXT_DIM)
        safe = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        self.appendHtml(
            f'<span style="color:{Theme.TEXT_MUTED}">{ts}</span> '
            f'<span style="color:{color}">{safe}</span>'
        )
        bar = self.verticalScrollBar()
        bar.setValue(bar.maximum())


class DropZone(QFrame):
    clicked = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("card")
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(88)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        self.title = QLabel("No source selected")
        self.title.setObjectName("h2")
        self.detail = QLabel("Click to choose")
        self.detail.setObjectName("muted")
        self.detail.setWordWrap(True)
        lay.addWidget(self.title)
        lay.addWidget(self.detail)

    def set_source(self, title: str, detail: str) -> None:
        self.title.setText(title)
        self.detail.setText(detail)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.clicked.emit()
        super().mousePressEvent(event)


class RepoPanel(QFrame):
    """Searchable repository list shared by the upload and restructure pages."""

    selection_changed = Signal(object)  # RepoInfo or None
    refresh_requested = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("card")
        self.repos: List[RepoInfo] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 18, 18, 18)
        lay.setSpacing(12)
        lay.addWidget(section_label("REPOSITORY"))

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search repositories…")
        self.search.textChanged.connect(self._apply_filter)
        lay.addWidget(self.search)

        self.list = QListWidget()
        self.list.itemSelectionChanged.connect(self._on_selected)
        lay.addWidget(self.list, 1)

        row = QHBoxLayout()
        self.count = QLabel("")
        self.count.setObjectName("muted")
        self.btn_refresh = QPushButton("Refresh")
        self.btn_refresh.clicked.connect(lambda: self.refresh_requested.emit())
        row.addWidget(self.count)
        row.addStretch(1)
        row.addWidget(self.btn_refresh)
        lay.addLayout(row)

        self.selected_label = QLabel("No repository selected")
        self.selected_label.setObjectName("muted")
        self.selected_label.setWordWrap(True)
        lay.addWidget(self.selected_label)

    def selected(self) -> Optional[RepoInfo]:
        items = self.list.selectedItems()
        return items[0].data(Qt.UserRole) if items else None

    def set_repos(self, repos: List[RepoInfo]) -> None:
        self.repos = repos
        self._apply_filter(self.search.text())

    def set_loading(self, loading: bool) -> None:
        self.btn_refresh.setEnabled(not loading)
        if loading:
            self.count.setText("Loading…")

    def _apply_filter(self, text: str = "") -> None:
        text = (text or "").lower().strip()
        current = self.selected()
        keep = current.full_name if current else ""
        self.list.blockSignals(True)
        self.list.clear()
        shown = 0
        for r in self.repos:
            if text and text not in r.full_name.lower() and text not in r.description.lower():
                continue
            item = QListWidgetItem(f"{'🔒 ' if r.private else ''}{r.full_name}")
            item.setData(Qt.UserRole, r)
            item.setToolTip(r.description or r.html_url)
            self.list.addItem(item)
            if r.full_name == keep:
                self.list.setCurrentItem(item)
            shown += 1
        self.list.blockSignals(False)
        self.count.setText(f"{shown} of {len(self.repos)}")
        self._on_selected()

    def _on_selected(self) -> None:
        repo = self.selected()
        if repo is None:
            self.selected_label.setText("No repository selected")
        else:
            self.selected_label.setText(
                f"Target: {repo.full_name} · default branch {repo.default_branch}"
            )
        self.selection_changed.emit(repo)


class IgnoreDialog(QDialog):
    def __init__(self, patterns: List[str], parent: QWidget):
        super().__init__(parent)
        self.setWindowTitle("Ignore rules")
        self.setMinimumSize(420, 420)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 18, 18, 18)
        lay.addWidget(QLabel("One pattern per line. Use a trailing / for folders."))
        self.editor = QPlainTextEdit("\n".join(patterns))
        lay.addWidget(self.editor, 1)
        row = QHBoxLayout()
        reset = QPushButton("Reset defaults")
        reset.clicked.connect(lambda: self.editor.setPlainText("\n".join(DEFAULT_IGNORES)))
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        save = QPushButton("Save")
        save.setObjectName("primary")
        save.clicked.connect(self.accept)
        row.addWidget(reset)
        row.addStretch(1)
        row.addWidget(cancel)
        row.addWidget(save)
        lay.addLayout(row)

    def patterns(self) -> List[str]:
        return [l.strip() for l in self.editor.toPlainText().splitlines() if l.strip()]


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

class LoginPage(QWidget):
    login_success = Signal(str, object)  # token, Account

    def __init__(self):
        super().__init__()
        self.worker: Optional[AuthWorker] = None
        self._verification_uri = ""
        self._user_code = ""

        outer = QVBoxLayout(self)
        outer.setContentsMargins(40, 40, 40, 40)
        outer.addStretch(1)

        box = card(32)
        box.setMaximumWidth(520)
        wrap = QHBoxLayout()
        wrap.addStretch(1)
        wrap.addWidget(box)
        wrap.addStretch(1)
        outer.addLayout(wrap)
        outer.addStretch(1)
        add_shadow(box)

        logo = QLabel("◆")
        logo.setStyleSheet(f"color:{Theme.ACCENT}; font-size:34px;")
        logo.setAlignment(Qt.AlignCenter)
        box.layout().addWidget(logo)

        title = QLabel("Sign in to GitHub")
        title.setObjectName("title")
        title.setAlignment(Qt.AlignCenter)
        box.layout().addWidget(title)

        sub = QLabel("Upload files and folders to GitHub in a few clicks.\nYou only need to sign in once.")
        sub.setObjectName("subtitle")
        sub.setAlignment(Qt.AlignCenter)
        sub.setWordWrap(True)
        box.layout().addWidget(sub)

        self.btn_device = QPushButton("Continue with GitHub")
        self.btn_device.setObjectName("primary")
        self.btn_device.setMinimumHeight(42)
        self.btn_device.setCursor(Qt.PointingHandCursor)
        self.btn_device.clicked.connect(self.start_device)
        box.layout().addWidget(self.btn_device)

        self.code_panel = QFrame()
        self.code_panel.setObjectName("card")
        self.code_panel.setStyleSheet(
            f"QFrame#card {{ background:{Theme.SURFACE}; border:1px solid {rgba(Theme.ACCENT, 0.35)}; }}"
        )
        cp = QVBoxLayout(self.code_panel)
        cp.setContentsMargins(18, 16, 18, 16)
        cp.setSpacing(8)
        hint = QLabel("Enter this code in your browser")
        hint.setObjectName("muted")
        hint.setAlignment(Qt.AlignCenter)
        cp.addWidget(hint)
        self.code_label = QLabel("---------")
        self.code_label.setAlignment(Qt.AlignCenter)
        self.code_label.setStyleSheet(
            "font-family:'JetBrains Mono','Consolas',monospace; font-size:26px;"
            f" font-weight:700; letter-spacing:4px; color:{Theme.TEXT};"
        )
        cp.addWidget(self.code_label)
        row = QHBoxLayout()
        self.btn_copy = QPushButton("Copy code")
        self.btn_copy.clicked.connect(self.copy_code)
        self.btn_open = QPushButton("Open GitHub again")
        self.btn_open.clicked.connect(self.open_verification)
        self.btn_cancel_auth = QPushButton("Cancel")
        self.btn_cancel_auth.setObjectName("danger")
        self.btn_cancel_auth.clicked.connect(self.cancel_auth)
        row.addWidget(self.btn_copy)
        row.addWidget(self.btn_open)
        row.addStretch(1)
        row.addWidget(self.btn_cancel_auth)
        cp.addLayout(row)
        waiting = QLabel("Waiting for authorization…")
        waiting.setObjectName("muted")
        waiting.setAlignment(Qt.AlignCenter)
        cp.addWidget(waiting)
        self.code_panel.hide()
        box.layout().addWidget(self.code_panel)

        self.auto_copy = QCheckBox("Copy code to clipboard automatically")
        self.auto_copy.setChecked(True)
        box.layout().addWidget(self.auto_copy, alignment=Qt.AlignCenter)

        divider = QLabel("or")
        divider.setObjectName("muted")
        divider.setAlignment(Qt.AlignCenter)
        box.layout().addWidget(divider)

        self.btn_gh = QPushButton("Use GitHub CLI session (gh)")
        self.btn_gh.clicked.connect(self.start_gh)
        box.layout().addWidget(self.btn_gh)

        pat_row = QHBoxLayout()
        self.pat_input = QLineEdit()
        self.pat_input.setPlaceholderText("Paste a Personal Access Token (ghp_… or github_pat_…)")
        self.pat_input.setEchoMode(QLineEdit.Password)
        self.btn_pat = QPushButton("Use token")
        self.btn_pat.clicked.connect(self.start_pat)
        pat_row.addWidget(self.pat_input, 1)
        pat_row.addWidget(self.btn_pat)
        box.layout().addLayout(pat_row)

        self.status = QLabel("")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        self.status.setAlignment(Qt.AlignCenter)
        box.layout().addWidget(self.status)

    def set_status(self, text: str, color: Optional[str] = None) -> None:
        self.status.setText(text)
        self.status.setStyleSheet(f"color:{color or Theme.TEXT_MUTED};")

    def _set_busy(self, busy: bool) -> None:
        for b in (self.btn_device, self.btn_gh, self.btn_pat):
            b.setEnabled(not busy)

    def _run_worker(self, worker: AuthWorker) -> None:
        self.worker = worker
        worker.device_code_ready.connect(self._on_device_code)
        worker.account_ready.connect(self._on_account)
        worker.failed.connect(self._on_failed)
        self._set_busy(True)
        worker.start()

    def start_device(self) -> None:
        self.set_status("Requesting login code from GitHub…")
        self._run_worker(AuthWorker("device"))

    def start_gh(self) -> None:
        if shutil.which("gh") is None:
            self.set_status("GitHub CLI (gh) was not found on PATH.", Theme.WARNING)
            return
        self.set_status("Reading GitHub CLI session…")
        self._run_worker(AuthWorker("gh"))

    def start_pat(self) -> None:
        self.set_status("Validating token…")
        self._run_worker(AuthWorker("pat", self.pat_input.text()))

    def cancel_auth(self) -> None:
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
        self.code_panel.hide()
        self.set_status("Login cancelled.")
        self._set_busy(False)

    def open_verification(self) -> None:
        if self._verification_uri:
            webbrowser.open(self._verification_uri)

    def copy_code(self) -> None:
        if self._user_code:
            QGuiApplication.clipboard().setText(self._user_code)

    @Slot(str, str)
    def _on_device_code(self, user_code: str, uri: str) -> None:
        self._user_code = user_code
        self._verification_uri = uri
        self.code_label.setText(user_code)
        self.code_panel.show()
        if self.auto_copy.isChecked():
            self.copy_code()
        webbrowser.open(uri)
        self.set_status("Browser opened. Approve the request on GitHub.", Theme.INFO)

    @Slot(str, object)
    def _on_account(self, token: str, account: Account) -> None:
        self._set_busy(False)
        self.code_panel.hide()
        self.set_status("")
        self.login_success.emit(token, account)

    @Slot(str)
    def _on_failed(self, message: str) -> None:
        self._set_busy(False)
        self.code_panel.hide()
        self.set_status(message, Theme.DANGER)


class DestinationSourceView(QWidget):
    """Source picker, destination options, preview and log for upload modes."""

    def __init__(self, ws: "WorkspacePage", mode: str):
        super().__init__()
        self.ws = ws
        self.mode = mode  # "existing" | "new"
        self.is_folder = True
        self.source_path: Optional[Path] = None
        self.file_count = 0
        self.total_bytes = 0
        self.ignores: List[str] = list(DEFAULT_IGNORES)
        self.worker: Optional[BaseWorker] = None
        self._scan: Optional[ScanWorker] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(14)

        src_card = card(18)
        src_card.layout().addWidget(section_label("SOURCE"))
        toggle = QHBoxLayout()
        self.rb_folder = QRadioButton("Project folder")
        self.rb_file = QRadioButton("Single file")
        self.rb_folder.setChecked(True)
        grp = QButtonGroup(self)
        grp.addButton(self.rb_folder)
        grp.addButton(self.rb_file)
        self.rb_folder.toggled.connect(self._on_toggle)
        toggle.addWidget(self.rb_folder)
        toggle.addSpacing(18)
        toggle.addWidget(self.rb_file)
        toggle.addStretch(1)
        src_card.layout().addLayout(toggle)

        self.drop = DropZone()
        self.drop.clicked.connect(self.pick_source)
        src_card.layout().addWidget(self.drop)

        pick_row = QHBoxLayout()
        self.btn_pick = QPushButton("Choose folder…")
        self.btn_pick.clicked.connect(self.pick_source)
        self.btn_ignore = QPushButton("Edit ignore rules")
        self.btn_ignore.clicked.connect(self.edit_ignores)
        pick_row.addWidget(self.btn_pick)
        pick_row.addWidget(self.btn_ignore)
        pick_row.addStretch(1)
        src_card.layout().addLayout(pick_row)
        root.addWidget(src_card)

        dest_card = card(18)
        dest_card.layout().addWidget(section_label("DESTINATION & COMMIT"))
        row1 = QHBoxLayout()
        self.subfolder = QLineEdit()
        self.subfolder.setPlaceholderText("Target folder in repo (optional), e.g. apk_patcher/patches")
        self.subfolder.editingFinished.connect(self.request_preview)
        self.branch = QLineEdit()
        self.branch.setPlaceholderText("Branch (default)")
        self.branch.setMinimumWidth(170)
        row1.addWidget(self.subfolder, 1)
        row1.addWidget(self.branch)
        dest_card.layout().addLayout(row1)
        self.commit_msg = QLineEdit()
        self.commit_msg.setPlaceholderText("Commit message")
        self.commit_msg.setText("Upload via GitHub Quick Uploader")
        dest_card.layout().addWidget(self.commit_msg)
        root.addWidget(dest_card)

        act_card = card(18)
        self.preview = QLabel("Choose a source to see the exact repository paths.")
        self.preview.setObjectName("muted")
        self.preview.setWordWrap(True)
        act_card.layout().addWidget(self.preview)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setFormat("%p%")
        self.progress.hide()
        act_card.layout().addWidget(self.progress)
        self.current_label = QLabel("")
        self.current_label.setObjectName("muted")
        act_card.layout().addWidget(self.current_label)

        btns = QHBoxLayout()
        self.btn_upload = QPushButton("Upload to GitHub")
        self.btn_upload.setObjectName("primary")
        self.btn_upload.setMinimumHeight(40)
        self.btn_upload.setEnabled(False)
        self.btn_upload.clicked.connect(lambda: self.ws.start_upload(self))
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setObjectName("danger")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self.cancel)
        btns.addWidget(self.btn_upload, 1)
        btns.addWidget(self.btn_cancel)
        act_card.layout().addLayout(btns)
        root.addWidget(act_card)

        log_card = card(14)
        log_card.layout().addWidget(section_label("ACTIVITY LOG"))
        self.console = LogConsole()
        self.console.setMinimumHeight(180)
        log_card.layout().addWidget(self.console, 1)
        root.addWidget(log_card, 1)

    def busy(self) -> bool:
        return self.worker is not None and self.worker.isRunning()

    def log(self, text: str, level: str = "info") -> None:
        self.console.append_line(text, level)

    def show_progress(self, done: int, total: int, current: str) -> None:
        self.progress.setValue(int(done * 100 / total) if total else 0)
        self.current_label.setText(f"{done}/{total} · {current}")

    def set_running(self, running: bool) -> None:
        for w in (self.btn_pick, self.btn_ignore, self.rb_folder, self.rb_file,
                  self.subfolder, self.branch, self.commit_msg):
            w.setEnabled(not running)
        self.btn_cancel.setEnabled(running)
        self.progress.setVisible(running)
        if running:
            self.progress.setValue(0)
        self._refresh_upload_enabled()

    def _refresh_upload_enabled(self) -> None:
        self.btn_upload.setEnabled(
            self.source_path is not None and self.file_count > 0 and not self.busy()
        )

    def _on_toggle(self, checked: bool) -> None:
        self.is_folder = checked
        self.btn_pick.setText("Choose folder…" if checked else "Choose file…")
        self.btn_ignore.setEnabled(checked)
        self.source_path = None
        self.file_count = 0
        self.drop.set_source("No source selected", "Click to choose")
        self.preview.setText("Choose a source to see the exact repository paths.")
        self._refresh_upload_enabled()

    def pick_source(self) -> None:
        if self.is_folder:
            path = QFileDialog.getExistingDirectory(self, "Choose project folder")
        else:
            path, _ = QFileDialog.getOpenFileName(self, "Choose file")
        if not path:
            return
        self.source_path = Path(path)
        self.request_preview()

    def edit_ignores(self) -> None:
        dlg = IgnoreDialog(self.ignores, self)
        if dlg.exec():
            self.ignores = dlg.patterns()
            self.request_preview()

    def request_preview(self) -> None:
        if self.source_path is None:
            return
        if not self.is_folder:
            try:
                repo_path = resolve_single_file_path(self.source_path.name, self.subfolder.text())
            except ValueError as exc:
                self.file_count = 0
                self.preview.setText(str(exc))
                self._refresh_upload_enabled()
                return
            size = self.source_path.stat().st_size
            self.file_count = 1
            self.total_bytes = size
            self.drop.set_source(self.source_path.name, f"{human_size(size)} · single file")
            self.preview.setText(f"Will upload 1 file to:\n  • {repo_path}")
            self._refresh_upload_enabled()
            return

        if self._scan and self._scan.isRunning():
            self._scan.cancel()
        self.preview.setText("Scanning folder…")
        self._scan = ScanWorker(self.source_path, self.ignores, self.subfolder.text())
        self._scan.scanned.connect(self._on_scanned)
        self._scan.failed.connect(self._on_scan_failed)
        self._scan.start()

    @Slot(object)
    def _on_scanned(self, items: List[UploadItem]) -> None:
        self.file_count = len(items)
        self.total_bytes = sum(i.size for i in items)
        self.drop.set_source(
            self.source_path.name if self.source_path else "",
            f"{self.file_count} files · {human_size(self.total_bytes)} after ignore rules",
        )
        if not items:
            self.preview.setText("No files left after ignore rules.")
        else:
            lines = [f"  • {i.repo_path}" for i in items[:8]]
            more = f"\n  … and {len(items) - 8} more" if len(items) > 8 else ""
            self.preview.setText(f"Exact repository paths ({self.file_count} files):\n" + "\n".join(lines) + more)
        self._refresh_upload_enabled()

    @Slot(str)
    def _on_scan_failed(self, msg: str) -> None:
        self.file_count = 0
        self.preview.setText(msg)
        self.log(f"[FAIL] {msg}", "fail")
        self._refresh_upload_enabled()

    def cancel(self) -> None:
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
            self.log("Cancelling… finishing the current step.", "warn")


class RestructureView(QWidget):
    """Browse an existing repository's tree and move files/folders atomically."""

    def __init__(self, ws: "WorkspacePage"):
        super().__init__()
        self.ws = ws
        self.snapshot: Optional[TreeSnapshot] = None
        self.worker: Optional[BaseWorker] = None
        self._items: Dict[str, QTreeWidgetItem] = {}

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(16)

        left = QWidget()
        lcol = QVBoxLayout(left)
        lcol.setContentsMargins(0, 0, 0, 0)
        lcol.setSpacing(10)
        back = QPushButton("← Back")
        back.setObjectName("ghost")
        back.clicked.connect(lambda: ws.select_mode(None))
        lcol.addWidget(back, alignment=Qt.AlignLeft)
        self.panel = RepoPanel()
        self.panel.selection_changed.connect(self._on_repo_changed)
        self.panel.refresh_requested.connect(ws.load_repos)
        lcol.addWidget(self.panel, 1)
        self.branch = QLineEdit()
        self.branch.setPlaceholderText("Branch (default branch if empty)")
        lcol.addWidget(self.branch)
        self.btn_load = QPushButton("Load file tree")
        self.btn_load.setEnabled(False)
        self.btn_load.clicked.connect(self.load_tree)
        lcol.addWidget(self.btn_load)
        left.setMaximumWidth(340)
        root.addWidget(left)

        right = QWidget()
        rcol = QVBoxLayout(right)
        rcol.setContentsMargins(0, 0, 0, 0)
        rcol.setSpacing(12)

        files = card(16)
        files.layout().addWidget(section_label("REPOSITORY FILES"))
        self.status = QLabel("Select a repository and load its file tree.")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        files.layout().addWidget(self.status)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setMinimumHeight(180)
        files.layout().addWidget(self.tree, 1)
        sel_row = QHBoxLayout()
        self.btn_expand = QPushButton("Expand all")
        self.btn_expand.clicked.connect(self.tree.expandAll)
        self.btn_collapse = QPushButton("Collapse all")
        self.btn_collapse.clicked.connect(self.tree.collapseAll)
        self.btn_clear = QPushButton("Clear selection")
        self.btn_clear.clicked.connect(self.tree.clearSelection)
        sel_row.addWidget(self.btn_expand)
        sel_row.addWidget(self.btn_collapse)
        sel_row.addWidget(self.btn_clear)
        sel_row.addStretch(1)
        files.layout().addLayout(sel_row)
        rcol.addWidget(files, 1)

        move = card(16)
        move.layout().addWidget(section_label("MOVE SELECTED TO"))
        self.dest = QLineEdit()
        self.dest.setPlaceholderText("Destination folder (empty = repository root), e.g. apk_patcher/tools")
        move.layout().addWidget(self.dest)
        opts = QHBoxLayout()
        self.conflict = QComboBox()
        self.conflict.addItems(["Stop if a file already exists", "Overwrite existing files"])
        self.commit_msg = QLineEdit()
        self.commit_msg.setText("Move files")
        self.commit_msg.setPlaceholderText("Commit message")
        opts.addWidget(self.conflict)
        opts.addWidget(self.commit_msg, 1)
        move.layout().addLayout(opts)
        rcol.addWidget(move)

        actions = QHBoxLayout()
        self.btn_preview = QPushButton("Preview plan")
        self.btn_preview.clicked.connect(self.preview)
        self.btn_apply = QPushButton("Move files")
        self.btn_apply.setObjectName("primary")
        self.btn_apply.setMinimumHeight(40)
        self.btn_apply.setEnabled(False)
        self.btn_apply.clicked.connect(self.apply)
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setObjectName("danger")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self.cancel)
        actions.addWidget(self.btn_preview)
        actions.addWidget(self.btn_apply, 1)
        actions.addWidget(self.btn_cancel)
        rcol.addLayout(actions)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.hide()
        rcol.addWidget(self.progress)

        log_card = card(14)
        log_card.layout().addWidget(section_label("ACTIVITY LOG"))
        self.console = LogConsole()
        self.console.setMinimumHeight(150)
        log_card.layout().addWidget(self.console, 1)
        rcol.addWidget(log_card, 1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(right)
        root.addWidget(scroll, 1)

    # -- helpers ---------------------------------------------------------------

    def busy(self) -> bool:
        return self.worker is not None and self.worker.isRunning()

    def log(self, text: str, level: str = "info") -> None:
        self.console.append_line(text, level)

    def _set_running(self, running: bool) -> None:
        self.panel.setEnabled(not running)
        self.branch.setEnabled(not running)
        self.dest.setEnabled(not running)
        self.conflict.setEnabled(not running)
        self.commit_msg.setEnabled(not running)
        self.tree.setEnabled(not running)
        self.btn_cancel.setEnabled(running)
        self.progress.setVisible(running)
        self.btn_load.setEnabled(not running and self.panel.selected() is not None)
        self.btn_preview.setEnabled(not running and self.snapshot is not None)
        self.btn_apply.setEnabled(
            not running and self.snapshot is not None and not self.snapshot.truncated
        )

    def _on_repo_changed(self, repo: Optional[RepoInfo]) -> None:
        self.btn_load.setEnabled(repo is not None and not self.busy())
        self.snapshot = None
        self.tree.clear()
        self._items = {}
        self.btn_apply.setEnabled(False)
        self.btn_preview.setEnabled(False)
        if repo is not None:
            self.branch.setPlaceholderText(f"Branch (default: {repo.default_branch})")
            self.status.setText(f"Load the file tree for {repo.full_name}.")

    def _selected_paths(self) -> List[str]:
        out = []
        for item in self.tree.selectedItems():
            path = item.data(0, Qt.UserRole)
            if path:
                out.append(path)
        return out

    def _populate(self, snap: TreeSnapshot) -> None:
        self.snapshot = snap
        self.tree.clear()
        self._items = {}

        def ensure_dir(path: str) -> QTreeWidgetItem:
            if path in self._items:
                return self._items[path]
            parent_path, _, name = path.rpartition("/")
            item = QTreeWidgetItem([f"📁 {name}"])
            item.setData(0, Qt.UserRole, path)
            if parent_path:
                ensure_dir(parent_path).addChild(item)
            else:
                self.tree.addTopLevelItem(item)
            self._items[path] = item
            return item

        for e in sorted(snap.entries, key=lambda x: x.path):
            parent_path, _, name = e.path.rpartition("/")
            icon = "🔗" if e.type == "commit" else "📄"
            item = QTreeWidgetItem([f"{icon} {name}"])
            item.setData(0, Qt.UserRole, e.path)
            if parent_path:
                ensure_dir(parent_path).addChild(item)
            else:
                self.tree.addTopLevelItem(item)
            self._items[e.path] = item

        if len(snap.entries) <= 500:
            self.tree.expandAll()
        self.status.setText(
            f"{len(snap.entries)} files · branch {snap.branch}"
            + ("  ·  listing truncated, moves disabled" if snap.truncated else "")
        )
        if snap.truncated:
            self.log("[WARN] GitHub truncated the tree listing; restructuring is disabled for this repository.", "warn")
        self._set_running(False)

    # -- actions ---------------------------------------------------------------

    def load_tree(self) -> None:
        repo = self.panel.selected()
        if repo is None:
            self.log("Select a repository first.", "warn")
            return
        branch = self.branch.text().strip() or repo.default_branch
        self.snapshot = None
        self.tree.clear()
        self._items = {}
        self._start(TreeWorker(self.ws.token, repo.full_name, branch))

    def preview(self) -> Optional[MovePlan]:
        if self.snapshot is None:
            self.log("Load a file tree first.", "warn")
            return None
        selected = self._selected_paths()
        if not selected:
            self.log("Select one or more files or folders in the tree.", "warn")
            return None
        plan = compute_move_plan(self.snapshot.entries, selected, self.dest.text(),
                                 self.conflict.currentIndex() == 1)
        for m in plan.moves:
            self.log(f"[PLAN] {m.old}  →  {m.new}", "info")
        for c in plan.conflicts:
            self.log(f"[CONFLICT] {c} already exists. Choose overwrite or another folder.", "fail")
        for o in plan.overwrites:
            self.log(f"[WARN] {o} will be overwritten", "warn")
        for e in plan.errors:
            self.log(f"[FAIL] {e}", "fail")
        if not plan.errors and not plan.conflicts:
            self.log(f"Plan ready: {len(plan.moves)} file(s). Click 'Move files' to apply.", "ok")
        return plan

    def apply(self) -> None:
        if self.busy():
            return
        plan = self.preview()
        if plan is None or plan.errors or plan.conflicts or self.snapshot is None:
            return
        dest_label = self.dest.text().strip() or "(repository root)"
        text = f"Move {len(plan.moves)} file(s) to '{dest_label}' on branch '{self.snapshot.branch}'?\n\nThis creates one commit."
        if plan.overwrites:
            text += f"\n\n{len(plan.overwrites)} existing file(s) will be overwritten."
        if QMessageBox.question(self, "Confirm move", text,
                                QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        self._start(RestructureWorker(
            token=self.ws.token,
            full_name=self.snapshot.full_name,
            branch=self.snapshot.branch,
            selected=self._selected_paths(),
            dest_folder=self.dest.text(),
            overwrite=self.conflict.currentIndex() == 1,
            commit_message=self.commit_msg.text().strip() or "Move files",
        ))

    def cancel(self) -> None:
        if self.busy():
            self.worker.cancel()
            self.log("Cancelling… the branch changes only at the final step.", "warn")

    def _start(self, worker: BaseWorker) -> None:
        self.worker = worker
        worker.log.connect(self.log)
        worker.progress.connect(self._on_progress)
        worker.finished_ok.connect(self._on_done)
        worker.failed.connect(self._on_failed)
        worker.auth_lost.connect(self.ws.notify_auth_lost)
        self._set_running(True)
        worker.start()

    @Slot(int, int, str)
    def _on_progress(self, done: int, total: int, current: str) -> None:
        self.progress.setRange(0, max(total, 1))
        self.progress.setValue(done)
        self.progress.setFormat(f"{done}/{total} · {current}")

    @Slot(object)
    def _on_done(self, result) -> None:
        if isinstance(result, TreeSnapshot):
            self._populate(result)
            self.log(f"Loaded {len(result.entries)} files from {result.full_name}.", "ok")
            return
        self._set_running(False)
        self.log(f"Done: moved {result['moved']} file(s). Commit {result['commit'][:7]}.", "ok")
        self.log(f"Commit: {result['url']}", "info")
        self.load_tree()

    @Slot(str)
    def _on_failed(self, msg: str) -> None:
        self._set_running(False)
        self.log(f"[FAIL] {msg}", "fail")


class WorkspacePage(QWidget):
    logout_requested = Signal()
    session_revoked = Signal(str)

    def __init__(self):
        super().__init__()
        self.token = ""
        self.account: Optional[Account] = None
        self.repos: List[RepoInfo] = []
        self.selected_repo: Optional[RepoInfo] = None
        self._repo_worker: Optional[RepoLoadWorker] = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        header = QFrame()
        header.setObjectName("header")
        header.setFixedHeight(60)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(22, 0, 16, 0)
        brand = QLabel("◆  GitHub Quick Uploader")
        brand.setStyleSheet("font-size:15px; font-weight:700;")
        hl.addWidget(brand)
        hl.addStretch(1)
        self.account_chip = make_chip("not signed in", Theme.TEXT_MUTED)
        hl.addWidget(self.account_chip)
        self.btn_signout = QPushButton("Sign out")
        self.btn_signout.setObjectName("ghost")
        self.btn_signout.clicked.connect(lambda: self.logout_requested.emit())
        hl.addWidget(self.btn_signout)
        outer.addWidget(header)

        body = QWidget()
        body.setObjectName("root")
        bl = QVBoxLayout(body)
        bl.setContentsMargins(26, 22, 26, 22)
        bl.setSpacing(16)
        self.stepper = StepIndicator(["Mode", "Repository", "Source", "Upload"])
        bl.addWidget(self.stepper)
        self.stack = QStackedWidget()
        bl.addWidget(self.stack, 1)
        outer.addWidget(body, 1)

        self.page_mode = self._build_mode_page()
        self.stack.addWidget(self.page_mode)

        self.panel_existing = RepoPanel()
        self.panel_existing.selection_changed.connect(self._on_existing_repo)
        self.panel_existing.refresh_requested.connect(self.load_repos)
        self.existing_view = DestinationSourceView(self, "existing")
        self.stack.addWidget(self._two_column(self._left_column(self.panel_existing), self.existing_view))

        self.new_name = QLineEdit()
        self.new_desc = QLineEdit()
        self.rb_public = QRadioButton("Public")
        self.rb_private = QRadioButton("Private")
        self.rb_private.setChecked(True)
        self.new_init_readme = QCheckBox("Initialize with GitHub README.md")
        self.new_name_hint = QLabel("")
        self.new_result_label = QLabel("")
        self.new_view = DestinationSourceView(self, "new")
        self.stack.addWidget(self._two_column(self._left_column(self._build_new_form()), self.new_view))

        self.restructure_view = RestructureView(self)
        self.stack.addWidget(self.restructure_view)

    # -- builders ------------------------------------------------------------

    def _build_mode_page(self) -> QWidget:
        page = QWidget()
        pm = QVBoxLayout(page)
        pm.setContentsMargins(0, 20, 0, 0)
        pm.setSpacing(18)
        h = QLabel("What would you like to do?")
        h.setObjectName("title")
        pm.addWidget(h)
        sub = QLabel("Pick a workflow. You can switch at any time.")
        sub.setObjectName("subtitle")
        pm.addWidget(sub)
        cards = QHBoxLayout()
        cards.setSpacing(18)
        cards.addWidget(self._mode_card(
            "Add to existing repository",
            "Choose one of your repositories and commit a file or folder into it.",
            "existing"), 1)
        cards.addWidget(self._mode_card(
            "Add to new repository",
            "Create a new GitHub repository and upload your file or project into it.",
            "new"), 1)
        cards.addWidget(self._mode_card(
            "Restructure files",
            "Move files or folders to another folder inside an existing repository, in one commit.",
            "restructure"), 1)
        pm.addLayout(cards)
        pm.addStretch(1)
        return page

    def _mode_card(self, title: str, desc: str, mode: str) -> QPushButton:
        btn = QPushButton()
        btn.setObjectName("modeCard")
        btn.setCursor(Qt.PointingHandCursor)
        btn.setMinimumHeight(170)
        btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        lay = QVBoxLayout(btn)
        lay.setContentsMargins(22, 22, 22, 22)
        t = QLabel(title)
        t.setStyleSheet("font-size:17px; font-weight:700; background:transparent;")
        d = QLabel(desc)
        d.setWordWrap(True)
        d.setStyleSheet("background:transparent; color:#9aa3b5;")
        lay.addWidget(t)
        lay.addWidget(d)
        lay.addStretch(1)
        btn.clicked.connect(lambda: self.select_mode(mode))
        return btn

    def _left_column(self, widget: QWidget) -> QWidget:
        col_w = QWidget()
        col = QVBoxLayout(col_w)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(10)
        back = QPushButton("← Back")
        back.setObjectName("ghost")
        back.clicked.connect(lambda: self.select_mode(None))
        col.addWidget(back, alignment=Qt.AlignLeft)
        col.addWidget(widget, 1)
        col_w.setMaximumWidth(340)
        return col_w

    def _two_column(self, left: QWidget, right: QWidget) -> QWidget:
        page = QWidget()
        lay = QHBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(16)
        lay.addWidget(left)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(right)
        scroll.setFrameShape(QFrame.NoFrame)
        lay.addWidget(scroll, 1)
        return page

    def _build_new_form(self) -> QWidget:
        form = card(18)
        form.layout().addWidget(section_label("NEW REPOSITORY"))
        self.new_name.setPlaceholderText("repository-name")
        self.new_name.textChanged.connect(self._validate_new_name)
        form.layout().addWidget(self.new_name)
        self.new_name_hint.setObjectName("muted")
        self.new_name_hint.setWordWrap(True)
        form.layout().addWidget(self.new_name_hint)
        self.new_desc.setPlaceholderText("Description (optional)")
        form.layout().addWidget(self.new_desc)
        vis = QHBoxLayout()
        vg = QButtonGroup(self)
        vg.addButton(self.rb_public)
        vg.addButton(self.rb_private)
        vis.addWidget(self.rb_public)
        vis.addSpacing(16)
        vis.addWidget(self.rb_private)
        vis.addStretch(1)
        form.layout().addLayout(vis)
        form.layout().addWidget(self.new_init_readme)
        form.layout().addStretch(1)
        self.new_result_label.setObjectName("muted")
        self.new_result_label.setWordWrap(True)
        self.new_result_label.setOpenExternalLinks(True)
        form.layout().addWidget(self.new_result_label)
        return form

    @staticmethod
    def _section(text: str) -> QLabel:
        return section_label(text)

    # -- state -----------------------------------------------------------------

    def _panels(self) -> List[RepoPanel]:
        return [self.panel_existing, self.restructure_view.panel]

    def is_busy(self) -> bool:
        repo_busy = self._repo_worker is not None and self._repo_worker.isRunning()
        return repo_busy or self.existing_view.busy() or self.new_view.busy() or self.restructure_view.busy()

    def activate(self, token: str, account: Optional[Account]) -> None:
        self.token = token
        self.set_account(account)
        self.select_mode(None)

    def set_account(self, account: Optional[Account]) -> None:
        self.account = account
        if account and account.login:
            style_chip(self.account_chip, f"@{account.login}", Theme.SUCCESS)
        else:
            style_chip(self.account_chip, "verifying…", Theme.WARNING)

    def reset(self) -> None:
        self.token = ""
        self.account = None
        self.repos = []
        for p in self._panels():
            p.set_repos([])
        style_chip(self.account_chip, "not signed in", Theme.TEXT_MUTED)

    def notify_auth_lost(self) -> None:
        self.session_revoked.emit("Your GitHub session is no longer valid. Please sign in again.")

    def select_mode(self, mode: Optional[str]) -> None:
        if not mode:
            self.stack.setCurrentWidget(self.page_mode)
            self.stepper.set_state(0)
            return
        pages = {"existing": self.stack.widget(1), "new": self.stack.widget(2),
                 "restructure": self.restructure_view}
        self.stack.setCurrentWidget(pages[mode])
        self.stepper.set_state(1)
        labels = {"existing": "add to existing repository", "new": "add to new repository",
                  "restructure": "restructure files"}
        view = {"existing": self.existing_view, "new": self.new_view,
                "restructure": self.restructure_view}[mode]
        view.log(f"Mode: {labels[mode]}", "info")

    # -- repositories ----------------------------------------------------------

    def load_repos(self) -> None:
        if not self.token or (self._repo_worker and self._repo_worker.isRunning()):
            return
        for p in self._panels():
            p.set_loading(True)
        w = RepoLoadWorker(self.token)
        w.log.connect(self.existing_view.log)
        w.finished_ok.connect(self._on_repos_loaded)
        w.failed.connect(self._on_repos_failed)
        w.auth_lost.connect(self.notify_auth_lost)
        self._repo_worker = w
        w.start()

    @Slot(object)
    def _on_repos_loaded(self, repos: List[RepoInfo]) -> None:
        self.repos = repos
        for p in self._panels():
            p.set_repos(repos)
            p.set_loading(False)
        self.existing_view.log(f"Loaded {len(repos)} repositories.", "ok")

    @Slot(str)
    def _on_repos_failed(self, msg: str) -> None:
        for p in self._panels():
            p.set_loading(False)
        self.existing_view.log(f"[FAIL] {msg}", "fail")

    def _on_existing_repo(self, repo: Optional[RepoInfo]) -> None:
        self.selected_repo = repo
        if repo is not None:
            self.stepper.set_state(2)

    def _validate_new_name(self, text: str) -> None:
        text = text.strip()
        err = validate_repo_name(text)
        if not text:
            self.new_name_hint.setText("Letters, numbers, dots, hyphens and underscores.")
            self.new_name_hint.setStyleSheet(f"color:{Theme.TEXT_MUTED};")
        elif err:
            self.new_name_hint.setText(err)
            self.new_name_hint.setStyleSheet(f"color:{Theme.DANGER};")
        else:
            self.new_name_hint.setText("✓ Valid repository name")
            self.new_name_hint.setStyleSheet(f"color:{Theme.SUCCESS};")

    # -- upload ----------------------------------------------------------------

    def start_upload(self, view: DestinationSourceView) -> None:
        if self.is_busy():
            QMessageBox.information(self, "Busy", "Wait for the current operation to finish first.")
            return
        if view.source_path is None:
            return
        try:
            subfolder = normalize_repo_dir(view.subfolder.text())
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid path", str(exc))
            return
        commit_msg = view.commit_msg.text().strip()
        branch = view.branch.text().strip()

        if view.mode == "existing":
            if self.panel_existing.selected() is None:
                QMessageBox.information(self, "Select a repository", "Choose a repository first.")
                return
            worker = UploadWorker(
                token=self.token, mode="existing",
                repo_full_name=self.panel_existing.selected().full_name,
                new_repo_opts=None, source=view.source_path, is_folder=view.is_folder,
                ignores=view.ignores, subfolder=subfolder,
                commit_message=commit_msg, branch=branch,
            )
        else:
            name = self.new_name.text().strip()
            err = validate_repo_name(name)
            if err:
                QMessageBox.warning(self, "Invalid name", err)
                return
            worker = UploadWorker(
                token=self.token, mode="new", repo_full_name=name,
                new_repo_opts={
                    "name": name,
                    "description": self.new_desc.text().strip(),
                    "private": self.rb_private.isChecked(),
                    "auto_init": self.new_init_readme.isChecked(),
                },
                source=view.source_path, is_folder=view.is_folder,
                ignores=view.ignores, subfolder=subfolder,
                commit_message=commit_msg, branch=branch,
            )
            worker.repo_created.connect(self._on_repo_created)

        worker.log.connect(view.log)
        worker.progress.connect(view.show_progress)
        worker.finished_ok.connect(lambda s, v=view: self._on_upload_done(v, s))
        worker.failed.connect(lambda m, v=view: self._on_upload_failed(v, m))
        worker.auth_lost.connect(self.notify_auth_lost)
        view.worker = worker
        view.set_running(True)
        self.stepper.set_state(3)
        worker.start()

    @Slot(object)
    def _on_repo_created(self, repo: RepoInfo) -> None:
        self.new_result_label.setText(
            f'Created: <a href="{repo.html_url}" style="color:{Theme.INFO};">{repo.full_name}</a>'
        )

    def _on_upload_done(self, view: DestinationSourceView, summary: dict) -> None:
        view.set_running(False)
        view.progress.setValue(100)
        view.log(
            f"Done · {summary['ok']} uploaded, {summary['skipped']} skipped, {summary['failed']} failed.",
            "ok" if summary["failed"] == 0 else "warn",
        )
        view.log(f"Repository: {summary['url']}", "info")
        view.current_label.setText("Complete")
        if view.mode == "new":
            self.new_result_label.setText(
                f'Done: <a href="{summary["url"]}" style="color:{Theme.INFO};">{summary["url"]}</a>'
            )

    def _on_upload_failed(self, view: DestinationSourceView, msg: str) -> None:
        view.set_running(False)
        view.log(f"[FAIL] {msg}", "fail")
        view.current_label.setText("Stopped")


# ---------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1180, 780)
        self.setMinimumSize(980, 680)

        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)

        self.login_page = LoginPage()
        self.login_page.login_success.connect(self._on_login)
        self.stack.addWidget(self.login_page)

        self.workspace = WorkspacePage()
        self.workspace.logout_requested.connect(self.sign_out)
        self.workspace.session_revoked.connect(self._on_session_revoked)
        self.stack.addWidget(self.workspace)

        self._verify_worker: Optional[SessionVerifyWorker] = None
        self._boot()

    def _boot(self) -> None:
        saved = TokenStore.load()
        if not saved:
            self.stack.setCurrentWidget(self.login_page)
            return
        token, meta = saved
        cached = Account(login=meta.get("login", ""), name=meta.get("name", ""),
                         avatar_url=meta.get("avatar_url", ""))
        self.workspace.activate(token, cached if cached.login else None)
        self.stack.setCurrentWidget(self.workspace)

        self._verify_worker = SessionVerifyWorker(token)
        self._verify_worker.verified.connect(self._on_verified)
        self._verify_worker.revoked.connect(self._on_session_revoked)
        self._verify_worker.offline.connect(self._on_offline)
        self._verify_worker.start()

    @Slot(object)
    def _on_verified(self, account: Account) -> None:
        self.workspace.set_account(account)
        try:
            TokenStore.save(self.workspace.token, account)
        except OSError:
            pass
        self.workspace.load_repos()

    @Slot(str)
    def _on_offline(self, msg: str) -> None:
        self.workspace.existing_view.log(
            f"[WARN] Could not verify the saved session ({msg}). Using the saved account; "
            "press Refresh once you are online.", "warn",
        )

    @Slot(str)
    def _on_session_revoked(self, msg: str) -> None:
        TokenStore.clear()
        self.workspace.reset()
        self.stack.setCurrentWidget(self.login_page)
        self.login_page.set_status(
            "Your GitHub session is no longer valid. Please sign in again.", Theme.WARNING
        )

    def _on_login(self, token: str, account: Account) -> None:
        try:
            TokenStore.save(token, account)
        except OSError as exc:
            QMessageBox.warning(self, "Session not saved",
                                f"Could not save the session; you will need to sign in next time ({exc}).")
        self.login_page._set_busy(False)
        self.workspace.activate(token, account)
        self.stack.setCurrentWidget(self.workspace)
        self.workspace.load_repos()

    def closeEvent(self, event) -> None:  # noqa: N802
        for w in list(_LIVE_WORKERS):
            w.cancel()
        for w in list(_LIVE_WORKERS):
            w.wait(5000)
        super().closeEvent(event)

    def sign_out(self) -> None:
        if self.workspace.is_busy():
            QMessageBox.information(self, "Busy", "Wait for the current operation to finish first.")
            return
        TokenStore.clear()
        self.workspace.reset()
        self.stack.setCurrentWidget(self.login_page)
        self.login_page.set_status("Signed out.")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
    app.setStyleSheet(Theme.stylesheet())
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())