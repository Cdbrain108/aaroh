"""Check that hosted news reflects the source results, rather than examples."""
import json

from modules import dashboard_export as export


def test_export_preserves_fetched_news(monkeypatch, tmp_path):
    class Store:
        def __init__(self, database): pass
        def classified_jobs(self): return []
        def overview(self): return {'verified': 0}
        def organizations(self): return {'items': []}

    update = {'title': 'New AI research recruitment notice',
              'url': 'https://example.com/recruitment/notice-2026',
              'observed_at': '2026-11-22T00:00:00Z', 'published_at': None}
    monkeypatch.setattr(export, 'DashboardStore', Store)
    monkeypatch.setattr(export, 'get_sqlite_contacts', lambda path: [])
    monkeypatch.setattr(export, 'discovery_projection', lambda: {
        'sources': [], 'contacts': [], 'updates': [update]})
    monkeypatch.setattr('modules.walkin_scout.get_all_walkin_drives', lambda **kwargs: [])
    monkeypatch.setattr('modules.walkin_scout.get_walkin_statistics', lambda **kwargs: {})
    export.sync_jobs(database=tmp_path/'unused.sqlite', output_dirs=[tmp_path/'public'])
    payload = json.loads((tmp_path/'public/discovery.json').read_text(encoding='utf-8'))
    assert payload['updates'] == [update]
