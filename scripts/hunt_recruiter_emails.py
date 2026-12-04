"""Retired: heuristic contacts cannot be inserted as verified recruiting evidence."""

def harvest_missing_recruiters(*args, **kwargs):
    raise RuntimeError("Use the shared evidence discovery pipeline; this legacy writer is retired.")

if __name__ == '__main__':
    harvest_missing_recruiters()
