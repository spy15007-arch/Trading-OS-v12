"""Plotly renderer for the fixed daily market map and live OHLC candles.

The renderer is data-source agnostic: callers must pass validated candles and
a previously generated, session-locked market map. It never fetches prices or
recalculates levels.
"""
from __future__ import annotations

from typing import Any

import pandas as pd
import plotly.graph_objects as go


def build_market_structure_figure(
    candles: pd.DataFrame,
    market_map: dict[str, Any],
    *,
    title: str = "Index market structure",
    ema_columns: tuple[str, ...] = ("EMA_5", "EMA_20", "EMA_50"),
    show_fibonacci_extensions: bool = False,
    show_elliott_wave: bool = False,
) -> go.Figure:
    """Render candles with fixed CPR, S/R zones, trendlines, channels and Fib levels."""
    if candles is None or candles.empty:
        raise ValueError("At least one validated OHLC candle is required")
    required = {"Open", "High", "Low", "Close"}
    missing = required.difference(candles.columns)
    if missing:
        raise ValueError("Candles missing required columns: " + ", ".join(sorted(missing)))
    if not isinstance(candles.index, pd.DatetimeIndex):
        raise ValueError("Candles must use a DatetimeIndex")
    if not market_map or not market_map.get("locked_for_session"):
        raise ValueError("A locked daily market map is required")
    if not market_map.get("session_date"):
        raise ValueError("Market map is missing its session date")

    frame = candles.sort_index().copy()
    # Calculate missing EMA overlays from validated close prices. Warm-up periods
    # remain NaN rather than displaying misleading partial EMA values.
    for column in ema_columns:
        if column not in frame.columns and column.startswith("EMA_"):
            try:
                span = int(column.split("_", 1)[1])
            except (ValueError, IndexError):
                continue
            if span > 0:
                frame[column] = frame["Close"].ewm(
                    span=span, adjust=False, min_periods=span
                ).mean()
    figure = go.Figure()
    figure.add_trace(go.Candlestick(
        x=frame.index, open=frame["Open"], high=frame["High"],
        low=frame["Low"], close=frame["Close"], name="Price",
    ))
    x_start, x_end = frame.index[0], frame.index[-1]

    # Fixed support/resistance zones are shaded blocks, not moving lines.
    for zone in market_map.get("zones", []):
        current_kind = (
            zone.get("current_role", zone.get("kind"))
            if zone.get("role_reversal_status") == "CONFIRMED_ROLE_REVERSAL"
            else zone.get("kind")
        )
        is_support = current_kind == "SUPPORT"
        color = "rgba(34,197,94,0.13)" if is_support else "rgba(239,68,68,0.13)"
        figure.add_shape(
            type="rect", xref="x", yref="y", x0=x_start, x1=x_end,
            y0=float(zone["low"]), y1=float(zone["high"]),
            line={"width": 0}, fillcolor=color, layer="below",
        )
        reversal_state = zone.get("role_reversal_status", "NONE")
        if reversal_state == "CONFIRMED_ROLE_REVERSAL":
            zone_label = f'{zone.get("kind", "ZONE")} → {zone.get("current_role", "ROLE REVERSED")} · confirmed'
        elif reversal_state == "BREAKOUT_AWAITING_RETEST":
            zone_label = f'{zone.get("kind", "ZONE")} · breakout awaiting retest'
        else:
            zone_label = f'{zone.get("kind", "ZONE")} · {zone.get("evidence_label", "unrated")}'
        figure.add_annotation(
            x=x_end, y=float(zone["mid"]), xref="x", yref="y",
            text=zone_label,
            showarrow=False, xanchor="right", yanchor="bottom",
            font={"size": 9},
        )

    # Role-reversal markers distinguish breakout candidates from confirmed retests.
    for event in market_map.get("role_reversals", []):
        break_time = event.get("break_time")
        if not break_time:
            continue
        confirmed = event.get("status") == "CONFIRMED_ROLE_REVERSAL"
        figure.add_trace(go.Scatter(
            x=[pd.Timestamp(break_time)],
            y=[float(event.get("boundary", 0))],
            mode="markers",
            name=f'{event.get("timeframe", "")} {event.get("status", "BREAKOUT")}',
            marker={"symbol": "triangle-up" if event.get("direction") == "UPSIDE_BREAK" else "triangle-down",
                    "size": 10 if confirmed else 8},
            customdata=[[event.get("new_role", ""), event.get("retest_time") or "awaiting retest"]],
            hovertemplate="%{x}<br>%{y:.2f}<br>%{customdata[0]}<br>%{customdata[1]}<extra></extra>",
        ))
        if confirmed and event.get("retest_time"):
            figure.add_trace(go.Scatter(
                x=[pd.Timestamp(event["retest_time"])],
                y=[float(event["boundary"])],
                mode="markers",
                name=f'{event.get("timeframe", "")} retest confirmed',
                marker={"symbol": "circle", "size": 7},
                hovertemplate="%{x}<br>%{y:.2f}<br>Role reversal confirmed<extra></extra>",
            ))

    # Reaction arrows are descriptive completed-candle candidates, not entry signals.
    for reaction in market_map.get("reaction_markers", []):
        stamp = reaction.get("time")
        if not stamp or reaction.get("price") is None:
            continue
        bullish = reaction.get("direction") == "BULLISH_REJECTION"
        figure.add_trace(go.Scatter(
            x=[pd.Timestamp(stamp)],
            y=[float(reaction["price"])],
            mode="markers",
            name=f'{reaction.get("timeframe", "")} {reaction.get("zone_kind", "ZONE")} reaction candidate',
            marker={
                "symbol": "arrow-up" if bullish else "arrow-down",
                "size": 11,
                "angleref": "up" if bullish else "down",
            },
            customdata=[[reaction.get("status", ""), reaction.get("close"), reaction.get("zone_low"), reaction.get("zone_high")]],
            hovertemplate="%{x}<br>%{y:.2f}<br>%{customdata[0]}<br>Close: %{customdata[1]}<br>Zone: %{customdata[2]}–%{customdata[3]}<extra></extra>",
        ))

    # Consolidation areas are heuristic range candidates, never breakout signals.
    for area in market_map.get("consolidation_ranges", []):
        if not area.get("start_time") or not area.get("end_time"):
            continue
        figure.add_shape(
            type="rect", xref="x", yref="y",
            x0=pd.Timestamp(area["start_time"]),
            x1=pd.Timestamp(area["end_time"]),
            y0=float(area["low"]), y1=float(area["high"]),
            line={"width": 1, "dash": "dot"},
            fillcolor="rgba(148,163,184,0.08)", layer="below",
        )
        figure.add_annotation(
            x=pd.Timestamp(area["start_time"]), y=float(area["high"]),
            xref="x", yref="y",
            text=f'Range candidate · {area.get("timeframe", "")}',
            showarrow=False, xanchor="left", yanchor="bottom",
            font={"size": 8},
        )

    # CPR and previous period reference levels are immutable for the session.
    cpr = market_map.get("cpr", {})
    for key, label, dash in (
        ("pivot", "CPR Pivot", "solid"),
        ("tc", "CPR TC", "dash"),
        ("bc", "CPR BC", "dash"),
    ):
        if cpr.get(key) is not None:
            figure.add_hline(y=float(cpr[key]), line_dash=dash, line_width=1,
                             annotation_text=label, annotation_position="right")
    references = (
        (market_map.get("previous_session", {}), "pdh", "PDH"),
        (market_map.get("previous_session", {}), "pdl", "PDL"),
        (market_map.get("previous_week", {}), "pwh", "PWH"),
        (market_map.get("previous_week", {}), "pwl", "PWL"),
    )
    for source, key, label in references:
        if source.get(key) is not None:
            figure.add_hline(y=float(source[key]), line_dash="dot", line_width=1,
                             annotation_text=label, annotation_position="left")

    # Trendlines are displayed with their actual confirmed/candidate status.
    for line in market_map.get("trendlines", []):
        a, b = line.get("anchor_1", {}), line.get("anchor_2", {})
        if not a.get("time") or not b.get("time"):
            continue
        status = line.get("status", "CANDIDATE")
        figure.add_trace(go.Scatter(
            x=[pd.Timestamp(a["time"]), pd.Timestamp(b["time"])],
            y=[float(a["price"]), float(b["price"])],
            mode="lines", name=f'{line.get("timeframe", "")} {line.get("role", "")} {status}',
            line={
                "dash": "solid" if status == "CONFIRMED_THREE_TOUCH"
                else "dot" if status == "INVALIDATED" else "dash",
                "width": 1.5,
            },
            hovertemplate="%{x}<br>%{y:.2f}<extra>%{fullData.name}</extra>",
        ))

    # Candidate/confirmed channel boundaries reuse the trendline anchor data.
    for channel in market_map.get("channels", []):
        for boundary_name in ("lower_boundary", "upper_boundary"):
            line = channel.get(boundary_name, {})
            a, b = line.get("anchor_1", {}), line.get("anchor_2", {})
            if a.get("time") and b.get("time"):
                figure.add_trace(go.Scatter(
                    x=[pd.Timestamp(a["time"]), pd.Timestamp(b["time"])],
                    y=[float(a["price"]), float(b["price"])],
                    mode="lines", name=f'{channel.get("timeframe", "")} channel {boundary_name}',
                    line={"width": 2},
                ))

    for fib in market_map.get("fibonacci", []):
        for level in fib.get("retracements", []):
            price = float(level["price"])
            figure.add_hline(
                y=price, line_dash="dash", line_width=1,
                annotation_text=f'Fib {float(level["ratio"]):.3f}',
                annotation_position="right",
            )
        if show_fibonacci_extensions:
            for level in fib.get("extensions", []):
                price = float(level["price"])
                figure.add_hline(
                    y=price, line_dash="dot", line_width=1,
                    annotation_text=f'Fib ext {float(level["ratio"]):.3f}',
                    annotation_position="right",
                )

    # Swing markers are useful visual anchors; they do not imply a signal.
    swings = market_map.get("swing_points", [])
    if swings:
        valid = [p for p in swings if p.get("time") and p.get("price") is not None]
        if valid:
            figure.add_trace(go.Scatter(
                x=[pd.Timestamp(p["time"]) for p in valid],
                y=[float(p["price"]) for p in valid],
                mode="markers",
                name="Confirmed swing points",
                marker={"symbol": "diamond", "size": 7},
                customdata=[[p.get("timeframe", ""), p.get("kind", "")] for p in valid],
                hovertemplate="%{x}<br>%{y:.2f}<br>%{customdata[0]} %{customdata[1]}<extra></extra>",
            ))

    # Elliott labels are opt-in; only rule-validated candidate sequences are drawn.
    # Ambiguous alternatives remain separately named rather than being collapsed.
    if show_elliott_wave:
        wave_map = market_map.get("elliott_wave", {})
        for timeframe, result in wave_map.get("timeframes", {}).items():
            for alternate_index, candidate in enumerate(result.get("candidates", []), start=1):
                labels = candidate.get("labels", [])
                if len(labels) < 6:
                    continue
                suffix = f" · alternate {alternate_index}" if len(result.get("candidates", [])) > 1 else ""
                figure.add_trace(go.Scatter(
                    x=[pd.Timestamp(point["time"]) for point in labels],
                    y=[float(point["price"]) for point in labels],
                    mode="lines+markers+text",
                    name=f'Elliott {timeframe} {candidate.get("direction", "candidate")}{suffix}',
                    text=[f'({point["wave_label"]})' for point in labels],
                    textposition="top center",
                    marker={"symbol": "circle", "size": 7},
                    line={"width": 1.5, "dash": "dot"},
                    customdata=[[point.get("confirmation_time", "")] for point in labels],
                    hovertemplate="%{x}<br>%{y:.2f}<br>%{text}<br>Pivot confirmed: %{customdata[0]}<extra></extra>",
                ))

    # Live EMA overlays are optional and never alter the fixed map. The
    # right-edge labels describe only a dynamic context candidate: an EMA is
    # called support/resistance only when price position and EMA slope agree.
    ema_labels = []
    for ema_index, column in enumerate(ema_columns):
        if column not in frame.columns:
            continue
        values = frame[column].dropna()
        state = "INSUFFICIENT_HISTORY"
        latest_value = float(values.iloc[-1]) if not values.empty else None
        if len(values) >= 2 and pd.notna(frame["Close"].iloc[-1]):
            previous_value = float(values.iloc[-2])
            latest_close = float(frame["Close"].iloc[-1])
            if latest_close > latest_value and latest_value > previous_value:
                state = "SUPPORT_CANDIDATE"
            elif latest_close < latest_value and latest_value < previous_value:
                state = "RESISTANCE_CANDIDATE"
            else:
                state = "MIXED"
        figure.add_trace(go.Scatter(
            x=frame.index, y=frame[column], mode="lines", name=column,
            line={"width": 1.2},
            hovertemplate=(
                "%{x}<br>%{y:.2f}<br>EMA context: " + state + "<extra>" + column + "</extra>"
            ),
        ))
        if latest_value is not None:
            ema_labels.append((column, state, latest_value, ema_index))

    # Leave a small right gutter for the three EMA context labels so they do
    # not sit on top of the final candle. Labels remain compact and readable.
    if len(frame.index) > 1:
        step = frame.index.to_series().diff().dropna().median()
        if pd.isna(step) or step <= pd.Timedelta(0):
            step = pd.Timedelta(minutes=5)
    else:
        step = pd.Timedelta(minutes=5)
    if ema_labels:
        for column, state, value, label_index in ema_labels:
            figure.add_annotation(
                x=x_end + step,
                y=value,
                xref="x",
                yref="y",
                text=f"{column.replace('_', ' ')} · {state} · {value:.2f}",
                showarrow=False,
                xanchor="left",
                yanchor="middle",
                yshift=(label_index - (len(ema_columns) - 1) / 2) * 10,
                font={"size": 9},
                bgcolor="rgba(15,23,42,0.78)",
                borderpad=2,
            )
        figure.update_xaxes(range=[x_start, x_end + step * 6])

    figure.update_layout(
        title=f"{title} · map {market_map['session_date']} (locked)",
        xaxis_title="Time",
        yaxis_title="Index price",
        template="plotly_dark",
        height=760,
        hovermode="x unified",
        xaxis_rangeslider_visible=False,
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.02, "x": 0},
        margin={"l": 45, "r": 45, "t": 95, "b": 45},
    )
    return figure
