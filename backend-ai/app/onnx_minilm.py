"""Frozen MiniLM bundle. No model downloads or executable Python serialization."""
from hashlib import file_digest
from pathlib import Path
import shutil
import threading


HYBRID = "local-minilm-hybrid-int8"
FILES = ("encoder.onnx", "tokenizer.json")


def checksums(directory: Path) -> dict[str, str]:
  result = {}
  for name in FILES:
    with (directory / name).open("rb") as stream:
      result[name] = file_digest(stream, "sha256").hexdigest()
  return result


class OnnxMiniLM:
  def __init__(self, directory: Path, expected: dict[str, str] | None = None):
    self.directory = directory
    self.digests = checksums(directory)
    if expected is not None and self.digests != expected:
      raise ValueError("MiniLM encoder or tokenizer checksum mismatch.")
    self._slots = threading.BoundedSemaphore(2)
    self._backend = self._load()

  def copy_to(self, directory: Path) -> None:
    for name in FILES:
      shutil.copyfile(self.directory / name, directory / name)
    if checksums(directory) != self.digests:
      raise ValueError("MiniLM bundle checksum changed during training.")

  def _load(self):
    import onnxruntime as ort
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(str(self.directory / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=128)
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    options.enable_cpu_mem_arena = False
    session = ort.InferenceSession(
      str(self.directory / "encoder.onnx"), options, providers=["CPUExecutionProvider"]
    )
    return tokenizer, session

  def encode(self, texts, **_kwargs):
    import numpy as np

    tokenizer, session = self._backend
    result = []
    for text in texts:
      with self._slots:
        ids = np.asarray([tokenizer.encode(text).ids], dtype=np.int64)
        vector = session.run(None, {"input_ids": ids, "attention_mask": np.ones_like(ids)})[0]
        if vector.shape != (1, 384) or not np.isfinite(vector).all():
          raise ValueError("Invalid MiniLM embedding.")
        result.append(vector[0].tolist())
    return result
