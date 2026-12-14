"""Mongo command budgets for the two retrieval paths, using the CI test store."""
import os
from uuid import uuid4

import pytest
from pymongo import MongoClient, monitoring

from app.rag.canonical import CanonicalRetriever
from app.rag.hybrid import CanonicalBm25Retriever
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
def test_one_mongo_read_per_retriever_for_small_and_large_scopes():
  commands = Commands()
  db_name = f"rag_budget_{uuid4().hex}"
  with MongoClient(os.environ["RAG_TEST_MONGO_URI"], event_listeners=[commands]) as client:
    try:
      store = MongoCanonicalDocumentStore(client[db_name].documents)
      engine = LlamaIndexChunkingEngine(chunk_size=64, chunk_overlap=4, pipeline_version="test")
      lexical = CanonicalBm25Retriever(store, embedding_version="test", chunking_engine=engine)
      query = RetrievalQuery(
        text="review", scope=AccessScope(tenant_id="t", user_id="u", project_ids=["p"]),
        project_id="p", limit=20, score_threshold=-1,
      )

      class Projection:
        def retrieve(self, _query):
          return projected

      dense = CanonicalRetriever(
        Projection(), store, embedding_version="test", chunking_engine=engine,
      )
      source = SourceDocument(
        document_id="pending", tenant_id="t", project_id="p", source_type="note",
        source_uri="note://test", title="Review", text="review", content_version="1",
        acl_subjects=["user:u"],
      )
      store.stage(source)
      for change in ({"tenant_id": "foreign"}, {"project_id": "other"}, {"acl_subjects": ["user:x"]}):
        hidden = source.model_copy(update={"document_id": next(iter(change)), **change})
        store.stage(hidden)
        assert store.mark_projected(hidden)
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
    finally:
      client.drop_database(db_name)
