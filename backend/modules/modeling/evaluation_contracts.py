"""Column mappings for inspecting an evaluation's complete, immutable examples."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Column = Annotated[str, Field(min_length=1, max_length=256)]


class EvaluationComparison(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: Column
    prediction: Column
    actual: Column
    kind: Literal["value", "time", "image"] = "value"


class EvaluationMedia(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["video", "image"]
    asset_column: Column
    time_column: Column | None = None


class EvaluationExamples(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1]
    comparisons: list[EvaluationComparison] = Field(min_length=1, max_length=100)
    case_id_column: Column | None = None
    context_columns: list[Column] = Field(default_factory=list, max_length=10_000)
    media: EvaluationMedia | None = None

    def validate_columns(self, columns: list[str]) -> None:
        referenced = set(self.context_columns)
        if self.case_id_column:
            referenced.add(self.case_id_column)
        for comparison in self.comparisons:
            referenced.update((comparison.prediction, comparison.actual))
        if self.media:
            referenced.add(self.media.asset_column)
            if self.media.time_column:
                referenced.add(self.media.time_column)
        missing = referenced - set(columns)
        if missing:
            raise ValueError(f"Evaluation references missing columns: {sorted(missing)}")
        labels = [comparison.label for comparison in self.comparisons]
        if len(labels) != len(set(labels)):
            raise ValueError("Evaluation comparison labels must be unique")
