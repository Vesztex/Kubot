import pytest

@pytest.fixture
def memory_store(tmp_path):
    from memory.store import MemoryStore
    return MemoryStore(tmp_path / "memory.sqlite3")
