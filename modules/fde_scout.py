"""Compatibility entry point: discovery uses official sources only."""
import asyncio
from modules.evidence_discovery import run_discovery_cycle


def run_fde_scout():
    return asyncio.run(run_discovery_cycle(force=True))


if __name__ == '__main__':
    print(run_fde_scout())
