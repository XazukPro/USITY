"""GigaChat photo transcription; uploaded source is deleted after recognition."""

import json
import logging
import os
import re
import uuid
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from app.agents.providers import GigaChatProvider, ModelProviderError, ProviderHttpError
from app.photo_ocr import MAX_OCR_CHARS, MAX_PHOTO_BYTES, PhotoOcrError
from app.yandex_ocr import OcrRemoteError

LOG = logging.getLogger(__name__)
FILES_URL = 'https://api.giga.chat/v1/files'
MAX_RESPONSE = 2_000_000
PROMPT = (
    'Распознай рукописный текст на фотографии дословно. Сохрани числа, '
    'сокращения и фамилии. Не додумывай неразборчивое, отмечай сомнительное. '
    'Выведи только прочитанный текст.'
)


class GigaChatVisionOcr:
    provider_name = "gigachat"

    def __init__(self, provider, *, opener=urlopen):
        self.provider = provider
        self._opener = opener
        self.model = provider.model

    def _post(self, url, data, content_type):
        try:
            token = self.provider._token()
        except ProviderHttpError as exc:
            raise OcrRemoteError(exc.status in (408, 429) or 500 <= exc.status <= 599) from None
        except ModelProviderError:
            raise OcrRemoteError(True) from None
        request = Request(url, data=data, method='POST', headers={
            'Authorization': 'Bearer ' + token,
            'Content-Type': content_type,
            'Accept': 'application/json',
        })
        try:
            with self._opener(request, timeout=self.provider.timeout, context=self.provider.context) as response:
                payload = response.read(MAX_RESPONSE + 1)
        except HTTPError as exc:
            raise OcrRemoteError(exc.code in (408, 429) or 500 <= exc.code <= 599) from None
        except (URLError, TimeoutError, OSError):
            raise OcrRemoteError(True) from None
        if len(payload) > MAX_RESPONSE:
            raise OcrRemoteError(False)
        try:
            result = json.loads(payload)
        except (ValueError, TypeError):
            raise OcrRemoteError(False) from None
        if not isinstance(result, dict):
            raise OcrRemoteError(False)
        return result

    def recognize(self, image, mime_type):
        if not isinstance(image, bytes) or not 0 < len(image) <= MAX_PHOTO_BYTES or mime_type != 'image/jpeg':
            raise PhotoOcrError('unsupported image')
        boundary = 'usity' + uuid.uuid4().hex
        data = (f'--{boundary}\r\nContent-Disposition: form-data; name="purpose"\r\n\r\ngeneral\r\n'
                f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="photo.jpg"\r\n'
                'Content-Type: image/jpeg\r\n\r\n').encode() + image + f'\r\n--{boundary}--\r\n'.encode()
        uploaded = self._post(FILES_URL, data, 'multipart/form-data; boundary=' + boundary)
        file_id = uploaded.get('id')
        if not isinstance(file_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', file_id):
            raise OcrRemoteError(False)
        try:
            body = json.dumps({'model': self.model, 'messages': [
                {'role': 'user', 'content': PROMPT, 'attachments': [file_id]}
            ], 'temperature': 0.1}, ensure_ascii=False).encode()
            result = self._post(self.provider.CHAT_URL, body, 'application/json')
            try:
                text = result['choices'][0]['message']['content']
            except (TypeError, KeyError, IndexError):
                raise OcrRemoteError(False) from None
            if not isinstance(text, str) or not text.strip() or len(text) > MAX_OCR_CHARS:
                raise OcrRemoteError(False)
            return text
        finally:
            try:
                self._post(f'{FILES_URL}/{file_id}/delete', b'', 'application/json')
            except (OcrRemoteError, ModelProviderError):
                LOG.error('GigaChat photo cleanup failed for file %s', file_id)


class ComparedText(str):
    def __new__(cls, primary, alternative):
        value = super().__new__(cls, primary)
        value.alternative = alternative
        return value


class DualPhotoOcr:
    def __init__(self, primary, secondary):
        self.primary = primary
        self.secondary = secondary
        self.model = primary.model
        self.alternative_model = secondary.model

    def recognize(self, image, mime_type):
        primary = self.primary.recognize(image, mime_type)
        try:
            alternative = self.secondary.recognize(image, mime_type)
        except (OcrRemoteError, ModelProviderError):
            LOG.warning('GigaChat photo transcription unavailable')
            alternative = None
        return ComparedText(primary, alternative)


def create_photo_ocr():
    provider = GigaChatProvider(
        os.environ["GIGACHAT_CREDENTIALS"],
        model=os.getenv("GIGACHAT_VISION_MODEL", "GigaChat-2-Pro"),
        ca_bundle_file=os.getenv("GIGACHAT_CA_BUNDLE_FILE"),
        timeout=60,
    )
    return GigaChatVisionOcr(provider)
