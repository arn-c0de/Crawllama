"""Load the verified all-MiniLM-L6-v2 tokenizer and ONNX model lazily."""
import hashlib
import tarfile
from io import BytesIO
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING

from filelock import FileLock

from utils.http_response import NoRedirectSession, read_response_body
from utils.private_files import open_private_regular, write_private_bytes

if TYPE_CHECKING:
    from onnxruntime import InferenceSession
    from tokenizers import Tokenizer

_MODEL = "all-MiniLM-L6-v2"
_URL = f"https://chroma-onnx-models.s3.amazonaws.com/{_MODEL}/onnx.tar.gz"
_ARCHIVE_SHA256 = "913d7300ceae3b2dbc2c50d1de4baacab4be7b9380491c27fab7418616a16ec3"
_ARCHIVE_BYTES = 83178821
# Digests of the two files in the verified upstream archive.
_FILES = {
    "tokenizer.json": (711661, "da0e79933b9ed51798a3ae27893d3c5fa4a201126cef75586296df9b4d2c62a0"),
    "model.onnx": (90387606, "4f148ba8ae9c2c7fbee4af2b132db8d06c6a6545b47fc83bbb98c3d22b8393e6"),
}


def _verify(data: bytes, size: int, digest: str) -> bytes:
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("MiniLM model file failed integrity verification")
    return data


def _load_files(directory: Path) -> tuple[bytes, bytes]:
    files = []
    for name, (size, digest) in _FILES.items():
        with open(directory / name, "rb", opener=open_private_regular) as source:
            files.append(_verify(source.read(size + 1), size, digest))
    return files[0], files[1]


def _model_files(directory: Path) -> tuple[bytes, bytes]:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with FileLock(directory / "download.lock", mode=0o600, timeout=180):
        for candidate in (directory, Path.home() / ".cache" / "chroma" / "onnx_models" / _MODEL / "onnx"):
            try:
                return _load_files(candidate)
            except (OSError, ValueError):
                continue

        with NoRedirectSession() as session, session.get(
            _URL, allow_redirects=False, stream=True, timeout=(10, 30)
        ) as response:
            response.raise_for_status()
            if response.status_code != 200:
                raise ValueError("Unexpected MiniLM model download response")
            data = read_response_body(response, _ARCHIVE_BYTES, ValueError("MiniLM archive exceeds size limit"))
        _verify(data, _ARCHIVE_BYTES, _ARCHIVE_SHA256)
        with tarfile.open(fileobj=BytesIO(data), mode="r:gz") as archive:
            for name, (size, digest) in _FILES.items():
                member = archive.getmember(f"onnx/{name}")
                if not member.isfile() or member.size != size:
                    raise ValueError("Unexpected MiniLM archive member")
                extracted = archive.extractfile(member)
                if extracted is None:
                    raise ValueError("Unexpected MiniLM archive member")
                with extracted as source:
                    write_private_bytes(directory / name, _verify(source.read(size + 1), size, digest))
        return _load_files(directory)


class MiniLMEncoder:
    """Encode text locally with the same model and pooling used by the legacy index."""

    name = _MODEL

    def __init__(self, directory: Path):
        self.directory = directory
        self._lock = Lock()
        self._model: tuple[Tokenizer, InferenceSession] | None = None

    def _load(self):
        with self._lock:
            if self._model is None:
                import onnxruntime
                from tokenizers import Tokenizer

                tokenizer_data, model_data = _model_files(self.directory)
                tokenizer = Tokenizer.from_str(tokenizer_data.decode("utf-8"))
                tokenizer.enable_truncation(max_length=256)
                # Pad to the longest text of a batch. The mask hides padding, so a fixed
                # length gives the same vectors, but takes ten times as long for a query.
                tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")
                options = onnxruntime.SessionOptions()
                options.intra_op_num_threads = 2
                session = onnxruntime.InferenceSession(
                    model_data, sess_options=options, providers=["CPUExecutionProvider"]
                )
                self._model = tokenizer, session
            return self._model

    def fits(self, text: str) -> bool:
        """False if the model would not read *text* to its end."""
        tokenizer, _ = self._load()
        return not tokenizer.encode(text).overflowing

    def __call__(self, texts: list[str]):
        import numpy as np

        tokenizer, session = self._load()
        vectors = []
        for start in range(0, len(texts), 32):
            encoded = tokenizer.encode_batch(texts[start:start + 32])
            ids = np.asarray([item.ids for item in encoded], dtype=np.int64)
            mask = np.asarray([item.attention_mask for item in encoded], dtype=np.int64)
            output, *_ = session.run(None, {
                "input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids),
            })
            pooled = (output * mask[..., None]).sum(axis=1) / mask.sum(axis=1, keepdims=True).clip(min=1)
            vectors.extend(pooled)
        return vectors
