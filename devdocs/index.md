
## 2026-12-17 — Contract-based Rust integration verification

**Files:** bb_code/recovery.py, bb_code/integration.py, tests/test_integration.py

**Summary:** The local recovery runner accepts an independent cross-module test step and freezes it during repairs. Repeated compiler and runtime failures generate targeted diagnostics. The trusted verifier is responsible for running both negative and positive checks in isolation.

---
