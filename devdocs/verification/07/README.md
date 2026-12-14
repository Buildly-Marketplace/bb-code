# Buildly Code 0.7.0 local evaluation

December 13, 2026. Alderaan, NVIDIA RTX 3060 12 GiB, Ollama. Each model got up to three independent attempts with feedback for a Python adapter in a disposable copy of Tola Grants. The 44 existing Django tests include four Programs tests. The 15 new adapter cases cover row limits, program identity, flat records, stable headers, and Decimal, null and zero handling.

| Installed model | Final adapter suite | End-to-end suite |
| --- | ---: | ---: |
| qwen2.5-coder:14b | 59/59 on attempt one | 65/65 |
| gemma4:12b-it-qat | 57/59 after three attempts | 62/65 |
| qwen3.5:9b | 56/59 after three attempts | 61/65 |

The final column runs the last generated adapter inside the same independently implemented application integration, with six more cases for the HTTPS client, access control, signed import, deduplication, multiple grants and frozen reports. The partner HTTP response was simulated. The models wrote adapters only. Gemma mishandled an integer and failed the connected report. Qwen 3.5 accepted mismatched IDs and inconsistent headers. Do not use either failing adapter.

The installed 14B model ran at 88% GPU with 16,384 tokens and 100% GPU with 8,192 according to ollama ps. Runs shared Alderaan and local test resources, so request duration is not a controlled latency comparison. This small exercise cannot rank general coding quality.

## Reproduction

Use only disposable trusted source snapshots in an isolated environment without secrets or live database credentials. The scripts execute model-generated Python. From the bcode checkout set PYTHONPATH to its absolute path. Use the Tola development interpreter for DJANGO_PY and a clean copy of modern before API reporting for BASE. The benchmark prints a temporary output location with numbered candidates.

```sh
python devdocs/verification/07/bench.py "$BASE" "$DJANGO_PY" "$OLLAMA_URL" qwen3.5:9b gemma4:12b-it-qat qwen2.5-coder:14b
python devdocs/verification/07/verify_adapters.py "$WITH_REPORTING" "$DJANGO_PY" "$OUT/0" "$OUT/1" "$OUT/2"
```

## Programs replay

The original snapshot f361b6d1b68d7178cf71b43225973753636ddb1c has 40 passing tests. Use a disposable copy of its modern directory, create a .benchmark-copy marker in that copy and run replay.py from there with arguments DJANGO_PY, OLLAMA_URL, model name and the absolute path to the current tests/test_programs.py. The script writes tests and URL registrations into the disposable copy. It assumes a clean start or previously checked artifacts, not a production checkout.

This is a developer-guided contract replay. The driver supplies model and endpoint contracts, routes, independent tests and checks. It uses bcode's focused generator. It does not measure free-form planning. Qwen 3.5 generated the schema checkpoint. Later trials reused that checkpoint and changed the model and instructions. Interim runs used a fast test-only password hasher. Never deploy generated benchmark candidates directly.

## Final unattended run

A clean archive of the pre-Programs modern tree completed with qwen2.5-coder:14b as the sole model. No generated files were transferred from earlier attempts. The driver split the schema into five individual classes and generated migrations using Django. The generator corrected one failed lock lookup in the finalization view. The run used the same script and generator hashes from start to finish. It passed 49 tests, including the 40 baseline cases, four existing Programs cases and five additional replay cases for routes, CSV parsing, rendered preview and confirmation, frozen snapshots and KPI summaries. The database migration check found no changes. After collecting static assets, Django system checks and 49 tests passed again using normal settings without warnings.

The task-specific driver supplies detailed field, URL, permission, template and validation contracts. This is evidence for unattended execution of a prepared plan. It does not establish that a single chat prompt can design such a plan. The replay is separate from the API integration and was never applied to the current app. It is an evaluation artifact with no production review. Among other limitations, the generated detail page uses the last recorded KPI row and does not offer the full location selector of the current application.

To repeat, use the 14B model as the third argument and leave BCODE_SCHEMA_MODEL unset. The optional environment variable selects another installed schema model. The driver requires Ruff in the Tola test environment. For an apples-to-apples comparison, start each run without previously generated files. Run the normal pytest suite in the resulting copy before relying on the interim checks.

The current app has 65 passing tests and uses a separately reviewed adapter. No live partner credentials, endpoints, production database changes or GitHub publication were involved.
