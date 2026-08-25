"""xobpm.datagraph — Structured Data Synthesis and Context Visualizer.

Combines pandas, numpy, and matplotlib to synthesize flat metrics, telemetry,
and integer time-series into graphical structures and tailored context visualizers.
"""

from __future__ import annotations

import base64
import io
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

# Headless matplotlib backend configuration
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd  # type: ignore[import-untyped]


@dataclass(slots=True)
class SynthesizedFrame:
    """A synthesized metrics frame holding tabular data and derived statistics."""

    df: pd.DataFrame
    summary_stats: dict[str, Any]
    correlation_matrix: dict[str, dict[str, float]]
    health_index: float
    dimensions: list[str]
    total_records: int


@dataclass(slots=True)
class VisualDatagraph:
    """Visual datagraph holding rendered graphical structures and context visualization."""

    image_base64: str
    image_format: str
    metadata: dict[str, Any]
    structural_components: list[str] = field(default_factory=list)

    def to_data_uri(self) -> str:
        """Returns standard data URI for embedding in HTML/Markdown."""
        return f"data:image/{self.image_format};base64,{self.image_base64}"


def synthesize_metrics(
    records: Sequence[dict[str, Any]],
    *,
    metric_keys: Sequence[str] | None = None,
    index_col: str | None = None,
) -> SynthesizedFrame:
    """Synthesizes a sequence of flat metric dictionaries into structured pandas/numpy frames.

    Args:
        records: Flat records containing numeric, integer, or categorical metrics.
        metric_keys: Specific keys to filter/synthesize. If None, auto-selects all numeric columns.
        index_col: Optional column to use as index (e.g. 'step', 'frame', 'timestamp').

    Returns:
        SynthesizedFrame containing normalized DataFrame and derived statistics.
    """
    if not records:
        df_empty = pd.DataFrame()
        return SynthesizedFrame(
            df=df_empty,
            summary_stats={},
            correlation_matrix={},
            health_index=1.0,
            dimensions=[],
            total_records=0,
        )

    df = pd.DataFrame(records)

    if index_col and index_col in df.columns:
        df = df.set_index(index_col)

    # Filter/isolate numeric columns
    numeric_df = df.select_dtypes(include=[np.number])

    if metric_keys:
        valid_keys = [k for k in metric_keys if k in numeric_df.columns]
        if valid_keys:
            numeric_df = numeric_df[valid_keys]

    # Handle missing/NaN values gracefully via forward-fill and 0-fill
    numeric_df = numeric_df.ffill().fillna(0.0)

    # Compute summary stats
    desc = numeric_df.describe().to_dict()
    summary_stats: dict[str, Any] = {}
    for col, metrics in desc.items():
        summary_stats[str(col)] = {k: float(v) for k, v in metrics.items()}

    # Compute correlation matrix if more than 1 column
    corr_dict: dict[str, dict[str, float]] = {}
    if len(numeric_df.columns) > 1:
        corr_matrix = numeric_df.corr().fillna(0.0)
        corr_dict = {
            str(col): {str(k): float(v) for k, v in row.items()}
            for col, row in corr_matrix.to_dict().items()
        }

    # Compute overall health index based on variance and stability
    if not numeric_df.empty:
        variances = numeric_df.var().values
        mean_var = float(np.mean(variances)) if len(variances) > 0 else 0.0
        health_index = float(np.clip(1.0 / (1.0 + mean_var), 0.0, 1.0))
    else:
        health_index = 1.0

    return SynthesizedFrame(
        df=numeric_df,
        summary_stats=summary_stats,
        correlation_matrix=corr_dict,
        health_index=health_index,
        dimensions=[str(c) for c in numeric_df.columns],
        total_records=len(numeric_df),
    )


def render_visual_datagraph(
    synthesized: SynthesizedFrame,
    *,
    title: str = "xobpm Visual Context Datagraph",
    figsize: tuple[int, int] = (10, 6),
    style_dark: bool = True,
) -> VisualDatagraph:
    """Renders a multi-structural visual datagraph from synthesized data.

    Transforms flat metrics and integers into graphical structures (time-series,
    correlation heatmaps, and distribution histograms).
    """
    df = synthesized.df
    if df.empty or len(df.columns) == 0:
        # Render a minimal placeholder graph
        fig, ax = plt.subplots(figsize=(6, 3))
        ax.text(0.5, 0.5, "No metrics to synthesize", ha="center", va="center", color="gray")
        ax.set_axis_off()
        buf = io.BytesIO()
        fig.savefig(buf, format="png", bbox_inches="tight")
        plt.close(fig)
        b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
        return VisualDatagraph(
            image_base64=b64,
            image_format="png",
            metadata={"status": "empty", "records": 0},
            structural_components=["placeholder"],
        )

    plt.style.use("dark_background" if style_dark else "default")
    fig, axes = plt.subplots(2, 2, figsize=figsize)
    fig.suptitle(title, fontsize=14, fontweight="bold")

    components: list[str] = []

    # 1. Structural Trajectory (Top-Left)
    ax_traj = axes[0, 0]
    for col in df.columns[:5]:  # limit to top 5 for readability
        ax_traj.plot(df.index if df.index.name else np.arange(len(df)), df[col], label=col, lw=1.8)
    ax_traj.set_title("Metric Trajectories (Synthesized)")
    ax_traj.set_xlabel("Step / Index")
    ax_traj.set_ylabel("Amplitude")
    ax_traj.legend(loc="best", fontsize=8)
    ax_traj.grid(True, alpha=0.3)
    components.append("trajectory_curves")

    # 2. Cumulative / Rolling Energy Structure (Top-Right)
    ax_energy = axes[0, 1]
    first_col = df.columns[0]
    rolling_mean = df[first_col].rolling(window=max(2, len(df) // 5), min_periods=1).mean()
    rolling_std = df[first_col].rolling(window=max(2, len(df) // 5), min_periods=1).std().fillna(0)
    x_axis = np.arange(len(df))
    ax_energy.plot(x_axis, rolling_mean, color="#4CAF50", lw=2, label=f"{first_col} (rolling mean)")
    ax_energy.fill_between(
        x_axis,
        rolling_mean - rolling_std,
        rolling_mean + rolling_std,
        color="#4CAF50",
        alpha=0.2,
        label="±1σ Band",
    )
    ax_energy.set_title("Stability & Variance Field")
    ax_energy.legend(loc="best", fontsize=8)
    ax_energy.grid(True, alpha=0.3)
    components.append("variance_field")

    # 3. Density / Histogram Distribution (Bottom-Left)
    ax_dist = axes[1, 0]
    for col in df.columns[:3]:
        ax_dist.hist(df[col], bins=10, alpha=0.6, label=col, density=True)
    ax_dist.set_title("Metric Value Density")
    ax_dist.set_xlabel("Value")
    ax_dist.set_ylabel("Density")
    ax_dist.legend(loc="best", fontsize=8)
    ax_dist.grid(True, alpha=0.3)
    components.append("density_distribution")

    # 4. Correlation / Cross-Metric Heatmap or Radar Structure (Bottom-Right)
    ax_corr = axes[1, 1]
    if len(df.columns) > 1:
        corr = df.corr().fillna(0.0).values
        cax = ax_corr.imshow(corr, cmap="coolwarm", vmin=-1, vmax=1)
        fig.colorbar(cax, ax=ax_corr, fraction=0.046, pad=0.04)
        ax_corr.set_xticks(np.arange(len(df.columns)))
        ax_corr.set_yticks(np.arange(len(df.columns)))
        ax_corr.set_xticklabels(df.columns, rotation=45, ha="right", fontsize=8)
        ax_corr.set_yticklabels(df.columns, fontsize=8)
        ax_corr.set_title("Cross-Metric Correlation")
        components.append("correlation_heatmap")
    else:
        # Fallback single metric projection
        ax_corr.bar(["Health", "Variance"], [synthesized.health_index, float(df[first_col].var())], color=["#2196F3", "#FF9800"])
        ax_corr.set_title("System Indices")
        components.append("system_indices_bar")

    fig.tight_layout()

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=120, bbox_inches="tight")
    plt.close(fig)

    b64_str = base64.b64encode(buf.getvalue()).decode("utf-8")

    return VisualDatagraph(
        image_base64=b64_str,
        image_format="png",
        metadata={
            "total_records": synthesized.total_records,
            "dimensions": synthesized.dimensions,
            "health_index": synthesized.health_index,
            "stats": synthesized.summary_stats,
        },
        structural_components=components,
    )


def transform_context_visualizer(
    flat_metrics: dict[str, Any] | list[dict[str, Any]],
    *,
    context_label: str = "Context Visualizer",
) -> dict[str, Any]:
    """High-level transform that ingests raw/flat metrics and produces tailored visual context."""
    if isinstance(flat_metrics, dict):
        records = [flat_metrics]
    else:
        records = list(flat_metrics)

    synthesized = synthesize_metrics(records)
    datagraph = render_visual_datagraph(synthesized, title=context_label)

    return {
        "context_label": context_label,
        "health_index": synthesized.health_index,
        "dimensions": synthesized.dimensions,
        "records_count": synthesized.total_records,
        "summary": synthesized.summary_stats,
        "data_uri": datagraph.to_data_uri(),
        "structural_components": datagraph.structural_components,
    }
