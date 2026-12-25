# AI runbook: create or update local naming

This runbook is for the AI assistant when a user asks to create a local naming
file, or when convert mode reports terms it does not recognize. Local naming
(`user/local_naming.txt` for the user's override) is the only place user terms
and aliases live. It does not change formulas or
report layout, so it needs no lock or approver.

## What to ask the user

Ask only when a term is unknown or ambiguous. Show the term and the line number
from the convert report, and offer the canonical term you believe it means:

- "`pabrik` on line 4: should this map to `manufacturer` (instrument maker)?"
- If one user word could mean two different canonical terms, list both and ask
  which one the user means.
- If the user gives a document or TXT sample with many terms, ask for the full
  list of words they use if it is not clear from the sample.

Do not guess silently. Never invent aliases the user did not confirm.

## Procedure

1. Collect the user's sample TXT, a list of terms, or the convert report:

   ```bash
   python scripts/run.py data.txt --convert --out data.canonical.txt
   ```

   The JSON output lists `unknown_terms[]` with `line`, `term`, `context`
   (`key`, `table header`, `table row label`, `component field`, `profile`).

2. Decide the namespace for each alias:
   - top level: core input keys
   - `[table]`: core table columns (`setpoint`, `uut`, `standard`)
   - `[values]`: enum values (`deviation`, `correction`, `linear`, `nearest`,
     `simple`, `guardband`)
   - `[component]`: component fields (`name`, `type`, `value`, `divisor`, `c`,
     `dof`, `domain`, `standard`)
   - `[<profile>]`: profile input keys (e.g. `[time]` for `frequency`,
     `display_seconds`, ...)
   - `[<profile>.table]`: profile table words and row labels (e.g.
     `[time.table]`)

3. Write or update the file with one line per canonical term:

   ```text
   manufacturer = merek, merk, pabrik
   [component]
   divisor = pembagi
   [time]
   frequency = freq
   [time.table]
   standard = std
   ```

4. Validate with convert mode. Repeat until `ok` is true and `unknown_terms` is
   empty. Then run the pipeline (`run.py`) to confirm parsing succeeds.

## Placement and sharing

- The skill ships no alias default. The user's alias file is
  `user/local_naming.txt` inside the skill folder; it is loaded automatically
  when present. A file beside the input TXT or passed with `--local-naming`
  also works and takes precedence.
- For a user who works in another folder or session, return the completed
  `local_naming.txt` content so the user can save it as `user/local_naming.txt`
  or beside their data.
- For your own legacy TXT files, keep your aliases in `user/local_naming.txt`;
  that file is user-owned and preserved across updates.
- If the user adds a term that belongs to a new profile not installed in their
  instance, tell them the profile's `terms` block is needed before those aliases
  can be validated.

## Done criteria

- `run.py --convert` reports `ok: true`, no unknown terms.
- The canonical output parses (`txt_input.py --check`) and computes with the
  user's data.
- Any unresolved or ambiguous term was asked to the user; no term was guessed.
