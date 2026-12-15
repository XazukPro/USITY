"""Bounded Yandex Vision OCR adapter. All HTTP errors are sanitized."""

import base64
import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from app.photo_ocr import MAX_OCR_CHARS, MAX_PHOTO_BYTES, PhotoOcrError

ENDPOINT = "https://ai.api.cloud.yandex.net/ocr/v1/recognizeText"
MAX_RESPONSE_BYTES = 2_000_000


class OcrRemoteError(Exception):
    def __init__(self, retryable):
        super().__init__("OCR provider request failed")
        self.retryable = retryable


class YandexVisionOcr:
    def __init__(self, api_key, folder_id, *, model="page", timeout=30, opener=urlopen):
        if not api_key or not folder_id or model not in ("page", "handwritten"):
            raise ValueError("Yandex OCR credentials and supported model required")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self._api_key = api_key
        self._folder_id = folder_id
        self.model = model
        self.timeout = timeout
        self._opener = opener

    def recognize(self, image, mime_type):
        if not isinstance(image, bytes) or not 0 < len(image) <= MAX_PHOTO_BYTES or mime_type != "image/jpeg":
            raise PhotoOcrError("unsupported image")
        body = json.dumps({
            "content": base64.b64encode(image).decode("ascii"),
            "mimeType": "JPEG", "languageCodes": ["ru", "en"], "model": self.model,
        }).encode()
        request = Request(ENDPOINT, data=body, method="POST", headers={
            "Content-Type": "application/json", "Authorization": "Api-Key " + self._api_key,
            "x-folder-id": self._folder_id, "x-data-logging-enabled": "false",
        })
        try:
            with self._opener(request, timeout=self.timeout) as response:
                payload = response.read(MAX_RESPONSE_BYTES + 1)
        except HTTPError as exc:
            raise OcrRemoteError(exc.code in (408, 429) or 500 <= exc.code <= 599) from None
        except (URLError, TimeoutError, OSError):
            raise OcrRemoteError(True) from None
        if len(payload) > MAX_RESPONSE_BYTES:
            raise OcrRemoteError(False)
        try:
            parsed = json.loads(payload)
            # Both direct REST responses and the documented example wrapper occur.
            result = parsed.get("result", parsed)["textAnnotation"]["fullText"]
        except (ValueError, KeyError, TypeError, AttributeError):
            raise OcrRemoteError(False) from None
        if not isinstance(result, str) or len(result) > MAX_OCR_CHARS:
            raise OcrRemoteError(False)
        return result
