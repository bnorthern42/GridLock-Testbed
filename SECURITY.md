# Security Policy

## Supported Versions

Security fixes and maintenance apply to the current `main` branch and the frozen validation baseline tag:

| Version / Tag | Supported |
| :--- | :--- |
| `main` | Yes |
| `baseline-v1` | Yes |

## Reporting a Vulnerability

If you discover a security vulnerability in `gridlock-testbed` (such as unsafe shell handling in `scripts/`, unintended command injection, or credential exposure), please report it privately:

1. Open a private **GitHub Security Advisory** in this repository's Security tab.
2. If advisories are unavailable, contact the repository maintainer (`@bnorthern42`) privately with reproduction steps and affected files.

Please avoid opening public issues for unpatched security vulnerabilities. We aim to acknowledge reports within 72 hours.

## Intentional Fault, Crash, and Deadlock Fixtures (Not Security Bugs)

`gridlock-testbed` is a debugger and HPC QA validation suite. Several fixtures intentionally trigger crashes, signals, floating-point traps, NaN propagation, deadlocks, or compiler warnings to exercise GridLock's catchpoints and inspectors:

- `cpp23_demo --sigfpe`, `--sigusr1`, `--throw`, `--heap-imbalance`
- `hpc_*_mpi_halo --deadlock`, `--mismatch`, `--nan`
- `hpc_*_threads` / `hpc_*_pthreads --deadlock`
- `c/c17/diagnostics_demo.c`, `refactor/warnings_sample.cpp`, `refactor/warnings_sample.f90`

These behaviors are **by design** and are not security vulnerabilities.
