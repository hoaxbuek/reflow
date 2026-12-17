# Reflow RAG 检索与引用评测报告

- Generated: `2026-12-17T07:09:57.918629+00:00`
- K: `3` · Cases: `15`

## Metrics

| Metric | Value |
| --- | ---: |
| Recall@1 | 1.000 |
| Recall@K | 1.000 |
| MRR | 1.000 |
| End-to-end Recall@K | 1.000 |
| End-to-end MRR | 1.000 |
| Retrieval questions | 8 |
| Total citations | 21 |
| Citation ID valid rate | 1.000 |
| Answer reference consistency | 1.000 |
| Citation supports answer | 1.000 |
| Quantity grounding rate | 1.000 |
| Citation accuracy (all checks) | 1.000 |
| No-answer abstention rate | 1.000 |
| False abstention rate | 0.000 |
| Expected answer accuracy | 1.000 |
| Total cases | 15 |

## Case Results

| Case | Kind | Direct hits | Rank | E2E hits | Citations | Passed | Checks |
| --- | --- | --- | ---: | --- | --- | --- | --- |
| `gold-definition` | knowledge | review/gold, review/evidence, role/top/metrics | 1 | review/gold, review/evidence, role/top/metrics | review/gold, review/evidence, role/top/metrics | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `video-evidence` | knowledge | review/evidence, review/guide/wave-slowpush, role/jungle/guide-track | 1 | review/evidence, review/guide/wave-slowpush, role/jungle/guide-track | review/evidence, review/guide/wave-slowpush, role/jungle/guide-track | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `top-teleport` | knowledge | role/top/teleport-tempo | 1 | role/top/teleport-tempo | role/top/teleport-tempo | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `jungle-invade` | knowledge | role/jungle/invade | 1 | role/jungle/invade | role/jungle/invade | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `mid-roam` | knowledge | role/mid/roam, review/guide/baron-siege, role/mid/scene-missing | 1 | role/mid/roam, review/guide/baron-siege, role/mid/scene-missing | role/mid/roam, review/guide/baron-siege, role/mid/scene-missing | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `bottom-damage` | knowledge | role/bottom/damage | 1 | role/bottom/damage | role/bottom/damage | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `utility-control` | knowledge | role/utility/control, role/utility/deward, role/utility/guide-peel | 1 | role/utility/control, role/utility/deward, role/utility/guide-peel | role/utility/control, role/utility/deward, role/utility/guide-peel | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `bottom-tower-prehit` | knowledge | role/bottom/scene-tower-prehit, role/bottom/guide-tower-cs, role/bottom/scene-projectile | 1 | role/bottom/scene-tower-prehit, role/bottom/guide-tower-cs, role/bottom/scene-projectile | role/bottom/scene-tower-prehit, role/bottom/guide-tower-cs, role/bottom/scene-projectile | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `no-answer-skin` | no_answer | - | - | - | - | yes | expected_answer=ok, direct_no_hits=ok, e2e_no_hits=ok, no_citations=ok, abstained=ok |
| `no-answer-pie` | no_answer | - | - | - | - | yes | expected_answer=ok, direct_no_hits=ok, e2e_no_hits=ok, no_citations=ok, abstained=ok |
| `no-answer-phone` | no_answer | - | - | - | - | yes | expected_answer=ok, direct_no_hits=ok, e2e_no_hits=ok, no_citations=ok, abstained=ok |
| `no-answer-matchup` | no_answer | - | - | - | - | yes | expected_answer=ok, direct_no_hits=ok, e2e_no_hits=ok, no_citations=ok, abstained=ok |
| `match-cn-15` | match | - | - | - | CN-REVIEW-001@15m | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `match-cn-10` | match | - | - | - | CN-REVIEW-001@10m | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `match-demo-15` | match | - | - | - | DEMO-CN-001@15m | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |

## Failures

No failed cases.

## Notes

- Retrieval is evaluated in keyword mode without embeddings or model calls.
- No-answer cases require no direct hits, no end-to-end hits, `knowledge_missing`, no citations and the standard abstention answer.
- Citation checks verify IDs exist in the retrieved catalog, answer references resolve, expectations are cited, and numeric claims are grounded in cited text.
