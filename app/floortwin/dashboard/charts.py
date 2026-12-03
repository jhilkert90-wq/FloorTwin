"""Common chart output for the dashboard pages (0.29.0): fixed, readable charts without zoom."""

from __future__ import annotations

import streamlit as st

CONFIG = {"displayModeBar": False, "scrollZoom": False, "doubleClick": False, "responsive": True}


def show(fig, **kwargs) -> None:
    """Plotly chart without zoom/pan (hover stays), legend below the plot, full width."""
    fig.update_layout(dragmode=False, font=dict(size=12),
                      legend=dict(orientation="h", yref="container", yanchor="bottom", y=0, x=0, font=dict(size=11)))
    fig.update_xaxes(fixedrange=True, automargin=True)
    if any(getattr(t, "x", None) is not None and len(t.x) and hasattr(t.x[0], "hour") for t in fig.data):
        fig.update_xaxes(tickformat="%H:%M\n%d.%m.")    # one time axis, no clipped second date line
    fig.update_yaxes(fixedrange=True)
    st.plotly_chart(fig, width="stretch", config=CONFIG, **kwargs)
