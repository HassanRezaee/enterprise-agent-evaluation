# Validation record

Local verification on Python 3.13.5:

- Editable installation succeeded (`pip install --no-build-isolation --no-deps -e .`).
- `pytest -q`: 81 tests passed.
- Statement coverage: 92% across `src/enterprise_eval` (including uncalled entry-point and provider HTTP paths).
- Full reference benchmark: 180 cases × 4 offline modes, 720 executions; both guarded modes passed all cases.
- Reference source and fixture fingerprints verified against the checked-in implementation.
- Generated SVG charts rendered and reviewed locally.

The test suite covers transactional rollback, lost acknowledgements, concurrent requests, permission and approval binding, exact state comparison, CLI and report generation, and the optional live-agent protocol using a fake transport.

Not executed: a live model/API request, a Docker build, or a GitHub-hosted Actions run. The Dockerfile and CI workflow are included for subsequent validation. The reference timing values are local observations, not production benchmarks.
