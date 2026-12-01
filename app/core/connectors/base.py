"""Connector interface every platform implements (Phase 3+)."""


class Connector:
    def test_connection(self) -> dict: raise NotImplementedError
    def capabilities(self) -> dict: raise NotImplementedError
    def list_entities(self, type: str) -> list: raise NotImplementedError
    def get_entity(self, id: str) -> dict: raise NotImplementedError
    def update_entity(self, id: str, fields: dict) -> dict: raise NotImplementedError
    def rollback(self, change_id: int) -> bool: raise NotImplementedError
    def export_changes_csv(self) -> str: raise NotImplementedError
