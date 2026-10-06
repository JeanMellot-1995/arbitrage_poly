"""Create a dependency-free SVG chart from an Oracle backtest CSV."""

from __future__ import annotations

import argparse
import csv
import html
import json
import math
from collections import defaultdict
from datetime import datetime
from pathlib import Path

WIDTH = 1440
HEIGHT = 900
LEFT = 105
RIGHT = 1380
TOP = 155
PLOT_BOTTOM = 565
DAILY_TOP = 685
DAILY_BOTTOM = 815


def _read_series(csv_path: Path) -> tuple[list[tuple[str, float]], dict[str, float]]:
    curve: list[tuple[str, float]] = []
    daily_pnl: dict[str, float] = defaultdict(float)
    cumulative = 0.0
    with csv_path.open(encoding="utf-8-sig", newline="") as input_file:
        reader = csv.DictReader(input_file)
        required = {"window_start_utc", "pnl_usd", "cumulative_pnl_usd"}
        missing = sorted(required - set(reader.fieldnames or ()))
        if missing:
            raise ValueError(f"CSV is missing columns: {', '.join(missing)}")
        for row_number, row in enumerate(reader, start=2):
            timestamp = row["window_start_utc"]
            day = datetime.fromisoformat(timestamp.replace("Z", "+00:00")).date().isoformat()
            pnl_text = row["pnl_usd"].strip()
            if pnl_text:
                pnl = float(pnl_text)
                if not math.isfinite(pnl):
                    raise ValueError(f"CSV row {row_number}: pnl_usd must be finite")
                cumulative += pnl
                daily_pnl[day] += pnl
            reported_cumulative = row["cumulative_pnl_usd"].strip()
            if reported_cumulative:
                reported = float(reported_cumulative)
                if not math.isclose(cumulative, reported, rel_tol=1e-10, abs_tol=1e-8):
                    raise ValueError(
                        f"CSV row {row_number}: reconstructed cumulative P/L "
                        "does not match cumulative_pnl_usd"
                    )
            curve.append((timestamp, cumulative))
    if not curve:
        raise ValueError("CSV contains no backtest rows")
    return curve, dict(sorted(daily_pnl.items()))


def _text(x: float, y: float, value: object, *, size: int = 16, fill: str = "#475569") -> str:
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{fill}">'
        f"{html.escape(str(value))}</text>"
    )


def _build_svg(curve: list[tuple[str, float]], daily_pnl: dict[str, float], report: dict) -> str:
    values = [value for _, value in curve]
    peak = 0.0
    max_drawdown = 0.0
    drawdown_at = curve[0][0]
    for timestamp, value in curve:
        peak = max(peak, value)
        if value - peak < max_drawdown:
            max_drawdown = value - peak
            drawdown_at = timestamp

    y_min = min(0.0, min(values)) - 5.0
    y_max = max(values) + 15.0
    x_span = RIGHT - LEFT

    def x_at(index: int, count: int, start: float = LEFT, span: float = x_span) -> float:
        return start + span * index / max(count - 1, 1)

    def y_at(value: float, top: float = TOP, bottom: float = PLOT_BOTTOM) -> float:
        return bottom - (value - y_min) / (y_max - y_min) * (bottom - top)

    points = [
        f"{x_at(index, len(curve)):.2f},{y_at(value):.2f}" for index, (_, value) in enumerate(curve)
    ]
    path = " ".join(points)
    grid = []
    for step in range(6):
        value = y_min + (y_max - y_min) * step / 5
        y = y_at(value)
        grid.append(
            f'<line x1="{LEFT}" y1="{y:.2f}" x2="{RIGHT}" y2="{y:.2f}" '
            'stroke="#e2e8f0" stroke-width="1"/>'
        )
        grid.append(_text(LEFT - 12, y + 5, f"${value:,.0f}", size=14))

    date_labels = []
    for day_number, day in enumerate(daily_pnl):
        if day_number % 3 == 0 or day_number == len(daily_pnl) - 1:
            x = x_at(day_number, len(daily_pnl), LEFT, x_span)
            date_labels.append(_text(x, 842, day[5:], size=13))

    daily_values = list(daily_pnl.values())
    daily_max = max(max(daily_values), 0.01)
    daily_min = min(min(daily_values), -0.01)
    daily_span = DAILY_BOTTOM - DAILY_TOP
    zero_y = DAILY_TOP + daily_max / (daily_max - daily_min) * daily_span
    bars = []
    bar_width = min(24.0, x_span / max(len(daily_values), 1) * 0.58)
    for index, value in enumerate(daily_values):
        x = x_at(index, len(daily_values))
        y_value = DAILY_TOP + (daily_max - value) / (daily_max - daily_min) * daily_span
        y = min(zero_y, y_value)
        height = max(abs(zero_y - y_value), 1.0)
        color = "#16a36a" if value >= 0 else "#dc4c4c"
        bars.append(
            f'<rect x="{x - bar_width / 2:.2f}" y="{y:.2f}" width="{bar_width:.2f}" '
            f'height="{height:.2f}" rx="2" fill="{color}">'
            f"<title>{list(daily_pnl)[index]}: ${value:+.2f}</title></rect>"
        )

    staked = float(report.get("total_staked_usd", 0.0))
    roi = float(report.get("roi", 0.0)) * 100
    final_pnl = float(report.get("total_pnl_usd", curve[-1][1]))
    winners = report.get("pnl_wins", 0)
    losers = report.get("pnl_losses", 0)

    excluded = report.get("pnl_excluded_by_reason", {}).get("uncertain_price_band", 0)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}"
 height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}" role="img"
 aria-labelledby="title description">
<title id="title">Évolution du P/L théorique — Oracle BTC Up/Down, septembre 2026</title>
<desc id="description">P/L cumulé et P/L quotidien. Cumul final ${final_pnl:.2f},
drawdown maximum ${max_drawdown:.2f}.</desc>
<rect width="100%" height="100%" fill="#ffffff"/>
<g font-family="Segoe UI, Arial, sans-serif">
{_text(LEFT, 48, "Évolution du P/L théorique", size=30, fill="#0f172a")}
{_text(LEFT, 80, "Oracle BTC Up/Down · septembre 2026 · fenêtres de 5 min · UTC", size=17)}
{
        _text(
            LEFT,
            116,
            f"Cumul final : ${final_pnl:+,.2f}  |  ROI : {roi:.2f}%  |  "
            f"mises : ${staked:,.0f}  |  gagnants/perdants : {winners}/{losers}",
            size=16,
            fill="#0f172a",
        )
    }
{
        _text(
            LEFT,
            142,
            f"Drawdown maximum : ${max_drawdown:,.2f} (vers {drawdown_at[:10]})"
            f"  |  hors marché : {excluded} fenêtres",
            size=14,
        )
    }
{"".join(grid)}
<line x1="{LEFT}" y1="{y_at(0):.2f}" x2="{RIGHT}" y2="{y_at(0):.2f}"
 stroke="#64748b" stroke-width="1.5"/>
<polyline points="{path}" fill="none" stroke="#2563eb" stroke-width="2"
 stroke-linejoin="round" stroke-linecap="round"/>
<line x1="{LEFT}" y1="{DAILY_TOP - 18}" x2="{RIGHT}" y2="{DAILY_TOP - 18}" stroke="#e2e8f0"/>
{_text(LEFT, DAILY_TOP - 32, "P/L par jour (USD)", size=16, fill="#0f172a")}
<line x1="{LEFT}" y1="{zero_y:.2f}" x2="{RIGHT}" y2="{zero_y:.2f}"
 stroke="#64748b" stroke-width="1.5"/>
{"".join(bars)}
{"".join(date_labels)}
{
        _text(
            LEFT,
            876,
            "Modèle : terminal_lognormal_ewma_agg_trade · 8 639 marchés résolus"
            " · frais et slippage non inclus",
            size=13,
        )
    }
</g>
</svg>
"""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input",
        type=Path,
        default=Path("data/backtest/september-2026/oracle-t120.csv"),
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=Path("data/backtest/september-2026/oracle-t120-report.json"),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/backtest/september-2026/oracle-t120-pnl.svg"),
    )
    args = parser.parse_args()
    curve, daily_pnl = _read_series(args.input)
    report = json.loads(args.report.read_text(encoding="utf-8"))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(_build_svg(curve, daily_pnl, report), encoding="utf-8")
    print(
        f"Wrote {args.output}: final P/L ${curve[-1][1]:+.2f}, "
        f"maximum drawdown ${float(report.get('max_drawdown_usd', 0.0)):.2f}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
