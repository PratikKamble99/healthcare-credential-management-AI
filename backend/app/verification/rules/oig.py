"""The `oig_exclusion` check (PRD F3): is the employee on the OIG exclusion list?

Pure code over `app.registries.oig.find()`. NPI on the list → fail. Same first and last
name but no NPI match → unknown (a person must decide). List never loaded or older than
`MAX_LIST_AGE` → unknown: an outdated list can never pass anyone.
"""

from datetime import datetime, timedelta

from app.registries.oig import ExclusionMatch
from app.verification.domain import Check

MAX_LIST_AGE = timedelta(days=45)  # OIG publishes monthly; one missed refresh is tolerated


def oig_check(match: ExclusionMatch, *, now: datetime) -> Check:
    if match.loaded_at is None:
        return Check("oig_exclusion", "gov_api", "unknown", {"reason_code": "list_not_loaded"})
    if now - match.loaded_at > MAX_LIST_AGE:
        return Check("oig_exclusion", "gov_api", "unknown", {"reason_code": "list_stale"})
    if match.npi_match:
        return Check("oig_exclusion", "gov_api", "fail", {"reason_code": "npi_excluded"})
    if match.name_match:
        return Check("oig_exclusion", "gov_api", "unknown", {"reason_code": "name_match"})
    return Check("oig_exclusion", "gov_api", "pass")
