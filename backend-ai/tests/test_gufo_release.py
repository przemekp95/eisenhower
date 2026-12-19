from copy import deepcopy
from hashlib import sha256
import pytest
from app.rag import gufo_profile as gp


def test_artifact_preflight_fails_on_stale_build_or_redirected_traffic(tmp_path, monkeypatch):
  root = tmp_path / gp.GUFO.revision
  (root / gp.QUANT).mkdir(parents=True)
  (root / gp.QUANT / "a.gguf").write_bytes(b"fixture")
  monkeypatch.setattr(gp, "SHARDS", (sha256(b"fixture").hexdigest(),))
  image = "sha256:" + "a" * 64
  head = "b" * 40
  runtime = {"Image": image, "State": {"Running": True},
             "Config": {"Labels": {"org.gufo.engine.revision": gp.ENGINE_REVISION,
                                   "org.gufo.bytes.version": "1.11.1",
                                   "org.opencontainers.image.revision": head}},
             "Path": "/usr/local/bin/gufo-private", "Args": [],
             "NetworkSettings": {"Ports": {"18335/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18336"}]}},
             "Mounts": [{"Source": str(root), "Destination": "/mnt/models", "RW": False}]}
  gp.verify_release(runtime, image, head)
  for path, value in [(("Image",), "other"), (("State", "Running"), False), (("Mounts", 0, "RW"), True),
                      (("NetworkSettings", "Ports", "18335/tcp", 0, "HostIp"), "0.0.0.0"),
                      (("Config", "Labels", "org.gufo.bytes.version"), "1.10.1"),
                      (("Config", "Labels", "org.opencontainers.image.revision"), "c" * 40)]:
    sample = deepcopy(runtime)
    current = sample
    for part in path[:-1]:
      current = current[part]
    current[path[-1]] = value
    with pytest.raises(ValueError):
      gp.verify_release(sample, image, head)
  (root / gp.QUANT / "a.gguf").write_bytes(b"other")
  with pytest.raises(ValueError):
    gp.verify_release(runtime, image, head)
