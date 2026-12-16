"""Mongo command budgets for the two retrieval paths, using the CI test store."""
import os
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pymongo import MongoClient, monitoring

from app.auth import AuthPrincipal
from app.config import Settings
from app.http.factory import create_app
from app.rag.application import RagAnalysisService
from app.rag.canonical import CanonicalRetriever
from app.rag.hybrid import CanonicalBm25Retriever, HybridRetriever
from app.rag.llamaindex_engine import LlamaIndexChunkingEngine
from app.rag.models import AccessScope, RetrievalQuery, SourceDocument
from app.rag.mongo_document_store import MongoCanonicalDocumentStore


class Commands(monitoring.CommandListener):
  def __init__(self):
    self.reads = []

  def started(self, event):
    if event.command_name in {"find", "getMore", "aggregate"}:
      self.reads.append(event.command_name)

  def succeeded(self, event):
    pass

  def failed(self, event):
    pass


@pytest.mark.skipif(not os.getenv("RAG_TEST_MONGO_URI"), reason="requires isolated MongoDB")
@pytest.mark.parametrize("standalone", [False, True])
def test_one_mongo_read_per_retriever_for_small_and_large_scopes(tmp_path, standalone):
  commands = Commands()
  db_name = f"rag_budget_{uuid4().hex}"
  with MongoClient(os.environ["RAG_TEST_MONGO_URI"], event_listeners=[commands]) as client:
    try:
      store = MongoCanonicalDocumentStore(client[db_name].documents)
      engine = LlamaIndexChunkingEngine(chunk_size=64, chunk_overlap=4, pipeline_version="test")
      lexical = CanonicalBm25Retriever(store, embedding_version="test", chunking_engine=engine)
      query = RetrievalQuery(
        text="review REF-123", scope=AccessScope(tenant_id="t", user_id="u", project_ids=["p"]),
        project_id="p", limit=20, score_threshold=-1,
      )

      class Projection:
        def retrieve(self, _query):
          return projected

      dense = CanonicalRetriever(
        Projection(), store, embedding_version="test", chunking_engine=engine, require_identifiers=standalone,
      )
      source = SourceDocument(
        document_id="pending", tenant_id="t", project_id="p", source_type="note",
        source_uri="note://test", title="Review", text="review REF-123", content_version="1",
        acl_subjects=["user:u"],
      )
      store.stage(source)
      for change in ({"tenant_id": "foreign"}, {"project_id": "other"}, {"acl_subjects": ["user:x"]}):
        hidden = source.model_copy(update={"document_id": next(iter(change)), **change})
        store.stage(hidden)
        assert store.mark_projected(hidden)

      class Reader:
        def verify(self, token):
          assert token == "reader"
          return AuthPrincipal("t", "u", project_ids=["p"], scopes=["knowledge:read"])

      retriever = dense if standalone else HybridRetriever(dense, lexical)
      service = RagAnalysisService(retriever, None, None, score_threshold=-1)
      app = create_app(
        settings=Settings(training_data_path=tmp_path / "training.json", model_cache_dir=tmp_path / "models"),
        ai_service=object(), token_verifier=Reader(),
        rag_service=service,
      )
      count = 0
      for size in (3, 120):
        for number in range(count, size):
          document = source.model_copy(update={"document_id": str(number)})
          store.stage(document)
          assert store.mark_projected(document)
        count = size
        commands.reads.clear()
        projected = lexical.retrieve(query)
        assert len(projected) == min(size, query.limit)
        assert {hit.document_id for hit in projected} <= {str(n) for n in range(size)}
        assert commands.reads == ["find"]
        commands.reads.clear()
        assert dense.retrieve(query) == projected
        assert commands.reads == ["find"]
        commands.reads.clear()
        with TestClient(app) as http:
          response = http.post(
            "/v2/knowledge/search", headers={"Authorization": "Bearer reader"},
            json={"query": query.text, "project_id": "p", "limit": query.limit},
          )
        assert response.status_code == 200
        citations = response.json()["citations"]
        assert len(citations) == min(size, query.limit)
        assert {item["document_id"] for item in citations} == {hit.document_id for hit in projected}
        assert commands.reads == (["find"] if standalone else ["find", "find"])
        reviewer = Mock()
        reviewer.review.return_value = '{"evidence":[{"source":1,"quote":"review REF-123"}]}'
        # The sufficiency and position gates accept only a literal True verdict.
        reviewer.sufficiency_check.return_value = True
        reviewer.supports.return_value = True
        service.knowledge_reviewer = reviewer
        commands.reads.clear()
        with TestClient(app) as http:
          reviewed = http.post(
            "/v2/knowledge/search", headers={"Authorization": "Bearer reader"},
            json={"query": query.text, "project_id": "p", "limit": query.limit},
          )
        assert reviewed.status_code == 200
        assert reviewed.json()["citations"] == citations[:1]
        reviewer.review.assert_called_once_with(query.text, (source.text,) * len(citations))
        assert commands.reads == (["find"] if standalone else ["find", "find"])
        service.knowledge_reviewer = None
        if standalone:
          commands.reads.clear()
          with TestClient(app) as http:
            absent = http.post(
              "/v2/knowledge/search", headers={"Authorization": "Bearer reader"},
              json={"query": "review REF-1234", "project_id": "p", "limit": query.limit},
            )
          assert absent.status_code == 200 and absent.json()["citations"] == []
          assert commands.reads == []
    finally:
      client.drop_database(db_name)
