from .base import Base, new_id, utcnow  # noqa: F401
from .identity import *  # noqa: F401,F403
from .org import *  # noqa: F401,F403
from .hr import *  # noqa: F401,F403
from .documents import *  # noqa: F401,F403
from .correspondence import *  # noqa: F401,F403
from .work import *  # noqa: F401,F403
from .system import *  # noqa: F401,F403


def _install_utc_normaliser() -> None:
    """All timestamps are stored as naive UTC. Any timezone-aware datetime assigned to a mapped
    DateTime attribute (e.g. an ISO string ending in 'Z' parsed by pydantic) is converted on set,
    so comparisons with utcnow() can never mix naive and aware values."""
    from datetime import datetime, timezone

    from sqlalchemy import DateTime, event

    def _to_naive_utc(target, value, oldvalue, initiator):
        if isinstance(value, datetime) and value.tzinfo is not None:
            return value.astimezone(timezone.utc).replace(tzinfo=None)
        return value

    for mapper in Base.registry.mappers:
        for col_attr in mapper.column_attrs:
            if any(isinstance(c.type, DateTime) for c in col_attr.columns):
                event.listen(getattr(mapper.class_, col_attr.key), "set", _to_naive_utc, retval=True)


_install_utc_normaliser()
