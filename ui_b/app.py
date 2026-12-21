"""Streamlit test client for the Phase B API: Ask, "how made", verdict buttons, Logs.

    PHASE_B_TEST_PRIVATE_KEY_FILE=path/to/test_private.pem  (throw-away TEST key; the API needs the
    matching public key, plus PHASE_B_JWT_AUDIENCE / PHASE_B_JWT_ISSUER on both sides)
    PHASE_B_API_URL=http://127.0.0.1:8000
    uv run streamlit run ui_b/app.py

For tests and local checks only. Tokens are signed test tokens from the test role table (SEC-6)."""
from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import streamlit as st  # noqa: E402

from phase_b.flow import disclosures  # noqa: E402
from ui_b import client as uc  # noqa: E402
from ui_b import render  # noqa: E402
from ui_b import roles  # noqa: E402


def _draw_chart(spec, locale) -> None:
    plan = render.chart_plan(spec, locale)
    if plan is None:
        return
    st.caption(spec.title)
    df, x, y = plan.frame, plan.x, plan.y
    if plan.kind == "line":
        st.line_chart(df, x=x, y=y)
    elif plan.kind == "bar_h":
        st.bar_chart(df, x=x, y=y, horizontal=True)
    elif plan.kind == "bar_grouped":
        st.bar_chart(df, x=x, y=y, stack=False)
    elif plan.kind == "stacked_bar":
        st.bar_chart(df, x=x, y=y, stack=True)
    elif plan.kind == "donut":
        import altair as alt
        st.altair_chart(alt.Chart(df).mark_arc(innerRadius=50).encode(
            theta=alt.Theta(y[0], type="quantitative"), color=alt.Color(x or y[0])))
    else:                                      # bar_diverging: bars on both sides of zero
        st.bar_chart(df, x=x, y=y, stack=False)
    if plan.caption:
        st.caption(plan.caption)


def _draw_table(spec, locale) -> None:
    built = render.table_frame(spec.data, locale)
    if built is None:
        return
    st.caption(spec.title)
    st.dataframe(built[0], hide_index=True)
    if built[1]:
        st.caption(built[1])


def _draw_values(card, locale) -> None:
    """KPI cards, charts, tables and overflow tables from `data`; a visual with no data shows nothing."""
    shown = [render.kpi_text(k, locale) for k in card.kpi_cards]
    shown = [s for s in shown if s]
    for col, (title, text) in zip(st.columns(len(shown)) if shown else [], shown):
        col.metric(title, text)
    for c in card.charts:
        _draw_chart(c, locale)
    for t in [*card.tables, *card.overflow_tables]:
        _draw_table(t, locale)


VERDICTS = ["correct", "wrong_member", "wrong_time", "wrong_number", "should_clarify",
            "policy_leak", "not_covered_ok", "not_covered_wrong"]

st.set_page_config(page_title="Phase B test client", layout="wide")
st.title("Phase B test client")

key_file = os.environ.get("PHASE_B_TEST_PRIVATE_KEY_FILE")
audience, issuer = os.environ.get("PHASE_B_JWT_AUDIENCE"), os.environ.get("PHASE_B_JWT_ISSUER")
if not (key_file and audience and issuer):
    st.warning("Set PHASE_B_TEST_PRIVATE_KEY_FILE, PHASE_B_JWT_AUDIENCE and PHASE_B_JWT_ISSUER "
               "to use the test client (see the top of ui_b/app.py).")
    st.stop()

table = roles.load_roles()
role = st.sidebar.selectbox("Test user", table, format_func=lambda r: r["label"])
session_id = st.session_state.setdefault("session_id", f"ui_{uuid.uuid4().hex[:8]}")
api = uc.ApiClient(os.environ.get("PHASE_B_API_URL", "http://127.0.0.1:8000"),
                   uc.mint(Path(key_file).read_text(), role, audience=audience, issuer=issuer))
st.session_state.setdefault("calls", [])

ask_tab, logs_tab = st.tabs(["Ask", "Logs"])
with ask_tab:
    question = st.text_input("Question")
    if st.button("Ask") and question:
        try:
            st.session_state["turn"] = api.ask(question, session_id)
        except uc.ApiRefused as e:
            st.session_state["turn"] = None
            st.error(f"Refused ({e.status}): {e.detail}")
        st.session_state["calls"] += api.log
        api.log.clear()
    turn = st.session_state.get("turn")
    if turn:
        st.caption(f"turn {turn.turn_id} - trace {turn.trace_id}")
        for card in turn.answers:
            with st.container(border=True):
                st.markdown(f"**{card.route}** - {card.status}")
                if card.narrative:
                    st.write(card.narrative)
                _draw_values(card, turn.locale)
                if card.clarify_question:
                    st.info(card.clarify_question)
                if card.clarify_state_id:
                    sid = card.clarify_state_id
                    labels = [o.label for o in card.clarify_options]
                    picked = st.radio("Pick one", labels, index=None, key=f"clr_{sid}") if labels else None
                    typed = st.text_input("Or answer in words", key=f"clrt_{sid}")
                    if st.button("Answer", key=f"clrb_{sid}"):
                        try:
                            if typed.strip():
                                st.session_state["turn"] = api.clarify(sid, free_text=typed.strip(),
                                                                       session_id=session_id)
                            elif picked is not None:
                                st.session_state["turn"] = api.clarify(
                                    sid, option_index=labels.index(picked), session_id=session_id)
                            else:
                                st.warning("Pick an option or type an answer.")
                        except uc.ApiRefused as e:
                            st.error(f"Refused ({e.status}): {e.detail}")
                        st.session_state["calls"] += api.log
                        api.log.clear()
                        if st.session_state["turn"] is not turn:
                            st.rerun()
                with st.expander("How made"):
                    if card.how_made:
                        for note in disclosures.shown(card.how_made):        # plain sentences, never the raw key
                            st.markdown(f"- {note}")
                        st.json({**card.how_made.model_dump(mode="json"),
                                 "definitions": disclosures.public_definitions(card.how_made)})
                    else:
                        st.json({"how_made": None})
                choice = st.selectbox("Verdict", VERDICTS, key=f"v_{card.verdict_target_id}")
                if st.button("Send verdict", key=f"b_{card.verdict_target_id}"):
                    try:
                        api.verdict(turn.turn_id, card.verdict_target_id, choice)
                        st.success("Verdict saved for this card only.")
                    except uc.ApiRefused as e:
                        st.error(f"Refused ({e.status}): {e.detail}")
                    st.session_state["calls"] += api.log
                    api.log.clear()
with logs_tab:
    st.caption("Endpoint and status only: no question text, no token.")
    st.table(st.session_state["calls"])
