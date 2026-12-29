"""Which CRM a contact came from, whatever route brought it here.

A person can arrive by CRM sync or webhook (provider ``squid-crm``), or in an
audience built from the CRM (provider ``audience-squid-crm``). It is the same
person under the same id, so a deletion in the CRM has to reach both.
"""

from __future__ import annotations

from typing import Optional

# Provider ids that were renamed; rows saved before a rename keep the old id.
PROVIDER_ALIASES = {"squid": "squid-crm"}
CRM_PROVIDERS = ("squid-crm", "leadconnector")
AUDIENCE_PREFIX = "audience-"
# Contacts of a voice session carry an id chosen by the calling application,
# which is the CRM id when that application works on CRM people.
VOICE_SESSION = "voice-session"


def crm_source(provider: Optional[str]) -> Optional[str]:
    """``squid-crm`` for ``squid``, ``squid-crm`` and audiences of either;
    ``None`` when the contact did not come from a CRM Voxora connects to."""
    name = (provider or "").strip().lower()
    if name.startswith(AUDIENCE_PREFIX):
        name = name[len(AUDIENCE_PREFIX) :]
    name = PROVIDER_ALIASES.get(name, name)
    return name if name in CRM_PROVIDERS else None
