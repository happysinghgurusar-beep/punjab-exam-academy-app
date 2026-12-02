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
from kivy.uix.gridlayout import GridLayout
from kivy.uix.scrollview import ScrollView
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.uix.switch import Switch
from kivy.uix.popup import Popup
from kivy.uix.progressbar import ProgressBar
from kivy.uix.screenmanager import ScreenManager, Screen, SlideTransition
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
        base = os.path.join(os.path.expanduser("~"), ".punjab_exam_academy")
        os.makedirs(base, exist_ok=True)
        return base
    return "/storage/emulated/0/Download"

EXAM_DB_PATH = os.path.join(_resolve_db_dir(), "exam_bank.db")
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
        text="[b]Welcome to Punjab Exam Academy[/b]\nSet your Leaderboard profile:",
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
        wrap = BoxLayout(padding=16)
        self.card = GlassCard(orientation="vertical", padding=18, spacing=12)

        self.title_lbl = Label(
            text="[b]Punjab Exam Academy[/b]",
            markup=True, font_size=26, color=THEME["text"], size_hint_y=None, height=44
        )
        self.card.add_widget(self.title_lbl)

        # Daily Quiz Banner
        self.daily_btn = ModernButton(
            text="Daily Quiz: Not Set", size_hint_y=None, height=52, bg_color=(0.85, 0.45, 0.08, 1)
        )
        self.daily_btn.bind(on_press=self.open_daily_quiz)
        self.card.add_widget(self.daily_btn)

        # Quick Action Row: My Mistakes + My Performance
        quick_row = BoxLayout(size_hint_y=None, height=52, spacing=10)
        self.mistakes_btn = ModernButton(text="My Mistakes (0)", bg_color=(0.78, 0.18, 0.2, 1))
        self.mistakes_btn.bind(on_press=lambda x: goto(self.manager, "mistakes", "left"))
        self.perf_btn = ModernButton(text="My Performance", bg_color=(0.12, 0.55, 0.4, 1))
        self.perf_btn.bind(on_press=lambda x: goto(self.manager, "performance", "left"))
        quick_row.add_widget(self.mistakes_btn)
        quick_row.add_widget(self.perf_btn)
        self.card.add_widget(quick_row)
        
                # Leaderboard button
        self.board_btn = ModernButton(
            text="Leaderboard (All-Time & Weekly)",
            size_hint_y=None,
            height=46,
            bg_color=(0.35, 0.25, 0.65, 1),
        )
        self.board_btn.bind(on_press=lambda x: goto(self.manager, "leaderboard", "left"))
        self.card.add_widget(self.board_btn)

        self.about_btn = ModernButton(
            text="About Author",
            size_hint_y=None,
            height=42,
            bg_color=(0.16, 0.52, 0.48, 1),
        )
        self.about_btn.bind(on_press=lambda x: goto(self.manager, "about_author", "left"))
        self.card.add_widget(self.about_btn)



        # Subjects List
        self.sub_hdr = Label(
            text="[b]Subjects & Mock Tests[/b]", markup=True, font_size=17,
            color=THEME["text"], size_hint_y=None, height=30, halign="left"
        )
        self.card.add_widget(self.sub_hdr)

        scroll = ScrollView()
        self.cat_list = BoxLayout(orientation="vertical", spacing=10, size_hint_y=None)
        self.cat_list.bind(minimum_height=self.cat_list.setter("height"))
        scroll.add_widget(self.cat_list)
        self.card.add_widget(scroll)

        # Sync Button
        self.sync_status = Label(text="", size_hint_y=None, height=22, font_size=13, color=(0.1, 0.6, 0.25, 1))
        self.sync_btn = ModernButton(text="Sync New Quizzes", size_hint_y=None, height=48, bg_color=(0.12, 0.38, 0.78, 1))
        self.sync_btn.bind(on_press=self.sync_db)
        self.card.add_widget(self.sync_status)
        self.card.add_widget(self.sync_btn)

        wrap.add_widget(self.card)
        self.add_widget(wrap)
        self.daily_meta = None

    def on_pre_enter(self):
        sync_theme()
        self.card.refresh()
        self.title_lbl.color = THEME["text"]
        self.sub_hdr.color = THEME["text"]
        self.mistakes_btn.text = f"My Mistakes ({get_mistake_count()})"
        self.load_home_data()

    def load_home_data(self):
        self.cat_list.clear_widgets()
        self.daily_meta = None
        conn = get_exam_conn()
        if not conn:
            self.daily_btn.text = "Database Not Found — Tap Sync"
            self.cat_list.add_widget(
                WrapLabel(text="No exam_bank.db found in Downloads. Tap 'Sync New Quizzes' below.", color=THEME["text"], size_hint_y=None)
            )
            return

        try:
            # Load Daily Quiz
            drow = conn.execute(
                "SELECT ss.id AS ssid, ss.name AS topic, c.name AS subject "
                "FROM SubSubcategories ss "
                "JOIN Subcategories s ON ss.subcat_id = s.id "
                "JOIN Categories c ON s.cat_id = c.id "
                "WHERE ss.is_daily = 1 LIMIT 1"
            ).fetchone()
            if drow:
                self.daily_meta = dict(drow)
                self.daily_btn.text = f"Today's Daily Quiz: {drow['topic']}"
            else:
                self.daily_btn.text = "Daily Quiz: None Set"

            # Load Categories
            cats = conn.execute("SELECT id, name, is_premium FROM Categories ORDER BY id ASC").fetchall()
            for cat in cats:
                tag = " [PRO]" if cat["is_premium"] else ""
                col = (0.55, 0.25, 0.7, 1) if cat["is_premium"] else (0.1, 0.48, 0.72, 1)
                btn = ModernButton(text=f"{cat['name']}{tag}", size_hint_y=None, height=52, bg_color=col)
                btn.bind(on_press=lambda x, cid=cat["id"], cname=cat["name"]: self.open_subject(cid, cname))
                self.cat_list.add_widget(btn)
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


# --- SCREEN 3: QUIZ ENGINE (TIMER + NEGATIVE MARKING + STRICT ASC ORDER) ---
class QuizScreen(Screen):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.questions = []
        self.index = 0
        self.session_log = []  # Stores full review data
        self.topic_name = ""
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

        self.progress_lbl = Label(text="Q 1 / 1", size_hint_y=None, height=24, bold=True, color=THEME["subtext"])
        self.card.add_widget(self.progress_lbl)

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
        )
        goto(self.manager, "result", "left")

    def quit_quiz(self, instance):
        self._stop_timer()
        goto(self.manager, self.back_screen, "right")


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


        b_rev = ModernButton(text="Review All Answers", size_hint_y=None, height=54, bg_color=(0.12, 0.45, 0.78, 1))
        b_rev.bind(on_press=self.open_review)

        b_perf = ModernButton(text="View Subject Accuracy", size_hint_y=None, height=50, bg_color=(0.12, 0.58, 0.42, 1))
        b_perf.bind(on_press=lambda x: goto(self.manager, "performance", "left"))

        b_home = ModernButton(text="Back to Home", size_hint_y=None, height=50, bg_color=(0.42, 0.44, 0.5, 1))
        b_home.bind(on_press=lambda x: goto(self.manager, "home", "right"))
        
        for w in (self.hdr, self.score_lbl, self.detail_lbl, self.sync_lbl, b_rev, b_perf, b_home):
            self.card.add_widget(w)
        wrap.add_widget(self.card)
        self.add_widget(wrap)
       



    def on_pre_enter(self):
        sync_theme()
        self.card.refresh()
        self.hdr.color = THEME["text"]
        self.detail_lbl.color = THEME["text"]

    def show_results(self, topic_name, session_log, neg_marking, time_used):
        self.topic_name = topic_name
        self.session_log = session_log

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
        ("Email", "email id"),
        ("Telegram Channel", "telegram link"),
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
        try:
            from kivy.core.clipboard import Clipboard
            Clipboard.copy("telegram link")
            self.copy_status.text = "Copied Telegram link to clipboard."
        except Exception:
            self.copy_status.text = "Telegram link: telegram link"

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
            EXAM_DB_PATH = os.path.join(self.user_data_dir, "exam_bank.db")
            USER_DB_PATH = os.path.join(self.user_data_dir, "user_data.db")
            bundled_db = os.path.join(os.path.dirname(os.path.abspath(__file__)), "exam_bank.db")
            if not os.path.exists(EXAM_DB_PATH) and os.path.exists(bundled_db):
                import shutil
                shutil.copy2(bundled_db, EXAM_DB_PATH)
        init_user_db()
        sync_theme()
        sm = ScreenManager()
        for cls, name in (
            (HomeScreen, "home"),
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
        return sm

    def on_start(self):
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
