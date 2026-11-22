"""Сочетания прав временного клиента и запрошенных при входе разрешений."""

from typing import NamedTuple

import pytest

BOT = "bot"
UPPER_BOT = "BOT"
READ = "read"
BOT_ADMIN = "bot_admin"


class ScopeCase(NamedTuple):
    """Задаёт права в реестре, параметр входа и точный scope в ответе и JWT.

    None означает отсутствие поля в JSON. В этом случае порядок и регистр задаёт реестр.
    """

    registered: list[str]
    requested: str | None
    issued: str


DECISION_SCOPES = (
    pytest.param(ScopeCase([BOT], UPPER_BOT, UPPER_BOT), id="uppercase-request"),
    pytest.param(ScopeCase(["BoT"], BOT, BOT), id="mixed-registry"),
    pytest.param(ScopeCase([UPPER_BOT], UPPER_BOT, UPPER_BOT), id="uppercase-both"),
)
"""Владелец запрашивает чтение общего пространства с токеном реального клиента.

- Если в реестре bot, запрос BOT должен дать JWT с BOT и разрешить чтение.
- Если в реестре BoT, запрос bot должен дать JWT с bot и разрешить чтение.
- Если обе стороны используют BOT, обязательное право bot также выполнено.
"""

MULTIPLE = ScopeCase(["BoT", "ReAd"], "READ bOt", "READ bOt")
ALL_GRANTED = ScopeCase(["Read", "BoT"], None, "Read BoT")
ORIGINAL = ScopeCase([BOT, READ], "bot read", "bot read")

DENIED_SCOPES = (
    pytest.param(
        ScopeCase([BOT_ADMIN], BOT_ADMIN, BOT_ADMIN), [BOT_ADMIN], id="prefix"
    ),
    pytest.param(ScopeCase([READ], READ, READ), [READ], id="no-bot"),
    pytest.param(ORIGINAL, [READ], id="revoked-bot"),
    pytest.param(ORIGINAL, [BOT], id="revoked-read"),
)
"""Вход разрешён, но фильтрация должна вернуть 401 и SERVICE_INVALID.

- Права bot_admin и read не дают обязательного права bot.
- После выдачи JWT с bot и read удаление любого из них лишает токен силы.
"""
