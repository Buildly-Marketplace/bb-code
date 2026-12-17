
## 2026-12-17 — Contract-based Rust integration verification

**Files:** bb_code/recovery.py, bb_code/integration.py, tests/test_integration.py

**Summary:** The local recovery runner accepts an independent cross-module test step and freezes it during repairs. Repeated compiler and runtime failures generate targeted diagnostics. The trusted verifier is responsible for running both negative and positive checks in isolation.

---

## 2026-12-17 — Dependency-aware delivery plans

**Files:** bb_code/delivery.py, bb_code/task_graph.py, bb_code/focused.py, tests/test_task_graph.py, README.md

**Summary:** Local CLI delivery applies a validated dependency graph to approved outputs. Independent checks drive repairs. On final integration failure the affected outputs revert to their pre-repair content and permissions.

---

## 2026-12-17 — Project task chats and section checks

**Files:** bb_code/task_chats.py, bb_code/static/tasks.js, bb_code/sections.py, tests/test_task_chats.py

**Summary:** Human decisions remain explicit. ProductLabs tasks are pulled on demand, Alderaan is preferred and one-time API reviews require a confirmed brief. Per-section checks preserve named requirements across retries.

---

## 2026-12-17 — 0.9.3 chat continuity

**Files:** bb_code/static/composer.js, bb_code/web_ui.py, bb_code/task_chats.py, tests/test_task_chats.py

**Summary:** General advice and prompt recall are scoped by project and task. Return sends and Shift+Return inserts a line break. Browser interaction and installer checks passed. No cloud service required.

---

## 2026-12-17 — Bounded local Plan retry

**Files:** bb_code/plan_retry.py, bb_code/web_ui.py, tests/test_plan_retry.py

**Summary:** Retry one timed-out local plan with a smaller prompt on the same model. A simulated timeout produced a real Alderaan recovery response.

---
