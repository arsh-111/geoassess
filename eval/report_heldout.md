# RAG evaluation report

7 golden questions (5 answerable), retrieval cut-off k=3. Generation metrics apply to the agentic graph.

| system | context_precision | context_recall | hit_rate | mrr | faithfulness | answer_relevancy | key_point_recall | abstention_accuracy |
|---|---|---|---|---|---|---|---|---|
| tfidf_baseline | 0.8667 | 1.0 | 1.0 | 0.8667 | - | - | - | - |
| dense_qdrant | 1.0 | 1.0 | 1.0 | 1.0 | - | - | - | - |
| agentic_graph | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 0.2079 | 1.0 | 0.8571 |

## Questions needing attention

None - all answerable questions fully covered.
