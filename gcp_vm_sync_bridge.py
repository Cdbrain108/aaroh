"""Run the shared evidence-based discovery service. No direct SQL or seed data."""
import asyncio
import argparse
from pathlib import Path
import sys
ROOT = Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
from modules.scout_service import run_cycle, run_forever
if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--once',action='store_true')
    args=parser.parse_args()
    asyncio.run(run_cycle() if args.once else run_forever())
