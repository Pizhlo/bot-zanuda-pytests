"""Операции, параметры согласованности и ошибки атрибутов решений."""

from itertools import product
from uuid import uuid4

import pytest

from parameters.auth_service import decisions as decision_params
from src.common import fields
from src.models.decision import Consistency, DecisionReasonCode
from src.models.space import SpaceType

VALIDATE_REQUEST = "validate_request"

SUPPORTED = (
    (
        fields.ResourceType.SPACE,
        (
            fields.Operation.CREATE,
            decision_params.READ,
            fields.Operation.UPDATE,
            fields.Operation.DELETE,
        ),
    ),
    (
        fields.ResourceType.NOTE,
        (
            fields.Operation.CREATE,
            decision_params.READ,
            fields.Operation.UPDATE,
            fields.Operation.DELETE,
        ),
    ),
    (
        fields.ResourceType.REMINDER,
        (
            fields.Operation.CREATE,
            decision_params.READ,
            fields.Operation.UPDATE,
            fields.Operation.DELETE,
            decision_params.STOP,
        ),
    ),
    (
        decision_params.MEMBER,
        (decision_params.ADD, decision_params.EDIT, decision_params.REMOVE),
    ),
)
ALL_ACTIONS = (
    fields.Operation.CREATE,
    decision_params.READ,
    fields.Operation.UPDATE,
    fields.Operation.DELETE,
    decision_params.STOP,
    decision_params.ADD,
    decision_params.EDIT,
    decision_params.REMOVE,
)


UNSUPPORTED_ACTION_CASES = tuple(
    (kind, action)
    for (kind, supported), action in product(SUPPORTED, ALL_ACTIONS)
    if action not in supported
)
"""Несовместимые сочетания действия и типа ресурса дают HTTP 400 Bad Request.

- Для пространства или заметки недопустимы stop, add, edit и remove.
- Для напоминания недопустимы add, edit и remove.
- Для участника недопустимы create, read, update, delete и stop.

Ответ с кодом invalid_request указывает путь checks[0].action.name. Идентификатор
решения отсутствует.
"""


INVALID_ATTRIBUTE_CASES = (
    pytest.param(
        fields.ResourceType.NOTE,
        fields.Operation.CREATE,
        {},
        {},
        "checks[0].resource.attributes.space_id is required for note/reminder create and member actions",
        VALIDATE_REQUEST,
        id="note-without-space",
    ),
    pytest.param(
        fields.ResourceType.REMINDER,
        fields.Operation.CREATE,
        {},
        {},
        "checks[0].resource.attributes.space_id is required for note/reminder create and member actions",
        VALIDATE_REQUEST,
        id="reminder-without-space",
    ),
    pytest.param(
        decision_params.MEMBER,
        decision_params.REMOVE,
        {},
        {},
        "checks[0].resource.attributes.space_id is required for note/reminder create and member actions",
        VALIDATE_REQUEST,
        id="member-without-space",
    ),
    pytest.param(
        fields.ResourceType.SPACE,
        fields.Operation.CREATE,
        {},
        {},
        "checks[0].resource.attributes.space_type is required for space:create",
        VALIDATE_REQUEST,
        id="space-without-kind",
    ),
    pytest.param(
        fields.ResourceType.SPACE,
        fields.Operation.CREATE,
        {},
        {fields.SPACE_TYPE_FIELD: "private"},
        "checks[0].resource.attributes.space_type must be shared or personal",
        VALIDATE_REQUEST,
        id="unknown-space-kind",
    ),
    pytest.param(
        fields.ResourceType.SPACE,
        decision_params.READ,
        {},
        {fields.SPACE_TYPE_FIELD: SpaceType.PERSONAL},
        "checks[0].resource.attributes.space_type is only supported for space:create",
        VALIDATE_REQUEST,
        id="kind-on-space-read",
    ),
    pytest.param(
        fields.ResourceType.NOTE,
        decision_params.READ,
        {},
        {fields.SPACE_TYPE_FIELD: SpaceType.SHARED},
        "checks[0].resource.attributes.space_type is only supported for space:create",
        VALIDATE_REQUEST,
        id="kind-on-note-read",
    ),
    pytest.param(
        fields.ResourceType.SPACE,
        fields.Operation.DELETE,
        {},
        {fields.SPACE_ID_FIELD: str(uuid4())},
        "checks[0].resource.attributes.space_id must be a nonzero UUID and is not supported for space resources",
        VALIDATE_REQUEST,
        id="parent-on-space-delete",
    ),
    pytest.param(
        fields.ResourceType.NOTE,
        fields.Operation.UPDATE,
        {},
        {},
        "checks[0].action.attributes.field_mask must be nonempty for update",
        VALIDATE_REQUEST,
        id="missing-mask",
    ),
    pytest.param(
        fields.ResourceType.REMINDER,
        fields.Operation.UPDATE,
        {fields.FIELD_MASK_FIELD: []},
        {},
        "checks[0].action.attributes.field_mask must be nonempty for update",
        VALIDATE_REQUEST,
        id="empty-mask",
    ),
    pytest.param(
        fields.ResourceType.SPACE,
        fields.Operation.UPDATE,
        {fields.FIELD_MASK_FIELD: [""]},
        {},
        "checks[0].action.attributes.field_mask must contain nonempty field names",
        "decode_request",
        id="empty-field",
    ),
    pytest.param(
        fields.ResourceType.NOTE,
        decision_params.READ,
        {fields.FIELD_MASK_FIELD: [fields.TITLE_FIELD]},
        {},
        "checks[0].action.attributes.field_mask is only supported for update",
        VALIDATE_REQUEST,
        id="mask-on-read",
    ),
    pytest.param(
        fields.ResourceType.REMINDER,
        decision_params.STOP,
        {fields.FIELD_MASK_FIELD: [fields.TITLE_FIELD]},
        {},
        "checks[0].action.attributes.field_mask is only supported for update",
        VALIDATE_REQUEST,
        id="mask-on-stop",
    ),
    pytest.param(
        fields.ResourceType.SPACE,
        decision_params.READ,
        {fields.ROLE_FIELD: "viewer"},
        {},
        "checks[0].action.attributes.role is only supported for member add/edit",
        VALIDATE_REQUEST,
        id="role-on-read",
    ),
    pytest.param(
        fields.ResourceType.NOTE,
        fields.Operation.CREATE,
        {},
        {"members": [], fields.SPACE_ID_FIELD: str(uuid4())},
        "checks[0].resource.attributes contains an unknown field",
        "decode_request",
        id="members-on-note-create",
    ),
)
"""Владелец передаёт недопустимые атрибуты в первой проверке. Сервис возвращает
HTTP 400 Bad Request с кодом invalid_request, путём внутри checks[0] и request_id.
В ответе нет decision_id. Этап в аудите зависит от нарушения.

- При разборе JSON (decode_request) отклоняются пустое имя поля в маске изменения
  пространства и неизвестный атрибут members при создании заметки с верным space_id.
- При проверке операции (validate_request) для создания заметки или напоминания
  и удаления участника обязателен space_id. При удалении пространства он запрещён.
- Для создания пространства обязателен space_type со значением shared или personal.
  Значение private при создании и любой переданный тип при чтении пространства
  или заметки отклоняются на этапе validate_request.
- На том же этапе отклоняются изменение заметки без field_mask, изменение напоминания
  с пустой маской, маска при чтении заметки или остановке напоминания и роль
  при чтении пространства.
"""


DECISION_OPTION_CASES = (
    pytest.param(
        {
            fields.INCLUDE_REASONS_FIELD: False,
            fields.CONSISTENCY_FIELD: Consistency.HIGHER_CONSISTENCY,
        },
        (),
        id="consistent-without-reasons",
    ),
    pytest.param(
        {
            fields.INCLUDE_REASONS_FIELD: True,
            fields.CONSISTENCY_FIELD: Consistency.MINIMIZE_LATENCY,
        },
        (DecisionReasonCode.ALLOWED_FOR_REGISTERED_USER,),
        id="low-latency-with-reasons",
    ),
)
"""Редактор запрашивает создание общего пространства с разными параметрами ответа.

- higher_consistency и include_reasons=false: 200 OK, allow без объяснения.
- minimize_latency и include_reasons=true: 200 OK, allow с причиной allowed_for_registered_user.
"""
