"""Operational artifacts drafted from the ranked opportunities.

This stage runs after the analysis pipeline and reads its versioned outputs
(data/analysis/opportunities.json and cases.json), the effort assumptions in
data/manual/, the inventory and the raw corpus. It writes only to
output/artifacts/. It lives outside analysis/ so that it never changes the
analysis code version or its manifest.

- package.py   selection threshold and one evidence package per opportunity
- render.py    artifacts as traced segments: fixed template text or package values
- validate.py  deterministic checks of packages and artifacts against the sources
- cli.py       input-hash cache, generation, validation, output

No model, no network. Run it with ``python -m observation_agent.artifacts``.
"""
