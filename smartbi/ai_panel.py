"""AI panel docked on the right of the Dashboard and Insights pages.

Questions are answered in the panel. Requests that change the dashboard are interpreted, checked against the
data and shown as a proposal; nothing changes until the user clicks "Apply".
"""
from __future__ import annotations

import logging
import re

import streamlit as st

from . import calc, charts, describe as sheet_describe
from .analysis import detect_roles
from .i18n import t
from .ui import active_dataset, ai_error_text, analysis_data, bump_view, chips, get_assistant, get_db, get_view, groq_key, list_datasets, load_dataset, mark_done
from .view import Proposal, describe, filter_labels, how_to, propose, where_clause

log = logging.getLogger("smartbi.ai")
WIDTH = 410
YES = re.compile(r"^\s*(yes|y|ok|okay|apply|confirm|go|go ahead|do it|oui|d'accord|vas-y|appliquer?|confirmer?"
                 r"|ja|jawohl|mach das|anwenden|bestätigen|نعم|أجل|موافق|تطبيق)"
                 r"\s*[.!]*\s*$", re.I)
NO = re.compile(r"^\s*(no|n|cancel|stop|non|annuler?|nein|abbrechen|لا|إلغاء)\s*[.!]*\s*$", re.I)

SLIDE = ".32s cubic-bezier(.4, 0, .2, 1)"
# The panel stays in the page and slides in or out: the marker .ai-on says whether it is open.
PANEL_CSS = f"""
<style>
.st-key-ai_panel {{ position: fixed; top: 3.75rem; right: 0; bottom: 0; width: {WIDTH}px; z-index: 90;
  background: var(--card); border-left: 1px solid var(--line); box-shadow: -8px 0 24px rgba(15, 23, 42, .06);
  padding: 14px 18px 30px; overflow: hidden; flex-wrap: nowrap;
  transform: translateX(105%); visibility: hidden; transition: transform {SLIDE}, visibility 0s .32s; }}
.stApp:has(.ai-on) .st-key-ai_panel {{ transform: none; visibility: visible; transition: transform {SLIDE}, visibility 0s; }}
/* the messages take the height that is left, so the question box always keeps its margin at the bottom */
.st-key-ai_panel > div:has(> .st-key-ai_messages) {{ flex: 1 1 0 !important; height: auto !important; min-height: 0; }}
.st-key-ai_messages {{ height: 100% !important; }}
.st-key-ai_panel [data-testid="stChatMessage"] {{ padding: 8px 4px; gap: 8px; }}
.st-key-ai_panel .stButton button p {{ font-size: .88rem; }}
.st-key-ai_fab {{ transition: opacity .2s .18s, transform .25s .18s; }}
.stApp:has(.ai-on) .st-key-ai_fab {{ opacity: 0; transform: translateY(16px) scale(.9); pointer-events: none;
  visibility: hidden; transition: opacity .12s, transform .12s, visibility 0s .12s; }}
[data-testid="stMainBlockContainer"] {{ transition: padding {SLIDE}; }}
@media (min-width: 1000px) {{
  .stApp:has(.ai-on) [data-testid="stMainBlockContainer"] {{ padding-right: {WIDTH + 28}px; max-width: none; padding-left: 2rem; }}
}}
@media (max-width: 999px) {{ .st-key-ai_panel {{ width: 100%; }} }}
@media (prefers-reduced-motion: reduce) {{
  .st-key-ai_panel, .st-key-ai_fab, [data-testid="stMainBlockContainer"] {{ transition: none !important; }} }}
</style>"""


def _history() -> list[dict]:
    return st.session_state.setdefault("chat_history", [])


def _add(role: str, content: str, **extra) -> dict:
    st.session_state["chat_seq"] = st.session_state.get("chat_seq", 0) + 1
    turn = {"id": st.session_state["chat_seq"], "role": role, "content": content, **extra}
    _history().append(turn)
    return turn


def open_panel() -> None:
    st.session_state["ai_open"] = True
    if not st.session_state.get("menu_folded"):     # first opening: also fold the left menu (whole page)
        st.session_state["menu_folded"] = True
        st.session_state["ai_refresh"] = True


def reduce_panel() -> None:
    """Keep the conversation and redraw only this zone: the dashboard is not computed again."""
    st.session_state["ai_open"] = False


@st.cache_data(show_spinner=False)
def _facts(dataset_id: int, version: str) -> dict:
    db = get_db()
    info = db.get_dataset(dataset_id)
    return sheet_describe.dataset_facts(load_dataset(info), info, db.original_titles(dataset_id),
                                        db.import_log(dataset_id))


def _send(text: str) -> None:
    st.session_state["ai_pending"] = text


def _pending(ds_id: int) -> dict | None:
    """The proposal waiting for a decision, if any."""
    return next((t for t in reversed(_history())
                 if t.get("status") == "pending" and t.get("ds") == ds_id), None)


# --------------------------------------------------------------------------- decisions (button callbacks)
def _apply(turn: dict) -> None:
    if turn.get("status") != "pending":
        return
    turn["previous"] = get_view(turn["ds"])
    turn["status"] = "applied"
    info = get_db().get_dataset(turn["ds"])
    if turn["proposal"].calculation and info:
        calc.save_custom(info.table_name, turn["proposal"].calculation)
    bump_view(turn["ds"], turn["proposal"].view)
    st.session_state["ai_refresh"] = True         # redraw the whole page, not only the panel


def _cancel(turn: dict) -> None:
    turn["status"] = "cancelled"


def _undo(turn: dict) -> None:
    turn["status"] = "undone"
    info = get_db().get_dataset(turn["ds"])
    if turn["proposal"].calculation and info:
        calc.delete_custom(info.table_name, turn["proposal"].calculation.name)
    bump_view(turn["ds"], turn["previous"])
    st.session_state["ai_refresh"] = True


def _choose(turn: dict, actions: dict, label: str) -> None:
    """The user picked one of the corrections offered for a problem."""
    turn["status"] = "answered"
    _add("user", label, ds=turn["ds"])
    info = get_db().get_dataset(turn["ds"])
    if info:
        _propose(info, actions)


# --------------------------------------------------------------------------- processing
def _teach(info, actions: dict) -> None:
    """Explain the clicks. The steps come from the checked view, not from the AI: the names are those of the screen."""
    df = analysis_data(info)
    current = get_view(info.dataset_id, df)
    p = propose(df, current, actions) if current and actions else None
    if p and p.problems:
        _propose(info, actions)
        return
    if p and p.changes:
        steps = how_to(df, current, p)
        _add("assistant", t("**Here is how to do it yourself:**") + "\n\n"
             + "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1)) + "\n\n"
             + t("You will see **{rows} of {total} rows**. Do you want me to do it for you?", rows=f"{p.rows:,}",
                 total=f"{p.total:,}"), ds=info.dataset_id, status="pending", proposal=p)
        return
    roles = detect_roles(df)
    example = roles.default_dimension or t("Category")
    _add("assistant", t(
        "**How to use the filters**\n\n"
        "1. Open **{box}** at the top of the dashboard.\n"
        "2. **{measure}**: choose the number to study. The 🧮 figures, such as the profit, are calculated for you.\n"
        "3. **{by}**: choose what to compare, for example {example}.\n"
        "4. **{filter}**: choose a column, then choose the values to keep in the box that appears.\n"
        "5. **{period}**: choose the first and the last day.\n"
        "6. Read the paragraph **{see}** to check what the result means.\n\n"
        "The **?** next to each setting explains its role. Tell me what you want to see, for example “teach me how to show "
        "the profit by {example}”, and I will give you the exact steps.",
        box=t("🎛️ Analysis settings & filters"), measure=t("Measure"), by=t("Break down by"), example=example,
        filter=t("Filter on"), period=t("Period"), see=t("💬 What you see")), ds=info.dataset_id)


def _propose(info, actions: dict) -> None:
    df = analysis_data(info)
    current = get_view(info.dataset_id, df)
    if current is None:
        _add("assistant", t("This dataset has no numeric column, so there is no dashboard to change."),
             ds=info.dataset_id)
        return
    p: Proposal = propose(df, current, actions)
    if p.problems:
        options = [o for prob in p.problems for o in prob.options]
        _add("assistant", "\n\n".join("⚠️ " + prob.text for prob in p.problems)
             + ("" if options else "\n\n" + t("Nothing was changed.")), ds=info.dataset_id, status="problem", options=options)
    elif not p.changes:
        _add("assistant", t("The dashboard already shows this – nothing to change."), ds=info.dataset_id)
    else:
        _add("assistant", t("I checked your request against the data. I will:")
             + "\n\n" + "\n".join(f"- {c}" for c in p.changes)
             + "\n\n" + t("The dashboard will use **{rows} of {total} rows**. Shall I do it?", rows=f'{p.rows:,}',
                 total=f'{p.total:,}'),
             ds=info.dataset_id, status="pending", proposal=p)


STATUS_NOTE = {"applied": "(The user confirmed: this was applied.)", "undone": "(Undone: NOT active.)",
               "cancelled": "(NOT applied.)", "pending": "(NOT applied.)", "problem": "(Nothing was applied.)"}


def _for_commands(past: list[dict]) -> list[dict]:
    """Conversation for the command interpreter, saying which proposals were really applied."""
    return [{**t, "content": f"{t['content']}\n{STATUS_NOTE[t['status']]}"} if t.get("status") in STATUS_NOTE else t
            for t in past]


def _for_questions(past: list[dict]) -> list[dict]:
    """Conversation for data questions: only real questions and answers. Dashboard commands are left out, so a
    cancelled filter can never leak into a figure; the current filters are given separately."""
    keep = []
    for t in past:
        if t.get("status") in (*STATUS_NOTE, "answered", "clarify"):
            while keep and keep[-1]["role"] == "user":
                keep.pop()
        else:
            keep.append(t)
    while keep and keep[-1]["role"] == "user":
        keep.pop()
    return keep


def _answer_about(bot, message: str, info, past: list[dict]) -> None:
    text, verified = sheet_describe.answer_about(bot, message, _facts(info.dataset_id, str(info.imported_at)),
                                                 _for_questions(past))
    if not verified:
        scope = t("Computed directly from your sheet")
    else:               # nothing was checked when the text contains no figure
        scope = t("Figures checked against your sheet") if re.search(r"\d", text) else ""
    _add("assistant", text, ds=info.dataset_id, scope=scope)


def _stock_warning(df, sql: str) -> str:
    """Said by the code, not left to the AI: a figure computed on a stock list is not a profit already made."""
    b = calc.business_columns(df)
    if not (b.is_stock and b.quantity in sql):
        return ""
    used = lambda *columns: any(c and c in sql for c in columns)  # noqa: E731
    if used(b.unit_margin) or (used(b.sale_price) and used(b.unit_cost)):
        return t("It is what you would earn if all the quantity in stock were sold. It is not the profit already made: this "
                 "file has no sold quantities.")
    if used(b.sale_price):
        return t("It is the money you would receive if all the quantity in stock were sold. It is not the sales already "
                 "made.")
    return ""


def _process(message: str, info) -> None:
    ds = info.dataset_id
    waiting = _pending(ds)
    if waiting and YES.match(message):
        _add("user", message, ds=ds)
        _apply(waiting)
        return
    if waiting:
        _cancel(waiting)
        if NO.match(message):
            _add("user", message, ds=ds)
            return
    past = [t for t in _history() if t.get("ds") == ds]
    _add("user", message, ds=ds)
    if message == t("Teach me how to filter the dashboard"):       # the general guide needs no AI
        _teach(info, {})
        return
    try:
        bot = get_assistant()
        df = analysis_data(info)
        formulas = {name: c.sql for name, c in calc.calculated(df).items()}
        view = get_view(ds, df)
        view_text = describe(view) if view else "no dashboard (the dataset has no numeric column)"
        plan = bot.interpret(message, info, detect_roles(df), view_text, _for_commands(past))
        if plan["type"] == "dashboard":
            _propose(info, plan["actions"])
        elif plan["type"] == "teach":
            _teach(info, plan.get("actions") if isinstance(plan.get("actions"), dict) else {})
        elif plan["type"] == "clarify" and plan.get("question"):
            _add("assistant", str(plan["question"]), ds=ds, status="clarify",
                 options=[str(o) for o in (plan.get("options") or [])[:4]])
        elif plan["type"] == "about":
            _answer_about(bot, message, info, past)
        else:
            on_view = bool(view and view.is_filtered and plan.get("scope") == "view")
            ans = bot.ask(message, [info], _for_questions(past),
                          where=where_clause(view, get_db().dialect, formulas) if on_view else None,
                          calculations=formulas, direct=bool(st.session_state.get("ai_direct_on")))
            if ans.sql is None:         # no query behind the text: only facts of the sheet may be stated
                _answer_about(bot, message, info, past)
            else:
                scope = ""
                if ans.data is not None and view and view.is_filtered:
                    scope = (t("Computed on the filtered rows shown") if on_view
                             else t("Computed on the whole dataset"))
                _add("assistant", ans.text, ds=ds, warning=_stock_warning(df, ans.sql), sql=ans.sql, data=ans.data, chart=ans.chart, scope=scope,
                     direct=bool(st.session_state.get("ai_direct_on")))
        if getattr(bot, "used_model", None) != getattr(bot, "model", None):
            _history()[-1]["backup"] = bot.used_model
        mark_done("assistant")
    except Exception as exc:
        log.exception("AI panel request failed")
        _add("assistant", f"⚠️ {ai_error_text(exc)} " + t("The dashboard was not changed."), ds=ds)


# --------------------------------------------------------------------------- display
def _render_turn(turn: dict, ds_id: int, last: bool) -> None:
    with st.chat_message(turn["role"], avatar="🧑‍💼" if turn["role"] == "user" else "📊"):
        st.markdown(turn["content"].replace("$", "\\$"))
        status, tid = turn.get("status"), turn["id"]
        if turn.get("data") is not None and not turn["data"].empty:
            fig = None if turn.get("direct") else charts.auto_chart(turn["data"], turn.get("chart"))
            if fig is not None:
                st.plotly_chart(fig, width="stretch", key=f"ai_chart_{tid}", config={"displayModeBar": False})
            with st.expander(t("📋 Result table ({n} rows)", n=len(turn['data']))):
                st.dataframe(turn["data"], hide_index=True, width="stretch")
        if turn.get("warning"):
            st.caption(f"⚠️ {turn['warning']}")
        if turn.get("scope"):
            st.caption(f"📐 {turn['scope']}")
        if turn.get("backup"):
            st.caption(t("ℹ️ Daily quota of your AI model finished: answered by {backup}", backup=turn['backup']))
        if turn.get("sql"):
            # another key when the option changes, so that the box really opens or closes
            shown = bool(st.session_state.get("ai_sql_on"))
            with st.expander(t("🧾 SQL query used"), expanded=shown, key=f"ai_sqlbox_{tid}_{shown}"):
                st.code(turn["sql"], language="sql", wrap_lines=True)
        if turn.get("ds") != ds_id:
            return                                  # buttons only for the dataset on screen
        if status == "pending":
            c1, c2 = st.columns(2)
            c1.button(t("✅ Apply"), type="primary", key=f"ai_ok_{tid}", on_click=_apply, args=(turn,), width="stretch")
            c2.button(t("✖ Cancel"), key=f"ai_no_{tid}", on_click=_cancel, args=(turn,), width="stretch")
        elif status == "applied":
            st.html(chips([(t("✓ Applied to the dashboard"), "ok")]))
            if last:
                st.button(t("↩ Undo"), key=f"ai_undo_{tid}", on_click=_undo, args=(turn,))
        elif status in ("cancelled", "undone"):
            st.html(chips([(t("Cancelled – nothing changed") if status == "cancelled" else t("Undone"), "info")]))
        elif last and turn.get("options"):
            for i, opt in enumerate(turn["options"]):
                if status == "problem":
                    label, actions = opt
                    st.button(label, key=f"ai_opt_{tid}_{i}", on_click=_choose, args=(turn, actions, label),
                              width="stretch")
                else:
                    st.button(opt, key=f"ai_opt_{tid}_{i}", on_click=_send, args=(opt,), width="stretch")


def _suggestions(info) -> list[str]:
    df = analysis_data(info)
    roles = detect_roles(df)
    m, d = roles.default_measure, roles.default_dimension
    out = [t("What is this Excel about?")]
    if calc.business_columns(df).quantity and (roles.calculated or calc.business_columns(df).margin):
        out.append(t("How much do I earn?"))
    if d and df[d].notna().any():
        out.append(t("Show only {value}", value=df[d].dropna().astype(str).mode().iloc[0]))
    if m and roles.dates:
        out.append(t("Show {measure} per quarter", measure=m))
    if m and d:
        out.append(t("Which {dimension} has the highest total {measure}?", dimension=d, measure=m))
    if m and roles.dates:
        out.append(t("Which month had the highest {measure}?", measure=m))
    return out[:5] + [t("Teach me how to filter the dashboard")]


def _remember(name: str) -> None:
    """Keep the choice when the user visits a page without the panel (Streamlit forgets hidden widgets)."""
    st.session_state[f"{name}_on"] = st.session_state[name]


def _body() -> None:
    h1, h2, h3 = st.columns([4, 1, 1], vertical_alignment="center")
    h1.markdown(t("#### 🤖 Ask the AI"))
    h2.button("", icon=":material/delete_sweep:", key="ai_new", help=t("New conversation"), type="tertiary",
              on_click=lambda: st.session_state.update(chat_history=[]))
    h3.button("", icon=":material/remove:", key="ai_reduce", type="tertiary", on_click=reduce_panel,
              help=t("Reduce: the conversation is kept"))

    info = active_dataset() or next(iter(list_datasets()), None)
    if info is None:
        st.info(t("Import a file first, then ask your questions here."))
        return
    if not groq_key():
        st.info(t("🔑 Add your **Groq API key** in the left menu (or `GROQ_API_KEY` in the `.env` file) to "
                  "use the AI. The dashboard works without it."))
        return
    view = get_view(info.dataset_id, analysis_data(info))
    st.caption(f"📄 **{info.name}** · " + (t("{n} filter(s) active", n=len(filter_labels(view)))
                                          if view and view.is_filtered else t("no filter")))
    with st.container(horizontal=True, key="ai_options"):
        for name, label, hint in (
                ("ai_direct", t("⚡ Direct answer"), t("One short sentence with the figure, without chart or comments.")),
                ("ai_sql", t("🧾 Show the SQL"), t("Opens the SQL query used under each answer."))):
            if name not in st.session_state:
                st.session_state[name] = bool(st.session_state.get(f"{name}_on"))
            st.toggle(label, key=name, help=hint, on_change=_remember, args=(name,))
    messages = st.container(height=500, border=False, key="ai_messages")
    question = st.chat_input(t("Filter the dashboard or ask a question…"), key="ai_input")
    question = question or st.session_state.pop("ai_pending", None)

    with messages:
        shown = len(_history())
        if not shown and not question:
            st.markdown(t("Ask a question, or tell me what to show. I check your request and ask you "
                          "before changing the dashboard."))
            for i, s in enumerate(_suggestions(info)):
                st.button(s, key=f"ai_sugg_{i}", on_click=_send, args=(s,), width="stretch")
        for i, turn in enumerate(list(_history())):
            # a new message replaces any waiting proposal: do not draw its buttons again
            _render_turn({**turn, "status": None} if question and turn.get("status") == "pending" else turn,
                         info.dataset_id, i == shown - 1 and not question)
        if question:
            with st.chat_message("user", avatar="🧑‍💼"):
                st.markdown(question.replace("$", "\\$"))
            with st.spinner(t("Checking your request…")):
                _process(question, info)
            if st.session_state.pop("ai_refresh", False):      # "yes" typed in the chat
                st.rerun()
            for turn in _history()[shown + 1:]:
                _render_turn(turn, info.dataset_id, turn is _history()[-1])


@st.fragment
def render() -> None:
    """The panel, or the button that opens it. A fragment: opening and reducing redraw only this zone."""
    if st.session_state.pop("ai_refresh", False):
        st.rerun()
    st.html(PANEL_CSS)
    st.html(f'<span class="{"ai-on" if st.session_state.get("ai_open") else "ai-off"}"></span>')
    with st.container(key="ai_panel"):
        _body()
    turns = sum(t["role"] == "user" for t in _history())
    with st.container(key="ai_fab"):
        st.button(t("🤖 Ask AI") + (f" ({turns})" if turns else ""), type="primary", key="ai_open_btn",
                  on_click=open_panel, help=t("Open the AI panel") + (t(" – your conversation is kept") if turns else ""))
