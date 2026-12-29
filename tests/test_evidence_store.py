from __future__ import annotations

import unittest

from reporag.agent.evidence_store import EvidenceBudget, EvidenceStore
from reporag.chunking.models import Chunk
from reporag.qa.citations import validate_citations
from reporag.retrieval.models import SearchResult


def _search_result(
    chunk_id: str,
    rank: int,
    *,
    file_path: str = "src/auth.py",
    start_line: int = 1,
    end_line: int = 3,
    content: str = "def auth():\n    return True\n",
) -> SearchResult:
    return SearchResult(
        rank=rank,
        chunk_id=chunk_id,
        score=1.0 / rank,
        repository="ExampleRepo",
        file_path=file_path,
        language="Python",
        chunk_type="function",
        symbol_name="auth",
        parent_symbol=None,
        start_line=start_line,
        end_line=end_line,
        content=content,
    )


def _chunk(
    chunk_id: str,
    *,
    file_path: str = "src/service.py",
    start_line: int = 10,
    end_line: int = 12,
    content: str = "def run():\n    pass\n",
) -> Chunk:
    return Chunk(
        chunk_id=chunk_id,
        repository="ExampleRepo",
        commit_hash="abc123",
        file_path=file_path,
        language="Python",
        chunk_type="function",
        symbol_name="run",
        parent_symbol=None,
        start_line=start_line,
        end_line=end_line,
        part_index=None,
        part_count=1,
        content_hash="hash-" + chunk_id,
        content=content,
        parser_status="parsed",
    )


class EvidenceStoreTests(unittest.TestCase):
    def test_stable_citation_ids_and_deduplication_by_chunk_id(self) -> None:
        store = EvidenceStore()
        first = store.add_chunk(_search_result("c1", 1))
        dup = store.add_chunk(_search_result("c1", 2))
        second = store.add_chunk(
            _chunk("c2", file_path="src/other.py", start_line=1, end_line=2)
        )

        self.assertTrue(first.added)
        self.assertEqual(first.item.source_id, "S1")
        self.assertFalse(dup.added)
        self.assertTrue(dup.deduplicated)
        self.assertEqual(dup.item.source_id, "S1")
        self.assertTrue(second.added)
        self.assertEqual(second.item.source_id, "S2")
        self.assertEqual([item.source_id for item in store.items], ["S1", "S2"])

    def test_contained_and_overlapping_file_spans(self) -> None:
        store = EvidenceStore()
        s1 = store.add_file_span(
            repository="ExampleRepo",
            file_path="src/app.py",
            language="Python",
            start_line=10,
            end_line=15,
            content="l10\nl11\nl12\nl13\nl14\nl15",
        )
        self.assertTrue(s1.added)
        self.assertEqual(s1.item.source_id, "S1")

        # Contained span returns S1 without adding.
        contained = store.add_file_span(
            repository="ExampleRepo",
            file_path="src/app.py",
            language="Python",
            start_line=11,
            end_line=13,
            content="l11\nl12\nl13",
        )
        self.assertFalse(contained.added)
        self.assertTrue(contained.deduplicated)
        self.assertEqual(contained.item.source_id, "S1")

        # Overlapping span extending beyond line 15 trims lines 14-15 and keeps only 16-17.
        extended = store.add_file_span(
            repository="ExampleRepo",
            file_path="src/app.py",
            language="Python",
            start_line=14,
            end_line=17,
            content="l14\nl15\nl16\nl17",
        )
        self.assertTrue(extended.added)
        self.assertEqual(extended.item.source_id, "S2")
        self.assertEqual(extended.item.start_line, 16)
        self.assertEqual(extended.item.end_line, 17)
        self.assertEqual(extended.item.content, "l16\nl17")
        # S1 remains unchanged.
        self.assertEqual(store.get("S1").start_line, 10)
        self.assertEqual(store.get("S1").end_line, 15)

    def test_budget_limits_max_items_and_max_chars(self) -> None:
        item_limited = EvidenceStore(EvidenceBudget(max_items=1, max_total_chars=1000))
        self.assertTrue(item_limited.add_chunk(_search_result("c1", 1)).added)
        overflow = item_limited.add_chunk(
            _search_result("c2", 2, file_path="src/b.py")
        )
        self.assertFalse(overflow.added)
        self.assertTrue(overflow.budget_exceeded)

        char_limited = EvidenceStore(EvidenceBudget(max_items=10, max_total_chars=15))
        too_big = char_limited.add_file_span(
            repository="ExampleRepo",
            file_path="src/big.py",
            language="Python",
            start_line=1,
            end_line=1,
            content="x" * 16,
        )
        self.assertFalse(too_big.added)
        self.assertTrue(too_big.budget_exceeded)

    def test_rejects_absolute_and_traversal_paths(self) -> None:
        store = EvidenceStore()
        with self.assertRaises(ValueError):
            store.add_file_span(
                repository="ExampleRepo",
                file_path="../secret.py",
                language="Python",
                start_line=1,
                end_line=1,
                content="x",
            )
        with self.assertRaises(ValueError):
            store.add_file_span(
                repository="ExampleRepo",
                file_path="/etc/passwd",
                language="Python",
                start_line=1,
                end_line=1,
                content="x",
            )

    def test_deterministic_serialization_and_qa_citation_compatibility(self) -> None:
        store_a = EvidenceStore()
        store_b = EvidenceStore()
        for store in (store_a, store_b):
            store.add_chunk(_search_result("c1", 1))
            store.add_file_span(
                repository="ExampleRepo",
                file_path="src/util.py",
                language="Python",
                start_line=1,
                end_line=2,
                content="def helper():\n    return 1",
            )
        self.assertEqual(store_a.to_json(), store_b.to_json())
        self.assertEqual(store_a.format_context(), store_b.format_context())

        validation = validate_citations(
            "Auth uses [S1] and helper [S2].",
            store_a.to_evidence_tuple(),
        )
        self.assertTrue(validation.citations_valid)
        self.assertEqual(validation.cited_source_ids, ("S1", "S2"))
