"""Connect to the Chrome instance the candidate enabled in chrome://inspect."""
import os
import re
from pathlib import Path


def personal_endpoint():
    port_file = Path(os.environ['LOCALAPPDATA']) / 'Google/Chrome/User Data/DevToolsActivePort'
    try:
        lines = port_file.read_text(encoding='ascii').splitlines()
    except (OSError, UnicodeError):
        return None
    if len(lines) != 2:
        return None
    port, path = lines
    if not re.fullmatch(r'[0-9]{1,5}', port) or not 0 < int(port) < 65536:
        return None
    if not re.fullmatch(r'/devtools/browser/[a-zA-Z0-9-]+', path):
        return None
    return f'ws://127.0.0.1:{port}{path}'
