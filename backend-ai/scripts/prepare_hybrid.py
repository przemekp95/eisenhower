"""Build a new offline classifier generation. This command never approves a pointer."""
import argparse
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from app.config import load_settings
from app.evaluation import evaluation_governance_issues, load_evaluation_dataset
from app.local_model import LocalMiniLMClassifier, clean_training_records, context_supplement
from app.onnx_minilm import OnnxMiniLM
from scripts.compare_classifiers import merge_training


def export_encoder(settings, directory):
  import torch
  from onnxruntime.quantization import QuantType, quantize_dynamic
  from sentence_transformers import SentenceTransformer

  class NormalizedEncoder(torch.nn.Module):
    def __init__(self):
      super().__init__()
      self.encoder = SentenceTransformer(
        settings.local_model_name, revision=settings.local_model_revision,
        device="cpu", local_files_only=True,
      ).eval()

    def forward(self, input_ids, attention_mask):
      features = self.encoder({"input_ids": input_ids, "attention_mask": attention_mask})
      return torch.nn.functional.normalize(features["sentence_embedding"], dim=1)

  model = NormalizedEncoder().eval()
  if model.encoder.max_seq_length != 128:
    raise ValueError("Unexpected MiniLM token limit.")
  model.encoder.tokenizer.backend_tokenizer.save(str(directory / "tokenizer.json"))
  tokens = model.encoder.tokenize(["termin", "check the deadline"])
  names = ["input_ids", "attention_mask"]
  path = directory / "fp32.onnx"
  torch.onnx.export(
    model, tuple(tokens[name] for name in names), str(path), dynamo=False, opset_version=18,
    input_names=names, output_names=["vectors"],
    dynamic_axes={name: {0: "batch", 1: "sequence"} for name in names} | {"vectors": {0: "batch"}},
  )
  quantize_dynamic(str(path), str(directory / "encoder.onnx"), weight_type=QuantType.QInt8)


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("output", type=Path)
  parser.add_argument("--training-snapshot", type=Path,
                      help="Complete private PL/EN training JSON in fold order, including any supplements.")
  parser.add_argument("--training-sha256", help="Previously recorded SHA-256 of the entire training snapshot.")
  parser.add_argument("--approved-evaluation", type=Path)
  parser.add_argument("--sha256")
  args = parser.parse_args()
  if args.output.exists():
    parser.error("Output must not exist. Choose a new candidate directory.")
  if (args.training_snapshot is None) != (args.training_sha256 is None):
    parser.error("Provide both the complete training snapshot and its SHA-256.")
  if bool(args.approved_evaluation) != bool(args.sha256):
    parser.error("Provide both the approved evaluation and its independently approved SHA-256.")
  env = {"APP_ENV": "test", "LOCAL_MODEL_ARTIFACT_DIR": str(args.output)}
  if args.approved_evaluation:
    if hashlib.sha256(args.approved_evaluation.read_bytes()).hexdigest() != args.sha256:
      parser.error("Evaluation digest mismatch.")
    env.update(EVALUATION_DATA_PATH=str(args.approved_evaluation), LOCAL_MODEL_EVALUATION_PROFILE="production",
               LOCAL_MODEL_APPROVED_EVALUATION_SHA256=args.sha256)
  settings = load_settings(env)
  if args.training_snapshot is None:
    records = merge_training(
      clean_training_records(json.loads(settings.training_data_path.read_text(encoding="utf-8"))),
      context_supplement(),
    )
  else:
    try:
      raw = args.training_snapshot.read_bytes()
      if hashlib.sha256(raw).hexdigest() != args.training_sha256:
        parser.error("Training digest mismatch.")
      records = merge_training([], json.loads(raw))
    except (OSError, ValueError) as error:
      parser.error(str(error))
  data = load_evaluation_dataset(settings.evaluation_data_path, training_texts=[r["text"] for r in records])
  if evaluation_governance_issues(data, profile=settings.local_model_evaluation_profile):
    parser.error("Independent annotation evidence is required.")
  os.environ["HF_HUB_OFFLINE"] = "1"
  with TemporaryDirectory() as work:
    export_encoder(settings, Path(work))
    model = LocalMiniLMClassifier(settings, encoder=OnnxMiniLM(Path(work)))
    args.output.mkdir(mode=0o700)
    result = model.train(records)
    print(json.dumps(result["quality_gate"], indent=2))


if __name__ == "__main__":
  main()
