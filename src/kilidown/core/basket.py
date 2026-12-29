"""Immutable basket drafts. Keep selections in input order, derive target rows on demand."""

import re
from dataclasses import dataclass
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, Field, StrictInt, model_validator

from kilidown.core.batch import MAX_INPUTS, MAX_ITEMS
from kilidown.schemas import DEFAULT_TEMPLATE, DTO, Assets, Engine, FormatOverride, Preset


class RevisionConflict(ValueError):
    """The caller edited a stale draft."""


def _check_text(value: str) -> str:
    if re.search(r"(?i)://|//[^\s/]+/|(?:cookie\s*:|sessdata\s*=|bili_jct\s*=|dedeuserid\s*=)", value):
        raise ValueError("暂存篮禁止保存链接或凭据")
    return value


Text = Annotated[str, Field(max_length=2048), AfterValidator(_check_text)]
Id = Annotated[StrictInt, Field(gt=0)]


class SourceRef(DTO, frozen=True):
    kind: Literal["single", "parts", "favorite", "up", "season", "series", "ugc_season", "toview"]
    list_id: Id | None = None
    mid: Id | None = None
    chapter: Text = ""
    title: Text = ""

    @model_validator(mode="after")
    def check_ids(self) -> Self:
        if (self.kind in {"favorite", "season", "series", "ugc_season"}) != (self.list_id is not None):
            raise ValueError("列表类型与列表 ID 不匹配")
        if self.kind == "up" and self.mid is None:
            raise ValueError("UP 来源需要 mid")
        return self


class BasketAssets(Assets, frozen=True):
    pass


class BasketFormat(FormatOverride, frozen=True):
    pass


class Policy(DTO, frozen=True):
    preset: Preset | None = None
    root_id: Annotated[str, Field(pattern=r"^[\w-]{1,48}$")] | None = None
    naming_template: Annotated[Text, Field(min_length=1, max_length=180)] | None = None
    engine: Engine | None = None
    assets: BasketAssets | None = None
    format: BasketFormat | None = None

    def with_overrides(self, overrides: Self) -> Self:
        return self.model_copy(update={name: value for name, value in overrides if value is not None})


class BasketItem(DTO, frozen=True):
    """One selected leaf. The reference excludes the separately recorded part number."""

    source: SourceRef
    ref: Annotated[str, Field(pattern=r"^(?i:BV)1[0-9A-Za-z]{9}$|^(?i:AV)[1-9][0-9]{0,17}$")]
    p: Annotated[Id, Field(le=99999)] = 1
    cid: Id | None = None
    title: Text = ""
    overrides: Policy = Policy()

    @property
    def input_key(self) -> tuple:
        source = self.source
        if source.kind == "single":
            return source.kind, self.ref, self.p
        if source.kind == "parts":
            return source.kind, self.ref
        return source.kind, source.list_id, source.mid

    def target_key(self, policy: Policy) -> tuple:
        if self.cid is None:
            return self.source, self.ref, self.p
        template = policy.naming_template or DEFAULT_TEMPLATE
        collection = self.source.title if "{collection}" in template else None
        title = self.title if "{title}" in template else None
        return self.ref, self.p, self.cid, collection, title


@dataclass(frozen=True)
class BasketRow:
    policy: Policy
    selections: tuple[BasketItem, ...]

    @property
    def sources(self) -> tuple[SourceRef, ...]:
        return tuple(dict.fromkeys(item.source for item in self.selections))


class Draft(DTO, frozen=True):
    selections: tuple[BasketItem, ...] = ()
    defaults: Policy = Policy()

    @model_validator(mode="after")
    def check_limits(self) -> Self:
        if len(self.selections) > MAX_ITEMS:
            raise ValueError(f"展开项超过 {MAX_ITEMS}，请分篮")
        if len({item.input_key for item in self.selections}) > MAX_INPUTS:
            raise ValueError(f"输入超过 {MAX_INPUTS}，请分篮")
        return self

    @property
    def items(self) -> tuple[BasketRow, ...]:
        groups: dict[tuple, list[BasketItem]] = {}
        for item in self.selections:
            policy = self.defaults.with_overrides(item.overrides)
            groups.setdefault((policy, item.target_key(policy)), []).append(item)
        return tuple(BasketRow(policy, tuple(group)) for (policy, _), group in groups.items())


class Basket(Draft):
    """Return a new draft on edit. Retain one undo snapshot across JSON round trips."""

    revision: Annotated[StrictInt, Field(ge=0)] = 0
    previous: Draft | None = None

    def _check_revision(self, revision: int) -> None:
        if type(revision) is not int or revision != self.revision:
            raise RevisionConflict(f"暂存篮版本冲突，当前版本为 {self.revision}")

    def _edit(self, selections: tuple[BasketItem, ...], defaults: Policy) -> Self:
        if selections == self.selections and defaults == self.defaults:
            return self
        return type(self)(
            revision=self.revision + 1,
            selections=selections,
            defaults=defaults,
            previous=Draft(selections=self.selections, defaults=self.defaults),
        )

    def add(self, *items: BasketItem, revision: int) -> Self:
        self._check_revision(revision)
        return self._edit(tuple(dict.fromkeys((*self.selections, *items))), self.defaults)

    def remove_source(self, source: SourceRef, *, revision: int, item: BasketItem | None = None) -> Self:
        self._check_revision(revision)
        remaining = tuple(
            entry
            for entry in self.selections
            if entry.source != source or (item is not None and entry != item)
        )
        return self._edit(remaining, self.defaults)

    def apply_defaults(self, defaults: Policy, *, revision: int) -> Self:
        self._check_revision(revision)
        return self._edit(self.selections, defaults)

    def undo(self, *, revision: int) -> Self:
        self._check_revision(revision)
        if self.previous is None:
            return self
        return type(self)(
            revision=self.revision + 1,
            selections=self.previous.selections,
            defaults=self.previous.defaults,
        )
