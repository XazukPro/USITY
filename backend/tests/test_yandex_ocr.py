import json
from io import BytesIO
from urllib.error import HTTPError, URLError

import pytest

from app.photo_ocr import MAX_OCR_CHARS, MAX_PHOTO_BYTES, PhotoOcrError
from app.yandex_ocr import MAX_RESPONSE_BYTES, OcrRemoteError, YandexVisionOcr


def provider(response):
    calls = []

    def opener(request, timeout):
        calls.append((request, timeout))
        if isinstance(response, Exception):
            raise response
        return BytesIO(response)

    return YandexVisionOcr("synthetic-key", "synthetic-folder", opener=opener), calls


def test_request_and_response():
    ocr, calls = provider(json.dumps({"result": {"textAnnotation": {"fullText": "Пример"}}}).encode())
    assert ocr.recognize(b"jpeg", "image/jpeg") == "Пример"
    request, timeout = calls[0]
    assert request.full_url == "https://ai.api.cloud.yandex.net/ocr/v1/recognizeText"
    assert json.loads(request.data) == {"content": "anBlZw==", "mimeType": "JPEG", "languageCodes": ["ru", "en"], "model": "page"}
    assert request.get_header("Authorization") == "Api-Key synthetic-key"
    assert request.get_header("X-data-logging-enabled") == "false"
    assert timeout == 30


@pytest.mark.parametrize("code,retry", [(400, False), (401, False), (408, True), (429, True), (500, True)])
def test_http_errors_are_sanitized_and_classified(code, retry):
    ocr, _ = provider(HTTPError("https://example.invalid/secret", code, "secret", {}, None))
    with pytest.raises(OcrRemoteError) as error:
        ocr.recognize(b"jpeg", "image/jpeg")
    assert error.value.retryable == retry
    assert "secret" not in str(error.value)


def test_transport_error_is_retryable():
    ocr, _ = provider(URLError("secret"))
    with pytest.raises(OcrRemoteError) as error:
        ocr.recognize(b"jpeg", "image/jpeg")
    assert error.value.retryable


@pytest.mark.parametrize("data", [b"{}", b"not json", b"x" * (MAX_RESPONSE_BYTES + 1), json.dumps({"textAnnotation": {"fullText": "x" * (MAX_OCR_CHARS + 1)}}).encode()])
def test_invalid_response_is_not_silently_accepted(data):
    ocr, _ = provider(data)
    with pytest.raises(OcrRemoteError) as error:
        ocr.recognize(b"jpeg", "image/jpeg")
    assert not error.value.retryable


def test_input_bounds():
    ocr, calls = provider(b"{}")
    for image, mime in [(b"", "image/jpeg"), (b"x", "image/png"), (b"x" * (MAX_PHOTO_BYTES + 1), "image/jpeg")]:
        with pytest.raises(PhotoOcrError):
            ocr.recognize(image, mime)
    assert not calls
