"""Bounded Telegram file access for trusted file IDs, never caller supplied URLs."""

import json
import re
from contextlib import contextmanager
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener

from app.yandex_ocr import OcrRemoteError


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class TelegramPhotoDownload:
    def __init__(self, token, timeout=30, opener=None):
        if not token or timeout <= 0:
            raise ValueError("Telegram token and positive timeout required")
        self._token = token
        self.timeout = timeout
        self._opener = opener or build_opener(_NoRedirect())

    @contextmanager
    def open(self, file_id):
        if not isinstance(file_id, str) or not 0 < len(file_id) <= 512:
            raise OcrRemoteError(False)
        base = "https://api.telegram.org"
        try:
            request = Request(base + "/bot" + self._token + "/getFile", data=json.dumps({"file_id": file_id}).encode(), headers={"Content-Type": "application/json"})
            with self._opener.open(request, timeout=self.timeout) as response:
                data = response.read(65537)
            if len(data) > 65536:
                raise OcrRemoteError(False)
            info = json.loads(data)
            path = info["result"]["file_path"] if info.get("ok") else None
            if not isinstance(path, str) or not re.fullmatch(r"[A-Za-z0-9_./-]{1,512}", path) or any(x in ("", ".", "..") for x in path.split("/")):
                raise OcrRemoteError(False)
            with self._opener.open(base + "/file/bot" + self._token + "/" + quote(path, safe="/"), timeout=self.timeout) as response:
                yield response
        except HTTPError as exc:
            raise OcrRemoteError(exc.code in (408, 429) or 500 <= exc.code <= 599) from None
        except (URLError, TimeoutError, OSError):
            raise OcrRemoteError(True) from None
        except (ValueError, KeyError, TypeError, AttributeError):
            raise OcrRemoteError(False) from None
