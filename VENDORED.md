# Vendored files

`rsr/` (16 files) is copied unchanged from my slice 1 repo [revenue-signal-router](https://github.com/rubianaseem/revenue-signal-router)
at commit `12245f20fc558267fdc42118f0f911d84878b332` (MIT, same author). Slice 5 uses its approval (`approval.py`),
executor (`executor.py`), hash-chained audit (`audit.py`), injection screen (`untrusted.py`), model wrapper (`llm.py`),
mock CRM exceptions (`crm_mock.py`), helpers (`util.py`) and, as a comparison lane only, its router (`routing.py`).

`VENDORED.sha256` pins each file; a unit test fails if any changes. Fixes belong upstream.
