# Reranking and rank fusion: offline results

**Result: nothing passed. Hybrid retrieval with 20 passages stays the default, and the reranker stays off.**
No DeepSeek calls were made. The index was not changed.

Pass rule, fixed beforehand: 72/72 and 16/16 hits, 100% recall, no quoted fact lost against the
baseline, and clearly fewer input tokens (at least 25%). Live answers were not tested, because no option
passed the offline part.

## Reranker replacing the hybrid order

Six options were tested: `bge-reranker-base` and `ms-marco-MiniLM-L6-v2`, each sending 5, 8 or 10
passages. All failed. The closest was MiniLM with 10 passages: 71/72 and 15/16 hits, two facts lost.

## MiniLM as one signal

| Option | 74-set hits | Recall | Challenge hits | Recall | Facts lost | Tokens, current format | Tokens, ID and text only | Pass |
|---|---|---|---|---|---|---|---|---|
| Baseline: hybrid 20 | 72/72 | 100% | 16/16 | 100% | - | 6,670 | 5,770 | - |
| A: RRF (k=60) of BGE, BM25 and MiniLM, top 10 | 68 | 93.8% | 13 | 78.1% | 8 | 3,520 | 3,070 | No |
| B: top 4 BGE + top 4 BM25, filled to 10 by MiniLM | 71 | 97.9% | 15 | 93.8% | 3 | 3,570 | 3,120 | No |
| C: A plus both scope articles | 69 | 95.1% | 14 | 84.4% | 6 | 3,980 | 3,450 | No |
| **D: B plus both scope articles (closest)** | 71 | 97.9% | 16 | 100% | 3 | 4,020 | 3,490 | No |

Questions with a lower hit or recall, or a lost fact:

- A: Q006, Q027, Q041, Q043, Q049, Q068, Q072, G01, D04, L03, M03
- B: Q007, Q043, Q063, M03
- C: Q006, Q027, Q043, Q049, Q068, Q072, G01, D04, L03
- D: Q007, Q043, Q063

## Limits

- Tokens are estimated at 0.3 per character, averaged over all 114 questions.
- The challenge set has no quoted facts, so fact loss is measured on the 74-question set only.
- The saved scores hold BGE ranks only for each question's top 10. Other passages got no BGE contribution
  in A and C, so those two rows are approximate. B and D do not need the missing ranks.
- A separate one-off check used deeper BGE ranks from earlier saved runs (74-question set only). With them
  A loses Q001, Q004 and Q041, and C loses Q001 and Q004, so both still fail. This check is not part of
  `fusion_eval.py` or its output file.
- No option passed, so no new questions were written for a second test.

## Reproduce

`runs/` is not in Git, so the saved scores must be present locally.

```
python rerank_eval.py --output runs/<new-file>.json
python fusion_eval.py --scores runs/rerank-offline-01.json --output runs/<new-file>.json
```
