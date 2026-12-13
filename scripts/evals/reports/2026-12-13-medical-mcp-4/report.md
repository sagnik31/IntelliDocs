# MCP client eval: qwen3.5:4b

| Questions | Measure | Result |
| --- | --- | --- |
| value | passed | 21/24 (87.5%, 95% CI 69.0%-95.7%) |
| value | cited | 21/24 (87.5%, 95% CI 69.0%-95.7%) |
| value | grounded | 21/24 (87.5%, 95% CI 69.0%-95.7%) |
| value | numbers | 24/24 (100.0%, 95% CI 86.2%-100.0%) |
| value | located | 21/24 (87.5%, 95% CI 69.0%-95.7%) |
| value | correct | 21/24 (87.5%, 95% CI 69.0%-95.7%) |
| absent | passed | 5/5 (100.0%, 95% CI 56.6%-100.0%) |
| absent | abstained | 5/5 (100.0%, 95% CI 56.6%-100.0%) |

29 questions; 0 ended without an answer.

Model calls: 128 live, 0 reused (answered from an earlier recording of the same request with the same model build).

Each exchange (the question, every tool call with its arguments and result, the answer and its timings) is kept in results.json beside this report; `python -m evals.mcp_eval --rescore <this folder>` scores it again with no model. The client sent the server's instructions (kept in results.json) after the eval's own system prompt, as MCP clients do.
