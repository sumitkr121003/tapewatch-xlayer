# TapeWatch Proposed Public Release Manifest

Proposed candidate inventory generated from `git ls-files --others --exclude-standard` after applying the current `.gitignore`. No files are staged, committed, or published. The manifest excludes itself from the count and byte total. This is an inventory for review, not security clearance.

The public boundary includes application source and web assets, tests and fixtures, project metadata, the README, and architecture documentation. The entire `evidence/` tree, databases, design research, scripts, integration investigation archive, and internal reports remain local and ignored. The manifest itself is an explicit review document and is not included in its own totals.

**26 candidate files; 326,351 bytes.**

| Path | Bytes | SHA-256 |
|---|---:|---|
| `.gitignore` | 1,263 | `78c937f7b1e495173f615fc1dab7943ad3b184b753062a290691c3a7e05d6e8d` |
| `ARCHITECTURE.md` | 5,721 | `6c64174efbc704e5510b2143955aa02012c028825bc01bc8195d7a6caf3bc4f5` |
| `README.md` | 5,231 | `915565b1f65e55225096bceb20047c24207d688071f5e22b6d9263e7f6ed79cc` |
| `pyproject.toml` | 248 | `a878d0265ac838efdad480ef513429e0ab1beedff1ce85d71574427ef3cb3406` |
| `tapewatch/__init__.py` | 53 | `6cb30ff305eede469ae2e37b8eee8906932eae5ce012b3819475826614a19c38` |
| `tapewatch/cli.py` | 5,880 | `02d9831350d66513401f94c96f36e5504dd48ad9cb85dab315917b07d643a32c` |
| `tapewatch/engine.py` | 21,309 | `93b8ffaff9f0ce394f64849b58a6b78fc346cbe3640a3680c15d61b160d588eb` |
| `tapewatch/scheduler.py` | 6,162 | `5b989e0c6912d3c046bd83e620c38b0c08e2772fb5d7c073daaa6b31e8d562fb` |
| `tapewatch/server.py` | 13,241 | `3f950aca18b6aa9b49c20f65af268e51b5e90ec1cc8c30e93fd8a0ab43fd8746` |
| `tapewatch/storage.py` | 25,521 | `99014aa4642ec20ce87658f102e36e65cee8ae72e48435faeb9ba097f6c6f69c` |
| `tapewatch/web/app.css` | 43,754 | `f6afc6575580919ab168b4e1b11415c36f38ff0a2adeea473054ec8aa1fd9bc7` |
| `tapewatch/web/app.js` | 48,835 | `9e54550570917caa5989894540ef754eb6d2dd8f9fb5b8e4095458973fcbf847` |
| `tapewatch/web/index.html` | 39,633 | `c904d5bbbec574481356e719a2289c0286c91f1636a679ab9344c1e9bf9a1ac2` |
| `tests/fixtures/baseline_circuit5_snapshot.json` | 10,903 | `9477572d90b3ef06d3377c0606fd359c64ea674329a53e3965ec20d23b8278dd` |
| `tests/fixtures/block_advance_no_change.json` | 10,878 | `c18f8aadd4dd2b9e71d06cabafc822c183b710a62c4695857d559aa2430204db` |
| `tests/fixtures/child_dependency_change.json` | 10,893 | `4c49f9a105e02e1d06dda607a0dce6bb63e7a114b8b1576e26a638b899d62abd` |
| `tests/fixtures/circuit_metadata_change.json` | 10,875 | `f3b07fa850bbab05b3f0bb6b9c62a52f684e08fd8fd75c3560680fe90e56ca6e` |
| `tests/fixtures/dependency_addition.json` | 11,475 | `c4f7d195a528e4f33c0bb6dd1033f1846d24eb94aaf5514f06500ee4738f0d9f` |
| `tests/fixtures/dependency_removal.json` | 10,255 | `388a07e259028e6990fb913c55e1f99cf01434ab860a7e9d1e4ef8062d2e936b` |
| `tests/fixtures/parent_netlist_change.json` | 10,867 | `e88a06d5be67bd52d126e1dcc5cd4cf46748c68380c0b1f06864952db0173266` |
| `tests/test_change_detection.py` | 7,647 | `c72c5637e96ce95bffbe482cdf133ec891c09a7ec8295513c6900d1336270a86` |
| `tests/test_cli_safety.py` | 397 | `a554039d54dfc309e0c0e21fa5a23fed99c8c88312c4ffdea535ee8788312d87` |
| `tests/test_engine.py` | 3,237 | `66d02c0e26d16bd4b58b8bf287bb0bd2fbe78280b79641de82502c753458c737` |
| `tests/test_live_xlayer.py` | 1,661 | `bbcef7569bf851d8a20e5e4d50d1813fa208a77eaa295c3256ac19123ec4b241` |
| `tests/test_scheduler.py` | 12,634 | `398a0e284517ab2104e29676ba067308b65c7441a3d6f57ab4df63e0e13964ae` |
| `tests/test_server.py` | 7,778 | `9b8adc8effce2e814ee33a51bd0ed198da00d205eee8a1bd11c9dd96a29d98c1` |

Recompute this inventory and all hashes immediately before staging. A clean candidate list does not replace secret scanning or review of the exact staged files.
