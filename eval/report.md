# RAG evaluation report

17 golden questions (14 answerable), retrieval cut-off k=3. Generation metrics apply to the agentic graph.

| system | context_precision | context_recall | hit_rate | mrr | faithfulness | answer_relevancy | key_point_recall | abstention_accuracy |
|---|---|---|---|---|---|---|---|---|
| tfidf_baseline | 0.8214 | 0.8929 | 0.9286 | 0.8214 | - | - | - | - |
| dense_qdrant | 0.881 | 1.0 | 1.0 | 0.8929 | - | - | - | - |
| agentic_graph | 0.9643 | 1.0 | 1.0 | 0.9643 | 1.0 | 0.2198 | 0.8929 | 1.0 |

## Questions needing attention

- `q05` What does WATCH status mean and how do I respond? (rewrites=0, key_point_recall=0.5)
- `q08` How quickly does pore pressure respond to reservoir level changes? (rewrites=0, key_point_recall=0.0)
