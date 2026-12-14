import json
from io import BytesIO
from unittest.mock import Mock

import pytest

from app.gigachat_vision import GigaChatVisionOcr
from app.photo_ocr import PhotoOcrError
from app.yandex_ocr import OcrRemoteError


def response(data):
    return BytesIO(json.dumps(data).encode())


def test_upload_recognize_and_delete():
    provider = Mock(model='GigaChat-2-Pro', context=None, timeout=30)
    provider._token.return_value = 'secret-token'
    provider.CHAT_URL = 'https://api.giga.chat/v1/chat/completions'
    calls = []
    def opener(request, **kwargs):
        calls.append(request)
        if request.full_url.endswith('/files'):
            return response({'id': 'file-123'})
        if request.full_url.endswith('/chat/completions'):
            payload = json.loads(request.data)
            assert payload['messages'][0]['attachments'] == ['file-123']
            return response({'choices': [{'message': {'content': 'Рукописный текст'}}]})
        assert request.full_url.endswith('/files/file-123/delete')
        return response({'deleted': True})
    vision = GigaChatVisionOcr(provider, opener=opener)
    assert vision.recognize(b'jpeg', 'image/jpeg') == 'Рукописный текст'
    assert len(calls) == 3


def test_delete_file_if_chat_fails():
    provider = Mock(model='GigaChat-2-Pro', context=None, timeout=30)
    provider._token.return_value = 'secret-token'
    provider.CHAT_URL = 'https://api.giga.chat/v1/chat/completions'
    calls = []
    def opener(request, **kwargs):
        calls.append(request.full_url)
        if request.full_url.endswith('/files'):
            return response({'id': 'file-123'})
        if request.full_url.endswith('/chat/completions'):
            raise TimeoutError()
        return response({'deleted': True})
    with pytest.raises(OcrRemoteError):
        GigaChatVisionOcr(provider, opener=opener).recognize(b'jpeg', 'image/jpeg')
    assert calls[-1].endswith('/files/file-123/delete')


def test_reject_unsupported_image():
    with pytest.raises(PhotoOcrError):
        GigaChatVisionOcr(Mock()).recognize(b'', 'image/png')


def test_dual_recognition_preserves_independent_results():
    from app.gigachat_vision import DualPhotoOcr
    yandex = Mock(model='page')
    yandex.recognize.return_value = 'ДЗ 640–750'
    giga = Mock(model='GigaChat-2-Pro')
    giga.recognize.return_value = 'ДЗ 640–230'
    result = DualPhotoOcr(yandex, giga).recognize(b'jpeg', 'image/jpeg')
    assert result == 'ДЗ 640–750'
    assert result.alternative == 'ДЗ 640–230'


def test_secondary_failure_preserves_yandex_result():
    from app.gigachat_vision import DualPhotoOcr
    yandex = Mock(model='page')
    yandex.recognize.return_value = 'ДЗ 640–750'
    giga = Mock(model='GigaChat-2-Pro')
    giga.recognize.side_effect = OcrRemoteError(True)
    result = DualPhotoOcr(yandex, giga).recognize(b'jpeg', 'image/jpeg')
    assert result == 'ДЗ 640–750'
    assert result.alternative is None


def test_secondary_auth_error_does_not_block_primary():
    from app.agents.providers import ModelProviderError
    from app.gigachat_vision import DualPhotoOcr
    yandex = Mock(model='page')
    yandex.recognize.return_value = 'ДЗ 640–750'
    giga = Mock(model='GigaChat-2-Pro')
    giga.recognize.side_effect = ModelProviderError('unavailable')
    result = DualPhotoOcr(yandex, giga).recognize(b'jpeg', 'image/jpeg')
    assert result == 'ДЗ 640–750'
    assert result.alternative is None


def test_auth_failure_is_a_retryable_ocr_error():
    from app.agents.providers import ModelProviderError
    provider = Mock(model='GigaChat-2-Pro', context=None, timeout=30)
    provider._token.side_effect = ModelProviderError('unavailable')
    with pytest.raises(OcrRemoteError) as error:
        GigaChatVisionOcr(provider).recognize(b'jpeg', 'image/jpeg')
    assert error.value.retryable


def test_bot_selects_only_gigachat_without_yandex_credentials(monkeypatch):
    from app.gigachat_vision import create_photo_ocr
    monkeypatch.delenv('YANDEX_API_KEY', raising=False)
    monkeypatch.delenv('YANDEX_FOLDER_ID', raising=False)
    monkeypatch.setenv('GIGACHAT_CREDENTIALS', 'fake')
    monkeypatch.setenv('GIGACHAT_VISION_MODEL', 'GigaChat-2-Pro')
    ocr = create_photo_ocr()
    assert isinstance(ocr, GigaChatVisionOcr)
    assert ocr.provider_name == 'gigachat'
    assert ocr.model == 'GigaChat-2-Pro'
