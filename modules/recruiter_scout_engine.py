"""Public-source contact discovery; no guessed addresses or outbound messages."""
from modules.evidence_discovery import discovery_projection

COMPANY_KNOWLEDGE_BASE = {}


def execute_recruiter_harvest_and_telegram_digest():
    contacts = discovery_projection()['contacts']
    return {'contacts': contacts, 'total': len(contacts), 'messages_sent': 0}
