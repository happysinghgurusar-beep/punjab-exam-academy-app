import os
import sqlite3
import urllib.request
import traceback
import json
import threading
from kivy.app import App
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.graphics import Color, RoundedRectangle
from kivy.uix.boxlayout import BoxLayout
from kivy.core.clipboard import Clipboard
from kivy.uix.scrollview import ScrollView
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.uix.switch import Switch
from kivy.uix.popup import Popup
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


def _resolve_exam_db_path(app=None):
    if os.path.exists(_SHARED_EXAM_DB):
        return _SHARED_EXAM_DB
    if "ANDROID_ARGUMENT" in os.environ:
        running = app if app is not None else App.get_running_app()
        if running is not None and getattr(running, "user_data_dir", None):
            return os.path.join(running.user_data_dir, "exam_bank.db")
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), "exam_bank.db")
    return _SHARED_EXAM_DB


EXAM_DB_PATH = _resolve_exam_db_path()
USER_DB_PATH = os.path.join(_resolve_db_dir(), "user_data.db")
CRASH_LOG_PATH = "/storage/emulated/0/Download/student_crash_log.txt"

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


def goto(manager, screen_name, direction="left"):
    manager.transition = SlideTransition(direction=direction)
    manager.current = screen_name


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
    conn.commit()
    _ensure_stats_schema(conn)
    conn.close()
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
    }


def save_user_profile(username, display_name):
    conn = sqlite3.connect(USER_DB_PATH)
    c = conn.cursor()
    c.execute("CREATE TABLE IF NOT EXISTS App_Meta (k TEXT PRIMARY KEY, v TEXT)")
    c.execute("INSERT OR REPLACE INTO App_Meta (k, v) VALUES ('username', ?)", (username,))
    c.execute("INSERT OR REPLACE INTO App_Meta (k, v) VALUES ('display_name', ?)", (display_name,))
    conn.commit()
    conn.close()


def open_profile_popup(on_saved=None):
    prof = get_user_profile()
    box = BoxLayout(orientation="vertical", padding=16, spacing=10)
    box.add_widget(Label(
        text="[b]Welcome to RxBank: Pharma Quiz[/b]\nSet your Leaderboard profile:",
        markup=True, halign="center", size_hint_y=None, height=48
    ))
    u_in = TextInput(
        text=prof["username"],
        hint_text="Username (e.g. rahul_rx)",
        multiline=False, size_hint_y=None, height=44
    )
    d_in = TextInput(
        text=prof["display_name"],
        hint_text="Display Name (e.g. Rahul Sharma)",
        multiline=False, size_hint_y=None, height=44
    )
    err_lbl = Label(text="", color=(0.9, 0.25, 0.25, 1), font_size=13, size_hint_y=None, height=24)
    save_btn = ModernButton(text="Save & Continue", size_hint_y=None, height=48, bg_color=(0.1, 0.58, 0.35, 1))

    for w in (u_in, d_in, err_lbl, save_btn):
        box.add_widget(w)

    pop = Popup(
        title="Student Profile",
        content=box,
        size_hint=(0.86, 0.52),
        auto_dismiss=bool(prof["username"]),
    )

    def _submit(instance):
        uname = re.sub(r"[^a-z0-9_]", "", u_in.text.strip().lower())
        dname = d_in.text.strip()
        if len(uname) < 3:
            err_lbl.text = "Username needs at least 3 letters/numbers."
            return
        if len(dname) < 2:
            err_lbl.text = "Enter your Display Name."
            return
        save_user_profile(uname, dname)
        pop.dismiss()
        if on_saved:
            on_saved(uname, dname)

    save_btn.bind(on_press=_submit)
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
    conn = get_exam_conn()
    if not conn:
        Window.clearcolor = THEME["bg"]
        return
    try:
        row = conn.execute("SELECT r, g, b, opacity, is_dark FROM App_Theme WHERE id=1").fetchone()
        if row:
            is_dark = bool(row["is_dark"])
            THEME["bg"] = (float(row["r"]), float(row["g"]), float(row["b"]), 1)
            THEME["op"] = float(row["opacity"])
            THEME["dark"] = is_dark
            THEME["text"] = (1, 1, 1, 1) if is_dark else (0.1, 0.1, 0.1, 1)
            THEME["subtext"] = (0.78, 0.78, 0.82, 1) if is_dark else (0.35, 0.35, 0.4, 1)
            THEME["glass"] = 0.14 if is_dark else 1.0
            Window.clearcolor = THEME["bg"]
    except Exception:
        Window.clearcolor = THEME["bg"]
    finally:
        conn.close()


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
    box = BoxLayout(orientation="vertical", padding=16, spacing=12)
    msg = (
        f"[b]Premium Content[/b]\n"
        f"'{title_label}' is marked as a premium item."
    )
    box.add_widget(WrapLabel(text=msg, markup=True, halign="center", size_hint_y=None))
    close_btn = ModernButton(text="OK", size_hint_y=None, height=44, bg_color=(0.18, 0.45, 0.66, 1))
    box.add_widget(close_btn)
    pop = Popup(title="PRO Access", content=box, size_hint=(0.86, 0.4))
    close_btn.bind(on_press=pop.dismiss)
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
    btn = ModernButton(text="< Back", size_hint_x=0.26, bg_color=(0.42, 0.44, 0.5, 1))
    btn.bind(on_press=on_back)
    lbl = Label(text=f"[b]{title}[/b]", markup=True, font_size=19, color=THEME["text"])
    bar.add_widget(btn)
    bar.add_widget(lbl)
    return bar, lbl


# --- SCREEN 1: HOME ---
class HomeScreen(Screen):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        wrap = BoxLayout(padding=14)
        self.card = GlassCard(orientation="vertical", padding=16, spacing=10)

        sub_col = THEME.get("subtext", (0.32, 0.44, 0.48, 1))
        self.title_lbl = Label(
            text="[b]RxBank: Pharma Quiz[/b]",
            markup=True, font_size=24, color=THEME["text"], size_hint_y=None, height=36
        )
        self.profile_sub_lbl = Label(
            text="Student Profile",
            font_size=13, color=sub_col, size_hint_y=None, height=20
        )
        self.card.add_widget(self.title_lbl)
        self.card.add_widget(self.profile_sub_lbl)

        scroll = ScrollView(size_hint=(1, 1), do_scroll_x=False)
        menu_box = BoxLayout(orientation="vertical", spacing=8, size_hint_y=None)
        menu_box.bind(minimum_height=menu_box.setter("height"))

        # Today's Quiz (Medical Teal)
        self.daily_btn = ModernButton(
            text="Today's Quiz: Loading...",
            size_hint_y=None, height=50, bg_color=(0.11, 0.49, 0.52, 1)
        )
        self.daily_btn.bind(on_press=self.open_daily_quiz)
        menu_box.add_widget(self.daily_btn)

        # Subject List (Clinical Blue)
        self.subjects_btn = ModernButton(
            text="Subject List",
            size_hint_y=None, height=48, bg_color=(0.18, 0.45, 0.66, 1)
        )
        self.subjects_btn.bind(on_press=lambda x: goto(self.manager, "subjects", "left"))
        menu_box.add_widget(self.subjects_btn)

        self.test_yourself_btn = ModernButton(
            text="Test Yourself (All Subjects)",
            size_hint_y=None, height=48, bg_color=(0.36, 0.28, 0.64, 1)
        )
        self.test_yourself_btn.bind(on_press=lambda x: goto(self.manager, "test_yourself", "left"))
        menu_box.add_widget(self.test_yourself_btn)

        # My Performance (Soft Sage / Mint)
        self.perf_btn = ModernButton(
            text="My Performance",
            size_hint_y=None, height=46, bg_color=(0.20, 0.54, 0.45, 1)
        )
        self.perf_btn.bind(on_press=lambda x: goto(self.manager, "performance", "left"))
        menu_box.add_widget(self.perf_btn)

        # My Mistakes (Soft Coral / Rose)
        self.mistakes_btn = ModernButton(
            text="My Mistakes (0)",
            size_hint_y=None, height=46, bg_color=(0.68, 0.31, 0.33, 1)
        )
        self.mistakes_btn.bind(on_press=lambda x: goto(self.manager, "mistakes", "left"))
        menu_box.add_widget(self.mistakes_btn)

        # Saved Notes (Aqua Teal)
        self.notes_btn = ModernButton(
            text="Saved Notes",
            size_hint_y=None, height=46, bg_color=(0.15, 0.52, 0.56, 1)
        )
        self.notes_btn.bind(on_press=lambda x: goto(self.manager, "saved_notes", "left"))
        menu_box.add_widget(self.notes_btn)

        # Leaderboard (Calm Cerulean Slate)
        self.board_btn = ModernButton(
            text="Leaderboard",
            size_hint_y=None, height=46, bg_color=(0.25, 0.44, 0.60, 1)
        )
        self.board_btn.bind(on_press=lambda x: goto(self.manager, "leaderboard", "left"))
        menu_box.add_widget(self.board_btn)

        # Sync Quizzes (Fresh Medical Blue)
        self.sync_btn = ModernButton(
            text="Sync Quizzes",
            size_hint_y=None, height=46, bg_color=(0.22, 0.49, 0.68, 1)
        )
        self.sync_btn.bind(on_press=self.sync_db)
        menu_box.add_widget(self.sync_btn)

        # User Profile (Soft Seafoam Slate)
        self.profile_btn = ModernButton(
            text="User Profile",
            size_hint_y=None, height=46, bg_color=(0.28, 0.48, 0.52, 1)
        )
        self.profile_btn.bind(on_press=self.open_profile)
        menu_box.add_widget(self.profile_btn)

        # About Developer (Cool Mist Slate)
        self.about_btn = ModernButton(
            text="About Developer",
            size_hint_y=None, height=46, bg_color=(0.36, 0.45, 0.52, 1)
        )
        self.about_btn.bind(on_press=lambda x: goto(self.manager, "about_author", "left"))
        menu_box.add_widget(self.about_btn)

        scroll.add_widget(menu_box)
        self.card.add_widget(scroll)

        self.sync_status = Label(
            text="", size_hint_y=None, height=22, font_size=13, color=(0.14, 0.52, 0.38, 1)
        )
        self.card.add_widget(self.sync_status)

        wrap.add_widget(self.card)
        self.add_widget(wrap)
        self.daily_meta = None

    def on_pre_enter(self):
        sync_theme()
        self.card.refresh()
        self.title_lbl.color = THEME["text"]
        self.profile_sub_lbl.color = THEME.get("subtext", (0.32, 0.44, 0.48, 1))
        self.mistakes_btn.text = f"My Mistakes ({get_mistake_count()})"
        prof = get_user_profile()
        if prof.get("display_name") or prof.get("username"):
            disp = prof.get("display_name") or prof.get("username")
            uname = f" (@{prof['username']})" if prof.get("username") else ""
            self.profile_sub_lbl.text = f"{disp}{uname}"
        else:
            self.profile_sub_lbl.text = "Set your profile in User Profile"
        self.load_home_data()

    def open_profile(self, instance):
        open_profile_popup(on_saved=lambda u, d: self.on_pre_enter())

    def load_home_data(self):
        self.daily_meta = None
        conn = get_exam_conn()
        if not conn:
            self.daily_btn.text = "Today's Quiz: Sync Required"
            if not self.sync_status.text:
                self.sync_status.text = "Database not found yet. Tap 'Sync Quizzes'."
            return

        try:
            drow = conn.execute(
                "SELECT ss.id AS ssid, ss.name AS topic, c.name AS subject "
                "FROM SubSubcategories ss "
                "JOIN Subcategories s ON ss.subcat_id = s.id "
                "JOIN Categories c ON s.cat_id = c.id "
                "WHERE ss.is_daily = 1 LIMIT 1"
            ).fetchone()
            if drow:
                self.daily_meta = dict(drow)
                self.daily_btn.text = f"Today's Quiz: {drow['topic']}"
            else:
                self.daily_btn.text = "Today's Quiz: None Set"
        finally:
            conn.close()

    def open_daily_quiz(self, instance):
        if not self.daily_meta:
            return
        quiz_scr = self.manager.get_screen("quiz")
        quiz_scr.prepare_topic_quiz(
            ssid=self.daily_meta["ssid"],
            topic_name=self.daily_meta["topic"],
            subject_name=self.daily_meta["subject"],
            back_screen="home",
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
            urllib.request.urlretrieve(GITHUB_DB_URL, tmp_path)
            os.replace(tmp_path, EXAM_DB_PATH)
            self.sync_status.text = "Synced! Your mistakes & stats are safe."
            self.on_pre_enter()
        except Exception as e:
            self.sync_status.text = f"Sync failed: {e}"


class SubjectsScreen(Screen):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        wrap = BoxLayout(padding=14)
        self.card = GlassCard(orientation="vertical", padding=16, spacing=10)

        top = BoxLayout(size_hint_y=None, height=44, spacing=8)
        back_btn = ModernButton(text="Back", size_hint_x=None, width=84, bg_color=(0.36, 0.45, 0.52, 1))
        back_btn.bind(on_press=lambda x: goto(self.manager, "home", "right"))
        self.hdr = Label(text="[b]Subject List[/b]", markup=True, font_size=21, color=THEME["text"])
        top.add_widget(back_btn)
        top.add_widget(self.hdr)
        self.card.add_widget(top)

        scroll = ScrollView(size_hint=(1, 1), do_scroll_x=False)
        self.sub_box = BoxLayout(orientation="vertical", spacing=10, size_hint_y=None)
        self.sub_box.bind(minimum_height=self.sub_box.setter("height"))
        scroll.add_widget(self.sub_box)
        self.card.add_widget(scroll)

        wrap.add_widget(self.card)
        self.add_widget(wrap)

    def on_pre_enter(self):
        sync_theme()
        self.card.refresh()
        self.hdr.color = THEME["text"]
        self.sub_box.clear_widgets()
        conn = get_exam_conn()
        if not conn:
            self.sub_box.add_widget(
                Label(text="No quiz database found. Tap 'Sync Quizzes' on Home.", color=THEME["text"], size_hint_y=None, height=40)
            )
            return
        try:
            cats = conn.execute("SELECT id, name, is_premium FROM Categories ORDER BY id ASC").fetchall()
            if not cats:
                self.sub_box.add_widget(
                    Label(text="No subjects available yet.", color=THEME["text"], size_hint_y=None, height=40)
                )
                return
            for cat in cats:
                tag = " [PRO]" if cat["is_premium"] else ""
                col = (0.25, 0.44, 0.60, 1) if cat["is_premium"] else (0.15, 0.47, 0.56, 1)
                btn = ModernButton(text=f"{cat['name']}{tag}", size_hint_y=None, height=52, bg_color=col)
                btn.bind(on_press=lambda x, cid=cat["id"], cname=cat["name"]: self._open_cat(cid, cname))
                self.sub_box.add_widget(btn)
        finally:
            conn.close()

    def _open_cat(self, cat_id, cat_name):
        if _item_is_premium("Categories", cat_id):
            show_premium_item_popup(cat_name)
            return
        brow = self.manager.get_screen("browser")
        brow.load_chapters(cat_id, cat_name)
        goto(self.manager, "browser", "left")


class SavedNotesScreen(Screen):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        wrap = BoxLayout(padding=14)
        self.card = GlassCard(orientation="vertical", padding=16, spacing=10)

        top = BoxLayout(size_hint_y=None, height=44, spacing=8)
        back_btn = ModernButton(text="Back", size_hint_x=None, width=84, bg_color=(0.36, 0.45, 0.52, 1))
        back_btn.bind(on_press=lambda x: goto(self.manager, "home", "right"))
        self.hdr = Label(text="[b]Saved Notes Vault[/b]", markup=True, font_size=21, color=THEME["text"])
        top.add_widget(back_btn)
        top.add_widget(self.hdr)
        self.card.add_widget(top)

        self.sub_lbl = Label(
            text="In-app offline MCQ study sheets (Protected View)",
            font_size=13, color=THEME.get("subtext", (0.35, 0.42, 0.48, 1)), size_hint_y=None, height=22
        )
        self.card.add_widget(self.sub_lbl)

        scroll = ScrollView(size_hint=(1, 1), do_scroll_x=False)
        self.notes_box = BoxLayout(orientation="vertical", spacing=10, size_hint_y=None)
        self.notes_box.bind(minimum_height=self.notes_box.setter("height"))
        scroll.add_widget(self.notes_box)
        self.card.add_widget(scroll)

        wrap.add_widget(self.card)
        self.add_widget(wrap)

    def on_pre_enter(self):
        sync_theme()
        self.card.refresh()
        self.hdr.color = THEME["text"]
        self.sub_lbl.color = THEME.get("subtext", (0.35, 0.42, 0.48, 1))
        self.notes_box.clear_widgets()

        notes = get_saved_notes()
        if not notes:
            self.notes_box.add_widget(
                WrapLabel(
                    text="No saved notes yet.\nComplete any quiz and tap 'Save Notes' to store its full MCQ sheet here.",
                    color=THEME["text"],
                    halign="center",
                    size_hint_y=None,
                )
            )
            return

        for item in notes:
            q_cnt = item.get("question_count", 0)
            subj = item.get("subject_name") or "General"
            topic = item.get("topic_name") or "Chapter Notes"
            btn = ModernButton(
                text=f"{topic}\n{subj}  |  {q_cnt} MCQs",
                size_hint_y=None,
                height=62,
                bg_color=(0.15, 0.48, 0.54, 1),
            )
            btn.bind(on_press=lambda x, rec=item: self._open_note(rec))
            self.notes_box.add_widget(btn)

    def _open_note(self, note_record):
        reader = self.manager.get_screen("notes_reader")
        reader.load_note(note_record)
        goto(self.manager, "notes_reader", "left")


class NotesReaderScreen(Screen):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        wrap = BoxLayout(padding=12)
        self.card = GlassCard(orientation="vertical", padding=14, spacing=8)

        top = BoxLayout(size_hint_y=None, height=44, spacing=8)
        back_btn = ModernButton(text="Back", size_hint_x=None, width=80, bg_color=(0.36, 0.45, 0.52, 1))
        back_btn.bind(on_press=lambda x: goto(self.manager, "saved_notes", "right"))
        self.hdr = Label(text="[b]Chapter Notes[/b]", markup=True, font_size=19, color=THEME["text"])
        top.add_widget(back_btn)
        top.add_widget(self.hdr)
        self.card.add_widget(top)

        # PDF-like white paper sheet container inside app (no share/export)
        self.paper = BoxLayout(orientation="vertical", padding=14, spacing=8)
        with self.paper.canvas.before:
            Color(0.98, 0.99, 0.99, 1)
            self._paper_rect = RoundedRectangle(pos=self.paper.pos, size=self.paper.size, radius=[12])
        self.paper.bind(pos=self._upd_paper, size=self._upd_paper)

        scroll = ScrollView(size_hint=(1, 1), do_scroll_x=False)
        self.sheet_box = BoxLayout(orientation="vertical", spacing=10, size_hint_y=None)
        self.sheet_box.bind(minimum_height=self.sheet_box.setter("height"))
        scroll.add_widget(self.sheet_box)
        self.paper.add_widget(scroll)

        self.card.add_widget(self.paper)
        wrap.add_widget(self.card)
        self.add_widget(wrap)

    def _upd_paper(self, *args):
        self._paper_rect.pos = self.paper.pos
        self._paper_rect.size = self.paper.size

    def on_pre_enter(self):
        sync_theme()
        self.card.refresh()
        self.hdr.color = THEME["text"]

    def load_note(self, note_record):
        self.sheet_box.clear_widgets()
        subj = note_record.get("subject_name") or "General"
        topic = note_record.get("topic_name") or "Chapter Notes"
        self.hdr.text = f"[b]{topic}[/b]"

        prof = get_user_profile()
        student_tag = prof.get("display_name") or prof.get("username") or prof.get("device_id") or "Student Copy"

        header_markup = (
            f"[b][color=#0E5A63]PUNJAB EXAM ACADEMY — STUDY SHEET[/color][/b]\n"
            f"[b]Subject:[/b] {subj}   |   [b]Chapter:[/b] {topic}\n"
            f"[size=12][color=#5A6A72]Licensed to: {student_tag}  •  t.me/pharmacyquizzz[/color][/size]\n"
            f"[color=#B0C4C8]────────────────────────────────────────[/color]"
        )
        self.sheet_box.add_widget(
            WrapLabel(
                text=header_markup,
                markup=True,
                font_size=14,
                color=(0.12, 0.16, 0.20, 1),
                size_hint_y=None,
            )
        )

        try:
            questions = json.loads(note_record.get("questions_json") or "[]")
        except Exception:
            questions = []

        for idx, q in enumerate(questions, 1):
            ans = (q.get("correct_answer") or "").strip().upper()
            expl = (q.get("explanation") or "").strip()
            block = (
                f"[b][color=#0F3D5E]Q{idx}. {q.get('question_text', '')}[/color][/b]\n"
                f"   A) {q.get('option_a', '')}\n"
                f"   B) {q.get('option_b', '')}\n"
                f"   C) {q.get('option_c', '')}\n"
                f"   D) {q.get('option_d', '')}\n"
                f"[b][color=#136F4A]   ✔ Answer: {ans}[/color][/b]"
            )
            if expl:
                block += f"\n[color=#334752]   Note: {expl}[/color]"
            block += "\n[color=#D6E2E5]────────────────────────────────────────[/color]"

            self.sheet_box.add_widget(
                WrapLabel(
                    text=block,
                    markup=True,
                    font_size=14,
                    color=(0.12, 0.15, 0.18, 1),
                    size_hint_y=None,
                )
            )

        footer_markup = (
            "[size=12][color=#5A6A72]RxBank: Pharma Quiz • t.me/pharmacyquizzz • "
            "In-App Protected Study Material[/color][/size]"
        )
        self.sheet_box.add_widget(
            WrapLabel(
                text=footer_markup,
                markup=True,
                halign="center",
                font_size=12,
                color=(0.35, 0.42, 0.48, 1),
                size_hint_y=None,
            )
        )

# --- SCREEN 2: CHAPTER & TOPIC BROWSER ---
class BrowserScreen(Screen):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.level = "chapters"
        self.cat_id = None
        self.cat_name = ""

        wrap = BoxLayout(padding=16)
        self.card = GlassCard(orientation="vertical", padding=16, spacing=10)
        self.bar, self.head = make_header("Browse", self.go_back)
        self.card.add_widget(self.bar)

        scroll = ScrollView()
        self.list_box = BoxLayout(orientation="vertical", spacing=10, size_hint_y=None)
        self.list_box.bind(minimum_height=self.list_box.setter("height"))
        scroll.add_widget(self.list_box)
        self.card.add_widget(scroll)

        wrap.add_widget(self.card)
        self.add_widget(wrap)

    def on_pre_enter(self):
        sync_theme()
        self.card.refresh()
        self.head.color = THEME["text"]

    def go_back(self, instance):
        if self.level == "topics":
            self.load_chapters(self.cat_id, self.cat_name)
        else:
            goto(self.manager, "home", "right")

    def load_chapters(self, cat_id, cat_name):
        self.level = "chapters"
        self.cat_id = cat_id
        self.cat_name = cat_name
        self.head.text = f"[b]{cat_name}[/b]"
        self.list_box.clear_widgets()

        conn = get_exam_conn()
        if not conn:
            return
        try:
            subs = conn.execute(
                "SELECT id, name FROM Subcategories WHERE cat_id=? ORDER BY id ASC", (cat_id,)
            ).fetchall()
            # If only "All Mocks" exists, jump straight to topics for cleaner UX
            if len(subs) == 1 and subs[0]["name"] == "All Mocks":
                self.load_topics(subs[0]["id"], cat_name, direct_from_home=True)
                return
            for s in subs:
                btn = ModernButton(text=s["name"], size_hint_y=None, height=52, bg_color=(0.15, 0.45, 0.68, 1))
                btn.bind(on_press=lambda x, sid=s["id"], sname=s["name"]: self.load_topics(sid, sname))
                self.list_box.add_widget(btn)
        finally:
            conn.close()

    def load_topics(self, sub_id, sub_name, direct_from_home=False):
        self.level = "chapters" if direct_from_home else "topics"
        self.head.text = f"[b]{sub_name}[/b]"
        self.list_box.clear_widgets()

        conn = get_exam_conn()
        if not conn:
            return
        try:
            topics = conn.execute(
                "SELECT ss.id, ss.name, "
                "(SELECT COUNT(*) FROM Questions q WHERE q.subsubcat_id = ss.id) AS q_cnt "
                "FROM SubSubcategories ss WHERE ss.subcat_id=? ORDER BY ss.id ASC",
                (sub_id,),
            ).fetchall()
            for t in topics:
                btn = ModernButton(
                    text=f"{t['name']}  ({t['q_cnt']} MCQs)",
                    size_hint_y=None, height=54, bg_color=(0.12, 0.55, 0.42, 1)
                )
                btn.bind(
                    on_press=lambda x, tid=t["id"], tname=t["name"]: self.start_topic(tid, tname)
                )
                self.list_box.add_widget(btn)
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


REPORTS_DB_PATH = "/storage/emulated/0/Download/reported_mcqs.db"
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


class TestYourselfScreen(Screen):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        from kivy.uix.togglebutton import ToggleButton

        self._ToggleButton = ToggleButton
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

        wrap = BoxLayout(padding=12)
        self.card = GlassCard(orientation="vertical", padding=14, spacing=8)

        # Top Bar
        top_bar = BoxLayout(size_hint_y=None, height=44, spacing=8)
        self.back_btn = ModernButton(text="< Home", size_hint_x=0.25, bg_color=(0.42, 0.44, 0.5, 1))
        self.back_btn.bind(on_press=self._on_back_press)
        self.hdr_lbl = Label(
            text="[b]Test Yourself (All Subjects)[/b]",
            markup=True, font_size=17, color=THEME["text"]
        )
        self.stats_nav_btn = ModernButton(
            text="Custom Stats", size_hint_x=0.28, bg_color=(0.22, 0.42, 0.68, 1)
        )
        self.stats_nav_btn.bind(on_press=self._toggle_stats_view)
        top_bar.add_widget(self.back_btn)
        top_bar.add_widget(self.hdr_lbl)
        top_bar.add_widget(self.stats_nav_btn)
        self.card.add_widget(top_bar)

        self.notice_lbl = WrapLabel(
            text="", font_size=12, color=(0.82, 0.45, 0.08, 1), size_hint_y=None
        )
        self.card.add_widget(self.notice_lbl)

        self.body_scroll = ScrollView(size_hint=(1, 1), do_scroll_x=False)
        self.body_box = BoxLayout(orientation="vertical", spacing=8, size_hint_y=None)
        self.body_box.bind(minimum_height=self.body_box.setter("height"))
        self.body_scroll.add_widget(self.body_box)
        self.card.add_widget(self.body_scroll)

        wrap.add_widget(self.card)
        self.add_widget(wrap)

    def _on_back_press(self, instance):
        self._stop_test_timer()
        if self.mode in ("running", "summary", "stats"):
            self.mode = "builder"
            self._render_builder()
        else:
            goto(self.manager, "home", "right")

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
        self.card.refresh()
        self.hdr_lbl.color = THEME["text"]
        self.notice_lbl.color = THEME.get("subtext", (0.35, 0.45, 0.5, 1))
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
        self.hdr_lbl.text = "[b]Test Yourself (All Subjects)[/b]"
        self.stats_nav_btn.text = "Custom Stats"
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

        self.notice_lbl.text = (
            f"Subjects: {len(self.selected_cat_ids)}/{len(cats)}  |  "
            f"Topics: {len(self.selected_topic_ids)}  |  "
            f"Pool: {avail_q} MCQs  |  Test Marks: {effective_q}"
        )

        # 1. Subject Selection (min 1, up to all)
        subj_hdr = BoxLayout(size_hint_y=None, height=34, spacing=6)
        subj_hdr.add_widget(
            Label(text="[b]1. Select Subjects (1 to All)[/b]", markup=True, font_size=14, color=THEME["text"])
        )
        b_all_sub = ModernButton(text="All Subjects", size_hint_x=0.34, bg_color=(0.18, 0.45, 0.66, 1))
        b_all_sub.bind(on_press=lambda x: self._select_all_subjects(cats))
        subj_hdr.add_widget(b_all_sub)
        self.body_box.add_widget(subj_hdr)

        for c in cats:
            cid = c["id"]
            tb = self._ToggleButton(
                text=f"{c['name']} ({len(topics_by_cat.get(cid, []))} topics)",
                state="down" if cid in self.selected_cat_ids else "normal",
                size_hint_y=None, height=40, font_size=13
            )
            tb.bind(on_press=lambda inst, c_id=cid: self._toggle_subject(c_id))
            self.body_box.add_widget(tb)

        # 2. Topic Selection from Selected Subjects
        self.body_box.add_widget(
            Label(
                text="[b]2. Select Topics from Chosen Subjects[/b]",
                markup=True, font_size=14, color=THEME["text"], size_hint_y=None, height=30
            )
        )
        if not self.selected_cat_ids:
            self.body_box.add_widget(
                Label(
                    text="Select at least one subject above to choose topics.",
                    font_size=12, color=THEME.get("subtext", (0.4, 0.45, 0.5, 1)), size_hint_y=None, height=28
                )
            )
        else:
            for cid in sorted(self.selected_cat_ids):
                for t in topics_by_cat.get(cid, []):
                    tid = t["topic_id"]
                    ttb = self._ToggleButton(
                        text=f"[{t['cat_name']}] {t['topic_name']} ({t['q_count']} Qs)",
                        state="down" if tid in self.selected_topic_ids else "normal",
                        size_hint_y=None, height=40, font_size=12
                    )
                    ttb.bind(on_press=lambda inst, t_id=tid: self._toggle_topic(t_id))
                    self.body_box.add_widget(ttb)

        # 3. Question Count (20 to 100) + Negative Marking (On / Off)
        self.body_box.add_widget(
            Label(
                text=f"[b]3. Questions (20 - 100): Target {self.target_q_count}[/b]",
                markup=True, font_size=14, color=THEME["text"], size_hint_y=None, height=30
            )
        )
        cnt_row = BoxLayout(size_hint_y=None, height=40, spacing=6)
        for preset in (20, 40, 60, 80, 100):
            pb = self._ToggleButton(
                text=str(preset),
                state="down" if self.target_q_count == preset else "normal",
                font_size=13, bold=True
            )
            pb.bind(on_press=lambda inst, val=preset: self._set_target_count(val))
            cnt_row.add_widget(pb)
        self.body_box.add_widget(cnt_row)

        adj_row = BoxLayout(size_hint_y=None, height=38, spacing=8)
        b_minus = ModernButton(text="-5", bg_color=(0.35, 0.38, 0.45, 1))
        b_plus = ModernButton(text="+5", bg_color=(0.35, 0.38, 0.45, 1))
        neg_btn = self._ToggleButton(
            text="Negative Marking: ON (-0.25)" if self.neg_on else "Negative Marking: OFF",
            state="down" if self.neg_on else "normal",
            font_size=12, bold=True
        )
        b_minus.bind(on_press=lambda x: self._step_target_count(-5))
        b_plus.bind(on_press=lambda x: self._step_target_count(5))
        neg_btn.bind(on_press=lambda inst: self._toggle_neg_option())
        adj_row.add_widget(b_minus)
        adj_row.add_widget(b_plus)
        adj_row.add_widget(neg_btn)
        self.body_box.add_widget(adj_row)

        start_btn = ModernButton(
            text="Start Mixed Test",
            size_hint_y=None, height=48, bg_color=(0.1, 0.58, 0.35, 1)
        )
        start_btn.bind(on_press=self._start_custom_test)
        self.body_box.add_widget(start_btn)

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

    def _toggle_neg_option(self):
        self.neg_on = not self.neg_on
        self._render_builder()

    def _start_custom_test(self, instance):
        import random

        if not self.selected_cat_ids:
            self.notice_lbl.text = "Select at least 1 subject first."
            return
        if not self.selected_topic_ids:
            self.notice_lbl.text = "Select at least 1 topic from your chosen subjects."
            return

        conn = get_exam_conn()
        if not conn:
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
            self.notice_lbl.text = "No MCQs found in the selected topics."
            return

        requested = max(20, min(100, int(self.target_q_count)))
        actual_limit = min(requested, len(pool))
        random.shuffle(pool)
        self.test_questions = pool[:actual_limit]

        self.test_requested = requested
        self.test_index = 0
        self.test_answered = False
        self.test_correct = 0
        self.test_wrong = 0
        self.test_skipped = 0
        self.test_elapsed_sec = 0
        self.test_subjects_label = ", ".join(sorted({q.get("cat_name", "") for q in self.test_questions if q.get("cat_name")}))
        self.mode = "running"

        if actual_limit < requested:
            self.notice_lbl.text = f"Using {actual_limit} available MCQs (requested {requested}). Total marks: {actual_limit}."
        else:
            self.notice_lbl.text = f"Mixed Test: {actual_limit} MCQs | Max Marks: {actual_limit} | Neg: {'ON' if self.neg_on else 'OFF'}"

        self._stop_test_timer()
        self.test_timer_ev = Clock.schedule_interval(self._tick_test, 1)
        self._render_test_question()

    def _render_test_question(self):
        self.body_box.clear_widgets()
        total_q = len(self.test_questions)
        q = self.test_questions[self.test_index]
        self.test_answered = False
        self.hdr_lbl.text = f"[b]Mixed Q {self.test_index + 1} / {total_q}[/b]"

        q_lbl = WrapLabel(
            text=f"[{q.get('cat_name', 'Mixed')}] Q{self.test_index + 1}. {q['question_text']}",
            font_size=15, bold=True, color=THEME["text"], size_hint_y=None
        )
        self.body_box.add_widget(q_lbl)

        exp_lbl = WrapLabel(text="", font_size=12, color=(0.1, 0.5, 0.25, 1), size_hint_y=None)
        opt_btns = {}

        def _choose_opt(chosen_key):
            if self.test_answered:
                return
            self.test_answered = True
            correct = (q.get("correct_answer") or "").strip().upper()
            if chosen_key == correct:
                self.test_correct += 1
                opt_btns[chosen_key].set_bg((0.12, 0.6, 0.32, 1))
                exp_lbl.text = f"Correct! {q.get('explanation') or ''}"
            else:
                self.test_wrong += 1
                opt_btns[chosen_key].set_bg((0.75, 0.22, 0.2, 1))
                if correct in opt_btns:
                    opt_btns[correct].set_bg((0.12, 0.6, 0.32, 1))
                pen_note = f" (-{NEG_MARK_PENALTY})" if self.neg_on else ""
                exp_lbl.text = f"Wrong{pen_note}. Answer: {correct}. {q.get('explanation') or ''}"

        for k, col_name in (("A", "option_a"), ("B", "option_b"), ("C", "option_c"), ("D", "option_d")):
            btn = ModernButton(
                text=f"{k}. {q.get(col_name, '')}",
                size_hint_y=None, height=48, bg_color=(0.16, 0.42, 0.65, 1)
            )
            btn.bind(on_press=lambda inst, key=k: _choose_opt(key))
            opt_btns[k] = btn
            self.body_box.add_widget(btn)

        self.body_box.add_widget(exp_lbl)

        nav_row = BoxLayout(size_hint_y=None, height=44, spacing=8)
        b_skip = ModernButton(text="Skip", bg_color=(0.45, 0.45, 0.5, 1))
        is_last = self.test_index >= total_q - 1
        b_next = ModernButton(
            text="Finish Test" if is_last else "Next >",
            bg_color=(0.1, 0.58, 0.35, 1)
        )
        b_skip.bind(on_press=lambda x: self._advance_test(skipped=True))
        b_next.bind(on_press=lambda x: self._advance_test(skipped=False))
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

        self.hdr_lbl.text = "[b]Custom Test Completed[/b]"
        self.body_box.clear_widgets()

        mins, secs = divmod(self.test_elapsed_sec, 60)
        summary_txt = (
            f"[b]Score: {final_score:.2f} / {max_marks:.0f}[/b]\n"
            f"Right: {self.test_correct}  |  Wrong: {self.test_wrong}  |  Skipped: {self.test_skipped}\n"
            f"Negative Marking: {'ON (-0.25)' if self.neg_on else 'OFF'}  |  Time: {mins:02d}:{secs:02d}\n"
            f"Subjects: {self.test_subjects_label or '-'}"
        )
        self.body_box.add_widget(
            WrapLabel(text=summary_txt, markup=True, font_size=14, color=THEME["text"], size_hint_y=None)
        )

        b_stats = ModernButton(text="View Custom Stats", size_hint_y=None, height=46, bg_color=(0.22, 0.42, 0.68, 1))
        b_again = ModernButton(text="Build Another Test", size_hint_y=None, height=46, bg_color=(0.1, 0.58, 0.35, 1))
        b_stats.bind(on_press=lambda x: self._render_stats())
        b_again.bind(on_press=lambda x: self._render_builder())
        self.body_box.add_widget(b_stats)
        self.body_box.add_widget(b_again)

    def _render_stats(self):
        self.mode = "stats"
        self.hdr_lbl.text = "[b]Test Yourself Stats[/b]"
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

        self.notice_lbl.text = (
            f"Custom Tests: {runs_cnt}  |  Avg Accuracy: {avg_acc:.1f}%  |  Best Score: {best_sc:.2f}"
        )

        if not recent:
            self.body_box.add_widget(
                Label(
                    text="No custom tests recorded yet. Build one to see separate stats here.",
                    font_size=13, color=THEME.get("subtext", (0.4, 0.45, 0.5, 1)), size_hint_y=None, height=36
                )
            )
            return

        for r in recent:
            neg_str = "Neg ON" if r["neg_marking"] else "Neg OFF"
            line = (
                f"[b]Score {r['score']:.2f} / {r['max_marks']:.0f}[/b] ({r['accuracy_pct']:.1f}%) · {neg_str}\n"
                f"Right {r['correct_count']} / Wrong {r['wrong_count']} / Skip {r['skipped_count']} · {r['created_at']}\n"
                f"Subjects: {r['subjects_summary'] or '-'}"
            )
            self.body_box.add_widget(
                WrapLabel(text=line, markup=True, font_size=12, color=THEME["text"], size_hint_y=None)
            )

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
        self.subject_name = ""
        self.ssid = 0
        self.back_screen = "home"
        self.timer_ev = None
        self.remaining_sec = 0
        self.total_sec = 0
        self.neg_marking = False
        self.answered_current = False

        wrap = BoxLayout(padding=14)
        self.card = GlassCard(orientation="vertical", padding=16, spacing=10)

        # Top Bar: Quit | Timer | Neg Mark Switch
        top = BoxLayout(size_hint_y=None, height=44, spacing=8)
        b_quit = ModernButton(text="Quit", size_hint_x=0.22, bg_color=(0.55, 0.2, 0.2, 1))
        b_quit.bind(on_press=self.quit_quiz)
        self.timer_lbl = Label(text="00:00", bold=True, font_size=18, color=(0.85, 0.25, 0.15, 1), size_hint_x=0.33)

        neg_box = BoxLayout(size_hint_x=0.45, spacing=4)
        self.neg_lbl = Label(text="-0.25 Neg", font_size=13, color=THEME["text"], bold=True)
        self.neg_switch = Switch(active=False)
        self.neg_switch.bind(active=self._toggle_neg)
        neg_box.add_widget(self.neg_lbl)
        neg_box.add_widget(self.neg_switch)

        top.add_widget(b_quit)
        top.add_widget(self.timer_lbl)
        top.add_widget(neg_box)
        self.card.add_widget(top)

        prog_row = BoxLayout(size_hint_y=None, height=34, spacing=8)
        self.progress_lbl = Label(
            text="Q 1 / 1", size_hint_x=0.74, height=34, bold=True,
            color=THEME["subtext"], halign="left", valign="middle"
        )
        self.progress_lbl.bind(size=lambda lbl, sz: setattr(lbl, "text_size", (sz[0], None)))
        self.report_btn = ModernButton(
            text="Report", size_hint_x=0.26, height=32, bg_color=(0.75, 0.25, 0.18, 1)
        )
        self.report_btn.bind(on_press=self.open_report_popup)
        prog_row.add_widget(self.progress_lbl)
        prog_row.add_widget(self.report_btn)
        self.card.add_widget(prog_row)

        # Scrollable Question + Options
        scroll = ScrollView()
        body = BoxLayout(orientation="vertical", spacing=10, size_hint_y=None)
        body.bind(minimum_height=body.setter("height"))

        self.q_lbl = WrapLabel(text="", font_size=18, bold=True, color=THEME["text"], size_hint_y=None)
        body.add_widget(self.q_lbl)

        self.opt_btns = {}
        for key in ("A", "B", "C", "D"):
            b = ModernButton(text="", size_hint_y=None, height=54, bg_color=(0.16, 0.42, 0.65, 1))
            b.bind(on_press=lambda x, k=key: self.select_option(k))
            self.opt_btns[key] = b
            body.add_widget(b)

        self.exp_lbl = WrapLabel(text="", font_size=14, color=(0.1, 0.5, 0.25, 1), size_hint_y=None)
        body.add_widget(self.exp_lbl)

        scroll.add_widget(body)
        self.card.add_widget(scroll)

        # Bottom Controls
        bot = BoxLayout(size_hint_y=None, height=48, spacing=10)
        self.skip_btn = ModernButton(text="Skip", size_hint_x=0.35, bg_color=(0.45, 0.45, 0.5, 1))
        self.skip_btn.bind(on_press=self.skip_question)
        self.next_btn = ModernButton(text="Next >", size_hint_x=0.65, bg_color=(0.1, 0.58, 0.35, 1))
        self.next_btn.bind(on_press=self.next_question)
        bot.add_widget(self.skip_btn)
        bot.add_widget(self.next_btn)
        self.card.add_widget(bot)

        wrap.add_widget(self.card)
        self.add_widget(wrap)

    def open_report_popup(self, instance=None):
        if not self.questions or self.index >= len(self.questions):
            return
        q = self.questions[self.index]
        from kivy.uix.boxlayout import BoxLayout
        from kivy.uix.togglebutton import ToggleButton
        from kivy.uix.textinput import TextInput
        from kivy.uix.label import Label
        from kivy.uix.popup import Popup

        box = BoxLayout(orientation="vertical", padding=12, spacing=8)
        qid_disp = q.get("id") if q.get("id") is not None else "N/A"
        box.add_widget(
            Label(
                text=f"Report Question (ID: {qid_disp}) — Select reason(s):",
                size_hint_y=None, height=26, bold=True, color=(1, 1, 1, 1)
            )
        )

        reason_grid = BoxLayout(orientation="vertical", spacing=6, size_hint_y=None, height=160)
        reason_toggles = {}
        row1 = BoxLayout(spacing=6, size_hint_y=None, height=48)
        row2 = BoxLayout(spacing=6, size_hint_y=None, height=48)
        row3 = BoxLayout(spacing=6, size_hint_y=None, height=48)
        for idx, rname in enumerate(REPORT_REASONS):
            tb = ToggleButton(text=rname, font_size=12, size_hint_y=None, height=46)
            reason_toggles[rname] = tb
            if idx < 2:
                row1.add_widget(tb)
            elif idx < 4:
                row2.add_widget(tb)
            else:
                row3.add_widget(tb)
        reason_grid.add_widget(row1)
        reason_grid.add_widget(row2)
        reason_grid.add_widget(row3)
        box.add_widget(reason_grid)

        wc_lbl = Label(
            text="Custom error note (max 20 words): 0 / 20 words",
            size_hint_y=None, height=24, font_size=12, color=(0.85, 0.9, 0.95, 1)
        )
        box.add_widget(wc_lbl)

        note_in = TextInput(
            hint_text="Optional extra detail (up to 20 words)...",
            multiline=True, size_hint_y=None, height=68, font_size=13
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
        box.add_widget(note_in)

        status_lbl = Label(text="", size_hint_y=None, height=22, font_size=12, color=(1, 0.85, 0.3, 1))
        box.add_widget(status_lbl)

        btn_row = BoxLayout(size_hint_y=None, height=44, spacing=8)
        cancel_btn = ModernButton(text="Cancel", bg_color=(0.35, 0.35, 0.4, 1))
        submit_btn = ModernButton(text="Submit Report", bg_color=(0.12, 0.58, 0.35, 1))
        btn_row.add_widget(cancel_btn)
        btn_row.add_widget(submit_btn)
        box.add_widget(btn_row)

        pop = Popup(title="Report MCQ", content=box, size_hint=(0.92, 0.72))
        cancel_btn.bind(on_press=pop.dismiss)

        def _do_submit(btn_inst):
            chosen = [r for r, tb in reason_toggles.items() if tb.state == "down"]
            note_val = note_in.text.strip()
            if not chosen and not note_val:
                status_lbl.text = "Select a reason or type a short note (<=20 words)."
                return
            if _count_words(note_val) > 20:
                status_lbl.text = "Note must be 20 words or fewer."
                return
            mode, cnt = save_reported_mcq(q, chosen, note_val)
            if hasattr(self, "report_btn"):
                self.report_btn.text = f"Reported ({cnt})"
                self.report_btn.set_bg((0.35, 0.45, 0.55, 1))
            pop.dismiss()
            if hasattr(self, "exp_lbl"):
                tag = "Updated existing report" if mode == "updated" else "Report saved"
                self.exp_lbl.text = f"{tag} for Q ID {qid_disp} (Total reports on this MCQ: {cnt})."

        submit_btn.bind(on_press=_do_submit)
        pop.open()

    def _toggle_neg(self, inst, val):
        self.neg_marking = bool(val)

    def prepare_topic_quiz(self, ssid, topic_name, subject_name, back_screen="home"):
        self.ssid = ssid
        self.topic_name = topic_name
        self.subject_name = subject_name
        self.back_screen = back_screen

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
        self.q_lbl.color = THEME["text"]
        self.neg_lbl.color = THEME["text"]
        self.progress_lbl.color = THEME["subtext"]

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
        self.progress_lbl.text = f"{self.topic_name}  |  Q {self.index + 1} / {len(self.questions)}"
        self.q_lbl.text = f"Q{self.index + 1}. {q['question_text']}"
        self.exp_lbl.text = ""

        opts = {"A": q["option_a"], "B": q["option_b"], "C": q["option_c"], "D": q["option_d"]}
        for k, btn in self.opt_btns.items():
            btn.text = f"{k}. {opts[k]}"
            btn.disabled = False
            btn.set_bg((0.16, 0.42, 0.65, 1))

        self.next_btn.text = "Finish Quiz" if self.index == len(self.questions) - 1 else "Next >"

    def select_option(self, chosen):
        if self.answered_current or not self.questions:
            return
        self.answered_current = True
        q = self.questions[self.index]
        correct = q["correct_answer"].strip().upper()
        is_correct = chosen == correct

        for k, btn in self.opt_btns.items():
            btn.disabled = True
            if k == correct:
                btn.set_bg((0.12, 0.62, 0.3, 1))  # Green
            elif k == chosen and not is_correct:
                btn.set_bg((0.8, 0.18, 0.18, 1))  # Red
            else:
                btn.set_bg((0.45, 0.45, 0.5, 0.7))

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
        goto(self.manager, self.back_screen, "right")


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
        _ensure_quiz_ratings_table(conn)
        conn.execute(
            """
            INSERT INTO Quiz_Ratings (quiz_key, ssid, subject_name, topic_name, stars, tags, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(quiz_key) DO UPDATE SET
                ssid=excluded.ssid,
                subject_name=excluded.subject_name,
                topic_name=excluded.topic_name,
                stars=excluded.stars,
                tags=excluded.tags,
                updated_at=CURRENT_TIMESTAMP
            """,
            (qkey, ssid_int, subj_str, topic_str, s_val, ", ".join(clean_tags)),
        )
        conn.commit()
    finally:
        conn.close()


# --- SCREEN 4: RESULT SCREEN ---
class ResultScreen(Screen):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.session_log = []
        self.topic_name = ""

        wrap = BoxLayout(padding=20)
        self.card = GlassCard(orientation="vertical", padding=24, spacing=14)

        self.hdr = Label(text="[b]Quiz Completed![/b]", markup=True, font_size=26, color=THEME["text"], size_hint_y=None, height=44)
        self.score_lbl = Label(text="", markup=True, font_size=22, color=(0.1, 0.55, 0.3, 1), size_hint_y=None, height=64)
        self.detail_lbl = WrapLabel(text="", markup=True, font_size=16, color=THEME["text"], halign="center", size_hint_y=None)
        self.score_url = "https://Happysingh.pythonanywhere.com/api/score"
        self.sync_lbl = WrapLabel(
            text="", font_size=13, color=THEME["subtext"], halign="center", size_hint_y=None
        )


        self.rate_btn = ModernButton(
            text="Rate Quiz", size_hint_y=None, height=48, bg_color=(0.82, 0.48, 0.08, 1)
        )
        self.rate_btn.bind(on_press=self.open_rate_popup)

        b_rev = ModernButton(text="Review All Answers", size_hint_y=None, height=54, bg_color=(0.12, 0.45, 0.78, 1))
        b_rev.bind(on_press=self.open_review)

        b_perf = ModernButton(text="View Subject Accuracy", size_hint_y=None, height=50, bg_color=(0.12, 0.58, 0.42, 1))
        b_perf.bind(on_press=lambda x: goto(self.manager, "performance", "left"))

        b_home = ModernButton(text="Back to Home", size_hint_y=None, height=50, bg_color=(0.42, 0.44, 0.5, 1))
        b_home.bind(on_press=lambda x: goto(self.manager, "home", "right"))
        
        self.save_note_lbl = WrapLabel(
            text="", font_size=13, color=(0.14, 0.52, 0.38, 1), halign="center", size_hint_y=None
        )
        self.b_save_notes = ModernButton(text="Save Notes", size_hint_y=None, height=50, bg_color=(0.15, 0.52, 0.56, 1))
        self.b_save_notes.bind(on_press=self.save_current_quiz_notes)

        for w in (self.hdr, self.score_lbl, self.detail_lbl, self.sync_lbl, self.save_note_lbl, self.b_save_notes, self.rate_btn, b_rev, b_perf, b_home):
            self.card.add_widget(w)
        wrap.add_widget(self.card)
        self.add_widget(wrap)
       



    def on_pre_enter(self):
        sync_theme()
        self.card.refresh()
        self.hdr.color = THEME["text"]
        self.detail_lbl.color = THEME["text"]

    def open_rate_popup(self, instance=None):
        from kivy.uix.boxlayout import BoxLayout
        from kivy.uix.togglebutton import ToggleButton
        from kivy.uix.label import Label
        from kivy.uix.popup import Popup

        box = BoxLayout(orientation="vertical", padding=14, spacing=10)
        title_topic = self.topic_name or "This Quiz"
        box.add_widget(
            Label(
                text=f"[b]{title_topic}[/b]",
                markup=True, size_hint_y=None, height=26, font_size=15, color=(1, 1, 1, 1)
            )
        )

        star_status = Label(
            text="Tap a score: 1 to 5",
            size_hint_y=None, height=22, font_size=13, bold=True, color=(1, 0.82, 0.25, 1)
        )
        box.add_widget(star_status)

        star_btns = {}
        selected_stars = {"val": 0}
        star_row = BoxLayout(spacing=8, size_hint_y=None, height=46)

        def _pick_stars(n):
            selected_stars["val"] = n
            star_status.text = f"Score: {n} / 5"
            for idx, sb in star_btns.items():
                sb.state = "down" if idx <= n else "normal"

        for i in range(1, 6):
            sb = ToggleButton(text=str(i), font_size=16, bold=True, size_hint_y=None, height=44)
            sb.bind(on_press=lambda inst, val=i: _pick_stars(val))
            star_btns[i] = sb
            star_row.add_widget(sb)
        box.add_widget(star_row)

        box.add_widget(
            Label(
                text="Optional tags:",
                size_hint_y=None, height=22, font_size=13, color=(0.85, 0.9, 0.95, 1)
            )
        )

        tag_toggles = {}
        t_row1 = BoxLayout(spacing=8, size_hint_y=None, height=44)
        t_row2 = BoxLayout(spacing=8, size_hint_y=None, height=44)

        def _on_tag_press(inst, tname):
            if inst.state != "down":
                return
            if tname == "Too Easy" and "Too Tough" in tag_toggles:
                tag_toggles["Too Tough"].state = "normal"
            elif tname == "Too Tough" and "Too Easy" in tag_toggles:
                tag_toggles["Too Easy"].state = "normal"

        for idx, tname in enumerate(QUIZ_RATING_TAGS):
            tb = ToggleButton(text=tname, font_size=12, size_hint_y=None, height=42)
            tb.bind(on_press=lambda inst, name=tname: _on_tag_press(inst, name))
            tag_toggles[tname] = tb
            if idx < 2:
                t_row1.add_widget(tb)
            else:
                t_row2.add_widget(tb)
        box.add_widget(t_row1)
        box.add_widget(t_row2)

        msg_lbl = Label(text="", size_hint_y=None, height=22, font_size=12, color=(1, 0.85, 0.3, 1))
        box.add_widget(msg_lbl)

        act_row = BoxLayout(size_hint_y=None, height=44, spacing=8)
        skip_btn = ModernButton(text="Skip", bg_color=(0.35, 0.35, 0.4, 1))
        save_btn = ModernButton(text="Submit", bg_color=(0.12, 0.58, 0.35, 1))
        act_row.add_widget(skip_btn)
        act_row.add_widget(save_btn)
        box.add_widget(act_row)

        pop = Popup(title="Rate Quiz", content=box, size_hint=(0.92, 0.68))
        skip_btn.bind(on_press=pop.dismiss)

        def _do_save(btn_inst):
            if selected_stars["val"] < 1:
                msg_lbl.text = "Pick 1 to 5 first (or tap Skip)."
                return
            chosen_tags = [t for t, tb in tag_toggles.items() if tb.state == "down"]
            save_quiz_rating(
                ssid=getattr(self, "ssid", 0),
                subject_name=getattr(self, "subject_name", ""),
                topic_name=getattr(self, "topic_name", ""),
                stars=selected_stars["val"],
                tags=chosen_tags,
            )
            if hasattr(self, "rate_btn"):
                tag_suffix = f" · {', '.join(chosen_tags)}" if chosen_tags else ""
                self.rate_btn.text = f"Rated {selected_stars['val']}/5{tag_suffix}"
                self.rate_btn.set_bg((0.18, 0.55, 0.35, 1))
            pop.dismiss()

        save_btn.bind(on_press=_do_save)
        pop.open()

    def show_results(self, topic_name, session_log, neg_marking, time_used, subject_name="General", questions_data=None, ssid=0):
        if hasattr(self, "rate_btn"):
            self.rate_btn.text = "Rate Quiz"
            self.rate_btn.set_bg((0.82, 0.48, 0.08, 1))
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
        self.score_lbl.text = f"[b]Score: {final_score:.2f} / {total}[/b]"
        neg_txt = f"Negative Marking (-{NEG_MARK_PENALTY}): -{penalty:.2f}" if neg_marking else "Negative Marking: OFF"
        self.detail_lbl.text = (
            f"Correct: [b]{right}[/b]   |   Wrong: [b]{wrong}[/b]   |   Skipped: [b]{unatt}[/b]\n"
            f"Accuracy: [b]{acc:.1f}%[/b]   |   Time: [b]{mins:02d}:{secs:02d}[/b]\n"
            f"{neg_txt}"
        )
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
        box = BoxLayout(orientation="vertical", padding=16, spacing=12)
        msg = (
            f"[b]Unlock Chapter Notes (₹{NOTES_CHAPTER_PRICE_INR})[/b]\n"
            f"Save all {len(self.questions_data)} MCQs of '{self.topic_name}' inside your Saved Notes Vault."
        )
        box.add_widget(
            WrapLabel(
                text=msg,
                markup=True,
                halign="center",
                size_hint_y=None,
            )
        )
        close_btn = ModernButton(text="Close", size_hint_y=None, height=44, bg_color=(0.36, 0.45, 0.52, 1))
        box.add_widget(close_btn)
        pop = Popup(title="Premium Chapter Notes", content=box, size_hint=(0.86, 0.42))
        close_btn.bind(on_press=pop.dismiss)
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
                with urllib.request.urlopen(req, timeout=8) as resp:
                    ok = resp.status in (200, 201)
                msg = "Score synced to leaderboard!" if ok else "Leaderboard server returned an error."
            except Exception as e:
                msg = f"Offline / score queued locally ({e})."
            Clock.schedule_once(lambda dt: setattr(self.sync_lbl, "text", msg), 0)

        threading.Thread(target=_worker, daemon=True).start()
                      
                
        


# --- SCREEN 5: REVIEW ALL ANSWERS ---
class ReviewScreen(Screen):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.session_log = []
        self.current_filter = "all"

        wrap = BoxLayout(padding=14)
        self.card = GlassCard(orientation="vertical", padding=14, spacing=10)
        bar, self.head = make_header("Review Answers", lambda x: goto(self.manager, "result", "right"))
        self.card.add_widget(bar)

        # Filter Tabs: All | Wrong Only | Unattempted
        tabs = BoxLayout(size_hint_y=None, height=42, spacing=8)
        self.t_all = ModernButton(text="All", bg_color=(0.12, 0.45, 0.78, 1))
        self.t_wrong = ModernButton(text="Wrong Only", bg_color=(0.45, 0.45, 0.5, 1))
        self.t_unatt = ModernButton(text="Skipped", bg_color=(0.45, 0.45, 0.5, 1))
        self.t_all.bind(on_press=lambda x: self.apply_filter("all"))
        self.t_wrong.bind(on_press=lambda x: self.apply_filter("wrong"))
        self.t_unatt.bind(on_press=lambda x: self.apply_filter("unattempted"))
        tabs.add_widget(self.t_all)
        tabs.add_widget(self.t_wrong)
        tabs.add_widget(self.t_unatt)
        self.card.add_widget(tabs)

        scroll = ScrollView()
        self.list_box = BoxLayout(orientation="vertical", spacing=12, size_hint_y=None)
        self.list_box.bind(minimum_height=self.list_box.setter("height"))
        scroll.add_widget(self.list_box)
        self.card.add_widget(scroll)

        wrap.add_widget(self.card)
        self.add_widget(wrap)

    def on_pre_enter(self):
        sync_theme()
        self.card.refresh()
        self.head.color = THEME["text"]

    def load_review(self, topic_name, session_log):
        self.head.text = f"[b]Review: {topic_name}[/b]"
        self.session_log = session_log
        self.apply_filter("all")

    def apply_filter(self, flt):
        self.current_filter = flt
        self.t_all.set_bg((0.12, 0.45, 0.78, 1) if flt == "all" else (0.45, 0.45, 0.5, 1))
        self.t_wrong.set_bg((0.78, 0.18, 0.2, 1) if flt == "wrong" else (0.45, 0.45, 0.5, 1))
        self.t_unatt.set_bg((0.8, 0.48, 0.1, 1) if flt == "unattempted" else (0.45, 0.45, 0.5, 1))

        self.list_box.clear_widgets()
        items = [x for x in self.session_log if flt == "all" or x["status"] == flt]
        if not items:
            self.list_box.add_widget(WrapLabel(text="No questions in this filter.", color=THEME["text"], size_hint_y=None))
            return

        for idx, item in enumerate(items, 1):
            q = item["question"]
            box = BoxLayout(orientation="vertical", padding=10, spacing=6, size_hint_y=None)
            box.bind(minimum_height=box.setter("height"))
            with box.canvas.before:
                Color(0.5, 0.5, 0.5, 0.12)
                r = RoundedRectangle(pos=box.pos, size=box.size, radius=[10])
            box.bind(pos=lambda inst, val, rect=r: setattr(rect, "pos", val),
                     size=lambda inst, val, rect=r: setattr(rect, "size", val))

            opts = {"A": q["option_a"], "B": q["option_b"], "C": q["option_c"], "D": q["option_d"]}
            corr = item["correct"]
            chosen = item["chosen"]

            box.add_widget(WrapLabel(text=f"[b]{idx}. {q['question_text']}[/b]", markup=True, color=THEME["text"], size_hint_y=None))
            box.add_widget(WrapLabel(
                text=f"Correct Answer: [b]{corr}. {opts.get(corr, '')}[/b]",
                markup=True, color=(0.1, 0.58, 0.28, 1), size_hint_y=None
            ))
            if item["status"] == "wrong":
                box.add_widget(WrapLabel(
                    text=f"Your Answer: [b]{chosen}. {opts.get(chosen, '')}[/b]",
                    markup=True, color=(0.8, 0.18, 0.18, 1), size_hint_y=None
                ))
            elif item["status"] == "unattempted":
                box.add_widget(WrapLabel(text="Your Answer: [b]Skipped[/b]", markup=True, color=(0.8, 0.48, 0.1, 1), size_hint_y=None))

            if q.get("explanation"):
                box.add_widget(WrapLabel(text=f"Explanation: {q['explanation']}", color=THEME["subtext"], font_size=13, size_hint_y=None))
            self.list_box.add_widget(box)


# --- SCREEN 6: MY MISTAKES ---
class MistakesScreen(Screen):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        wrap = BoxLayout(padding=16)
        self.card = GlassCard(orientation="vertical", padding=16, spacing=10)
        bar, self.head = make_header("My Mistakes", lambda x: goto(self.manager, "home", "right"))
        self.card.add_widget(bar)

        self.all_btn = ModernButton(text="Practice All Mistakes", size_hint_y=None, height=52, bg_color=(0.78, 0.18, 0.2, 1))
        self.all_btn.bind(on_press=lambda x: self.start_mistakes_quiz(None))
        self.card.add_widget(self.all_btn)

        scroll = ScrollView()
        self.list_box = BoxLayout(orientation="vertical", spacing=10, size_hint_y=None)
        self.list_box.bind(minimum_height=self.list_box.setter("height"))
        scroll.add_widget(self.list_box)
        self.card.add_widget(scroll)

        wrap.add_widget(self.card)
        self.add_widget(wrap)

    def on_pre_enter(self):
        sync_theme()
        self.card.refresh()
        self.head.color = THEME["text"]
        self.load_mistakes()

    def load_mistakes(self):
        self.list_box.clear_widgets()
        conn = sqlite3.connect(USER_DB_PATH)
        rows = conn.execute(
            "SELECT subsubcat_id, subject_name, topic_name, COUNT(*) AS cnt "
            "FROM User_Mistakes GROUP BY subsubcat_id, topic_name ORDER BY cnt DESC"
        ).fetchall()
        conn.close()

        total = sum(r[3] for r in rows)
        self.all_btn.text = f"Practice All Mistakes ({total} MCQs)"
        self.all_btn.disabled = total == 0

        if not rows:
            self.list_box.add_widget(WrapLabel(
                text="Zero mistakes! Any question you miss in a quiz will appear here until you master it.",
                color=THEME["text"], size_hint_y=None
            ))
            return

        for ssid, subj, tname, cnt in rows:
            btn = ModernButton(
                text=f"{tname} ({subj}) — {cnt} Wrong",
                size_hint_y=None, height=52, bg_color=(0.72, 0.32, 0.18, 1)
            )
            btn.bind(on_press=lambda x, s=ssid, tn=tname: self.start_mistakes_quiz(s, tn))
            self.list_box.add_widget(btn)

    def start_mistakes_quiz(self, ssid=None, title="All Mistakes"):
        uconn = sqlite3.connect(USER_DB_PATH)
        if ssid is None:
            mrows = uconn.execute("SELECT question_id, subject_name, topic_name FROM User_Mistakes ORDER BY timestamp DESC").fetchall()
        else:
            mrows = uconn.execute(
                "SELECT question_id, subject_name, topic_name FROM User_Mistakes WHERE subsubcat_id=? ORDER BY timestamp DESC",
                (ssid,),
            ).fetchall()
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
class PerformanceScreen(Screen):
    FILTERS = [
        ("all", "All"),
        ("weak", "Weak (<50%)"),
        ("mid", "50-74%"),
        ("strong", "Strong (75%+)"),
        ("untouched", "0 Att"),
    ]

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.active_filter = "all"
        self.sort_mode = "weakest"
        self.filter_btns = {}

        wrap = BoxLayout(padding=14)
        self.card = GlassCard(orientation="vertical", padding=14, spacing=8)
        bar, self.head = make_header("Performance Stats", lambda x: goto(self.manager, "home", "right"))
        self.card.add_widget(bar)

        all_hdr = Label(
            text="[b]1. ALL-TIME STATS[/b]",
            markup=True, font_size=15, size_hint_y=None, height=24, halign="left"
        )
        all_hdr.bind(size=lambda lbl, sz: setattr(lbl, "text_size", (sz[0], None)))
        self.all_hdr = all_hdr
        self.card.add_widget(all_hdr)

        self.all_time_banner = WrapLabel(
            text="", markup=True, font_size=14, size_hint_y=None
        )
        self.card.add_widget(self.all_time_banner)

        subj_hdr_row = BoxLayout(size_hint_y=None, height=34, spacing=8)
        self.subj_hdr = Label(
            text="[b]2. ALL SUBJECTS[/b]",
            markup=True, font_size=15, halign="left", valign="middle", size_hint_x=0.62
        )
        self.subj_hdr.bind(size=lambda lbl, sz: setattr(lbl, "text_size", (sz[0], None)))
        self.sort_btn = ModernButton(
            text="Sort: Weakest", size_hint_x=0.38, bg_color=(0.24, 0.42, 0.68, 1)
        )
        self.sort_btn.bind(on_press=self._toggle_sort)
        subj_hdr_row.add_widget(self.subj_hdr)
        subj_hdr_row.add_widget(self.sort_btn)
        self.card.add_widget(subj_hdr_row)

        filter_bar = BoxLayout(size_hint_y=None, height=34, spacing=4)
        for key, label in self.FILTERS:
            btn = Button(
                text=label, font_size=11, bold=True,
                background_normal="", background_color=(0.35, 0.38, 0.44, 1)
            )
            btn.bind(on_press=lambda b, k=key: self._set_filter(k))
            self.filter_btns[key] = btn
            filter_bar.add_widget(btn)
        self.card.add_widget(filter_bar)

        scroll = ScrollView()
        self.list_box = BoxLayout(orientation="vertical", spacing=10, size_hint_y=None)
        self.list_box.bind(minimum_height=self.list_box.setter("height"))
        scroll.add_widget(self.list_box)
        self.card.add_widget(scroll)

        b_reset = ModernButton(text="Reset Accuracy Stats", size_hint_y=None, height=42, bg_color=(0.45, 0.45, 0.5, 1))
        b_reset.bind(on_press=self.reset_stats)
        self.card.add_widget(b_reset)

        wrap.add_widget(self.card)
        self.add_widget(wrap)

    def _set_filter(self, key):
        self.active_filter = key
        self._refresh_filter_styles()
        self.load_stats()

    def _toggle_sort(self, instance):
        if self.sort_mode == "weakest":
            self.sort_mode = "alpha"
            self.sort_btn.text = "Sort: A-Z"
        else:
            self.sort_mode = "weakest"
            self.sort_btn.text = "Sort: Weakest"
        self.load_stats()

    def _refresh_filter_styles(self):
        for k, btn in self.filter_btns.items():
            if k == self.active_filter:
                btn.background_color = (0.12, 0.58, 0.34, 1)
            else:
                btn.background_color = (0.55, 0.58, 0.64, 1) if not THEME["dark"] else (0.28, 0.31, 0.38, 1)

    def on_pre_enter(self):
        sync_theme()
        self.card.refresh()
        self.head.color = THEME["text"]
        self.all_hdr.color = THEME["text"]
        self.subj_hdr.color = THEME["text"]
        self.all_time_banner.color = (0.38, 0.72, 1.0, 1) if THEME["dark"] else (0.1, 0.36, 0.68, 1)
        self._refresh_filter_styles()
        self.load_stats()

    def load_stats(self):
        self.list_box.clear_widgets()
        conn = sqlite3.connect(USER_DB_PATH)
        _ensure_stats_schema(conn)
        s_rows = conn.execute(
            "SELECT subject_name, attempted, correct, wrong, skipped, total_sec FROM Subject_Stats"
        ).fetchall()
        d_rows = conn.execute(
            "SELECT stat_date, attempted, correct, wrong, skipped, total_sec FROM All_Time_Daily_Stats"
        ).fetchall()
        conn.close()

        stats_by_subj = {}
        for subj, att, corr, wrong, skip, tsec in s_rows:
            a = int(att or 0)
            c = int(corr or 0)
            w = int(wrong if wrong is not None else max(a - c, 0))
            sk = int(skip or 0)
            ts = float(tsec or 0.0)
            stats_by_subj[(subj or "General").strip()] = (a, c, w, sk, ts)

        tot_att = sum(x[0] for x in stats_by_subj.values())
        tot_corr = sum(x[1] for x in stats_by_subj.values())
        tot_wrong = sum(x[2] for x in stats_by_subj.values())
        tot_skip = sum(x[3] for x in stats_by_subj.values())
        tot_sec = sum(x[4] for x in stats_by_subj.values())

        if not tot_att and not tot_skip and d_rows:
            tot_att = sum(int(r[1] or 0) for r in d_rows)
            tot_corr = sum(int(r[2] or 0) for r in d_rows)
            tot_wrong = sum(int(r[3] if r[3] is not None else max((r[1] or 0) - (r[2] or 0), 0)) for r in d_rows)
            tot_skip = sum(int(r[4] or 0) for r in d_rows)
            tot_sec = sum(float(r[5] or 0.0) for r in d_rows)

        overall_pct = (tot_corr / tot_att) * 100.0 if tot_att > 0 else 0.0
        all_denom = tot_att + tot_skip
        all_time_per_mcq = _fmt_sec_per_mcq(tot_sec, all_denom)

        self.all_time_banner.text = (
            f"[b]Attempted:[/b] {tot_att}  |  [b]Right:[/b] {tot_corr}  |  "
            f"[b]Wrong:[/b] {tot_wrong}  |  [b]Skipped:[/b] {tot_skip}\n"
            f"[b]Time/MCQ:[/b] {all_time_per_mcq}  |  [b]Accuracy:[/b] {overall_pct:.1f}%"
        )

        all_subjects = get_all_subject_names()
        items = []
        for subj in all_subjects:
            a, c, w, sk, ts = stats_by_subj.get(subj, (0, 0, 0, 0, 0.0))
            pct = (c / a) * 100.0 if a > 0 else 0.0
            t_per_mcq = _fmt_sec_per_mcq(ts, a + sk)
            if a == 0:
                bucket, tag, col = "untouched", "No Attempts", THEME["subtext"]
            elif pct >= 75:
                bucket, tag, col = "strong", "Strong", (0.1, 0.6, 0.3, 1)
            elif pct >= 50:
                bucket, tag, col = "mid", "Needs Practice", (0.85, 0.48, 0.08, 1)
            else:
                bucket, tag, col = "weak", "Weak", (0.8, 0.18, 0.18, 1)
            items.append({
                "subj": subj, "att": a, "corr": c, "wrong": w, "skip": sk,
                "pct": pct, "t_per_mcq": t_per_mcq, "bucket": bucket, "tag": tag, "col": col,
            })

        if self.active_filter != "all":
            items = [it for it in items if it["bucket"] == self.active_filter]

        if self.sort_mode == "weakest":
            items.sort(key=lambda it: (it["att"] == 0, it["pct"], it["subj"].lower()))
        else:
            items.sort(key=lambda it: it["subj"].lower())

        if not items:
            empty_lbl = WrapLabel(
                text="No subjects match this filter yet.",
                font_size=14, color=THEME["subtext"], size_hint_y=None
            )
            self.list_box.add_widget(empty_lbl)
            return

        for it in items:
            row_box = BoxLayout(orientation="vertical", spacing=3, size_hint_y=None, height=74)
            top_lbl = Label(
                text=f"[b]{it['subj']}[/b] — {it['pct']:.1f}% Accuracy  [{it['tag']}]",
                markup=True, color=it["col"], font_size=14,
                size_hint_y=None, height=24, halign="left"
            )
            top_lbl.bind(size=lambda lbl, sz: setattr(lbl, "text_size", (sz[0], None)))

            sub_lbl = Label(
                text=f"Att: {it['att']} | Right: {it['corr']} | Wrong: {it['wrong']} | Skip: {it['skip']} | Time/MCQ: {it['t_per_mcq']}",
                color=THEME["text"], font_size=12,
                size_hint_y=None, height=20, halign="left"
            )
            sub_lbl.bind(size=lambda lbl, sz: setattr(lbl, "text_size", (sz[0], None)))

            bar = ProgressBar(max=100, value=it["pct"] if it["att"] > 0 else 0, size_hint_y=None, height=16)
            row_box.add_widget(top_lbl)
            row_box.add_widget(sub_lbl)
            row_box.add_widget(bar)
            self.list_box.add_widget(row_box)

    def reset_stats(self, instance):
        conn = sqlite3.connect(USER_DB_PATH)
        _ensure_stats_schema(conn)
        conn.execute("DELETE FROM Subject_Stats")
        conn.execute("DELETE FROM All_Time_Daily_Stats")
        conn.commit()
        conn.close()
        self.load_stats()


# --- SCREEN 8: LEADERBOARD (ALL-TIME & LAST WEEK) ---
class LeaderboardScreen(Screen):
    LEADERBOARD_URL = "https://Happysingh.pythonanywhere.com/api/leaderboard"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.period = "all_time"

        wrap = BoxLayout(padding=16)
        self.card = GlassCard(orientation="vertical", padding=16, spacing=10)
        bar, self.head = make_header("Leaderboard", lambda x: goto(self.manager, "home", "right"))
        self.card.add_widget(bar)

        tabs = BoxLayout(size_hint_y=None, height=42, spacing=8)
        self.tab_all = ModernButton(text="All-Time", bg_color=(0.12, 0.45, 0.78, 1))
        self.tab_week = ModernButton(text="Last Week", bg_color=(0.45, 0.45, 0.5, 1))
        self.tab_all.bind(on_press=lambda x: self.load_board("all_time"))
        self.tab_week.bind(on_press=lambda x: self.load_board("weekly"))
        tabs.add_widget(self.tab_all)
        tabs.add_widget(self.tab_week)
        self.card.add_widget(tabs)

        self.status_lbl = WrapLabel(text="", font_size=13, color=THEME["subtext"], size_hint_y=None)
        self.card.add_widget(self.status_lbl)

        scroll = ScrollView()
        self.list_box = BoxLayout(orientation="vertical", spacing=8, size_hint_y=None)
        self.list_box.bind(minimum_height=self.list_box.setter("height"))
        scroll.add_widget(self.list_box)
        self.card.add_widget(scroll)

        wrap.add_widget(self.card)
        self.add_widget(wrap)

    def on_pre_enter(self):
        sync_theme()
        self.card.refresh()
        self.head.color = THEME["text"]
        self.status_lbl.color = THEME["subtext"]
        self.load_board(self.period)

    def load_board(self, period):
        self.period = period
        self.tab_all.set_bg((0.12, 0.45, 0.78, 1) if period == "all_time" else (0.45, 0.45, 0.5, 1))
        self.tab_week.set_bg((0.85, 0.45, 0.08, 1) if period == "weekly" else (0.45, 0.45, 0.5, 1))
        self.list_box.clear_widgets()

        if "YOUR_USERNAME" in self.LEADERBOARD_URL:
            self.status_lbl.text = "Set LEADERBOARD_URL once your API is live on PythonAnywhere."
            self.list_box.add_widget(WrapLabel(
                text="Leaderboard API not configured yet.\n\nOnce hosted, Top 50 All-Time and Last Week scores will appear here.",
                color=THEME["text"], size_hint_y=None
            ))
            return

        self.status_lbl.text = "Loading rankings..."
        try:
            url = f"{self.LEADERBOARD_URL}?type={period}"
            with urllib.request.urlopen(url, timeout=8) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            entries = payload.get("entries", [])
            self.status_lbl.text = f"Showing Top {len(entries)} ({'Last 7 Days' if period == 'weekly' else 'All-Time'})"
            if not entries:
                self.list_box.add_widget(WrapLabel(text="No scores submitted yet.", color=THEME["text"], size_hint_y=None))
                return
            for item in entries:
                row = ModernButton(
                    text=f"#{item['rank']}   {item['display_name']}   —   {item['score']} pts",
                    size_hint_y=None, height=46, bg_color=(0.16, 0.42, 0.65, 1)
                )
                self.list_box.add_widget(row)
        except Exception as e:
            self.status_lbl.text = f"Could not load leaderboard: {e}"


# --- MAIN APP ---
# --- SCREEN 9: ABOUT AUTHOR ---
class AboutAuthorScreen(Screen):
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
        wrap = BoxLayout(padding=16)
        self.card = GlassCard(orientation="vertical", padding=16, spacing=10)
        bar, self.head = make_header("About Author", lambda x: goto(self.manager, "home", "right"))
        self.card.add_widget(bar)

        scroll = ScrollView()
        body = BoxLayout(orientation="vertical", spacing=10, size_hint_y=None)
        body.bind(minimum_height=body.setter("height"))

        self.sec1_hdr = Label(
            text="[b]1. AUTHOR DETAILS[/b]",
            markup=True, font_size=15, size_hint_y=None, height=26, halign="left"
        )
        self.sec1_hdr.bind(size=lambda lbl, sz: setattr(lbl, "text_size", (sz[0], None)))
        body.add_widget(self.sec1_hdr)

        self.details_lbl = WrapLabel(
            text="", markup=True, font_size=14, size_hint_y=None
        )
        body.add_widget(self.details_lbl)

        copy_btn = ModernButton(
            text="Copy Telegram Channel Link",
            size_hint_y=None, height=40, bg_color=(0.14, 0.44, 0.72, 1)
        )
        copy_btn.bind(on_press=self._copy_telegram)
        body.add_widget(copy_btn)

        self.copy_status = Label(
            text="", font_size=12, color=(0.1, 0.6, 0.25, 1), size_hint_y=None, height=20, halign="left"
        )
        self.copy_status.bind(size=lambda lbl, sz: setattr(lbl, "text_size", (sz[0], None)))
        body.add_widget(self.copy_status)

        self.sec2_hdr = Label(
            text="[b]2. ABOUT THE AUTHOR & PLATFORM[/b]",
            markup=True, font_size=15, size_hint_y=None, height=28, halign="left"
        )
        self.sec2_hdr.bind(size=lambda lbl, sz: setattr(lbl, "text_size", (sz[0], None)))
        body.add_widget(self.sec2_hdr)

        self.bio_lbl = WrapLabel(
            text=self.ABOUT_PARAGRAPH, font_size=14, size_hint_y=None
        )
        body.add_widget(self.bio_lbl)

        scroll.add_widget(body)
        self.card.add_widget(scroll)
        wrap.add_widget(self.card)
        self.add_widget(wrap)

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
        self.card.refresh()
        self.head.color = THEME["text"]
        self.sec1_hdr.color = THEME["text"]
        self.sec2_hdr.color = THEME["text"]
        self.details_lbl.color = THEME["text"]
        self.bio_lbl.color = THEME["text"]
        self.copy_status.text = ""
        lines = [f"[b]{k}:[/b] {v}" for k, v in self.AUTHOR_DETAILS]
        self.details_lbl.text = "\n".join(lines)


class StudentApp(App):
    def build(self):
        try:
            return self._real_build()
        except Exception:
            return TextInput(text="CRASH LOG:\n\n" + traceback.format_exc(), readonly=True, font_size="12sp")

    def _real_build(self):
        global EXAM_DB_PATH, USER_DB_PATH
        if "ANDROID_ARGUMENT" in os.environ:
            os.makedirs(self.user_data_dir, exist_ok=True)
            USER_DB_PATH = os.path.join(self.user_data_dir, "user_data.db")
            local_app_db = os.path.join(self.user_data_dir, "exam_bank.db")
            bundled_db = os.path.join(os.path.dirname(os.path.abspath(__file__)), "exam_bank.db")
            if not os.path.exists(local_app_db) and os.path.exists(bundled_db):
                import shutil
                shutil.copy2(bundled_db, local_app_db)
        EXAM_DB_PATH = _resolve_exam_db_path(self)
        init_user_db()
        sync_theme()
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
            (AboutAuthorScreen, "about_author")
        ):
            sm.add_widget(cls(name=name))
        sm.current = "splash"
        return sm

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
