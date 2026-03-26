"""
ChromaDB vector store wrapper.

A single persistent collection named "transactions" stores one document per
fully-assigned transaction (merchant AND category both present).

Document format
---------------
id        : str(transaction_id)
document  : natural-language sentence built by embeddings.build_transaction_sentence()
metadata  : {
    "transaction_id": int,
    "date": "YYYY-MM-DD",
    "amount": float,
    "merchant": str,
    "category": str,
    "account": str,
}
"""

from __future__ import annotations

import chromadb
from chromadb.config import Settings

_CHROMA_PATH = "./chroma"
_COLLECTION  = "transactions"

_client: chromadb.PersistentClient | None = None
_collection = None


def _get_client() -> chromadb.PersistentClient:
    global _client
    if _client is None:
        _client = chromadb.PersistentClient(
            path=_CHROMA_PATH,
            settings=Settings(anonymized_telemetry=False),
        )
    return _client


def get_collection():
    """Return (creating if needed) the transactions ChromaDB collection."""
    global _collection
    if _collection is None:
        _collection = _get_client().get_or_create_collection(
            name=_COLLECTION,
            metadata={"hnsw:space": "cosine"},
        )
    return _collection


def upsert_transaction(
    transaction_id: int,
    sentence: str,
    embedding: list[float],
    metadata: dict,
) -> None:
    """Insert or update one transaction embedding."""
    get_collection().upsert(
        ids=[str(transaction_id)],
        documents=[sentence],
        embeddings=[embedding],
        metadatas=[metadata],
    )


def delete_transaction(transaction_id: int) -> None:
    """Remove a transaction from the vector store (e.g. after re-categorisation)."""
    get_collection().delete(ids=[str(transaction_id)])


def query(
    query_embedding: list[float],
    n_results: int = 10,
    where: dict | None = None,
) -> list[dict]:
    """
    Semantic search.

    Returns a list of result dicts:
    {
        "transaction_id": int,
        "distance": float,   # 0 = identical, 2 = opposite (cosine)
        "sentence": str,
        "metadata": dict,
    }
    """
    kwargs: dict = {"query_embeddings": [query_embedding], "n_results": n_results}
    if where:
        kwargs["where"] = where

    result = get_collection().query(**kwargs)
    if not result or not result["ids"]:
        return []

    ids        = result["ids"][0]
    distances  = result["distances"][0]
    documents  = result["documents"][0]
    metadatas  = result["metadatas"][0]

    return [
        {
            "transaction_id": int(ids[i]),
            "distance":       distances[i],
            "sentence":       documents[i],
            "metadata":       metadatas[i],
        }
        for i in range(len(ids))
    ]


def collection_count() -> int:
    """Return number of documents currently in the collection."""
    return get_collection().count()
