"""Record the selected PC resume fingerprint for portable cloud approvals."""
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

def prepare():
    from modules.candidate import resume_metadata, merge_profile
    metadata=resume_metadata()
    merge_profile({'documents':{'resume_sha256':metadata['sha256']}})
    return {'status':'recorded','filename':metadata['filename'],'sha256':metadata['sha256']}

if __name__=='__main__':
    print(prepare())
