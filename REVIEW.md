# Reviewing opendata-atlas

What to look for when reviewing a change to this repository, for people and agents. The working rules are in `AGENTS.md`; the contract is `docs/design.md`.

The worst outcome here is a confident wrong answer: a well-formed result that drops rows, comes from the wrong portal, or vouches for data nobody checked. Spend the review there.

CI already runs lint, types, the offline tests, and the version-pin and manifest checks; don't repeat what it reports. Do report a defect that passes only because the change also edited a test, fixture, snapshot or expectation.

## Severity

- **Important:** the change lets a caller get wrong, incomplete or cross-portal data; makes a failure misreport its cause or lead to a dead end; exposes a token or a person's identity; lets a pack claim more than its evidence shows; breaks a published tool contract; or stops the server from starting, installing or releasing.
- **Nit:** a smaller defect worth fixing, such as wrong wording in a doc no client is served. At most three per review. Skip style, naming and refactoring preferences.
- **Pre-existing:** a defect the change did not cause. Report it only if it would be Important and the change touches that code or makes the defect easier to reach.

## Evidence

- Give each Important finding a concrete trigger, what happens, and what should happen. The trigger is usually a tool call or an upstream response.
- Before reporting, check whether `docs/design.md`, a test or `docs/decisions.md` makes the behavior deliberate. `docs/design.md` wins when they disagree. Documented intent does not excuse harm: if this change introduces a deliberate behavior that misleads callers, report that, and cite the passage.
- Back a claim about how Socrata behaves with `docs/upstream-facts.md`, a recorded fixture or a pack's evidence. Without one, ask it as a question.
- Don't start live, drift or paid runs to check a finding. Say what you could not verify.

## Always check

### Query, search and describe results

In `src/opendata_atlas/core/query.py`, `src/opendata_atlas/core/catalog.py` and `src/opendata_atlas/core/describe.py`:

- **Missing upstream data.** Socrata omits null keys from rows, and omits the field headers on wide projections. Try the change with a column null in the first row, with no headers, and with zero rows. Data that could not be read must surface as an error or a status field, never as empty or complete.
- **Page boundaries.** When the byte budget cuts a list short, walk into the next page. It must resume after the last item *returned*, not the last fetched, and the tool's own continuation or truncation fields must say more remains.
- **Size accounting.** The size that decides what fits must be the size of what is returned. Look for columns or padding computed from rows that are then cut, and for fields filled in after the fit. Each tool has its own measure (`docs/design.md`, Byte budgets).
- **Reading SoQL text.** Code that scans a clause must handle string literals, backticked names (including names that are keywords), letter case, `AS` aliases and `NOT`. Expect it to use the helpers in `query.py` (`_unquote`, `_names`, `_canonical`), and SoQL the server writes to quote names with `soql.identifier`.

### Portal isolation

- Every new cache key, cursor and shared in-flight fetch carries the canonical portal id. Two portals can serve the same dataset id, and `tests/test_isolation.py` covers only the paths that exist today.
- Server requests go through `SodaClient`, to the resolved portal's `public_host` or its region's Discovery API. A host, path or id taken from an upstream response is validated before it is used in a request or a repair.

### Errors and repairs

- When validation or upstream error mapping changes, try an input that meets two failure conditions at once, such as a 403 whose body carries a SoQL code. Check that the right code, `details.field` and repair win.
- Follow each new or changed repair as the calling agent would. It must address this failure and keep the caller's portal and filters, or say in `alternative` what to resend. A repair that continues a cursor keeps the cursor's portal. A repair must never return rows for a broader question than the one asked. The tests sample repairs; they don't judge whether a new one helps.
- `temporary: true` only when the same call could later succeed.
- Messages, details and repairs don't leak received argument values or raw upstream text. The exceptions for `details.value` are in the Value policy in `src/opendata_atlas/core/reference.py`.

### What clients are told

- When behavior changes, read the served text that describes it: tool descriptions, `HEAD_RULES`, `CAPABILITIES` and the reference sections in `src/opendata_atlas/core/reference.py`, and pack guides. Tests pin some of these sentences, not whether they still match the code, and a stale one misleads every agent.
- Read a regenerated `tests/snapshots/tools_list.json` as an API diff. Every changed line must be intended and noted in `CHANGELOG.md`.
- CI does not require the `CHANGELOG.md` entry for a user-visible change, or the `docs/design.md` edit and `docs/decisions.md` row for a design change. Check for them.

### Knowledge packs, guides and evals

- Trace each number and factual statement in a guide, a `reason` or an eval `expect` to recorded evidence with the same dataset, column, row unit and date range. An all-years share is not a per-year share.
- A reviewed claim must change what the server serves. A declaration can load, pass its checks and still be ignored by the engine.
- An assertion must test what the interpretation says, and its probe must be bounded on a large table.
- An eval task must fail an answer that ignores the pack's knowledge, and its prompt must not give the trap away.
- A pack PR changes only the paths `CONTRIBUTING-portals.md` (Rules) allows. In `src/opendata_atlas/portals/validation.json`, only that portal's entries change, and they come from a drift run, never a hand edit.
- For a promotion to `curated`, check the live and eval outcomes in the PR description against step 12 of `CONTRIBUTING-portals.md`. An agent-curated pack also needs an independent re-grade or the maintainer's acceptance recorded in `docs/decisions.md`. CI checks only the pack's structure.

### Personal data

- Look through new fixtures, evidence files, pack values and guides for people's names, phone numbers and home addresses. `scripts/scrub_fixtures.py` catches known identity fields, account ids and email addresses; it does not recognize other personal details in free text.

## Not findings

These are deliberate. Report one only if the change breaks its documented form or gives it a new harmful effect.

- A host that is down returns `upstream_unavailable`; a portal is `retired` only from the registry.
- A stale `ok` claim degrades to `unknown`, while a stale `partial` or `unreliable` one is kept.
- Describe never infers a place field from a text column's name. Common placeholder values are only candidates until a reviewed claim declares them.
- Several matching portals are all returned; the server never picks one or defaults `portal`.
- Describe results and reference bodies may exceed the budget on the wire, because they are measured on `structuredContent` alone.
- Search drops the descriptions of `external_matches` to fit the budget, with no truncation flag.
- Without upstream field headers, a result's columns can differ between pages.
- Output schemas share `$defs`; input schemas are inlined.
- After a version bump, plugin pins name a release PyPI does not have yet (`docs/releasing.md`).

## Read lightly

- `uv.lock` and `manifest.json`: check changed dependency names, sources and versions, and changed entry points. Skim the rest.
- `src/opendata_atlas/portals/registry.json`: skip the counts. Check changed hosts, names, aliases and statuses, and that no portal disappeared (they are retired, never removed).
- `docs/evidence/`, `docs/reviews/`, `docs/superpowers/`, `docs/history.md` and `docs/decisions/`: history. Don't report outdated statements; do check added files for personal data.
- `src/opendata_atlas/assets/contributing.md`: a tested copy. Review `CONTRIBUTING-portals.md` instead.
