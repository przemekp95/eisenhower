"""Four-class MiniLM + word and character TF-IDF head, stored as JSON."""
from dataclasses import dataclass
from numbers import Integral
from typing import Any


def _integer(value):
  return isinstance(value, Integral) and not isinstance(value, bool)


def _vectorizer(kind, payload=None):
  from sklearn.feature_extraction.text import TfidfVectorizer

  options = {"analyzer": "char_wb", "ngram_range": (3, 5)} if kind == "char" else {}
  if payload is None:
    return TfidfVectorizer(**options)
  terms = payload["terms"]
  if not isinstance(terms, list) or not terms or not all(isinstance(t, str) and t for t in terms):
    raise ValueError("Invalid vocabulary.")
  if len(set(terms)) != len(terms):
    raise ValueError("Repeated terms in vocabulary.")
  vectorizer = TfidfVectorizer(vocabulary=terms, **options)
  vectorizer.idf_ = _array(payload["idf"], (len(terms),))
  if (vectorizer.idf_ < 1).any():
    raise ValueError("Invalid IDF weights.")
  return vectorizer


def _array(values, shape):
  import numpy as np

  array = np.asarray(values)
  if array.shape != shape or array.dtype.kind not in "iuf" or not np.isfinite(array).all():
    raise ValueError(f"Expected finite numbers with shape {shape}.")
  return array.astype(float, copy=False)


def _lexicon(vectorizer):
  return {"terms": vectorizer.get_feature_names_out().tolist(), "idf": vectorizer.idf_.tolist()}


def _features(texts, vectors, dimension, word, char):
  from scipy.sparse import hstack

  dense = _array(vectors, (len(texts), dimension))
  return hstack([dense, word.transform(texts), char.transform(texts)], format="csr")


@dataclass(frozen=True)
class HybridHead:
  embedding_dim: int
  word: Any
  char: Any
  coefficients: Any
  intercept: Any

  @classmethod
  def fit(cls, texts, vectors, labels):
    from sklearn.linear_model import LogisticRegression

    if len(labels) != len(texts) or not all(map(_integer, labels)) or set(labels) != {0, 1, 2, 3}:
      raise ValueError("Training requires aligned labels and all four quadrants.")
    if len(vectors) == 0 or len(vectors[0]) == 0:
      raise ValueError("Missing training embeddings.")
    dimension = len(vectors[0])
    word = _vectorizer("word").fit(texts)
    char = _vectorizer("char").fit(texts)
    model = LogisticRegression().fit(_features(texts, vectors, dimension, word, char), labels)
    return cls(dimension, word, char, model.coef_, model.intercept_)

  @classmethod
  def fit_calibrated(cls, texts, vectors, labels, folds):
    """Fit the temperature from held-out predictions, then refit one portable head."""
    from .evaluation import fit_temperature

    logits, held_out = [], []
    for train, test in folds:
      fold = cls.fit([texts[i] for i in train], [vectors[i] for i in train], [labels[i] for i in train])
      logits.extend(fold.logits([texts[i] for i in test], [vectors[i] for i in test]))
      held_out.extend(labels[i] for i in test)
    return cls.fit(texts, vectors, labels), fit_temperature(logits, held_out)

  def logits(self, texts, vectors) -> list[list[float]]:
    if len(texts) == len(vectors) == 0:
      return []
    matrix = _features(texts, vectors, self.embedding_dim, self.word, self.char)
    return (matrix @ self.coefficients.T + self.intercept).tolist()

  def to_dict(self) -> dict[str, Any]:
    return {
      "version": 1,
      "classes": [0, 1, 2, 3],
      "embedding_dim": self.embedding_dim,
      "word": _lexicon(self.word),
      "char": _lexicon(self.char),
      "coefficients": self.coefficients.tolist(),
      "intercept": self.intercept.tolist(),
    }

  @classmethod
  def from_dict(cls, payload):
    try:
      if not _integer(payload["version"]) or payload["version"] != 1:
        raise ValueError("Incompatible classifier version.")
      if payload["classes"] != [0, 1, 2, 3] or not all(map(_integer, payload["classes"])):
        raise ValueError("Incompatible classifier contract.")
      dimension = payload["embedding_dim"]
      if not _integer(dimension) or dimension < 1:
        raise ValueError("Invalid embedding dimension.")
      word = _vectorizer("word", payload["word"])
      char = _vectorizer("char", payload["char"])
      width = dimension + len(word.idf_) + len(char.idf_)
      return cls(dimension, word, char, _array(payload["coefficients"], (4, width)),
                 _array(payload["intercept"], (4,)))
    except (KeyError, TypeError, OverflowError) as issue:
      raise ValueError("Malformed hybrid classifier artifact.") from issue
