"""Judge calibration against a small human-labelled set (plan §22).

An uncalibrated judge cannot be a CI gate. :func:`calibrate` runs the judge over
labelled samples and reports agreement, a per-bucket confusion matrix and the
sample count; ``calibrated`` is true only when agreement meets a threshold on a
minimum number of samples that contain both labels. Results must be attached to any judged report.
"""

from __future__ import annotations

from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import NamedTuple

from arena.scoring.judge import Judge


class LabelledSample(NamedTuple):
    question: str
    answer: str
    label: str  # "good" or "bad", given by a person
    reference: str | None = None
    tool_trace: list[str] | None = None


MIN_SAMPLES = 5
DEFAULT_THRESHOLD = 0.7


def _bucket(score: float, boundary: float = 0.5) -> str:
    return "good" if score >= boundary else "bad"


@dataclass
class CalibrationResult:
    judge_model: str
    prompt_version: str
    sample_count: int
    agreement: float
    confusion: dict[str, int] = field(default_factory=dict)  # keys: "good_good", "good_bad", ...
    failures: int = 0
    threshold: float = DEFAULT_THRESHOLD
    calibrated: bool = False


def calibrate(
    judge: Judge,
    samples: Sequence[LabelledSample],
    *,
    threshold: float = DEFAULT_THRESHOLD,
    boundary: float = 0.5,
    workers: int = 1,
) -> CalibrationResult:
    confusion = {"good_good": 0, "good_bad": 0, "bad_good": 0, "bad_bad": 0}
    matches = 0
    scored = 0
    failures = 0

    def grade(sample: LabelledSample):
        return judge.pointwise(sample.question, sample.answer, sample.reference, tool_trace=sample.tool_trace)

    labelled = [LabelledSample(*sample) for sample in samples]
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        results = list(pool.map(grade, labelled))

    for (_, _, human, *_), result in zip(labelled, results, strict=True):
        if result.failed or result.score is None:
            failures += 1
            continue
        predicted = _bucket(result.score, boundary)
        confusion[f"{human}_{predicted}"] = confusion.get(f"{human}_{predicted}", 0) + 1
        scored += 1
        if predicted == human:
            matches += 1

    agreement = (matches / scored) if scored else 0.0
    # with one label only, a judge that always answers the same would agree fully
    both_labels = {sample.label for sample in labelled} >= {"good", "bad"}
    calibrated = scored >= MIN_SAMPLES and both_labels and agreement >= threshold and failures == 0
    return CalibrationResult(
        judge_model=judge.model,
        prompt_version=judge.prompt_version,
        sample_count=len(samples),
        agreement=agreement,
        confusion=confusion,
        failures=failures,
        threshold=threshold,
        calibrated=calibrated,
    )
