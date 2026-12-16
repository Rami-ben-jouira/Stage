import streamlit as st

from smartbi import alerts, config, mailer, settings
from smartbi.i18n import LANGUAGES, lang, t
from smartbi.ui import card, check_alerts, hero, list_datasets, load_dataset, section, show_alert_outcome

GMAIL = {"host": "smtp.gmail.com", "port": 587, "security": "starttls"}


# ---------------------------------------------------------------- callbacks
def save_language() -> None:
    chosen = st.session_state.get("set_language")
    if chosen:
        settings.save(language=chosen)


def save_recipients() -> None:
    good, bad = mailer.split_addresses(st.session_state["set_recipients"])
    settings.save(recipients=good)
    st.session_state["set_recipients"] = good
    st.session_state["bad_recipients"] = bad


def change_rule(rule_id: str, field: str, widget: str) -> None:
    items = alerts.rules()
    for rule in items:
        if rule.id == rule_id:
            setattr(rule, field, st.session_state[widget])
    alerts.save_rules(items)


def delete_rule(rule_id: str) -> None:
    alerts.save_rules([r for r in alerts.rules() if r.id != rule_id])


def rule_text(rule: alerts.Rule) -> str:
    what = (t("total of **{column}** per **{group}**", column=rule.column, group=rule.group_by) if rule.group_by
            else t("**{column}** of each row", column=rule.column))
    limit = (t("below the column **{column}**", column=rule.threshold_column) if rule.threshold_column
             else t("below the threshold"))
    return f"📄 **{rule.dataset}** · {what} · {limit}"


# =========================================================================== page
hero(t("Settings"), t("Language, low-quantity alerts and email account."))

# ---------------------------------------------------------------- 1. language
section(t("Language of the application"), 1)
with card("language"):
    st.session_state["set_language"] = lang()
    st.segmented_control(t("Language"), list(LANGUAGES), key="set_language", format_func=LANGUAGES.get,
                         on_change=save_language, label_visibility="collapsed")
    st.caption(t("Menus, messages, insights, reports and emails use this language. Your data is never translated."))

# ---------------------------------------------------------------- 2. recipients
st.write("")
section(t("Managers who receive the emails"), 2)
with card("recipients"):
    current = settings.get("recipients")
    st.session_state["set_recipients"] = current
    st.multiselect(t("Email addresses"), current, key="set_recipients", accept_new_options=True,
                   on_change=save_recipients, placeholder=t("Type an address, then press Enter"))
    st.caption(t("One email is sent to all these addresses at once: the alerts, and the reports unless you choose "
                 "other recipients."))
    bad = st.session_state.pop("bad_recipients", None)
    if bad:
        st.error(t("These addresses are not valid: {bad}", bad=", ".join(bad)))
    elif not current:
        st.warning(t("Add at least one recipient."))

# ---------------------------------------------------------------- 3. alerts
st.write("")
section(t("Low-quantity alerts"), 3)
datasets = list_datasets()
with card("alerts"):
    on = st.toggle(t("Send an email automatically when a quantity is below its threshold"),
                   value=settings.get("alerts_enabled"), key="set_alerts_on")
    if on != settings.get("alerts_enabled"):
        settings.save(alerts_enabled=on)
    st.caption(t("The thresholds are checked each time you save a dataset. The same situation is sent only once."))

    rules = alerts.rules()
    for rule in rules:
        c1, c2, c3, c4 = st.columns([4, 1.5, 1, .6], vertical_alignment="bottom")
        c1.markdown(rule_text(rule))
        if rule.threshold_column:
            c2.caption(t("Limit of each row"))
        else:
            key = f"th_{rule.id}"
            c2.number_input(t("Threshold"), value=float(rule.threshold), key=key, step=1.0, format="%.10g",
                            on_change=change_rule, args=(rule.id, "threshold", key))
        key = f"on_{rule.id}"
        c3.toggle(t("Active"), value=rule.enabled, key=key, on_change=change_rule, args=(rule.id, "enabled", key))
        c4.button("🗑️", key=f"rm_{rule.id}", help=t("Delete this alert"), on_click=delete_rule, args=(rule.id,),
                  width="stretch")
        if all(d.table_name != rule.table for d in datasets):
            c1.caption(t("This dataset is no longer in the database: the alert waits for its next import."))
    if rules:
        b1, b2, _ = st.columns([1.3, 1.6, 2])
        if b1.button(t("🔎 Check now"), width="stretch", key="check_now",
                     help=t("Shows the items below their threshold. An email is sent only if the situation is new.")):
            check_alerts(datasets)
            if st.session_state["alert_outcome"].status == "none" and \
                    not any(r.error for r in st.session_state["alert_outcome"].results):
                st.success(t("No item is below its threshold."), icon="✅")
        if b2.button(t("📧 Send the alert again"), width="stretch", key="send_again",
                     help=t("Sends the current list to the managers, even if they already received it.")):
            check_alerts(datasets, force=True)
            if st.session_state["alert_outcome"].status == "none":
                st.success(t("No item is below its threshold."), icon="✅")
        show_alert_outcome()
        st.session_state.pop("alert_outcome", None)
    else:
        st.info(t("No alert yet. Create the first one below."), icon="🔔")

    with st.expander(t("➕ Add an alert"), expanded=not rules):
        if not datasets:
            st.caption(t("Import a file first, then come back here."))
        else:
            by_table = {d.table_name: d for d in datasets}
            stock = next((d.table_name for d in datasets if "stock" in d.name.lower()), datasets[0].table_name)
            c1, c2 = st.columns(2)
            table = c1.selectbox(t("Dataset"), list(by_table), index=list(by_table).index(stock), key="new_table",
                                 format_func=lambda k: by_table[k].name)
            df = load_dataset(by_table[table])
            numeric = alerts.numeric_columns(df)
            if not numeric:
                st.warning(t("This dataset has no numeric column to analyse."))
            else:
                quantity, minimum = alerts.suggest(df)
                column = c2.selectbox(t("Quantity to watch"), numeric, index=numeric.index(quantity or numeric[0]),
                                      key=f"new_col_{table}")
                groups = [None] + [c for c in df.columns if c not in numeric and 1 < df[c].nunique() < len(df)]
                c1, c2, c3 = st.columns(3)
                group = c1.selectbox(t("Compare"), groups, key=f"new_group_{table}",
                                     format_func=lambda g: t("Each row") if g is None
                                     else t("Total per {column}", column=g))
                others = [c for c in numeric if c != column]
                kinds = ["fixed"] + (["column"] if others else [])
                kind = c2.selectbox(t("Type of threshold"), kinds, key=f"new_kind_{table}",
                                    index=1 if minimum in others else 0,
                                    format_func={"fixed": t("The same number for all"),
                                                 "column": t("A column of the sheet")}.get)
                threshold, threshold_column = 0.0, None
                if kind == "fixed":
                    threshold = c3.number_input(t("Threshold"), value=10.0, step=1.0, format="%.10g",
                                                key=f"new_threshold_{table}")
                else:
                    threshold_column = c3.selectbox(t("Column with the threshold"), others, key=f"new_tcol_{table}",
                                                    index=others.index(minimum) if minimum in others else 0)
                rule = alerts.Rule(table, by_table[table].name, column, float(threshold), threshold_column, group)
                found = alerts.evaluate(df, rule)
                st.caption(t("With this threshold, {n} item(s) are below the limit today.", n=f"{len(found.items):,}"))
                if st.button(t("➕ Add this alert"), type="primary", key="add_rule"):
                    alerts.save_rules(alerts.rules() + [rule])
                    st.rerun()

# ---------------------------------------------------------------- 4. email account
st.write("")
section(t("Email account used for sending"), 4)
with card("smtp"):
    smtp = settings.get("smtp")
    ready = mailer.is_configured()
    if ready:
        st.success(t("Ready: emails are sent from {user}.", user=smtp["user"]), icon="✅")
    else:
        st.warning(t("Not set up yet: no email can be sent until you fill in this section."), icon="✉️")
    is_gmail = smtp["host"] == GMAIL["host"]
    provider = st.radio(t("Provider"), ["gmail", "other"], index=0 if is_gmail else 1, horizontal=True,
                        key="smtp_provider", format_func={"gmail": "Gmail", "other": t("Other")}.get)
    with st.form("smtp_form", border=False):
        c1, c2 = st.columns(2)
        user = c1.text_input(t("Sender address"), smtp["user"], placeholder="name@gmail.com")
        sender = c2.text_input(t("Sender name"), smtp["sender_name"])
        server = dict(GMAIL)
        if provider == "other":
            c1, c2, c3 = st.columns([2, 1, 1])
            server = {
                "host": c1.text_input(t("SMTP server"), "" if is_gmail else smtp["host"],
                                      placeholder="smtp.example.com").strip(),
                "port": int(c2.number_input(t("Port"), 1, 65535, int(smtp["port"]))),
                "security": c3.selectbox(t("Security"), ["starttls", "ssl"],
                                         index=0 if smtp["security"] == "starttls" else 1,
                                         format_func={"starttls": "STARTTLS (587)", "ssl": "SSL/TLS (465)"}.get)}
        password = ""
        if config.SMTP_PASSWORD:
            st.caption(t("🔐 Password configured on the server (.env file)."))
        else:
            password = st.text_input(
                t("App password") if provider == "gmail" else t("Password"), type="password",
                placeholder=t("Saved – leave empty to keep it") if ready else "",
                help=t("It is kept by Windows Credential Manager, never in a file of the application."))
        if provider == "gmail":
            st.caption(t("Gmail does not accept your usual password here. Turn on 2-step verification, create an app "
                         "password at [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords), "
                         "then paste its 16 letters above."))
        submitted = st.form_submit_button(t("💾 Save the account"), type="primary")
    if submitted:
        user = user.strip()
        # a saved password is never sent to another server or account than the one it was typed for
        moved = (server["host"], user) != (smtp["host"], smtp["user"])
        if not mailer.is_email(user):
            st.error(t("These addresses are not valid: {bad}", bad=user or "–"))
        elif not server["host"]:
            st.error(t("Enter the name of the SMTP server."))
        elif not config.SMTP_PASSWORD and not password and (moved or not ready):
            st.error(t("Enter the password of this account."))
        elif password and not settings.store_smtp_password(user, password):
            st.error(t("The password could not be saved on this computer. Put it in the .env file instead: "
                       "SMARTBI_SMTP_PASSWORD."))
        else:
            if moved and smtp["user"] and smtp["user"] != user:
                settings.store_smtp_password(smtp["user"], "")
            settings.save(smtp={**server, "user": user, "sender_name": sender.strip() or "SmartBI"})
            st.session_state["smtp_saved"] = True
            st.rerun()
    if st.session_state.pop("smtp_saved", False):
        st.toast(t("Email account saved. Send a test to check it."), icon="✅")
    if ready and st.button(t("📨 Send a test email to {user}", user=smtp["user"]), key="smtp_test"):
        with st.spinner(t("Sending…")):
            try:
                mailer.send([smtp["user"]], t("SmartBI test email"),
                            t("This is a test: SmartBI can send emails from this account."))
                st.success(t("Test email sent. Check the inbox of {user}.", user=smtp["user"]), icon="📨")
            except mailer.MailError as exc:
                st.error(str(exc), icon="⚠️")
