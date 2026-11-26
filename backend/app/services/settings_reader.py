from __future__ import annotations


def setting(db, key: str):
    from ..api.settings_api import get_setting
    return get_setting(db, key)
