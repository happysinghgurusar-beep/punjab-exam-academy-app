import os
import sqlite3
import urllib.request
import traceback
import json
import threading
from kivy.app import App
from kivy.uix.spinner import Spinner
import ui_kit
Popup = ui_kit.SafePopup
from kivy.metrics import dp, sp
from kivy.uix.gridlayout import GridLayout
from kivy.uix.widget import Widget
from kivy.uix.behaviors import ButtonBehavior
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.graphics import Color, RoundedRectangle
from kivy.uix.boxlayout import BoxLayout
from kivy.core.clipboard import Clipboard
from kivy.uix.scrollview import ScrollView
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.uix.switch import Switch
Popup = ui_kit.SafePopup
from kivy.uix.progressbar import ProgressBar
from kivy.uix.screenmanager import ScreenManager, Screen, SlideTransition
from splash_screen import SplashScreen
import re
import uuid
from kivy.uix.textinput import TextInput



# --- CONFIGURATION ---
# Replace with your raw GitHub exam_bank.db URL for 1-tap student sync
GITHUB_DB_URL = "https://raw.githubusercontent.com/happysinghgurusar-beep/punjab-exam-academy-data/main/exam_bank.db"

def _resolve_db_dir():
    if "ANDROID_ARGUMENT" in os.environ:
        app = App.get_running_app()
        if app is not None:
            return app.user_data_dir
        return os.path.dirname(os.path.abspath(__file__))
    return "/storage/emulated/0/Download"

_SHARED_EXAM_DB = "/storage/emulated/0/Download/exam_bank.db"


def _is_local_dev_mode():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    return script_dir.startswith("/storage/emulated/0/Download") and os.path.exists(_SHARED_EXAM_DB)


def _resolve_exam_db_path(app=None):
    if _is_local_dev_mode():
        return _SHARED_EXAM_DB
    if "ANDROID_ARGUMENT" in os.environ:
        running = app if app is not None else App.get_running_app()
        if running is not None and getattr(running, "user_data_dir", None):
            return os.path.join(running.user_data_dir, "exam_bank.db")
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), "exam_bank.db")
    if os.path.exists(_SHARED_EXAM_DB):
        return _SHARED_EXAM_DB
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "exam_bank.db")


EXAM_DB_PATH = _resolve_exam_db_path()
USER_DB_PATH = os.path.join(_resolve_db_dir(), "user_data.db")
CRASH_LOG_PATH = os.path.join(_resolve_db_dir(), "student_crash_log.txt")

SECONDS_PER_QUESTION = 45
NEG_MARK_PENALTY = 0.25

THEME = {
    "bg": (0.95, 0.95, 0.95, 1),
    "op": 0.90,
    "dark": False,
    "text": (0.1, 0.1, 0.1, 1),
    "subtext": (0.35, 0.35, 0.4, 1),
    "glass": 1.0,
}


NAV_STACK = []
TOP_TABS = {"home", "subjects", "profile", "quiz_hub", "quiz_tab"}


def goto(manager, screen_name, direction="left", record_history=True):
    cur = getattr(manager, "current", None)
    if screen_name in TOP_TABS:
        # Landing on any top-level tab always clears button history
        NAV_STACK.clear()
    elif record_history and cur and cur != screen_name and cur != "splash":
        if direction == "left":
            # Never store a screen more than once
            if cur in NAV_STACK:
                NAV_STACK.remove(cur)
            if screen_name in NAV_STACK:
                NAV_STACK.remove(screen_name)
            NAV_STACK.append(cur)
        elif direction == "right":
            if NAV_STACK and NAV_STACK[-1] == screen_name:
                NAV_STACK.pop()
    manager.transition = SlideTransition(direction=direction)
    manager.current = screen_name


def go_back(manager, fallback="home"):
    cur = getattr(manager, "current", None)
    if cur == "quiz":
        q_scr = manager.get_screen("quiz")
        if hasattr(q_scr, "_stop_timer"):
            q_scr._stop_timer()
    if NAV_STACK:
        target = NAV_STACK.pop()
        if target == cur and NAV_STACK:
            target = NAV_STACK.pop()
        if target in TOP_TABS:
            NAV_STACK.clear()
        goto(manager, target, "right", record_history=False)
        return True
    if cur in TOP_TABS and cur != "home":
        NAV_STACK.clear()
        goto(manager, "home", "right", record_history=False)
        return True
    if cur == "home":
        return False
    NAV_STACK.clear()
    goto(manager, fallback or "home", "right", record_history=False)
    return True

# --- DATABASE LAYER ---
def init_user_db():
    os.makedirs(os.path.dirname(USER_DB_PATH), exist_ok=True)
    conn = sqlite3.connect(USER_DB_PATH)
    c = conn.cursor()
    c.execute(
        "CREATE TABLE IF NOT EXISTS User_Mistakes ("
        "question_id INTEGER PRIMARY KEY, "
        "subsubcat_id INTEGER, "
        "subject_name TEXT, "
        "topic_name TEXT, "
        "last_wrong_ans TEXT, "
        "wrong_count INTEGER DEFAULT 1, "
        "timestamp DATETIME DEFAULT CURRENT_TIMESTAMP)"
    )
    c.execute(
        "CREATE TABLE IF NOT EXISTS Theory_Progress ("
        "note_id INTEGER PRIMARY KEY, "
        "is_read INTEGER NOT NULL DEFAULT 0, "
        "is_bookmarked INTEGER NOT NULL DEFAULT 0, "
        "updated_at DATETIME DEFAULT CURRENT_TIMESTAMP)"
    )
    conn.commit()
    _ensure_stats_schema(conn)
    conn.close()
API_BASE_URL = "https://Happysingh.pythonanywhere.com"
APP_VERSION = "1.0"


def _get_ssl_context():
    import ssl as _ssl
    try:
        import certifi as _certifi
        return _ssl.create_default_context(cafile=_certifi.where())
    except Exception:
        return _ssl._create_unverified_context()


def normalize_rx_username(raw_name):
    cleaned = re.sub(r"[^a-z0-9_]", "", (raw_name or "").strip().lower())
    suffix = re.sub(r"^rx_+", "", cleaned) if cleaned.startswith("rx_") else cleaned
    if len(suffix) < 3 or len(suffix) > 16:
        return ""
    return f"rx_{suffix}"


def get_user_profile():
    conn = sqlite3.connect(USER_DB_PATH)
    c = conn.cursor()
    c.execute("CREATE TABLE IF NOT EXISTS App_Meta (k TEXT PRIMARY KEY, v TEXT)")
    meta = dict(c.execute("SELECT k, v FROM App_Meta").fetchall())
    if not meta.get("device_id"):
        new_id = f"PEA-{uuid.uuid4().hex[:10].upper()}"
        c.execute("INSERT OR REPLACE INTO App_Meta (k, v) VALUES ('device_id', ?)", (new_id,))
        meta["device_id"] = new_id
    conn.commit()
    conn.close()
    return {
        "device_id": meta.get("device_id", ""),
        "username": meta.get("username", ""),
        "display_name": meta.get("display_name", ""),
        "is_premium": int(meta.get("is_premium", "0") or 0),
        "premium_expiry": meta.get("premium_expiry", ""),
        "profile_synced": int(meta.get("profile_synced", "0") or 0),
    }


def save_user_profile(
    username,
    display_name,
    device_id=None,
    is_premium=None,
    premium_expiry=None,
    profile_synced=None,
):
    conn = sqlite3.connect(USER_DB_PATH)
    c = conn.cursor()
    c.execute("CREATE TABLE IF NOT EXISTS App_Meta (k TEXT PRIMARY KEY, v TEXT)")
    c.execute("INSERT OR REPLACE INTO App_Meta (k, v) VALUES ('username', ?)", (username,))
    c.execute("INSERT OR REPLACE INTO App_Meta (k, v) VALUES ('display_name', ?)", (display_name,))
    if device_id is not None:
        c.execute("INSERT OR REPLACE INTO App_Meta (k, v) VALUES ('device_id', ?)", (str(device_id),))
    if is_premium is not None:
        c.execute("INSERT OR REPLACE INTO App_Meta (k, v) VALUES ('is_premium', ?)", (str(int(is_premium)),))
    if premium_expiry is not None:
        c.execute("INSERT OR REPLACE INTO App_Meta (k, v) VALUES ('premium_expiry', ?)", (str(premium_expiry),))
    if profile_synced is not None:
        c.execute("INSERT OR REPLACE INTO App_Meta (k, v) VALUES ('profile_synced', ?)", (str(int(profile_synced)),))
    conn.commit()
    conn.close()


def _api_post_json(endpoint, payload, timeout=8):
    import json as _json
    import urllib.error as _uerr
    import urllib.request as _ureq

    url = f"{API_BASE_URL}{endpoint}"
    body = _json.dumps(payload).encode("utf-8")
    req = _ureq.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with _ureq.urlopen(req, timeout=timeout, context=_get_ssl_context()) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, _json.loads(raw)
    except _uerr.HTTPError as e:
        try:
            raw = e.read().decode("utf-8", errors="replace")
            return e.code, _json.loads(raw)
        except Exception:
            return e.code, {"ok": False, "error": f"http_{e.code}"}
    except Exception:
        return 0, {"ok": False, "error": "network_error"}


def _open_restore_popup(mode, parent_pop, on_saved=None):
    import threading as _threading
    from kivy.clock import Clock as _Clock

    sync_theme()
    is_uname = (mode == "username")

    card = ui_kit.ElevatedCard(
        orientation="vertical",
        padding=dp(18),
        spacing=dp(12),
        radius=dp(18),
    )

    hdr = Label(
        text="Restore by Username" if is_uname else "Restore by Device ID",
        font_name=ui_kit.FONT_BOLD,
        font_size=ui_kit.METRICS["font_h2"],
        color=ui_kit.COLORS["text"],
        halign="left",
        valign="middle",
        size_hint_y=None,
        height=dp(28),
    )
    hdr.bind(size=lambda w, s: setattr(w, "text_size", s))

    sub = Label(
        text="Enter your permanent rx_ handle" if is_uname else "Enter your saved Device ID",
        font_name=ui_kit.FONT_REGULAR,
        font_size=ui_kit.METRICS["font_tiny"],
        color=ui_kit.COLORS["subtext"],
        halign="left",
        valign="middle",
        size_hint_y=None,
        height=dp(20),
    )
    sub.bind(size=lambda w, s: setattr(w, "text_size", s))

    r_in = TextInput(
        hint_text="e.g. rx_rahul" if is_uname else "e.g. PEA-1A2B3C4D5E",
        multiline=False,
        font_name=ui_kit.FONT_REGULAR,
        font_size=ui_kit.METRICS["font_sub"],
        background_normal="",
        background_active="",
        background_color=ui_kit.COLORS["bg"],
        foreground_color=ui_kit.COLORS["text"],
        hint_text_color=ui_kit.COLORS["subtext"],
        cursor_color=ui_kit.COLORS["blue"],
        padding=[dp(12), dp(11), dp(12), dp(10)],
        size_hint_y=None,
        height=dp(44),
    )

    r_err = Label(
        text="",
        font_name=ui_kit.FONT_REGULAR,
        font_size=ui_kit.METRICS["font_tiny"],
        color=ui_kit.COLORS["danger"],
        halign="left",
        valign="middle",
        size_hint_y=None,
        height=dp(22),
    )
    r_err.bind(size=lambda w, s: setattr(w, "text_size", s))

    btn_row = BoxLayout(orientation="horizontal", spacing=dp(8), size_hint_y=None, height=dp(44))
    cancel_btn = _ChipBtn(
        bg_rgba=ui_kit.COLORS["bg"],
        fg_rgba=ui_kit.COLORS["text"],
        text="Cancel",
        size_hint_x=0.38,
        font_size=ui_kit.METRICS["font_sub"],
        radius=dp(14),
    )
    r_btn = ui_kit.PillButton(
        text="Restore Profile",
        size_hint_x=0.62,
        height=dp(44),
    )
    btn_row.add_widget(cancel_btn)
    btn_row.add_widget(r_btn)

    for w in (hdr, sub, r_in, r_err, btn_row):
        card.add_widget(w)

    rpop = Popup(
        title="",
        separator_height=0,
        background="",
        background_color=(0, 0, 0, 0),
        content=card,
        size_hint=(0.88, None),
        height=dp(260),
        auto_dismiss=True,
    )
    cancel_btn.bind(on_release=lambda *_: rpop.dismiss())

    def _do_restore(instance):
        val = r_in.text.strip()
        if not val:
            r_err.text = "Please enter a value to restore."
            return
        payload = {"mode": mode, "username": val} if is_uname else {"mode": mode, "device_id": val}
        r_btn.disabled = True
        r_err.color = ui_kit.COLORS["blue"]
        r_err.text = "Checking server..."

        def _worker():
            code, res = _api_post_json("/api/restore", payload)

            def _done(dt):
                r_btn.disabled = False
                if code == 200 and res.get("ok"):
                    save_user_profile(
                        res["username"],
                        res["display_name"],
                        device_id=res.get("device_id"),
                        is_premium=res.get("is_premium", 0),
                        premium_expiry=res.get("premium_expiry", ""),
                        profile_synced=1,
                    )
                    rpop.dismiss()
                    parent_pop.dismiss()
                    if on_saved:
                        on_saved(res["username"], res["display_name"])
                elif code == 404:
                    r_err.color = ui_kit.COLORS["danger"]
                    r_err.text = "No matching account found."
                elif code == 400:
                    r_err.color = ui_kit.COLORS["danger"]
                    r_err.text = "Invalid format. Check and try again."
                else:
                    r_err.color = ui_kit.COLORS["danger"]
                    r_err.text = "Offline or server unreachable. Try again."

            _Clock.schedule_once(_done, 0)

        _threading.Thread(target=_worker, daemon=True).start()

    r_btn.bind(on_release=_do_restore)
    rpop.open()


def open_profile_popup(on_saved=None):
    import threading as _threading
    from kivy.clock import Clock as _Clock

    sync_theme()
    prof = get_user_profile()
    is_registered = bool(prof.get("username"))

    card = ui_kit.ElevatedCard(
        orientation="vertical",
        padding=dp(18),
        spacing=dp(10),
        radius=dp(18),
    )

    if is_registered:
        tier = "PRO" if prof.get("is_premium") else "FREE"
        hdr = Label(
            text=f"Student Profile ({tier})",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h2"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(28),
        )
        hdr.bind(size=lambda w, s: setattr(w, "text_size", s))

        info = Label(
            text=f"Username: {prof['username']} (Permanent)\nDevice ID: {prof['device_id']}",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(38),
        )
        info.bind(size=lambda w, s: setattr(w, "text_size", s))
        card.add_widget(hdr)
        card.add_widget(info)
        u_in = None
    else:
        hdr = Label(
            text="Welcome to RxBank",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h2"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(34),
        )
        hdr.bind(size=lambda w, s: setattr(w, "text_size", s))

        sub = Label(
            text="Choose your permanent rx_ username:",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(20),
        )
        sub.bind(size=lambda w, s: setattr(w, "text_size", s))
        card.add_widget(Widget(size_hint_y=None, height=dp(10)))
        card.add_widget(hdr)
        card.add_widget(sub)

        u_row = BoxLayout(orientation="horizontal", spacing=dp(6), size_hint_y=None, height=dp(44))
        prefix_lbl = Label(
            text="rx_",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h3"],
            color=ui_kit.COLORS["blue"],
            size_hint_x=None,
            width=dp(38),
        )
        u_in = TextInput(
            hint_text="handle (3-16 chars, e.g. rahul_99)",
            multiline=False,
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_sub"],
            background_normal="",
            background_active="",
            background_color=ui_kit.COLORS["bg"],
            foreground_color=ui_kit.COLORS["text"],
            hint_text_color=ui_kit.COLORS["subtext"],
            cursor_color=ui_kit.COLORS["blue"],
            padding=[dp(12), dp(11), dp(12), dp(10)],
            size_hint_y=None,
            height=dp(44),
        )
        u_row.add_widget(prefix_lbl)
        u_row.add_widget(u_in)
        card.add_widget(u_row)

    d_in = TextInput(
        text=prof.get("display_name", ""),
        hint_text="Display Name (editable anytime)",
        multiline=False,
        font_name=ui_kit.FONT_REGULAR,
        font_size=ui_kit.METRICS["font_sub"],
        background_normal="",
        background_active="",
        background_color=ui_kit.COLORS["bg"],
        foreground_color=ui_kit.COLORS["text"],
        hint_text_color=ui_kit.COLORS["subtext"],
        cursor_color=ui_kit.COLORS["blue"],
        padding=[dp(12), dp(11), dp(12), dp(10)],
        size_hint_y=None,
        height=dp(44),
    )
    err_lbl = Label(
        text="",
        font_name=ui_kit.FONT_REGULAR,
        font_size=ui_kit.METRICS["font_tiny"],
        color=ui_kit.COLORS["danger"],
        halign="left",
        valign="middle",
        size_hint_y=None,
        height=dp(22),
    )
    err_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))

    save_btn = ui_kit.PillButton(
        text="Update Display Name" if is_registered else "Save & Continue",
        size_hint_y=None,
        height=dp(46),
    )

    for w in (d_in, err_lbl, save_btn):
        card.add_widget(w)

    pop = Popup(
        title="",
        separator_height=0,
        background="",
        background_color=(0, 0, 0, 0),
        content=card,
        size_hint=(0.90, None),
        height=dp(356) if not is_registered else dp(286),
        auto_dismiss=is_registered,
    )

    if not is_registered:
        restore_row = BoxLayout(orientation="horizontal", spacing=dp(8), size_hint_y=None, height=dp(40))
        btn_ru = _ChipBtn(
            bg_rgba=ui_kit.COLORS["blue_soft"],
            fg_rgba=ui_kit.COLORS["blue_dark"],
            text="Restore: Username",
            font_size=ui_kit.METRICS["font_tiny"],
            radius=dp(12),
        )
        btn_rd = _ChipBtn(
            bg_rgba=ui_kit.COLORS["bg"],
            fg_rgba=ui_kit.COLORS["text"],
            text="Restore: Device ID",
            font_size=ui_kit.METRICS["font_tiny"],
            radius=dp(12),
        )
        btn_ru.bind(on_release=lambda _: _open_restore_popup("username", pop, on_saved=on_saved))
        btn_rd.bind(on_release=lambda _: _open_restore_popup("device_id", pop, on_saved=on_saved))
        restore_row.add_widget(btn_ru)
        restore_row.add_widget(btn_rd)
        card.add_widget(restore_row)

    def _submit(instance):
        dname = d_in.text.strip()
        if len(dname) < 2 or len(dname) > 30:
            err_lbl.color = ui_kit.COLORS["danger"]
            err_lbl.text = "Display Name must be 2-30 characters."
            return
        if is_registered:
            uname = prof["username"]
        else:
            uname = normalize_rx_username(u_in.text)
            if not uname:
                err_lbl.color = ui_kit.COLORS["danger"]
                err_lbl.text = "Username needs 3-16 letters, numbers, or _."
                return

        save_btn.disabled = True
        err_lbl.color = ui_kit.COLORS["blue"]
        err_lbl.text = "Saving profile..."

        def _worker():
            payload = {
                "device_id": prof["device_id"],
                "username": uname,
                "display_name": dname,
                "app_version": APP_VERSION,
            }
            code, res = _api_post_json("/api/register", payload)

            def _done(dt):
                save_btn.disabled = False
                if code == 409 or res.get("error") == "username_taken":
                    err_lbl.color = ui_kit.COLORS["danger"]
                    err_lbl.text = "Username already taken! Try another rx_ handle."
                    return
                if code in (200, 201) and res.get("ok"):
                    save_user_profile(
                        res.get("username", uname),
                        res.get("display_name", dname),
                        is_premium=res.get("is_premium", 0),
                        premium_expiry=res.get("premium_expiry", ""),
                        profile_synced=1,
                    )
                    pop.dismiss()
                    if on_saved:
                        on_saved(res.get("username", uname), res.get("display_name", dname))
                    return
                # Offline fallback: save locally and sync later
                save_user_profile(uname, dname, profile_synced=0)
                pop.dismiss()
                if on_saved:
                    on_saved(uname, dname)

            _Clock.schedule_once(_done, 0)

        _threading.Thread(target=_worker, daemon=True).start()

    save_btn.bind(on_release=_submit)
    pop.open()

def get_exam_conn():
    global EXAM_DB_PATH
    EXAM_DB_PATH = _resolve_exam_db_path()
    if not os.path.exists(EXAM_DB_PATH):
        return None
    conn = sqlite3.connect(EXAM_DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def sync_theme():
    is_dark = get_app_setting("dark_mode", "0") == "1"
    THEME["dark"] = is_dark
    THEME["bg"] = ui_kit.DARK_COLORS["bg"] if is_dark else ui_kit.LIGHT_COLORS["bg"]
    THEME["text"] = ui_kit.DARK_COLORS["text"] if is_dark else ui_kit.LIGHT_COLORS["text"]
    THEME["subtext"] = ui_kit.DARK_COLORS["subtext"] if is_dark else ui_kit.LIGHT_COLORS["subtext"]
    THEME["glass"] = 0.14 if is_dark else 1.0
    try:
        app = App.get_running_app()
        root_w = app.root if app else None
    except Exception:
        root_w = None
    ui_kit.apply_theme(is_dark, root_w)

def _ensure_stats_schema(conn):
    c = conn.cursor()
    c.execute(
        "CREATE TABLE IF NOT EXISTS Subject_Stats ("
        "subject_name TEXT PRIMARY KEY, "
        "attempted INTEGER DEFAULT 0, "
        "correct INTEGER DEFAULT 0, "
        "wrong INTEGER DEFAULT 0, "
        "skipped INTEGER DEFAULT 0, "
        "total_sec REAL DEFAULT 0.0)"
    )
    existing_s = {r[1] for r in c.execute("PRAGMA table_info(Subject_Stats)").fetchall()}
    for col, ddl in [
        ("wrong", "INTEGER DEFAULT 0"),
        ("skipped", "INTEGER DEFAULT 0"),
        ("total_sec", "REAL DEFAULT 0.0"),
    ]:
        if col not in existing_s:
            c.execute(f"ALTER TABLE Subject_Stats ADD COLUMN {col} {ddl}")
    c.execute(
        "UPDATE Subject_Stats SET wrong = MAX(attempted - correct, 0) WHERE wrong IS NULL OR wrong = 0"
    )

    c.execute(
        "CREATE TABLE IF NOT EXISTS All_Time_Daily_Stats ("
        "stat_date TEXT PRIMARY KEY, "
        "attempted INTEGER DEFAULT 0, "
        "correct INTEGER DEFAULT 0, "
        "wrong INTEGER DEFAULT 0, "
        "skipped INTEGER DEFAULT 0, "
        "total_sec REAL DEFAULT 0.0)"
    )
    existing_d = {r[1] for r in c.execute("PRAGMA table_info(All_Time_Daily_Stats)").fetchall()}
    for col, ddl in [
        ("wrong", "INTEGER DEFAULT 0"),
        ("skipped", "INTEGER DEFAULT 0"),
        ("total_sec", "REAL DEFAULT 0.0"),
    ]:
        if col not in existing_d:
            c.execute(f"ALTER TABLE All_Time_Daily_Stats ADD COLUMN {col} {ddl}")
    c.execute(
        "UPDATE All_Time_Daily_Stats SET wrong = MAX(attempted - correct, 0) WHERE wrong IS NULL OR wrong = 0"
    )
    conn.commit()


def record_skip_stats(subject_name, elapsed_sec=0.0):
    subj = (subject_name or "General").strip() or "General"
    sec = max(float(elapsed_sec or 0.0), 0.0)
    conn = sqlite3.connect(USER_DB_PATH)
    _ensure_stats_schema(conn)
    c = conn.cursor()
    c.execute(
        "INSERT INTO Subject_Stats (subject_name, attempted, correct, wrong, skipped, total_sec) "
        "VALUES (?, 0, 0, 0, 1, ?) "
        "ON CONFLICT(subject_name) DO UPDATE SET "
        "skipped = skipped + 1, total_sec = total_sec + ?",
        (subj, sec, sec),
    )
    c.execute(
        "INSERT INTO All_Time_Daily_Stats (stat_date, attempted, correct, wrong, skipped, total_sec) "
        "VALUES (date('now','localtime'), 0, 0, 0, 1, ?) "
        "ON CONFLICT(stat_date) DO UPDATE SET "
        "skipped = skipped + 1, total_sec = total_sec + ?",
        (sec, sec),
    )
    conn.commit()
    conn.close()


def get_all_subject_names():
    names = set()
    econn = get_exam_conn()
    if econn:
        try:
            for r in econn.execute("SELECT name FROM Categories WHERE name IS NOT NULL AND TRIM(name) != ''").fetchall():
                names.add(r[0].strip())
        except Exception:
            pass
        finally:
            econn.close()
    uconn = sqlite3.connect(USER_DB_PATH)
    _ensure_stats_schema(uconn)
    for r in uconn.execute("SELECT subject_name FROM Subject_Stats WHERE subject_name IS NOT NULL AND TRIM(subject_name) != ''").fetchall():
        names.add(r[0].strip())
    uconn.close()
    return sorted(names)


def _fmt_sec_per_mcq(total_sec, denom):
    if not denom or denom <= 0:
        return "0.0s"
    return f"{(total_sec or 0.0) / denom:.1f}s"


def record_answer_stats(subject_name, topic_name, ssid, qid, chosen, is_correct, elapsed_sec=0.0):
    subj = (subject_name or "General").strip() or "General"
    sec = max(float(elapsed_sec or 0.0), 0.0)
    right_inc = 1 if is_correct else 0
    wrong_inc = 0 if is_correct else 1
    conn = sqlite3.connect(USER_DB_PATH)
    _ensure_stats_schema(conn)
    c = conn.cursor()
    c.execute(
        "INSERT INTO Subject_Stats (subject_name, attempted, correct, wrong, skipped, total_sec) "
        "VALUES (?, 1, ?, ?, 0, ?) "
        "ON CONFLICT(subject_name) DO UPDATE SET "
        "attempted = attempted + 1, correct = correct + ?, wrong = wrong + ?, total_sec = total_sec + ?",
        (subj, right_inc, wrong_inc, sec, right_inc, wrong_inc, sec),
    )
    c.execute(
        "INSERT INTO All_Time_Daily_Stats (stat_date, attempted, correct, wrong, skipped, total_sec) "
        "VALUES (date('now','localtime'), 1, ?, ?, 0, ?) "
        "ON CONFLICT(stat_date) DO UPDATE SET "
        "attempted = attempted + 1, correct = correct + ?, wrong = wrong + ?, total_sec = total_sec + ?",
        (right_inc, wrong_inc, sec, right_inc, wrong_inc, sec),
    )
    if is_correct:
        c.execute("DELETE FROM User_Mistakes WHERE question_id = ?", (qid,))
    else:
        c.execute(
            "INSERT INTO User_Mistakes (question_id, subsubcat_id, subject_name, topic_name, last_wrong_ans, wrong_count) "
            "VALUES (?, ?, ?, ?, ?, 1) "
            "ON CONFLICT(question_id) DO UPDATE SET "
            "last_wrong_ans = excluded.last_wrong_ans, "
            "wrong_count = wrong_count + 1, "
            "timestamp = CURRENT_TIMESTAMP",
            (qid, ssid, subj, topic_name, chosen),
        )
    conn.commit()
    conn.close()


# Hidden monetization switch for Saved Notes (flip to True later for Rs 15/chapter)
NOTES_PREMIUM_ENABLED = False
NOTES_CHAPTER_PRICE_INR = 15

def is_notes_paid_for_quiz(ssid=0):
    global_paid = bool(NOTES_PREMIUM_ENABLED)
    quiz_paid = False
    conn = get_exam_conn()
    if not conn:
        return global_paid
    try:
        tbls = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "App_Config" in tbls:
            row = conn.execute("SELECT notes_paid_enabled FROM App_Config WHERE id=1").fetchone()
            if row:
                global_paid = bool(row[0])
        if ssid and "SubSubcategories" in tbls:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(SubSubcategories)").fetchall()}
            if "notes_paid" in cols:
                qrow = conn.execute("SELECT notes_paid FROM SubSubcategories WHERE id=?", (ssid,)).fetchone()
                if qrow:
                    quiz_paid = bool(qrow[0])
    except Exception:
        pass
    finally:
        conn.close()
    return global_paid or quiz_paid


def _item_is_premium(table_name, row_id):
    if not row_id:
        return False
    conn = get_exam_conn()
    if not conn:
        return False
    try:
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table_name})").fetchall()}
        if "is_premium" not in cols:
            return False
        row = conn.execute(f"SELECT is_premium FROM {table_name} WHERE id=?", (row_id,)).fetchone()
        return bool(row and row[0])
    except Exception:
        return False
    finally:
        conn.close()


def show_premium_item_popup(title_label):
    sync_theme()
    card = ui_kit.ElevatedCard(
        orientation="vertical",
        padding=dp(18),
        spacing=dp(10),
        radius=dp(18),
    )
    badge = ui_kit.IconBadge(
        icon=ui_kit.ICONS.get("lock", "PRO"),
        bg_color=ui_kit.COLORS["blue_soft"],
        icon_color=ui_kit.COLORS["blue_dark"],
        size=(dp(44), dp(44)),
        pos_hint={"center_x": 0.5},
    )
    hdr = Label(
        text="PRO Access Required",
        font_name=ui_kit.FONT_BOLD,
        font_size=ui_kit.METRICS["font_h2"],
        color=ui_kit.COLORS["text"],
        halign="center",
        valign="middle",
        size_hint_y=None,
        height=dp(28),
    )
    hdr.bind(size=lambda w, s: setattr(w, "text_size", s))

    body = Label(
        text=f"'{title_label}' is marked as a premium item.",
        font_name=ui_kit.FONT_REGULAR,
        font_size=ui_kit.METRICS["font_sub"],
        color=ui_kit.COLORS["subtext"],
        halign="center",
        valign="top",
        size_hint_y=None,
    )
    body.bind(
        width=lambda w, val: setattr(w, "text_size", (val, None)),
        texture_size=lambda w, val: setattr(w, "height", max(val[1] + dp(4), dp(36))),
    )

    close_btn = ui_kit.PillButton(
        text="OK",
        size_hint_y=None,
        height=dp(44),
    )
    for w in (badge, hdr, body, close_btn):
        card.add_widget(w)

    pop = Popup(
        title="",
        separator_height=0,
        background="",
        background_color=(0, 0, 0, 0),
        content=card,
        size_hint=(0.86, None),
        height=dp(236),
        auto_dismiss=True,
    )
    close_btn.bind(on_release=pop.dismiss)
    pop.open()

def is_note_unlocked(note_key):
    if not NOTES_PREMIUM_ENABLED:
        return True
    conn = sqlite3.connect(USER_DB_PATH)
    c = conn.cursor()
    c.execute(
        "CREATE TABLE IF NOT EXISTS Saved_Notes ("
        "note_key TEXT PRIMARY KEY, subject_name TEXT, topic_name TEXT, "
        "question_count INTEGER, questions_json TEXT, price_inr INTEGER DEFAULT 15, "
        "is_unlocked INTEGER DEFAULT 1, saved_at TEXT DEFAULT CURRENT_TIMESTAMP)"
    )
    row = c.execute("SELECT is_unlocked FROM Saved_Notes WHERE note_key=?", (note_key,)).fetchone()
    conn.close()
    return bool(row and row[0] == 1)

def unlock_note_chapter(note_key):
    conn = sqlite3.connect(USER_DB_PATH)
    c = conn.cursor()
    c.execute("UPDATE Saved_Notes SET is_unlocked=1 WHERE note_key=?", (note_key,))
    conn.commit()
    conn.close()

def save_quiz_notes(note_key, subject_name, topic_name, questions_list, price_inr=15, is_unlocked=1):
    conn = sqlite3.connect(USER_DB_PATH)
    c = conn.cursor()
    c.execute(
        "CREATE TABLE IF NOT EXISTS Saved_Notes ("
        "note_key TEXT PRIMARY KEY, "
        "subject_name TEXT, "
        "topic_name TEXT, "
        "question_count INTEGER, "
        "questions_json TEXT, "
        "price_inr INTEGER DEFAULT 15, "
        "is_unlocked INTEGER DEFAULT 1, "
        "saved_at TEXT DEFAULT CURRENT_TIMESTAMP)"
    )
    clean_qs = [
        {
            "question_text": q.get("question_text", ""),
            "option_a": q.get("option_a", ""),
            "option_b": q.get("option_b", ""),
            "option_c": q.get("option_c", ""),
            "option_d": q.get("option_d", ""),
            "correct_answer": q.get("correct_answer", ""),
            "explanation": q.get("explanation", ""),
        }
        for q in (questions_list or [])
    ]
    c.execute(
        "INSERT INTO Saved_Notes (note_key, subject_name, topic_name, question_count, questions_json, price_inr, is_unlocked, saved_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP) "
        "ON CONFLICT(note_key) DO UPDATE SET "
        "subject_name=excluded.subject_name, "
        "topic_name=excluded.topic_name, "
        "question_count=excluded.question_count, "
        "questions_json=excluded.questions_json, "
        "is_unlocked=MAX(Saved_Notes.is_unlocked, excluded.is_unlocked), "
        "saved_at=CURRENT_TIMESTAMP",
        (note_key, subject_name, topic_name, len(clean_qs), json.dumps(clean_qs), price_inr, is_unlocked),
    )
    conn.commit()
    conn.close()


def get_saved_notes():
    conn = sqlite3.connect(USER_DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute(
        "CREATE TABLE IF NOT EXISTS Saved_Notes ("
        "note_key TEXT PRIMARY KEY, "
        "subject_name TEXT, "
        "topic_name TEXT, "
        "question_count INTEGER, "
        "questions_json TEXT, "
        "price_inr INTEGER DEFAULT 15, "
        "is_unlocked INTEGER DEFAULT 1, "
        "saved_at TEXT DEFAULT CURRENT_TIMESTAMP)"
    )
    rows = c.execute(
        "SELECT note_key, subject_name, topic_name, question_count, questions_json, price_inr, is_unlocked, saved_at "
        "FROM Saved_Notes ORDER BY saved_at DESC"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_mistake_count():
    conn = sqlite3.connect(USER_DB_PATH)
    cnt = conn.execute("SELECT COUNT(*) FROM User_Mistakes").fetchone()[0]
    conn.close()
    return cnt


# --- REUSABLE UI COMPONENTS ---
class GlassCard(BoxLayout):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        with self.canvas.before:
            self.c = Color(THEME["glass"], THEME["glass"], THEME["glass"], THEME["op"])
            self.rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[18])
        self.bind(pos=self._upd, size=self._upd)

    def _upd(self, *args):
        self.rect.pos = self.pos
        self.rect.size = self.size

    def refresh(self):
        self.c.rgba = (THEME["glass"], THEME["glass"], THEME["glass"], THEME["op"])


class ModernButton(Button):
    def __init__(self, bg_color=(0.1, 0.5, 0.75, 1), **kwargs):
        super().__init__(**kwargs)
        self.background_normal = ""
        self.background_color = (0, 0, 0, 0)
        self.bold = True
        with self.canvas.before:
            self.c = Color(*bg_color)
            self.rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[12])
        self.bind(pos=self._upd, size=self._upd)

    def _upd(self, *args):
        self.rect.pos = self.pos
        self.rect.size = self.size

    def set_bg(self, rgba):
        self.c.rgba = rgba


class WrapLabel(Label):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.halign = kwargs.get("halign", "left")
        self.valign = kwargs.get("valign", "top")
        self.bind(width=self._update_text_size, texture_size=self._update_height)

    def _update_text_size(self, *args):
        self.text_size = (self.width, None)

    def _update_height(self, *args):
        if self.size_hint_y is None:
            self.height = max(self.texture_size[1] + 8, 28)


def make_header(title, on_back):
    bar = BoxLayout(size_hint_y=None, height=48, spacing=10)
    btn = ModernButton(text="< Back", size_hint_x=0.30, bg_color=(0.42, 0.44, 0.5, 1))
    btn.bind(on_press=on_back)
    lbl = Label(text=f"[b]{title}[/b]", markup=True, font_size=19, color=THEME["text"])
    bar.add_widget(btn)
    bar.add_widget(lbl)
    return bar, lbl


# --- SCREEN 1: HOME ---
class _ClickableBadge(ButtonBehavior, ui_kit.IconBadge):
    pass



# ==============================================================================
# 17-AVATAR SYSTEM (10 FREE + 5 XP REWARDS + 2 OWNER VIP)
# ==============================================================================
from kivy.uix.image import Image as _AvatarImage
from kivy.uix.floatlayout import FloatLayout as _AvatarFloat
from kivy.uix.anchorlayout import AnchorLayout

OWNER_USERNAMES = {"rx_prabhjot", "rx_prabhjotsingh"}

AVATAR_CATALOG = [
    # 10 Free Starter Medical Avatars
    {"id": "free_stethoscope", "label": "Stethoscope", "tier": "free", "xp": 0},
    {"id": "free_thermometer", "label": "Thermometer", "tier": "free", "xp": 0},
    {"id": "free_capsule",     "label": "Capsule",     "tier": "free", "xp": 0},
    {"id": "free_cross",       "label": "First-Aid",   "tier": "free", "xp": 0},
    {"id": "free_syringe",     "label": "Syringe",     "tier": "free", "xp": 0},
    {"id": "free_heartbeat",   "label": "ECG Pulse",   "tier": "free", "xp": 0},
    {"id": "free_pill_bottle", "label": "Pill Bottle", "tier": "free", "xp": 0},
    {"id": "free_mask",        "label": "Med Mask",    "tier": "free", "xp": 0},
    {"id": "free_dna",         "label": "DNA Helix",   "tier": "free", "xp": 0},
    {"id": "free_leaf",        "label": "Herbal Leaf", "tier": "free", "xp": 0},
    # 5 XP-Unlocked Premium Pharmacy Avatars
    {"id": "xp_rx_crest",      "label": "Golden Rx",      "tier": "xp", "xp": 500},
    {"id": "xp_mortar_pestle", "label": "Mortar & Pestle","tier": "xp", "xp": 1000},
    {"id": "xp_flask",         "label": "Chem Flask",     "tier": "xp", "xp": 1500},
    {"id": "xp_microscope",    "label": "Microscope",     "tier": "xp", "xp": 2500},
    {"id": "xp_topper",        "label": "Pharma Topper",  "tier": "xp", "xp": 5000},
    # 2 Owner-Exclusive VIP Badges
    {"id": "owner_crown_rx",   "label": "Founder Rx",     "tier": "owner", "xp": 0},
    {"id": "owner_caduceus",   "label": "Grand Caduceus", "tier": "owner", "xp": 0},
]

def _avatar_png_path(avatar_id):
    base_dir = os.path.dirname(os.path.abspath(__file__))
    p = os.path.join(base_dir, "icons", "avatars", f"{avatar_id}.png")
    if os.path.exists(p):
        return p
    dl_p = os.path.join("/storage/emulated/0/Download/icons/avatars", f"{avatar_id}.png")
    return dl_p if os.path.exists(dl_p) else ""

def _current_username_clean():
    try:
        prof = get_user_profile() or {}
        u = (prof.get("username") or "").strip().lstrip("@").lower()
        return u
    except Exception:
        return ""

def _current_user_xp():
    try:
        return int(get_app_setting("user_xp", "0") or 0)
    except Exception:
        return 0

from datetime import date as _xp_date

def _init_xp_tables(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS XP_Question_Log (
            question_id INTEGER PRIMARY KEY,
            earned_at TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS XP_Quiz_Log (
            quiz_key TEXT PRIMARY KEY,
            first_done INTEGER DEFAULT 0,
            last_reattempt_date TEXT DEFAULT ''
        )
    """)

def _newly_unlocked_avatars(old_xp, new_xp):
    unlocked = []
    for av in AVATAR_CATALOG:
        if av.get("tier") == "xp":
            req = int(av.get("xp", 0))
            if old_xp < req <= new_xp:
                unlocked.append(av["label"])
    return unlocked

def add_user_xp(delta):
    old_xp = _current_user_xp()
    delta = max(0, int(delta))
    new_xp = old_xp + delta
    if delta > 0:
        set_app_setting("user_xp", str(new_xp))
        sync_leaderboard_async("xp")
    return new_xp, _newly_unlocked_avatars(old_xp, new_xp)

# ==============================================================================
# LEADERBOARD-READY FUTURE HOOK (Paste endpoint URL when backend is live)
# ==============================================================================
LEADERBOARD_SYNC_URL = ""  # e.g., "https://your-api.pythonanywhere.com/api/leaderboard/sync"

def get_leaderboard_payload():
    try:
        prof = get_user_profile() or {}
    except Exception:
        prof = {}
    return {
        "username": _current_username_clean(),
        "display_name": (prof.get("display_name") or prof.get("username") or "Student").strip(),
        "avatar_id": get_selected_avatar_id(),
        "xp": _current_user_xp(),
        "updated_at": _xp_date.today().isoformat(),
    }

def sync_leaderboard_async(reason="xp"):
    set_app_setting("leaderboard_dirty", "1")
    url = (LEADERBOARD_SYNC_URL or "").strip()
    if not url:
        return  # Inactive until backend URL is configured

    payload = get_leaderboard_payload()
    if not payload.get("username"):
        return

    def _worker():
        try:
            import json as _lb_json
            import urllib.request as _lb_req
            req = _lb_req.Request(
                url,
                data=_lb_json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with _lb_req.urlopen(req, timeout=6) as resp:
                if 200 <= getattr(resp, "status", 200) < 300:
                    set_app_setting("leaderboard_dirty", "0")
        except Exception:
            pass  # Stay offline-safe; remains marked dirty for next sync

    try:
        import threading as _lb_threading
        _lb_threading.Thread(target=_worker, daemon=True).start()
    except Exception:
        pass


def award_daily_login_xp():
    today = _xp_date.today().isoformat()
    last = get_app_setting("last_login_xp_date", "")
    if last == today:
        return 0, _current_user_xp(), []
    set_app_setting("last_login_xp_date", today)
    new_xp, unlocked = add_user_xp(10)
    return 10, new_xp, unlocked

def award_quiz_xp(quiz_key, correct_qids, score_pct):
    today = _xp_date.today().isoformat()
    mcq_xp = 0
    quiz_xp = 0
    try:
        conn = sqlite3.connect(USER_DB_PATH)
        try:
            _init_xp_tables(conn)
            # 1. +2 XP per newly mastered MCQ (lifetime cap of 1 payout per question_id)
            unique_qids = sorted({int(q) for q in (correct_qids or []) if q})
            for qid in unique_qids:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO XP_Question_Log (question_id, earned_at) VALUES (?, ?)",
                    (qid, today),
                )
                if cur.rowcount == 1:
                    mcq_xp += 2

            # 2. +30 XP first quiz completion; +10 XP repeat (once/day, >= 50% score)
            qkey = (quiz_key or "general").strip().lower()
            row = conn.execute(
                "SELECT first_done, last_reattempt_date FROM XP_Quiz_Log WHERE quiz_key = ?",
                (qkey,),
            ).fetchone()

            if not row or int(row[0] or 0) == 0:
                quiz_xp = 30
                conn.execute(
                    "INSERT INTO XP_Quiz_Log (quiz_key, first_done, last_reattempt_date) VALUES (?, 1, ?) "
                    "ON CONFLICT(quiz_key) DO UPDATE SET first_done=1, last_reattempt_date=excluded.last_reattempt_date",
                    (qkey, today),
                )
            else:
                last_rep = (row[1] or "").strip()
                if score_pct >= 50.0 and last_rep != today:
                    quiz_xp = 10
                    conn.execute(
                        "UPDATE XP_Quiz_Log SET last_reattempt_date = ? WHERE quiz_key = ?",
                        (today, qkey),
                    )
            conn.commit()
        finally:
            conn.close()
    except Exception:
        pass

    gained = mcq_xp + quiz_xp
    total_xp, unlocked = add_user_xp(gained)
    return {
        "gained": gained,
        "mcq_xp": mcq_xp,
        "quiz_xp": quiz_xp,
        "total_xp": total_xp,
        "unlocked": unlocked,
    }


def is_avatar_unlocked(av_meta):
    tier = av_meta.get("tier", "free")
    if tier == "free":
        return True, ""
    if tier == "owner":
        if _current_username_clean() in OWNER_USERNAMES:
            return True, ""
        return False, "Owner Only"
    if tier == "xp":
        req = int(av_meta.get("xp", 0))
        if _current_user_xp() >= req:
            return True, ""
        return False, f"{req} XP"
    return False, "Locked"

def get_selected_avatar_id():
    saved = get_app_setting("user_avatar", "free_stethoscope") or "free_stethoscope"
    for item in AVATAR_CATALOG:
        if item["id"] == saved:
            ok, _ = is_avatar_unlocked(item)
            return saved if ok else "free_stethoscope"
    return "free_stethoscope"


class AvatarButton(ButtonBehavior, _AvatarFloat):
    def __init__(self, avatar_id=None, badge_size=dp(44), **kwargs):
        super().__init__(
            size_hint=(None, None),
            size=(badge_size, badge_size),
            **kwargs,
        )
        self._badge_size = badge_size
        self._img = _AvatarImage(
            size_hint=(1, 1),
            pos_hint={"center_x": 0.5, "center_y": 0.5},
            allow_stretch=True,
            keep_ratio=True,
        )
        self._fallback = ui_kit.IconBadge(
            icon="person",
            bg_color=ui_kit.COLORS["lime_soft"],
            icon_color=ui_kit.COLORS["lime_dark"],
            badge_size=badge_size,
            pos_hint={"center_x": 0.5, "center_y": 0.5},
        )
        self.add_widget(self._fallback)
        self.add_widget(self._img)
        self.set_avatar(avatar_id or get_selected_avatar_id())

    def set_avatar(self, avatar_id):
        png = _avatar_png_path(avatar_id)
        if png:
            self._img.source = png
            self._img.opacity = 1
            self._fallback.opacity = 0
        else:
            self._img.opacity = 0
            self._fallback.opacity = 1


def open_avatar_picker(on_selected=None):
    cur_id = get_selected_avatar_id()
    cur_xp = _current_user_xp()

    body = BoxLayout(orientation="vertical", spacing=dp(8), padding=[dp(8), dp(8), dp(8), dp(8)])

    status_lbl = Label(
        text=f"Tap any unlocked avatar to apply  |  Your XP: {cur_xp}",
        font_name=ui_kit.FONT_REGULAR,
        font_size=ui_kit.METRICS["font_tiny"],
        color=ui_kit.COLORS["subtext"],
        size_hint_y=None,
        height=dp(22),
        halign="center",
        valign="middle",
    )
    status_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))

    scroll = ScrollView(do_scroll_x=False, bar_width=dp(3))
    inner = BoxLayout(orientation="vertical", spacing=dp(12), size_hint_y=None, padding=[dp(4), dp(4), dp(4), dp(8)])
    inner.bind(minimum_height=inner.setter("height"))

    popup = ui_kit.SafePopup(
        title="Choose Your Avatar",
        content=body,
        size_hint=(0.94, 0.82),
    )

    sections = [
        ("Starter Medical (Free)", "free", 5),
        ("XP Pharmacy Rewards", "xp", 5),
        ("Owner Exclusive VIP", "owner", 2),
    ]

    for sec_title, tier_key, cols in sections:
        items = [a for a in AVATAR_CATALOG if a["tier"] == tier_key]
        sec_hdr = Label(
            text=sec_title,
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_sub"],
            color=ui_kit.COLORS["text"],
            size_hint_y=None,
            height=dp(24),
            halign="left",
            valign="middle",
        )
        sec_hdr.bind(size=lambda w, s: setattr(w, "text_size", s))
        inner.add_widget(sec_hdr)

        rows_needed = (len(items) + cols - 1) // cols
        cell_h = dp(84) if tier_key != "owner" else dp(96)
        grid = GridLayout(
            cols=cols,
            spacing=dp(8),
            size_hint_y=None,
            height=rows_needed * cell_h + max(0, rows_needed - 1) * dp(8),
        )

        for av in items:
            unlocked, lock_txt = is_avatar_unlocked(av)
            is_sel = (av["id"] == cur_id)

            cell = BoxLayout(orientation="vertical", spacing=dp(3), size_hint_y=None, height=cell_h)
            av_sz = dp(52) if tier_key != "owner" else dp(64)
            btn_wrap = AnchorLayout(anchor_x="center", anchor_y="center", size_hint_y=None, height=av_sz + dp(4))
            av_btn = AvatarButton(avatar_id=av["id"], badge_size=av_sz)
            av_btn.opacity = 1.0 if unlocked else 0.38

            def _make_cb(meta=av, ok=unlocked, ltxt=lock_txt):
                def _cb(*_):
                    if not ok:
                        if meta["tier"] == "owner":
                            status_lbl.text = "Reserved for RxBank Founders (rx_prabhjot / rx_prabhjotsingh)"
                        else:
                            status_lbl.text = f"Locked: Earn {ltxt} to unlock {meta['label']}"
                        status_lbl.color = ui_kit.COLORS["danger"]
                        return
                    set_app_setting("user_avatar", meta["id"])
                    sync_leaderboard_async("avatar")
                    popup.dismiss()
                    if callable(on_selected):
                        on_selected(meta["id"])
                return _cb

            av_btn.bind(on_release=_make_cb())
            btn_wrap.add_widget(av_btn)
            cell.add_widget(btn_wrap)

            sub_txt = ("Active" if is_sel else av["label"]) if unlocked else lock_txt
            sub_col = ui_kit.COLORS["lime_dark"] if is_sel else (ui_kit.COLORS["subtext"] if unlocked else ui_kit.COLORS["danger"])
            lbl = Label(
                text=sub_txt,
                font_name=ui_kit.FONT_BOLD if (is_sel or not unlocked) else ui_kit.FONT_REGULAR,
                font_size=dp(10),
                color=sub_col,
                size_hint_y=None,
                height=dp(22),
                halign="center",
                valign="top",
                shorten=True,
                shorten_from="right",
            )
            lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
            cell.add_widget(lbl)
            grid.add_widget(cell)

        inner.add_widget(grid)

    scroll.add_widget(inner)
    body.add_widget(status_lbl)
    body.add_widget(scroll)

    close_btn = ui_kit.PillButton(text="Close", size_hint_y=None, height=dp(40))
    close_btn.bind(on_release=lambda *_: popup.dismiss())
    body.add_widget(close_btn)
    popup.open()

class _ClickableCard(ButtonBehavior, ui_kit.ElevatedCard):
    pass


class HomeScreen(Screen):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.daily_meta = None
        self.all_subjects = []
        self.search_query = ""
        self._build_ui()

    def _build_ui(self):
        root = BoxLayout(orientation="vertical")

        scroll = ScrollView(do_scroll_x=False, bar_width=dp(3))
        self.content = BoxLayout(
            orientation="vertical",
            padding=[ui_kit.METRICS["pad_screen"], dp(14), ui_kit.METRICS["pad_screen"], dp(18)],
            spacing=ui_kit.METRICS["gap_md"],
            size_hint_y=None,
        )
        self.content.bind(minimum_height=self.content.setter("height"))

        # 1. HEADER (Greeting + Sync Arrows + Profile Shortcut)
        header = BoxLayout(size_hint_y=None, height=dp(58), spacing=dp(10))
        title_box = BoxLayout(orientation="vertical", spacing=dp(2))
        self.greeting_lbl = Label(
            text="Hello, Student",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h1"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="bottom",
            shorten=True,
            shorten_from="right",
        )
        self.greeting_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))

        self.sub_greeting_lbl = Label(
            text="Ready to ace your next quiz?",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_sub"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="top",
        )
        self.sub_greeting_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        title_box.add_widget(self.greeting_lbl)
        title_box.add_widget(self.sub_greeting_lbl)

        sync_btn = _ClickableBadge(
            icon="sync",
            bg_color=ui_kit.COLORS["card"],
            icon_color=ui_kit.COLORS["hero_bg"],
            badge_size=dp(42),
        )
        sync_btn.bind(on_release=self.sync_db)

        self.home_avatar_btn = AvatarButton(badge_size=dp(44))
        self.home_avatar_btn.bind(on_release=lambda *_: goto(self.manager, "performance", "left"))

        header.add_widget(title_box)
        header.add_widget(sync_btn)
        header.add_widget(self.home_avatar_btn)
        self.content.add_widget(header)

        # Compact Sync Status line (auto-hides when empty)
        self.sync_status = Label(
            text="",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["blue_dark"],
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=0,
        )
        self.sync_status.bind(size=lambda w, s: setattr(w, "text_size", s))
        self.sync_status.bind(text=lambda w, t: setattr(w, "height", dp(20) if t.strip() else 0))
        self.content.add_widget(self.sync_status)

        # 2. SEARCH PILL
        search_card = ui_kit.ElevatedCard(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(48),
            padding=[dp(14), dp(4), dp(14), dp(4)],
            spacing=dp(8),
            radius=dp(24),
        )
        search_icon = Label(
            text=ui_kit.ICONS["search"],
            font_name=ui_kit.FONT_ICON,
            font_size=sp(20),
            color=ui_kit.COLORS["muted"],
            size_hint_x=None,
            width=dp(24),
            halign="center",
            valign="middle",
        )
        self.search_input = TextInput(
            hint_text="Search subjects...",
            multiline=False,
            background_normal="",
            background_active="",
            background_color=(0, 0, 0, 0),
            foreground_color=ui_kit.COLORS["text"],
            hint_text_color=ui_kit.COLORS["muted"],
            cursor_color=ui_kit.COLORS["hero_bg"],
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_body"],
            padding=[0, dp(10), 0, 0],
        )
        self.search_input.bind(text=self._on_search_text)
        search_card.add_widget(search_icon)
        search_card.add_widget(self.search_input)
        self.content.add_widget(search_card)

        # 3. NAVY HERO CARD ("Continue Where You Left")
        hero = ui_kit.HeroCard(size_hint_y=None, height=dp(174))
        hero_top = Label(
            text=ui_kit.ICONS["bookmark"],
            font_name=ui_kit.FONT_ICON,
            font_size=sp(22),
            color=ui_kit.COLORS["white_soft"],
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(24),
        )
        hero_top.bind(size=lambda w, s: setattr(w, "text_size", s))

        self.hero_title = Label(
            text="Continue Where You Left",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h2"],
            color=ui_kit.COLORS["white"],
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(26),
        )
        self.hero_title.bind(size=lambda w, s: setattr(w, "text_size", s))

        self.hero_sub = Label(
            text="Jump into a quick practice session",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_sub"],
            color=ui_kit.COLORS["white_soft"],
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(20),
            shorten=True,
            shorten_from="right",
        )
        self.hero_sub.bind(size=lambda w, s: setattr(w, "text_size", s))

        self.hero_bar = ui_kit.ThinProgressBar(
            value=25,
            track_color=ui_kit.COLORS["hero_track"],
            fill_color=ui_kit.COLORS["lime"],
        )

        hero_bottom = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(8))
        self.hero_pct_lbl = Label(
            text="Ready to practice",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_sub"],
            color=ui_kit.COLORS["white_soft"],
            halign="left",
            valign="middle",
        )
        self.hero_pct_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))

        self.hero_btn = ui_kit.PillButton(
            text="Resume Quiz",
            size_hint_x=None,
            width=dp(144),
            height=dp(40),
        )
        self.hero_btn.bind(on_release=self._on_hero_action)
        hero_bottom.add_widget(self.hero_pct_lbl)
        hero_bottom.add_widget(self.hero_btn)

        hero.add_widget(hero_top)
        hero.add_widget(self.hero_title)
        hero.add_widget(self.hero_sub)
        hero.add_widget(self.hero_bar)
        hero.add_widget(hero_bottom)
        self.content.add_widget(hero)

        # 4. DAILY QUIZ STRIP
        daily_card = ui_kit.ElevatedCard(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(72),
            padding=[dp(14), dp(10), dp(14), dp(10)],
            spacing=dp(12),
        )
        daily_card.add_widget(
            ui_kit.IconBadge(
                icon="flame",
                bg_color=ui_kit.COLORS["warning_soft"],
                icon_color=ui_kit.COLORS["warning"],
                badge_size=dp(44),
            )
        )
        daily_txt = BoxLayout(orientation="vertical", spacing=dp(2))
        d_head = Label(
            text="Today's Daily Quiz",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h3"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="bottom",
        )
        d_head.bind(size=lambda w, s: setattr(w, "text_size", s))
        self.daily_topic_lbl = Label(
            text="Loading daily topic...",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_sub"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="top",
            shorten=True,
            shorten_from="right",
        )
        self.daily_topic_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        daily_txt.add_widget(d_head)
        daily_txt.add_widget(self.daily_topic_lbl)

        self.daily_btn = ui_kit.PillButton(
            text="Play",
            bg_color=ui_kit.COLORS["hero_bg"],
            pressed_color=ui_kit.COLORS["hero_bg_light"],
            text_color=ui_kit.COLORS["white"],
            size_hint_x=None,
            width=dp(84),
            height=dp(38),
        )
        self.daily_btn.bind(on_release=self.open_daily_quiz)

        daily_card.add_widget(daily_txt)
        daily_card.add_widget(self.daily_btn)
        self.content.add_widget(daily_card)

        # 5. SUBJECTS HEADER + "View All ->" LINK
        sec_row = BoxLayout(size_hint_y=None, height=dp(30))
        sec_lbl = Label(
            text="Top Subjects",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h2"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="middle",
        )
        sec_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))

        view_all_btn = Button(
            text="View All >",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_sub"],
            color=ui_kit.COLORS["blue_dark"],
            background_normal="",
            background_color=(0, 0, 0, 0),
            size_hint_x=None,
            width=dp(90),
            halign="right",
            valign="middle",
        )
        view_all_btn.bind(size=lambda w, s: setattr(w, "text_size", s))
        view_all_btn.bind(on_release=lambda *_: goto(self.manager, "subjects", "left"))

        sec_row.add_widget(sec_lbl)
        sec_row.add_widget(view_all_btn)
        self.content.add_widget(sec_row)

        # 6. 4-ICON SUBJECT GRID (2x2)
        self.subject_grid = GridLayout(
            cols=2,
            spacing=ui_kit.METRICS["gap_md"],
            size_hint_y=None,
        )
        self.subject_grid.bind(minimum_height=self.subject_grid.setter("height"))
        self.content.add_widget(self.subject_grid)

        scroll.add_widget(self.content)
        root.add_widget(scroll)
        self.add_widget(root)

    def on_pre_enter(self, *args):
        # 1. Greeting, avatar & daily login XP
        try:
            if hasattr(self, "home_avatar_btn"):
                self.home_avatar_btn.set_avatar(get_selected_avatar_id())
            login_gained, total_xp, _ = award_daily_login_xp()
            if hasattr(self, "sub_greeting_lbl"):
                if login_gained > 0:
                    self.sub_greeting_lbl.text = f"+{login_gained} XP Daily Login!  •  Total: {total_xp} XP"
                else:
                    self.sub_greeting_lbl.text = f"Ready to ace your next quiz?  •  {total_xp} XP"
        except Exception:
            pass
        try:
            prof = get_user_profile()
            name = (prof.get("display_name") or prof.get("username") or "Student").strip()
            first = name.split()[0] if name else "Student"
            self.greeting_lbl.text = f"Hello, {first}"
        except Exception:
            self.greeting_lbl.text = "Hello, Student"

        # 2. Load subjects & daily quiz from EXAM_DB_PATH
        self.all_subjects = []
        self.daily_meta = None
        if os.path.exists(EXAM_DB_PATH):
            conn = sqlite3.connect(EXAM_DB_PATH)
            conn.row_factory = sqlite3.Row
            try:
                cat_cols = {c[1] for c in conn.execute("PRAGMA table_info(Categories)").fetchall()}
                if "show_on_home" in cat_cols:
                    rows = conn.execute("SELECT id, name, COALESCE(show_on_home, 0) AS show_on_home FROM Categories ORDER BY id ASC").fetchall()
                    self.all_subjects = [(r["id"], r["name"]) for r in rows]
                    self.home_subjects = [(r["id"], r["name"]) for r in rows if int(r["show_on_home"] or 0) == 1]
                else:
                    rows = conn.execute("SELECT id, name FROM Categories ORDER BY id ASC").fetchall()
                    self.all_subjects = [(r["id"], r["name"]) for r in rows]
                    self.home_subjects = []

                drow = conn.execute(
                    "SELECT ss.id AS ssid, ss.name AS topic, c.name AS subject "
                    "FROM SubSubcategories ss "
                    "JOIN Subcategories s ON ss.subcat_id = s.id "
                    "JOIN Categories c ON s.cat_id = c.id "
                    "WHERE ss.is_daily = 1 LIMIT 1"
                ).fetchone()
                if drow:
                    self.daily_meta = dict(drow)
                    self.daily_topic_lbl.text = f"{drow['subject']} • {drow['topic']}"
                    self.daily_btn.disabled = False
                else:
                    self.daily_topic_lbl.text = "No daily quiz set yet"
                    self.daily_btn.disabled = True
            except Exception:
                pass
            finally:
                conn.close()

        # 3. Update Hero Card from exact last played regular quiz (excluding Daily Quiz)
        self.last_quiz_meta = None
        try:
            raw_last = get_app_setting("last_quiz_json", "")
            if raw_last:
                parsed = json.loads(raw_last)
                if isinstance(parsed, dict) and parsed.get("ssid"):
                    self.last_quiz_meta = parsed
        except Exception:
            self.last_quiz_meta = None

        if self.last_quiz_meta:
            self.hero_sub.text = f"{self.last_quiz_meta.get('subject', 'Pharmacy')} • {self.last_quiz_meta.get('topic', 'Quiz')}"
            self.hero_pct_lbl.text = "Last played quiz"
            self.hero_bar.value = 65
            self.hero_btn.text = "Resume Quiz"
        elif self.all_subjects:
            self.hero_sub.text = f"Start practicing {self.all_subjects[0][1]} MCQs"
            self.hero_pct_lbl.text = f"{len(self.all_subjects)} subjects available"
            self.hero_bar.value = 25
            self.hero_btn.text = "Start Quiz"
        else:
            self.hero_sub.text = "Tap Sync above to download quizzes"
            self.hero_pct_lbl.text = "Offline bank empty"
            self.hero_bar.value = 0

        self._render_subject_grid()

    def _on_search_text(self, instance, value):
        self.search_query = (value or "").strip().lower()
        self._render_subject_grid()

    def _render_subject_grid(self):
        self.subject_grid.clear_widgets()
        if self.search_query:
            items = [s for s in self.all_subjects if self.search_query in s[1].lower()][:4]
        else:
            pinned = list(getattr(self, "home_subjects", []) or [])
            pinned_ids = {s[0] for s in pinned}
            if len(pinned) < 4:
                for s in self.all_subjects:
                    if s[0] not in pinned_ids:
                        pinned.append(s)
                        if len(pinned) == 4:
                            break
            items = pinned[:4]

        if not items:
            empty_lbl = Label(
                text="No matching subjects found." if self.search_query else "No subjects loaded yet.",
                font_name=ui_kit.FONT_REGULAR,
                font_size=ui_kit.METRICS["font_sub"],
                color=ui_kit.COLORS["subtext"],
                size_hint_y=None,
                height=dp(48),
            )
            self.subject_grid.add_widget(empty_lbl)
            return

        styles = [
            ("pharmacy", ui_kit.COLORS["lime_soft"], ui_kit.COLORS["lime_dark"], ui_kit.COLORS["lime"]),
            ("school", ui_kit.COLORS["blue_soft"], ui_kit.COLORS["blue_dark"], ui_kit.COLORS["blue"]),
            ("leaf", ui_kit.COLORS["success_soft"], ui_kit.COLORS["success"], ui_kit.COLORS["success"]),
            ("hospital", ui_kit.COLORS["warning_soft"], ui_kit.COLORS["warning"], ui_kit.COLORS["warning"]),
        ]

        for idx, (cat_id, cat_name) in enumerate(items):
            ic, bg_c, ic_c, bar_c = styles[idx % len(styles)]
            card = _ClickableCard(
                padding=dp(12),
                spacing=dp(6),
                size_hint_y=None,
                height=dp(170),
            )
            badge_row = BoxLayout(size_hint_y=None, height=dp(46))
            badge_row.add_widget(Widget())
            badge_row.add_widget(ui_kit.IconBadge(icon=ic, bg_color=bg_c, icon_color=ic_c))
            badge_row.add_widget(Widget())

            t_lbl = Label(
                text=cat_name,
                font_name=ui_kit.FONT_BOLD,
                font_size=ui_kit.METRICS["font_sub"],
                color=ui_kit.COLORS["text"],
                halign="center",
                valign="middle",
                line_height=1.1,
                max_lines=3,
                size_hint_y=None,
                height=dp(44),
            )
            t_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))

            s_lbl = Label(
                text="Tap to practice",
                font_name=ui_kit.FONT_REGULAR,
                font_size=ui_kit.METRICS["font_tiny"],
                color=ui_kit.COLORS["subtext"],
                halign="center",
                valign="middle",
                size_hint_y=None,
                height=dp(16),
            )

            card.add_widget(badge_row)
            card.add_widget(t_lbl)
            card.add_widget(s_lbl)
            card.add_widget(ui_kit.ThinProgressBar(value=45 + (idx * 12) % 45, fill_color=bar_c))
            card.bind(on_release=lambda _w, cid=cat_id, cname=cat_name: self.open_subject(cid, cname))
            self.subject_grid.add_widget(card)

    def _on_hero_action(self, instance):
        if getattr(self, "last_quiz_meta", None):
            quiz_scr = self.manager.get_screen("quiz")
            quiz_scr.prepare_topic_quiz(
                ssid=self.last_quiz_meta["ssid"],
                topic_name=self.last_quiz_meta.get("topic", "Quiz"),
                subject_name=self.last_quiz_meta.get("subject", "General"),
                back_screen="home",
            )
            goto(self.manager, "quiz", "left")
        elif self.all_subjects:
            cid, cname = self.all_subjects[0]
            self.open_subject(cid, cname)
        else:
            goto(self.manager, "subjects", "left")

    def open_daily_quiz(self, instance):
        if not self.daily_meta:
            return
        quiz_scr = self.manager.get_screen("quiz")
        quiz_scr.prepare_topic_quiz(
            ssid=self.daily_meta["ssid"],
            topic_name=self.daily_meta["topic"],
            subject_name=self.daily_meta["subject"],
            back_screen="home",
            is_daily=True,
        )
        goto(self.manager, "quiz", "left")

    def open_subject(self, cat_id, cat_name):
        brow = self.manager.get_screen("browser")
        brow.load_chapters(cat_id, cat_name)
        goto(self.manager, "browser", "left")

    def sync_db(self, instance):
        if "Happysingh" in GITHUB_DB_URL:
            self.sync_status.text = "Set GITHUB_DB_URL in main.py to enable online sync."
            return
        self.sync_status.text = "Downloading latest quizzes..."
        try:
            os.makedirs(os.path.dirname(EXAM_DB_PATH), exist_ok=True)
            tmp_path = EXAM_DB_PATH + ".tmp"
            with urllib.request.urlopen(GITHUB_DB_URL, timeout=20, context=_get_ssl_context()) as _r, open(tmp_path, 'wb') as _out:
                _out.write(_r.read())
            os.replace(tmp_path, EXAM_DB_PATH)
            self.sync_status.text = "Synced! Your mistakes & stats are safe."
            self.on_pre_enter()
        except Exception as e:
            self.sync_status.text = f"Sync failed: {e}"


class SubjectsScreen(Screen):
    """Modern Quiz Hub: Test Yourself, Leaderboard, My Mistakes, Theory Notes & All Subjects."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.all_cats = []
        self.search_query = ""
        self._build_ui()

    def _build_ui(self):
        root = BoxLayout(orientation="vertical")
        scroll = ScrollView(do_scroll_x=False, bar_width=dp(3))
        self.content = BoxLayout(
            orientation="vertical",
            padding=[ui_kit.METRICS["pad_screen"], dp(14), ui_kit.METRICS["pad_screen"], dp(18)],
            spacing=ui_kit.METRICS["gap_md"],
            size_hint_y=None,
        )
        self.content.bind(minimum_height=self.content.setter("height"))

        # 1. HEADER
        hdr_box = BoxLayout(orientation="vertical", size_hint_y=None, height=dp(52), spacing=dp(2))
        title_lbl = Label(
            text="Quiz Hub",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h1"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="bottom",
        )
        title_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        sub_lbl = Label(
            text="Build custom mocks, track ranks, or practice by subject",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_sub"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="top",
        )
        sub_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        hdr_box.add_widget(title_lbl)
        hdr_box.add_widget(sub_lbl)
        self.content.add_widget(hdr_box)

        # 2. FEATURED MODE: TEST YOURSELF (Custom Mock Builder)
        mock_card = ui_kit.HeroCard(size_hint_y=None, height=dp(136))
        m_title = Label(
            text="Test Yourself",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h2"],
            color=ui_kit.COLORS["white"],
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(26),
        )
        m_title.bind(size=lambda w, s: setattr(w, "text_size", s))

        m_sub = Label(
            text="Mix subjects, set question count & negative marking",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_sub"],
            color=ui_kit.COLORS["white_soft"],
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(22),
            shorten=True,
            shorten_from="right",
        )
        m_sub.bind(size=lambda w, s: setattr(w, "text_size", s))

        m_row = BoxLayout(size_hint_y=None, height=dp(42), spacing=dp(8))
        m_tag = Label(
            text="Custom Mock Builder",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["white_soft"],
            halign="left",
            valign="middle",
        )
        m_tag.bind(size=lambda w, s: setattr(w, "text_size", s))
        m_btn = ui_kit.PillButton(
            text="Build Mock",
            size_hint_x=None,
            width=dp(132),
            height=dp(38),
        )
        m_btn.bind(on_release=lambda *_: goto(self.manager, "test_yourself", "left"))
        m_row.add_widget(m_tag)
        m_row.add_widget(m_btn)

        mock_card.add_widget(m_title)
        mock_card.add_widget(m_sub)
        mock_card.add_widget(m_row)
        self.content.add_widget(mock_card)

        # 3. QUICK ACTIONS: LEADERBOARD & MY MISTAKES (2-Column)
        action_row = GridLayout(cols=2, spacing=ui_kit.METRICS["gap_md"], size_hint_y=None, height=dp(116))

        # Leaderboard tile
        lb_card = _ClickableCard(padding=dp(14), spacing=dp(6), size_hint_y=None, height=dp(116))
        lb_top = BoxLayout(size_hint_y=None, height=dp(40))
        lb_top.add_widget(
            ui_kit.IconBadge(
                icon="trophy",
                bg_color=ui_kit.COLORS["warning_soft"],
                icon_color=ui_kit.COLORS["warning"],
                badge_size=dp(38),
            )
        )
        lb_top.add_widget(Widget())
        lb_t = Label(
            text="Leaderboard",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h3"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(22),
        )
        lb_t.bind(size=lambda w, s: setattr(w, "text_size", s))
        lb_s = Label(
            text="Fair Mode ranks",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="top",
            size_hint_y=None,
            height=dp(16),
        )
        lb_s.bind(size=lambda w, s: setattr(w, "text_size", s))
        lb_card.add_widget(lb_top)
        lb_card.add_widget(lb_t)
        lb_card.add_widget(lb_s)
        lb_card.bind(on_release=lambda *_: goto(self.manager, "leaderboard", "left"))

        # My Mistakes tile
        mk_card = _ClickableCard(padding=dp(14), spacing=dp(6), size_hint_y=None, height=dp(116))
        mk_top = BoxLayout(size_hint_y=None, height=dp(40))
        mk_top.add_widget(
            ui_kit.IconBadge(
                icon="warning",
                bg_color=ui_kit.COLORS["danger_soft"],
                icon_color=ui_kit.COLORS["danger"],
                badge_size=dp(38),
            )
        )
        mk_top.add_widget(Widget())
        mk_t = Label(
            text="My Mistakes",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h3"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(22),
        )
        mk_t.bind(size=lambda w, s: setattr(w, "text_size", s))
        self.mistakes_sub_lbl = Label(
            text="Review wrong MCQs",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="top",
            size_hint_y=None,
            height=dp(16),
        )
        self.mistakes_sub_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        mk_card.add_widget(mk_top)
        mk_card.add_widget(mk_t)
        mk_card.add_widget(self.mistakes_sub_lbl)
        mk_card.bind(on_release=lambda *_: goto(self.manager, "mistakes", "left"))

        action_row.add_widget(lb_card)
        action_row.add_widget(mk_card)
        self.content.add_widget(action_row)

        # 4. THEORY NOTES STRIP
        notes_card = _ClickableCard(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(68),
            padding=[dp(14), dp(10), dp(14), dp(10)],
            spacing=dp(12),
        )
        notes_card.add_widget(
            ui_kit.IconBadge(
                icon="book",
                bg_color=ui_kit.COLORS["blue_soft"],
                icon_color=ui_kit.COLORS["blue_dark"],
                badge_size=dp(42),
            )
        )
        n_txt = BoxLayout(orientation="vertical", spacing=dp(2))
        n_head = Label(
            text="Theory Notes",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h3"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="bottom",
        )
        n_head.bind(size=lambda w, s: setattr(w, "text_size", s))
        n_sub = Label(
            text="Detailed subject-wise pharmacy theory",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_sub"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="top",
            shorten=True,
            shorten_from="right",
        )
        n_sub.bind(size=lambda w, s: setattr(w, "text_size", s))
        n_txt.add_widget(n_head)
        n_txt.add_widget(n_sub)

        n_arrow = Label(
            text=">",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h2"],
            color=ui_kit.COLORS["muted"],
            size_hint_x=None,
            width=dp(24),
            halign="right",
            valign="middle",
        )
        notes_card.add_widget(n_txt)
        notes_card.add_widget(n_arrow)
        notes_card.bind(on_release=self._open_theory_notes)
        self.content.add_widget(notes_card)

        # 5. ALL SUBJECTS HEADER + SEARCH PILL
        sec_row = BoxLayout(size_hint_y=None, height=dp(28))
        sec_lbl = Label(
            text="All Subjects",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h2"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="middle",
        )
        sec_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        self.sub_count_lbl = Label(
            text="",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_sub"],
            color=ui_kit.COLORS["subtext"],
            size_hint_x=None,
            width=dp(100),
            halign="right",
            valign="middle",
        )
        self.sub_count_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        sec_row.add_widget(sec_lbl)
        sec_row.add_widget(self.sub_count_lbl)
        self.content.add_widget(sec_row)

        search_card = ui_kit.ElevatedCard(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(44),
            padding=[dp(14), dp(2), dp(14), dp(2)],
            spacing=dp(8),
            radius=dp(22),
        )
        search_card.add_widget(
            Label(
                text=ui_kit.ICONS["search"],
                font_name=ui_kit.FONT_ICON,
                font_size=sp(19),
                color=ui_kit.COLORS["muted"],
                size_hint_x=None,
                width=dp(22),
                halign="center",
                valign="middle",
            )
        )
        self.search_input = TextInput(
            hint_text="Search all subjects...",
            multiline=False,
            background_normal="",
            background_active="",
            background_color=(0, 0, 0, 0),
            foreground_color=ui_kit.COLORS["text"],
            hint_text_color=ui_kit.COLORS["muted"],
            cursor_color=ui_kit.COLORS["hero_bg"],
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_body"],
            padding=[0, dp(9), 0, 0],
        )
        self.search_input.bind(text=self._on_search_text)
        search_card.add_widget(self.search_input)
        self.content.add_widget(search_card)

        # 6. ALL SUBJECTS 2-COLUMN GRID
        self.sub_grid = GridLayout(
            cols=2,
            spacing=ui_kit.METRICS["gap_md"],
            size_hint_y=None,
        )
        self.sub_grid.bind(minimum_height=self.sub_grid.setter("height"))
        self.content.add_widget(self.sub_grid)

        scroll.add_widget(self.content)
        root.add_widget(scroll)
        self.add_widget(root)

    def on_pre_enter(self, *args):
        # Load all subjects from exam_bank.db
        self.all_cats = []
        conn = get_exam_conn()
        if conn:
            try:
                rows = conn.execute("SELECT id, name, is_premium FROM Categories ORDER BY id ASC").fetchall()
                self.all_cats = [(r["id"], r["name"], bool(r["is_premium"])) for r in rows]
            finally:
                conn.close()

        self.sub_count_lbl.text = f"{len(self.all_cats)} subjects" if self.all_cats else ""

        # Load live mistakes count from user_data.db (safe fallback)
        m_count = None
        if os.path.exists(USER_DB_PATH):
            try:
                uconn = sqlite3.connect(USER_DB_PATH)
                try:
                    row = uconn.execute("SELECT COUNT(*) FROM Mistakes").fetchone()
                    m_count = row[0] if row else 0
                finally:
                    uconn.close()
            except Exception:
                m_count = None

        if m_count is not None:
            self.mistakes_sub_lbl.text = f"{m_count} to review" if m_count else "All clear!"
        else:
            self.mistakes_sub_lbl.text = "Review wrong MCQs"

        self._render_subjects()

    def _on_search_text(self, instance, value):
        self.search_query = (value or "").strip().lower()
        self._render_subjects()

    def _render_subjects(self):
        self.sub_grid.clear_widgets()
        items = self.all_cats
        if self.search_query:
            items = [c for c in items if self.search_query in c[1].lower()]

        if not items:
            msg = "No matching subjects." if self.search_query else "No quiz database found. Tap Sync on Home."
            self.sub_grid.add_widget(
                Label(
                    text=msg,
                    font_name=ui_kit.FONT_REGULAR,
                    font_size=ui_kit.METRICS["font_sub"],
                    color=ui_kit.COLORS["subtext"],
                    size_hint_y=None,
                    height=dp(44),
                )
            )
            return

        styles = [
            ("pharmacy", ui_kit.COLORS["lime_soft"], ui_kit.COLORS["lime_dark"], ui_kit.COLORS["lime"]),
            ("school", ui_kit.COLORS["blue_soft"], ui_kit.COLORS["blue_dark"], ui_kit.COLORS["blue"]),
            ("leaf", ui_kit.COLORS["success_soft"], ui_kit.COLORS["success"], ui_kit.COLORS["success"]),
            ("hospital", ui_kit.COLORS["warning_soft"], ui_kit.COLORS["warning"], ui_kit.COLORS["warning"]),
        ]

        for idx, (cat_id, cat_name, is_prem) in enumerate(items):
            ic, bg_c, ic_c, bar_c = styles[idx % len(styles)]
            card = _ClickableCard(
                padding=dp(12),
                spacing=dp(5),
                size_hint_y=None,
                height=dp(160),
            )
            badge_row = BoxLayout(size_hint_y=None, height=dp(42))
            badge_row.add_widget(Widget())
            badge_row.add_widget(ui_kit.IconBadge(icon=ic, bg_color=bg_c, icon_color=ic_c, badge_size=dp(40)))
            badge_row.add_widget(Widget())

            tag = " [PRO]" if is_prem else ""
            t_lbl = Label(
                text=f"{cat_name}{tag}",
                font_name=ui_kit.FONT_BOLD,
                font_size=ui_kit.METRICS["font_sub"],
                color=ui_kit.COLORS["text"],
                halign="center",
                valign="middle",
                line_height=1.1,
                max_lines=3,
                size_hint_y=None,
                height=dp(44),
            )
            t_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))

            s_lbl = Label(
                text="Premium pack" if is_prem else "Tap to practice",
                font_name=ui_kit.FONT_REGULAR,
                font_size=ui_kit.METRICS["font_tiny"],
                color=ui_kit.COLORS["blue_dark"] if is_prem else ui_kit.COLORS["subtext"],
                halign="center",
                valign="middle",
                size_hint_y=None,
                height=dp(16),
            )

            card.add_widget(badge_row)
            card.add_widget(t_lbl)
            card.add_widget(s_lbl)
            card.add_widget(ui_kit.ThinProgressBar(value=40 + (idx * 13) % 50, fill_color=bar_c))
            card.bind(on_release=lambda _w, cid=cat_id, cname=cat_name: self._open_cat(cid, cname))
            self.sub_grid.add_widget(card)

    def _open_cat(self, cat_id, cat_name):
        if _item_is_premium("Categories", cat_id):
            show_premium_item_popup(cat_name)
            return
        brow = self.manager.get_screen("browser")
        brow.load_chapters(cat_id, cat_name)
        goto(self.manager, "browser", "left")

    def _open_theory_notes(self, instance):
        self.manager.get_screen("theory_notes").back_screen = self.name
        goto(self.manager, "theory_notes", "left")


class SavedNotesScreen(Screen):
    """Modern ui_kit Offline Saved MCQ Notes Vault (Light & Dark Mode ready)."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        root = BoxLayout(
            orientation="vertical",
            padding=[ui_kit.METRICS["pad_screen"], dp(12), ui_kit.METRICS["pad_screen"], dp(14)],
            spacing=dp(10),
        )
        self.card = root
        self.card.refresh = lambda *a: None

        # Top Bar
        top = ui_kit.ElevatedCard(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(58),
            padding=[dp(10), dp(8), dp(12), dp(8)],
            spacing=dp(10),
            radius=dp(16),
        )
        back_btn = ui_kit.PillButton(
            text="< Back",
            size_hint_x=None,
            width=dp(92),
            height=dp(38),
        )
        back_btn.bind(on_release=lambda x: go_back(self.manager, fallback="home"))

        title_col = BoxLayout(orientation="vertical", spacing=dp(1))
        self.hdr = Label(
            text="Saved Notes Vault",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h2"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="bottom",
            shorten=True,
            shorten_from="right",
        )
        self.hdr.bind(size=lambda w, s: setattr(w, "text_size", s))

        self.sub_lbl = Label(
            text="Offline MCQ study sheets  •  Protected View",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="top",
            shorten=True,
            shorten_from="right",
        )
        self.sub_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))

        title_col.add_widget(self.hdr)
        title_col.add_widget(self.sub_lbl)
        top.add_widget(back_btn)
        top.add_widget(title_col)
        root.add_widget(top)

        # Scrollable Notes List
        scroll = ScrollView(size_hint=(1, 1), do_scroll_x=False, bar_width=dp(3))
        self.notes_box = BoxLayout(
            orientation="vertical",
            spacing=dp(10),
            size_hint_y=None,
            padding=[0, dp(2), 0, dp(14)],
        )
        self.notes_box.bind(minimum_height=self.notes_box.setter("height"))
        scroll.add_widget(self.notes_box)
        root.add_widget(scroll)

        self.add_widget(root)

    def on_pre_enter(self):
        sync_theme()
        self.hdr.color = ui_kit.COLORS["text"]
        self.sub_lbl.color = ui_kit.COLORS["subtext"]
        self.notes_box.clear_widgets()

        notes = get_saved_notes()
        cnt = len(notes)
        self.sub_lbl.text = f"{cnt} saved sheet{'s' if cnt != 1 else ''}  •  Protected Offline View"

        if not notes:
            empty = ui_kit.ElevatedCard(
                orientation="vertical",
                size_hint_y=None,
                height=dp(146),
                padding=dp(18),
                spacing=dp(8),
                radius=dp(16),
            )
            badge = ui_kit.IconBadge(
                icon=ui_kit.ICONS.get("book", "N"),
                bg_color=ui_kit.COLORS["blue_soft"],
                icon_color=ui_kit.COLORS["blue_dark"],
                size=(dp(44), dp(44)),
                pos_hint={"center_x": 0.5},
            )
            e_t = Label(
                text="No Saved Notes Yet",
                font_name=ui_kit.FONT_BOLD,
                font_size=ui_kit.METRICS["font_h3"],
                color=ui_kit.COLORS["text"],
                halign="center",
                valign="middle",
                size_hint_y=None,
                height=dp(24),
            )
            e_t.bind(size=lambda w, s: setattr(w, "text_size", s))
            e_s = Label(
                text="Complete any quiz and tap 'Save Notes' to store its full MCQ sheet here.",
                font_name=ui_kit.FONT_REGULAR,
                font_size=ui_kit.METRICS["font_tiny"],
                color=ui_kit.COLORS["subtext"],
                halign="center",
                valign="top",
            )
            e_s.bind(size=lambda w, s: setattr(w, "text_size", s))
            empty.add_widget(badge)
            empty.add_widget(e_t)
            empty.add_widget(e_s)
            self.notes_box.add_widget(empty)
            return

        for item in notes:
            q_cnt = item.get("question_count", 0)
            subj = item.get("subject_name") or "General"
            topic = item.get("topic_name") or "Chapter Notes"

            card = ui_kit.ElevatedCard(
                orientation="horizontal",
                size_hint_y=None,
                height=dp(78),
                padding=[dp(12), dp(10), dp(12), dp(10)],
                spacing=dp(12),
                radius=dp(16),
            )
            badge = ui_kit.IconBadge(
                icon=ui_kit.ICONS.get("book", "N"),
                bg_color=ui_kit.COLORS["blue_soft"],
                icon_color=ui_kit.COLORS["blue_dark"],
                size=(dp(44), dp(44)),
            )
            txt_col = BoxLayout(orientation="vertical", spacing=dp(2))
            t_lbl = Label(
                text=str(topic),
                font_name=ui_kit.FONT_BOLD,
                font_size=ui_kit.METRICS["font_h3"],
                color=ui_kit.COLORS["text"],
                halign="left",
                valign="bottom",
                shorten=True,
                shorten_from="right",
            )
            t_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))

            s_lbl = Label(
                text=f"{subj}  •  {q_cnt} MCQs",
                font_name=ui_kit.FONT_REGULAR,
                font_size=ui_kit.METRICS["font_tiny"],
                color=ui_kit.COLORS["subtext"],
                halign="left",
                valign="top",
                shorten=True,
                shorten_from="right",
            )
            s_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
            txt_col.add_widget(t_lbl)
            txt_col.add_widget(s_lbl)

            open_btn = ui_kit.PillButton(
                text="Open",
                size_hint_x=None,
                width=dp(92),
                height=dp(38),
            )
            open_btn.bind(on_release=lambda x, rec=item: self._open_note(rec))

            card.add_widget(badge)
            card.add_widget(txt_col)
            card.add_widget(open_btn)
            self.notes_box.add_widget(card)

    def _open_note(self, note_record):
        reader = self.manager.get_screen("notes_reader")
        reader.load_note(note_record)
        goto(self.manager, "notes_reader", "left")

class NotesReaderScreen(Screen):
    """Modern ui_kit Protected Offline MCQ Study Sheet Reader (Light & Dark Mode ready)."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._current_note = None

        root = BoxLayout(
            orientation="vertical",
            padding=[ui_kit.METRICS["pad_screen"], dp(12), ui_kit.METRICS["pad_screen"], dp(14)],
            spacing=dp(10),
        )
        self.card = root
        self.card.refresh = lambda *a: None

        # Top Bar
        top = ui_kit.ElevatedCard(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(58),
            padding=[dp(10), dp(8), dp(12), dp(8)],
            spacing=dp(10),
            radius=dp(16),
        )
        back_btn = ui_kit.PillButton(
            text="< Back",
            size_hint_x=None,
            width=dp(92),
            height=dp(38),
        )
        back_btn.bind(on_release=lambda x: goto(self.manager, "saved_notes", "right"))

        title_col = BoxLayout(orientation="vertical", spacing=dp(1))
        self.hdr = Label(
            text="Chapter Notes",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h3"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="bottom",
            shorten=True,
            shorten_from="right",
        )
        self.hdr.bind(size=lambda w, s: setattr(w, "text_size", s))

        self.sub_hdr = Label(
            text="Protected Offline Study Sheet",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="top",
            shorten=True,
            shorten_from="right",
        )
        self.sub_hdr.bind(size=lambda w, s: setattr(w, "text_size", s))

        title_col.add_widget(self.hdr)
        title_col.add_widget(self.sub_hdr)
        top.add_widget(back_btn)
        top.add_widget(title_col)
        root.add_widget(top)

        # Scrollable Study Sheet
        scroll = ScrollView(size_hint=(1, 1), do_scroll_x=False, bar_width=dp(3))
        self.sheet_box = BoxLayout(
            orientation="vertical",
            spacing=dp(10),
            size_hint_y=None,
            padding=[0, dp(2), 0, dp(16)],
        )
        self.sheet_box.bind(minimum_height=self.sheet_box.setter("height"))
        scroll.add_widget(self.sheet_box)
        root.add_widget(scroll)

        self.add_widget(root)

    def _wrap_lbl(self, text, font_size=None, bold=False, color=None, halign="left"):
        lbl = Label(
            text=text,
            font_name=ui_kit.FONT_BOLD if bold else ui_kit.FONT_REGULAR,
            font_size=font_size or ui_kit.METRICS["font_sub"],
            color=color or ui_kit.COLORS["text"],
            halign=halign,
            valign="top",
            size_hint_y=None,
        )
        lbl.bind(
            width=lambda w, val: setattr(w, "text_size", (val, None)),
            texture_size=lambda w, val: setattr(w, "height", max(val[1] + dp(4), dp(22))),
        )
        return lbl

    def on_pre_enter(self):
        sync_theme()
        self.hdr.color = ui_kit.COLORS["text"]
        self.sub_hdr.color = ui_kit.COLORS["subtext"]
        if self._current_note is not None:
            self.load_note(self._current_note)

    def load_note(self, note_record):
        self._current_note = note_record
        self.sheet_box.clear_widgets()

        subj = note_record.get("subject_name") or "General"
        topic = note_record.get("topic_name") or "Chapter Notes"
        self.hdr.text = str(topic)

        try:
            questions = json.loads(note_record.get("questions_json") or "[]")
        except Exception:
            questions = []

        self.sub_hdr.text = f"{subj}  •  {len(questions)} MCQs"

        prof = get_user_profile()
        student_tag = prof.get("display_name") or prof.get("username") or prof.get("device_id") or "Student Copy"

        # Study Sheet Header Card
        hdr_card = ui_kit.ElevatedCard(
            orientation="vertical",
            size_hint_y=None,
            padding=dp(14),
            spacing=dp(4),
            radius=dp(16),
        )
        hdr_card.bind(minimum_height=hdr_card.setter("height"))
        hdr_card.add_widget(
            self._wrap_lbl(
                "RXBANK: PHARMA QUIZ — STUDY SHEET",
                font_size=ui_kit.METRICS["font_tiny"],
                bold=True,
                color=ui_kit.COLORS["blue"],
            )
        )
        hdr_card.add_widget(
            self._wrap_lbl(
                f"Subject: {subj}   |   Chapter: {topic}",
                font_size=ui_kit.METRICS["font_sub"],
                bold=True,
                color=ui_kit.COLORS["text"],
            )
        )
        hdr_card.add_widget(
            self._wrap_lbl(
                f"Licensed to: {student_tag}  •  t.me/pharmacyquizzz",
                font_size=ui_kit.METRICS["font_tiny"],
                color=ui_kit.COLORS["subtext"],
            )
        )
        self.sheet_box.add_widget(hdr_card)

        if not questions:
            empty = ui_kit.ElevatedCard(
                orientation="vertical",
                size_hint_y=None,
                height=dp(90),
                padding=dp(16),
                radius=dp(16),
            )
            empty.add_widget(
                self._wrap_lbl(
                    "No questions found in this saved sheet.",
                    font_size=ui_kit.METRICS["font_sub"],
                    color=ui_kit.COLORS["subtext"],
                    halign="center",
                )
            )
            self.sheet_box.add_widget(empty)
        else:
            for idx, q in enumerate(questions, 1):
                ans = (q.get("correct_answer") or "").strip().upper()
                expl = (q.get("explanation") or "").strip()

                q_card = ui_kit.ElevatedCard(
                    orientation="vertical",
                    size_hint_y=None,
                    padding=dp(14),
                    spacing=dp(6),
                    radius=dp(16),
                )
                q_card.bind(minimum_height=q_card.setter("height"))

                q_card.add_widget(
                    self._wrap_lbl(
                        f"Q{idx}. {q.get('question_text', '')}",
                        font_size=ui_kit.METRICS["font_h3"],
                        bold=True,
                        color=ui_kit.COLORS["text"],
                    )
                )

                opts_txt = (
                    f"A) {q.get('option_a', '')}\n"
                    f"B) {q.get('option_b', '')}\n"
                    f"C) {q.get('option_c', '')}\n"
                    f"D) {q.get('option_d', '')}"
                )
                q_card.add_widget(
                    self._wrap_lbl(
                        opts_txt,
                        font_size=ui_kit.METRICS["font_sub"],
                        color=ui_kit.COLORS["text"],
                    )
                )

                q_card.add_widget(
                    self._wrap_lbl(
                        f"Answer: {ans}",
                        font_size=ui_kit.METRICS["font_sub"],
                        bold=True,
                        color=ui_kit.COLORS["success"],
                    )
                )

                if expl:
                    q_card.add_widget(
                        self._wrap_lbl(
                            f"Note: {expl}",
                            font_size=ui_kit.METRICS["font_tiny"],
                            color=ui_kit.COLORS["subtext"],
                        )
                    )

                self.sheet_box.add_widget(q_card)

        # Footer
        self.sheet_box.add_widget(
            self._wrap_lbl(
                "RxBank: Pharma Quiz  •  t.me/pharmacyquizzz  •  In-App Protected Study Material",
                font_size=ui_kit.METRICS["font_tiny"],
                color=ui_kit.COLORS["subtext"],
                halign="center",
            )
        )

# --- SCREEN 2: CHAPTER & TOPIC BROWSER ---
class BrowserScreen(Screen):
    """Modern ui_kit Chapter & Topic Browser (Light & Dark Mode ready)."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.level = "chapters"
        self.cat_id = None
        self.cat_name = ""

        root = BoxLayout(
            orientation="vertical",
            padding=[ui_kit.METRICS["pad_screen"], dp(12), ui_kit.METRICS["pad_screen"], dp(14)],
            spacing=dp(10),
        )
        self.card = root
        self.card.refresh = lambda *a: None

        # Top Bar
        self.bar = ui_kit.ElevatedCard(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(58),
            padding=[dp(10), dp(8), dp(12), dp(8)],
            spacing=dp(10),
            radius=dp(16),
        )
        back_btn = ui_kit.PillButton(
            text="< Back",
            size_hint_x=None,
            width=dp(92),
            height=dp(38),
        )
        back_btn.bind(on_release=self.go_back)

        title_col = BoxLayout(orientation="vertical", spacing=dp(1))
        self.head = Label(
            text="Browse",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h2"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="bottom",
            shorten=True,
            shorten_from="right",
        )
        self.head.bind(size=lambda w, s: setattr(w, "text_size", s))

        self.sub_head = Label(
            text="Select a chapter",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="top",
            shorten=True,
            shorten_from="right",
        )
        self.sub_head.bind(size=lambda w, s: setattr(w, "text_size", s))

        title_col.add_widget(self.head)
        title_col.add_widget(self.sub_head)

        self.bar.add_widget(back_btn)
        self.bar.add_widget(title_col)
        root.add_widget(self.bar)

        # Scrollable List
        scroll = ScrollView(do_scroll_x=False, bar_width=dp(3))
        self.list_box = BoxLayout(
            orientation="vertical",
            spacing=dp(10),
            size_hint_y=None,
            padding=[0, dp(2), 0, dp(12)],
        )
        self.list_box.bind(minimum_height=self.list_box.setter("height"))
        scroll.add_widget(self.list_box)
        root.add_widget(scroll)

        self.add_widget(root)

    def on_pre_enter(self):
        sync_theme()
        self.head.color = ui_kit.COLORS["text"]
        self.sub_head.color = ui_kit.COLORS["subtext"]

    def go_back(self, instance):
        if self.level == "topics":
            self.load_chapters(self.cat_id, self.cat_name)
        else:
            go_back(self.manager, fallback="home")

    def _add_empty_card(self, title_txt, sub_txt):
        empty = ui_kit.ElevatedCard(
            orientation="vertical",
            size_hint_y=None,
            height=dp(104),
            padding=dp(16),
            spacing=dp(4),
            radius=dp(16),
        )
        t = Label(
            text=title_txt,
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h3"],
            color=ui_kit.COLORS["text"],
            halign="center",
            valign="bottom",
        )
        t.bind(size=lambda w, s: setattr(w, "text_size", s))
        s = Label(
            text=sub_txt,
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"],
            halign="center",
            valign="top",
        )
        s.bind(size=lambda w, s: setattr(w, "text_size", s))
        empty.add_widget(t)
        empty.add_widget(s)
        self.list_box.add_widget(empty)

    def _make_row_card(self, title_txt, sub_txt, icon_key, bg_c, ic_c, btn_txt, on_tap):
        card = ui_kit.ElevatedCard(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(76),
            padding=[dp(12), dp(10), dp(12), dp(10)],
            spacing=dp(12),
            radius=dp(16),
        )
        badge = ui_kit.IconBadge(
            icon=ui_kit.ICONS.get(icon_key, "B"),
            bg_color=bg_c,
            icon_color=ic_c,
            size=(dp(44), dp(44)),
        )
        txt_col = BoxLayout(orientation="vertical", spacing=dp(2))
        t_lbl = Label(
            text=title_txt,
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h3"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="bottom",
            shorten=True,
            shorten_from="right",
        )
        t_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        s_lbl = Label(
            text=sub_txt,
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="top",
            shorten=True,
            shorten_from="right",
        )
        s_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        txt_col.add_widget(t_lbl)
        txt_col.add_widget(s_lbl)

        act_btn = ui_kit.PillButton(
            text=btn_txt,
            size_hint_x=None,
            width=dp(92),
            height=dp(38),
        )
        act_btn.bind(on_release=on_tap)

        card.add_widget(badge)
        card.add_widget(txt_col)
        card.add_widget(act_btn)
        return card

    def load_chapters(self, cat_id, cat_name):
        self.level = "chapters"
        self.cat_id = cat_id
        self.cat_name = cat_name
        self.head.text = str(cat_name)
        self.sub_head.text = "Chapters"
        self.list_box.clear_widgets()

        conn = get_exam_conn()
        if not conn:
            self._add_empty_card("Database Unavailable", "Sync exam_bank.db to browse chapters.")
            return
        try:
            subs = conn.execute(
                "SELECT s.id, s.name, "
                "(SELECT COUNT(*) FROM SubSubcategories ss WHERE ss.subcat_id = s.id) AS t_cnt, "
                "(SELECT COUNT(*) FROM Questions q JOIN SubSubcategories ss2 ON q.subsubcat_id = ss2.id WHERE ss2.subcat_id = s.id) AS q_cnt "
                "FROM Subcategories s WHERE s.cat_id=? ORDER BY s.id ASC",
                (cat_id,),
            ).fetchall()

            if len(subs) == 1 and subs[0]["name"] == "All Mocks":
                self.load_topics(subs[0]["id"], cat_name, direct_from_home=True)
                return

            if not subs:
                self._add_empty_card("No Chapters Yet", "Chapters for this subject will appear here.")
                return

            self.sub_head.text = f"{len(subs)} Chapters"
            for s in subs:
                sub_txt = f"{s['t_cnt']} topics  •  {s['q_cnt']} MCQs"
                card = self._make_row_card(
                    title_txt=s["name"],
                    sub_txt=sub_txt,
                    icon_key="book",
                    bg_c=ui_kit.COLORS["blue_soft"],
                    ic_c=ui_kit.COLORS["blue_dark"],
                    btn_txt="Open",
                    on_tap=lambda x, sid=s["id"], sname=s["name"]: self.load_topics(sid, sname),
                )
                self.list_box.add_widget(card)
        finally:
            conn.close()

    def load_topics(self, sub_id, sub_name, direct_from_home=False):
        self.level = "chapters" if direct_from_home else "topics"
        self.head.text = str(sub_name)
        self.sub_head.text = "Topics & Quizzes"
        self.list_box.clear_widgets()

        conn = get_exam_conn()
        if not conn:
            self._add_empty_card("Database Unavailable", "Sync exam_bank.db to browse topics.")
            return
        try:
            topics = conn.execute(
                "SELECT ss.id, ss.name, "
                "(SELECT COUNT(*) FROM Questions q WHERE q.subsubcat_id = ss.id) AS q_cnt "
                "FROM SubSubcategories ss WHERE ss.subcat_id=? ORDER BY ss.id ASC",
                (sub_id,),
            ).fetchall()

            if not topics:
                self._add_empty_card("No Topics Yet", "Topics for this chapter will appear here.")
                return

            self.sub_head.text = f"{len(topics)} Topics"
            for t in topics:
                sub_txt = f"{t['q_cnt']} MCQs available"
                card = self._make_row_card(
                    title_txt=t["name"],
                    sub_txt=sub_txt,
                    icon_key="quiz",
                    bg_c=ui_kit.COLORS["lime_soft"],
                    ic_c=ui_kit.COLORS["lime_dark"],
                    btn_txt="Start",
                    on_tap=lambda x, tid=t["id"], tname=t["name"]: self.start_topic(tid, tname),
                )
                self.list_box.add_widget(card)
        finally:
            conn.close()

    def start_topic(self, ssid, topic_name):
        quiz_scr = self.manager.get_screen("quiz")
        quiz_scr.prepare_topic_quiz(
            ssid=ssid,
            topic_name=topic_name,
            subject_name=self.cat_name,
            back_screen="browser",
        )
        goto(self.manager, "quiz", "left")

REPORTS_DB_PATH = os.path.join(_resolve_db_dir(), "reported_mcqs.db")
REPORT_REASONS = [
    "Wrong Answer",
    "Wrong Question",
    "Spelling Mistake",
    "Repeated MCQ",
    "Other",
]


def _get_reports_conn():
    os.makedirs(os.path.dirname(REPORTS_DB_PATH), exist_ok=True)
    conn = sqlite3.connect(REPORTS_DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS Reported_MCQs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            question_key TEXT UNIQUE NOT NULL,
            question_id INTEGER,
            subsubcat_id INTEGER DEFAULT 0,
            subject_name TEXT DEFAULT '',
            topic_name TEXT DEFAULT '',
            question_text TEXT DEFAULT '',
            option_a TEXT DEFAULT '',
            option_b TEXT DEFAULT '',
            option_c TEXT DEFAULT '',
            option_d TEXT DEFAULT '',
            correct_answer TEXT DEFAULT '',
            explanation TEXT DEFAULT '',
            reasons TEXT DEFAULT '',
            notes_history TEXT DEFAULT '',
            report_count INTEGER DEFAULT 1,
            status TEXT DEFAULT 'open',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.commit()
    return conn


def _question_dedup_key(q):
    qid = q.get("id")
    if qid is not None and str(qid).strip() != "":
        return f"qid_{qid}"
    raw = "|".join([
        str(q.get("subject_name", "")),
        str(q.get("topic_name", "")),
        str(q.get("question_text", "")).strip().lower(),
        str(q.get("correct_answer", "")).strip().upper(),
    ])
    import hashlib
    return "qhash_" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _count_words(txt):
    return len([w for w in (txt or "").strip().split() if w])


def get_reported_mcq_count(q):
    qkey = _question_dedup_key(q)
    conn = _get_reports_conn()
    try:
        row = conn.execute(
            "SELECT report_count FROM Reported_MCQs WHERE question_key = ?",
            (qkey,),
        ).fetchone()
        return int(row["report_count"] or 0) if row else 0
    except Exception:
        return 0
    finally:
        conn.close()


def save_reported_mcq(q, selected_reasons, note_text):
    qkey = _question_dedup_key(q)
    qid = q.get("id") if str(q.get("id", "")).strip() != "" else None
    ssid = int(q.get("subsubcat_id") or 0)
    subj = str(q.get("subject_name") or "")
    topic = str(q.get("topic_name") or "")
    qtxt = str(q.get("question_text") or "")
    oa = str(q.get("option_a") or "")
    ob = str(q.get("option_b") or "")
    oc = str(q.get("option_c") or "")
    od = str(q.get("option_d") or "")
    ans = str(q.get("correct_answer") or "")
    exp = str(q.get("explanation") or "")

    clean_reasons = [r.strip() for r in (selected_reasons or []) if r and r.strip()]
    clean_note = " ".join((note_text or "").strip().split())
    words = clean_note.split()
    if len(words) > 20:
        clean_note = " ".join(words[:20])
    if not clean_reasons:
        clean_reasons = ["Other"] if clean_note else ["Wrong Answer"]

    conn = _get_reports_conn()
    try:
        existing = conn.execute(
            "SELECT id, reasons, notes_history, report_count, status FROM Reported_MCQs WHERE question_key=?",
            (qkey,),
        ).fetchone()
        if existing:
            prev_reasons = [x.strip() for x in (existing["reasons"] or "").split(",") if x.strip()]
            for r in clean_reasons:
                if r not in prev_reasons:
                    prev_reasons.append(r)
            merged_reasons = ", ".join(prev_reasons)

            prev_notes = [x.strip() for x in (existing["notes_history"] or "").split(" | ") if x.strip()]
            if clean_note and clean_note not in prev_notes:
                prev_notes.append(clean_note)
            merged_notes = " | ".join(prev_notes)

            new_cnt = int(existing["report_count"] or 1) + 1
            new_status = "open" if existing["status"] == "resolved" else existing["status"]
            conn.execute(
                """
                UPDATE Reported_MCQs
                SET reasons=?, notes_history=?, report_count=?, status=?,
                    question_text=?, option_a=?, option_b=?, option_c=?, option_d=?,
                    correct_answer=?, explanation=?, updated_at=CURRENT_TIMESTAMP
                WHERE id=?
                """,
                (
                    merged_reasons, merged_notes, new_cnt, new_status,
                    qtxt, oa, ob, oc, od, ans, exp, existing["id"]
                ),
            )
            conn.commit()
            return "updated", new_cnt
        else:
            conn.execute(
                """
                INSERT INTO Reported_MCQs (
                    question_key, question_id, subsubcat_id, subject_name, topic_name,
                    question_text, option_a, option_b, option_c, option_d,
                    correct_answer, explanation, reasons, notes_history, report_count, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'open')
                """,
                (
                    qkey, qid, ssid, subj, topic,
                    qtxt, oa, ob, oc, od, ans, exp,
                    ", ".join(clean_reasons), clean_note
                ),
            )
            conn.commit()
            return "created", 1
    finally:
        conn.close()




def _ensure_custom_test_table(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS Custom_Test_Runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subjects_summary TEXT DEFAULT '',
            topics_count INTEGER DEFAULT 0,
            requested_count INTEGER DEFAULT 20,
            actual_count INTEGER DEFAULT 0,
            correct_count INTEGER DEFAULT 0,
            wrong_count INTEGER DEFAULT 0,
            skipped_count INTEGER DEFAULT 0,
            neg_marking INTEGER DEFAULT 0,
            score REAL DEFAULT 0.0,
            max_marks REAL DEFAULT 0.0,
            accuracy_pct REAL DEFAULT 0.0,
            time_used INTEGER DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.commit()


def _get_user_conn_safe():
    os.makedirs(os.path.dirname(USER_DB_PATH), exist_ok=True)
    conn = sqlite3.connect(USER_DB_PATH)
    conn.row_factory = sqlite3.Row
    _ensure_custom_test_table(conn)
    return conn


def save_custom_test_run(
    subjects_summary,
    topics_count,
    requested_count,
    actual_count,
    correct_count,
    wrong_count,
    skipped_count,
    neg_marking,
    score,
    max_marks,
    time_used,
):
    acc = (correct_count / (correct_count + wrong_count) * 100.0) if (correct_count + wrong_count) > 0 else 0.0
    conn = _get_user_conn_safe()
    try:
        conn.execute(
            """
            INSERT INTO Custom_Test_Runs (
                subjects_summary, topics_count, requested_count, actual_count,
                correct_count, wrong_count, skipped_count, neg_marking,
                score, max_marks, accuracy_pct, time_used
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(subjects_summary or ""),
                int(topics_count or 0),
                int(requested_count or 0),
                int(actual_count or 0),
                int(correct_count or 0),
                int(wrong_count or 0),
                int(skipped_count or 0),
                1 if neg_marking else 0,
                float(score),
                float(max_marks),
                float(acc),
                int(time_used or 0),
            ),
        )
        conn.commit()
    finally:
        conn.close()


class _ChipBtn(Button):
    """Lightweight rounded selectable button for TestYourselfScreen (Light & Dark safe)."""

    def __init__(self, bg_rgba, fg_rgba, radius=dp(12), **kwargs):
        super().__init__(**kwargs)
        self.background_normal = ""
        self.background_down = ""
        self.background_color = (0, 0, 0, 0)
        self.color = fg_rgba
        self.font_name = kwargs.get("font_name", ui_kit.FONT_BOLD)
        self.halign = kwargs.get("halign", "center")
        self.valign = "middle"
        self._radius = radius
        with self.canvas.before:
            self._bg_col = Color(*bg_rgba)
            self._bg_rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[self._radius])
        self.bind(pos=self._sync, size=self._sync)

    def _sync(self, *args):
        self._bg_rect.pos = self.pos
        self._bg_rect.size = self.size
        self.text_size = (max(self.width - dp(16), dp(20)), self.height)

    def set_bg(self, bg_rgba):
        self.set_style(bg_rgba, self.color)

    def set_style(self, bg_rgba, fg_rgba=None):
        self._bg_col.rgba = bg_rgba
        if fg_rgba is not None:
            self.color = fg_rgba


class TestYourselfScreen(Screen):
    """Modern ui_kit Custom Mixed Mock Test Builder, Runner & Stats."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.selected_cat_ids = set()
        self.selected_topic_ids = set()
        self.target_q_count = 40
        self.neg_on = True
        self.mode = "builder"  # "builder" | "running" | "summary" | "stats"

        # Active test state
        self.test_questions = []
        self.test_index = 0
        self.test_answered = False
        self.test_correct = 0
        self.test_wrong = 0
        self.test_skipped = 0
        self.test_requested = 40
        self.test_subjects_label = ""
        self.test_elapsed_sec = 0
        self.test_timer_ev = None

        root = BoxLayout(
            orientation="vertical",
            padding=[ui_kit.METRICS["pad_screen"], dp(12), ui_kit.METRICS["pad_screen"], dp(14)],
            spacing=dp(10),
        )
        self.card = root
        self.card.refresh = lambda *a: None

        # Top Bar
        top_bar = ui_kit.ElevatedCard(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(56),
            padding=[dp(10), dp(8), dp(10), dp(8)],
            spacing=dp(8),
            radius=dp(16),
        )
        self.back_btn = ui_kit.PillButton(
            text="< Back",
            size_hint_x=None,
            width=dp(92),
            height=dp(38),
        )
        self.back_btn.bind(on_release=self._on_back_press)

        self.hdr_lbl = Label(
            text="Test Yourself",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h2"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="right",
        )
        self.hdr_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))

        self.stats_nav_btn = ui_kit.PillButton(
            text="Stats",
            size_hint_x=None,
            width=dp(108),
            height=dp(38),
        )
        self.stats_nav_btn.bind(on_release=self._toggle_stats_view)

        top_bar.add_widget(self.back_btn)
        top_bar.add_widget(self.hdr_lbl)
        top_bar.add_widget(self.stats_nav_btn)
        root.add_widget(top_bar)

        # Live Summary / Notice Strip
        self.notice_card = ui_kit.ElevatedCard(
            orientation="vertical",
            size_hint_y=None,
            height=dp(44),
            padding=[dp(12), dp(8), dp(12), dp(8)],
            radius=dp(12),
        )
        self.notice_lbl = Label(
            text="",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["blue"],
            halign="left",
            valign="middle",
        )
        self.notice_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        self.notice_card.add_widget(self.notice_lbl)
        root.add_widget(self.notice_card)

        # Scrollable Body
        self.body_scroll = ScrollView(size_hint=(1, 1), do_scroll_x=False, bar_width=dp(3))
        self.body_box = BoxLayout(
            orientation="vertical",
            spacing=dp(12),
            size_hint_y=None,
            padding=[0, dp(2), 0, dp(16)],
        )
        self.body_box.bind(minimum_height=self.body_box.setter("height"))
        self.body_scroll.add_widget(self.body_box)
        root.add_widget(self.body_scroll)

        self.add_widget(root)

    def _wrap_lbl(self, text, font_size=None, bold=False, color=None, markup=False):
        lbl = Label(
            text=text,
            markup=markup,
            font_name=ui_kit.FONT_BOLD if bold else ui_kit.FONT_REGULAR,
            font_size=font_size or ui_kit.METRICS["font_sub"],
            color=color or ui_kit.COLORS["text"],
            halign="left",
            valign="top",
            size_hint_y=None,
        )
        lbl.bind(
            width=lambda w, val: setattr(w, "text_size", (val, None)),
            texture_size=lambda w, val: setattr(w, "height", max(val[1] + dp(4), dp(22))),
        )
        return lbl

    def _on_back_press(self, instance):
        self._stop_test_timer()
        if self.mode in ("running", "summary", "stats"):
            self.mode = "builder"
            self._render_builder()
        else:
            go_back(self.manager, fallback="home")

    def _toggle_stats_view(self, instance):
        self._stop_test_timer()
        if self.mode == "stats":
            self.mode = "builder"
            self._render_builder()
        else:
            self.mode = "stats"
            self._render_stats()

    def _stop_test_timer(self):
        if self.test_timer_ev:
            self.test_timer_ev.cancel()
            self.test_timer_ev = None

    def _tick_test(self, dt):
        self.test_elapsed_sec += 1

    def on_pre_enter(self):
        sync_theme()
        self.hdr_lbl.color = ui_kit.COLORS["text"]
        if self.mode == "stats":
            self._render_stats()
        elif self.mode == "builder":
            self._render_builder()

    def _fetch_subjects_and_topics(self):
        conn = get_exam_conn()
        if not conn:
            return [], {}
        try:
            cats = [dict(r) for r in conn.execute("SELECT id, name FROM Categories ORDER BY id ASC").fetchall()]
            rows = conn.execute(
                """
                SELECT ss.id AS topic_id, ss.name AS topic_name,
                       sc.id AS subcat_id, sc.name AS subcat_name,
                       c.id AS cat_id, c.name AS cat_name,
                       COUNT(q.id) AS q_count
                FROM SubSubcategories ss
                JOIN Subcategories sc ON ss.subcat_id = sc.id
                JOIN Categories c ON sc.cat_id = c.id
                LEFT JOIN Questions q ON q.subsubcat_id = ss.id
                GROUP BY ss.id
                ORDER BY c.id ASC, sc.id ASC, ss.id ASC
                """
            ).fetchall()
            topics_by_cat = {}
            for r in rows:
                d = dict(r)
                topics_by_cat.setdefault(d["cat_id"], []).append(d)
            return cats, topics_by_cat
        finally:
            conn.close()

    def _available_question_count(self):
        if not self.selected_topic_ids:
            return 0
        conn = get_exam_conn()
        if not conn:
            return 0
        try:
            placeholders = ",".join("?" for _ in self.selected_topic_ids)
            row = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM Questions WHERE subsubcat_id IN ({placeholders})",
                tuple(self.selected_topic_ids),
            ).fetchone()
            return int(row["cnt"] if row else 0)
        finally:
            conn.close()

    def _render_builder(self):
        self._stop_test_timer()
        self.mode = "builder"
        self.hdr_lbl.text = "Test Yourself"
        self.stats_nav_btn.text = "Stats"
        self.body_box.clear_widgets()

        cats, topics_by_cat = self._fetch_subjects_and_topics()
        valid_cat_ids = {c["id"] for c in cats}
        self.selected_cat_ids = {cid for cid in self.selected_cat_ids if cid in valid_cat_ids}

        allowed_topic_ids = set()
        for cid in self.selected_cat_ids:
            for t in topics_by_cat.get(cid, []):
                allowed_topic_ids.add(t["topic_id"])
        self.selected_topic_ids = {tid for tid in self.selected_topic_ids if tid in allowed_topic_ids}

        avail_q = self._available_question_count()
        effective_q = min(self.target_q_count, avail_q) if avail_q > 0 else 0

        self.notice_lbl.color = ui_kit.COLORS["blue"]
        self.notice_lbl.text = (
            f"Subjects: {len(self.selected_cat_ids)}/{len(cats)}  •  "
            f"Topics: {len(self.selected_topic_ids)}  •  "
            f"Pool: {avail_q} Qs  •  Marks: {effective_q}"
        )

        # 1. Subject Selection Card
        sub_card = ui_kit.ElevatedCard(
            orientation="vertical",
            size_hint_y=None,
            padding=dp(14),
            spacing=dp(8),
            radius=dp(16),
        )
        sub_card.bind(minimum_height=sub_card.setter("height"))

        subj_hdr = BoxLayout(size_hint_y=None, height=dp(36), spacing=dp(8))
        s_t = Label(
            text="1. Select Subjects",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h3"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="middle",
        )
        s_t.bind(size=lambda w, s: setattr(w, "text_size", s))
        b_all = _ChipBtn(
            bg_rgba=ui_kit.COLORS["blue_soft"],
            fg_rgba=ui_kit.COLORS["blue_dark"],
            text="Toggle All",
            size_hint_x=None,
            width=dp(100),
            font_size=ui_kit.METRICS["font_tiny"],
        )
        b_all.bind(on_release=lambda x: self._select_all_subjects(cats))
        subj_hdr.add_widget(s_t)
        subj_hdr.add_widget(b_all)
        sub_card.add_widget(subj_hdr)

        for c in cats:
            cid = c["id"]
            is_sel = cid in self.selected_cat_ids
            btn = _ChipBtn(
                bg_rgba=ui_kit.COLORS["hero_bg"] if is_sel else ui_kit.COLORS["bg"],
                fg_rgba=ui_kit.COLORS["white"] if is_sel else ui_kit.COLORS["text"],
                text=f"{'[x] ' if is_sel else '[ ] '}{c['name']} ({len(topics_by_cat.get(cid, []))} topics)",
                size_hint_y=None,
                height=dp(42),
                font_size=ui_kit.METRICS["font_sub"],
                halign="left",
            )
            btn.bind(on_release=lambda inst, c_id=cid: self._toggle_subject(c_id))
            sub_card.add_widget(btn)
        self.body_box.add_widget(sub_card)

        # 2. Topic Selection Card
        top_card = ui_kit.ElevatedCard(
            orientation="vertical",
            size_hint_y=None,
            padding=dp(14),
            spacing=dp(8),
            radius=dp(16),
        )
        top_card.bind(minimum_height=top_card.setter("height"))

        t_hdr = Label(
            text="2. Select Topics",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h3"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(26),
        )
        t_hdr.bind(size=lambda w, s: setattr(w, "text_size", s))
        top_card.add_widget(t_hdr)

        if not self.selected_cat_ids:
            top_card.add_widget(
                self._wrap_lbl(
                    "Select at least one subject above to choose topics.",
                    font_size=ui_kit.METRICS["font_tiny"],
                    color=ui_kit.COLORS["subtext"],
                )
            )
        else:
            all_visible_tids = [
                t["topic_id"]
                for cid in sorted(self.selected_cat_ids)
                for t in topics_by_cat.get(cid, [])
            ]
            t_act_row = BoxLayout(size_hint_y=None, height=dp(34), spacing=dp(8))
            t_all_btn = _ChipBtn(
                bg_rgba=ui_kit.COLORS["lime_soft"],
                fg_rgba=ui_kit.COLORS["lime_dark"],
                text="Select All Topics",
                size_hint_y=None,
                height=dp(34),
                font_size=ui_kit.METRICS["font_tiny"],
            )
            t_all_btn.bind(on_release=lambda *_, tids=all_visible_tids: self._select_all_topics(tids))
            t_clr_btn = _ChipBtn(
                bg_rgba=ui_kit.COLORS["bg"],
                fg_rgba=ui_kit.COLORS["subtext"],
                text="Clear Topics",
                size_hint_y=None,
                height=dp(34),
                font_size=ui_kit.METRICS["font_tiny"],
            )
            t_clr_btn.bind(on_release=lambda *_: self._clear_all_topics())
            t_act_row.add_widget(t_all_btn)
            t_act_row.add_widget(t_clr_btn)
            top_card.add_widget(t_act_row)

            for cid in sorted(self.selected_cat_ids):
                for t in topics_by_cat.get(cid, []):
                    tid = t["topic_id"]
                    is_sel = tid in self.selected_topic_ids
                    tbtn = _ChipBtn(
                        bg_rgba=ui_kit.COLORS["lime"] if is_sel else ui_kit.COLORS["bg"],
                        fg_rgba=ui_kit.COLORS["hero_bg"] if is_sel else ui_kit.COLORS["text"],
                        text=f"{'[x] ' if is_sel else '[ ] '}[{t['cat_name']}] {t['topic_name']} ({t['q_count']} Qs)",
                        size_hint_y=None,
                        height=dp(42),
                        font_size=ui_kit.METRICS["font_tiny"],
                        halign="left",
                    )
                    tbtn.bind(on_release=lambda inst, t_id=tid: self._toggle_topic(t_id))
                    top_card.add_widget(tbtn)
        self.body_box.add_widget(top_card)

        # 3. Settings Card (Question Count + Negative Marking)
        cfg_card = ui_kit.ElevatedCard(
            orientation="vertical",
            size_hint_y=None,
            padding=dp(14),
            spacing=dp(10),
            radius=dp(16),
        )
        cfg_card.bind(minimum_height=cfg_card.setter("height"))

        c_hdr = Label(
            text=f"3. Questions (20–100): Target {self.target_q_count}",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h3"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(26),
        )
        c_hdr.bind(size=lambda w, s: setattr(w, "text_size", s))
        cfg_card.add_widget(c_hdr)

        cnt_row = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(6))
        for preset in (20, 40, 60, 80, 100):
            active = self.target_q_count == preset
            pb = _ChipBtn(
                bg_rgba=ui_kit.COLORS["hero_bg"] if active else ui_kit.COLORS["bg"],
                fg_rgba=ui_kit.COLORS["white"] if active else ui_kit.COLORS["text"],
                text=str(preset),
                font_size=ui_kit.METRICS["font_sub"],
            )
            pb.bind(on_release=lambda inst, val=preset: self._set_target_count(val))
            cnt_row.add_widget(pb)
        cfg_card.add_widget(cnt_row)

        step_row = BoxLayout(size_hint_y=None, height=dp(38), spacing=dp(8))
        b_minus = _ChipBtn(
            bg_rgba=ui_kit.COLORS["bg"],
            fg_rgba=ui_kit.COLORS["text"],
            text="-5 Questions",
            font_size=ui_kit.METRICS["font_tiny"],
        )
        b_plus = _ChipBtn(
            bg_rgba=ui_kit.COLORS["bg"],
            fg_rgba=ui_kit.COLORS["text"],
            text="+5 Questions",
            font_size=ui_kit.METRICS["font_tiny"],
        )
        b_minus.bind(on_release=lambda x: self._step_target_count(-5))
        b_plus.bind(on_release=lambda x: self._step_target_count(5))
        step_row.add_widget(b_minus)
        step_row.add_widget(b_plus)
        cfg_card.add_widget(step_row)

        neg_row = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(10))
        neg_lbl = Label(
            text="Negative Marking (-0.25)",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_sub"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="middle",
        )
        neg_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        neg_sw = ui_kit.ModernSwitch(size_hint=(None, None), size=(dp(56), dp(36)))
        neg_sw.active = bool(self.neg_on)
        neg_sw.bind(active=lambda inst, val: self._set_neg_option(val))
        neg_row.add_widget(neg_lbl)
        neg_row.add_widget(neg_sw)
        cfg_card.add_widget(neg_row)

        self.body_box.add_widget(cfg_card)

        # Start CTA
        start_btn = ui_kit.PillButton(
            text="Start Mixed Test",
            size_hint_y=None,
            height=dp(50),
        )
        start_btn.bind(on_release=self._start_custom_test)
        self.body_box.add_widget(start_btn)

    def _select_all_topics(self, topic_ids):
        self.selected_topic_ids = set(topic_ids)
        if hasattr(self, "_render_builder"):
            self._render_builder()

    def _clear_all_topics(self):
        self.selected_topic_ids = set()
        if hasattr(self, "_render_builder"):
            self._render_builder()

    def _select_all_subjects(self, cats):
        all_ids = {c["id"] for c in cats}
        if self.selected_cat_ids == all_ids:
            self.selected_cat_ids.clear()
            self.selected_topic_ids.clear()
        else:
            self.selected_cat_ids = set(all_ids)
        self._render_builder()

    def _toggle_subject(self, cid):
        if cid in self.selected_cat_ids:
            self.selected_cat_ids.remove(cid)
        else:
            self.selected_cat_ids.add(cid)
        self._render_builder()

    def _toggle_topic(self, tid):
        if tid in self.selected_topic_ids:
            self.selected_topic_ids.remove(tid)
        else:
            self.selected_topic_ids.add(tid)
        self._render_builder()

    def _set_target_count(self, val):
        self.target_q_count = max(20, min(100, int(val)))
        self._render_builder()

    def _step_target_count(self, delta):
        self.target_q_count = max(20, min(100, int(self.target_q_count) + int(delta)))
        self._render_builder()

    def _set_neg_option(self, val):
        self.neg_on = bool(val)

    def _start_custom_test(self, instance):
        import random

        if not self.selected_cat_ids:
            self.notice_lbl.color = ui_kit.COLORS["danger"]
            self.notice_lbl.text = "Select at least 1 subject first."
            return
        if not self.selected_topic_ids:
            self.notice_lbl.color = ui_kit.COLORS["danger"]
            self.notice_lbl.text = "Select at least 1 topic from your chosen subjects."
            return

        conn = get_exam_conn()
        if not conn:
            self.notice_lbl.color = ui_kit.COLORS["danger"]
            self.notice_lbl.text = "Could not open exam_bank.db."
            return
        try:
            placeholders = ",".join("?" for _ in self.selected_topic_ids)
            rows = conn.execute(
                f"""
                SELECT q.id, q.subsubcat_id, q.question_text, q.option_a, q.option_b,
                       q.option_c, q.option_d, q.correct_answer, q.explanation,
                       c.name AS cat_name
                FROM Questions q
                JOIN SubSubcategories ss ON q.subsubcat_id = ss.id
                JOIN Subcategories sc ON ss.subcat_id = sc.id
                JOIN Categories c ON sc.cat_id = c.id
                WHERE q.subsubcat_id IN ({placeholders})
                """,
                tuple(self.selected_topic_ids),
            ).fetchall()
            pool = [dict(r) for r in rows]
        finally:
            conn.close()

        if not pool:
            self.notice_lbl.color = ui_kit.COLORS["danger"]
            self.notice_lbl.text = "No MCQs found in the selected topics."
            return

        requested = max(20, min(100, int(self.target_q_count)))
        actual_limit = min(requested, len(pool))

        # Balanced round-robin sampling across all selected subjects, then full shuffle
        by_subj = {}
        for q in pool:
            by_subj.setdefault(q.get("cat_name") or "General", []).append(q)
        subj_keys = list(by_subj.keys())
        random.shuffle(subj_keys)
        for k in subj_keys:
            random.shuffle(by_subj[k])

        picked = []
        while len(picked) < actual_limit:
            added_any = False
            for k in subj_keys:
                if by_subj[k] and len(picked) < actual_limit:
                    picked.append(by_subj[k].pop())
                    added_any = True
            if not added_any:
                break

        random.shuffle(picked)
        self.test_questions = picked

        self.test_requested = requested
        self.test_index = 0
        self.test_answered = False
        self.test_correct = 0
        self.test_wrong = 0
        self.test_skipped = 0
        self.test_elapsed_sec = 0
        self.test_subjects_label = ", ".join(
            sorted({q.get("cat_name", "") for q in self.test_questions if q.get("cat_name")})
        )
        self.mode = "running"

        self.notice_lbl.color = ui_kit.COLORS["blue"]
        if actual_limit < requested:
            self.notice_lbl.text = f"Using {actual_limit} available MCQs (requested {requested})  •  Max Marks: {actual_limit}"
        else:
            self.notice_lbl.text = f"Mixed Test: {actual_limit} MCQs  •  Max Marks: {actual_limit}  •  Neg: {'ON' if self.neg_on else 'OFF'}"

        self._stop_test_timer()
        self.test_timer_ev = Clock.schedule_interval(self._tick_test, 1)
        self._render_test_question()

    def _render_test_question(self):
        self.body_box.clear_widgets()
        if hasattr(self, "body_scroll"):
            self.body_scroll.scroll_y = 1.0
            Clock.schedule_once(lambda *_: setattr(self.body_scroll, "scroll_y", 1.0), 0)
        total_q = len(self.test_questions)
        q = self.test_questions[self.test_index]
        self.test_answered = False
        self.hdr_lbl.text = f"Mixed Q {self.test_index + 1} / {total_q}"

        # Question Card
        q_card = ui_kit.ElevatedCard(
            orientation="vertical",
            size_hint_y=None,
            padding=dp(16),
            spacing=dp(6),
            radius=dp(16),
        )
        q_card.bind(minimum_height=q_card.setter("height"))
        q_card.add_widget(
            self._wrap_lbl(
                q.get("cat_name", "Mixed").upper(),
                font_size=ui_kit.METRICS["font_tiny"],
                bold=True,
                color=ui_kit.COLORS["blue"],
            )
        )
        q_card.add_widget(
            self._wrap_lbl(
                f"Q{self.test_index + 1}. {q['question_text']}",
                font_size=ui_kit.METRICS["font_h3"],
                bold=True,
                color=ui_kit.COLORS["text"],
            )
        )
        self.body_box.add_widget(q_card)

        exp_card = ui_kit.ElevatedCard(
            orientation="vertical",
            size_hint_y=None,
            padding=dp(12),
            radius=dp(14),
        )
        exp_card.bind(minimum_height=exp_card.setter("height"))
        exp_lbl = self._wrap_lbl("", font_size=ui_kit.METRICS["font_tiny"], color=ui_kit.COLORS["success"])
        exp_card.add_widget(exp_lbl)

        opt_btns = {}

        def _choose_opt(chosen_key):
            if self.test_answered:
                return
            self.test_answered = True
            correct = (q.get("correct_answer") or "").strip().upper()
            if chosen_key == correct:
                self.test_correct += 1
                opt_btns[chosen_key].set_style(ui_kit.COLORS["success"], ui_kit.COLORS["white"])
                exp_lbl.color = ui_kit.COLORS["success"]
                exp_lbl.text = f"Correct! {q.get('explanation') or ''}"
            else:
                self.test_wrong += 1
                try:
                    trigger_wrong_vibration()
                except Exception:
                    pass
                opt_btns[chosen_key].set_style(ui_kit.COLORS["danger"], ui_kit.COLORS["white"])
                if correct in opt_btns:
                    opt_btns[correct].set_style(ui_kit.COLORS["success"], ui_kit.COLORS["white"])
                pen_note = f" (-{NEG_MARK_PENALTY})" if self.neg_on else ""
                exp_lbl.color = ui_kit.COLORS["danger"]
                exp_lbl.text = f"Wrong{pen_note}. Answer: {correct}. {q.get('explanation') or ''}"

        for k, col_name in (("A", "option_a"), ("B", "option_b"), ("C", "option_c"), ("D", "option_d")):
            btn = _ChipBtn(
                bg_rgba=ui_kit.COLORS["card"],
                fg_rgba=ui_kit.COLORS["text"],
                text=f"{k}. {q.get(col_name, '')}",
                size_hint_y=None,
                height=dp(52),
                font_size=ui_kit.METRICS["font_sub"],
                halign="left",
                radius=dp(14),
            )
            btn.bind(on_release=lambda inst, key=k: _choose_opt(key))
            opt_btns[k] = btn
            self.body_box.add_widget(btn)

        self.body_box.add_widget(exp_card)

        nav_row = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(10))
        b_skip = _ChipBtn(
            bg_rgba=ui_kit.COLORS["muted"],
            fg_rgba=ui_kit.COLORS["white"],
            text="Skip",
            size_hint_x=0.38,
            font_size=ui_kit.METRICS["font_sub"],
        )
        is_last = self.test_index >= total_q - 1
        b_next = ui_kit.PillButton(
            text="Finish Test" if is_last else "Next >",
            size_hint_x=0.62,
            height=dp(46),
        )
        b_skip.bind(on_release=lambda x: self._advance_test(skipped=True))
        b_next.bind(on_release=lambda x: self._advance_test(skipped=False))
        nav_row.add_widget(b_skip)
        nav_row.add_widget(b_next)
        self.body_box.add_widget(nav_row)

    def _advance_test(self, skipped=False):
        if skipped and not self.test_answered:
            self.test_skipped += 1
        if self.test_index + 1 < len(self.test_questions):
            self.test_index += 1
            self._render_test_question()
        else:
            self._finish_custom_test()

    def _finish_custom_test(self):
        self._stop_test_timer()
        self.mode = "summary"
        actual_q = len(self.test_questions)
        penalty = (self.test_wrong * NEG_MARK_PENALTY) if self.neg_on else 0.0
        final_score = float(self.test_correct) - float(penalty)
        max_marks = float(actual_q)

        save_custom_test_run(
            subjects_summary=self.test_subjects_label,
            topics_count=len(self.selected_topic_ids),
            requested_count=self.test_requested,
            actual_count=actual_q,
            correct_count=self.test_correct,
            wrong_count=self.test_wrong,
            skipped_count=self.test_skipped,
            neg_marking=self.neg_on,
            score=final_score,
            max_marks=max_marks,
            time_used=self.test_elapsed_sec,
        )

        self.hdr_lbl.text = "Test Completed"
        self.body_box.clear_widgets()

        mins, secs = divmod(self.test_elapsed_sec, 60)
        sum_card = ui_kit.ElevatedCard(
            orientation="vertical",
            size_hint_y=None,
            padding=dp(18),
            spacing=dp(8),
            radius=dp(16),
        )
        sum_card.bind(minimum_height=sum_card.setter("height"))
        sum_card.add_widget(
            self._wrap_lbl(
                f"Score: {final_score:.2f} / {max_marks:.0f}",
                font_size=ui_kit.METRICS["font_h1"],
                bold=True,
                color=ui_kit.COLORS["blue"],
            )
        )
        sum_card.add_widget(
            self._wrap_lbl(
                f"Right: {self.test_correct}  •  Wrong: {self.test_wrong}  •  Skipped: {self.test_skipped}\n"
                f"Negative Marking: {'ON (-0.25)' if self.neg_on else 'OFF'}  •  Time: {mins:02d}:{secs:02d}\n"
                f"Subjects: {self.test_subjects_label or '-'}",
                font_size=ui_kit.METRICS["font_sub"],
                color=ui_kit.COLORS["text"],
            )
        )
        self.body_box.add_widget(sum_card)

        b_stats = _ChipBtn(
            bg_rgba=ui_kit.COLORS["hero_bg"],
            fg_rgba=ui_kit.COLORS["white"],
            text="View Custom Stats",
            size_hint_y=None,
            height=dp(48),
            font_size=ui_kit.METRICS["font_sub"],
        )
        b_again = ui_kit.PillButton(
            text="Build Another Test",
            size_hint_y=None,
            height=dp(48),
        )
        b_stats.bind(on_release=lambda x: self._render_stats())
        b_again.bind(on_release=lambda x: self._render_builder())
        self.body_box.add_widget(b_stats)
        self.body_box.add_widget(b_again)

    def _render_stats(self):
        self.mode = "stats"
        self.hdr_lbl.text = "Custom Stats"
        self.stats_nav_btn.text = "Builder"
        self.body_box.clear_widgets()

        conn = _get_user_conn_safe()
        try:
            agg = conn.execute(
                """
                SELECT COUNT(*) AS runs,
                       COALESCE(AVG(accuracy_pct), 0.0) AS avg_acc,
                       COALESCE(MAX(score), 0.0) AS best_score
                FROM Custom_Test_Runs
                """
            ).fetchone()
            recent = conn.execute(
                "SELECT * FROM Custom_Test_Runs ORDER BY id DESC LIMIT 20"
            ).fetchall()
        finally:
            conn.close()

        runs_cnt = int(agg["runs"] if agg else 0)
        avg_acc = float(agg["avg_acc"] if agg else 0.0)
        best_sc = float(agg["best_score"] if agg else 0.0)

        self.notice_lbl.color = ui_kit.COLORS["blue"]
        self.notice_lbl.text = (
            f"Runs: {runs_cnt}  •  Avg Accuracy: {avg_acc:.1f}%  •  Best Score: {best_sc:.2f}"
        )

        if not recent:
            empty = ui_kit.ElevatedCard(
                orientation="vertical",
                size_hint_y=None,
                height=dp(96),
                padding=dp(16),
                radius=dp(16),
            )
            empty.add_widget(
                self._wrap_lbl(
                    "No custom tests recorded yet. Build one to see your stats here.",
                    font_size=ui_kit.METRICS["font_sub"],
                    color=ui_kit.COLORS["subtext"],
                )
            )
            self.body_box.add_widget(empty)
            return

        for r in recent:
            neg_str = "Neg ON" if r["neg_marking"] else "Neg OFF"
            rcard = ui_kit.ElevatedCard(
                orientation="vertical",
                size_hint_y=None,
                padding=dp(14),
                spacing=dp(4),
                radius=dp(16),
            )
            rcard.bind(minimum_height=rcard.setter("height"))
            rcard.add_widget(
                self._wrap_lbl(
                    f"Score {r['score']:.2f} / {r['max_marks']:.0f}  ({r['accuracy_pct']:.1f}%)  •  {neg_str}",
                    font_size=ui_kit.METRICS["font_h3"],
                    bold=True,
                    color=ui_kit.COLORS["text"],
                )
            )
            rcard.add_widget(
                self._wrap_lbl(
                    f"Right {r['correct_count']}  •  Wrong {r['wrong_count']}  •  Skip {r['skipped_count']}  •  {r['created_at']}\n"
                    f"Subjects: {r['subjects_summary'] or '-'}",
                    font_size=ui_kit.METRICS["font_tiny"],
                    color=ui_kit.COLORS["subtext"],
                )
            )
            self.body_box.add_widget(rcard)

# --- SCREEN 3: QUIZ ENGINE (TIMER + NEGATIVE MARKING + STRICT ASC ORDER) ---
class QuizScreen(Screen):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.questions = []
        self.index = 0
        self.session_log = []  # Stores full review data
        self.topic_name = ""
        self.subject_name = "General"
        self.questions_data = []
        self.ssid = 0
        self.back_screen = "home"
        self.timer_ev = None
        self.remaining_sec = 0
        self.total_sec = 0
        self.neg_marking = False
        self.answered_current = False

        root = BoxLayout(
            orientation="vertical",
            padding=[ui_kit.METRICS["pad_screen"], dp(12), ui_kit.METRICS["pad_screen"], dp(14)],
            spacing=dp(10),
        )
        # Keep self.card compatible with on_pre_enter()
        self.card = root
        self.card.refresh = lambda *a: None

        # 1. TOP BAR: Quit | Timer Pill | Neg Marking Switch (set at start)
        top_card = ui_kit.ElevatedCard(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(54),
            padding=[dp(10), dp(6), dp(10), dp(6)],
            spacing=dp(8),
            radius=dp(16),
        )
        self.b_quit = _ChipBtn(
            bg_rgba=ui_kit.COLORS.get("danger_soft", (0.98, 0.88, 0.88, 1)),
            fg_rgba=ui_kit.COLORS["danger"],
            text="Quit",
            size_hint_x=None,
            width=dp(72),
            font_size=ui_kit.METRICS["font_sub"],
            radius=dp(12),
        )
        self.b_quit.bind(on_release=self.quit_quiz)
        b_quit = self.b_quit

        self.timer_lbl = Label(
            text="00:00",
            font_name=ui_kit.FONT_BOLD,
            font_size=sp(17),
            color=ui_kit.COLORS["danger"],
            size_hint_x=0.34,
            halign="center",
            valign="middle",
        )
        self.timer_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))

        neg_box = BoxLayout(size_hint_x=0.46, spacing=dp(4))
        self.neg_lbl = Label(
            text="-0.25 Neg",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["text"],
            halign="right",
            valign="middle",
        )
        self.neg_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        self.neg_switch = ui_kit.ModernSwitch(active=False, size_hint=(None, None), size=(dp(52), dp(36)))
        self.neg_switch.bind(active=self._toggle_neg)
        neg_box.add_widget(self.neg_lbl)
        neg_box.add_widget(self.neg_switch)

        top_card.add_widget(b_quit)
        top_card.add_widget(self.timer_lbl)
        top_card.add_widget(neg_box)
        root.add_widget(top_card)

        # 2. QUIZ STATUS BAR (Topic + Completed Counter + Report MCQ + Progress Bar)
        status_box = BoxLayout(orientation="vertical", size_hint_y=None, height=dp(44), spacing=dp(6))
        prog_row = BoxLayout(size_hint_y=None, height=dp(30), spacing=dp(8))
        self.progress_lbl = Label(
            text="Q 1 / 1",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_sub"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="right",
        )
        self.progress_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))

        self.report_btn = _ChipBtn(
            bg_rgba=ui_kit.COLORS.get("danger_soft", (0.98, 0.88, 0.88, 1)),
            fg_rgba=ui_kit.COLORS["danger"],
            text="Report",
            size_hint_x=None,
            width=dp(100),
            height=dp(30),
            font_size=ui_kit.METRICS["font_tiny"],
            radius=dp(10),
        )
        self.report_btn.bind(on_release=self.open_report_popup)
        prog_row.add_widget(self.progress_lbl)
        prog_row.add_widget(self.report_btn)

        self.progress_bar = ui_kit.ThinProgressBar(value=0, fill_color=ui_kit.COLORS["lime"])
        status_box.add_widget(prog_row)
        status_box.add_widget(self.progress_bar)
        root.add_widget(status_box)

        # 3. SCROLLABLE QUESTION CARD + OPTIONS + EXPLANATION
        scroll = ScrollView(do_scroll_x=False, bar_width=dp(3))
        body = BoxLayout(orientation="vertical", spacing=dp(10), size_hint_y=None, padding=[0, dp(2), 0, dp(8)])
        body.bind(minimum_height=body.setter("height"))

        q_card = ui_kit.ElevatedCard(
            orientation="vertical",
            padding=dp(16),
            size_hint_y=None,
        )
        q_card.bind(minimum_height=q_card.setter("height"))
        self.q_lbl = Label(
            text="",
            font_name=ui_kit.FONT_BOLD,
            font_size=sp(16),
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="top",
            size_hint_y=None,
            height=dp(44),
        )
        self.q_lbl.bind(
            width=lambda w, val: setattr(w, "text_size", (val, None)),
            texture_size=lambda w, val: setattr(w, "height", max(val[1] + dp(8), dp(40))),
        )
        q_card.add_widget(self.q_lbl)
        body.add_widget(q_card)

        self.opt_btns = {}
        for key in ("A", "B", "C", "D"):
            b = _ChipBtn(
                bg_rgba=ui_kit.COLORS["card"],
                fg_rgba=ui_kit.COLORS["text"],
                text="",
                size_hint_y=None,
                height=dp(56),
                font_size=ui_kit.METRICS["font_sub"],
                radius=dp(14),
            )
            b.halign = "left"
            b.valign = "middle"
            b.padding = (dp(14), dp(8))
            b.bind(size=lambda w, s: setattr(w, "text_size", (max(s[0] - dp(28), dp(80)), None)))
            b.bind(on_release=lambda x, k=key: self.select_option(k))
            self.opt_btns[key] = b
            body.add_widget(b)

        self.exp_lbl = Label(
            text="",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_sub"],
            color=ui_kit.COLORS["success"],
            halign="left",
            valign="top",
            size_hint_y=None,
            height=0,
        )
        self.exp_lbl.bind(
            width=lambda w, val: setattr(w, "text_size", (val, None)),
            texture_size=lambda w, val: setattr(w, "height", 0 if not w.text else max(val[1] + dp(8), dp(24))),
            text=lambda w, val: setattr(w, "height", 0 if not val else max(w.texture_size[1] + dp(8), dp(24))),
        )
        body.add_widget(self.exp_lbl)

        scroll.add_widget(body)
        root.add_widget(scroll)

        # 4. BOTTOM CONTROLS: Skip | Next / Finish
        bot = BoxLayout(
            size_hint_y=None,
            height=dp(58),
            padding=[0, dp(2), 0, dp(8)],
            spacing=dp(10),
        )
        self.skip_btn = _ChipBtn(
            bg_rgba=ui_kit.COLORS["card"],
            fg_rgba=ui_kit.COLORS["text"],
            text="Skip",
            size_hint_x=0.34,
            font_size=ui_kit.METRICS["font_sub"],
            radius=dp(16),
        )
        self.skip_btn.bind(on_release=self.skip_question)
        self.next_btn = ui_kit.PillButton(
            text="Next >",
            size_hint_x=0.66,
            height=dp(48),
        )
        self.next_btn.bind(on_release=self.next_question)
        bot.add_widget(self.skip_btn)
        bot.add_widget(self.next_btn)
        root.add_widget(bot)

        self.add_widget(root)

    def open_report_popup(self, instance=None):
        if not self.questions or self.index >= len(self.questions):
            return
        sync_theme()
        q = self.questions[self.index]
        Popup = ui_kit.SafePopup

        card = ui_kit.ElevatedCard(
            orientation="vertical",
            padding=dp(16),
            spacing=dp(10),
            radius=dp(18),
        )
        qid_disp = q.get("id") if q.get("id") is not None else "N/A"
        hdr = Label(
            text=f"Report MCQ (ID: {qid_disp})",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h2"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(26),
        )
        hdr.bind(size=lambda w, s: setattr(w, "text_size", s))

        sub = Label(
            text="Select one or more reasons:",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(18),
        )
        sub.bind(size=lambda w, s: setattr(w, "text_size", s))
        card.add_widget(hdr)
        card.add_widget(sub)

        selected_reasons = set()
        reason_grid = BoxLayout(orientation="vertical", spacing=dp(6), size_hint_y=None, height=dp(146))
        row1 = BoxLayout(spacing=dp(6), size_hint_y=None, height=dp(44))
        row2 = BoxLayout(spacing=dp(6), size_hint_y=None, height=dp(44))
        row3 = BoxLayout(spacing=dp(6), size_hint_y=None, height=dp(44))

        def _toggle_reason(rname, chip):
            if rname in selected_reasons:
                selected_reasons.remove(rname)
                chip.set_style(ui_kit.COLORS["bg"], ui_kit.COLORS["text"])
            else:
                selected_reasons.add(rname)
                chip.set_style(ui_kit.COLORS["blue_soft"], ui_kit.COLORS["blue_dark"])

        for idx, rname in enumerate(REPORT_REASONS):
            chip = _ChipBtn(
                bg_rgba=ui_kit.COLORS["bg"],
                fg_rgba=ui_kit.COLORS["text"],
                text=rname,
                font_size=ui_kit.METRICS["font_tiny"],
                radius=dp(12),
            )
            chip.bind(on_release=lambda inst, name=rname: _toggle_reason(name, inst))
            if idx < 2:
                row1.add_widget(chip)
            elif idx < 4:
                row2.add_widget(chip)
            else:
                row3.add_widget(chip)

        reason_grid.add_widget(row1)
        reason_grid.add_widget(row2)
        reason_grid.add_widget(row3)
        card.add_widget(reason_grid)

        wc_lbl = Label(
            text="Custom error note (max 20 words): 0 / 20 words",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(20),
        )
        wc_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        card.add_widget(wc_lbl)

        note_in = TextInput(
            hint_text="Optional extra detail (up to 20 words)...",
            multiline=True,
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_sub"],
            background_normal="",
            background_active="",
            background_color=ui_kit.COLORS["bg"],
            foreground_color=ui_kit.COLORS["text"],
            hint_text_color=ui_kit.COLORS["subtext"],
            cursor_color=ui_kit.COLORS["blue"],
            padding=[dp(10), dp(8), dp(10), dp(8)],
            size_hint_y=None,
            height=dp(68),
        )

        def _on_note_text(inst, val):
            words = val.split()
            if len(words) > 20:
                clipped = " ".join(words[:20])
                if val.endswith(" "):
                    clipped += " "
                inst.text = clipped
                words = inst.text.split()
            wc_lbl.text = f"Custom error note (max 20 words): {len(words)} / 20 words"

        note_in.bind(text=_on_note_text)
        card.add_widget(note_in)

        status_lbl = Label(
            text="",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["danger"],
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(20),
        )
        status_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        card.add_widget(status_lbl)

        btn_row = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(8))
        cancel_btn = _ChipBtn(
            bg_rgba=ui_kit.COLORS["bg"],
            fg_rgba=ui_kit.COLORS["text"],
            text="Cancel",
            size_hint_x=0.38,
            font_size=ui_kit.METRICS["font_sub"],
            radius=dp(14),
        )
        submit_btn = ui_kit.PillButton(
            text="Submit Report",
            size_hint_x=0.62,
            height=dp(44),
        )
        btn_row.add_widget(cancel_btn)
        btn_row.add_widget(submit_btn)
        card.add_widget(btn_row)

        pop = Popup(
            title="",
            separator_height=0,
            background="",
            background_color=(0, 0, 0, 0),
            content=card,
            size_hint=(0.92, None),
            height=dp(430),
            auto_dismiss=True,
        )
        cancel_btn.bind(on_release=pop.dismiss)

        def _do_submit(btn_inst):
            chosen = [r for r in REPORT_REASONS if r in selected_reasons]
            note_val = note_in.text.strip()
            if not chosen and not note_val:
                status_lbl.text = "Select a reason or type a short note (<=20 words)."
                return
            if _count_words(note_val) > 20:
                status_lbl.text = "Note must be 20 words or fewer."
                return
            mode, cnt = save_reported_mcq(q, chosen, note_val)
            sync_reported_mcq_async(q, chosen, note_val)
            if hasattr(self, "report_btn"):
                self.report_btn.text = f"Reported ({cnt})"
                if hasattr(self.report_btn, "set_bg"):
                    self.report_btn.set_style(ui_kit.COLORS["blue_soft"], ui_kit.COLORS["blue_dark"])
                elif hasattr(self.report_btn, "set_style"):
                    self.report_btn.set_style(ui_kit.COLORS["blue_soft"], ui_kit.COLORS["blue_dark"])
            pop.dismiss()
            if hasattr(self, "exp_lbl"):
                tag = "Updated existing report" if mode == "updated" else "Report saved"
                self.exp_lbl.text = f"{tag} for Q ID {qid_disp} (Total reports on this MCQ: {cnt})."

        submit_btn.bind(on_release=_do_submit)
        pop.open()

    def _toggle_neg(self, inst, val):
        self.neg_marking = bool(val)

    def prepare_topic_quiz(self, ssid, topic_name, subject_name, back_screen="home", is_daily=False):
        self.ssid = ssid
        self.topic_name = topic_name
        self.subject_name = subject_name
        self.back_screen = back_screen
        if not is_daily and ssid:
            try:
                set_app_setting(
                    "last_quiz_json",
                    json.dumps({"ssid": int(ssid), "topic": str(topic_name or ""), "subject": str(subject_name or "")}),
                )
            except Exception:
                pass

        conn = get_exam_conn()
        if not conn:
            self.questions = []
            return
        try:
            # STRICT ASCENDING ORDER (1 -> Last)
            rows = conn.execute(
                "SELECT id, subsubcat_id, question_text, option_a, option_b, option_c, option_d, correct_answer, explanation "
                "FROM Questions WHERE subsubcat_id=? ORDER BY id ASC",
                (ssid,),
            ).fetchall()
            self.questions = [dict(r, subject_name=subject_name, topic_name=topic_name) for r in rows]
        finally:
            conn.close()
        self._start_session()

    def prepare_mistakes_quiz(self, mistake_rows, title="My Mistakes"):
        self.ssid = 0
        self.topic_name = title
        self.subject_name = "Revision"
        self.back_screen = "mistakes"
        self.questions = mistake_rows
        self._start_session()

    def _start_session(self):
        self.index = 0
        self.session_log = []
        self.neg_marking = False
        if hasattr(self, "neg_switch"):
            self.neg_switch.disabled = False
            self.neg_switch.active = False
        self.total_sec = max(len(self.questions) * SECONDS_PER_QUESTION, 60)
        self.remaining_sec = self.total_sec
        self._stop_timer()
        if self.questions:
            self.timer_ev = Clock.schedule_interval(self._tick, 1)
            self._render_question()
        else:
            self.q_lbl.text = "No questions available in this quiz yet."
            for b in self.opt_btns.values():
                b.text = "-"
                b.disabled = True

    def on_pre_enter(self):
        sync_theme()
        self.card.refresh()
        self.q_lbl.color = ui_kit.COLORS["text"]
        self.neg_lbl.color = ui_kit.COLORS["text"]
        self.progress_lbl.color = ui_kit.COLORS["subtext"]
        if hasattr(self, "b_quit"):
            self.b_quit.set_style(ui_kit.COLORS.get("danger_soft", (0.98, 0.88, 0.88, 1)), ui_kit.COLORS["danger"])
        if hasattr(self, "skip_btn"):
            self.skip_btn.set_style(ui_kit.COLORS["card"], ui_kit.COLORS["text"])

    def _stop_timer(self):
        if self.timer_ev:
            self.timer_ev.cancel()
            self.timer_ev = None

    def _tick(self, dt):
        self.remaining_sec -= 1
        mins, secs = divmod(max(self.remaining_sec, 0), 60)
        self.timer_lbl.text = f"{mins:02d}:{secs:02d}"
        if self.remaining_sec <= 0:
            self._finish_quiz()

    def _render_question(self):
        self.answered_current = False
        self._q_start_rem = max(self.remaining_sec, 0)
        q = self.questions[self.index]
        total_q = max(len(self.questions), 1)
        self.progress_lbl.text = f"{self.topic_name}  •  Q {self.index + 1} / {total_q}"
        if hasattr(self, "progress_bar"):
            self.progress_bar.value = ((self.index + 1) / total_q) * 100.0
        if hasattr(self, "neg_switch"):
            self.neg_switch.disabled = self.index > 0
        if hasattr(self, "report_btn"):
            rep_cnt = get_reported_mcq_count(q)
            if rep_cnt > 0:
                self.report_btn.text = f"Reported ({rep_cnt})"
                self.report_btn.set_bg((0.35, 0.45, 0.55, 1))
            else:
                self.report_btn.text = "Report"
                self.report_btn.set_style(ui_kit.COLORS.get("danger_soft", (0.98, 0.88, 0.88, 1)), ui_kit.COLORS["danger"])
        self.q_lbl.text = f"Q{self.index + 1}. {q['question_text']}"
        self.exp_lbl.text = ""

        opts = {"A": q["option_a"], "B": q["option_b"], "C": q["option_c"], "D": q["option_d"]}
        for k, btn in self.opt_btns.items():
            btn.text = f"{k}. {opts[k]}"
            btn.disabled = False
            btn.set_style(ui_kit.COLORS["card"], ui_kit.COLORS["text"])

        self.next_btn.text = "Finish Quiz" if self.index == len(self.questions) - 1 else "Next >"

    def select_option(self, chosen):
        if self.answered_current or not self.questions:
            return
        self.answered_current = True
        q = self.questions[self.index]
        correct = q["correct_answer"].strip().upper()
        is_correct = chosen == correct
        if hasattr(self, "neg_switch"):
            self.neg_switch.disabled = True
        if not is_correct:
            trigger_wrong_vibration()

        for k, btn in self.opt_btns.items():
            btn.disabled = True
            if k == correct:
                btn.set_style(ui_kit.COLORS["success"], ui_kit.COLORS["white"])  # Green
            elif k == chosen and not is_correct:
                btn.set_style(ui_kit.COLORS["danger"], ui_kit.COLORS["white"])  # Red
            else:
                btn.set_style(ui_kit.COLORS["bg"], ui_kit.COLORS["subtext"])

        if q.get("explanation"):
            self.exp_lbl.text = f"Explanation: {q['explanation']}"

        subj = q.get("subject_name") or self.subject_name
        tname = q.get("topic_name") or self.topic_name
        q_elapsed = max(getattr(self, "_q_start_rem", self.remaining_sec) - max(self.remaining_sec, 0), 0.0)
        record_answer_stats(subj, tname, q["subsubcat_id"], q["id"], chosen, is_correct, elapsed_sec=q_elapsed)

        self.session_log.append({
            "question": q,
            "chosen": chosen,
            "correct": correct,
            "status": "right" if is_correct else "wrong",
        })

    def skip_question(self, instance):
        if not self.questions:
            return
        if not self.answered_current:
            q = self.questions[self.index]
            subj = q.get("subject_name") or self.subject_name
            q_elapsed = max(getattr(self, "_q_start_rem", self.remaining_sec) - max(self.remaining_sec, 0), 0.0)
            record_skip_stats(subj, elapsed_sec=q_elapsed)
            self.session_log.append({
                "question": q,
                "chosen": None,
                "correct": q["correct_answer"].strip().upper(),
                "status": "unattempted",
            })
        self._advance()

    def next_question(self, instance):
        if not self.questions:
            self.quit_quiz(None)
            return
        if not self.answered_current:
            self.skip_question(None)
            return
        self._advance()

    def _advance(self):
        if self.index + 1 < len(self.questions):
            self.index += 1
            self._render_question()
        else:
            self._finish_quiz()

    def _finish_quiz(self):
        self._stop_timer()
        # Log any remaining unanswered questions if timer ran out
        logged_ids = {item["question"]["id"] for item in self.session_log}
        for q in self.questions:
            if q["id"] not in logged_ids:
                self.session_log.append({
                    "question": q,
                    "chosen": None,
                    "correct": q["correct_answer"].strip().upper(),
                    "status": "unattempted",
                })

        time_used = self.total_sec - max(self.remaining_sec, 0)
        res_scr = self.manager.get_screen("result")
        res_scr.show_results(
            topic_name=self.topic_name,
            session_log=self.session_log,
            neg_marking=self.neg_marking,
            time_used=time_used,
            subject_name=self.subject_name,
            questions_data=self.questions,
            ssid=self.ssid,
        )
        goto(self.manager, "result", "left")

    def quit_quiz(self, instance):
        self._stop_timer()
        go_back(self.manager, fallback=self.back_screen)


QUIZ_RATING_TAGS = [
    "Exam-Level",
    "Too Easy",
    "Too Tough",
    "Good Explanation",
]


def _ensure_quiz_ratings_table(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS Quiz_Ratings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            quiz_key TEXT UNIQUE NOT NULL,
            ssid INTEGER DEFAULT 0,
            subject_name TEXT DEFAULT '',
            topic_name TEXT DEFAULT '',
            stars INTEGER NOT NULL,
            tags TEXT DEFAULT '',
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.commit()


def _ensure_offline_sync_tables(conn):
    _ensure_quiz_ratings_table(conn)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(Quiz_Ratings)").fetchall()]
    if "synced" not in cols:
        conn.execute("ALTER TABLE Quiz_Ratings ADD COLUMN synced INTEGER NOT NULL DEFAULT 0")
    r_cols = [r[1] for r in conn.execute("PRAGMA table_info(Reported_MCQs)").fetchall()]
    if r_cols and "synced" not in r_cols:
        conn.execute("ALTER TABLE Reported_MCQs ADD COLUMN synced INTEGER NOT NULL DEFAULT 0")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS Pending_Scores (
            quiz_key TEXT PRIMARY KEY,
            score REAL NOT NULL,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )


def queue_pending_score(quiz_key, score):
    qkey = str(quiz_key or "").strip()
    if not qkey:
        return
    conn = _get_reports_conn()
    try:
        _ensure_offline_sync_tables(conn)
        conn.execute(
            "INSERT OR IGNORE INTO Pending_Scores (quiz_key, score, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP)",
            (qkey, round(float(score), 2)),
        )
        conn.commit()
    finally:
        conn.close()


def mark_rating_synced(topic_name):
    t_str = str(topic_name or "").strip()
    if not t_str:
        return
    conn = _get_reports_conn()
    try:
        _ensure_offline_sync_tables(conn)
        conn.execute("UPDATE Quiz_Ratings SET synced = 1 WHERE topic_name = ?", (t_str,))
        conn.commit()
    finally:
        conn.close()


def sync_reported_mcq_async(q, selected_reasons, note_text, report_url="https://Happysingh.pythonanywhere.com/api/report_mcq"):
    qkey = _question_dedup_key(q)
    prof = get_user_profile()
    uname = prof.get("username") or "unknown"
    dname = prof.get("display_name") or uname or "Student"
    reported_by = f"{dname} ({uname})" if uname != "unknown" else dname

    clean_reasons = [r.strip() for r in (selected_reasons or []) if r and r.strip()]
    clean_note = " ".join((note_text or "").strip().split())
    payload = json.dumps({
        "question_key": qkey,
        "question_id": int(q.get("id") or 0) if str(q.get("id", "")).strip().isdigit() else 0,
        "subject_name": str(q.get("subject_name") or ""),
        "topic_name": str(q.get("topic_name") or ""),
        "question_text": str(q.get("question_text") or ""),
        "correct_answer": str(q.get("correct_answer") or ""),
        "reasons": ", ".join(clean_reasons) or ("Other" if clean_note else "Wrong Answer"),
        "note": clean_note,
        "reported_by": reported_by,
    }).encode("utf-8")

    conn = _get_reports_conn()
    try:
        _ensure_offline_sync_tables(conn)
        conn.execute("UPDATE Reported_MCQs SET synced = 0 WHERE question_key = ?", (qkey,))
        conn.commit()
    finally:
        conn.close()

    def _worker():
        try:
            req = urllib.request.Request(
                report_url, data=payload, headers={"Content-Type": "application/json"}, method="POST"
            )
            with urllib.request.urlopen(req, timeout=20, context=_get_ssl_context()) as resp:
                if resp.status in (200, 201):
                    c2 = _get_reports_conn()
                    try:
                        c2.execute("UPDATE Reported_MCQs SET synced = 1 WHERE question_key = ?", (qkey,))
                        c2.commit()
                    finally:
                        c2.close()
        except Exception:
            pass

    threading.Thread(target=_worker, daemon=True).start()


def sync_pending_offline_data_async(score_url="https://Happysingh.pythonanywhere.com/api/score"):
    prof = get_user_profile()
    if not prof.get("device_id") or not prof.get("username"):
        return
    rate_url = score_url.replace("/api/score", "/api/rate_quiz")
    report_url = score_url.replace("/api/score", "/api/report_mcq")

    def _worker():
        conn = _get_reports_conn()
        try:
            _ensure_offline_sync_tables(conn)
            pending_scores = conn.execute("SELECT quiz_key, score FROM Pending_Scores").fetchall()
            pending_ratings = conn.execute(
                "SELECT quiz_key, topic_name, stars, tags FROM Quiz_Ratings WHERE synced = 0"
            ).fetchall()
            pending_reports = conn.execute(
                """
                SELECT question_key, question_id, subject_name, topic_name,
                       question_text, correct_answer, reasons, notes_history
                FROM Reported_MCQs WHERE synced = 0
                """
            ).fetchall()
        finally:
            conn.close()

        for qkey, sc in pending_scores:
            try:
                payload = json.dumps({
                    "device_id": prof["device_id"],
                    "username": prof["username"],
                    "display_name": prof.get("display_name") or prof["username"],
                    "quiz_key": qkey,
                    "score": round(float(sc), 2),
                }).encode("utf-8")
                req = urllib.request.Request(
                    score_url, data=payload, headers={"Content-Type": "application/json"}, method="POST"
                )
                with urllib.request.urlopen(req, timeout=10, context=_get_ssl_context()) as resp:
                    if resp.status in (200, 201):
                        c2 = _get_reports_conn()
                        try:
                            c2.execute("DELETE FROM Pending_Scores WHERE quiz_key = ?", (qkey,))
                            c2.commit()
                        finally:
                            c2.close()
            except Exception:
                break

        for rkey, topic_name, stars, tags in pending_ratings:
            try:
                payload = json.dumps({
                    "device_id": prof["device_id"],
                    "username": prof["username"],
                    "display_name": prof.get("display_name") or prof["username"],
                    "quiz_key": topic_name or rkey,
                    "stars": int(stars),
                    "feedback_tag": tags or "",
                }).encode("utf-8")
                req = urllib.request.Request(
                    rate_url, data=payload, headers={"Content-Type": "application/json"}, method="POST"
                )
                with urllib.request.urlopen(req, timeout=20, context=_get_ssl_context()) as resp:
                    if resp.status in (200, 201):
                        c2 = _get_reports_conn()
                        try:
                            c2.execute("UPDATE Quiz_Ratings SET synced = 1 WHERE quiz_key = ?", (rkey,))
                            c2.commit()
                        finally:
                            c2.close()
            except Exception:
                break

        dname = prof.get("display_name") or prof["username"]
        reported_by = f"{dname} ({prof['username']})"
        for rep in pending_reports:
            try:
                payload = json.dumps({
                    "question_key": rep["question_key"],
                    "question_id": int(rep["question_id"] or 0),
                    "subject_name": rep["subject_name"] or "",
                    "topic_name": rep["topic_name"] or "",
                    "question_text": rep["question_text"] or "",
                    "correct_answer": rep["correct_answer"] or "",
                    "reasons": rep["reasons"] or "Wrong Answer",
                    "note": rep["notes_history"] or "",
                    "reported_by": reported_by,
                }).encode("utf-8")
                req = urllib.request.Request(
                    report_url, data=payload, headers={"Content-Type": "application/json"}, method="POST"
                )
                with urllib.request.urlopen(req, timeout=20, context=_get_ssl_context()) as resp:
                    if resp.status in (200, 201):
                        c2 = _get_reports_conn()
                        try:
                            c2.execute("UPDATE Reported_MCQs SET synced = 1 WHERE question_key = ?", (rep["question_key"],))
                            c2.commit()
                        finally:
                            c2.close()
            except Exception:
                break

    threading.Thread(target=_worker, daemon=True).start()


def save_quiz_rating(ssid, subject_name, topic_name, stars, tags):
    s_val = int(stars)
    if s_val < 1 or s_val > 5:
        raise ValueError("Stars must be between 1 and 5")
    ssid_int = int(ssid or 0)
    subj_str = str(subject_name or "").strip()
    topic_str = str(topic_name or "").strip()
    clean_tags = [t.strip() for t in (tags or []) if t and t.strip()]
    qkey = f"quiz_{ssid_int}_{topic_str.lower()}" if ssid_int else f"topic_{topic_str.lower()}"

    conn = _get_reports_conn()
    try:
        _ensure_offline_sync_tables(conn)
        conn.execute(
            """
            INSERT INTO Quiz_Ratings (quiz_key, ssid, subject_name, topic_name, stars, tags, synced, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 0, CURRENT_TIMESTAMP)
            ON CONFLICT(quiz_key) DO UPDATE SET
                ssid=excluded.ssid,
                subject_name=excluded.subject_name,
                topic_name=excluded.topic_name,
                stars=excluded.stars,
                tags=excluded.tags,
                synced=0,
                updated_at=CURRENT_TIMESTAMP
            """,
            (qkey, ssid_int, subj_str, topic_str, s_val, ", ".join(clean_tags)),
        )
        conn.commit()
    finally:
        conn.close()


class StarButton(Button):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.text = ""
        self.background_normal = ""
        self.background_down = ""
        self.background_color = (0, 0, 0, 0)
        self._filled = False
        self.bind(pos=self._redraw, size=self._redraw)

    def set_filled(self, filled):
        self._filled = bool(filled)
        self._redraw()

    def _redraw(self, *args):
        import math
        from kivy.graphics import Color, Mesh
        self.canvas.after.clear()
        cx, cy = self.center_x, self.center_y
        r_outer = min(self.width, self.height) * 0.42
        r_inner = r_outer * 0.42
        verts = [cx, cy, 0, 0]
        for i in range(11):
            angle = math.radians(90 + i * 36)
            r = r_outer if i % 2 == 0 else r_inner
            verts.extend([cx + r * math.cos(angle), cy + r * math.sin(angle), 0, 0])
        indices = list(range(12))
        col = (1.0, 0.80, 0.12, 1.0) if self._filled else (0.45, 0.48, 0.54, 0.85)
        with self.canvas.after:
            Color(*col)
            Mesh(vertices=verts, indices=indices, mode="triangle_fan")


# --- SCREEN 4: RESULT SCREEN ---
class ResultScreen(Screen):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.session_log = []
        self.topic_name = ""
        self.score_url = "https://Happysingh.pythonanywhere.com/api/score"

        root = BoxLayout(orientation="vertical")
        self.card = root
        self.card.refresh = lambda *a: None

        scroll = ScrollView(do_scroll_x=False, bar_width=dp(3))
        content = BoxLayout(
            orientation="vertical",
            padding=[ui_kit.METRICS["pad_screen"], dp(14), ui_kit.METRICS["pad_screen"], dp(22)],
            spacing=ui_kit.METRICS["gap_md"],
            size_hint_y=None,
        )
        content.bind(minimum_height=content.setter("height"))

        # 1. HERO SCORE CARD
        hero = ui_kit.HeroCard(size_hint_y=None, height=dp(168))
        badge_lbl = Label(
            text="QUIZ COMPLETED",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["lime"],
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(18),
        )
        badge_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))

        self.hdr = Label(
            text="Quiz Completed!",
            markup=True,
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h2"],
            color=ui_kit.COLORS["white"],
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="right",
            size_hint_y=None,
            height=dp(28),
        )
        self.hdr.bind(size=lambda w, s: setattr(w, "text_size", s))

        self.score_lbl = Label(
            text="Score: 0 / 0",
            markup=True,
            font_name=ui_kit.FONT_BOLD,
            font_size=sp(26),
            color=ui_kit.COLORS["lime"],
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(42),
        )
        self.score_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))

        self.detail_lbl = Label(
            text="",
            markup=True,
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_sub"],
            color=ui_kit.COLORS["white_soft"],
            halign="left",
            valign="top",
            size_hint_y=None,
            height=dp(24),
        )
        self.detail_lbl.bind(
            width=lambda w, val: setattr(w, "text_size", (val, None)),
            texture_size=lambda w, val: setattr(w, "height", max(val[1] + dp(4), dp(22))),
        )

        hero.add_widget(badge_lbl)
        hero.add_widget(self.hdr)
        hero.add_widget(self.score_lbl)
        hero.add_widget(self.detail_lbl)
        content.add_widget(hero)

        # 2. 3-COLUMN BREAKDOWN (Right | Wrong | Skipped)
        stat_grid = GridLayout(cols=3, spacing=dp(8), size_hint_y=None, height=dp(78))
        self.stat_right, t_r = self._mini_stat("Correct", "0", ui_kit.COLORS["success"])
        self.stat_wrong, t_w = self._mini_stat("Wrong", "0", ui_kit.COLORS["danger"])
        self.stat_skip, t_s = self._mini_stat("Skipped", "0", ui_kit.COLORS["muted"])
        stat_grid.add_widget(t_r)
        stat_grid.add_widget(t_w)
        stat_grid.add_widget(t_s)
        content.add_widget(stat_grid)

        # 3. FAIR MODE / LEADERBOARD STATUS CARD
        fair_card = ui_kit.ElevatedCard(
            orientation="horizontal",
            padding=[dp(14), dp(10), dp(14), dp(10)],
            spacing=dp(12),
            size_hint_y=None,
            height=dp(72),
        )
        fair_card.add_widget(
            ui_kit.IconBadge(
                icon="trophy",
                bg_color=ui_kit.COLORS["warning_soft"],
                icon_color=ui_kit.COLORS["warning"],
                badge_size=dp(40),
            )
        )
        fair_txt = BoxLayout(orientation="vertical", spacing=dp(2))
        self.fair_title = Label(
            text="Fair Mode & Leaderboard",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h3"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="bottom",
            size_hint_y=None,
            height=dp(20),
        )
        self.fair_title.bind(size=lambda w, s: setattr(w, "text_size", s))
        self.sync_lbl = Label(
            text="Checking attempt status...",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="top",
            size_hint_y=None,
            height=dp(28),
        )
        self.sync_lbl.bind(
            width=lambda w, val: setattr(w, "text_size", (val, None)),
            texture_size=lambda w, val: setattr(w, "height", max(val[1] + dp(4), dp(22))),
        )
        fair_txt.add_widget(self.fair_title)
        fair_txt.add_widget(self.sync_lbl)
        fair_card.add_widget(fair_txt)
        content.add_widget(fair_card)

        # 4. SAVE NOTES (MCQ) + RATE QUIZ
        self.save_note_lbl = Label(
            text="",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["success"],
            halign="center",
            valign="middle",
            size_hint_y=None,
            height=0,
        )
        self.save_note_lbl.bind(
            width=lambda w, val: setattr(w, "text_size", (val, None)),
            texture_size=lambda w, val: setattr(w, "height", 0 if not w.text else max(val[1] + dp(4), dp(20))),
            text=lambda w, val: setattr(w, "height", 0 if not val else max(w.texture_size[1] + dp(4), dp(20))),
        )
        content.add_widget(self.save_note_lbl)

        self.b_save_notes = _ChipBtn(
            bg_rgba=ui_kit.COLORS["blue_soft"],
            fg_rgba=ui_kit.COLORS["blue_dark"],
            text="Save Notes (MCQ)",
            size_hint_y=None,
            height=dp(48),
            font_size=ui_kit.METRICS["font_sub"],
            radius=dp(16),
        )
        self.b_save_notes.bind(on_release=self.save_current_quiz_notes)
        content.add_widget(self.b_save_notes)

        self.rate_btn = _ChipBtn(
            bg_rgba=ui_kit.COLORS["warning_soft"],
            fg_rgba=ui_kit.COLORS["warning"],
            text="Rate Quiz",
            size_hint_y=None,
            height=dp(46),
            font_size=ui_kit.METRICS["font_sub"],
            radius=dp(16),
        )
        self.rate_btn.bind(on_release=self.open_rate_popup)
        content.add_widget(self.rate_btn)

        # 5. REVIEW & NAVIGATION
        b_rev = ui_kit.PillButton(text="Review All Answers", height=dp(48))
        b_rev.bind(on_release=self.open_review)
        content.add_widget(b_rev)

        nav_row = GridLayout(cols=2, spacing=dp(10), size_hint_y=None, height=dp(46))
        self.b_perf = _ChipBtn(
            bg_rgba=ui_kit.COLORS["lime_soft"],
            fg_rgba=ui_kit.COLORS["lime_dark"],
            text="Subject Accuracy",
            font_size=ui_kit.METRICS["font_sub"],
            radius=dp(16),
        )
        self.b_perf.bind(on_release=lambda x: goto(self.manager, "performance", "left"))

        self.b_home = _ChipBtn(
            bg_rgba=ui_kit.COLORS["card"],
            fg_rgba=ui_kit.COLORS["text"],
            text="Back to Home",
            font_size=ui_kit.METRICS["font_sub"],
            radius=dp(16),
        )
        self.b_home.bind(on_release=lambda x: goto(self.manager, "home", "right"))
        nav_row.add_widget(self.b_perf)
        nav_row.add_widget(self.b_home)
        content.add_widget(nav_row)

        scroll.add_widget(content)
        root.add_widget(scroll)
        self.add_widget(root)

    def _mini_stat(self, label, val, accent):
        card = ui_kit.ElevatedCard(
            orientation="vertical",
            padding=[dp(8), dp(10), dp(8), dp(10)],
            spacing=dp(2),
            size_hint_y=None,
            height=dp(78),
        )
        v_lbl = Label(
            text=val,
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h2"],
            color=accent,
            halign="center",
            valign="middle",
        )
        t_lbl = Label(
            text=label,
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"],
            halign="center",
            valign="middle",
            size_hint_y=None,
            height=dp(18),
        )
        card.add_widget(v_lbl)
        card.add_widget(t_lbl)
        return v_lbl, card

    def on_pre_enter(self):
        sync_theme()

    def open_rate_popup(self, instance=None):
        sync_theme()
        Popup = ui_kit.SafePopup

        card = ui_kit.ElevatedCard(
            orientation="vertical",
            padding=dp(16),
            spacing=dp(10),
            radius=dp(18),
        )
        title_topic = self.topic_name or "This Quiz"
        hdr = Label(
            text="Rate This Quiz",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h2"],
            color=ui_kit.COLORS["text"],
            halign="center",
            valign="middle",
            size_hint_y=None,
            height=dp(26),
        )
        hdr.bind(size=lambda w, s: setattr(w, "text_size", s))

        sub = Label(
            text=title_topic,
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"],
            halign="center",
            valign="middle",
            shorten=True,
            shorten_from="right",
            size_hint_y=None,
            height=dp(20),
        )
        sub.bind(size=lambda w, s: setattr(w, "text_size", s))
        card.add_widget(hdr)
        card.add_widget(sub)

        star_status = Label(
            text="Tap a score: 1 to 5",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_sub"],
            color=ui_kit.COLORS["blue"],
            halign="center",
            valign="middle",
            size_hint_y=None,
            height=dp(22),
        )
        star_status.bind(size=lambda w, s: setattr(w, "text_size", s))
        card.add_widget(star_status)

        star_btns = {}
        selected_stars = {"val": 0}
        star_row = BoxLayout(spacing=dp(6), size_hint_y=None, height=dp(50))
        star_labels = {1: "Poor", 2: "Fair", 3: "Good", 4: "Very Good", 5: "Excellent"}

        def _pick_stars(n):
            selected_stars["val"] = n
            star_status.text = f"{n} / 5 — {star_labels.get(n, '')}"
            for idx, sb in star_btns.items():
                sb.set_filled(idx <= n)

        for i in range(1, 6):
            sb = StarButton(size_hint_y=None, height=dp(48))
            sb.bind(on_press=lambda inst, val=i: _pick_stars(val))
            star_btns[i] = sb
            star_row.add_widget(sb)
        card.add_widget(star_row)

        opt_lbl = Label(
            text="Optional tags:",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(20),
        )
        opt_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        card.add_widget(opt_lbl)

        selected_tags = set()
        tag_chips = {}
        t_row1 = BoxLayout(spacing=dp(8), size_hint_y=None, height=dp(42))
        t_row2 = BoxLayout(spacing=dp(8), size_hint_y=None, height=dp(42))

        def _refresh_tag_styles():
            for name, chip in tag_chips.items():
                if name in selected_tags:
                    chip.set_style(ui_kit.COLORS["blue_soft"], ui_kit.COLORS["blue_dark"])
                else:
                    chip.set_style(ui_kit.COLORS["bg"], ui_kit.COLORS["text"])

        def _on_tag_press(tname):
            if tname in selected_tags:
                selected_tags.remove(tname)
            else:
                selected_tags.add(tname)
                if tname == "Too Easy":
                    selected_tags.discard("Too Tough")
                elif tname == "Too Tough":
                    selected_tags.discard("Too Easy")
            _refresh_tag_styles()

        for idx, tname in enumerate(QUIZ_RATING_TAGS):
            chip = _ChipBtn(
                bg_rgba=ui_kit.COLORS["bg"],
                fg_rgba=ui_kit.COLORS["text"],
                text=tname,
                font_size=ui_kit.METRICS["font_tiny"],
                radius=dp(12),
            )
            chip.bind(on_release=lambda inst, name=tname: _on_tag_press(name))
            tag_chips[tname] = chip
            if idx < 2:
                t_row1.add_widget(chip)
            else:
                t_row2.add_widget(chip)

        card.add_widget(t_row1)
        card.add_widget(t_row2)

        msg_lbl = Label(
            text="",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["danger"],
            halign="center",
            valign="middle",
            size_hint_y=None,
            height=dp(20),
        )
        msg_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        card.add_widget(msg_lbl)

        act_row = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(8))
        skip_btn = _ChipBtn(
            bg_rgba=ui_kit.COLORS["bg"],
            fg_rgba=ui_kit.COLORS["text"],
            text="Skip",
            size_hint_x=0.38,
            font_size=ui_kit.METRICS["font_sub"],
            radius=dp(14),
        )
        save_btn = ui_kit.PillButton(
            text="Submit",
            size_hint_x=0.62,
            height=dp(44),
        )
        act_row.add_widget(skip_btn)
        act_row.add_widget(save_btn)
        card.add_widget(act_row)

        pop = Popup(
            title="",
            separator_height=0,
            background="",
            background_color=(0, 0, 0, 0),
            content=card,
            size_hint=(0.92, None),
            height=dp(396),
            auto_dismiss=True,
        )
        skip_btn.bind(on_release=pop.dismiss)

        def _do_save(btn_inst):
            if selected_stars["val"] < 1:
                msg_lbl.text = "Pick 1 to 5 first (or tap Skip)."
                return
            chosen_tags = [t for t in QUIZ_RATING_TAGS if t in selected_tags]
            save_quiz_rating(
                ssid=getattr(self, "ssid", 0),
                subject_name=getattr(self, "subject_name", ""),
                topic_name=getattr(self, "topic_name", ""),
                stars=selected_stars["val"],
                tags=chosen_tags,
            )
            self._sync_rating_async(
                getattr(self, "topic_name", ""),
                selected_stars["val"],
                ", ".join(chosen_tags),
            )
            if hasattr(self, "rate_btn"):
                tag_suffix = f" · {', '.join(chosen_tags)}" if chosen_tags else ""
                self.rate_btn.text = f"Rated {selected_stars['val']}/5{tag_suffix}"
                if hasattr(self.rate_btn, "set_bg"):
                    self.rate_btn.set_bg((0.18, 0.55, 0.35, 1))
                elif hasattr(self.rate_btn, "set_style"):
                    self.rate_btn.set_style(ui_kit.COLORS["lime_soft"], ui_kit.COLORS["lime_dark"])
            pop.dismiss()

        save_btn.bind(on_release=_do_save)
        pop.open()

    def show_results(self, topic_name, session_log, neg_marking, time_used, subject_name="General", questions_data=None, ssid=0):
        if hasattr(self, "rate_btn"):
            self.rate_btn.text = "Rate Quiz"
            self.rate_btn.set_style(ui_kit.COLORS["warning_soft"], ui_kit.COLORS["warning"])
        if hasattr(self, "b_save_notes"):
            self.b_save_notes.set_style(ui_kit.COLORS["blue_soft"], ui_kit.COLORS["blue_dark"])
        if hasattr(self, "b_perf"):
            self.b_perf.set_style(ui_kit.COLORS["lime_soft"], ui_kit.COLORS["lime_dark"])
        if hasattr(self, "b_home"):
            self.b_home.set_style(ui_kit.COLORS["card"], ui_kit.COLORS["text"])
        if hasattr(self, "fair_title"):
            self.fair_title.color = ui_kit.COLORS["text"]
        if hasattr(self, "sync_lbl"):
            self.sync_lbl.color = ui_kit.COLORS["subtext"]
        self.topic_name = topic_name
        self.session_log = session_log
        self.subject_name = subject_name or "General"
        self.questions_data = questions_data or []
        self.ssid = ssid or 0
        self.save_note_lbl.text = ""
        self.b_save_notes.text = f"Save Notes ({len(self.questions_data)} MCQs)"

        total = len(session_log)
        right = sum(1 for x in session_log if x["status"] == "right")
        wrong = sum(1 for x in session_log if x["status"] == "wrong")
        unatt = total - right - wrong

        penalty = (wrong * NEG_MARK_PENALTY) if neg_marking else 0.0
        final_score = right - penalty
        acc = (right / (right + wrong) * 100) if (right + wrong) > 0 else 0.0
        mins, secs = divmod(time_used, 60)

        self.hdr.text = f"[b]{topic_name}[/b]"
        self.score_lbl.text = f"[b]{final_score:.2f} / {total}[/b]"
        neg_txt = f"Neg (-{NEG_MARK_PENALTY}): -{penalty:.2f}" if neg_marking else "Neg Marking: OFF"
        quiz_key = f"ssid_{self.ssid}" if self.ssid else f"topic_{self.topic_name.strip().lower()}"
        correct_qids = [
            x["question"]["id"]
            for x in session_log
            if x.get("status") == "right" and x.get("question") and x["question"].get("id")
        ]
        score_pct = (right / total * 100.0) if total > 0 else 0.0
        xp_info = award_quiz_xp(quiz_key, correct_qids, score_pct)
        xp_line = f"\n[b]+{xp_info['gained']} XP[/b] (MCQs: +{xp_info['mcq_xp']}, Quiz: +{xp_info['quiz_xp']})  •  Total: [b]{xp_info['total_xp']} XP[/b]"
        if xp_info["unlocked"]:
            xp_line += f"  •  [b]Unlocked: {', '.join(xp_info['unlocked'])}![/b]"
        self.detail_lbl.text = f"Accuracy: [b]{acc:.1f}%[/b]  •  Time: [b]{mins:02d}:{secs:02d}[/b]  •  {neg_txt}" + xp_line

        if hasattr(self, "stat_right"):
            self.stat_right.text = str(right)
            self.stat_wrong.text = str(wrong)
            self.stat_skip.text = str(unatt)

        self._submit_score_async(topic_name, final_score)

    def save_current_quiz_notes(self, instance):
        if not self.questions_data:
            self.save_note_lbl.text = "No MCQs available to save for this quiz."
            return
        note_key = f"ssid_{self.ssid}" if self.ssid else f"topic_{self.topic_name.strip().lower()}"
        if is_notes_paid_for_quiz(self.ssid) and not is_note_unlocked(note_key):
            self._show_premium_notes_popup(note_key)
            return
        save_quiz_notes(
            note_key=note_key,
            subject_name=self.subject_name,
            topic_name=self.topic_name,
            questions_list=self.questions_data,
            price_inr=NOTES_CHAPTER_PRICE_INR,
            is_unlocked=1,
        )
        self.save_note_lbl.text = f"Saved {len(self.questions_data)} MCQs to Saved Notes!"
        self.b_save_notes.text = "Saved to Notes"

    def _show_premium_notes_popup(self, note_key):
        sync_theme()
        card = ui_kit.ElevatedCard(
            orientation="vertical",
            padding=dp(18),
            spacing=dp(10),
            radius=dp(18),
        )
        badge = ui_kit.IconBadge(
            icon=ui_kit.ICONS.get("book", "PRO"),
            bg_color=ui_kit.COLORS["blue_soft"],
            icon_color=ui_kit.COLORS["blue_dark"],
            size=(dp(44), dp(44)),
            pos_hint={"center_x": 0.5},
        )
        hdr = Label(
            text=f"Unlock Chapter Notes (₹{NOTES_CHAPTER_PRICE_INR})",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h3"],
            color=ui_kit.COLORS["text"],
            halign="center",
            valign="middle",
            size_hint_y=None,
            height=dp(28),
        )
        hdr.bind(size=lambda w, s: setattr(w, "text_size", s))

        body = Label(
            text=f"Save all {len(self.questions_data)} MCQs of '{self.topic_name}' inside your Saved Notes Vault.",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_sub"],
            color=ui_kit.COLORS["subtext"],
            halign="center",
            valign="top",
            size_hint_y=None,
        )
        body.bind(
            width=lambda w, val: setattr(w, "text_size", (val, None)),
            texture_size=lambda w, val: setattr(w, "height", max(val[1] + dp(4), dp(44))),
        )

        close_btn = ui_kit.PillButton(
            text="Close",
            size_hint_y=None,
            height=dp(44),
        )
        for w in (badge, hdr, body, close_btn):
            card.add_widget(w)

        pop = Popup(
            title="",
            separator_height=0,
            background="",
            background_color=(0, 0, 0, 0),
            content=card,
            size_hint=(0.88, None),
            height=dp(248),
            auto_dismiss=True,
        )
        close_btn.bind(on_release=pop.dismiss)
        pop.open()

    def open_review(self, instance):
        rev = self.manager.get_screen("review")
        rev.load_review(self.topic_name, self.session_log)
        goto(self.manager, "review", "left")
        
    def _submit_score_async(self, quiz_key, final_score):
        if "YOUR_USERNAME" in self.score_url:
            self.sync_lbl.text = "Leaderboard sync pending (set score_url)."
            return

        prof = get_user_profile()
        if not prof.get("username"):
            self.sync_lbl.text = "Set profile name to sync leaderboard score."
            return

        self.sync_lbl.text = "Syncing score to leaderboard..."
        payload = json.dumps({
            "device_id": prof["device_id"],
            "username": prof["username"],
            "display_name": prof["display_name"] or prof["username"],
            "quiz_key": quiz_key,
            "score": round(float(final_score), 2),
        }).encode("utf-8")

        def _worker():
            try:
                req = urllib.request.Request(
                    self.score_url,
                    data=payload,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=8, context=_get_ssl_context()) as resp:
                    ok = resp.status in (200, 201)
                    body = json.loads(resp.read().decode("utf-8", errors="replace"))
                if ok and body.get("counted") is False:
                    msg = "Practice attempt — 1st score already on leaderboard."
                elif ok:
                    msg = "Score synced to leaderboard!"
                else:
                    msg = "Leaderboard server returned an error."
            except Exception as e:
                queue_pending_score(quiz_key, final_score)
                msg = "Offline — score queued and will sync automatically."
            Clock.schedule_once(lambda dt: setattr(self.sync_lbl, "text", msg), 0)

        threading.Thread(target=_worker, daemon=True).start()

    def _sync_rating_async(self, quiz_key, stars, feedback_tag):
        prof = get_user_profile()
        if not prof.get("device_id") or not quiz_key:
            return
        rate_url = self.score_url.replace("/api/score", "/api/rate_quiz")
        payload = json.dumps({
            "device_id": prof["device_id"],
            "username": prof.get("username") or "unknown",
            "display_name": prof.get("display_name") or prof.get("username") or "Student",
            "quiz_key": quiz_key,
            "stars": int(stars),
            "feedback_tag": feedback_tag,
        }).encode("utf-8")

        def _worker():
            try:
                req = urllib.request.Request(
                    rate_url,
                    data=payload,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=20, context=_get_ssl_context()) as resp:
                    if resp.status in (200, 201):
                        mark_rating_synced(quiz_key)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()
                      
                
        


# --- SCREEN 5: REVIEW ALL ANSWERS ---
class ReviewScreen(Screen):
    """Modern ui_kit Post-Quiz Answer Review (Light & Dark Mode ready)."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.session_log = []
        self.current_filter = "all"

        root = BoxLayout(
            orientation="vertical",
            padding=[ui_kit.METRICS["pad_screen"], dp(12), ui_kit.METRICS["pad_screen"], dp(14)],
            spacing=dp(10),
        )
        self.card = root
        self.card.refresh = lambda *a: None

        # Top Bar
        bar = ui_kit.ElevatedCard(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(58),
            padding=[dp(10), dp(8), dp(12), dp(8)],
            spacing=dp(10),
            radius=dp(16),
        )
        back_btn = ui_kit.PillButton(
            text="< Back",
            size_hint_x=None,
            width=dp(92),
            height=dp(38),
        )
        back_btn.bind(on_release=lambda x: goto(self.manager, "result", "right"))

        title_col = BoxLayout(orientation="vertical", spacing=dp(1))
        self.head = Label(
            text="Review Answers",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h2"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="bottom",
            shorten=True,
            shorten_from="right",
        )
        self.head.bind(size=lambda w, s: setattr(w, "text_size", s))

        self.sub_head = Label(
            text="Filter by All, Wrong, or Skipped",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="top",
            shorten=True,
            shorten_from="right",
        )
        self.sub_head.bind(size=lambda w, s: setattr(w, "text_size", s))

        title_col.add_widget(self.head)
        title_col.add_widget(self.sub_head)
        bar.add_widget(back_btn)
        bar.add_widget(title_col)
        root.add_widget(bar)

        # Filter Tabs
        tabs = BoxLayout(size_hint_y=None, height=dp(42), spacing=dp(8))
        self.t_all = _ChipBtn(
            bg_rgba=ui_kit.COLORS["hero_bg"],
            fg_rgba=ui_kit.COLORS["white"],
            text="All",
            font_size=ui_kit.METRICS["font_sub"],
        )
        self.t_wrong = _ChipBtn(
            bg_rgba=ui_kit.COLORS["card"],
            fg_rgba=ui_kit.COLORS["text"],
            text="Wrong",
            font_size=ui_kit.METRICS["font_sub"],
        )
        self.t_unatt = _ChipBtn(
            bg_rgba=ui_kit.COLORS["card"],
            fg_rgba=ui_kit.COLORS["text"],
            text="Skipped",
            font_size=ui_kit.METRICS["font_sub"],
        )
        self.t_all.bind(on_release=lambda x: self.apply_filter("all"))
        self.t_wrong.bind(on_release=lambda x: self.apply_filter("wrong"))
        self.t_unatt.bind(on_release=lambda x: self.apply_filter("unattempted"))
        tabs.add_widget(self.t_all)
        tabs.add_widget(self.t_wrong)
        tabs.add_widget(self.t_unatt)
        root.add_widget(tabs)

        # Scrollable Review List
        scroll = ScrollView(do_scroll_x=False, bar_width=dp(3))
        self.list_box = BoxLayout(
            orientation="vertical",
            spacing=dp(12),
            size_hint_y=None,
            padding=[0, dp(2), 0, dp(14)],
        )
        self.list_box.bind(minimum_height=self.list_box.setter("height"))
        scroll.add_widget(self.list_box)
        root.add_widget(scroll)

        self.add_widget(root)

    def _wrap_lbl(self, text, font_size=None, bold=False, color=None):
        lbl = Label(
            text=text,
            font_name=ui_kit.FONT_BOLD if bold else ui_kit.FONT_REGULAR,
            font_size=font_size or ui_kit.METRICS["font_sub"],
            color=color or ui_kit.COLORS["text"],
            halign="left",
            valign="top",
            size_hint_y=None,
        )
        lbl.bind(
            width=lambda w, val: setattr(w, "text_size", (val, None)),
            texture_size=lambda w, val: setattr(w, "height", max(val[1] + dp(4), dp(22))),
        )
        return lbl

    def on_pre_enter(self):
        sync_theme()
        self.head.color = ui_kit.COLORS["text"]
        self.sub_head.color = ui_kit.COLORS["subtext"]

    def load_review(self, topic_name, session_log):
        self.head.text = f"Review: {topic_name}"
        self.session_log = session_log or []
        wrong_cnt = sum(1 for x in self.session_log if x.get("status") == "wrong")
        skip_cnt = sum(1 for x in self.session_log if x.get("status") == "unattempted")
        self.sub_head.text = f"{len(self.session_log)} Total  •  {wrong_cnt} Wrong  •  {skip_cnt} Skipped"
        self.apply_filter("all")

    def apply_filter(self, flt):
        self.current_filter = flt
        amber = ui_kit.COLORS.get("warning", (0.85, 0.52, 0.1, 1))
        idle_bg = ui_kit.COLORS["card"]
        idle_fg = ui_kit.COLORS["text"]

        self.t_all.set_style(
            ui_kit.COLORS["hero_bg"] if flt == "all" else idle_bg,
            ui_kit.COLORS["white"] if flt == "all" else idle_fg,
        )
        self.t_wrong.set_style(
            ui_kit.COLORS["danger"] if flt == "wrong" else idle_bg,
            ui_kit.COLORS["white"] if flt == "wrong" else idle_fg,
        )
        self.t_unatt.set_style(
            amber if flt == "unattempted" else idle_bg,
            ui_kit.COLORS["white"] if flt == "unattempted" else idle_fg,
        )

        self.list_box.clear_widgets()
        items = [x for x in self.session_log if flt == "all" or x.get("status") == flt]

        if not items:
            empty = ui_kit.ElevatedCard(
                orientation="vertical",
                size_hint_y=None,
                height=dp(96),
                padding=dp(16),
                radius=dp(16),
            )
            empty.add_widget(
                self._wrap_lbl(
                    "No questions in this filter.",
                    font_size=ui_kit.METRICS["font_sub"],
                    color=ui_kit.COLORS["subtext"],
                )
            )
            self.list_box.add_widget(empty)
            return

        for idx, item in enumerate(items, 1):
            q = item["question"]
            opts = {
                "A": q.get("option_a", ""),
                "B": q.get("option_b", ""),
                "C": q.get("option_c", ""),
                "D": q.get("option_d", ""),
            }
            corr = item.get("correct", "")
            chosen = item.get("chosen", "")
            status = item.get("status", "correct")

            if status == "wrong":
                st_txt, st_col = "WRONG", ui_kit.COLORS["danger"]
            elif status == "unattempted":
                st_txt, st_col = "SKIPPED", amber
            else:
                st_txt, st_col = "CORRECT", ui_kit.COLORS["success"]

            card = ui_kit.ElevatedCard(
                orientation="vertical",
                size_hint_y=None,
                padding=dp(14),
                spacing=dp(6),
                radius=dp(16),
            )
            card.bind(minimum_height=card.setter("height"))

            card.add_widget(
                self._wrap_lbl(
                    f"Q{idx}  •  {st_txt}",
                    font_size=ui_kit.METRICS["font_tiny"],
                    bold=True,
                    color=st_col,
                )
            )
            card.add_widget(
                self._wrap_lbl(
                    str(q.get("question_text", "")),
                    font_size=ui_kit.METRICS["font_h3"],
                    bold=True,
                    color=ui_kit.COLORS["text"],
                )
            )
            card.add_widget(
                self._wrap_lbl(
                    f"Correct Answer: {corr}. {opts.get(corr, '')}",
                    font_size=ui_kit.METRICS["font_sub"],
                    bold=True,
                    color=ui_kit.COLORS["success"],
                )
            )

            if status == "wrong":
                card.add_widget(
                    self._wrap_lbl(
                        f"Your Answer: {chosen}. {opts.get(chosen, '')}",
                        font_size=ui_kit.METRICS["font_sub"],
                        bold=True,
                        color=ui_kit.COLORS["danger"],
                    )
                )
            elif status == "unattempted":
                card.add_widget(
                    self._wrap_lbl(
                        "Your Answer: Skipped",
                        font_size=ui_kit.METRICS["font_sub"],
                        bold=True,
                        color=amber,
                    )
                )

            if q.get("explanation"):
                card.add_widget(
                    self._wrap_lbl(
                        f"Explanation: {q['explanation']}",
                        font_size=ui_kit.METRICS["font_tiny"],
                        color=ui_kit.COLORS["subtext"],
                    )
                )

            self.list_box.add_widget(card)

# --- SCREEN 6: MY MISTAKES ---
class MistakesScreen(Screen):
    """Modern ui_kit My Mistakes Vault (Light & Dark Mode ready)."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

        root = BoxLayout(
            orientation="vertical",
            padding=[ui_kit.METRICS["pad_screen"], dp(12), ui_kit.METRICS["pad_screen"], dp(14)],
            spacing=dp(10),
        )
        self.card = root
        self.card.refresh = lambda *a: None

        # Top Bar
        top_bar = ui_kit.ElevatedCard(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(58),
            padding=[dp(10), dp(8), dp(12), dp(8)],
            spacing=dp(10),
            radius=dp(16),
        )
        back_btn = ui_kit.PillButton(
            text="< Back",
            size_hint_x=None,
            width=dp(92),
            height=dp(38),
        )
        back_btn.bind(on_release=lambda x: go_back(self.manager, fallback="home"))

        title_col = BoxLayout(orientation="vertical", spacing=dp(1))
        self.head = Label(
            text="My Mistakes",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h2"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="bottom",
            shorten=True,
            shorten_from="right",
        )
        self.head.bind(size=lambda w, s: setattr(w, "text_size", s))

        self.sub_head = Label(
            text="Review & master missed MCQs",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="top",
            shorten=True,
            shorten_from="right",
        )
        self.sub_head.bind(size=lambda w, s: setattr(w, "text_size", s))

        title_col.add_widget(self.head)
        title_col.add_widget(self.sub_head)
        top_bar.add_widget(back_btn)
        top_bar.add_widget(title_col)
        root.add_widget(top_bar)

        # Practice All CTA
        self.all_btn = ui_kit.PillButton(
            text="Practice All Mistakes (0 MCQs)",
            size_hint_y=None,
            height=dp(48),
        )
        self.all_btn.bind(on_release=lambda x: self.start_mistakes_quiz(None))
        root.add_widget(self.all_btn)

        # Scrollable Mistakes List
        scroll = ScrollView(do_scroll_x=False, bar_width=dp(3))
        self.list_box = BoxLayout(
            orientation="vertical",
            spacing=dp(10),
            size_hint_y=None,
            padding=[0, dp(2), 0, dp(14)],
        )
        self.list_box.bind(minimum_height=self.list_box.setter("height"))
        scroll.add_widget(self.list_box)
        root.add_widget(scroll)

        self.add_widget(root)

    def on_pre_enter(self):
        sync_theme()
        self.head.color = ui_kit.COLORS["text"]
        self.sub_head.color = ui_kit.COLORS["subtext"]
        self.load_mistakes()

    def load_mistakes(self):
        self.list_box.clear_widgets()
        rows = []
        if os.path.exists(USER_DB_PATH):
            conn = sqlite3.connect(USER_DB_PATH)
            try:
                rows = conn.execute(
                    "SELECT subsubcat_id, subject_name, topic_name, COUNT(*) AS cnt "
                    "FROM User_Mistakes GROUP BY subsubcat_id, topic_name ORDER BY cnt DESC"
                ).fetchall()
            except Exception as e:
                print(f"[MistakesScreen] Load error: {e}")
            finally:
                conn.close()

        total = sum(r[3] for r in rows)
        self.sub_head.text = f"{total} missed MCQ{'s' if total != 1 else ''} across {len(rows)} topic{'s' if len(rows) != 1 else ''}"
        self.all_btn.text = f"Practice All Mistakes ({total} MCQs)"
        self.all_btn.disabled = total == 0

        if not rows:
            empty = ui_kit.ElevatedCard(
                orientation="vertical",
                size_hint_y=None,
                height=dp(140),
                padding=dp(18),
                spacing=dp(8),
                radius=dp(16),
            )
            badge = ui_kit.IconBadge(
                icon=ui_kit.ICONS.get("check", "OK"),
                bg_color=ui_kit.COLORS["success_soft"],
                icon_color=ui_kit.COLORS["success"],
                size=(dp(44), dp(44)),
                pos_hint={"center_x": 0.5},
            )
            e_t = Label(
                text="Zero Mistakes!",
                font_name=ui_kit.FONT_BOLD,
                font_size=ui_kit.METRICS["font_h3"],
                color=ui_kit.COLORS["text"],
                halign="center",
                valign="middle",
                size_hint_y=None,
                height=dp(24),
            )
            e_t.bind(size=lambda w, s: setattr(w, "text_size", s))
            e_s = Label(
                text="Any question you miss in a quiz will appear here until you master it.",
                font_name=ui_kit.FONT_REGULAR,
                font_size=ui_kit.METRICS["font_tiny"],
                color=ui_kit.COLORS["subtext"],
                halign="center",
                valign="top",
            )
            e_s.bind(size=lambda w, s: setattr(w, "text_size", s))
            empty.add_widget(badge)
            empty.add_widget(e_t)
            empty.add_widget(e_s)
            self.list_box.add_widget(empty)
            return

        for ssid, subj, tname, cnt in rows:
            card = ui_kit.ElevatedCard(
                orientation="horizontal",
                size_hint_y=None,
                height=dp(78),
                padding=[dp(12), dp(10), dp(12), dp(10)],
                spacing=dp(12),
                radius=dp(16),
            )
            badge = ui_kit.IconBadge(
                icon=ui_kit.ICONS.get("warning", "!"),
                bg_color=ui_kit.COLORS["danger_soft"],
                icon_color=ui_kit.COLORS["danger"],
                size=(dp(44), dp(44)),
            )
            txt_col = BoxLayout(orientation="vertical", spacing=dp(2))
            t_lbl = Label(
                text=str(tname or "Topic"),
                font_name=ui_kit.FONT_BOLD,
                font_size=ui_kit.METRICS["font_h3"],
                color=ui_kit.COLORS["text"],
                halign="left",
                valign="bottom",
                shorten=True,
                shorten_from="right",
            )
            t_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
            s_lbl = Label(
                text=f"{subj or 'Subject'}  •  {cnt} Wrong",
                font_name=ui_kit.FONT_REGULAR,
                font_size=ui_kit.METRICS["font_tiny"],
                color=ui_kit.COLORS["danger"],
                halign="left",
                valign="top",
                shorten=True,
                shorten_from="right",
            )
            s_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
            txt_col.add_widget(t_lbl)
            txt_col.add_widget(s_lbl)

            p_btn = ui_kit.PillButton(
                text="Practice",
                size_hint_x=None,
                width=dp(120),
                height=dp(38),
            )
            p_btn.bind(on_release=lambda x, s=ssid, tn=tname: self.start_mistakes_quiz(s, tn))

            card.add_widget(badge)
            card.add_widget(txt_col)
            card.add_widget(p_btn)
            self.list_box.add_widget(card)

    def start_mistakes_quiz(self, ssid=None, title="All Mistakes"):
        uconn = sqlite3.connect(USER_DB_PATH)
        try:
            if ssid is None:
                mrows = uconn.execute(
                    "SELECT question_id, subject_name, topic_name FROM User_Mistakes ORDER BY timestamp DESC"
                ).fetchall()
            else:
                mrows = uconn.execute(
                    "SELECT question_id, subject_name, topic_name FROM User_Mistakes WHERE subsubcat_id=? ORDER BY timestamp DESC",
                    (ssid,),
                ).fetchall()
        finally:
            uconn.close()

        if not mrows:
            return
        meta_map = {r[0]: (r[1], r[2]) for r in mrows}
        qids = list(meta_map.keys())

        econn = get_exam_conn()
        if not econn:
            return
        try:
            placeholders = ",".join("?" for _ in qids)
            qrows = econn.execute(
                f"SELECT id, subsubcat_id, question_text, option_a, option_b, option_c, option_d, correct_answer, explanation "
                f"FROM Questions WHERE id IN ({placeholders}) ORDER BY id ASC",
                qids,
            ).fetchall()
            questions = [
                dict(r, subject_name=meta_map[r["id"]][0], topic_name=meta_map[r["id"]][1])
                for r in qrows
            ]
        finally:
            econn.close()

        quiz_scr = self.manager.get_screen("quiz")
        quiz_scr.prepare_mistakes_quiz(questions, title=f"Mistakes: {title}")
        goto(self.manager, "quiz", "left")

# --- SCREEN 7: SUBJECT-WISE ACCURACY TRACKER ---
# --- APP SETTINGS & VIBRATION HELPERS ---
def get_app_setting(key, default=""):
    try:
        conn = sqlite3.connect(USER_DB_PATH)
        try:
            conn.execute("CREATE TABLE IF NOT EXISTS App_Meta (k TEXT PRIMARY KEY, v TEXT)")
            row = conn.execute("SELECT v FROM App_Meta WHERE k = ?", (key,)).fetchone()
            return row[0] if row and row[0] is not None else default
        finally:
            conn.close()
    except Exception:
        return default


def set_app_setting(key, value):
    try:
        conn = sqlite3.connect(USER_DB_PATH)
        try:
            conn.execute("CREATE TABLE IF NOT EXISTS App_Meta (k TEXT PRIMARY KEY, v TEXT)")
            conn.execute(
                "INSERT INTO App_Meta (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                (key, str(value)),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception:
        pass


def trigger_wrong_vibration(force_strength=None):
    """Vibrate on wrong answer using saved intensity (light/medium/strong)."""
    if force_strength is None and get_app_setting("vib_enabled", "1") != "1":
        return
    strength = (force_strength or get_app_setting("vib_strength", "medium")).lower()
    ms_map = {"light": 40, "medium": 95, "strong": 180}
    ms = ms_map.get(strength, 95)
    try:
        from jnius import autoclass
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        Context = autoclass("android.content.Context")
        vibrator = PythonActivity.mActivity.getSystemService(Context.VIBRATOR_SERVICE)
        if vibrator is not None:
            vibrator.vibrate(ms)
            return
    except Exception:
        pass
    try:
        from plyer import vibrator as plyer_vib
        plyer_vib.vibrate(time=ms / 1000.0)
    except Exception:
        pass


class PerformanceScreen(Screen):
    """Modern Profile & Stats Hub: RxBank ID Card, Stats, Vault, About Developer & Settings."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.vib_btns = {}
        self._suppress_switch = False
        self._build_ui()

    def _build_ui(self):
        root = BoxLayout(orientation="vertical")
        scroll = ScrollView(do_scroll_x=False, bar_width=dp(3))
        self.content = BoxLayout(
            orientation="vertical",
            padding=[ui_kit.METRICS["pad_screen"], dp(14), ui_kit.METRICS["pad_screen"], dp(22)],
            spacing=ui_kit.METRICS["gap_md"],
            size_hint_y=None,
        )
        self.content.bind(minimum_height=self.content.setter("height"))

        # 1. RXBANK STUDENT ID CARD (HeroCard)
        id_card = ui_kit.HeroCard(size_hint_y=None, height=dp(156))

        brand_row = BoxLayout(size_hint_y=None, height=dp(24))
        brand_lbl = Label(
            text="RxBank",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h3"],
            color=ui_kit.COLORS["lime"],
            halign="left",
            valign="middle",
        )
        brand_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        self.id_role_lbl = Label(
            text="0 XP  •  PHARMA ID",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["white_soft"],
            halign="right",
            valign="middle",
        )
        self.id_role_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        brand_row.add_widget(brand_lbl)
        brand_row.add_widget(self.id_role_lbl)

        user_row = BoxLayout(size_hint_y=None, height=dp(58), spacing=dp(12))
        self.profile_avatar_btn = AvatarButton(badge_size=dp(54))
        def _on_av_picked(new_id):
            self.profile_avatar_btn.set_avatar(new_id)
            try:
                if self.manager and self.manager.has_screen("home"):
                    hs = self.manager.get_screen("home")
                    if hasattr(hs, "home_avatar_btn"):
                        hs.home_avatar_btn.set_avatar(new_id)
            except Exception:
                pass
        self.profile_avatar_btn.bind(on_release=lambda *_: open_avatar_picker(on_selected=_on_av_picked))
        user_row.add_widget(self.profile_avatar_btn)
        u_txt = BoxLayout(orientation="vertical", spacing=dp(2))
        self.id_name_lbl = Label(
            text="Student",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h2"],
            color=ui_kit.COLORS["white"],
            halign="left",
            valign="bottom",
            shorten=True,
            shorten_from="right",
        )
        self.id_name_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        self.id_user_lbl = Label(
            text="@rxbank_user",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_sub"],
            color=ui_kit.COLORS["white_soft"],
            halign="left",
            valign="top",
            shorten=True,
            shorten_from="right",
        )
        self.id_user_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        u_txt.add_widget(self.id_name_lbl)
        u_txt.add_widget(self.id_user_lbl)

        edit_btn = ui_kit.PillButton(
            text="Edit",
            size_hint_x=None,
            width=dp(82),
            height=dp(36),
        )
        edit_btn.bind(on_release=lambda *_: open_profile_popup(on_saved=lambda *a: self.on_pre_enter()))
        user_row.add_widget(u_txt)
        user_row.add_widget(edit_btn)

        id_foot = Label(
            text="RxBank: Pharma Quiz  •  Verified Offline Profile",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["white_soft"],
            halign="left",
            valign="bottom",
            size_hint_y=None,
            height=dp(20),
        )
        id_foot.bind(size=lambda w, s: setattr(w, "text_size", s))

        id_card.add_widget(brand_row)
        id_card.add_widget(user_row)
        id_card.add_widget(id_foot)
        self.content.add_widget(id_card)

        # 2. PERFORMANCE STATS SECTION
        self.content.add_widget(self._section_title("Performance Stats"))

        stats_grid = GridLayout(cols=3, spacing=dp(8), size_hint_y=None, height=dp(86))
        self.stat_att_val, att_tile = self._stat_tile("Attempted", "0", ui_kit.COLORS["blue_dark"])
        self.stat_acc_val, acc_tile = self._stat_tile("Accuracy", "0%", ui_kit.COLORS["success"])
        self.stat_rw_val, rw_tile = self._stat_tile("Right / Wrong", "0 / 0", ui_kit.COLORS["warning"])
        stats_grid.add_widget(att_tile)
        stats_grid.add_widget(acc_tile)
        stats_grid.add_widget(rw_tile)
        self.content.add_widget(stats_grid)

        # Subject breakdown card
        self.subj_card = ui_kit.ElevatedCard(
            orientation="vertical",
            padding=dp(14),
            spacing=dp(8),
            size_hint_y=None,
        )
        self.subj_card.bind(minimum_height=self.subj_card.setter("height"))
        self.content.add_widget(self.subj_card)

        # 3. STUDY VAULT & REPORTS
        self.content.add_widget(self._section_title("Study Vault & Reports"))

        self.saved_sub_lbl, saved_row = self._menu_row(
            "Saved Notes (MCQ)", "Offline exported MCQ sheets", "bookmark",
            ui_kit.COLORS["lime_soft"], ui_kit.COLORS["lime_dark"],
            lambda *_: goto(self.manager, "saved_notes", "left"),
        )
        _, theory_row = self._menu_row(
            "Theory Notes", "Detailed subject-wise pharmacy theory", "book",
            ui_kit.COLORS["blue_soft"], ui_kit.COLORS["blue_dark"],
            self._open_theory_notes,
        )
        self.rep_sub_lbl, rep_row = self._menu_row(
            "Reported MCQs", "View your flagged questions", "warning",
            ui_kit.COLORS["danger_soft"], ui_kit.COLORS["danger"],
            self._open_reported_popup,
        )
        self.content.add_widget(saved_row)
        self.content.add_widget(theory_row)
        self.content.add_widget(rep_row)

        # 4. ABOUT DEVELOPER
        self.content.add_widget(self._section_title("About"))
        _, about_row = self._menu_row(
            "About Developer", "Prabhjot Singh  •  RxBank: Pharma Quiz", "info",
            ui_kit.COLORS["warning_soft"], ui_kit.COLORS["warning"],
            lambda *_: goto(self.manager, "about_author", "left"),
        )
        self.content.add_widget(about_row)

        # 5. SETTINGS (Dark Mode + Vibration Toggle & Intensity)
        self.content.add_widget(self._section_title("Settings"))

        set_card = ui_kit.ElevatedCard(
            orientation="vertical",
            padding=dp(14),
            spacing=dp(12),
            size_hint_y=None,
        )
        set_card.bind(minimum_height=set_card.setter("height"))

        # Dark Mode Row
        dm_row = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(10))
        dm_txt = BoxLayout(orientation="vertical")
        dm_t = Label(
            text="Dark Mode",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h3"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="bottom",
        )
        dm_t.bind(size=lambda w, s: setattr(w, "text_size", s))
        dm_s = Label(
            text="Switch app theme (applies across screens)",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="top",
        )
        dm_s.bind(size=lambda w, s: setattr(w, "text_size", s))
        dm_txt.add_widget(dm_t)
        dm_txt.add_widget(dm_s)
        self.dark_switch = ui_kit.ModernSwitch(size_hint=(None, None), size=(dp(56), dp(38)))
        self.dark_switch.bind(active=self._on_dark_toggle)
        dm_row.add_widget(dm_txt)
        dm_row.add_widget(self.dark_switch)
        set_card.add_widget(dm_row)

        # Wrong-Answer Vibration Row
        vb_row = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(10))
        vb_txt = BoxLayout(orientation="vertical")
        vb_t = Label(
            text="Wrong-Answer Vibration",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h3"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="bottom",
        )
        vb_t.bind(size=lambda w, s: setattr(w, "text_size", s))
        vb_s = Label(
            text="Haptic buzz when you tap a wrong option",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="top",
        )
        vb_s.bind(size=lambda w, s: setattr(w, "text_size", s))
        vb_txt.add_widget(vb_t)
        vb_txt.add_widget(vb_s)
        self.vib_switch = ui_kit.ModernSwitch(size_hint=(None, None), size=(dp(56), dp(38)))
        self.vib_switch.bind(active=self._on_vib_toggle)
        vb_row.add_widget(vb_txt)
        vb_row.add_widget(self.vib_switch)
        set_card.add_widget(vb_row)

        # Vibration Intensity Selector
        int_lbl = Label(
            text="Vibration Intensity (tap to test)",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(18),
        )
        int_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        set_card.add_widget(int_lbl)

        int_row = GridLayout(cols=3, spacing=dp(8), size_hint_y=None, height=dp(36))
        for key, label in (("light", "Light"), ("medium", "Medium"), ("strong", "Strong")):
            btn = Button(
                text=label,
                font_name=ui_kit.FONT_BOLD,
                font_size=ui_kit.METRICS["font_sub"],
                background_normal="",
                background_color=ui_kit.COLORS.get("border", (0.88, 0.91, 0.95, 1)),
                color=ui_kit.COLORS["text"],
            )
            btn.bind(on_release=lambda _b, k=key: self._set_vib_strength(k))
            self.vib_btns[key] = btn
            int_row.add_widget(btn)
        set_card.add_widget(int_row)

        self.content.add_widget(set_card)

        scroll.add_widget(self.content)
        root.add_widget(scroll)
        self.add_widget(root)

    def _section_title(self, text):
        lbl = Label(
            text=text,
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h2"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(26),
        )
        lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        return lbl

    def _stat_tile(self, title, val, accent):
        card = ui_kit.ElevatedCard(
            orientation="vertical",
            padding=[dp(10), dp(12), dp(10), dp(12)],
            spacing=dp(4),
            size_hint_y=None,
            height=dp(86),
        )
        v_lbl = Label(
            text=val,
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h2"],
            color=accent,
            halign="center",
            valign="middle",
        )
        t_lbl = Label(
            text=title,
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"],
            halign="center",
            valign="middle",
            size_hint_y=None,
            height=dp(18),
        )
        card.add_widget(v_lbl)
        card.add_widget(t_lbl)
        return v_lbl, card

    def _menu_row(self, title, subtitle, icon, bg_c, ic_c, callback):
        card = _ClickableCard(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(66),
            padding=[dp(14), dp(10), dp(14), dp(10)],
            spacing=dp(12),
        )
        card.add_widget(ui_kit.IconBadge(icon=icon, bg_color=bg_c, icon_color=ic_c, badge_size=dp(40)))
        txt = BoxLayout(orientation="vertical", spacing=dp(2))
        t_lbl = Label(
            text=title,
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h3"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="bottom",
        )
        t_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        s_lbl = Label(
            text=subtitle,
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_sub"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="top",
            shorten=True,
            shorten_from="right",
        )
        s_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        txt.add_widget(t_lbl)
        txt.add_widget(s_lbl)
        arrow = Label(
            text=">",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h2"],
            color=ui_kit.COLORS["muted"],
            size_hint_x=None,
            width=dp(22),
            halign="right",
            valign="middle",
        )
        card.add_widget(txt)
        card.add_widget(arrow)
        card.bind(on_release=callback)
        return s_lbl, card

    def on_pre_enter(self, *args):
        try:
            if hasattr(self, 'profile_avatar_btn'):
                self.profile_avatar_btn.set_avatar(get_selected_avatar_id())
            if hasattr(self, 'id_role_lbl'):
                self.id_role_lbl.text = f"{_current_user_xp()} XP  •  PHARMA ID"
        except Exception:
            pass
        # 1. Profile ID Card
        try:
            prof = get_user_profile()
            if isinstance(prof, dict):
                name = (prof.get("display_name") or prof.get("name") or "Student").strip()
                uname = (prof.get("username") or prof.get("user_id") or name.lower().replace(" ", "_")).strip()
            elif isinstance(prof, (tuple, list)) and prof:
                name = str(prof[0] or "Student").strip()
                uname = str(prof[1] if len(prof) > 1 and prof[1] else name.lower().replace(" ", "_")).strip()
            else:
                name, uname = "Student", "rxbank_user"
        except Exception:
            name, uname = "Student", "rxbank_user"

        self.id_name_lbl.text = name
        self.id_user_lbl.text = f"@{uname.lstrip('@')}"

        # 2. Performance Stats + Vault counts
        self._load_stats_and_counts()

        # 3. Settings state
        self._suppress_switch = True
        self.dark_switch.active = (get_app_setting("dark_mode", "0") == "1") or bool(THEME.get("dark"))
        self.vib_switch.active = get_app_setting("vib_enabled", "1") == "1"
        self._suppress_switch = False
        self._refresh_vib_styles(get_app_setting("vib_strength", "medium"))

    def _load_stats_and_counts(self):
        tot_att = tot_corr = tot_wrong = 0
        s_rows = []
        saved_cnt = rep_cnt = 0

        if os.path.exists(USER_DB_PATH):
            conn = sqlite3.connect(USER_DB_PATH)
            try:
                _ensure_stats_schema(conn)
                s_rows = conn.execute(
                    "SELECT subject_name, attempted, correct, wrong FROM Subject_Stats ORDER BY attempted DESC"
                ).fetchall()
                for _, a, c, w in s_rows:
                    tot_att += int(a or 0)
                    tot_corr += int(c or 0)
                    tot_wrong += int(w if w is not None else max(int(a or 0) - int(c or 0), 0))
                try:
                    saved_cnt = conn.execute("SELECT COUNT(*) FROM Saved_Notes").fetchone()[0]
                except Exception:
                    saved_cnt = 0
                try:
                    rep_cnt = conn.execute("SELECT COUNT(*) FROM Reported_MCQs").fetchone()[0]
                except Exception:
                    rep_cnt = 0
            finally:
                conn.close()

        acc = (tot_corr / tot_att) * 100.0 if tot_att > 0 else 0.0
        self.stat_att_val.text = str(tot_att)
        self.stat_acc_val.text = f"{acc:.0f}%"
        self.stat_rw_val.text = f"{tot_corr} / {tot_wrong}"

        self.saved_sub_lbl.text = f"{saved_cnt} saved MCQ sheets" if saved_cnt else "Offline exported MCQ sheets"
        self.rep_sub_lbl.text = f"{rep_cnt} reported MCQs" if rep_cnt else "No MCQs reported yet"

        # Top 4 subject breakdown bars
        self.subj_card.clear_widgets()
        hdr = Label(
            text="Subject Accuracy",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h3"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(22),
        )
        hdr.bind(size=lambda w, s: setattr(w, "text_size", s))
        self.subj_card.add_widget(hdr)

        active_rows = [r for r in s_rows if int(r[1] or 0) > 0][:4]
        if not active_rows:
            empty = Label(
                text="Attempt a quiz to see your subject-wise accuracy bars here.",
                font_name=ui_kit.FONT_REGULAR,
                font_size=ui_kit.METRICS["font_sub"],
                color=ui_kit.COLORS["subtext"],
                halign="left",
                valign="middle",
                size_hint_y=None,
                height=dp(28),
            )
            empty.bind(size=lambda w, s: setattr(w, "text_size", s))
            self.subj_card.add_widget(empty)
        else:
            for subj, a, c, _ in active_rows:
                pct = (int(c or 0) / int(a)) * 100.0
                row = BoxLayout(size_hint_y=None, height=dp(20))
                nl = Label(
                    text=str(subj or "General"),
                    font_name=ui_kit.FONT_REGULAR,
                    font_size=ui_kit.METRICS["font_sub"],
                    color=ui_kit.COLORS["text"],
                    halign="left",
                    shorten=True,
                    shorten_from="right",
                )
                nl.bind(size=lambda w, s: setattr(w, "text_size", s))
                pl = Label(
                    text=f"{pct:.0f}% ({int(c or 0)}/{int(a)})",
                    font_name=ui_kit.FONT_BOLD,
                    font_size=ui_kit.METRICS["font_tiny"],
                    color=ui_kit.COLORS["subtext"],
                    size_hint_x=None,
                    width=dp(90),
                    halign="right",
                )
                pl.bind(size=lambda w, s: setattr(w, "text_size", s))
                row.add_widget(nl)
                row.add_widget(pl)
                self.subj_card.add_widget(row)
                bar_col = ui_kit.COLORS["success"] if pct >= 70 else (ui_kit.COLORS["warning"] if pct >= 45 else ui_kit.COLORS["danger"])
                self.subj_card.add_widget(ui_kit.ThinProgressBar(value=pct, fill_color=bar_col))

    def _on_dark_toggle(self, instance, active):
        if self._suppress_switch:
            return
        set_app_setting("dark_mode", "1" if active else "0")
        sync_theme()

    def _on_vib_toggle(self, instance, active):
        if self._suppress_switch:
            return
        set_app_setting("vib_enabled", "1" if active else "0")
        if active:
            trigger_wrong_vibration()

    def _set_vib_strength(self, key):
        set_app_setting("vib_strength", key)
        self._refresh_vib_styles(key)
        trigger_wrong_vibration(force_strength=key)

    def _refresh_vib_styles(self, active_key):
        for k, btn in self.vib_btns.items():
            if k == active_key:
                btn.background_color = ui_kit.COLORS["hero_bg"]
                btn.color = ui_kit.COLORS["white"]
            else:
                btn.background_color = ui_kit.COLORS.get("border", (0.88, 0.91, 0.95, 1))
                btn.color = ui_kit.COLORS["text"]

    def _open_theory_notes(self, instance):
        self.manager.get_screen("theory_notes").back_screen = self.name
        goto(self.manager, "theory_notes", "left")

    def _open_reported_popup(self, instance):
        box = BoxLayout(orientation="vertical", padding=dp(12), spacing=dp(10))
        scroll = ScrollView()
        lst = BoxLayout(orientation="vertical", spacing=dp(8), size_hint_y=None)
        lst.bind(minimum_height=lst.setter("height"))

        rows = []
        if os.path.exists(USER_DB_PATH):
            try:
                conn = sqlite3.connect(USER_DB_PATH)
                try:
                    rows = conn.execute(
                        "SELECT question_key, reasons, status, synced FROM Reported_MCQs ORDER BY id DESC LIMIT 30"
                    ).fetchall()
                finally:
                    conn.close()
            except Exception:
                rows = []

        if not rows:
            lst.add_widget(
                Label(
                    text="You haven't reported any MCQs yet.",
                    font_name=ui_kit.FONT_REGULAR,
                    font_size=ui_kit.METRICS["font_body"],
                    color=ui_kit.COLORS["white"],
                    size_hint_y=None,
                    height=dp(44),
                )
            )
        else:
            for qkey, reasons, status, synced in rows:
                sync_txt = "Synced" if synced else "Pending sync"
                lbl = Label(
                    text=f"• {str(qkey)[:48]}\n  Reason: {reasons or 'Flagged'} ({sync_txt})",
                    font_name=ui_kit.FONT_REGULAR,
                    font_size=ui_kit.METRICS["font_sub"],
                    color=ui_kit.COLORS["white"],
                    halign="left",
                    valign="top",
                    size_hint_y=None,
                    height=dp(48),
                )
                lbl.bind(size=lambda w, s: setattr(w, "text_size", (s[0], None)))
                lst.add_widget(lbl)

        scroll.add_widget(lst)
        close_btn = ui_kit.PillButton(text="Close", height=dp(40))
        box.add_widget(scroll)
        box.add_widget(close_btn)
        pop = Popup(title=f"Reported MCQs ({len(rows)})", content=box, size_hint=(0.9, 0.72))
        close_btn.bind(on_release=pop.dismiss)
        pop.open()


class LeaderboardScreen(Screen):
    """Modern ui_kit Leaderboard (Light & Dark Mode ready)."""

    LEADERBOARD_URL = "https://Happysingh.pythonanywhere.com/api/leaderboard"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.period = "all_time"

        root = BoxLayout(
            orientation="vertical",
            padding=[ui_kit.METRICS["pad_screen"], dp(12), ui_kit.METRICS["pad_screen"], dp(14)],
            spacing=dp(10),
        )
        self.card = root
        self.card.refresh = lambda *a: None

        # Top Bar
        bar = ui_kit.ElevatedCard(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(58),
            padding=[dp(10), dp(8), dp(12), dp(8)],
            spacing=dp(10),
            radius=dp(16),
        )
        back_btn = ui_kit.PillButton(
            text="< Back",
            size_hint_x=None,
            width=dp(92),
            height=dp(38),
        )
        back_btn.bind(on_release=lambda x: go_back(self.manager, fallback="home"))

        title_col = BoxLayout(orientation="vertical", spacing=dp(1))
        self.head = Label(
            text="Leaderboard",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h2"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="bottom",
            shorten=True,
            shorten_from="right",
        )
        self.head.bind(size=lambda w, s: setattr(w, "text_size", s))

        self.sub_head = Label(
            text="All-Time Rankings",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="top",
            shorten=True,
            shorten_from="right",
        )
        self.sub_head.bind(size=lambda w, s: setattr(w, "text_size", s))

        title_col.add_widget(self.head)
        title_col.add_widget(self.sub_head)
        bar.add_widget(back_btn)
        bar.add_widget(title_col)
        root.add_widget(bar)

        # Period Tabs
        tabs = BoxLayout(size_hint_y=None, height=dp(42), spacing=dp(8))
        self.tab_all = _ChipBtn(
            bg_rgba=ui_kit.COLORS["hero_bg"],
            fg_rgba=ui_kit.COLORS["white"],
            text="All-Time",
            font_size=ui_kit.METRICS["font_sub"],
        )
        self.tab_week = _ChipBtn(
            bg_rgba=ui_kit.COLORS["card"],
            fg_rgba=ui_kit.COLORS["text"],
            text="Last Week",
            font_size=ui_kit.METRICS["font_sub"],
        )
        self.tab_all.bind(on_release=lambda x: self.load_board("all_time"))
        self.tab_week.bind(on_release=lambda x: self.load_board("weekly"))
        tabs.add_widget(self.tab_all)
        tabs.add_widget(self.tab_week)
        root.add_widget(tabs)

        # Status Label
        self.status_lbl = Label(
            text="",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(24),
        )
        self.status_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        root.add_widget(self.status_lbl)

        # Scrollable Rankings
        scroll = ScrollView(do_scroll_x=False, bar_width=dp(3))
        self.list_box = BoxLayout(
            orientation="vertical",
            spacing=dp(10),
            size_hint_y=None,
            padding=[0, dp(2), 0, dp(14)],
        )
        self.list_box.bind(minimum_height=self.list_box.setter("height"))
        scroll.add_widget(self.list_box)
        root.add_widget(scroll)

        self.add_widget(root)

    def _add_msg_card(self, title_txt, sub_txt, show_retry=False):
        card = ui_kit.ElevatedCard(
            orientation="vertical",
            size_hint_y=None,
            padding=dp(16),
            spacing=dp(8),
            radius=dp(16),
        )
        card.bind(minimum_height=card.setter("height"))
        t = Label(
            text=title_txt,
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h3"],
            color=ui_kit.COLORS["text"],
            halign="center",
            valign="middle",
            size_hint_y=None,
            height=dp(26),
        )
        t.bind(size=lambda w, s: setattr(w, "text_size", s))
        s = Label(
            text=sub_txt,
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"],
            halign="center",
            valign="top",
            size_hint_y=None,
        )
        s.bind(
            width=lambda w, val: setattr(w, "text_size", (val, None)),
            texture_size=lambda w, val: setattr(w, "height", max(val[1] + dp(4), dp(24))),
        )
        card.add_widget(t)
        card.add_widget(s)
        if show_retry:
            retry_btn = ui_kit.PillButton(
                text="Tap to Retry",
                size_hint_y=None,
                height=dp(44),
            )
            retry_btn.bind(on_release=lambda x: self.load_board(self.period))
            card.add_widget(retry_btn)
        self.list_box.add_widget(card)

    def on_pre_enter(self):
        sync_theme()
        self.head.color = ui_kit.COLORS["text"]
        self.sub_head.color = ui_kit.COLORS["subtext"]
        self.status_lbl.color = ui_kit.COLORS["subtext"]
        self.load_board(self.period)

    def load_board(self, period):
        self.period = period
        amber = ui_kit.COLORS.get("warning", (0.85, 0.52, 0.1, 1))
        idle_bg = ui_kit.COLORS["card"]
        idle_fg = ui_kit.COLORS["text"]

        self.tab_all.set_style(
            ui_kit.COLORS["hero_bg"] if period == "all_time" else idle_bg,
            ui_kit.COLORS["white"] if period == "all_time" else idle_fg,
        )
        self.tab_week.set_style(
            amber if period == "weekly" else idle_bg,
            ui_kit.COLORS["white"] if period == "weekly" else idle_fg,
        )
        self.sub_head.text = "Last 7 Days Rankings" if period == "weekly" else "All-Time Rankings"
        self.list_box.clear_widgets()

        if "YOUR_USERNAME" in self.LEADERBOARD_URL:
            self.status_lbl.text = "Leaderboard API not configured."
            self._add_msg_card(
                "API Not Configured",
                "Set LEADERBOARD_URL once your API is live on PythonAnywhere.",
            )
            return

        self.status_lbl.text = "Loading rankings..."
        req_period = period

        def _worker():
            try:
                url = f"{self.LEADERBOARD_URL}?type={req_period}"
                req = urllib.request.Request(url, headers={"User-Agent": "RxBankApp/1.0"})
                with urllib.request.urlopen(req, timeout=20, context=_get_ssl_context()) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                entries = payload.get("entries", [])
                Clock.schedule_once(lambda dt: self._render_board(req_period, entries, None), 0)
            except Exception as e:
                err_msg = str(e)
                Clock.schedule_once(lambda dt: self._render_board(req_period, None, err_msg), 0)

        threading.Thread(target=_worker, daemon=True).start()

    def _render_board(self, period, entries, err_msg):
        if period != self.period:
            return
        self.list_box.clear_widgets()
        if err_msg is not None:
            self.status_lbl.text = "Connection error"
            self._add_msg_card("Could Not Load Leaderboard", err_msg, show_retry=True)
            return

        self.status_lbl.text = f"Showing Top {len(entries)} ({'Last 7 Days' if period == 'weekly' else 'All-Time'})"
        if not entries:
            self._add_msg_card("No Scores Yet", "Complete a quiz to appear on the leaderboard!")
            return

        for item in entries:
            rank = int(item.get("rank", 0))
            name = str(item.get("display_name", "Student"))
            score = item.get("score", 0)

            if rank == 1:
                bg_c = (0.98, 0.88, 0.55, 1)
                fg_c = (0.52, 0.34, 0.02, 1)
            elif rank == 2:
                bg_c = ui_kit.COLORS["blue_soft"]
                fg_c = ui_kit.COLORS["blue_dark"]
            elif rank == 3:
                bg_c = ui_kit.COLORS["lime_soft"]
                fg_c = ui_kit.COLORS["lime_dark"]
            else:
                bg_c = ui_kit.COLORS["bg"]
                fg_c = ui_kit.COLORS["subtext"]

            row = ui_kit.ElevatedCard(
                orientation="horizontal",
                size_hint_y=None,
                height=dp(64),
                padding=[dp(12), dp(8), dp(14), dp(8)],
                spacing=dp(12),
                radius=dp(16),
            )
            rank_badge = _ChipBtn(
                bg_rgba=bg_c,
                fg_rgba=fg_c,
                text=f"#{rank}",
                size_hint_x=None,
                width=dp(52),
                font_size=ui_kit.METRICS["font_sub"],
                radius=dp(12),
            )
            name_lbl = Label(
                text=name,
                font_name=ui_kit.FONT_BOLD,
                font_size=ui_kit.METRICS["font_h3"],
                color=ui_kit.COLORS["text"],
                halign="left",
                valign="middle",
                shorten=True,
                shorten_from="right",
            )
            name_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))

            pts_lbl = Label(
                text=f"{score} pts",
                font_name=ui_kit.FONT_BOLD,
                font_size=ui_kit.METRICS["font_sub"],
                color=ui_kit.COLORS["blue"],
                halign="right",
                valign="middle",
                size_hint_x=None,
                width=dp(88),
            )
            pts_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))

            row.add_widget(rank_badge)
            row.add_widget(name_lbl)
            row.add_widget(pts_lbl)
            self.list_box.add_widget(row)

# --- MAIN APP ---
# --- SCREEN 9: ABOUT AUTHOR ---

class TheoryNotesScreen(Screen):
    """3-Level (Subject > Unit > Topic) offline Theory Notes library (Light & Dark ready)."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.back_screen = "subjects"
        self.all_notes = []
        self.progress_map = {}   # note_id -> (is_read, is_bookmarked)
        self.level = "subjects"  # "subjects" | "units" | "topics"
        self.sel_cat_id = None
        self.sel_cat_name = ""
        self.sel_subcat_id = None
        self.sel_subcat_name = ""
        self.show_pdfs = False
        self.search_query = ""

        root = BoxLayout(
            orientation="vertical",
            padding=[ui_kit.METRICS["pad_screen"], dp(12), ui_kit.METRICS["pad_screen"], dp(14)],
            spacing=dp(10),
        )
        self.card = root
        self.card.refresh = lambda *a: None

        # Top Bar
        top = ui_kit.ElevatedCard(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(58),
            padding=[dp(10), dp(8), dp(12), dp(8)],
            spacing=dp(10),
            radius=dp(16),
        )
        back_btn = ui_kit.PillButton(
            text="< Back",
            size_hint_x=None,
            width=dp(92),
            height=dp(38),
        )
        back_btn.bind(on_release=self._on_back)

        title_col = BoxLayout(orientation="vertical", spacing=dp(1))
        self.hdr = Label(
            text="Theory Notes",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h2"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="bottom",
            shorten=True,
            shorten_from="right",
        )
        self.hdr.bind(size=lambda w, s: setattr(w, "text_size", s))

        self.sub_hdr = Label(
            text="Offline Chapter Library",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="top",
            shorten=True,
            shorten_from="right",
        )
        self.sub_hdr.bind(size=lambda w, s: setattr(w, "text_size", s))

        title_col.add_widget(self.hdr)
        title_col.add_widget(self.sub_hdr)

        self.bm_filter_btn = _ChipBtn(
            bg_rgba=ui_kit.COLORS["bg"],
            fg_rgba=ui_kit.COLORS["text"],
            text="PDFs",
            size_hint_x=None,
            width=dp(72),
            font_size=ui_kit.METRICS["font_tiny"],
            radius=dp(12),
        )
        self.bm_filter_btn.bind(on_release=self._toggle_pdf_view)

        top.add_widget(back_btn)
        top.add_widget(title_col)
        top.add_widget(self.bm_filter_btn)
        root.add_widget(top)

        # Search Bar
        self.search_inp = TextInput(
            hint_text="Search any topic, unit, or subject...",
            multiline=False,
            size_hint_y=None,
            height=dp(44),
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_sub"],
            background_normal="",
            background_active="",
            background_color=ui_kit.COLORS["card"],
            foreground_color=ui_kit.COLORS["text"],
            hint_text_color=ui_kit.COLORS["subtext"],
            cursor_color=ui_kit.COLORS["blue"],
            padding=[dp(12), dp(11), dp(12), dp(10)],
        )
        self.search_inp.bind(text=self._on_search)
        root.add_widget(self.search_inp)

        # Scrollable list
        scroll = ScrollView(do_scroll_x=False, bar_width=dp(3))
        self.list_box = BoxLayout(
            orientation="vertical",
            spacing=dp(10),
            size_hint_y=None,
            padding=[0, dp(2), 0, dp(14)],
        )
        self.list_box.bind(minimum_height=self.list_box.setter("height"))
        scroll.add_widget(self.list_box)
        root.add_widget(scroll)

        self.add_widget(root)

    def on_pre_enter(self):
        sync_theme()
        self.hdr.color = ui_kit.COLORS["text"]
        self.sub_hdr.color = ui_kit.COLORS["subtext"]
        self.search_inp.background_color = ui_kit.COLORS["card"]
        self.search_inp.foreground_color = ui_kit.COLORS["text"]
        self.search_inp.hint_text_color = ui_kit.COLORS["subtext"]
        self._style_bm_btn()
        self._load_notes()

    def _style_bm_btn(self):
        if self.show_pdfs:
            self.bm_filter_btn.set_style(ui_kit.COLORS["blue"], (1, 1, 1, 1))
        else:
            self.bm_filter_btn.set_style(ui_kit.COLORS["bg"], ui_kit.COLORS["text"])

    def _toggle_pdf_view(self, *args):
        self.show_pdfs = not self.show_pdfs
        self._style_bm_btn()
        self._render()

    def _open_pdf_file(self, pdf_path, btn):
        # 1. Android 10+ APK via androidstorage4kivy (requires shared URI)
        try:
            from androidstorage4kivy import SharedStorage, ShareSheet
            shared_uri = SharedStorage().copy_to_shared(pdf_path)
            if shared_uri:
                ShareSheet().view_file(shared_uri)
                return
        except Exception as e:
            print(f"[PDF Open] androidstorage4kivy skipped: {e}")

        # 2. Pydroid 3 / Android native PDF Intent via pyjnius
        try:
            from jnius import autoclass
            StrictMode = autoclass("android.os.StrictMode")
            StrictMode.disableDeathOnFileUriExposure()
            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            Intent = autoclass("android.content.Intent")
            Uri = autoclass("android.net.Uri")
            File = autoclass("java.io.File")
            intent = Intent(Intent.ACTION_VIEW)
            intent.setDataAndType(Uri.fromFile(File(pdf_path)), "application/pdf")
            intent.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_GRANT_READ_URI_PERMISSION)
            PythonActivity.mActivity.startActivity(intent)
            return
        except Exception as e:
            print(f"[PDF Open] jnius fallback skipped: {e}")

        btn.text = "In Download"
        Clock.schedule_once(lambda dt: setattr(btn, "text", "Open"), 2.5)

    def _delete_pdf_file(self, pdf_path):
        try:
            if os.path.isfile(pdf_path):
                os.remove(pdf_path)
        except Exception as e:
            print(f"[PDF Delete] Error: {e}")
        self._render()

    def _render_pdfs(self):
        pdf_dir = "/storage/emulated/0/Download/RxBank_PDFs"
        files = []
        if os.path.isdir(pdf_dir):
            for fn in os.listdir(pdf_dir):
                if fn.lower().endswith(".pdf"):
                    fp = os.path.join(pdf_dir, fn)
                    if os.path.isfile(fp):
                        if self.search_query and self.search_query not in fn.lower():
                            continue
                        files.append((os.path.getmtime(fp), fn, fp, os.path.getsize(fp)))
        files.sort(reverse=True)

        self.hdr.text = "Downloaded PDFs"
        self.sub_hdr.text = f"{len(files)} PDF{'s' if len(files) != 1 else ''}  •  RxBank_PDFs"
        if not files:
            self._add_empty("No Downloaded PDFs", "Open any theory note and tap Download PDF.")
            return

        for _, fn, fp, sz in files:
            clean_name = os.path.splitext(fn)[0].replace("_", " ").strip()
            kb = max(1, int(sz / 1024))
            card = ui_kit.ElevatedCard(
                orientation="horizontal",
                size_hint_y=None,
                height=dp(78),
                padding=[dp(12), dp(10), dp(12), dp(10)],
                spacing=dp(10),
                radius=dp(16),
            )
            badge = ui_kit.IconBadge(
                icon="PDF",
                bg_color=(0.82, 0.24, 0.20, 0.16),
                icon_color=(0.76, 0.18, 0.16, 1),
                size=(dp(42), dp(42)),
            )
            col = BoxLayout(orientation="vertical", spacing=dp(2))
            t_lbl = Label(
                text=clean_name, font_name=ui_kit.FONT_BOLD, font_size=ui_kit.METRICS["font_h3"],
                color=ui_kit.COLORS["text"], halign="left", valign="bottom", shorten=True, shorten_from="right",
            )
            t_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
            s_lbl = Label(
                text=f"{kb} KB  •  Offline PDF", font_name=ui_kit.FONT_REGULAR, font_size=ui_kit.METRICS["font_tiny"],
                color=ui_kit.COLORS["subtext"], halign="left", valign="top", shorten=True, shorten_from="right",
            )
            s_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
            col.add_widget(t_lbl)
            col.add_widget(s_lbl)

            open_btn = ui_kit.PillButton(text="Open", size_hint_x=None, width=dp(90), height=dp(36))
            open_btn.bind(on_release=lambda x, p=fp, b=open_btn: self._open_pdf_file(p, b))

            del_btn = _ChipBtn(
                bg_rgba=(0.82, 0.24, 0.20, 0.16),
                fg_rgba=(0.76, 0.18, 0.16, 1),
                text="Del",
                size_hint_x=None,
                width=dp(52),
                font_size=ui_kit.METRICS["font_tiny"],
                radius=dp(12),
            )
            del_btn.bind(on_release=lambda x, p=fp: self._delete_pdf_file(p))

            card.add_widget(badge)
            card.add_widget(col)
            card.add_widget(open_btn)
            card.add_widget(del_btn)
            self.list_box.add_widget(card)

    def _on_back(self, *args):
        if self.show_pdfs:
            self.show_pdfs = False
            self._style_bm_btn()
            self._render()
            return
        if self.search_query:
            self.search_inp.text = ""
            return
        if self.level == "topics":
            self.level = "units"
            self.sel_subcat_id = None
            self.sel_subcat_name = ""
            self._render()
        elif self.level == "units":
            self.level = "subjects"
            self.sel_cat_id = None
            self.sel_cat_name = ""
            self._render()
        else:
            go_back(self.manager, fallback=self.back_screen)

    def _on_search(self, instance, value):
        self.search_query = (value or "").strip().lower()
        self._render()

    def _load_notes(self):
        self.all_notes = []
        self.progress_map = {}

        # 1. Load local read/bookmark state from user_data.db
        try:
            uconn = sqlite3.connect(USER_DB_PATH)
            uconn.execute(
                "CREATE TABLE IF NOT EXISTS Theory_Progress ("
                "note_id INTEGER PRIMARY KEY, is_read INTEGER NOT NULL DEFAULT 0, "
                "is_bookmarked INTEGER NOT NULL DEFAULT 0, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP)"
            )
            for nid, is_r, is_b in uconn.execute("SELECT note_id, is_read, is_bookmarked FROM Theory_Progress").fetchall():
                self.progress_map[nid] = (bool(is_r), bool(is_b))
            uconn.close()
        except Exception as e:
            print(f"[TheoryNotesScreen] Progress load error: {e}")

        # 2. Load notes joined with Categories, Subcategories, SubSubcategories + MCQ count
        conn = get_exam_conn()
        if conn:
            conn.row_factory = sqlite3.Row
            try:
                tbl = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='Theory_Notes'"
                ).fetchone()
                if tbl:
                    cols = {r[1] for r in conn.execute("PRAGMA table_info(Theory_Notes)").fetchall()}
                    has_hier = "subcat_id" in cols and "subsubcat_id" in cols
                    has_rt = "read_time_min" in cols
                    if has_hier:
                        rt_expr = "COALESCE(t.read_time_min, 3)" if has_rt else "3"
                        rows = conn.execute(
                            f"SELECT t.id, t.cat_id, t.subcat_id, t.subsubcat_id, t.title, t.content, "
                            f"t.is_premium, {rt_expr} AS read_time_min, "
                            f"COALESCE(c.name, 'General') AS subject, "
                            f"COALESCE(sc.name, 'General Chapters') AS unit, "
                            f"COALESCE(ssc.name, t.title) AS topic, "
                            f"(SELECT COUNT(*) FROM Questions q WHERE q.subsubcat_id = t.subsubcat_id) AS mcq_count "
                            f"FROM Theory_Notes t "
                            f"LEFT JOIN Categories c ON t.cat_id = c.id "
                            f"LEFT JOIN Subcategories sc ON t.subcat_id = sc.id "
                            f"LEFT JOIN SubSubcategories ssc ON t.subsubcat_id = ssc.id "
                            f"ORDER BY c.name ASC, sc.name ASC, t.id ASC"
                        ).fetchall()
                    else:
                        rows = conn.execute(
                            "SELECT t.id, t.cat_id, NULL AS subcat_id, NULL AS subsubcat_id, t.title, t.content, "
                            "t.is_premium, 3 AS read_time_min, "
                            "COALESCE(c.name, 'General') AS subject, "
                            "'General Chapters' AS unit, t.title AS topic, 0 AS mcq_count "
                            "FROM Theory_Notes t "
                            "LEFT JOIN Categories c ON t.cat_id = c.id "
                            "ORDER BY c.name ASC, t.id DESC"
                        ).fetchall()
                    self.all_notes = [dict(r) for r in rows]
            except Exception as e:
                print(f"[TheoryNotesScreen] Load error: {e}")
            finally:
                conn.close()

        self._render()

    def _filtered_notes(self):
        out = []
        for n in self.all_notes:
            if self.search_query:
                hay = f"{n.get('title', '')} {n.get('subject', '')} {n.get('unit', '')} {n.get('topic', '')}".lower()
                if self.search_query not in hay:
                    continue
            out.append(n)
        return out

    def _render(self):
        self.list_box.clear_widgets()
        if self.show_pdfs:
            self._render_pdfs()
            return
        notes = self._filtered_notes()

        # Search mode shows matching topic cards directly
        if self.search_query:
            self.hdr.text = "Search Results"
            self.sub_hdr.text = f"{len(notes)} note{'s' if len(notes) != 1 else ''} found"
            if not notes:
                self._add_empty("No Matching Notes", "Try another keyword or bookmark a chapter.")
                return
            for n in notes:
                self._add_topic_card(n, show_subject=True)
            return

        if not notes:
            self.hdr.text = "Theory Notes"
            self.sub_hdr.text = "0 chapters available"
            self._add_empty("No Theory Notes Yet", "Add chapters from Master App -> Theory Notes Injector.")
            return

        if self.level == "subjects":
            self.hdr.text = "Theory Notes"
            groups = {}
            for n in notes:
                key = (n["cat_id"], n["subject"])
                groups.setdefault(key, []).append(n)
            self.sub_hdr.text = f"{len(groups)} Subject{'s' if len(groups) != 1 else ''}  •  {len(notes)} Notes"
            for (cid, cname), items in groups.items():
                read_cnt = sum(1 for it in items if self.progress_map.get(it["id"], (False, False))[0])
                self._add_folder_card(
                    title=cname,
                    subtitle=f"{len(items)} Topic{'s' if len(items) != 1 else ''}  •  {read_cnt}/{len(items)} Read",
                    btn_text="Open",
                    on_tap=lambda x, c=cid, cn=cname: self._enter_subject(c, cn),
                )

        elif self.level == "units":
            self.hdr.text = self.sel_cat_name or "Units"
            sub_notes = [n for n in notes if n["cat_id"] == self.sel_cat_id]
            groups = {}
            for n in sub_notes:
                key = (n["subcat_id"], n["unit"])
                groups.setdefault(key, []).append(n)
            self.sub_hdr.text = f"{len(groups)} Unit{'s' if len(groups) != 1 else ''}  •  {len(sub_notes)} Notes"
            for (scid, scname), items in groups.items():
                read_cnt = sum(1 for it in items if self.progress_map.get(it["id"], (False, False))[0])
                self._add_folder_card(
                    title=scname,
                    subtitle=f"{len(items)} Note{'s' if len(items) != 1 else ''}  •  {read_cnt}/{len(items)} Read",
                    btn_text="Open",
                    on_tap=lambda x, s=scid, sn=scname: self._enter_unit(s, sn),
                )

        else:  # topics
            self.hdr.text = self.sel_subcat_name or "Topics"
            t_notes = [
                n for n in notes
                if n["cat_id"] == self.sel_cat_id and n["subcat_id"] == self.sel_subcat_id
            ]
            self.sub_hdr.text = f"{self.sel_cat_name}  •  {len(t_notes)} Note{'s' if len(t_notes) != 1 else ''}"
            for n in t_notes:
                self._add_topic_card(n, show_subject=False)

    def _enter_subject(self, cid, cname):
        self.sel_cat_id = cid
        self.sel_cat_name = cname
        self.level = "units"
        self._render()

    def _enter_unit(self, scid, scname):
        self.sel_subcat_id = scid
        self.sel_subcat_name = scname
        self.level = "topics"
        self._render()

    def _add_empty(self, title, subtitle):
        empty = ui_kit.ElevatedCard(
            orientation="vertical",
            size_hint_y=None,
            height=dp(136),
            padding=dp(18),
            spacing=dp(8),
            radius=dp(16),
        )
        badge = ui_kit.IconBadge(
            icon=ui_kit.ICONS.get("book", "B"),
            bg_color=ui_kit.COLORS["blue_soft"],
            icon_color=ui_kit.COLORS["blue_dark"],
            size=(dp(44), dp(44)),
            pos_hint={"center_x": 0.5},
        )
        e_t = Label(
            text=title, font_name=ui_kit.FONT_BOLD, font_size=ui_kit.METRICS["font_h3"],
            color=ui_kit.COLORS["text"], halign="center", valign="middle", size_hint_y=None, height=dp(24),
        )
        e_t.bind(size=lambda w, s: setattr(w, "text_size", s))
        e_s = Label(
            text=subtitle, font_name=ui_kit.FONT_REGULAR, font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"], halign="center", valign="top",
        )
        e_s.bind(size=lambda w, s: setattr(w, "text_size", s))
        empty.add_widget(badge)
        empty.add_widget(e_t)
        empty.add_widget(e_s)
        self.list_box.add_widget(empty)

    def _add_folder_card(self, title, subtitle, btn_text, on_tap):
        card = ui_kit.ElevatedCard(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(78),
            padding=[dp(12), dp(10), dp(12), dp(10)],
            spacing=dp(10),
            radius=dp(16),
        )
        badge = ui_kit.IconBadge(
            icon=ui_kit.ICONS.get("book", "B"),
            bg_color=ui_kit.COLORS["blue_soft"],
            icon_color=ui_kit.COLORS["blue_dark"],
            size=(dp(42), dp(42)),
        )
        col = BoxLayout(orientation="vertical", spacing=dp(2))
        t_lbl = Label(
            text=title, font_name=ui_kit.FONT_BOLD, font_size=ui_kit.METRICS["font_h3"],
            color=ui_kit.COLORS["text"], halign="left", valign="bottom", shorten=True, shorten_from="right",
        )
        t_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        s_lbl = Label(
            text=subtitle, font_name=ui_kit.FONT_REGULAR, font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"], halign="left", valign="top", shorten=True, shorten_from="right",
        )
        s_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        col.add_widget(t_lbl)
        col.add_widget(s_lbl)

        btn = ui_kit.PillButton(text=btn_text, size_hint_x=None, width=dp(84), height=dp(36))
        btn.bind(on_release=on_tap)

        card.add_widget(badge)
        card.add_widget(col)
        card.add_widget(btn)
        self.list_box.add_widget(card)

    def _add_topic_card(self, note, show_subject=False):
        is_read, is_bm = self.progress_map.get(note["id"], (False, False))
        rt = note.get("read_time_min") or 3
        mcqs = note.get("mcq_count") or 0
        meta_parts = []
        if show_subject:
            meta_parts.append(note.get("subject") or "General")
        meta_parts.append(f"{rt} min read")
        if mcqs > 0:
            meta_parts.append(f"{mcqs} MCQs")
        if is_read:
            meta_parts.append("Read")
        if is_bm:
            meta_parts.append("Saved")

        card = ui_kit.ElevatedCard(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(84),
            padding=[dp(12), dp(10), dp(12), dp(10)],
            spacing=dp(10),
            radius=dp(16),
        )
        badge_bg = (0.14, 0.62, 0.36, 0.18) if is_read else ui_kit.COLORS["blue_soft"]
        badge_fg = (0.10, 0.52, 0.28, 1) if is_read else ui_kit.COLORS["blue_dark"]
        badge = ui_kit.IconBadge(
            icon="OK" if is_read else ui_kit.ICONS.get("book", "B"),
            bg_color=badge_bg,
            icon_color=badge_fg,
            size=(dp(42), dp(42)),
        )
        col = BoxLayout(orientation="vertical", spacing=dp(2))
        t_lbl = Label(
            text=note.get("title", "Untitled"),
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h3"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="bottom",
            shorten=True,
            shorten_from="right",
        )
        t_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        s_lbl = Label(
            text="  •  ".join(meta_parts),
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="top",
            shorten=True,
            shorten_from="right",
        )
        s_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        col.add_widget(t_lbl)
        col.add_widget(s_lbl)

        open_btn = ui_kit.PillButton(text="Read", size_hint_x=None, width=dp(84), height=dp(36))
        open_btn.bind(on_release=lambda x, n=note: self._open_note(n))

        card.add_widget(badge)
        card.add_widget(col)
        card.add_widget(open_btn)
        self.list_box.add_widget(card)

    def _open_note(self, note):
        reader = self.manager.get_screen("theory_reader")
        reader.load_note(note)
        goto(self.manager, "theory_reader", "left")


class TheoryReaderScreen(Screen):
    """Dynamic block-based Theory Notes reader (JSON blocks + plain-text fallback, Light & Dark ready)."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.font_sp = 15
        self.current_note = None
        self.is_read = False
        self.is_bookmarked = False
        self._scalable_labels = []

        root = BoxLayout(
            orientation="vertical",
            padding=[ui_kit.METRICS["pad_screen"], dp(12), ui_kit.METRICS["pad_screen"], dp(12)],
            spacing=dp(10),
        )
        self.card = root
        self.card.refresh = lambda *a: None

        # Top Bar
        top = ui_kit.ElevatedCard(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(58),
            padding=[dp(10), dp(8), dp(10), dp(8)],
            spacing=dp(6),
            radius=dp(16),
        )
        back_btn = ui_kit.PillButton(
            text="< Back",
            size_hint_x=None,
            width=dp(84),
            height=dp(38),
        )
        back_btn.bind(on_release=lambda x: goto(self.manager, "theory_notes", "right"))

        title_col = BoxLayout(orientation="vertical", spacing=dp(1))
        self.hdr = Label(
            text="Theory Reader",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h3"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="bottom",
            shorten=True,
            shorten_from="right",
        )
        self.hdr.bind(size=lambda w, s: setattr(w, "text_size", s))

        self.sub_lbl = Label(
            text="SUBJECT",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["blue"],
            halign="left",
            valign="top",
            shorten=True,
            shorten_from="right",
        )
        self.sub_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        title_col.add_widget(self.hdr)
        title_col.add_widget(self.sub_lbl)

        self.btn_sm = _ChipBtn(
            bg_rgba=ui_kit.COLORS["bg"], fg_rgba=ui_kit.COLORS["text"],
            text="A-", size_hint_x=None, width=dp(40),
            font_size=ui_kit.METRICS["font_tiny"], radius=dp(10),
        )
        self.btn_lg = _ChipBtn(
            bg_rgba=ui_kit.COLORS["blue_soft"], fg_rgba=ui_kit.COLORS["blue_dark"],
            text="A+", size_hint_x=None, width=dp(40),
            font_size=ui_kit.METRICS["font_tiny"], radius=dp(10),
        )
        self.btn_bm = _ChipBtn(
            bg_rgba=ui_kit.COLORS["bg"], fg_rgba=ui_kit.COLORS["text"],
            text="Save", size_hint_x=None, width=dp(56),
            font_size=ui_kit.METRICS["font_tiny"], radius=dp(10),
        )
        self.btn_sm.bind(on_release=lambda x: self._change_font(-2))
        self.btn_lg.bind(on_release=lambda x: self._change_font(2))
        self.btn_bm.bind(on_release=self._toggle_bookmark)

        top.add_widget(back_btn)
        top.add_widget(title_col)
        top.add_widget(self.btn_sm)
        top.add_widget(self.btn_lg)
        top.add_widget(self.btn_bm)
        root.add_widget(top)

        # Scrollable Blocks Container
        self.scroll = ScrollView(do_scroll_x=False, bar_width=dp(4))
        self.blocks_box = BoxLayout(
            orientation="vertical",
            spacing=dp(12),
            size_hint_y=None,
            padding=[0, dp(2), 0, dp(16)],
        )
        self.blocks_box.bind(minimum_height=self.blocks_box.setter("height"))
        self.scroll.add_widget(self.blocks_box)
        root.add_widget(self.scroll)

        # Sticky Bottom Action Bar
        self.bottom_bar = ui_kit.ElevatedCard(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(56),
            padding=[dp(10), dp(8), dp(10), dp(8)],
            spacing=dp(10),
            radius=dp(16),
        )
        self.btn_pdf = ui_kit.PillButton(
            text="Download PDF",
            size_hint_x=0.48,
            height=dp(40),
        )
        self.btn_pdf.bind(on_release=self._on_download_pdf)

        self.btn_quiz = ui_kit.PillButton(
            text="Practice MCQs ->",
            size_hint_x=0.52,
            height=dp(40),
        )
        self.btn_quiz.bind(on_release=self._on_practice_mcqs)

        self.bottom_bar.add_widget(self.btn_pdf)
        self.bottom_bar.add_widget(self.btn_quiz)
        root.add_widget(self.bottom_bar)

        self.add_widget(root)

    def on_pre_enter(self):
        sync_theme()
        self.hdr.color = ui_kit.COLORS["text"]
        self.sub_lbl.color = ui_kit.COLORS["blue"]
        self.btn_sm.set_style(ui_kit.COLORS["bg"], ui_kit.COLORS["text"])
        self.btn_lg.set_style(ui_kit.COLORS["blue_soft"], ui_kit.COLORS["blue_dark"])
        self._style_bm_btn()
        if self.current_note:
            self._render_blocks()

    def load_note(self, note_or_title, subject=None, content=None):
        """Accepts a note dict (new) or (title, subject, content) for backward compatibility."""
        if isinstance(note_or_title, dict):
            self.current_note = dict(note_or_title)
        else:
            self.current_note = {
                "id": None,
                "title": note_or_title or "Theory Reader",
                "subject": subject or "General",
                "unit": "",
                "subsubcat_id": None,
                "content": content or "",
                "read_time_min": 3,
            }

        self.hdr.text = str(self.current_note.get("title") or "Theory Reader")
        subj = (self.current_note.get("subject") or "General").upper()
        unit = (self.current_note.get("unit") or "").strip()
        self.sub_lbl.text = f"{subj}  •  {unit}" if unit and unit != "General Chapters" else subj

        # Load read / bookmark state
        self.is_read = False
        self.is_bookmarked = False
        nid = self.current_note.get("id")
        if nid is not None:
            try:
                uconn = sqlite3.connect(USER_DB_PATH)
                row = uconn.execute(
                    "SELECT is_read, is_bookmarked FROM Theory_Progress WHERE note_id=?", (nid,)
                ).fetchone()
                uconn.close()
                if row:
                    self.is_read, self.is_bookmarked = bool(row[0]), bool(row[1])
            except Exception:
                pass
        self._style_bm_btn()

        # Show/hide Practice MCQs button based on linked subsubcat_id
        has_quiz = bool(self.current_note.get("subsubcat_id"))
        self.btn_quiz.disabled = not has_quiz
        self.btn_quiz.opacity = 1.0 if has_quiz else 0.45

        self.scroll.scroll_y = 1.0
        self._render_blocks()

    def _style_bm_btn(self):
        if self.is_bookmarked:
            self.btn_bm.text = "Saved"
            self.btn_bm.set_style(ui_kit.COLORS["blue"], (1, 1, 1, 1))
        else:
            self.btn_bm.text = "Save"
            self.btn_bm.set_style(ui_kit.COLORS["bg"], ui_kit.COLORS["text"])

    def _save_progress(self):
        nid = self.current_note.get("id") if self.current_note else None
        if nid is None:
            return
        try:
            uconn = sqlite3.connect(USER_DB_PATH)
            uconn.execute(
                "INSERT INTO Theory_Progress (note_id, is_read, is_bookmarked, updated_at) "
                "VALUES (?, ?, ?, CURRENT_TIMESTAMP) "
                "ON CONFLICT(note_id) DO UPDATE SET "
                "is_read=excluded.is_read, is_bookmarked=excluded.is_bookmarked, updated_at=CURRENT_TIMESTAMP",
                (nid, 1 if self.is_read else 0, 1 if self.is_bookmarked else 0),
            )
            uconn.commit()
            uconn.close()
        except Exception as e:
            print(f"[TheoryReaderScreen] Progress save error: {e}")

    def _toggle_bookmark(self, *args):
        self.is_bookmarked = not self.is_bookmarked
        self._style_bm_btn()
        self._save_progress()

    def _toggle_read(self, btn):
        self.is_read = not self.is_read
        self._save_progress()
        btn.text = "[Done] Completed  (Tap to Undo)" if self.is_read else "Mark as Completed"

    def _change_font(self, delta):
        self.font_sp = max(12, min(22, self.font_sp + delta))
        for lbl, offset in self._scalable_labels:
            lbl.font_size = sp(self.font_sp + offset)

    def _make_lbl(self, text, bold=False, color=None, offset=0, line_height=1.35):
        lbl = Label(
            text=text,
            markup=True,
            font_name=ui_kit.FONT_BOLD if bold else ui_kit.FONT_REGULAR,
            font_size=sp(self.font_sp + offset),
            color=color if color is not None else ui_kit.COLORS["text"],
            halign="left",
            valign="top",
            size_hint_y=None,
            line_height=line_height,
        )
        lbl.bind(
            width=lambda w, val: setattr(w, "text_size", (max(val, dp(40)), None)),
            texture_size=lambda w, val: setattr(w, "height", max(val[1] + dp(4), dp(22))),
        )
        self._scalable_labels.append((lbl, offset))
        return lbl

    def _render_blocks(self):
        import json as _json
        self.blocks_box.clear_widgets()
        self._scalable_labels = []
        raw = (self.current_note.get("content") or "").strip()

        parsed = None
        if raw.startswith("{"):
            try:
                parsed = _json.loads(raw)
            except Exception:
                parsed = None

        if isinstance(parsed, dict) and isinstance(parsed.get("blocks"), list):
            for blk in parsed["blocks"]:
                self._add_block_card(blk)
        else:
            # Plain-text fallback for legacy notes
            card = ui_kit.ElevatedCard(
                orientation="vertical", size_hint_y=None,
                padding=[dp(14), dp(12), dp(14), dp(12)], spacing=dp(8), radius=dp(16),
            )
            card.bind(minimum_height=card.setter("height"))
            card.add_widget(self._make_lbl(raw or "No content."))
            self.blocks_box.add_widget(card)

        # Mark as Completed button at the bottom of scroll
        done_btn = ui_kit.PillButton(
            text="[Done] Completed  (Tap to Undo)" if self.is_read else "Mark as Completed",
            size_hint_y=None,
            height=dp(44),
        )
        done_btn.bind(on_release=self._toggle_read)
        self.blocks_box.add_widget(done_btn)

    def _add_block_card(self, blk):
        btype = (blk.get("type") or "").lower()
        title = (blk.get("title") or "").strip()

        card = ui_kit.ElevatedCard(
            orientation="vertical",
            size_hint_y=None,
            padding=[dp(14), dp(12), dp(14), dp(12)],
            spacing=dp(6),
            radius=dp(16),
        )
        card.bind(minimum_height=card.setter("height"))

        if btype == "summary":
            card.add_widget(self._make_lbl("OVERVIEW", bold=True, color=ui_kit.COLORS["blue"], offset=-2))
            card.add_widget(self._make_lbl(blk.get("text", ""), offset=0))

        elif btype == "bullets":
            if title:
                card.add_widget(self._make_lbl(title, bold=True, color=ui_kit.COLORS["blue"], offset=1))
            for item in blk.get("items") or []:
                card.add_widget(self._make_lbl(f"•  {item}"))

        elif btype == "steps":
            if title:
                card.add_widget(self._make_lbl(title, bold=True, color=ui_kit.COLORS["blue"], offset=1))
            for idx, item in enumerate(blk.get("items") or [], start=1):
                card.add_widget(self._make_lbl(f"[b]{idx}.[/b]  {item}"))

        elif btype == "table":
            if title:
                card.add_widget(self._make_lbl(title, bold=True, color=ui_kit.COLORS["blue"], offset=1))
            headers = blk.get("headers") or []
            rows = blk.get("rows") or []
            for r in rows:
                lines = []
                for i, cell in enumerate(r):
                    h = headers[i] if i < len(headers) else f"Col {i+1}"
                    if i == 0:
                        lines.append(f"[b]{cell}[/b]")
                    else:
                        lines.append(f"[b]{h}:[/b] {cell}")
                card.add_widget(self._make_lbl("\n".join(lines), offset=-1, line_height=1.28))

        elif btype == "callout":
            style = (blk.get("style") or "pearl").lower()
            accent_map = {
                "warning": (0.82, 0.24, 0.20, 1),
                "pearl": (0.80, 0.52, 0.06, 1),
                "mnemonic": (0.45, 0.28, 0.78, 1),
                "tip": (0.10, 0.58, 0.36, 1),
            }
            accent = accent_map.get(style, ui_kit.COLORS["blue"])
            prefix_map = {"warning": "[!]", "pearl": "[PEARL]", "mnemonic": "[TRICK]", "tip": "[TIP]"}
            pfx = prefix_map.get(style, "[NOTE]")
            hdr_txt = title or style.upper()
            card.add_widget(self._make_lbl(f"{pfx}  {hdr_txt}", bold=True, color=accent, offset=1))
            for item in blk.get("items") or []:
                card.add_widget(self._make_lbl(f"•  {item}"))

        else:
            # Universal crash-proof fallback for any future block type
            if title:
                card.add_widget(self._make_lbl(title, bold=True, color=ui_kit.COLORS["blue"], offset=1))
            if blk.get("text"):
                card.add_widget(self._make_lbl(str(blk["text"])))
            for item in blk.get("items") or []:
                card.add_widget(self._make_lbl(f"•  {item}"))

        self.blocks_box.add_widget(card)

    def _is_pdf_export_paid(self):
        conn = get_exam_conn()
        if not conn:
            return False
        try:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(App_Config)").fetchall()}
            if "pdf_export_paid" in cols:
                row = conn.execute("SELECT pdf_export_paid FROM App_Config WHERE id=1").fetchone()
                return bool(row and row[0])
        except Exception:
            pass
        finally:
            conn.close()
        return False

    def _on_download_pdf(self, *args):
        if not self.current_note:
            return

        # 1. Check remote monetization switch (App_Config.pdf_export_paid)
        if self._is_pdf_export_paid():
            is_pro = False
            try:
                prof = get_user_profile()
                is_pro = bool(prof.get("is_premium") or prof.get("is_pro"))
            except Exception:
                pass
            if not is_pro:
                self.btn_pdf.text = "Pro Feature (Locked)"
                Clock.schedule_once(lambda dt: setattr(self.btn_pdf, "text", "Download PDF"), 2.5)
                return

        self.btn_pdf.text = "Generating PDF..."
        Clock.schedule_once(self._run_pdf_export, 0.05)

    def _run_pdf_export(self, dt):
        import json as _json
        import tempfile as _tmp
        try:
            import notes_pdf
        except Exception as e:
            self.btn_pdf.text = "Install fpdf2 first"
            print(f"[PDF Export] Import error: {e}")
            Clock.schedule_once(lambda _dt: setattr(self.btn_pdf, "text", "Download PDF"), 3.0)
            return

        raw = (self.current_note.get("content") or "").strip()
        note_data = None
        if raw.startswith("{"):
            try:
                note_data = _json.loads(raw)
            except Exception:
                note_data = None

        if not isinstance(note_data, dict) or not isinstance(note_data.get("blocks"), list):
            note_data = {
                "schema_version": 1,
                "subject": self.current_note.get("subject") or "General",
                "unit": self.current_note.get("unit") or "",
                "topic": self.current_note.get("title") or "Theory Note",
                "read_time_min": self.current_note.get("read_time_min") or 3,
                "blocks": [{"type": "summary", "text": raw or "No content."}],
            }

        try:
            # Generate PDF in a writable directory
            dl_dir = "/storage/emulated/0/Download/RxBank_PDFs"
            try:
                os.makedirs(dl_dir, exist_ok=True)
                out_dir = dl_dir
            except Exception:
                out_dir = _tmp.gettempdir()

            pdf_path, json_path = notes_pdf.build_note_files(note_data, out_dir=out_dir)
            if json_path and os.path.isfile(json_path):
                try:
                    os.remove(json_path)
                except Exception:
                    pass

            # On Android 10+ APK, copy to public Downloads via androidstorage4kivy
            try:
                from androidstorage4kivy import SharedStorage
                SharedStorage().copy_to_shared(pdf_path)
            except Exception:
                pass

            self.btn_pdf.text = "PDF Saved!"
            print(f"[PDF Export] Saved: {pdf_path}")
        except Exception as e:
            self.btn_pdf.text = "PDF Error"
            print(f"[PDF Export] Error: {e}")

        Clock.schedule_once(lambda _dt: setattr(self.btn_pdf, "text", "Download PDF"), 3.0)

    def _on_practice_mcqs(self, *args):
        if not self.current_note or not self.current_note.get("subsubcat_id"):
            return
        quiz_scr = self.manager.get_screen("quiz")
        quiz_scr.prepare_topic_quiz(
            ssid=self.current_note["subsubcat_id"],
            topic_name=self.current_note.get("topic") or self.current_note.get("title") or "Quiz",
            subject_name=self.current_note.get("subject") or "General",
            back_screen="theory_reader",
        )
        goto(self.manager, "quiz", "left")

class AboutAuthorScreen(Screen):
    """Modern ui_kit About Author & Platform Screen (Light & Dark Mode ready)."""

    AUTHOR_DETAILS = [
        ("Name", "Prabhjot Singh"),
        ("Age", "24"),
        ("Address", "Sri Muktsar Sahib, Punjab"),
        ("Email", "pharmpunjab@gmail.com"),
        ("Telegram Channel", "t.me/pharmacyquizzz"),
    ]
    ABOUT_PARAGRAPH = (
        "Created by Prabhjot Singh from Sri Muktsar Sahib, Punjab, holding D.Pharm and B.Pharm "
        "degrees, this platform is built to give pharmacy aspirants a focused, exam-realistic practice "
        "space without distractions or unverified filler. Every question, explanation, and mock test is "
        "shaped around real Indian pharmacy recruitment and entrance patterns—covering core pharmaceutical "
        "sciences, drug laws, clinical dispensing accuracy, speed, and negative-marking discipline. "
        "Having worked directly inside real dispensing and healthcare workflows, the focus here is clarity "
        "over cramming: helping you spot weak subjects early, learn from mistakes immediately, and build "
        "steady confidence before exam day. For updates, study notes, and direct support, connect via "
        "email id or telegram link."
    )

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

        root = BoxLayout(
            orientation="vertical",
            padding=[ui_kit.METRICS["pad_screen"], dp(12), ui_kit.METRICS["pad_screen"], dp(14)],
            spacing=dp(10),
        )
        self.card = root
        self.card.refresh = lambda *a: None

        # Top Bar
        bar = ui_kit.ElevatedCard(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(58),
            padding=[dp(10), dp(8), dp(12), dp(8)],
            spacing=dp(10),
            radius=dp(16),
        )
        back_btn = ui_kit.PillButton(
            text="< Back",
            size_hint_x=None,
            width=dp(92),
            height=dp(38),
        )
        back_btn.bind(on_release=lambda x: go_back(self.manager, fallback="home"))

        title_col = BoxLayout(orientation="vertical", spacing=dp(1))
        self.head = Label(
            text="About Author",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h2"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="bottom",
            shorten=True,
            shorten_from="right",
        )
        self.head.bind(size=lambda w, s: setattr(w, "text_size", s))

        self.sub_head = Label(
            text="RxBank: Pharma Quiz",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["subtext"],
            halign="left",
            valign="top",
            shorten=True,
            shorten_from="right",
        )
        self.sub_head.bind(size=lambda w, s: setattr(w, "text_size", s))

        title_col.add_widget(self.head)
        title_col.add_widget(self.sub_head)
        bar.add_widget(back_btn)
        bar.add_widget(title_col)
        root.add_widget(bar)

        # Scrollable Content
        scroll = ScrollView(size_hint=(1, 1), do_scroll_x=False, bar_width=dp(3))
        self.body = BoxLayout(
            orientation="vertical",
            spacing=dp(12),
            size_hint_y=None,
            padding=[0, dp(2), 0, dp(16)],
        )
        self.body.bind(minimum_height=self.body.setter("height"))
        scroll.add_widget(self.body)
        root.add_widget(scroll)

        self.add_widget(root)

    def _wrap_lbl(self, text, font_size=None, bold=False, color=None):
        lbl = Label(
            text=text,
            font_name=ui_kit.FONT_BOLD if bold else ui_kit.FONT_REGULAR,
            font_size=font_size or ui_kit.METRICS["font_sub"],
            color=color or ui_kit.COLORS["text"],
            halign="left",
            valign="top",
            size_hint_y=None,
        )
        lbl.bind(
            width=lambda w, val: setattr(w, "text_size", (val, None)),
            texture_size=lambda w, val: setattr(w, "height", max(val[1] + dp(4), dp(22))),
        )
        return lbl

    def _copy_telegram(self, instance):
        link = "https://t.me/pharmacyquizzz"
        try:
            Clipboard.copy(link)
        except Exception:
            pass
        if hasattr(self, "copy_status"):
            self.copy_status.text = f"Copied link: {link}"

    def on_pre_enter(self):
        sync_theme()
        self.head.color = ui_kit.COLORS["text"]
        self.sub_head.color = ui_kit.COLORS["subtext"]
        self._build_body()

    def _build_body(self):
        self.body.clear_widgets()

        # 1. Author Details Card
        det_card = ui_kit.ElevatedCard(
            orientation="vertical",
            size_hint_y=None,
            padding=dp(16),
            spacing=dp(10),
            radius=dp(16),
        )
        det_card.bind(minimum_height=det_card.setter("height"))

        hdr_row = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(48), spacing=dp(12))
        badge = ui_kit.IconBadge(
            icon=ui_kit.ICONS.get("profile", "P"),
            bg_color=ui_kit.COLORS["blue_soft"],
            icon_color=ui_kit.COLORS["blue_dark"],
            size=(dp(44), dp(44)),
        )
        name_col = BoxLayout(orientation="vertical", spacing=dp(2))
        n_lbl = Label(
            text="Prabhjot Singh",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_h3"],
            color=ui_kit.COLORS["text"],
            halign="left",
            valign="bottom",
        )
        n_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        q_lbl = Label(
            text="D.Pharm, B.Pharm  •  Creator",
            font_name=ui_kit.FONT_REGULAR,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["blue"],
            halign="left",
            valign="top",
        )
        q_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        name_col.add_widget(n_lbl)
        name_col.add_widget(q_lbl)
        hdr_row.add_widget(badge)
        hdr_row.add_widget(name_col)
        det_card.add_widget(hdr_row)

        for k, v in self.AUTHOR_DETAILS:
            det_card.add_widget(
                self._wrap_lbl(
                    f"{k}:  {v}",
                    font_size=ui_kit.METRICS["font_sub"],
                    color=ui_kit.COLORS["text"],
                )
            )

        copy_btn = ui_kit.PillButton(
            text="Copy Telegram Channel Link",
            size_hint_y=None,
            height=dp(44),
        )
        copy_btn.bind(on_release=self._copy_telegram)
        det_card.add_widget(copy_btn)

        self.copy_status = Label(
            text="",
            font_name=ui_kit.FONT_BOLD,
            font_size=ui_kit.METRICS["font_tiny"],
            color=ui_kit.COLORS["success"],
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(20),
        )
        self.copy_status.bind(size=lambda w, s: setattr(w, "text_size", s))
        det_card.add_widget(self.copy_status)

        self.body.add_widget(det_card)

        # 2. About the Author & Platform Card
        bio_card = ui_kit.ElevatedCard(
            orientation="vertical",
            size_hint_y=None,
            padding=dp(16),
            spacing=dp(8),
            radius=dp(16),
        )
        bio_card.bind(minimum_height=bio_card.setter("height"))
        bio_card.add_widget(
            self._wrap_lbl(
                "ABOUT THE AUTHOR & PLATFORM",
                font_size=ui_kit.METRICS["font_tiny"],
                bold=True,
                color=ui_kit.COLORS["blue"],
            )
        )
        bio_card.add_widget(
            self._wrap_lbl(
                self.ABOUT_PARAGRAPH,
                font_size=ui_kit.METRICS["font_sub"],
                color=ui_kit.COLORS["text"],
            )
        )
        self.body.add_widget(bio_card)

class AppShell(BoxLayout):
    """Persistent 3-tab shell hosting ScreenManager + FloatingBottomNav."""

    NAV_SCREENS = {
        "home": "home",
        "subjects": "quiz",
        "test_yourself": "quiz",
        "leaderboard": "quiz",
        "performance": "profile",
        "saved_notes": "profile",
        "about_author": "profile",
    }

    def __init__(self, sm, **kwargs):
        super().__init__(orientation="vertical", **kwargs)
        self.sm = sm
        self.add_widget(self.sm)

        self.nav_wrap = BoxLayout(
            size_hint_y=None,
            height=0,
            opacity=0,
            padding=[dp(14), dp(4), dp(14), dp(10)],
        )
        self.nav = ui_kit.FloatingBottomNav(on_tab_change=self._on_tab_change)
        self.nav_wrap.add_widget(self.nav)
        self.add_widget(self.nav_wrap)

        self.sm.bind(current=self._on_screen_change)
        self._on_screen_change(self.sm, self.sm.current)

    def get_screen(self, name):
        return self.sm.get_screen(name)

    def _on_tab_change(self, tab_key):
        target_map = {
            "home": "home",
            "quiz": "subjects",
            "profile": "performance",
        }
        target = target_map.get(tab_key, "home")
        if self.sm.current != target:
            self.sm.current = target

    def _on_screen_change(self, instance, screen_name):
        tab = self.NAV_SCREENS.get(screen_name)
        if tab:
            self.nav.active_tab = tab
            self.nav_wrap.height = ui_kit.METRICS["h_nav"] + dp(14)
            self.nav_wrap.opacity = 1
            self.nav_wrap.disabled = False
            if self.nav_wrap.parent is None:
                self.add_widget(self.nav_wrap)
        else:
            self.nav_wrap.height = 0
            self.nav_wrap.opacity = 0
            self.nav_wrap.disabled = True
            if self.nav_wrap.parent is self:
                self.remove_widget(self.nav_wrap)

class StudentApp(App):
    def build(self):
        try:
            return self._real_build()
        except Exception:
            return TextInput(text="CRASH LOG:\n\n" + traceback.format_exc(), readonly=True, font_size="12sp")

    def _real_build(self):
        global EXAM_DB_PATH, USER_DB_PATH, REPORTS_DB_PATH, CRASH_LOG_PATH
        if "ANDROID_ARGUMENT" in os.environ:
            os.makedirs(self.user_data_dir, exist_ok=True)
            USER_DB_PATH = os.path.join(self.user_data_dir, "user_data.db")
            REPORTS_DB_PATH = "/storage/emulated/0/Download/reported_mcqs.db" if _is_local_dev_mode() else os.path.join(self.user_data_dir, "reported_mcqs.db")
            CRASH_LOG_PATH = os.path.join(self.user_data_dir, "student_crash_log.txt")
            local_app_db = os.path.join(self.user_data_dir, "exam_bank.db")
            bundled_db = os.path.join(os.path.dirname(os.path.abspath(__file__)), "exam_bank.db")
            if not os.path.exists(local_app_db) and os.path.exists(bundled_db):
                import shutil
                shutil.copy2(bundled_db, local_app_db)
        EXAM_DB_PATH = _resolve_exam_db_path(self)
        init_user_db()
        sync_theme()
        Clock.schedule_once(lambda dt: sync_pending_offline_data_async(), 2.5)
        ui_kit.register_fonts()
        ui_kit.install_crash_shield()
        Window.clearcolor = ui_kit.COLORS["bg"]
        sm = ScreenManager()
        sm.add_widget(SplashScreen(name="splash", target_screen="home", delay_sec=1.5))
        for cls, name in (
            (HomeScreen, "home"),
            (SubjectsScreen, "subjects"),
            (TestYourselfScreen, "test_yourself"),
            (SavedNotesScreen, "saved_notes"),
            (NotesReaderScreen, "notes_reader"),
            (BrowserScreen, "browser"),
            (QuizScreen, "quiz"),
            (ResultScreen, "result"),
            (ReviewScreen, "review"),
            (MistakesScreen, "mistakes"),
            (PerformanceScreen, "performance"),
            (LeaderboardScreen, "leaderboard"),
            (TheoryNotesScreen, "theory_notes"),
            (TheoryReaderScreen, "theory_reader"),
            (AboutAuthorScreen, "about_author")
        ):
            sm.add_widget(cls(name=name))
        sm.current = "splash"
        self.sm = sm
        from kivy.core.window import Window as _Win
        def _on_hardware_back(window, key, *args):
            if key == 27:
                sm_ref = getattr(self, "sm", None) or getattr(self, "manager", None)
                if sm_ref is not None:
                    return go_back(sm_ref)
            return False
        _Win.bind(on_keyboard=_on_hardware_back)
        return AppShell(sm)

    def _enable_flag_secure(self):
        if "ANDROID_ARGUMENT" not in os.environ:
            return
        try:
            from jnius import autoclass
            from android.runnable import run_on_ui_thread
            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            LayoutParams = autoclass("android.view.WindowManager$LayoutParams")

            @run_on_ui_thread
            def _set_secure():
                win = PythonActivity.mActivity.getWindow()
                win.addFlags(LayoutParams.FLAG_SECURE)

            _set_secure()
        except Exception:
            pass

    def on_start(self):
        self._enable_flag_secure()
        Clock.schedule_once(self._check_first_run_profile, 0.3)

    def _check_first_run_profile(self, dt):
        prof = get_user_profile()
        if not prof["username"]:
            home = self.root.get_screen("home")
            open_profile_popup(on_saved=lambda u, d: home.on_pre_enter())



if __name__ == "__main__":
    try:
        StudentApp().run()
    except Exception:
        with open(CRASH_LOG_PATH, "w") as f:
            traceback.print_exc(file=f)
        traceback.print_exc()
