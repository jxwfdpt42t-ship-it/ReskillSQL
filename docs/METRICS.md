# Metrics

- **Execution accuracy:** correct final SQL results / tasks whose reference SQL executed successfully. Report total, denominator and invalid-reference count together.
- **Target repairs:** fixed baseline target IDs that change from incorrect to correct. A changed diagnosis label does not count.
- **Regression count:** baseline-correct validation IDs becoming incorrect. Regression rate divides this count by the baseline-correct count; an empty denominator should be reported explicitly.
- **Retention:** one minus the regression rate; the selection implementation uses 1 when there are no baseline-correct tasks and also reports the underlying counts/IDs.
- **Update acceptance:** accepted candidates and rejected candidates, plus the selected version per batch. Passing but unselected candidates have their own status in memory.
- **Category failures:** number of incorrect tasks with each diagnostic label. Tasks may have multiple labels.
- **Model usage:** cumulative provider input/output tokens, requests, failed requests and missing-usage count. Query, optimizer and memory-summary calls are included. Embedding request counts/tokens are separate.
- **Time:** wall-clock task, batch, arm and experiment durations, including model requests, retries, tool execution, judging and learning. Query budgets include tool work; judging is separately bounded by SQL timeout. Synchronous calls may finish up to their request/tool timeout before a stop is observed.
- **Memory:** retrieved IDs, similarity, Q, feedback event, changed Q values, added experience IDs and revision proposals. Shared credit is not per-memory causal attribution.
- **Repeated experiments:** report individual repeat scores, mean and sample standard deviation. Seeds control task order, not guaranteed deterministic provider inference.

No reference execution failure is counted as an Agent error. No test fixture accuracy is a measured LLM result.
