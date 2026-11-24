# RAG evaluation report

17 golden questions (14 answerable), retrieval cut-off k=3. Generation metrics apply to the agentic graph.

| system | context_precision | context_recall | hit_rate | mrr | faithfulness | answer_relevancy | key_point_recall | abstention_accuracy |
|---|---|---|---|---|---|---|---|---|
| tfidf_baseline | 0.7917 | 0.8571 | 0.8571 | 0.7857 | - | - | - | - |
| dense_qdrant | 0.869 | 1.0 | 1.0 | 0.881 | - | - | - | - |
| agentic_graph | 0.9643 | 1.0 | 1.0 | 0.9643 | 1.0 | 0.2424 | 0.9286 | 1.0 |

## Questions needing attention

- `q08` How quickly does pore pressure respond to reservoir level changes? (rewrites=0, key_point_recall=0.0)
