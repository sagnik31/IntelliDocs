# MCP client eval: qwen3.5:4b

| Questions | Measure | Result |
| --- | --- | --- |
| value | passed | 21/24 (87.5%, 95% CI 69.0%-95.7%) |
| value | cited | 22/24 (91.7%, 95% CI 74.2%-97.7%) |
| value | grounded | 22/24 (91.7%, 95% CI 74.2%-97.7%) |
| value | numbers | 24/24 (100.0%, 95% CI 86.2%-100.0%) |
| value | located | 22/24 (91.7%, 95% CI 74.2%-97.7%) |
| value | correct | 21/24 (87.5%, 95% CI 69.0%-95.7%) |
| absent | passed | 5/5 (100.0%, 95% CI 56.6%-100.0%) |
| absent | abstained | 5/5 (100.0%, 95% CI 56.6%-100.0%) |

29 questions; 2 ended without an answer.

Each exchange (the question, every tool call with its arguments and result, the answer and its timings) is kept in results.json beside this report; `python -m evals.mcp_eval --rescore <this folder>` scores it again with no model.
