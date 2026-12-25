"""The single error envelope (docs/design.md: Errors) and the upstream → envelope mapping.

Tool failures carry `ErrorEnvelope` in `structuredContent` with `isError: true`.
Resource failures carry the same envelope in JSON-RPC `error.data`, with only
`code`/`message` renamed to `machine_code`/`human_message` (see `to_jsonrpc_data`).
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


class ErrorCode(StrEnum):
    NO_SUCH_COLUMN = "no_such_column"
    COLUMN_NOT_GEOGRAPHIC = "column_not_geographic"
    SOQL_SYNTAX_ERROR = "soql_syntax_error"
    DATASET_NOT_FOUND = "dataset_not_found"
    DATASET_NOT_QUERYABLE = "dataset_not_queryable"
    APP_TOKEN_REJECTED = "app_token_rejected"
    UPSTREAM_FORBIDDEN = "upstream_forbidden"
    RATE_LIMITED = "rate_limited"
    QUERY_TIMEOUT = "query_timeout"
    CURSOR_EXPIRED = "cursor_expired"
    INVALID_CURSOR = "invalid_cursor"
    ROW_TOO_LARGE = "row_too_large"
    DESCRIBE_TOO_LARGE = "describe_too_large"
    INVALID_ARGUMENT = "invalid_argument"
    UPSTREAM_UNAVAILABLE = "upstream_unavailable"
    REFERENCE_NOT_FOUND = "reference_not_found"
    PORTAL_NOT_FOUND = "portal_not_found"
    PORTAL_NOT_ENABLED = "portal_not_enabled"
    PORTAL_RETIRED = "portal_retired"
    INTERNAL_ERROR = "internal_error"


#: Codes whose same call, unchanged, may succeed later [6.retryability].
TEMPORARY_CODES = frozenset(
    {
        ErrorCode.RATE_LIMITED,
        ErrorCode.QUERY_TIMEOUT,
        ErrorCode.UPSTREAM_UNAVAILABLE,
    }
)


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Repair(_Closed):
    next_step: str
    tool: str
    arguments: dict[str, Any]
    alternative: str | None = None


class ErrorDetails(_Closed):
    field: str | None = None
    fields: list[str] | None = None
    value: Any | None = None
    reason: str
    candidates: list[str] | None = None
    upstream_code: str | None = None
    position: dict[str, int] | None = None


class ErrorEnvelope(_Closed):
    code: ErrorCode
    message: str
    details: ErrorDetails | None = None
    temporary: bool
    retry_after_ms: int | None = Field(default=None, ge=0)
    rate_limit_remaining: int | None = Field(default=None, ge=0)
    repair: Repair | None = None
    request_id: str | None = None
    resource_uri: str | None = None

    def to_wire(self) -> dict[str, Any]:
        """`structuredContent` form: optional fields absent, `retry_after_ms` always present."""
        data = self.model_dump(mode="json", exclude_none=True)
        data["retry_after_ms"] = self.retry_after_ms
        return data

    def to_jsonrpc_data(self) -> dict[str, Any]:
        data = self.to_wire()
        data["machine_code"] = data.pop("code")
        data["human_message"] = data.pop("message")
        return data


class AtlasError(Exception):
    """A semantic failure that crosses the MCP boundary as an `ErrorEnvelope`."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        details: ErrorDetails | None = None,
        retry_after_ms: int | None = None,
        repair: Repair | None = None,
        temporary: bool | None = None,
    ) -> None:
        super().__init__(message)
        is_temporary = code in TEMPORARY_CODES if temporary is None else temporary
        self.envelope = ErrorEnvelope(
            code=code,
            message=message,
            details=details,
            temporary=is_temporary,
            # [6.retryability]: never a delay on a non-temporary error.
            retry_after_ms=retry_after_ms if is_temporary else None,
            repair=repair,
        )


# --------------------------------------------------------------------------
# Upstream (SODA2) failures
# --------------------------------------------------------------------------

#: The code of a query Socrata cannot parse, the one `query.compiler.*` code probed.
_MALFORMED = "query.compiler.malformed"
_STATED_POSITION = re.compile(r" at line (\d+) character (\d+):")


def _soql_position(body: dict[str, Any], soql_code: str) -> dict[str, int] | None:
    """Where in the query it was sent Socrata stopped parsing, when it says.

    Only a malformed query has one, stated after the query quoted in `message`. The position of
    a `query.soql.*` error indexes the text Socrata rewrote, which the agent never sees, so it is
    dropped (docs/upstream-facts.md: SoQL error positions).
    """
    data = body.get("data")
    query = data.get("query") if isinstance(data, dict) else None
    message = body.get("message")
    if soql_code != _MALFORMED or not isinstance(query, str) or not isinstance(message, str):
        return None
    # Skip the quoted query, whose own text could look like a position.
    _, quoted, stated = message.partition(f'"{query}"')
    match = _STATED_POSITION.match(stated) if quoted else None
    if match is None:
        return None
    line, column = (_nonnegative_int(group) for group in match.groups())
    if line is None or column is None:
        return None
    return {"line": line, "column": column}


_SOQL_CODE = re.compile(r"query\.soql\.[a-z.-]+")
#: Upstream codes are echoed only when they look symbolic [3.sec-sanitize].
_SYMBOLIC = re.compile(r"[a-z0-9_.-]{1,64}")


def _symbolic(value: Any) -> str | None:
    return value if isinstance(value, str) and _SYMBOLIC.fullmatch(value) else None


def _soql_code(body: dict[str, Any]) -> str | None:
    """SODA2 puts the code in `errorCode`, `code`, or only inside `message` text."""
    for key in ("errorCode", "code"):
        value = _symbolic(body.get(key))
        if value is not None and (value.startswith("query.soql.") or value == _MALFORMED):
            return value
    match = _SOQL_CODE.search(str(body.get("message", "")))
    return _symbolic(match.group(0)) if match else None


def _nonnegative_int(value: Any) -> int | None:
    raw = str(value).strip()
    if not raw.isascii() or not raw.isdecimal():
        return None
    try:
        return int(raw)
    except ValueError:
        # Python also rejects decimal strings beyond its integer conversion limit.
        return None


def _retry_after_ms(headers: dict[str, str]) -> int | None:
    raw = next((v for k, v in headers.items() if k.lower() == "retry-after"), None)
    seconds = _nonnegative_int(raw)
    return seconds * 1000 if seconds is not None else None


def is_app_token_rejection(body: dict[str, Any] | None) -> bool:
    """True when a 403 body carries Socrata's app-token rejection message.

    The shared predicate for `map_upstream_error` and the dev-only token probe.
    """
    message = str((body or {}).get("message", "")).lower()
    return "app_token" in message.replace(" ", "_")


def map_upstream_error(  # noqa: PLR0911 - one return per upstream failure class
    status: int,
    body: dict[str, Any] | None,
    headers: dict[str, str] | None = None,
    *,
    dataset_id: str | None = None,
    token_configured: bool = False,
    endpoint: Literal["resource", "views", "catalog"] = "resource",
    portal_id: str | None = None,
    portal_name: str | None = None,
) -> AtlasError:
    """Translate a non-2xx SODA2 response into the envelope taxonomy (docs/design.md: Errors).

    `endpoint` matters: SoQL codes mean something only for a /resource query, and a 404 means
    a missing dataset only on a dataset endpoint, not on the catalog.

    `portal_id` is the canonical id of the portal that answered; repairs that call a data
    tool carry it, and without it they are omitted. `portal_name` names it in messages.

    Upstream message text is never echoed verbatim [3.sec-sanitize]; only the
    symbolic upstream code and its position travel in `details`.
    """
    body = body or {}
    headers = headers or {}

    upstream_code = _symbolic(body.get("code"))
    if status in (401, 403):
        # The app-token message has been observed only on 403, so a 401 never claims it (#110).
        if status == 403 and token_configured and is_app_token_rejection(body):
            return AtlasError(
                ErrorCode.APP_TOKEN_REJECTED,
                "The configured Socrata application token was rejected.",
                details=ErrorDetails(
                    reason="The operator must replace or remove SOCRATA_APP_TOKEN.",
                    upstream_code=upstream_code,
                ),
                repair=Repair(
                    next_step="read_auth",
                    tool="atlas_get_reference",
                    arguments={"topic": "errors", "item_id": "authentication"},
                ),
            )
        return AtlasError(
            ErrorCode.UPSTREAM_FORBIDDEN,
            "The upstream service refused access to this resource.",
            details=ErrorDetails(reason="Access denied upstream.", upstream_code=upstream_code),
        )
    if status == 404 and endpoint == "catalog":
        return AtlasError(
            ErrorCode.UPSTREAM_UNAVAILABLE,
            "The catalog service answered with HTTP 404.",
            details=ErrorDetails(reason="Catalog endpoint not found.", upstream_code=upstream_code),
            temporary=False,
        )
    if status == 404:
        name = portal_name or portal_id or "this portal"
        return AtlasError(
            ErrorCode.DATASET_NOT_FOUND,
            f"No public dataset on {name} has this id.",
            details=ErrorDetails(
                field="dataset_id",
                value=dataset_id,
                reason="The id may be stale or belong to another portal.",
            )
            if dataset_id
            else None,
            repair=Repair(
                next_step="browse",
                tool="atlas_search_datasets",
                arguments={"portal": portal_id},
                alternative=f"Only {name} was checked; the id may belong to another portal.",
            )
            if portal_id
            else None,
        )
    if status == 429:
        return AtlasError(
            ErrorCode.RATE_LIMITED,
            "The upstream service throttled this request.",
            retry_after_ms=_retry_after_ms(headers),
        )
    if status >= 500:
        return AtlasError(
            ErrorCode.UPSTREAM_UNAVAILABLE,
            "The upstream service failed to answer.",
            details=ErrorDetails(reason=f"Upstream HTTP {status}.", upstream_code=upstream_code),
            retry_after_ms=_retry_after_ms(headers),
        )
    soql_code = _soql_code(body) if endpoint == "resource" and 400 <= status < 500 else None
    if soql_code is not None:
        if soql_code.endswith("no-such-column"):
            return AtlasError(
                ErrorCode.NO_SUCH_COLUMN,
                "A referenced column does not exist in this dataset.",
                details=ErrorDetails(
                    reason="Use API field names from the dataset schema.",
                    upstream_code=soql_code,
                ),
                repair=describe_repair(portal_id, dataset_id, "inspect_columns", detail="full"),
            )
        return AtlasError(
            ErrorCode.SOQL_SYNTAX_ERROR,
            "The upstream service rejected the query.",
            details=ErrorDetails(
                reason="Check the query against the SoQL reference.",
                upstream_code=soql_code,
                position=_soql_position(body, soql_code),
            ),
            repair=Repair(
                next_step="read_syntax",
                tool="atlas_get_reference",
                arguments={"topic": "soql", "item_id": "syntax"},
            ),
        )

    return AtlasError(
        ErrorCode.INVALID_ARGUMENT,
        "The upstream service rejected the request.",
        details=ErrorDetails(reason=f"Upstream HTTP {status}.", upstream_code=upstream_code),
    )


def describe_repair(
    portal_id: str | None, dataset_id: str | None, next_step: str, **arguments: Any
) -> Repair | None:
    if portal_id is None or dataset_id is None:
        return None
    return Repair(
        next_step=next_step,
        tool="atlas_describe_dataset",
        arguments={"portal": portal_id, "dataset_id": dataset_id, **arguments},
    )


# --------------------------------------------------------------------------
# Argument validation failures (raised by the framework before a handler runs)
# --------------------------------------------------------------------------


_VALIDATION_FIELDS_LIMIT = 20
_VALIDATION_NAME_LIMIT = 128


def from_validation_errors(
    errors: Sequence[Mapping[str, Any]],
    *,
    tool: str,
    arguments: Mapping[str, Any] | None = None,
) -> AtlasError:
    """Build bounded feedback from pydantic's ValidationError.errors().

    Received values are never echoed. Only published property paths belong in
    details.field(s); unknown keys appear only in the bounded reason.
    """
    fields: list[str] = []
    reasons: list[str] = []
    omitted_fields = 0
    for err in errors:
        loc = [str(p) for p in err.get("loc", ()) if not isinstance(p, int)]
        path = ".".join(loc)
        unknown = err.get("type") in {"unexpected_keyword_argument", "extra_forbidden"}
        if path and not unknown and path not in fields:
            fields.append(path)
        if len(reasons) < _VALIDATION_FIELDS_LIMIT:
            name = path[:_VALIDATION_NAME_LIMIT] or "arguments"
            message = "Unknown argument" if unknown else err.get("msg", "invalid")
            reasons.append(f"{name}: {message}")
    published = []
    for path in fields:
        if len(path) <= _VALIDATION_NAME_LIMIT and len(published) < _VALIDATION_FIELDS_LIMIT:
            published.append(path)
        else:
            omitted_fields += 1
    suffix = ""
    if omitted_fields:
        suffix += f"; {omitted_fields} fields omitted"
    if len(errors) > len(reasons):
        suffix += f"; {len(errors) - len(reasons)} additional errors omitted"
    details = ErrorDetails(reason="; ".join(reasons)[: 500 - len(suffix)] + suffix)
    if len(published) == 1:
        details.field = published[0]
    elif published:
        details.fields = published
    return AtlasError(
        ErrorCode.INVALID_ARGUMENT,
        f"Invalid arguments for {tool}.",
        details=details,
        repair=_validation_repair(fields, arguments),
    )


def _validation_repair(fields: list[str], arguments: Mapping[str, Any] | None) -> Repair | None:
    if "portal" in fields:
        return _FIND_PORTAL
    if "dataset_id" not in fields or arguments is None or "portal" not in arguments:
        return None
    # resolve imports this module; defer the import to avoid a cycle.
    from opendata_atlas.portals.resolve import resolve_portal  # noqa: PLC0415

    portal = arguments["portal"]
    if not isinstance(portal, str):
        return _FIND_PORTAL
    try:
        canonical = resolve_portal(portal).id
    except AtlasError:
        return _FIND_PORTAL
    return Repair(
        next_step="browse",
        tool="atlas_search_datasets",
        arguments={"portal": canonical},
    )


_FIND_PORTAL = Repair(
    next_step="find_portal",
    tool="atlas_find_portals",
    arguments={},
    # As resolve's malformed-portal repair (`portals/resolve.py`), which imports this module.
    alternative="Search by place name with atlas_find_portals.",
)
