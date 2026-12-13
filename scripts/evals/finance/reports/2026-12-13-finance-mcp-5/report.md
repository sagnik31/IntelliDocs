# MCP client eval (finance): qwen3.5:4b

| Questions | Passed |
| --- | --- |
| value | 13/14 (92.9%, 95% CI 68.5%-98.7%) |
| sum | 2/5 (40.0%, 95% CI 11.8%-76.9%) |
| count | 0/2 (0.0%, 95% CI 0.0%-65.8%) |
| absent | 2/2 (100.0%, 95% CI 34.2%-100.0%) |
| other_folder | 2/2 (100.0%, 95% CI 34.2%-100.0%) |

25 questions; 0 ended without an answer.

Model calls: 83 live, 0 reused (answered from an earlier recording of the same request with the same model build).

Each exchange (the question, every tool call with its arguments and result, the answer and its timings) is kept in results.json beside this report; `python -m evals.mcp_eval --pack finance --rescore <this folder>` scores it again with no model. The client sent the server's instructions (kept in results.json) after the eval's own system prompt, as MCP clients do.
