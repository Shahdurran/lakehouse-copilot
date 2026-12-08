Add a new guardrail to Lakehouse Copilot: $ARGUMENTS

1. Read `backend/guardrails.py` and `CLAUDE.md`.
2. Write the failing tests first in `tests/test_guardrails.py` (one accept case, at least two reject cases,
   including an evasion attempt such as a subquery, CTE, or mixed-case keyword).
3. Implement the check as a pure function in `backend/guardrails.py` raising `GuardrailViolation`
   with a message the model can act on.
4. Wire it into `execute_tool` (tool input) or `run_agent` (output), whichever stage it protects.
5. Run `make test` and `make lint`. Report the diff and the test output.
