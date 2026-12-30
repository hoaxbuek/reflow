# Reflow RAG 检索与引用评测报告

- Generated: `2026-12-22T11:21:53.552401+00:00`
- K: `3` · Cases: `70`
- Code: `e505ed62a01aa1208a370adaf9b890da4277df3b` · dirty: `True` · mode: `keyword-deterministic`

## Metrics

| Metric | Value |
| --- | ---: |
| Recall@1 | 0.849 |
| Recall@K | 0.962 |
| MRR | 0.903 |
| End-to-end Recall@K | 0.962 |
| End-to-end MRR | 0.903 |
| Retrieval questions | 53 |
| Total citations | 121 |
| Citation ID valid rate | 1.000 |
| Answer reference consistency | 0.982 |
| Citation supports answer | 0.964 |
| Quantity grounding rate | 1.000 |
| Citation accuracy (all checks) | 0.964 |
| No-answer abstention rate | 1.000 |
| False abstention rate | 0.018 |
| Expected answer accuracy | 0.971 |
| Case pass rate | 0.971 |
| Total cases | 70 |

## Splits

| Group | Cases | Retrieval | Recall@K | MRR | Citation accuracy | Abstention | Answer accuracy | Pass rate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| dev | 35 | 28 | 1.000 | 0.982 | 1.000 | 1.000 | 1.000 | 1.000 |
| test | 35 | 25 | 0.920 | 0.813 | 0.920 | 1.000 | 0.943 | 0.943 |

## Challenges

| Group | Cases | Retrieval | Recall@K | MRR | Citation accuracy | Abstention | Answer accuracy | Pass rate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| hard_negative | 10 | 0 | 0.000 | 0.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| paraphrase | 15 | 15 | 0.867 | 0.689 | 0.867 | 1.000 | 0.867 | 0.867 |
| role | 30 | 30 | 1.000 | 0.983 | 1.000 | 1.000 | 1.000 | 1.000 |
| seed | 15 | 8 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |

## Case Results

| Case | Split | Challenge | Kind | Direct hits | Rank | E2E hits | Citations | Passed | Checks |
| --- | --- | --- | --- | --- | ---: | --- | --- | --- | --- |
| `gold-definition` | dev | seed | knowledge | review/gold, review/evidence, role/top/metrics | 1 | review/gold, review/evidence, role/top/metrics | review/gold, review/evidence, role/top/metrics | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `video-evidence` | dev | seed | knowledge | review/evidence, review/guide/wave-slowpush, role/jungle/guide-track | 1 | review/evidence, review/guide/wave-slowpush, role/jungle/guide-track | review/evidence, review/guide/wave-slowpush, role/jungle/guide-track | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `top-teleport` | dev | seed | knowledge | role/top/teleport-tempo | 1 | role/top/teleport-tempo | role/top/teleport-tempo | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `jungle-invade` | dev | seed | knowledge | role/jungle/invade | 1 | role/jungle/invade | role/jungle/invade | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `mid-roam` | dev | seed | knowledge | role/mid/roam, review/guide/baron-siege, role/mid/scene-missing | 1 | role/mid/roam, review/guide/baron-siege, role/mid/scene-missing | role/mid/roam, review/guide/baron-siege, role/mid/scene-missing | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `bottom-damage` | dev | seed | knowledge | role/bottom/damage | 1 | role/bottom/damage | role/bottom/damage | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `utility-control` | dev | seed | knowledge | role/utility/control, role/utility/deward, role/utility/guide-peel | 1 | role/utility/control, role/utility/deward, role/utility/guide-peel | role/utility/control, role/utility/deward, role/utility/guide-peel | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `bottom-tower-prehit` | dev | seed | knowledge | role/bottom/scene-tower-prehit, role/bottom/guide-tower-cs, role/bottom/scene-projectile | 1 | role/bottom/scene-tower-prehit, role/bottom/guide-tower-cs, role/bottom/scene-projectile | role/bottom/scene-tower-prehit, role/bottom/guide-tower-cs, role/bottom/scene-projectile | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `no-answer-skin` | dev | seed | no_answer | - | - | - | - | yes | expected_answer=ok, direct_no_hits=ok, e2e_no_hits=ok, no_citations=ok, abstained=ok |
| `no-answer-pie` | dev | seed | no_answer | - | - | - | - | yes | expected_answer=ok, direct_no_hits=ok, e2e_no_hits=ok, no_citations=ok, abstained=ok |
| `no-answer-phone` | dev | seed | no_answer | - | - | - | - | yes | expected_answer=ok, direct_no_hits=ok, e2e_no_hits=ok, no_citations=ok, abstained=ok |
| `no-answer-matchup` | dev | seed | no_answer | - | - | - | - | yes | expected_answer=ok, direct_no_hits=ok, e2e_no_hits=ok, no_citations=ok, abstained=ok |
| `match-cn-15` | dev | seed | match | - | - | - | CN-REVIEW-001@15m | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `match-cn-10` | dev | seed | match | - | - | - | CN-REVIEW-001@10m | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `match-demo-15` | dev | seed | match | - | - | - | DEMO-CN-001@15m | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-top-metrics` | test | role | knowledge | role/top/metrics, role/top/wave-recall, review/gold | 1 | role/top/metrics, role/top/wave-recall, review/gold | role/top/metrics, role/top/wave-recall, review/gold | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-top-wave-recall` | dev | role | knowledge | role/top/wave-recall, review/long/wave-recall/0-0, review/long/wave-recall/3-0 | 1 | role/top/wave-recall, review/long/wave-recall/0-0, review/long/wave-recall/3-0 | role/top/wave-recall, review/long/wave-recall/0-0, review/long/wave-recall/3-0 | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-top-teleport-tempo` | dev | role | knowledge | role/top/teleport-tempo | 1 | role/top/teleport-tempo | role/top/teleport-tempo | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-top-objectives` | test | role | knowledge | role/top/objectives, review/long/objective-review/1-0, review/long/objective-review/3-0 | 1 | role/top/objectives, review/long/objective-review/1-0, review/long/objective-review/3-0 | role/top/objectives, review/long/objective-review/1-0, review/long/objective-review/3-0 | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-top-teamfight` | dev | role | knowledge | role/top/teamfight, role/top/metrics, review/scene/post-fight-window | 1 | role/top/teamfight, role/top/metrics, review/scene/post-fight-window | role/top/teamfight, role/top/metrics, review/scene/post-fight-window | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-top-vision-deaths` | dev | role | knowledge | role/top/vision-deaths | 1 | role/top/vision-deaths | role/top/vision-deaths | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-jungle-path` | test | role | knowledge | role/jungle/path, review/guide/nexus-path, role/jungle/guide-route-gank | 1 | role/jungle/path, review/guide/nexus-path, role/jungle/guide-route-gank | role/jungle/path, review/guide/nexus-path, role/jungle/guide-route-gank | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-jungle-efficiency` | dev | role | knowledge | role/jungle/efficiency, role/jungle/path | 1 | role/jungle/efficiency, role/jungle/path | role/jungle/efficiency, role/jungle/path | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-jungle-gank-window` | dev | role | knowledge | role/jungle/gank-window | 1 | role/jungle/gank-window | role/jungle/gank-window | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-jungle-objectives` | test | role | knowledge | role/jungle/objectives, review/long/objective-review/2-0, review/guide/wave-slowpush | 1 | role/jungle/objectives, review/long/objective-review/2-0, review/guide/wave-slowpush | role/jungle/objectives, review/long/objective-review/2-0, review/guide/wave-slowpush | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-jungle-invade` | dev | role | knowledge | role/jungle/invade | 1 | role/jungle/invade | role/jungle/invade | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-jungle-teamfight-metrics` | dev | role | knowledge | role/jungle/teamfight-metrics | 1 | role/jungle/teamfight-metrics | role/jungle/teamfight-metrics | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-mid-priority` | test | role | knowledge | role/mid/priority | 1 | role/mid/priority | role/mid/priority | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-mid-trade` | dev | role | knowledge | role/mid/trade | 1 | role/mid/trade | role/mid/trade | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-mid-roam` | dev | role | knowledge | role/mid/roam, review/guide/baron-siege, role/mid/scene-missing | 1 | role/mid/roam, review/guide/baron-siege, role/mid/scene-missing | role/mid/roam, review/guide/baron-siege, role/mid/scene-missing | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-mid-jungle-vision` | test | role | knowledge | role/mid/jungle-vision | 1 | role/mid/jungle-vision | role/mid/jungle-vision | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-mid-teamfight` | dev | role | knowledge | role/mid/teamfight, review/long/objective-review/1-0, review/guide/nexus-path | 1 | role/mid/teamfight, review/long/objective-review/1-0, review/guide/nexus-path | role/mid/teamfight, review/long/objective-review/1-0, review/guide/nexus-path | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-mid-damage-economy` | dev | role | knowledge | role/mid/damage-economy | 1 | role/mid/damage-economy | role/mid/damage-economy | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-bottom-farm` | test | role | knowledge | role/bottom/farm, review/evidence, review/gold | 1 | role/bottom/farm, review/evidence, review/gold | role/bottom/farm, review/evidence, review/gold | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-bottom-damage` | dev | role | knowledge | role/bottom/damage | 1 | role/bottom/damage | role/bottom/damage | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-bottom-trade-support` | dev | role | knowledge | role/bottom/trade-support | 1 | role/bottom/trade-support | role/bottom/trade-support | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-bottom-recall-items` | test | role | knowledge | role/bottom/recall-items, review/guide/baron-reset, review/long/wave-recall/3-0 | 1 | role/bottom/recall-items, review/guide/baron-reset, review/long/wave-recall/3-0 | role/bottom/recall-items, review/guide/baron-reset, review/long/wave-recall/3-0 | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-bottom-teamfight-position` | dev | role | knowledge | role/bottom/teamfight-position, role/bottom/guide-front-to-back, role/bottom/damage | 1 | role/bottom/teamfight-position, role/bottom/guide-front-to-back, role/bottom/damage | role/bottom/teamfight-position, role/bottom/guide-front-to-back, role/bottom/damage | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-bottom-rotation` | dev | role | knowledge | role/bottom/rotation | 1 | role/bottom/rotation | role/bottom/rotation | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-utility-vision-score` | test | role | knowledge | role/utility/vision-score, role/utility/ward-placement, review/guide/objective-setup | 1 | role/utility/vision-score, role/utility/ward-placement, review/guide/objective-setup | role/utility/vision-score, role/utility/ward-placement, review/guide/objective-setup | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-utility-ward-placement` | dev | role | knowledge | role/utility/ward-placement | 1 | role/utility/ward-placement | role/utility/ward-placement | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-utility-deward` | dev | role | knowledge | review/guide/objective-setup, role/utility/deward, role/utility/vision-score | 2 | review/guide/objective-setup, role/utility/deward, role/utility/vision-score | review/guide/objective-setup, role/utility/deward, role/utility/vision-score | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-utility-control` | test | role | knowledge | role/utility/control, role/utility/deward, role/utility/guide-peel | 1 | role/utility/control, role/utility/deward, role/utility/guide-peel | role/utility/control, role/utility/deward, role/utility/guide-peel | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-utility-roam` | dev | role | knowledge | role/utility/roam, role/utility/guide-base-roam, role/utility/scene-end-roam | 1 | role/utility/roam, role/utility/guide-base-roam, role/utility/scene-end-roam | role/utility/roam, role/utility/guide-base-roam, role/utility/scene-end-roam | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `role-utility-teamfight` | dev | role | knowledge | role/utility/teamfight, role/utility/ward-placement, role/utility/scene-sweep-with-cover | 1 | role/utility/teamfight, role/utility/ward-placement, role/utility/scene-sweep-with-cover | role/utility/teamfight, role/utility/ward-placement, role/utility/scene-sweep-with-cover | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `para-top-metrics` | test | paraphrase | knowledge | - | - | - | - | no | expected_answer=fail, has_citations=fail, catalog_valid=ok, refs_resolve=fail, support=fail, grounded=ok, citation_accuracy=fail |
| `para-top-wave-recall` | test | paraphrase | knowledge | review/guide/objective-setup, role/top/wave-recall, review/guide/crash-recall | 2 | review/guide/objective-setup, role/top/wave-recall, review/guide/crash-recall | review/guide/objective-setup, role/top/wave-recall, review/guide/crash-recall | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `para-top-teleport` | test | paraphrase | knowledge | role/top/teleport-tempo | 1 | role/top/teleport-tempo | role/top/teleport-tempo | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `para-jungle-path` | test | paraphrase | knowledge | role/jungle/guide-countergank, role/jungle/path, role/jungle/efficiency | 2 | role/jungle/guide-countergank, role/jungle/path, role/jungle/efficiency | role/jungle/guide-countergank, role/jungle/path, role/jungle/efficiency | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `para-jungle-efficiency` | test | paraphrase | knowledge | role/jungle/path, role/jungle/efficiency | 2 | role/jungle/path, role/jungle/efficiency | role/jungle/path, role/jungle/efficiency | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `para-jungle-gank` | test | paraphrase | knowledge | role/jungle/guide-countergank, role/jungle/invade, role/jungle/guide-trade-camps | - | role/jungle/guide-countergank, role/jungle/invade, role/jungle/guide-trade-camps | role/jungle/guide-countergank, role/jungle/invade, role/jungle/guide-trade-camps | no | expected_answer=fail, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=fail, grounded=ok, citation_accuracy=fail |
| `para-mid-priority` | test | paraphrase | knowledge | role/mid/priority, review/long/wave-recall/0-0, review/guide/wave-bounce | 1 | role/mid/priority, review/long/wave-recall/0-0, review/guide/wave-bounce | role/mid/priority, review/long/wave-recall/0-0, review/guide/wave-bounce | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `para-mid-trade` | test | paraphrase | knowledge | role/mid/trade | 1 | role/mid/trade | role/mid/trade | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `para-mid-roam` | test | paraphrase | knowledge | role/mid/roam, role/mid/guide-roam-abort, role/mid/scene-turn-back | 1 | role/mid/roam, role/mid/guide-roam-abort, role/mid/scene-turn-back | role/mid/roam, role/mid/guide-roam-abort, role/mid/scene-turn-back | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `para-bottom-farm` | test | paraphrase | knowledge | role/bottom/farm, role/bottom/recall-items, role/bottom/guide-last-hit-drill | 1 | role/bottom/farm, role/bottom/recall-items, role/bottom/guide-last-hit-drill | role/bottom/farm, role/bottom/recall-items, role/bottom/guide-last-hit-drill | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `para-bottom-damage` | test | paraphrase | knowledge | role/bottom/scene-flash-check, role/bottom/damage, review/gold | 2 | role/bottom/scene-flash-check, role/bottom/damage, review/gold | role/bottom/scene-flash-check, role/bottom/damage, review/gold | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `para-bottom-teamfight` | test | paraphrase | knowledge | role/bottom/damage, role/bottom/guide-front-to-back, role/bottom/teamfight-position | 3 | role/bottom/damage, role/bottom/guide-front-to-back, role/bottom/teamfight-position | role/bottom/damage, role/bottom/guide-front-to-back, role/bottom/teamfight-position | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `para-utility-vision` | test | paraphrase | knowledge | role/utility/vision-score, review/guide/objective-setup, role/utility/guide-defensive-ward | 1 | role/utility/vision-score, review/guide/objective-setup, role/utility/guide-defensive-ward | role/utility/vision-score, review/guide/objective-setup, role/utility/guide-defensive-ward | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `para-utility-control` | test | paraphrase | knowledge | role/utility/control, role/utility/vision-score, role/utility/deward | 1 | role/utility/control, role/utility/vision-score, role/utility/deward | role/utility/control, role/utility/vision-score, role/utility/deward | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `para-utility-roam` | test | paraphrase | knowledge | role/utility/roam, role/utility/scene-end-roam, role/utility/guide-base-roam | 1 | role/utility/roam, role/utility/scene-end-roam, role/utility/guide-base-roam | role/utility/roam, role/utility/scene-end-roam, role/utility/guide-base-roam | yes | expected_answer=ok, has_citations=ok, catalog_valid=ok, refs_resolve=ok, support=ok, grounded=ok, citation_accuracy=ok |
| `hard-negative-top-skin` | test | hard_negative | no_answer | - | - | - | - | yes | expected_answer=ok, direct_no_hits=ok, e2e_no_hits=ok, no_citations=ok, abstained=ok |
| `hard-negative-jungle-price` | test | hard_negative | no_answer | - | - | - | - | yes | expected_answer=ok, direct_no_hits=ok, e2e_no_hits=ok, no_citations=ok, abstained=ok |
| `hard-negative-mid-runes` | test | hard_negative | no_answer | - | - | - | - | yes | expected_answer=ok, direct_no_hits=ok, e2e_no_hits=ok, no_citations=ok, abstained=ok |
| `hard-negative-bottom-voice` | test | hard_negative | no_answer | - | - | - | - | yes | expected_answer=ok, direct_no_hits=ok, e2e_no_hits=ok, no_citations=ok, abstained=ok |
| `hard-negative-utility-shop` | test | hard_negative | no_answer | - | - | - | - | yes | expected_answer=ok, direct_no_hits=ok, e2e_no_hits=ok, no_citations=ok, abstained=ok |
| `hard-negative-tft-bottom` | test | hard_negative | no_answer | - | - | - | - | yes | expected_answer=ok, direct_no_hits=ok, e2e_no_hits=ok, no_citations=ok, abstained=ok |
| `hard-negative-mobile-jungle` | test | hard_negative | no_answer | - | - | - | - | yes | expected_answer=ok, direct_no_hits=ok, e2e_no_hits=ok, no_citations=ok, abstained=ok |
| `hard-negative-transfer` | test | hard_negative | no_answer | - | - | - | - | yes | expected_answer=ok, direct_no_hits=ok, e2e_no_hits=ok, no_citations=ok, abstained=ok |
| `hard-negative-item-price` | test | hard_negative | no_answer | - | - | - | - | yes | expected_answer=ok, direct_no_hits=ok, e2e_no_hits=ok, no_citations=ok, abstained=ok |
| `hard-negative-champion-build` | test | hard_negative | no_answer | - | - | - | - | yes | expected_answer=ok, direct_no_hits=ok, e2e_no_hits=ok, no_citations=ok, abstained=ok |

## Failures

- `para-top-metrics`: 玩上单只看击杀够吗，经济和对线承压要怎么看？
- `para-jungle-gank`: gank 一直抓不到人，要先核对哪些线上条件？

## Notes

- Retrieval is evaluated in keyword mode without embeddings or model calls.
- No-answer cases require no direct hits, no end-to-end hits, `knowledge_missing`, no citations and the standard abstention answer.
- Citation checks verify IDs exist in the retrieved catalog, answer references resolve, expectations are cited, and numeric claims are grounded in cited text.
