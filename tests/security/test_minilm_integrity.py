"""The embedding model is only loaded from files that match the pinned digests."""
import hashlib
import io
import tarfile
from pathlib import Path

import pytest

from tools import minilm

TOKENIZER = b'{"tokenizer": true}'
MODEL = b"onnx-model-bytes" * 8


def _archive(files, *, symlink=None):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, data in files.items():
            member = tarfile.TarInfo(f"onnx/{name}")
            if name == symlink:
                member.type, member.linkname = tarfile.SYMTYPE, "/etc/passwd"
                archive.addfile(member)
            else:
                member.size = len(data)
                archive.addfile(member, io.BytesIO(data))
    return buffer.getvalue()


def _pin(monkeypatch, archive):
    monkeypatch.setattr(minilm, "_ARCHIVE_BYTES", len(archive))
    monkeypatch.setattr(minilm, "_ARCHIVE_SHA256", hashlib.sha256(archive).hexdigest())


@pytest.fixture
def download(tmp_path, monkeypatch):
    """Pin small stand-in files; returns a knob object for the fake download."""
    good = _archive({"tokenizer.json": TOKENIZER, "model.onnx": MODEL})
    monkeypatch.setattr(minilm, "_FILES", {
        "tokenizer.json": (len(TOKENIZER), hashlib.sha256(TOKENIZER).hexdigest()),
        "model.onnx": (len(MODEL), hashlib.sha256(MODEL).hexdigest()),
    })
    _pin(monkeypatch, good)
    home = tmp_path / "home"
    monkeypatch.setattr(minilm.Path, "home", classmethod(lambda cls: home))

    class Knobs:
        body, status, requests = good, 200, []
        cache = home / ".cache" / "chroma" / "onnx_models" / minilm._MODEL / "onnx"

    class Response:
        status_code = property(lambda self: Knobs.status)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def raise_for_status(self):
            if Knobs.status >= 400:
                raise OSError(f"HTTP {Knobs.status}")

        def iter_content(self, chunk_size):
            yield from (Knobs.body[i:i + 64] for i in range(0, len(Knobs.body), 64))

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def get(self, url, **options):
            Knobs.requests.append((url, options))
            return Response()

    monkeypatch.setattr(minilm, "NoRedirectSession", Session)
    return Knobs


def _store(directory: Path, tokenizer=TOKENIZER, model=MODEL):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "tokenizer.json").write_bytes(tokenizer)
    (directory / "model.onnx").write_bytes(model)


def test_verified_local_files_are_used_without_a_download(download, tmp_path):
    _store(tmp_path / "model")
    assert minilm._model_files(tmp_path / "model") == (TOKENIZER, MODEL)
    assert download.requests == []


def test_verified_files_of_an_existing_chroma_installation_are_reused(download, tmp_path):
    _store(download.cache)
    assert minilm._model_files(tmp_path / "model") == (TOKENIZER, MODEL)
    assert download.requests == []


@pytest.mark.parametrize("tampered", [
    MODEL[:-1] + b"X",        # same size, other content
    MODEL + b"appended",      # valid prefix with a payload behind it
    b"",
], ids=["changed byte", "appended payload", "empty file"])
def test_tampered_local_model_is_replaced_by_a_verified_download(download, tmp_path, tampered):
    directory = tmp_path / "model"
    _store(directory, model=tampered)
    _store(download.cache, model=tampered)

    assert minilm._model_files(directory) == (TOKENIZER, MODEL)
    assert (directory / "model.onnx").read_bytes() == MODEL
    (url, options), = download.requests
    assert url.startswith("https://") and options["allow_redirects"] is False


def test_symlinked_model_file_is_not_followed(download, tmp_path):
    directory = tmp_path / "model"
    _store(tmp_path / "elsewhere")
    directory.mkdir()
    for name in ("tokenizer.json", "model.onnx"):
        (directory / name).symlink_to(tmp_path / "elsewhere" / name)
    download.status = 503
    with pytest.raises(OSError, match="HTTP 503"):  # the links were not accepted, so a download was tried
        minilm._model_files(directory)


@pytest.mark.parametrize("damage", ["flipped byte", "error page", "empty reply"])
def test_download_with_a_wrong_digest_is_rejected_and_nothing_is_stored(download, tmp_path, damage):
    good = download.body
    download.body = {
        "flipped byte": good[:-9] + bytes([good[-9] ^ 1]) + good[-8:],
        "error page": b"<html>Access denied</html>",
        "empty reply": b"",
    }[damage]
    directory = tmp_path / "model"
    with pytest.raises(ValueError, match="integrity verification"):
        minilm._model_files(directory)
    assert not (directory / "model.onnx").exists() and not (directory / "tokenizer.json").exists()


def test_oversized_download_is_aborted(download, tmp_path):
    download.body = download.body + b"\0" * 4096
    with pytest.raises(ValueError, match="exceeds size limit"):
        minilm._model_files(tmp_path / "model")


@pytest.mark.parametrize("status", [204, 206, 302])
def test_unexpected_download_status_is_rejected(download, tmp_path, status):
    download.status = status
    with pytest.raises(ValueError, match="Unexpected MiniLM model download response"):
        minilm._model_files(tmp_path / "model")
    assert not (tmp_path / "model" / "model.onnx").exists()


def test_archive_member_that_is_not_a_regular_file_is_rejected(download, tmp_path, monkeypatch):
    body = _archive({"tokenizer.json": TOKENIZER, "model.onnx": MODEL}, symlink="model.onnx")
    _pin(monkeypatch, body)  # even an archive with the pinned digest is checked member by member
    download.body = body
    with pytest.raises(ValueError, match="Unexpected MiniLM archive member"):
        minilm._model_files(tmp_path / "model")
    assert not (tmp_path / "model" / "model.onnx").exists()


def test_archive_member_with_other_content_is_rejected(download, tmp_path, monkeypatch):
    body = _archive({"tokenizer.json": TOKENIZER, "model.onnx": MODEL[:-1] + b"X"})
    _pin(monkeypatch, body)
    download.body = body
    with pytest.raises(ValueError, match="integrity verification"):
        minilm._model_files(tmp_path / "model")
    assert not (tmp_path / "model" / "model.onnx").exists()
