# Python coverage

The report includes first-party Python throughout the repository, including plugin scripts and the build generator. `dist/` is omitted because it contains generated copies of those sources; test files and local virtual environments are also omitted. No vendored runtime directory is excluded.

CI runs the Python suite once under Coverage.py 7.16.1. The job fails if discovery finds no tests or any test fails.

Unless the run is cancelled, CI combines coverage data and generates a Cobertura XML report even after test failures. It uploads `coverage.xml` as an artifact only if reporting succeeds and the run is still active. Reporting and upload failures are advisory.

Coverage includes branches, subprocesses and unimported namespace-package files. It excludes shell and JavaScript execution. CI does not publish coverage externally or enforce a coverage threshold.

To reproduce the run locally, install Coverage.py 7.16.1 and run these commands from the repository root.

```sh
bash tests/run-python.sh --coverage
python3 -m coverage combine
python3 -m coverage xml
```

A missing report is a reporting failure, not evidence of complete coverage. Review measured file paths and baseline on CI before enforcing any threshold.
