import json
import re
import secrets
import time

import psycopg
import streamlit as st

import auth
import chat
import db
import gmail_tool
import privacy
import tools
import verify

WORDS = {
    "en": {
        "title": "Check your order",
        "read": "Privacy notice",
        "choose": "First choose one of the buttons above",
        "agree": "Agree and chat with AI",
        "without": "Continue without AI",
        "end": "End chat",
        "sign_out": "Sign out",
        "ask_order": "What is your order number? For example RG-1003.",
        "bad_order": "I did not find an order number. Type it as written, for example RG-1003.",
        "ask_email": "What is the e-mail address on that order?",
        "bad_email": "That is not an e-mail address. Please type it again.",
        "sent": "If these details match an order, a 6-digit code is on its way to that e-mail address. Type the code. "
                "Type NEW to start with other details.",
        "bad_code": "Type the 6-digit code, or NEW to start with other details.",
        "verified": "Verified. Here is your order:",
        "ask_ai": "You can now ask about this order.",
        "no_ai": "The AI chat is off, so here is your order from our records:",
        "turn_on": "Turn on the AI chat",
        "withdraw": "Withdraw my consent",
        "withdrawn": "Consent withdrawn. The AI chat is off.",
        "turned_on": "The AI chat is on. Ask about this order.",
        "download": "Download my data",
        "hint_order": "Order number",
        "hint_email": "E-mail address",
        "hint_code": "6-digit code",
        "hint_ask": "Ask about this order",
        "choose_mode_title": "Choose how to use the order agent",
        "access_mode_label": "Access mode",
        "mode_account": "Use with an account (no double verification)",
        "mode_guest": "Use without an account (guest)",
        "continue_guest": "Continue without an account",
        "tab_signin": "Sign In",
        "tab_create": "Create Account",
        "tab_forgot": "Forgot Password",
        "email_label": "Email",
        "password_label": "Password",
        "signin_btn": "Sign in",
        "fullname_label": "Full name",
        "create_pw_label": "Password (min 8 chars, uppercase, lowercase, number, and symbol like @)",
        "pw_rule_hint": "Password must include uppercase, lowercase, a number, and a symbol (such as @), at least 8 characters.",
        "confirm_pw_label": "Confirm password",
        "create_btn": "Create account",
        "signup_code_sent": "A 6-digit code was sent to {email}. Enter it below to confirm your account.",
        "signup_code_label": "6-digit confirmation code",
        "confirm_signup_btn": "Confirm and create account",
        "cancel_signup_btn": "Start over",
        "forgot_hint": "Enter your account email to receive a password reset link that expires in 10 minutes.",
        "forgot_btn": "Send reset link",
        "forgot_sent": "If an account exists for that email, a reset link (valid for 10 minutes) has been sent.",
        "pw_mismatch": "Passwords do not match.",
        "pw_updated": "Password updated. You can now sign in.",
        "reset_title": "Change password (10-minute reset link)",
        "reset_invalid": "This reset link is invalid or has expired (links expire after 10 minutes).",
        "back_signin": "Return to sign in",
        "reset_info": "Resetting password for **{email}**. Complete this form within 10 minutes of requesting the link.",
        "new_pw_label": "New password (min 8 chars, uppercase, lowercase, number, and symbol like @)",
        "save_pw_btn": "Save new password",
        "signed_in_as": "Signed in as **{email}** — orders under this email do not require a 6-digit code.",
        "guest_mode_info": "Guest mode — order number, email, and 6-digit email code are required.",
        "no_order_under_acct": "No order {order_code} was found under {masked_email}.",
        "email_exists_msg": "email existed in the system. Please Log in.",
        "forgot_click_reset": "Forgot password? Click here to reset password.",
        "staff_page_title": "Agent Work Page",
        "staff_signed_in_as": "Signed in as staff **{email}** (role: emp)",
        "staff_tab_dashboard": "Dashboard",
        "staff_tab_pending": "Pending Approval",
        "metric_past_week": "Completed (Past Week)",
        "metric_yesterday": "Completed (Yesterday)",
        "metric_today": "Completed (Today)",
        "metric_pending_today": "Pending (Today)",
        "no_pending_approvals": "No pending approvals right now.",
        "approve_btn": "Approve",
        "reject_btn": "Reject",
    },
    "ms": {
        "title": "Semak pesanan anda",
        "read": "Notis privasi",
        "choose": "Pilih satu butang di atas dahulu",
        "agree": "Setuju dan sembang AI",
        "without": "Teruskan tanpa AI",
        "end": "Tamatkan sembang",
        "sign_out": "Log keluar",
        "ask_order": "Apakah nombor pesanan anda? Contohnya RG-1003.",
        "bad_order": "Nombor pesanan tidak dijumpai. Taip seperti yang tertulis, contohnya RG-1003.",
        "ask_email": "Apakah alamat e-mel pada pesanan itu?",
        "bad_email": "Itu bukan alamat e-mel. Sila taip semula.",
        "sent": "Jika butiran ini sepadan dengan pesanan, kod 6 digit sedang dihantar ke alamat e-mel tersebut. "
                "Taip kod itu. Taip BARU untuk mula dengan butiran lain.",
        "bad_code": "Taip kod 6 digit, atau BARU untuk mula dengan butiran lain.",
        "verified": "Disahkan. Ini pesanan anda:",
        "ask_ai": "Anda boleh bertanya tentang pesanan ini.",
        "no_ai": "Sembang AI dimatikan, jadi ini pesanan anda daripada rekod kami:",
        "turn_on": "Hidupkan sembang AI",
        "withdraw": "Tarik balik persetujuan",
        "withdrawn": "Persetujuan ditarik balik. Sembang AI dimatikan.",
        "turned_on": "Sembang AI dihidupkan. Tanya tentang pesanan ini.",
        "download": "Muat turun data saya",
        "hint_order": "Nombor pesanan",
        "hint_email": "Alamat e-mel",
        "hint_code": "Kod 6 digit",
        "hint_ask": "Tanya tentang pesanan ini",
        "choose_mode_title": "Pilih cara anda ingin menggunakan ejen pesanan",
        "access_mode_label": "Mod akses",
        "mode_account": "Guna dengan akaun (tanpa pengesahan berganda)",
        "mode_guest": "Guna tanpa akaun (tetamu)",
        "continue_guest": "Teruskan tanpa akaun",
        "tab_signin": "Log Masuk",
        "tab_create": "Cipta Akaun",
        "tab_forgot": "Lupa Kata Laluan",
        "email_label": "E-mel",
        "password_label": "Kata laluan",
        "signin_btn": "Log masuk",
        "fullname_label": "Nama penuh",
        "create_pw_label": "Kata laluan (min 8 aksara, huruf besar, huruf kecil, nombor, dan simbol seperti @)",
        "pw_rule_hint": "Kata laluan mesti mengandungi huruf besar, huruf kecil, nombor, dan simbol (seperti @), sekurang-kurangnya 8 aksara.",
        "confirm_pw_label": "Sahkan kata laluan",
        "create_btn": "Cipta akaun",
        "signup_code_sent": "Kod 6 digit telah dihantar ke {email}. Masukkan kod di bawah untuk mengesahkan akaun anda.",
        "signup_code_label": "Kod pengesahan 6 digit",
        "confirm_signup_btn": "Sahkan dan cipta akaun",
        "cancel_signup_btn": "Mula semula",
        "forgot_hint": "Masukkan e-mel akaun anda untuk menerima pautan set semula kata laluan yang tamat tempoh dalam 10 minit.",
        "forgot_btn": "Hantar pautan set semula",
        "forgot_sent": "Jika akaun wujud untuk e-mel tersebut, pautan set semula (sah selama 10 minit) telah dihantar.",
        "pw_mismatch": "Kata laluan tidak sepadan.",
        "pw_updated": "Kata laluan dikemas kini. Anda kini boleh log masuk.",
        "reset_title": "Tukar kata laluan (pautan set semula 10 minit)",
        "reset_invalid": "Pautan set semula ini tidak sah atau telah tamat tempoh (pautan tamat selepas 10 minit).",
        "back_signin": "Kembali ke log masuk",
        "reset_info": "Menetapkan semula kata laluan untuk **{email}**. Lengkapkan borang ini dalam masa 10 minit selepas pautan diminta.",
        "new_pw_label": "Kata laluan baharu (min 8 aksara, huruf besar, huruf kecil, nombor, dan simbol seperti @)",
        "save_pw_btn": "Simpan kata laluan baharu",
        "signed_in_as": "Dilaporkan masuk sebagai **{email}** — pesanan di bawah e-mel ini tidak memerlukan kod 6 digit.",
        "guest_mode_info": "Mod tetamu — nombor pesanan, e-mel dan kod e-mel 6 digit diperlukan.",
        "no_order_under_acct": "Tiada pesanan {order_code} dijumpai di bawah {masked_email}.",
        "email_exists_msg": "E-mel sudah wujud dalam sistem. Sila Log Masuk.",
        "forgot_click_reset": "Lupa kata laluan? Klik di sini untuk tetapkan semula kata laluan.",
        "staff_page_title": "Halaman Kerja Ejen",
        "staff_signed_in_as": "Dilaporkan masuk sebagai staf **{email}** (peranan: emp)",
        "staff_tab_dashboard": "Papan Pemuka",
        "staff_tab_pending": "Kelulusan Tertunggak",
        "metric_past_week": "Selesai (Minggu Lalu)",
        "metric_yesterday": "Selesai (Semalam)",
        "metric_today": "Selesai (Hari Ini)",
        "metric_pending_today": "Tertunggak (Hari Ini)",
        "no_pending_approvals": "Tiada kelulusan tertunggak buat masa ini.",
        "approve_btn": "Luluskan",
        "reject_btn": "Tolak",
    },
}

st.set_page_config(page_title="Riverside Gadgets: check your order", page_icon=":speech_balloon:")
language = privacy.LANGUAGES[st.radio("Language / Bahasa", list(privacy.LANGUAGES), horizontal=True, key="language")]
T = WORDS[language]
st.title(T["title"])


@st.cache_resource(ttl=3600)
def housekeeping() -> None:
    privacy.purge()
    auth.ensure_tables()


if privacy.problems():
    st.error("This page is not set up yet. Run: python backend/manage.py check-db")
    st.stop()
try:
    with db.connect() as conn:
        conn.execute("SELECT 1 FROM challenges, notices, acknowledgements, consents, access_log LIMIT 1")
    housekeeping()
except (psycopg.Error, RuntimeError):
    st.error("The database is not ready. Run: python backend/manage.py check-db")
    st.stop()

state = st.session_state
CHAT_KEYS = ("step", "ref", "messages", "history", "order_id", "email", "challenge", "seen", "tick", "tick_later")


def inject_history_guard(epoch: str) -> None:
    snippet = (
        f"<script>(function(){{const epoch=\"{epoch}\";try{{"
        f"window.history.replaceState({{epoch:epoch}},\"\",window.location.href);"
        f"window.history.pushState({{epoch:epoch,step:\"guard\"}},\"\",window.location.href);"
        f"window.onpopstate=function(){{window.history.pushState({{epoch:epoch,step:\"guard\"}},\"\",window.location.href);window.location.replace(window.location.href);}};"
        f"window.addEventListener(\"pageshow\",function(e){{if(e.persisted){{window.location.replace(window.location.href);}}}});"
        f"}}catch(err){{}}}})();</script>"
    )
    if hasattr(st, "html"):
        st.html(snippet)
    else:
        import streamlit.components.v1 as components
        components.html(snippet, height=0)


def reset_chat() -> None:
    for key in CHAT_KEYS:
        state.pop(key, None)
    state.step = "notice"
    state.ref = secrets.token_urlsafe(24)
    state.messages = []
    state.history = []
    if state.get("auth_user"):
        state.email = state["auth_user"]["email"]


def sign_out() -> None:
    for key in CHAT_KEYS:
        state.pop(key, None)
    state.pop("auth_user", None)
    state.pop("entry_mode", None)
    state.pop("signup_challenge_id", None)
    state.pop("signup_email", None)
    state.pop("pending_reset_email", None)
    state.auth_epoch = secrets.token_hex(12)
    st.query_params.clear()
    st.rerun()


if "auth_epoch" not in state:
    state.auth_epoch = secrets.token_hex(12)

if "step" in state and time.time() - state.get("seen", 0) > privacy.IDLE_MINUTES * 60:
    reset_chat()
if "step" not in state:
    reset_chat()
state.seen = time.time()

inject_history_guard(state.auth_epoch)

reset_token = st.query_params.get("reset_token")
if reset_token:
    st.subheader(T["reset_title"])
    reset_email = auth.get_valid_reset_email(reset_token)
    if not reset_email:
        st.error(T["reset_invalid"])
        if st.button(T["back_signin"]):
            st.query_params.clear()
            st.rerun()
        st.stop()

    st.info(T["reset_info"].format(email=reset_email))
    st.caption(T["pw_rule_hint"])
    with st.form("change_password_form"):
        pw1 = st.text_input(T["new_pw_label"], type="password")
        pw2 = st.text_input(T["confirm_pw_label"], type="password")
        ok_reset = st.form_submit_button(T["save_pw_btn"], type="primary")
    if ok_reset:
        if pw1 != pw2:
            st.error(T["pw_mismatch"])
        else:
            try:
                auth.reset_password(reset_token, pw1)
                st.success(T["pw_updated"])
                st.query_params.clear()
            except auth.AuthError as err:
                st.error(str(err))
    st.stop()

if not state.get("entry_mode"):
    st.subheader(T["choose_mode_title"])
    option = st.radio(
        T["access_mode_label"],
        [T["mode_account"], T["mode_guest"]],
        horizontal=True,
    )

    if option == T["mode_guest"]:
        if st.button(T["continue_guest"], type="primary"):
            state.auth_user = None
            state.entry_mode = "guest"
            state.auth_epoch = secrets.token_hex(12)
            reset_chat()
            st.rerun()
        st.stop()

    tab_signin, tab_create, tab_forgot = st.tabs([T["tab_signin"], T["tab_create"], T["tab_forgot"]])

    with tab_signin:
        with st.form("signin_form"):
            in_email = st.text_input(T["email_label"])
            in_password = st.text_input(T["password_label"], type="password")
            in_submit = st.form_submit_button(T["signin_btn"], type="primary")
        if in_submit:
            try:
                user = auth.sign_in(in_email, in_password)
                state.auth_user = user
                state.entry_mode = "account"
                state.auth_epoch = secrets.token_hex(12)
                reset_chat()
                st.rerun()
            except auth.AuthError as err:
                st.error(str(err))

    with tab_create:
        if not state.get("signup_challenge_id"):
            st.caption(T["pw_rule_hint"])
            with st.form("create_account_form"):
                up_name = st.text_input(T["fullname_label"])
                up_email = st.text_input(T["email_label"])
                up_password = st.text_input(T["create_pw_label"], type="password")
                up_password2 = st.text_input(T["confirm_pw_label"], type="password")
                up_submit = st.form_submit_button(T["create_btn"], type="primary")
            if up_submit:
                if up_password != up_password2:
                    st.error(T["pw_mismatch"])
                    state.pop("pending_reset_email", None)
                else:
                    try:
                        challenge_id = auth.begin_account_signup(up_name, up_email, up_password)
                        state.pop("pending_reset_email", None)
                        state.signup_challenge_id = challenge_id
                        state.signup_email = up_email.strip().lower()
                        st.rerun()
                    except auth.AccountExistsError:
                        state.pending_reset_email = up_email.strip().lower()
                        st.error(T["email_exists_msg"])
                    except (auth.AuthError, gmail_tool.MailError) as err:
                        state.pop("pending_reset_email", None)
                        st.error(str(err))
        else:
            st.info(T["signup_code_sent"].format(email=state.get("signup_email", "")))
            with st.form("confirm_signup_form"):
                otp_code = st.text_input(T["signup_code_label"], max_chars=6)
                otp_submit = st.form_submit_button(T["confirm_signup_btn"], type="primary")
            if otp_submit:
                try:
                    user = auth.confirm_account_signup(state.signup_challenge_id, otp_code)
                    state.pop("signup_challenge_id", None)
                    state.pop("signup_email", None)
                    state.pop("pending_reset_email", None)
                    state.auth_user = user
                    state.entry_mode = "account"
                    state.auth_epoch = secrets.token_hex(12)
                    reset_chat()
                    st.rerun()
                except auth.AccountExistsError:
                    state.pending_reset_email = state.get("signup_email", "")
                    state.pop("signup_challenge_id", None)
                    state.pop("signup_email", None)
                    st.error(T["email_exists_msg"])
                except auth.AuthError as err:
                    st.error(str(err))

            if st.button(T["cancel_signup_btn"], key="btn_cancel_signup"):
                state.pop("signup_challenge_id", None)
                state.pop("signup_email", None)
                st.rerun()

        if state.get("pending_reset_email"):
            if st.button(T["forgot_click_reset"], key="btn_reset_from_exists"):
                try:
                    auth.send_reset_link(state.pending_reset_email)
                    st.success(T["forgot_sent"])
                except (auth.AuthError, gmail_tool.MailError) as err:
                    st.error(str(err))

    with tab_forgot:
        st.caption(T["forgot_hint"])
        with st.form("forgot_password_form"):
            fp_email = st.text_input(T["email_label"], key="fp_email_input")
            fp_submit = st.form_submit_button(T["forgot_btn"], type="primary")
        if fp_submit:
            try:
                auth.send_reset_link(fp_email)
                st.success(T["forgot_sent"])
            except (auth.AuthError, gmail_tool.MailError) as err:
                st.error(str(err))

    st.stop()

col_info, col_action = st.columns([3, 1])
with col_info:
    if state.get("entry_mode") == "account" and state.get("auth_user"):
        if (state["auth_user"].get("role") or "customer") == "emp":
            st.caption(T["staff_signed_in_as"].format(email=state["auth_user"]["email"]))
        else:
            st.caption(T["signed_in_as"].format(email=state["auth_user"]["email"]))
    else:
        st.caption(T["guest_mode_info"])
with col_action:
    if state.get("entry_mode") == "account":
        st.button(T["sign_out"], on_click=sign_out, width="stretch")
    elif state.step != "notice":
        st.button(T["end"], on_click=reset_chat, width="stretch")

if state.get("entry_mode") == "account" and (state.get("auth_user") or {}).get("role") == "emp":
    st.subheader(T["staff_page_title"])
    staff_email = state["auth_user"]["email"]
    metrics = auth.get_staff_metrics()
    pending_items = auth.list_pending_approvals()

    tab_dash, tab_pending = st.tabs([T["staff_tab_dashboard"], T["staff_tab_pending"]])

    with tab_dash:
        c1, c2, c3, c4 = st.columns(4)
        c1.metric(T["metric_past_week"], metrics["past_week_completed"])
        c2.metric(T["metric_yesterday"], metrics["yesterday_completed"])
        c3.metric(T["metric_today"], metrics["today_completed"])
        c4.metric(T["metric_pending_today"], metrics["pending_today"])

    with tab_pending:
        if not pending_items:
            st.info(T["no_pending_approvals"])
        else:
            for item in pending_items:
                with st.container(border=True):
                    st.markdown(f"**{item['order_id']}** — {item['request_type']}")
                    st.caption(item["customer_msg"])
                    b_col1, b_col2, _ = st.columns([1, 1, 4])
                    if b_col1.button(T["approve_btn"], key=f"approve_{item['id']}", type="primary"):
                        auth.resolve_approval(item["id"], "approved", staff_email)
                        st.rerun()
                    if b_col2.button(T["reject_btn"], key=f"reject_{item['id']}"):
                        auth.resolve_approval(item["id"], "rejected", staff_email)
                        st.rerun()

    st.stop()


def say(text: str, who: str = "assistant") -> None:
    state.messages.append((who, text))


def mask(email: str) -> str:
    name, _, domain = email.partition("@")
    return f"{name[:1]}***@{domain}"


def choose(ai: bool) -> None:
    if ai and not state.get("tick"):
        return
    privacy.record_choice(state.ref, language, ai)
    state.step = "order"
    say(WORDS[language]["ask_order"])


def current_order() -> dict | None:
    if not state.order_id or not state.email:
        return None
    return verify.find_order(state.order_id, state.email)


def received() -> None:
    text = (state.typed or "").strip()
    state.seen = time.time()

    if state.step in ("email", "code") and text.upper() in ("NEW", "BARU"):
        state.step = "order"
        say(text.upper(), "user")
        say(T["ask_order"])
    elif state.step == "order":
        found = re.search(r"\b[A-Za-z]{2}-\d{3,10}\b", text)
        say(found.group().upper() if found else "...", "user")
        if not found:
            say(T["bad_order"])
            return
        order_code = found.group().upper()
        state.order_id = order_code

        if state.get("entry_mode") == "account" and state.get("auth_user"):
            acct_email = state["auth_user"]["email"].strip().lower()
            state.email = acct_email
            matched = verify.find_order(order_code, acct_email)
            if not matched:
                say(T["no_order_under_acct"].format(order_code=order_code, masked_email=mask(acct_email)))
                return
            privacy.link(state.ref, acct_email, order_code)
            state.step = "ready"
            say(f"{T['verified']}\n{tools.describe_order(matched, lang=language)}")
            if privacy.has_consent(state.ref):
                say(T["ask_ai"])
            return

        state.step = "email"
        say(T["ask_email"])
    elif state.step == "email":
        found = re.search(r"[^@\s,;<>\"]+@[^@\s,;<>\"]+\.[A-Za-z]{2,}", text)
        email = found.group().lower().rstrip(".") if found else ""
        say(mask(email) if email else "...", "user")
        if not email:
            say(T["bad_email"])
            return
        try:
            state.challenge = verify.request_code(state.order_id, email)
            state.email, state.step = email, "code"
            say(T["sent"])
        except verify.VerifyError as error:
            say(str(error))
    elif state.step == "code":
        found = re.search(r"(?<!\d)\d{6}(?!\d)", text)
        say("••••••" if found else "...", "user")
        if not found:
            say(T["bad_code"])
            return
        try:
            state.order_id = verify.confirm(state.challenge, found.group(), state.email)
        except verify.VerifyError as error:
            say(f"{error} {T['bad_code']}")
            return
        privacy.link(state.ref, state.email, state.order_id)
        state.step = "ready"
        say(f"{T['verified']}\n{tools.describe_order(current_order(), lang=language)}")
        if privacy.has_consent(state.ref):
            say(T["ask_ai"])
    elif state.step == "ready":
        order = current_order()
        if not order:
            reset_chat()
        elif not privacy.has_consent(state.ref):
            say(privacy.redact(text), "user")
            say(f"{T['no_ai']}\n{tools.describe_order(order, lang=language)}")
        else:
            try:
                with st.spinner("..."):
                    sent, reply = chat.ask(order, state.email, state.ref, text, state.history, lang=language)
                say(sent, "user")
                say(reply)
                state.history += [{"role": "customer", "content": sent}, {"role": "agent", "content": reply}]
            except chat.ChatError as error:
                say(str(error))


def turn_on() -> None:
    if state.get("tick_later"):
        privacy.give_consent(state.ref, state.email, state.order_id, language)
        say(WORDS[language]["turned_on"])


def take_back() -> None:
    privacy.withdraw(state.ref, state.email, state.order_id)
    state.history = []
    state.pop("tick", None)
    state.pop("tick_later", None)
    say(WORDS[language]["withdrawn"])


window = st.container(height=460)
with window:
    with st.chat_message("assistant"):
        if state.step == "notice":
            st.markdown(privacy.notice(language))
        else:
            with st.expander(T["read"]):
                st.markdown(privacy.notice(language))
    for who, text in state.messages:
        with st.chat_message(who):
            st.text(text)

if state.step == "notice":
    st.checkbox(privacy.consent_wording(language), key="tick")
    agree, without = st.columns(2)
    agree.button(T["agree"], type="primary", on_click=choose, args=(True,), disabled=not state.get("tick"), width="stretch")
    without.button(T["without"], on_click=choose, args=(False,), width="stretch")
    st.chat_input(T["choose"], disabled=True)
    st.stop()

if state.step == "ready":
    order = current_order()
    if not order:
        reset_chat()
        st.rerun()
    if privacy.has_consent(state.ref):
        st.button(T["withdraw"], on_click=take_back)
    else:
        st.checkbox(privacy.consent_wording(language), key="tick_later")
        st.button(T["turn_on"], on_click=turn_on, disabled=not state.get("tick_later"))
    st.download_button(
        T["download"],
        json.dumps(privacy.export(state.email, order), indent=2, ensure_ascii=False),
        "my_data.json",
        "application/json",
        on_click=privacy.log,
        args=(state.email, state.order_id, "data_downloaded"),
    )

st.chat_input(
    T[{"order": "hint_order", "email": "hint_email", "code": "hint_code", "ready": "hint_ask"}[state.step]],
    key="typed",
    on_submit=received,
    max_chars=chat.MAX_QUESTION,
)