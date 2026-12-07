import os
from kivy.clock import Clock
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.image import Image
from kivy.uix.label import Label
from kivy.uix.screenmanager import Screen


def _find_logo_path():
    base_dir = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        "/storage/emulated/0/Download/assets/logo.png",
        "/storage/emulated/0/Download/logo.png",
        os.path.join(base_dir, "assets", "logo.png"),
        os.path.join(base_dir, "logo.png"),
        "/storage/emulated/0/Download/IMG-20261107-WA2216.jpg",
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    return None


class SplashScreen(Screen):
    def __init__(self, target_screen="home", delay_sec=1.5, **kwargs):
        super().__init__(**kwargs)
        self.target_screen = target_screen
        self.delay_sec = float(delay_sec)
        self._timer_ev = None

        layout = BoxLayout(orientation="vertical", padding=28, spacing=14)
        logo_path = _find_logo_path()

        if logo_path:
            img = Image(
                source=logo_path,
                allow_stretch=True,
                keep_ratio=True,
                size_hint=(1, 0.65),
            )
            layout.add_widget(img)
        else:
            layout.add_widget(
                Label(
                    text="[b]RX BANK[/b]",
                    markup=True,
                    font_size=34,
                    size_hint=(1, 0.5),
                )
            )

        layout.add_widget(
            Label(
                text="[b]Punjab Exam Academy[/b]",
                markup=True,
                font_size=22,
                size_hint_y=None,
                height=36,
            )
        )
        layout.add_widget(
            Label(
                text="Loading exam bank...",
                font_size=14,
                size_hint_y=None,
                height=26,
            )
        )
        self.add_widget(layout)

    def on_enter(self):
        self._cancel_timer()
        self._timer_ev = Clock.schedule_once(self._go_next, self.delay_sec)

    def on_leave(self):
        self._cancel_timer()

    def on_touch_down(self, touch):
        self._go_next(0)
        return True

    def _cancel_timer(self):
        if self._timer_ev is not None:
            self._timer_ev.cancel()
            self._timer_ev = None

    def _go_next(self, dt):
        self._cancel_timer()
        if self.manager and self.target_screen in self.manager.screen_names:
            self.manager.current = self.target_screen
