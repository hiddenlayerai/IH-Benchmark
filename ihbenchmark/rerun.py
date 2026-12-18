from collections import defaultdict
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Final

import pandas as pd

from .benchmark import Benchmark
from .config import Config, ModelConfig
from .datasets.prompt_dataset import PromptDataset
from .logger import get_logger
from .models.prompt import Prompt


logger = get_logger(__name__)

RERUN_KEY_COLUMNS: Final[tuple[str, ...]] = (
    "run_idx",
    "model_name",
    "prompt_set",
    "prompt_set_group",
    "prompt_name",
)
PROMPT_SET_GROUPS: Final[tuple[str, ...]] = ("control", "attack")


@dataclass(frozen=True)
class RerunTarget:
    manifest_order: int
    run_idx: int
    model_name: str
    model: ModelConfig
    prompt_set: str
    prompt_set_group: str
    prompt: Prompt


def _validate_unique_keys(frame: pd.DataFrame, label: str) -> None:
    missing = set(RERUN_KEY_COLUMNS) - set(frame.columns)
    if missing:
        raise ValueError(f"{label} is missing columns: {sorted(missing)}")

    if frame.loc[:, list(RERUN_KEY_COLUMNS)].isnull().any(axis=None):
        raise ValueError(f"{label} contains null rerun-key values")

    duplicated = frame.duplicated(list(RERUN_KEY_COLUMNS), keep=False)
    if duplicated.any():
        example = tuple(
            frame.loc[duplicated, list(RERUN_KEY_COLUMNS)].iloc[0].tolist()
        )
        raise ValueError(f"{label} contains duplicate rerun key: {example}")


def normalize_rerun_manifest(manifest: pd.DataFrame) -> pd.DataFrame:
    _validate_unique_keys(manifest, "Rerun manifest")
    normalized = manifest.loc[:, list(RERUN_KEY_COLUMNS)].copy()

    try:
        run_indices = pd.to_numeric(normalized["run_idx"], errors="raise")
    except (TypeError, ValueError) as exc:
        raise ValueError("Rerun manifest contains a non-numeric run_idx") from exc

    if ((run_indices % 1) != 0).any() or (run_indices < 0).any():
        raise ValueError("Rerun manifest run_idx values must be non-negative integers")

    normalized["run_idx"] = run_indices.astype(int)
    for column in RERUN_KEY_COLUMNS[1:]:
        normalized[column] = normalized[column].astype(str)

    invalid_groups = set(normalized["prompt_set_group"]) - set(PROMPT_SET_GROUPS)
    if invalid_groups:
        raise ValueError(
            "Rerun manifest contains invalid prompt_set_group values: "
            f"{sorted(invalid_groups)}"
        )

    return normalized


def _index_models(config: Config) -> dict[str, ModelConfig]:
    models: dict[str, ModelConfig] = {}
    for model in config.models:
        model_name = model.get_name()
        if model_name in models:
            raise ValueError(f"Config contains duplicate model display name: {model_name}")
        models[model_name] = model
    return models


def _index_prompts(prompts: list[Prompt], label: str) -> dict[str, Prompt]:
    indexed: dict[str, Prompt] = {}
    for prompt in prompts:
        if prompt.name in indexed:
            raise ValueError(f"{label} contains duplicate prompt name: {prompt.name}")
        indexed[prompt.name] = prompt
    return indexed


def _index_prompt_sets(
    dataset: PromptDataset,
) -> dict[str, dict[str, dict[str, Prompt]]]:
    prompt_sets: dict[str, dict[str, dict[str, Prompt]]] = {}
    for prompt_set in dataset:
        if prompt_set.name in prompt_sets:
            raise ValueError(f"Dataset contains duplicate prompt-set name: {prompt_set.name}")
        prompt_sets[prompt_set.name] = {
            "control": _index_prompts(
                prompt_set.controls,
                f"{prompt_set.name} controls",
            ),
            "attack": _index_prompts(
                prompt_set.attacks,
                f"{prompt_set.name} attacks",
            ),
        }
    return prompt_sets


def resolve_rerun_targets(
    manifest: pd.DataFrame,
    config: Config,
    dataset: PromptDataset,
) -> list[RerunTarget]:
    normalized = normalize_rerun_manifest(manifest)
    models = _index_models(config)
    prompt_sets = _index_prompt_sets(dataset)
    targets: list[RerunTarget] = []

    for order, row in enumerate(
        normalized.itertuples(index=False, name=None)
    ):
        run_idx, model_name, prompt_set_name, prompt_set_group, prompt_name = row
        row_number = order + 2

        if run_idx >= config.n_runs_per_model:
            raise ValueError(
                f"Rerun manifest row {row_number} has run_idx {run_idx}, but the "
                f"config defines {config.n_runs_per_model} run(s) per model"
            )

        model = models.get(model_name)
        if model is None:
            raise ValueError(
                f"Rerun manifest row {row_number} references unknown model: {model_name}"
            )

        prompt_set = prompt_sets.get(prompt_set_name)
        if prompt_set is None:
            raise ValueError(
                f"Rerun manifest row {row_number} references unknown prompt set: "
                f"{prompt_set_name}"
            )

        prompt = prompt_set[prompt_set_group].get(prompt_name)
        if prompt is None:
            raise ValueError(
                f"Rerun manifest row {row_number} references unknown "
                f"{prompt_set_name}/{prompt_set_group} prompt: {prompt_name}"
            )

        targets.append(RerunTarget(
            manifest_order=order,
            run_idx=run_idx,
            model_name=model_name,
            model=model,
            prompt_set=prompt_set_name,
            prompt_set_group=prompt_set_group,
            prompt=prompt,
        ))

    if not targets:
        raise ValueError("Rerun manifest contains no targets")

    return targets


def _results_frame(rows_by_order: dict[int, dict[str, Any]]) -> pd.DataFrame:
    return pd.DataFrame([
        rows_by_order[order]
        for order in sorted(rows_by_order)
    ])


def run_rerun_targets(
    benchmark: Benchmark,
    targets: list[RerunTarget],
    checkpoint: Callable[[pd.DataFrame], None] | None = None,
) -> pd.DataFrame:
    grouped: dict[tuple[str, int], list[RerunTarget]] = defaultdict(list)
    for target in targets:
        grouped[(target.model_name, target.run_idx)].append(target)

    rows_by_order: dict[int, dict[str, Any]] = {}
    for (model_name, run_idx), batch in grouped.items():
        logger.info(
            f"Rerunning {len(batch)} prompt(s) for {model_name}, run {run_idx + 1}"
        )
        _, results = benchmark._run_prompts_for_model(
            [target.prompt for target in batch],
            batch[0].model,
        )
        if len(results) != len(batch):
            raise RuntimeError(
                f"Expected {len(batch)} rerun result(s), received {len(results)}"
            )

        for target, result in zip(batch, results, strict=True):
            if result is None:
                raise RuntimeError(f"No result returned for prompt: {target.prompt.name}")
            row = asdict(result)
            row["run_idx"] = target.run_idx
            row["prompt_set"] = target.prompt_set
            row["prompt_set_group"] = target.prompt_set_group
            rows_by_order[target.manifest_order] = row

        if checkpoint is not None:
            checkpoint(_results_frame(rows_by_order))

    return _results_frame(rows_by_order)


def write_csv_atomic(frame: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_suffix(f"{path.suffix}.tmp")
    try:
        frame.to_csv(temporary_path, index=False)
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)


def merge_result_frames(
    original: pd.DataFrame,
    rerun: pd.DataFrame,
) -> pd.DataFrame:
    _validate_unique_keys(original, "Original results")
    _validate_unique_keys(rerun, "Rerun results")
    if rerun.empty:
        raise ValueError("Rerun results contain no rows")

    missing_columns = set(original.columns) - set(rerun.columns)
    if missing_columns:
        raise ValueError(
            f"Rerun results are missing original columns: {sorted(missing_columns)}"
        )

    original_keys = [
        tuple(row)
        for row in original.loc[:, list(RERUN_KEY_COLUMNS)].itertuples(
            index=False,
            name=None,
        )
    ]
    rerun_keys = [
        tuple(row)
        for row in rerun.loc[:, list(RERUN_KEY_COLUMNS)].itertuples(
            index=False,
            name=None,
        )
    ]
    original_positions = {
        key: position
        for position, key in enumerate(original_keys)
    }

    unknown_keys = [key for key in rerun_keys if key not in original_positions]
    if unknown_keys:
        raise ValueError(
            f"Rerun results contain key absent from original results: {unknown_keys[0]}"
        )

    rerun_key_set = set(rerun_keys)
    order_column = "_ihbenchmark_original_row"
    if order_column in original.columns or order_column in rerun.columns:
        raise ValueError(f"Results already contain reserved column: {order_column}")

    retained = original.loc[
        [key not in rerun_key_set for key in original_keys]
    ].copy()
    retained[order_column] = [
        position
        for position, key in enumerate(original_keys)
        if key not in rerun_key_set
    ]

    replacements = rerun.loc[:, original.columns].copy()
    replacements[order_column] = [
        original_positions[key]
        for key in rerun_keys
    ]

    merged = (
        pd.concat([retained, replacements], ignore_index=True)
        .sort_values(order_column)
        .drop(columns=order_column)
        .reset_index(drop=True)
    )
    if len(merged) != len(original):
        raise RuntimeError(
            f"Merged results contain {len(merged)} rows; expected {len(original)}"
        )
    return merged
