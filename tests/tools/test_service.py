from tools.config import ToolsConfig
from tools.service import ToolService

def test_minimal_catalog():
    service = ToolService(config=ToolsConfig(enabled=True))
    status = service.status_snapshot()
    assert status['enabled'] is True
    assert {row['name'] for row in status['tools']} == {'web_search', 'web_read', 'find_member'}
