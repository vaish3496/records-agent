# Backward compatibility for policy changes

Firms already onboarded must never break when the policy schema grows for a new firm. This is the
agreed design. Parts of it are **not implemented yet** (see "Status"); follow it whenever the schema
or `policy.py` is changed.

## The master schema

- The master config is `ExecutionPolicy` in `src/records_agent/policy.py`, in code only. There is
  no separate defaults JSON file.
- Every field is optional. A firm's policy file sets only what that firm needs; everything else
  falls back to the default in the master schema.
- Defaults are **today's behaviour**:
  - A rule that is naturally "off" defaults to `None`, and the enforcement code skips the check when
    the value is `None`.
  - A rule that already has a baseline for every firm keeps that baseline as its default
    (e.g. `minCallSpacingHours: 1`).
  - A field with no baseline gets the default that **blocks** the action, never the one that lets
    it through.

Agreed defaults:

| Field | Default | Meaning |
|---|---|---|
| `approval` | `{"approvers": "task_author"}` | The person who assigned the task must approve every draft |
| `allowCompletion` | `false` | The agent never closes tasks |
| `faxOnlyContacts` | `[]` | No fax-only contacts |
| `minCallSpacingHours` | `1` | Today's baseline |
| `minVoicemailSpacingHours` | `0` | No voicemail spacing |
| Any new field | `None` (or a blocking default if there is no "off") | The rule doesn't apply to firms that don't set it |

- A **missing or invalid** policy file still blocks every send, call and completion for the firm
  (current behaviour, unchanged). An empty file `{}` is the deliberate way to say "use all the
  defaults".
- Unknown keys stay rejected (`extra="forbid"`), so typos are caught.

## What may change, and what may not

| Allowed | Not allowed |
|---|---|
| Add a new optional field | Rename or remove a field |
| Add a new accepted value or format to an existing field | Change what an existing value or format means |
| Add an optional key inside an existing object | Make an optional field required |
| Translate an old format into a newer one internally | Narrow what is accepted, or reject a format that was accepted before |
| | Change the default of an existing field (it changes every firm that relies on it) |

If a requirement seems to need a "not allowed" change, add a new field or a new format instead, and
discuss it with the user.

## Several formats for one field

When a new firm needs more than a field's current format can express, add a **new format next to
the old ones**. The code checks which format a firm's file uses and runs the matching logic. Old
formats are accepted forever; nobody has to rewrite their file.

Example, `approval`:

```json
"approval": "assigning_paralegal"                                   // format 1: shorthand string
"approval": {"approvers": "case_team", "roles": ["Paralegal"]}      // format 2: one rule
"approval": {"default": {...rule...},                               // format 3 (future): per recipient
             "byRelationship": {"Insurance Carrier": {...rule...}}}
```

- Distinguish formats by shape (string vs object, or which keys are present), never by guessing.
  In pydantic this is a union type; make sure each format validates only as itself.
- Where possible, translate older formats to the newest one at load time, so the enforcement code
  has one path. `"assigning_paralegal"` already works this way (it becomes a `task_author` rule
  with role `Paralegal`).
- The translation must not change behaviour: format 2 behaves as format 3 with only `default` set.

## The approval fingerprint

Approvals are tied to a fingerprint that includes part of the policy (today the `approval` and
`faxOnlyContacts` keys, in `approved_payload`). Changing the fingerprint cancels approvals
already given, so:

- Existing firms' fingerprints must stay **byte-for-byte identical** after any schema change.
  Adding a field must not add a `None` (or a default) to every firm's fingerprint.
- When adding a field to the fingerprint, include it only when the firm sets it.
- Translating an old format to a newer one internally must not change the fingerprint either:
  fingerprint the firm's value as written, or prove it's identical. This is why
  `"assigning_paralegal"` is kept as a string.

## Rollout order

1. Ship the code that understands the new field or format (with tests). Existing files are unchanged.
2. Only then set the new field in the firm's policy file and validate it.

The other way round, the firm's file contains a key the running code rejects, and the whole firm is
blocked.

## Tests every schema change needs

Before writing them, take a quick before/after diff with `scripts/snapshot_firms.py` (see SKILL.md,
"Checking your work"); it shows at once whether any existing firm's rules, fingerprint or approvers
moved. Then, in `tests/test_execution_safety.py`, alongside the rule's own tests:

- **Existing firms unchanged:** load each current firm's policy file (`policies/*.json`) and check
  it gives the same decisions as before (approval needed or not, who's eligible, call spacing,
  completion, fax-only).
- **Fingerprints unchanged:** the approval fingerprint for each existing firm's policy is the same
  as before the change (pin the expected value).
- **Defaults:** a policy with only defaults (`{}`) behaves as the table above says.
- **Every format accepted:** each old format of a changed field still validates and behaves as
  before; old-format tests are never deleted.
- **New field unset = off:** with the field absent, the new check never blocks.

## Status

Not implemented yet (as of 2026-11-22):

- `approval`, `allowCompletion` and `faxOnlyContacts` are still **required** in `ExecutionPolicy`.
  Making them optional with the defaults above is itself backward compatible, because every
  existing file sets all three. `{}` is invalid until then.
- The fingerprint takes the `approval` and `faxOnlyContacts` values from the loaded rules, including
  defaults. It's safe today because both are always set, but it must switch to "only keys the firm
  set" before either can be left out or before a defaulted field joins it.
- The "existing firms unchanged" and "fingerprints unchanged" tests don't exist yet.

Do these as the first step of the next schema change, and only with the user's go-ahead.
