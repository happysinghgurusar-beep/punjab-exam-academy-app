from kivy.graphics import Ellipse
from kivy.properties import BooleanProperty, NumericProperty
from kivy.animation import Animation
"""
RxBank / Punjab Exam Academy — Modern UI Kit (Phase 1)
Central design tokens, typography, vector icons, and reusable Kivy widgets.
"""

import os
from kivy.core.text import LabelBase
from kivy.metrics import dp, sp

# =============================================================================
# 1. COLOR TOKENS (RGBA 0..1)
# =============================================================================
def _hex(h, alpha=1.0):
    h = h.lstrip("#")
    return (
        int(h[0:2], 16) / 255.0,
        int(h[2:4], 16) / 255.0,
        int(h[4:6], 16) / 255.0,
        alpha,
    )


COLORS = {
    "surface": (1.0, 1.0, 1.0, 1.0),
    # Surfaces
    "bg": _hex("#F4F7FA"),              # Soft cool off-white canvas
    "card": _hex("#FFFFFF"),            # Crisp white elevated card
    "card_border": _hex("#E2E8F0"),     # Subtle hairline border
    "shadow": (0.06, 0.12, 0.25, 0.08), # Soft navy-tinted drop shadow

    # Hero & Brand
    "hero_bg": _hex("#0F2B6B"),         # Deep Navy hero card
    "hero_bg_light": _hex("#1B3F8B"),   # Lighter navy accent
    "hero_track": (1, 1, 1, 0.18),      # Translucent progress track on navy

    # Accents
    "lime": _hex("#84CC16"),            # Primary CTA & active tab
    "lime_dark": _hex("#65A30D"),       # Pressed state for lime buttons
    "lime_soft": _hex("#ECFCCB"),       # Soft lime badge background
    "blue": _hex("#3B82F6"),            # Secondary medical blue
    "blue_dark": _hex("#2563EB"),       # Pressed state for blue buttons
    "blue_soft": _hex("#DBEAFE"),       # Soft blue badge background

    # Semantic States
    "success": _hex("#16A34A"),
    "success_soft": _hex("#DCFCE7"),
    "danger": _hex("#DC2626"),
    "danger_soft": _hex("#FEE2E2"),
    "warning": _hex("#F59E0B"),
    "warning_soft": _hex("#FEF3C7"),

    # Typography
    "text": _hex("#0F172A"),            # Primary dark slate
    "subtext": _hex("#64748B"),         # Muted slate
    "muted": _hex("#94A3B8"),           # Placeholder / inactive nav
    "white": _hex("#FFFFFF"),
    "white_soft": (1, 1, 1, 0.78),      # Subtext on navy hero
}

# =============================================================================
# 2. RESPONSIVE METRICS (dp / sp)
# =============================================================================
METRICS = {
    "pad_screen": dp(16),
    "pad_card": dp(16),
    "gap_sm": dp(8),
    "gap_md": dp(12),
    "gap_lg": dp(18),

    "radius_card": dp(18),
    "radius_hero": dp(22),
    "radius_input": dp(14),
    "radius_nav": dp(28),

    "h_nav": dp(64),
    "h_btn": dp(44),
    "h_progress": dp(7),
    "size_badge": dp(44),

    "font_h1": sp(24),
    "font_h2": sp(18),
    "font_h3": sp(15),
    "font_body": sp(14),
    "font_sub": sp(12),
    "font_tiny": sp(11),
}

# =============================================================================
# 3. SMART FONT LOADER (Pydroid 3 + Buildozer APK safe)
# =============================================================================
FONT_REGULAR = "Poppins"
FONT_BOLD = "PoppinsBold"
FONT_ICON = "MaterialIcons"

_FONTS_REGISTERED = False


def _find_font_dir():
    base_dir = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(base_dir, "assets", "fonts"),
        os.path.join(os.getcwd(), "assets", "fonts"),
        "/storage/emulated/0/Download/assets/fonts",
    ]
    for path in candidates:
        if os.path.isdir(path):
            return path
    return None


def register_fonts():
    global _FONTS_REGISTERED
    if _FONTS_REGISTERED:
        return True

    font_dir = _find_font_dir()
    if not font_dir:
        return False

    reg_p = os.path.join(font_dir, "Poppins-Regular.ttf")
    bold_p = os.path.join(font_dir, "Poppins-Bold.ttf")
    icon_p = os.path.join(font_dir, "MaterialIcons-Regular.ttf")

    if os.path.isfile(reg_p):
        LabelBase.register(
            name=FONT_REGULAR,
            fn_regular=reg_p,
            fn_bold=bold_p if os.path.isfile(bold_p) else reg_p,
        )
    if os.path.isfile(bold_p):
        LabelBase.register(name=FONT_BOLD, fn_regular=bold_p)
    if os.path.isfile(icon_p):
        LabelBase.register(name=FONT_ICON, fn_regular=icon_p)

    _FONTS_REGISTERED = True
    return True


# =============================================================================
# 4. MATERIAL ICONS REGISTRY (Classic MaterialIcons-Regular.ttf codepoints)
# =============================================================================
ICONS = {
    # Navigation
    "home": "\ue88a",
    "quiz": "\ue85d",
    "profile": "\ue7fd",

    # Header & Actions
    "search": "\ue8b6",
    "bell": "\ue7f5",
    "bookmark": "\ue867",
    "bookmark_filled": "\ue866",
    "sync": "\ue627",
    "edit": "\ue3c9",
    "flag": "\ue153",
    "chevron_right": "\ue5cc",
    "arrow_back": "\ue5c4",
    "check": "\ue5ca",
    "close": "\ue5cd",

    # Gamification & Subjects
    "flame": "\ue80e",
    "star": "\ue838",
    "trophy": "\ue8d0",
    "timer": "\ue425",
    "pharmacy": "\ue550",      # Pharmacology / Pharmaceutics
    "hospital": "\ue548",      # Clinical / Anatomy
    "leaf": "\ue545",          # Pharmacognosy
    "school": "\ue80c",        # Pharma Chemistry / General
    "notes": "\ue873",         # Saved Notes
    "book": "\ue865",          # Subjects / Study
}


# =============================================================================
# 5. CORE REUSABLE WIDGETS (Subphase 1.2)
# =============================================================================
from kivy.graphics import Color, Ellipse, Line, RoundedRectangle
from kivy.properties import ListProperty, NumericProperty, StringProperty
from kivy.uix.behaviors import ButtonBehavior
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.widget import Widget


class ElevatedCard(BoxLayout):
    """Rounded white card with a subtle drop shadow and hairline border."""

    bg_color = ListProperty(COLORS["card"])
    border_color = ListProperty(COLORS["card_border"])
    radius = NumericProperty(METRICS["radius_card"])

    def __init__(self, **kwargs):
        kwargs.setdefault("orientation", "vertical")
        kwargs.setdefault("padding", METRICS["pad_card"])
        kwargs.setdefault("spacing", METRICS["gap_sm"])
        kwargs.setdefault("bg_color", list(COLORS["card"]))
        kwargs.setdefault("border_color", list(COLORS["card_border"]))
        super().__init__(**kwargs)

        with self.canvas.before:
            self._shadow_col = Color(*COLORS["shadow"])
            self._shadow_rect = RoundedRectangle(radius=[self.radius])
            self._bg_col = Color(*self.bg_color)
            self._bg_rect = RoundedRectangle(radius=[self.radius])
            self._border_col = Color(*self.border_color)
            self._border_line = Line(width=dp(1))

        self.bind(
            pos=self._update_canvas,
            size=self._update_canvas,
            bg_color=self._update_colors,
            border_color=self._update_colors,
            radius=self._update_canvas,
        )

    def _update_colors(self, *_):
        self._bg_col.rgba = self.bg_color
        self._border_col.rgba = self.border_color

    def _update_canvas(self, *_):
        r = self.radius
        self._shadow_rect.pos = (self.x, self.y - dp(2.5))
        self._shadow_rect.size = self.size
        self._shadow_rect.radius = [r]

        self._bg_rect.pos = self.pos
        self._bg_rect.size = self.size
        self._bg_rect.radius = [r]

        self._border_line.rounded_rectangle = (
            self.x, self.y, self.width, self.height, r
        )


class HeroCard(BoxLayout):
    """Deep navy focal card for 'Continue Where You Left', Results, and Podium."""

    bg_color = ListProperty(COLORS["hero_bg"])
    radius = NumericProperty(METRICS["radius_hero"])

    def __init__(self, **kwargs):
        kwargs.setdefault("orientation", "vertical")
        kwargs.setdefault("padding", [dp(18), dp(18), dp(18), dp(18)])
        kwargs.setdefault("spacing", METRICS["gap_sm"])
        super().__init__(**kwargs)

        with self.canvas.before:
            self._shadow_col = Color(0.06, 0.16, 0.42, 0.22)
            self._shadow_rect = RoundedRectangle(radius=[self.radius])
            self._bg_col = Color(*self.bg_color)
            self._bg_rect = RoundedRectangle(radius=[self.radius])

        self.bind(
            pos=self._update_canvas,
            size=self._update_canvas,
            bg_color=self._update_colors,
            radius=self._update_canvas,
        )

    def _update_colors(self, *_):
        self._bg_col.rgba = self.bg_color

    def _update_canvas(self, *_):
        r = self.radius
        self._shadow_rect.pos = (self.x, self.y - dp(4))
        self._shadow_rect.size = self.size
        self._shadow_rect.radius = [r]

        self._bg_rect.pos = self.pos
        self._bg_rect.size = self.size
        self._bg_rect.radius = [r]


class PillButton(ButtonBehavior, BoxLayout):
    """Fully rounded pill button with crisp press feedback and optional icon."""

    text = StringProperty("")
    icon = StringProperty("")
    bg_color = ListProperty(COLORS["lime"])
    pressed_color = ListProperty(COLORS["lime_dark"])
    text_color = ListProperty(COLORS["text"])
    font_size = NumericProperty(METRICS["font_body"])

    def __init__(self, **kwargs):
        kwargs.setdefault("orientation", "horizontal")
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", METRICS["h_btn"])
        kwargs.setdefault("padding", [dp(18), 0, dp(18), 0])
        kwargs.setdefault("spacing", dp(6))
        super().__init__(**kwargs)

        with self.canvas.before:
            self._bg_col = Color(*self.bg_color)
            self._bg_rect = RoundedRectangle(radius=[self.height / 2.0])

        self._icon_lbl = Label(
            text=ICONS.get(self.icon, self.icon) if self.icon else "",
            font_name=FONT_ICON,
            font_size=sp(18),
            color=self.text_color,
            size_hint_x=None,
            width=dp(20) if self.icon else 0,
            halign="center",
            valign="middle",
        )
        self._text_lbl = Label(
            text=self.text,
            font_name=FONT_BOLD,
            font_size=self.font_size,
            color=self.text_color,
            halign="center",
            valign="middle",
        )
        self._text_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))

        if self.icon:
            self.add_widget(self._icon_lbl)
        self.add_widget(self._text_lbl)

        self.bind(
            pos=self._update_canvas,
            size=self._update_canvas,
            state=self._update_state,
            bg_color=self._update_state,
            text=lambda *_: setattr(self._text_lbl, "text", self.text),
            text_color=self._update_text_color,
        )

    def _update_text_color(self, *_):
        self._text_lbl.color = self.text_color
        self._icon_lbl.color = self.text_color

    def _update_state(self, *_):
        self._bg_col.rgba = self.pressed_color if self.state == "down" else self.bg_color

    def _update_canvas(self, *_):
        self._bg_rect.pos = self.pos
        self._bg_rect.size = self.size
        self._bg_rect.radius = [self.height / 2.0]


class ThinProgressBar(Widget):
    """Sleek rounded progress bar (6-8dp tall) for Hero and Subject cards."""

    value = NumericProperty(0)  # 0 to 100
    track_color = ListProperty(COLORS["card_border"])
    fill_color = ListProperty(COLORS["lime"])

    def __init__(self, **kwargs):
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", METRICS["h_progress"])
        super().__init__(**kwargs)

        with self.canvas:
            self._track_col = Color(*self.track_color)
            self._track_rect = RoundedRectangle(radius=[self.height / 2.0])
            self._fill_col = Color(*self.fill_color)
            self._fill_rect = RoundedRectangle(radius=[self.height / 2.0])

        self.bind(
            pos=self._update_canvas,
            size=self._update_canvas,
            value=self._update_canvas,
            track_color=self._update_colors,
            fill_color=self._update_colors,
        )

    def _update_colors(self, *_):
        self._track_col.rgba = self.track_color
        self._fill_col.rgba = self.fill_color

    def _update_canvas(self, *_):
        r = self.height / 2.0
        self._track_rect.pos = self.pos
        self._track_rect.size = self.size
        self._track_rect.radius = [r]

        pct = max(0.0, min(100.0, float(self.value))) / 100.0
        fill_w = self.width * pct
        if 0 < fill_w < self.height:
            fill_w = self.height
        self._fill_rect.pos = self.pos
        self._fill_rect.size = (fill_w, self.height)
        self._fill_rect.radius = [r]


class IconBadge(BoxLayout):
    """Circular tinted badge holding a crisp Material Icon."""

    icon = StringProperty("pharmacy")
    bg_color = ListProperty(COLORS["lime_soft"])
    icon_color = ListProperty(COLORS["lime_dark"])
    badge_size = NumericProperty(METRICS["size_badge"])
    icon_size = NumericProperty(sp(22))

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.size_hint = (None, None)
        self.size = (self.badge_size, self.badge_size)

        with self.canvas.before:
            self._bg_col = Color(*self.bg_color)
            self._bg_circle = Ellipse(pos=self.pos, size=self.size)

        self._lbl = Label(
            text=ICONS.get(self.icon, self.icon),
            font_name=FONT_ICON,
            font_size=self.icon_size,
            color=self.icon_color,
            halign="center",
            valign="middle",
        )
        self.add_widget(self._lbl)

        self.bind(
            pos=self._update_canvas,
            size=self._update_canvas,
            bg_color=lambda *_: setattr(self._bg_col, "rgba", self.bg_color),
            icon_color=lambda *_: setattr(self._lbl, "color", self.icon_color),
            icon=lambda *_: setattr(self._lbl, "text", ICONS.get(self.icon, self.icon)),
        )

    def _update_canvas(self, *_):
        self._bg_circle.pos = self.pos
        self._bg_circle.size = self.size


class _NavTab(ButtonBehavior, BoxLayout):
    """Internal clickable tab item for FloatingBottomNav."""

    def __init__(self, key, title, icon_name, on_select, **kwargs):
        super().__init__(orientation="vertical", spacing=dp(2), padding=[0, dp(6), 0, dp(6)], **kwargs)
        self.tab_key = key
        self._on_select = on_select

        self.icon_lbl = Label(
            text=ICONS.get(icon_name, ""),
            font_name=FONT_ICON,
            font_size=sp(24),
            color=COLORS["muted"],
            halign="center",
            valign="middle",
        )
        self.text_lbl = Label(
            text=title,
            font_name=FONT_REGULAR,
            font_size=METRICS["font_tiny"],
            color=COLORS["muted"],
            halign="center",
            valign="middle",
            size_hint_y=None,
            height=dp(16),
        )
        self.add_widget(self.icon_lbl)
        self.add_widget(self.text_lbl)
        self.bind(on_release=lambda *_: self._on_select(self.tab_key))

    def set_active(self, active):
        col = COLORS["lime_dark"] if active else COLORS["muted"]
        self.icon_lbl.color = COLORS["lime"] if active else COLORS["muted"]
        self.text_lbl.color = col
        self.text_lbl.font_name = FONT_BOLD if active else FONT_REGULAR


class FloatingBottomNav(BoxLayout):
    """Floating white pill bottom navigation bar locked to 3 tabs: Home, Quiz, Profile."""

    active_tab = StringProperty("home")

    def __init__(self, on_tab_change=None, **kwargs):
        kwargs.setdefault("orientation", "horizontal")
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", METRICS["h_nav"])
        kwargs.setdefault("padding", [dp(14), dp(4), dp(14), dp(4)])
        super().__init__(**kwargs)

        self._on_tab_change = on_tab_change
        self._tabs = {}

        with self.canvas.before:
            self._shadow_col = Color(0.06, 0.12, 0.25, 0.12)
            self._shadow_rect = RoundedRectangle(radius=[METRICS["radius_nav"]])
            self._bg_col = Color(*COLORS["card"])
            self._bg_rect = RoundedRectangle(radius=[METRICS["radius_nav"]])
            self._border_col = Color(*COLORS["card_border"])
            self._border_line = Line(width=dp(1))

        tab_defs = [
            ("home", "Home", "home"),
            ("quiz", "Quiz", "quiz"),
            ("profile", "Profile", "profile"),
        ]
        for key, title, icon_name in tab_defs:
            tab = _NavTab(key, title, icon_name, self._handle_press)
            self._tabs[key] = tab
            self.add_widget(tab)

        self.bind(pos=self._update_canvas, size=self._update_canvas, active_tab=self._sync_active)
        self._sync_active()

    def _handle_press(self, key):
        if self.active_tab != key:
            self.active_tab = key
        if self._on_tab_change:
            self._on_tab_change(key)

    def _sync_active(self, *_):
        for key, tab in self._tabs.items():
            tab.set_active(key == self.active_tab)

    def _update_canvas(self, *_):
        r = METRICS["radius_nav"]
        self._shadow_rect.pos = (self.x, self.y - dp(3))
        self._shadow_rect.size = self.size
        self._shadow_rect.radius = [r]

        self._bg_rect.pos = self.pos
        self._bg_rect.size = self.size
        self._bg_rect.radius = [r]

        self._border_line.rounded_rectangle = (
            self.x, self.y, self.width, self.height, r
        )


# =============================================================================
# 6. STANDALONE VISUAL SHOWCASE (Subphase 1.3 — Run directly in Pydroid 3)
# =============================================================================


class ModernSwitch(Widget):
    """Cylindrical pill switch with a smooth circular thumb."""

    active = BooleanProperty(False)
    thumb_ratio = NumericProperty(0.0)

    def __init__(self, active=False, **kwargs):
        kwargs.setdefault("size_hint", (None, None))
        kwargs.setdefault("size", (dp(52), dp(28)))
        super().__init__(**kwargs)
        self.active = bool(active)
        self.thumb_ratio = 1.0 if self.active else 0.0

        with self.canvas:
            self._track_col = Color(*self._get_track_color())
            self._track = RoundedRectangle(pos=self.pos, size=self.size, radius=[self.height / 2.0])
            self._thumb_col = Color(1, 1, 1, 1)
            self._thumb = Ellipse(pos=self.pos, size=(dp(22), dp(22)))

        self.bind(pos=self._redraw, size=self._redraw, thumb_ratio=self._redraw, disabled=self._redraw)
        self.bind(active=self._on_active_change)
        self._redraw()

    def _get_track_color(self):
        base = COLORS["success"] if self.active else (0.74, 0.78, 0.84, 1)
        if self.disabled:
            return (base[0], base[1], base[2], 0.45)
        return base

    def _on_active_change(self, *args):
        target = 1.0 if self.active else 0.0
        try:
            Animation.cancel_all(self, "thumb_ratio")
            Animation(thumb_ratio=target, d=0.14, t="out_quad").start(self)
        except Exception:
            self.thumb_ratio = target
        self._redraw()

    def _redraw(self, *args):
        track_h = min(self.height, dp(28))
        track_w = min(self.width, dp(52))
        tx = self.x + (self.width - track_w) / 2.0
        ty = self.y + (self.height - track_h) / 2.0

        self._track_col.rgba = self._get_track_color()
        self._track.pos = (tx, ty)
        self._track.size = (track_w, track_h)
        self._track.radius = [track_h / 2.0]

        pad = dp(3)
        d = max(track_h - pad * 2, dp(14))
        travel = max(track_w - d - pad * 2, 0)
        cx = tx + pad + travel * self.thumb_ratio
        cy = ty + pad
        self._thumb.pos = (cx, cy)
        self._thumb.size = (d, d)

    def on_touch_down(self, touch):
        if self.disabled or not self.collide_point(*touch.pos):
            return super().on_touch_down(touch)
        self.active = not self.active
        return True



import traceback
from kivy.base import ExceptionHandler, ExceptionManager
from kivy.uix.popup import Popup as _KivyPopup
from kivy.uix.button import Button as _KivyButton


class SafePopup(_KivyPopup):
    """Modern ui_kit popup with try/except crash protection."""

    def __init__(self, **kwargs):
        kwargs.setdefault("background", "")
        kwargs.setdefault("background_color", (0, 0, 0, 0))
        kwargs.setdefault("overlay_color", (0.05, 0.09, 0.16, 0.55))
        kwargs.setdefault("title_color", COLORS["text"])
        kwargs.setdefault("title_font", FONT_BOLD)
        kwargs.setdefault("title_size", sp(17))
        kwargs.setdefault("separator_color", COLORS["lime"])
        kwargs.setdefault("separator_height", dp(2))
        super().__init__(**kwargs)

        with self.canvas.before:
            self._pop_bg_col = Color(*COLORS["surface"])
            self._pop_bg = RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(18)])
            self._pop_bd_col = Color(*COLORS.get("border", (0.88, 0.91, 0.95, 1)))
            self._pop_bd = Line(rounded_rectangle=(self.x, self.y, self.width, self.height, dp(18)), width=1.1)

        self.bind(pos=self._upd_pop_bg, size=self._upd_pop_bg)

    def _upd_pop_bg(self, *args):
        self._pop_bg.pos = self.pos
        self._pop_bg.size = self.size
        self._pop_bd.rounded_rectangle = (self.x, self.y, self.width, self.height, dp(18))

    def _fix_label_contrast(self, widget):
        if widget is None:
            return
        if isinstance(widget, Label) and not isinstance(widget, _KivyButton):
            try:
                r, g, b, a = widget.color
                if r > 0.92 and g > 0.92 and b > 0.92 and a > 0.8:
                    widget.color = COLORS["text"]
            except Exception:
                pass
        for child in getattr(widget, "children", []):
            self._fix_label_contrast(child)

    def open(self, *args, **kwargs):
        try:
            self._fix_label_contrast(self.content)
            return super().open(*args, **kwargs)
        except Exception as exc:
            print(f"[SafePopup.open ERROR] {exc}")
            traceback.print_exc()
            return None

    def dismiss(self, *args, **kwargs):
        try:
            return super().dismiss(*args, **kwargs)
        except Exception as exc:
            print(f"[SafePopup.dismiss ERROR] {exc}")
            return None


_CRASH_SHIELD_INSTALLED = False


class _RxBankCrashShield(ExceptionHandler):
    def handle_exception(self, inst):
        print(f"[RxBank UI Shield Caught Error] {inst}")
        traceback.print_exc()
        try:
            box = BoxLayout(orientation="vertical", padding=dp(14), spacing=dp(10))
            msg = Label(
                text=f"Something went wrong, but RxBank stayed safe.\n\nDetails: {str(inst)[:140]}",
                font_name=FONT_REGULAR,
                font_size=METRICS["font_sub"],
                color=COLORS["text"],
                halign="center",
                valign="middle",
            )
            msg.bind(size=lambda w, s: setattr(w, "text_size", (s[0], None)))
            ok_btn = PillButton(text="Dismiss", height=dp(40))
            box.add_widget(msg)
            box.add_widget(ok_btn)
            alert = SafePopup(title="Action Blocked Safely", content=box, size_hint=(0.86, None), height=dp(210))
            ok_btn.bind(on_release=lambda *a: alert.dismiss())
            alert.open()
        except Exception:
            pass
        return ExceptionManager.PASS


def install_crash_shield():
    global _CRASH_SHIELD_INSTALLED
    if not _CRASH_SHIELD_INSTALLED:
        ExceptionManager.add_handler(_RxBankCrashShield())
        _CRASH_SHIELD_INSTALLED = True




# =============================================================================
# FULL DARK MODE ENGINE
# =============================================================================
LIGHT_COLORS = dict(COLORS)
DARK_COLORS = dict(COLORS)
DARK_COLORS.update({
    "surface": _hex("#1E293B"),
    "bg": _hex("#0F172A"),
    "card": _hex("#1E293B"),
    "card_border": _hex("#334155"),
    "shadow": (0.0, 0.0, 0.0, 0.35),
    "hero_bg": _hex("#132A5E"),
    "hero_bg_light": _hex("#1E3A8A"),
    "lime_soft": (0.52, 0.80, 0.09, 0.18),
    "blue_soft": (0.23, 0.51, 0.96, 0.18),
    "success_soft": (0.09, 0.64, 0.29, 0.18),
    "danger_soft": (0.86, 0.15, 0.15, 0.18),
    "warning_soft": (0.96, 0.62, 0.04, 0.18),
    "text": _hex("#F8FAFC"),
    "subtext": _hex("#94A3B8"),
    "muted": _hex("#64748B"),
})
IS_DARK_MODE = False


def _rgba_close(c1, c2, tol=0.03):
    try:
        return len(c1) >= 3 and len(c2) >= 3 and all(abs(float(a) - float(b)) <= tol for a, b in zip(c1[:3], c2[:3]))
    except Exception:
        return False


def _recolor_canvas_group(canvas_obj, old_pal, new_pal, keys):
    if not canvas_obj:
        return
    try:
        for instr in canvas_obj.children:
            if isinstance(instr, Color):
                cur = tuple(instr.rgba)
                for k in keys:
                    if _rgba_close(cur, old_pal[k]):
                        instr.rgba = new_pal[k]
                        break
    except Exception:
        pass


def _refresh_widget_tree(widget, old_pal, new_pal, in_hero=False, _visited=None):
    if widget is None:
        return
    if _visited is None:
        _visited = set()
    wid = id(widget)
    if wid in _visited:
        return
    _visited.add(wid)

    cls_name = widget.__class__.__name__
    is_hero = in_hero or (cls_name == "HeroCard")

    if not is_hero:
        bg_keys = ("card", "surface", "card_border", "bg", "lime_soft", "blue_soft", "success_soft", "danger_soft", "warning_soft")
        for prop_name in ("bg_color", "border_color", "track_color"):
            if hasattr(widget, prop_name):
                try:
                    cur_p = tuple(getattr(widget, prop_name))
                    for k in bg_keys:
                        if k in old_pal and _rgba_close(cur_p, old_pal[k]):
                            setattr(widget, prop_name, list(new_pal[k]))
                            break
                except Exception:
                    pass

        _recolor_canvas_group(getattr(widget, "canvas", None).before if getattr(widget, "canvas", None) else None, old_pal, new_pal, bg_keys)
        _recolor_canvas_group(getattr(widget, "canvas", None), old_pal, new_pal, ("card_border",))

        if isinstance(widget, Label) and not isinstance(widget, _KivyButton):
            try:
                cur = tuple(widget.color)
                if _rgba_close(cur, old_pal["text"]):
                    widget.color = new_pal["text"]
                elif _rgba_close(cur, old_pal["subtext"]):
                    widget.color = new_pal["subtext"]
                elif _rgba_close(cur, old_pal["muted"]):
                    widget.color = new_pal["muted"]
            except Exception:
                pass

        if cls_name == "TextInput":
            try:
                widget.foreground_color = new_pal["text"]
                widget.hint_text_color = new_pal["muted"]
                widget.cursor_color = new_pal["lime"]
            except Exception:
                pass

    for child in getattr(widget, "children", []):
        _refresh_widget_tree(child, old_pal, new_pal, in_hero=is_hero, _visited=_visited)

    for scr in getattr(widget, "screens", []):
        _refresh_widget_tree(scr, old_pal, new_pal, in_hero=is_hero, _visited=_visited)


def apply_theme(is_dark, root_widget=None):
    global IS_DARK_MODE
    is_dark = bool(is_dark)
    old_pal = DARK_COLORS if IS_DARK_MODE else LIGHT_COLORS
    new_pal = DARK_COLORS if is_dark else LIGHT_COLORS
    IS_DARK_MODE = is_dark
    COLORS.update(new_pal)

    try:
        from kivy.core.window import Window
        Window.clearcolor = COLORS["bg"]
    except Exception:
        pass

    if root_widget is not None and old_pal is not new_pal:
        _refresh_widget_tree(root_widget, old_pal, new_pal)


if __name__ == "__main__":
    from kivy.app import App
    from kivy.core.window import Window
    from kivy.uix.gridlayout import GridLayout
    from kivy.uix.scrollview import ScrollView

    class UIKitShowcaseApp(App):
        def build(self):
            register_fonts()
            Window.clearcolor = COLORS["bg"]

            root = BoxLayout(
                orientation="vertical",
                padding=[METRICS["pad_screen"], dp(14), METRICS["pad_screen"], dp(12)],
                spacing=METRICS["gap_md"],
            )

            scroll = ScrollView(do_scroll_x=False)
            content = BoxLayout(
                orientation="vertical",
                spacing=METRICS["gap_md"],
                size_hint_y=None,
                padding=[0, 0, 0, dp(8)],
            )
            content.bind(minimum_height=content.setter("height"))

            # 1. Header
            header = BoxLayout(size_hint_y=None, height=dp(58), spacing=dp(10))
            title_box = BoxLayout(orientation="vertical", spacing=dp(2))
            h1 = Label(
                text="Hello, Prabh",
                font_name=FONT_BOLD,
                font_size=METRICS["font_h1"],
                color=COLORS["text"],
                halign="left",
                valign="bottom",
            )
            h1.bind(size=lambda w, s: setattr(w, "text_size", s))
            sub = Label(
                text="Ready to continue your quiz?",
                font_name=FONT_REGULAR,
                font_size=METRICS["font_sub"],
                color=COLORS["subtext"],
                halign="left",
                valign="top",
            )
            sub.bind(size=lambda w, s: setattr(w, "text_size", s))
            title_box.add_widget(h1)
            title_box.add_widget(sub)

            header.add_widget(title_box)
            header.add_widget(
                IconBadge(
                    icon="bell",
                    bg_color=COLORS["card"],
                    icon_color=COLORS["text"],
                    badge_size=dp(42),
                )
            )
            content.add_widget(header)

            # 2. Hero Card ("Continue Where You Left")
            hero = HeroCard(size_hint_y=None, height=dp(178))
            hero_top = Label(
                text=ICONS["bookmark"],
                font_name=FONT_ICON,
                font_size=sp(22),
                color=COLORS["white_soft"],
                halign="left",
                valign="middle",
                size_hint_y=None,
                height=dp(24),
            )
            hero_top.bind(size=lambda w, s: setattr(w, "text_size", s))

            hero_title = Label(
                text="Continue Where You Left",
                font_name=FONT_BOLD,
                font_size=METRICS["font_h2"],
                color=COLORS["white"],
                halign="left",
                valign="middle",
                size_hint_y=None,
                height=dp(26),
            )
            hero_title.bind(size=lambda w, s: setattr(w, "text_size", s))

            hero_sub = Label(
                text="Pharmacology • Autonomic Nervous System",
                font_name=FONT_REGULAR,
                font_size=METRICS["font_sub"],
                color=COLORS["white_soft"],
                halign="left",
                valign="middle",
                size_hint_y=None,
                height=dp(20),
            )
            hero_sub.bind(size=lambda w, s: setattr(w, "text_size", s))

            hero_bar = ThinProgressBar(
                value=68,
                track_color=COLORS["hero_track"],
                fill_color=COLORS["lime"],
            )

            hero_bottom = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(8))
            pct_lbl = Label(
                text="68% completed",
                font_name=FONT_REGULAR,
                font_size=METRICS["font_sub"],
                color=COLORS["white_soft"],
                halign="left",
                valign="middle",
            )
            pct_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
            resume_btn = PillButton(
                text="Resume Quiz",
                size_hint_x=None,
                width=dp(146),
                height=dp(40),
            )
            hero_bottom.add_widget(pct_lbl)
            hero_bottom.add_widget(resume_btn)

            hero.add_widget(hero_top)
            hero.add_widget(hero_title)
            hero.add_widget(hero_sub)
            hero.add_widget(hero_bar)
            hero.add_widget(hero_bottom)
            content.add_widget(hero)

            # 3. Streak Strip (ElevatedCard)
            streak = ElevatedCard(
                orientation="horizontal",
                size_hint_y=None,
                height=dp(68),
                padding=[dp(14), dp(10), dp(14), dp(10)],
                spacing=dp(12),
            )
            streak.add_widget(
                IconBadge(
                    icon="flame",
                    bg_color=COLORS["warning_soft"],
                    icon_color=COLORS["warning"],
                    badge_size=dp(44),
                )
            )
            st_lbl = Label(
                text="Today's Streak",
                font_name=FONT_BOLD,
                font_size=METRICS["font_h3"],
                color=COLORS["text"],
                halign="left",
                valign="middle",
            )
            st_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
            xp_lbl = Label(
                text="320 XP\nKeep it up!",
                font_name=FONT_BOLD,
                font_size=METRICS["font_sub"],
                color=COLORS["hero_bg"],
                halign="right",
                valign="middle",
                size_hint_x=None,
                width=dp(96),
            )
            xp_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
            streak.add_widget(st_lbl)
            streak.add_widget(xp_lbl)
            content.add_widget(streak)

            # 4. Topics 2-Column Grid
            sec_lbl = Label(
                text="Topics",
                font_name=FONT_BOLD,
                font_size=METRICS["font_h2"],
                color=COLORS["text"],
                halign="left",
                valign="middle",
                size_hint_y=None,
                height=dp(28),
            )
            sec_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
            content.add_widget(sec_lbl)

            grid = GridLayout(cols=2, spacing=METRICS["gap_md"], size_hint_y=None, height=dp(160))
            sample_topics = [
                ("Pharmacology", 75, "pharmacy", COLORS["lime_soft"], COLORS["lime_dark"], COLORS["lime"]),
                ("Pharmaceutics", 42, "school", COLORS["blue_soft"], COLORS["blue_dark"], COLORS["blue"]),
            ]
            for name, pct, ic, bg_c, ic_c, bar_c in sample_topics:
                card = ElevatedCard(padding=dp(14), spacing=dp(8))
                badge_wrap = BoxLayout(size_hint_y=None, height=dp(46))
                badge_wrap.add_widget(Widget())
                badge_wrap.add_widget(IconBadge(icon=ic, bg_color=bg_c, icon_color=ic_c))
                badge_wrap.add_widget(Widget())

                t_lbl = Label(
                    text=name,
                    font_name=FONT_BOLD,
                    font_size=METRICS["font_h3"],
                    color=COLORS["text"],
                    halign="center",
                    valign="middle",
                    size_hint_y=None,
                    height=dp(22),
                )
                p_lbl = Label(
                    text=f"{pct}% completed",
                    font_name=FONT_REGULAR,
                    font_size=METRICS["font_tiny"],
                    color=COLORS["subtext"],
                    halign="center",
                    valign="middle",
                    size_hint_y=None,
                    height=dp(16),
                )
                card.add_widget(badge_wrap)
                card.add_widget(t_lbl)
                card.add_widget(p_lbl)
                card.add_widget(ThinProgressBar(value=pct, fill_color=bar_c))
                grid.add_widget(card)

            content.add_widget(grid)

            # Live Tab Status Indicator
            status_lbl = Label(
                text="Active Tab: HOME",
                font_name=FONT_BOLD,
                font_size=METRICS["font_sub"],
                color=COLORS["subtext"],
                size_hint_y=None,
                height=dp(24),
            )
            content.add_widget(status_lbl)

            scroll.add_widget(content)
            root.add_widget(scroll)

            # 5. Floating Bottom Nav (3 Tabs)
            nav = FloatingBottomNav(
                on_tab_change=lambda key: setattr(status_lbl, "text", f"Active Tab: {key.upper()}")
            )
            root.add_widget(nav)
            return root

    UIKitShowcaseApp().run()
