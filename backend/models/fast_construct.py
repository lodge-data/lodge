"""Cached fast path for ``BaseModel.model_construct`` on SQLModel/Pydantic models.

Pydantic 2.13's ``BaseModel.model_construct`` calls ``field.get_default(call_default_factory=True)``
for every omitted field on every instance, which invokes ``inspect.signature(default_factory)``
(including C-builtin signature parsing for ``dict``/``list``) without caching. On bulk
read-model hydration (thousands of compact ``Entity`` / ``EntityRelationship`` rows), that
burns multiple seconds of pure Python CPU per request.

``fast_model_construct`` resolves each model class's static defaults and default-factory
arities once per class and constructs instances with the same ``__dict__``,
``__pydantic_fields_set__``, ``__pydantic_extra__``, and ``__pydantic_private__`` layout as
``BaseModel.model_construct``. Models using field aliases, root models, or ``model_post_init``
delegate straight to ``BaseModel.model_construct``.
"""

from __future__ import annotations

import copy
import inspect
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar

from pydantic import BaseModel
from pydantic_core import PydanticUndefined

_ModelT = TypeVar("_ModelT", bound=BaseModel)

_ZERO_ARG_BUILTINS = (dict, list, set, tuple, str, int, float, bool, bytes)
_IMMUTABLE_SCALARS = (type(None), bool, int, float, str, bytes, tuple, frozenset, uuid.UUID)
_object_setattr = object.__setattr__


@dataclass(frozen=True)
class _ConstructPlan:
    fallback: bool
    field_names: frozenset[str] = frozenset()
    static_defaults: dict[str, Any] = None  # type: ignore[assignment]
    zero_arg_factories: tuple[tuple[str, Callable[[], Any]], ...] = ()
    validated_factories: tuple[tuple[str, Callable[[dict[str, Any]], Any]], ...] = ()
    extra_allow: bool = False


_PLANS: dict[type[BaseModel], _ConstructPlan] = {}


def _classify_factory(factory: Callable[..., Any]) -> str:
    """Return ``'zero'``, ``'validated'``, or ``'fallback'`` once per class field."""
    if factory in _ZERO_ARG_BUILTINS:
        return "zero"
    try:
        sig = inspect.signature(factory)
    except (TypeError, ValueError):
        return "fallback"
    params = list(sig.parameters.values())
    if not params:
        return "zero"
    if len(params) == 1 and params[0].kind in (
        inspect.Parameter.POSITIONAL_ONLY,
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
    ):
        return "zero" if params[0].default is not inspect.Parameter.empty else "validated"
    if all(
        param.default is not inspect.Parameter.empty
        or param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
        for param in params
    ):
        return "zero"
    return "fallback"


def _copy_default(value: Any) -> Callable[[], Any]:
    def _factory() -> Any:
        return copy.deepcopy(value)

    return _factory


def _build_plan(cls: type[BaseModel]) -> _ConstructPlan:
    if cls.__pydantic_root_model__ or cls.__pydantic_post_init__:
        return _ConstructPlan(fallback=True)
    static_defaults: dict[str, Any] = {}
    zero_arg: list[tuple[str, Callable[[], Any]]] = []
    validated: list[tuple[str, Callable[[dict[str, Any]], Any]]] = []
    field_names: set[str] = set()
    for name, field in cls.__pydantic_fields__.items():
        if field.alias is not None or field.validation_alias is not None:
            return _ConstructPlan(fallback=True)
        field_names.add(name)
        if field.default_factory is not None:
            kind = _classify_factory(field.default_factory)
            if kind == "zero":
                zero_arg.append((name, field.default_factory))  # type: ignore[arg-type]
            elif kind == "validated":
                validated.append((name, field.default_factory))  # type: ignore[arg-type]
            else:
                return _ConstructPlan(fallback=True)
        elif field.default is not PydanticUndefined:
            default = field.default
            if isinstance(default, _IMMUTABLE_SCALARS):
                static_defaults[name] = default
            else:
                zero_arg.append((name, _copy_default(default)))
    return _ConstructPlan(
        fallback=False,
        field_names=frozenset(field_names),
        static_defaults=static_defaults,
        zero_arg_factories=tuple(zero_arg),
        validated_factories=tuple(validated),
        extra_allow=cls.model_config.get("extra") == "allow",
    )


def _plan_for(cls: type[BaseModel]) -> _ConstructPlan:
    plan = _PLANS.get(cls)
    if plan is None:
        plan = _build_plan(cls)
        _PLANS[cls] = plan
    return plan


def fast_model_construct(
    cls: type[_ModelT],
    _fields_set: set[str] | None = None,
    **values: Any,
) -> _ModelT:
    """Fast equivalent of ``BaseModel.model_construct`` using cached field plans."""
    plan = _plan_for(cls)
    if plan.fallback:
        return BaseModel.model_construct.__func__(cls, _fields_set=_fields_set, **values)  # type: ignore[attr-defined,no-any-return]

    field_names = plan.field_names
    fields_values = plan.static_defaults.copy()
    fields_set: set[str] = set()
    extra: dict[str, Any] | None = {} if plan.extra_allow else None

    for key, value in values.items():
        if key in field_names:
            fields_values[key] = value
            fields_set.add(key)
        elif extra is not None:
            extra[key] = value

    for name, zero_factory in plan.zero_arg_factories:
        if name not in fields_set:
            fields_values[name] = zero_factory()
    for name, validated_factory in plan.validated_factories:
        if name not in fields_set:
            fields_values[name] = validated_factory(fields_values)

    instance = cls.__new__(cls)
    _object_setattr(instance, "__dict__", fields_values)
    _object_setattr(
        instance,
        "__pydantic_fields_set__",
        fields_set if _fields_set is None else _fields_set,
    )
    _object_setattr(instance, "__pydantic_extra__", extra)
    _object_setattr(instance, "__pydantic_private__", None)
    return instance


__all__ = ["fast_model_construct"]
