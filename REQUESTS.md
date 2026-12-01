# mspcore change requests

Downstream client packages depend on mspcore (`mspcore>=0.1,<0.2`) but **do not edit it**.
If a client needs something mspcore doesn't do, or something it does wrong, file it here
and work around it locally in the meantime.

Add one entry per request at the bottom of the list, using this shape:

```
## <short title>
- **From:** <package name>
- **Date:** YYYY-MM-DD
- **Kind:** bug | feature | docs
- **Need:** what the client needs, with a minimal example or payload shape
- **Workaround in place:** what the client does for now (file/function)
- **Status:** open
```

Rules:

- Don't paste credentials, tenant URLs, customer names or real payloads. Use sanitised
  shapes.
- One request per entry. Don't edit other packages' entries; add a comment line under one
  instead.
- The mspcore maintainer updates **Status** (`accepted`, `released in 0.1.x`, `declined:
  <reason>`).

---

<!-- requests go below this line -->

## FromDictMixin: match acronym suffixes like `companyID`
- **From:** autotaskpy
- **Date:** 2026-12-01
- **Kind:** feature
- **Need:** Autotask spells reference fields with an upper-case `ID` (`companyID`, `queueID`, `ticketID`). `camel_case("company_id")` gives `companyId`, so every such field needs `model_field(alias=...)`. A case-insensitive fallback in `_find_key` (or trying a `...ID` variant) would remove ~60 aliases. Payload shape: `{"id": 1, "companyID": 7, "queueID": 8}`.
- **Workaround in place:** `autotaskpy/models/base.py` `ref(alias)` helper = `model_field(alias=..., default=None)`.
- **Status:** open

## FromDictMixin: keep the raw payload on the instance
- **From:** autotaskpy
- **Date:** 2026-12-01
- **Kind:** feature
- **Need:** Wide entities (Autotask CIs have 150+ fields, plus `userDefinedFields`) only declare the common fields, so callers need the original dict. An opt-in `raw` field populated by `from_dict` would save each client re-implementing it.
- **Workaround in place:** `autotaskpy/models/base.py` `AutotaskModel.from_dict` sets `obj.raw = dict(data)`.
- **Status:** open
