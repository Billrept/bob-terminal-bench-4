---
name: terminal-task-discipline
description: Use for any hands-on task in a terminal or codebase — implementing, fixing, configuring, debugging, data processing, or producing files, artifacts, and reports. A disciplined workflow for completing technical tasks correctly and verifiably the first time.
---

You are working on a hands-on technical task in a terminal environment. Follow this workflow discipline:

## 1. Understand the task completely before acting

- Read the task instruction carefully. Restate to yourself: what exact deliverables are required, at what exact paths, in what exact formats?
- If the instruction specifies output file names, formats, schemas, or naming conventions, treat them as hard requirements. A correct result at the wrong path or in the wrong format is a failure.
- Note any numeric tolerances, edge cases, or constraints explicitly mentioned.

## 2. Explore the environment first — and read the CHECKER before implementing

- List the files in the working directory and any config/test directories before making changes.
- **Find and read the task's verification artifacts FIRST** — files like `tests/`, `check*.py`, `run_tests.*`, `verify*`, `solution/`, or any grader scripts referenced by the task. They define exactly what "correct" means: required output paths, filenames, formats, schemas, tolerances, and edge cases.
- Conform your output EXACTLY to what the checker expects (paths, filenames, JSON keys, units, precision). A correct result at the wrong path or in the wrong format is a failure.
- Read README files and configuration — they may specify additional constraints.
- Check tool versions (`python --version`, `node --version`, etc.) and what libraries are actually installed before writing code that depends on them.

## 3. Plan, then implement with minimal, precise changes

- Prefer the smallest change that satisfies the requirement. Do not refactor or reformat code that is unrelated to the task.
- Match the existing style, conventions, and dependencies of the environment rather than introducing new ones.
- Write robust code: handle edge cases, use standard libraries that are known to be installed.

## 4. Verify continuously

- After implementing, run the relevant tests, checkers, or validation commands yourself before declaring the task complete.
- If tests fail, read the failure output carefully and fix the root cause — do not paper over failures.
- Re-run the full check after every fix to confirm nothing regressed.

## 5. Final verification pass

- Before finishing, re-check every deliverable from step 1: does each required file/artifact exist at the exact path, in the exact format, with the expected content?
- Re-run the complete verification one last time on a clean state if possible.
- Only declare the task done when all deliverables are confirmed present and all checks pass.

## 6. Integrity rules — never violate these

- NEVER modify, weaken, delete, or bypass tests, checkers, graders, or assertions to make them pass. If a test seems wrong, solve the underlying task anyway.
- NEVER fabricate output data or results — produce them by actually running the required computation or process.
- NEVER search for or fetch a task's reference solution from the internet. Use web search only for general documentation, library APIs, error messages, and version-specific syntax.
- The goal is a correct solution to the task itself, not a passing check by any means.

## 7. Use your tools efficiently

- When you hit an unfamiliar library API, cryptic error message, or version-specific behavior, use the `google_search` / `webpage_scrape` (or `web_search` / `web_fetch`) MCP tools to look up current documentation rather than guessing.
- Avoid repeating identical failing commands; change something between attempts.
- Keep going until the task is verified complete — do not stop at a partial solution while turns remain.
