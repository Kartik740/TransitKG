"""Nonsecret project profiles and durable eligibility for operator-controlled Gemini keys."""
from pathlib import Path
import re

from transitkg._workspace import ROOT
from ..feed import parse_json, sha
from ..http511 import CredentialError
from .provider import KEY_SLOTS, credential


def inspect_slots(path=ROOT / ".env"):
    keys, status = {},{}
    for slot in KEY_SLOTS:
        try:
            keys[slot] = credential(path,slot=slot)
            status[slot] = "CONFIGURED"
        except CredentialError as exc:
            status[slot] = str(exc)
    for slot,value in keys.items():
        if list(keys.values()).count(value)>1:
            status[slot] = "DUPLICATE_CREDENTIAL"
    return {s:k for s,k in keys.items() if status[s]=="CONFIGURED"},status


def evidence(path, receipt):
    if not isinstance(receipt,dict) or set(receipt)!={"file","sha256"}:
        raise ValueError("VERIFICATION_EVIDENCE_REQUIRED")
    data = (path.parent / receipt["file"]).read_bytes()
    if not data.strip() or sha(data)!=receipt["sha256"]:
        raise ValueError("VERIFICATION_EVIDENCE_MISMATCH")


class Projects:
    """Optional operator-verified configuration. Unknown slots always share a ledger."""
    def __init__(self,path=None):
        self.slots, self.projects, self.distribute = {},{},False
        if not path:
            return
        path = Path(path)
        cfg = parse_json(path.read_bytes())
        evidence(path,cfg.get("dashboard_evidence"))
        self.projects = cfg["projects"]
        for project,profile in self.projects.items():
            if (not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]|[0-9]{5,20}",project)
                    or set(profile)!={"tier","rpm","tpm","rpd"} or profile["tier"]!="Free"
                    or any(type(profile[k]) is not int or profile[k]<1 for k in ("rpm","tpm","rpd"))):
                raise ValueError("INVALID_FREE_PROJECT_PROFILE")
        for s,project in cfg["slots"].items():
            if s not in map(str,KEY_SLOTS) or project not in self.projects:
                raise ValueError("INVALID_SLOT_MAPPING")
            self.slots[int(s)] = project
        if cfg.get("distribution_authorization"):
            evidence(path,cfg["distribution_authorization"])
            self.distribute = True

    def project(self, slot):
        return self.slots.get(slot,"shared")

    def choose(self, store, slots, current, now, limits, estimate, auth_fallback):
        home = self.project(current)
        restriction = store.restriction(current,home)
        if restriction in ("PERMISSION_OR_BILLING","BILLING_REQUIRED"):
            return None
        options = []
        for slot in [current,*(s for s in slots if s!=current)]:
            project = self.project(slot)
            same = home==project
            auth = auth_fallback and restriction=="AUTHENTICATION_FAILED"
            independent = self.distribute and not same and home!="shared" and project!="shared"
            if slot != current and not (auth or independent):
                continue
            if store.restriction(slot,project):
                continue
            profile = self.projects.get(project,{"rpm":3,"tpm":100000,"rpd":20})
            bound = [min(getattr(limits,k),profile[k]) for k in ("rpm","tpm","rpd")]
            delay = store.rate_delay("gemini",now,*bound,estimate,project=project if self.distribute else None)
            if delay is not None:
                options.append((delay,len(options),slot,project))
        return min(options) if options else None
