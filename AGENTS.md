# Bronstein engineering constraints

- Application checkout belongs in an existing BRONSTEIN/00_SYSTEM/Application folder. Never create a second production root or place generated data under the code checkout.
- Honor applicable parent AGENTS.md and user permissions. Original media is read-only; reference it in place. Never move, delete, overwrite or upload originals or derived media, transcripts, indexes, logs or other private production data.
- No implicit provider calls, model downloads, dependencies or credentials. Use local model paths and get appropriate user authorization for any third-party installation or data transfer.
- Keep mutable application state outside the checkout, use SQLite migrations and never silently reset an index.
- Use subprocess argument arrays, local-only media protocols, atomic generated files, useful error logs and explicit stage states. Preserve source-relative times and raw metadata.
- Maintain source hashing, deduplication, cache/resume, review and source-based rendering tests. Clearly distinguish measurable activity heuristics from editing taste and semantic understanding.
- Keep commits limited to code, tests and generic documentation. Never commit source footage, derived media, model weights, local configuration, credentials or private project details.
- Before expanding UI or integrations, confirm local pipeline tests on actual target hardware and verify representative real-media sync/timing/rotation.
