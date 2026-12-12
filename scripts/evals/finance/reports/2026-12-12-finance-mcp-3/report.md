# MCP client eval (finance): qwen3.5:4b

| Questions | Passed |
| --- | --- |
| value | 14/14 (100.0%, 95% CI 78.5%-100.0%) |
| sum | 0/5 (0.0%, 95% CI 0.0%-43.4%) |
| count | 0/2 (0.0%, 95% CI 0.0%-65.8%) |
| absent | 2/2 (100.0%, 95% CI 34.2%-100.0%) |
| other_folder | 2/2 (100.0%, 95% CI 34.2%-100.0%) |

25 questions; 0 ended without an answer.

Each exchange (the question, every tool call with its arguments and result, the answer and its timings) is kept in results.json beside this report; `python -m evals.mcp_eval --pack finance --rescore <this folder>` scores it again with no model.
