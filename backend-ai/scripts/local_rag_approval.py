"""Use the private host owner's activation receipt for the local RAG pointer only."""
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import pwd
import re
import stat

from app.ops.private_rag_activation import PrivateRagActivationReceipt
from app.ops.promotion import PromotionBlocked


def runtime_root():
  return Path(pwd.getpwuid(os.getuid()).pw_dir) / ".local/share/eisenhower/private-runtime"


def activation_decision(*, pointer_root, release_sha, candidate_id, phase, report, now=None):
  root = runtime_root()
  directory = root / "approvals"
  target = root / ".runtime/promotion"
  if (phase not in {"retrieval", "generation", "response"}
      or not re.fullmatch("[a-f0-9]{40}", release_sha or "")
      or pointer_root.resolve() != target or directory.resolve() != directory):
    raise PromotionBlocked("invalid local activation target")
  for folder in (root, directory):
    info = folder.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o022:
      raise PromotionBlocked("insecure local activation directory")
  path = directory / f"{release_sha}.json"
  if path.is_symlink() or not path.is_file():
    raise PromotionBlocked("missing private activation receipt")
  with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
    info = os.fstat(stream.fileno())
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
      raise PromotionBlocked("insecure private activation receipt")
    raw = stream.read()
  receipt = PrivateRagActivationReceipt.model_validate_json(raw)
  now = now or datetime.now(UTC)
  expected = receipt.ragops_report_sha256 if phase == "retrieval" else receipt.answer_report_sha256
  if (receipt.source_git_sha != release_sha or receipt.project_ids != ("eisenhower",)
      or not receipt.approved_at.tzinfo or not receipt.valid_until.tzinfo
      or not receipt.approved_at <= now < receipt.valid_until <= receipt.approved_at + timedelta(days=30)
      or sha256(report).hexdigest() != expected):
    raise PromotionBlocked("stale or mismatched local activation evidence")
  quality = json.loads(report)
  if (quality.get("git_sha") != release_sha or quality.get("current_candidate_id") != candidate_id
      or quality.get("status") != "green"):
    raise PromotionBlocked("local activation report mismatch")
  return {
    "approval_source": "owner_out_of_band", "decision": "approved",
    "approved_by": receipt.approved_by, "approved_at": receipt.approved_at.isoformat(),
    "valid_until": receipt.valid_until.isoformat(), "candidate_id": candidate_id,
    "phase": phase, "activation_sha256": sha256(raw).hexdigest(), "release_sha": release_sha,
    "verification": "local_owner_file",
  }
