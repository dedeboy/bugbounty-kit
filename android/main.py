"""bbkit standalone Android app — graphical mobile UI (Kivy).

Everything runs inside the app: no browser, no text wall. The app embeds the
bbkit toolkit and local AI analyst, with native graphical screens for
Dashboard, Recon, AI & Models and Console.
"""
import os
import tempfile
from pathlib import Path


def _setup_home() -> str:
    candidates = [os.environ.get("ANDROID_PRIVATE"), os.environ.get("HOME"), str(Path.cwd())]
    for base in candidates:
        if not base:
            continue
        try:
            home = Path(base) / ".bbkit"
            home.mkdir(parents=True, exist_ok=True)
            probe = home / ".write_probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            return str(home)
        except OSError:
            continue
    fallback = Path(tempfile.gettempdir()) / "bbkit-home"
    fallback.mkdir(parents=True, exist_ok=True)
    return str(fallback)


os.environ["BBKIT_HOME"] = _setup_home()

from bbkit import __version__, webui  # noqa: E402

from kivy.app import App  # noqa: E402
from kivy.clock import Clock  # noqa: E402
from kivy.core.window import Window  # noqa: E402
from kivy.graphics import Color, Ellipse, Line, RoundedRectangle  # noqa: E402
from kivy.metrics import dp, sp  # noqa: E402
from kivy.uix.behaviors import ButtonBehavior  # noqa: E402
from kivy.uix.boxlayout import BoxLayout  # noqa: E402
from kivy.uix.button import Button  # noqa: E402
from kivy.uix.gridlayout import GridLayout  # noqa: E402
from kivy.uix.label import Label  # noqa: E402
from kivy.uix.modalview import ModalView  # noqa: E402
from kivy.uix.scrollview import ScrollView  # noqa: E402
from kivy.uix.textinput import TextInput  # noqa: E402
from kivy.uix.widget import Widget  # noqa: E402

# --------------------------------------------------------------------------- #
# Theme
# --------------------------------------------------------------------------- #
BG = (0.027, 0.043, 0.063, 1)          # #070B10
SURFACE = (0.063, 0.09, 0.125, 1)      # #101720
SURFACE2 = (0.09, 0.13, 0.18, 1)       # #17212E
BORDER = (0.14, 0.20, 0.27, 1)         # #243244
TEXT = (0.92, 0.95, 0.98, 1)           # #EAF2FB
MUTED = (0.54, 0.61, 0.69, 1)          # #8A9BAF
ACCENT = (0.176, 0.831, 0.749, 1)      # #2DD4BF
ACCENT_DARK = (0.05, 0.30, 0.28, 1)
SKY = (0.22, 0.74, 0.97, 1)            # #38BDF8
OK = (0.20, 0.83, 0.60, 1)             # #34D399
WARN = (0.98, 0.75, 0.14, 1)           # #FBBF24
BAD = (0.97, 0.44, 0.44, 1)            # #F87171
PURPLE = (0.65, 0.55, 0.98, 1)         # #A78BFA
ORANGE = (0.98, 0.57, 0.24, 1)         # #FB923C


def rgba(c, a=1.0):
    return (c[0], c[1], c[2], a)


# --------------------------------------------------------------------------- #
# Primitives
# --------------------------------------------------------------------------- #
class Card(BoxLayout):
    """Rounded surface panel with a subtle border."""

    def __init__(self, bg=SURFACE, border=BORDER, radius=16, auto_height=True, **kw):
        kw.setdefault("orientation", "vertical")
        kw.setdefault("padding", [dp(14), dp(14), dp(14), dp(14)])
        kw.setdefault("spacing", dp(8))
        if auto_height:
            kw.setdefault("size_hint_y", None)
        super().__init__(**kw)
        self._bg = bg
        self._border = border
        self._radius = radius
        with self.canvas.before:
            self._c1 = Color(*bg)
            self._rect = RoundedRectangle(radius=[dp(radius)])
            self._c2 = Color(*border)
            self._line = Line(width=dp(1))
        self.bind(pos=self._sync, size=self._sync)
        if auto_height:
            self.bind(minimum_height=self._set_h)

    def _set_h(self, *_):
        self.height = self.minimum_height

    def _sync(self, *_):
        r = dp(self._radius)
        self._rect.pos = self.pos
        self._rect.size = self.size
        self._rect.radius = [r, r, r, r]
        x, y = self.pos
        w, h = self.size
        self._line.rounded_rectangle = (x, y, w, h, r)


class Btn(Button):
    """Rounded graphical button with primary / secondary / danger / ghost styles."""

    STYLES = {
        "primary": ((0.055, 0.40, 0.37, 1), rgba(ACCENT), TEXT),
        "secondary": (SURFACE2, BORDER, TEXT),
        "danger": ((0.24, 0.09, 0.10, 1), rgba(BAD, 0.55), (1.0, 0.78, 0.78, 1)),
        "ghost": (rgba(SURFACE2, 0.5), rgba(BORDER, 0.7), MUTED),
        "accent": ((0.06, 0.20, 0.34, 1), rgba(SKY, 0.6), (0.80, 0.94, 1.0, 1)),
    }

    def __init__(self, text="", variant="secondary", small=False, **kw):
        super().__init__(text=text, **kw)
        self.variant = variant
        self.background_normal = ""
        self.background_down = ""
        self.background_color = (0, 0, 0, 0)
        self.font_size = sp(11 if small else 13)
        self.bold = True
        self.color = self.STYLES[variant][2]
        self.size_hint_y = None
        self.height = dp(34 if small else 44)
        self.padding = [dp(8), 0, dp(8), 0]
        with self.canvas.before:
            self._c = Color(*self.STYLES[variant][0])
            self._rr = RoundedRectangle(radius=[dp(10 if small else 12)])
            self._bc = Color(*self.STYLES[variant][1])
            self._bl = Line(width=dp(1))
        self.bind(pos=self._sync, size=self._sync)

    def _sync(self, *_):
        r = dp(10 if self.height < dp(38) else 12)
        x, y = self.pos
        w, h = self.size
        self._rr.pos = self.pos
        self._rr.size = self.size
        self._rr.radius = [r, r, r, r]
        self._bl.rounded_rectangle = (x, y, w, h, r)


class Chip(Button):
    """Toggleable option chip."""

    def __init__(self, text="", active=False, **kw):
        super().__init__(text=text, **kw)
        self.active = active
        self.background_normal = ""
        self.background_down = ""
        self.background_color = (0, 0, 0, 0)
        self.font_size = sp(11)
        self.bold = True
        self.size_hint = (None, None)
        self.height = dp(32)
        self.width = dp(max(58, 16 + len(text) * 7))
        self.padding = [dp(6), 0, dp(6), 0]
        self.bind(on_release=self._toggle)
        with self.canvas.before:
            self._c = Color()
            self._rr = RoundedRectangle(radius=[dp(16)])
            self._bc = Color()
            self._bl = Line(width=dp(1))
        self.bind(pos=self._sync, size=self._sync)
        self._paint()

    def _paint(self):
        self._c.rgba = (0.06, 0.35, 0.33, 1) if self.active else SURFACE2
        self._bc.rgba = rgba(ACCENT, 0.85) if self.active else BORDER
        self.color = (0.78, 1.0, 0.97, 1) if self.active else MUTED

    def _toggle(self, *_):
        self.active = not self.active
        self._paint()

    def _sync(self, *_):
        x, y = self.pos
        w, h = self.size
        self._rr.pos = self.pos
        self._rr.size = self.size
        self._rr.radius = [h / 2.0] * 4
        self._bl.rounded_rectangle = (x, y, w, h, h / 2.0)

    @property
    def is_active(self):
        return self.active


class Pill(Label):
    """Small rounded status pill."""

    def __init__(self, text="", color=MUTED, **kw):
        super().__init__(text=text, **kw)
        self.size_hint = (None, None)
        self.font_size = sp(10)
        self.bold = True
        self.color = color
        self.halign = "center"
        self.valign = "middle"
        self.height = dp(24)
        self._pad = dp(10)
        with self.canvas.before:
            self._c = Color(*rgba(SURFACE2))
            self._rr = RoundedRectangle(radius=[dp(12)])
            self._bc = Color(*rgba(BORDER))
            self._bl = Line(width=dp(1))
        self.bind(text=self._resize, texture_size=self._resize, pos=self._sync, size=self._sync)

    def _resize(self, *_):
        self.width = self.texture_size[0] + self._pad * 2

    def _sync(self, *_):
        x, y = self.pos
        w, h = self.size
        self._rr.pos = self.pos
        self._rr.size = self.size
        self._rr.radius = [h / 2.0] * 4
        self._bl.rounded_rectangle = (x, y, w, h, h / 2.0)

    def set_state(self, text, color=MUTED, bg=SURFACE2, border=BORDER):
        self.text = text
        self.color = color
        self._c.rgba = rgba(bg)
        self._bc.rgba = rgba(border)
        self._resize()


class Dot(Widget):
    def __init__(self, color=ACCENT, size=dp(10), **kw):
        super().__init__(size_hint=(None, None), **kw)
        self.size = (size, size)
        self._color = color
        with self.canvas:
            self._c = Color(*color)
            self._e = Ellipse(pos=self.pos, size=self.size)
        self.bind(pos=self._sync, size=self._sync)

    def set_color(self, color):
        self._color = color
        self._c.rgba = color

    def _sync(self, *_):
        self._e.pos = self.pos
        self._e.size = self.size


class IconGlyph(Widget):
    """Vector icon drawn with Kivy canvas (no image assets needed)."""

    def __init__(self, kind="dash", color=ACCENT, size=dp(22), **kw):
        super().__init__(size_hint=(None, None), **kw)
        self.kind = kind
        self._color = color
        self.size = (size, size)
        self.bind(pos=self._redraw, size=self._redraw)

    def set_color(self, color):
        self._color = color
        self._redraw()

    def _redraw(self, *_):
        self.canvas.clear()
        x, y = self.pos
        w, h = self.size
        cx, cy = x + w / 2.0, y + h / 2.0
        r = min(w, h) / 2.0
        col = self._color
        lw = max(dp(1.6), r * 0.14)
        with self.canvas:
            Color(*col)
            if self.kind == "dash":
                s = r * 0.72
                g = r * 0.16
                q = (s - g) / 2.0
                for ox in (-1, 1):
                    for oy in (-1, 1):
                        RoundedRectangle(
                            pos=(cx + ox * (q / 2.0 + g / 2.0) - q / 2.0, cy + oy * (q / 2.0 + g / 2.0) - q / 2.0),
                            size=(q, q), radius=[dp(2)])
            elif self.kind == "radar":
                Line(circle=(cx, cy, r * 0.82), width=lw)
                Line(circle=(cx, cy, r * 0.40), width=lw * 0.8)
                Line(points=[cx, cy, cx + r * 0.70, cy + r * 0.70], width=lw)
                Ellipse(pos=(cx - lw * 0.9, cy - lw * 0.9), size=(lw * 1.8, lw * 1.8))
            elif self.kind == "spark":
                Line(points=[cx, cy + r * 0.9, cx + r * 0.22, cy + r * 0.22, cx + r * 0.9, cy,
                             cx + r * 0.22, cy - r * 0.22, cx, cy - r * 0.9,
                             cx - r * 0.22, cy - r * 0.22, cx - r * 0.9, cy,
                             cx - r * 0.22, cy + r * 0.22], close=True, width=lw)
                Ellipse(pos=(cx - r * 0.22, cy - r * 0.22), size=(r * 0.44, r * 0.44))
            elif self.kind == "console":
                Line(rectangle=(cx - r * 0.9, cy - r * 0.72, r * 1.8, r * 1.44), width=lw)
                Line(points=[cx - r * 0.50, cy + r * 0.28, cx - r * 0.12, cy,
                             cx - r * 0.50, cy - r * 0.28], width=lw)
                Line(points=[cx + r * 0.08, cy - r * 0.30, cx + r * 0.50, cy - r * 0.30], width=lw)
            elif self.kind == "shield":
                Line(points=[cx, cy + r * 0.95, cx + r * 0.78, cy + r * 0.52,
                             cx + r * 0.72, cy - r * 0.18, cx, cy - r * 0.92,
                             cx - r * 0.72, cy - r * 0.18, cx - r * 0.78, cy + r * 0.52],
                     close=True, width=lw)
                Ellipse(pos=(cx - r * 0.22, cy - r * 0.22), size=(r * 0.44, r * 0.44))
            elif self.kind == "tools":
                Line(rectangle=(cx - r * 0.82, cy - r * 0.82, r * 1.64, r * 1.64), width=lw)
                Line(points=[cx - r * 0.42, cy + r * 0.35, cx, cy - r * 0.35, cx + r * 0.42, cy + r * 0.35], width=lw)
            elif self.kind == "brain":
                Line(circle=(cx, cy, r * 0.72), width=lw)
                Line(points=[cx - r * 0.35, cy, cx - r * 0.10, cy, cx - r * 0.10, cy + r * 0.35], width=lw)
                Line(points=[cx + r * 0.10, cy, cx + r * 0.35, cy, cx + r * 0.35, cy - r * 0.28], width=lw)
            elif self.kind == "scope":
                Line(circle=(cx, cy, r * 0.78), width=lw)
                Line(points=[cx - r * 0.98, cy, cx + r * 0.98, cy], width=lw * 0.8)
                Line(points=[cx, cy - r * 0.98, cx, cy + r * 0.98], width=lw * 0.8)
            else:
                Line(circle=(cx, cy, r * 0.8), width=lw)


class WrappedLabel(Label):
    def __init__(self, **kw):
        kw.setdefault("halign", "left")
        kw.setdefault("valign", "top")
        kw.setdefault("size_hint_y", None)
        kw.setdefault("color", TEXT)
        kw.setdefault("font_size", sp(12.5))
        super().__init__(**kw)
        self.bind(width=self._rewrap, texture_size=self._resize)

    def _rewrap(self, *_):
        self.text_size = (self.width, None)

    def _resize(self, *_):
        self.height = max(dp(18), self.texture_size[1])


class Screen(ScrollView):
    """Scrollable vertical screen container."""

    def __init__(self, **kw):
        super().__init__(do_scroll_x=False, bar_width=dp(3), bar_color=rgba(ACCENT, 0.4), **kw)
        self.box = BoxLayout(orientation="vertical", spacing=dp(12), padding=[dp(14), dp(12), dp(14), dp(20)],
                             size_hint_y=None)
        self.box.bind(minimum_height=self.box.setter("height"))
        self.add_widget(self.box)


class NavItem(ButtonBehavior, BoxLayout):
    def __init__(self, kind, label, color=MUTED, **kw):
        super().__init__(orientation="vertical", size_hint_y=None, height=dp(56), spacing=dp(2), **kw)
        self.kind = kind
        self._label = Label(text=label, font_size=sp(10), color=color, size_hint_y=None, height=dp(15))
        self._icon = IconGlyph(kind=kind, color=color, size=dp(24))
        self.add_widget(Widget(size_hint_y=None, height=dp(6)))
        self.add_widget(self._icon)
        self.add_widget(self._label)

    def set_active(self, active):
        col = ACCENT if active else MUTED
        self._icon.set_color(col)
        self._label.color = col
        self._label.bold = active


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def kv_row(key, value_widget):
    row = BoxLayout(orientation="horizontal", size_hint_y=None, spacing=dp(8))
    row.bind(minimum_height=row.setter("height"))
    key_lbl = Label(text=key, font_size=sp(11), color=MUTED, size_hint=(None, 1), width=dp(88), halign="left", valign="top")
    key_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
    row.add_widget(key_lbl)
    row.add_widget(value_widget)
    return row


def section_title(text, icon, color=ACCENT):
    row = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(26), spacing=dp(8))
    row.add_widget(IconGlyph(kind=icon, color=color, size=dp(18)))
    lbl = Label(text=text.upper(), font_size=sp(11), bold=True, color=MUTED, halign="left", valign="middle")
    row.add_widget(lbl)
    return row


def spacer(h=dp(4)):
    return Widget(size_hint_y=None, height=h)


# --------------------------------------------------------------------------- #
# App
# --------------------------------------------------------------------------- #
class BbkitApp(App):
    title = "bbkit"

    def build(self):
        Window.clearcolor = BG
        self.ctx = webui.AppContext()
        self.state = {}
        self.last_run = ""
        self.job_active = False
        self._poll_ev = None
        self._lines_seen = 0
        self._active_job_title = ""
        self._feedback_text = ""
        self._log_text = ""
        self._all_log = []

        root = BoxLayout(orientation="vertical")

        # ---- Top bar -------------------------------------------------------
        top = BoxLayout(orientation="vertical", size_hint_y=None, padding=[dp(14), dp(10), dp(14), dp(6)], spacing=dp(6))
        top.bind(minimum_height=top.setter("height"))
        brand_row = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(38), spacing=dp(8))
        brand_row.add_widget(IconGlyph(kind="shield", color=ACCENT, size=dp(28)))
        brand_box = BoxLayout(orientation="vertical")
        title_row = BoxLayout(orientation="horizontal", spacing=dp(6))
        title_row.add_widget(Label(text="bbkit", font_size=sp(20), bold=True, color=TEXT, size_hint_x=None, width=dp(48)))
        self.ver_lbl = Label(text="v" + __version__, font_size=sp(11), color=MUTED, size_hint_x=None, width=dp(44), halign="left")
        self.ver_lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        title_row.add_widget(self.ver_lbl)
        title_row.add_widget(Widget())
        brand_box.add_widget(title_row)
        brand_box.add_widget(Label(text="bug bounty recon + local AI analyst", font_size=sp(10.5), color=MUTED,
                                   halign="left", size_hint_y=None, height=dp(16)))
        brand_row.add_widget(brand_box)
        top.add_widget(brand_row)

        self.pills_row = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(26), spacing=dp(6))
        self.pill_platform = Pill("platform", MUTED)
        self.pill_tools = Pill("tools 0/0", SKY)
        self.pill_ai = Pill("AI", MUTED)
        self.pills_row.add_widget(self.pill_platform)
        self.pills_row.add_widget(self.pill_tools)
        self.pills_row.add_widget(self.pill_ai)
        self.pills_row.add_widget(Widget())
        top.add_widget(self.pills_row)
        root.add_widget(top)

        # ---- Screen host ---------------------------------------------------
        self.screen_host = BoxLayout(orientation="vertical")
        root.add_widget(self.screen_host)

        # ---- Job status strip ---------------------------------------------
        status_btn = _StatusStrip(self.show_log_popup)
        status_btn.orientation = "horizontal"
        status_btn.size_hint_y = None
        status_btn.height = dp(34)
        status_btn.padding = [dp(14), 0, dp(14), 0]
        status_btn.spacing = dp(8)
        self.status_dot = Dot(color=MUTED, size=dp(8))
        self.status_title = Label(text="ready", font_size=sp(11), color=MUTED, halign="left", valign="middle", shorten=True)
        self.status_title.bind(size=lambda w, s: setattr(w, "text_size", s))
        self.status_hint = Label(text="tap for log", font_size=sp(9.5), color=rgba(MUTED, 0.7), size_hint_x=None, width=dp(70), halign="right", valign="middle")
        status_btn.add_widget(self.status_dot)
        status_btn.add_widget(self.status_title)
        status_btn.add_widget(self.status_hint)

        def _sync_strip(inst, *_):
            inst.canvas.before.clear()
            with inst.canvas.before:
                Color(*SURFACE)
                RoundedRectangle(pos=inst.pos, size=inst.size, radius=[0])
                Color(*BORDER)
                Line(points=[inst.x, inst.top, inst.right, inst.top], width=dp(1))
        status_btn.bind(pos=_sync_strip, size=_sync_strip)
        root.add_widget(status_btn)
        self.status_btn = status_btn

        # ---- Bottom navigation --------------------------------------------
        nav = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(62))
        with nav.canvas.before:
            Color(*SURFACE)
            Line(points=[0, 0, 0, 0], width=dp(1))
        self.nav_items = {}
        self._nav_bar = nav
        nav.bind(pos=self._paint_nav, size=self._paint_nav)
        for key, kind, label in (
            ("dash", "dash", "Dashboard"),
            ("recon", "radar", "Recon"),
            ("ai", "spark", "AI & Models"),
            ("console", "console", "Console"),
        ):
            item = NavItem(kind, label)
            item.bind(on_release=lambda *_a, k=key: self.switch_tab(k))
            self.nav_items[key] = item
            nav.add_widget(item)
        root.add_widget(nav)

        self.screens = {
            "dash": self._build_dash(),
            "recon": self._build_recon(),
            "ai": self._build_ai(),
            "console": self._build_console(),
        }
        for name, scr in self.screens.items():
            scr.size_hint_y = 1
        self.current_tab = "dash"
        self.screen_host.add_widget(self.screens["dash"])
        self.switch_tab("dash")

        self.refresh()
        self._poll_ev = Clock.schedule_interval(self._poll_job, 0.35)
        return root

    def _paint_nav(self, *_):
        self._nav_bar.canvas.before.clear()
        with self._nav_bar.canvas.before:
            Color(*SURFACE)
            RoundedRectangle(pos=self._nav_bar.pos, size=self._nav_bar.size, radius=[0])
            Color(*BORDER)
            Line(points=[self._nav_bar.x, self._nav_bar.top, self._nav_bar.right, self._nav_bar.top], width=dp(1))

    # ------------------------------------------------------------------ tabs
    def switch_tab(self, name):
        self.current_tab = name
        for key, item in self.nav_items.items():
            item.set_active(key == name)
        self.screen_host.clear_widgets()
        self.screen_host.add_widget(self.screens[name])
        self.refresh()

    # ------------------------------------------------------------------ build screens
    def _build_dash(self):
        scr = Screen()
        box = scr.box

        # Hero card
        hero = Card(bg=(0.05, 0.12, 0.17, 1), border=(0.10, 0.36, 0.36, 1), radius=20, padding=[dp(16), dp(16), dp(16), dp(16)], spacing=dp(10))
        hero.add_widget(section_title("Operations", "shield", ACCENT))
        hero.add_widget(WrappedLabel(text="Authorized recon → AI triage → actionable findings", font_size=sp(13), color=TEXT, bold=True))
        hero_row = BoxLayout(orientation="horizontal", spacing=dp(8), size_hint_y=None, height=dp(46))
        self.btn_hunt = Btn("Hunt now", "primary")
        self.btn_hunt.bind(on_release=lambda *_: self._go_hunt())
        self.btn_ai_last = Btn("Analyze last run", "accent")
        self.btn_ai_last.bind(on_release=lambda *_: self._analyze_last())
        hero_row.add_widget(self.btn_hunt)
        hero_row.add_widget(self.btn_ai_last)
        hero.add_widget(hero_row)
        box.add_widget(hero)

        # Stat tiles
        stats = BoxLayout(orientation="horizontal", spacing=dp(10), size_hint_y=None, height=dp(96))
        self.stat_tools = self._stat_tile("tools", "TOOLS", "0/0", SKY)
        self.stat_ai = self._stat_tile("brain", "AI ENGINE", "off", OK)
        self.stat_scope = self._stat_tile("scope", "SCOPE", "0", PURPLE)
        stats.add_widget(self.stat_tools["card"])
        stats.add_widget(self.stat_ai["card"])
        stats.add_widget(self.stat_scope["card"])
        box.add_widget(stats)

        # Environment
        env = Card()
        env.add_widget(section_title("Environment", "console", SKY))
        self.dash_env_box = BoxLayout(orientation="vertical", spacing=dp(6), size_hint_y=None)
        self.dash_env_box.bind(minimum_height=self.dash_env_box.setter("height"))
        env.add_widget(self.dash_env_box)
        btns = BoxLayout(orientation="horizontal", spacing=dp(8), size_hint_y=None, height=dp(42))
        b1 = Btn("Run doctor", "secondary", small=True)
        b1.bind(on_release=lambda *_: self.run_action("/api/job/doctor", {}, "doctor", "doctor"))
        b2 = Btn("Install tools", "primary", small=True)
        b2.bind(on_release=lambda *_: self.run_action("/api/install", {"all": True}, "install tools", "install"))
        b3 = Btn("Dry run", "ghost", small=True)
        b3.bind(on_release=lambda *_: self.run_action("/api/install", {"all": True, "dry_run": True}, "install dry-run", "install"))
        for b in (b1, b2, b3):
            btns.add_widget(b)
        env.add_widget(spacer(4))
        env.add_widget(btns)
        box.add_widget(env)

        # Scope
        scope = Card()
        scope.add_widget(section_title("Authorized scope", "scope", PURPLE))
        self.scope_note = Label(text="wildcards, apex domains or IPs — one per line", font_size=sp(10.5), color=MUTED,
                                size_hint_y=None, height=dp(16), halign="left")
        self.scope_note.bind(size=lambda w, s: setattr(w, "text_size", s))
        scope.add_widget(self.scope_note)
        self.scope_input = TextInput(text="", multiline=True, size_hint_y=None, height=dp(108),
                                     background_normal="", background_active="", background_color=(0.043, 0.063, 0.09, 1),
                                     foreground_color=TEXT, cursor_color=ACCENT, hint_text="*.example.com\nexample.com",
                                     hint_text_color=rgba(MUTED, 0.7), font_size=sp(12.5), padding=[dp(10), dp(8)])
        self.scope_input.bind(on_text=self._mark_scope_dirty)
        scope.add_widget(self.scope_input)
        srow = BoxLayout(orientation="horizontal", spacing=dp(8), size_hint_y=None, height=dp(40))
        save = Btn("Save scope", "primary", small=True)
        save.bind(on_release=lambda *_: self._save_scope())
        self.scope_status = Label(text="", font_size=sp(10.5), color=MUTED, halign="left", valign="middle")
        self.scope_status.bind(size=lambda w, s: setattr(w, "text_size", s))
        srow.add_widget(save)
        srow.add_widget(self.scope_status)
        scope.add_widget(srow)
        box.add_widget(scope)

        # Last run
        run_card = Card()
        run_card.add_widget(section_title("Last run", "radar", ORANGE))
        self.last_run_lbl = WrappedLabel(text="No run yet — start from Recon.", color=MUTED, font_size=sp(11))
        run_card.add_widget(self.last_run_lbl)
        rrow = BoxLayout(orientation="horizontal", spacing=dp(8), size_hint_y=None, height=dp(40))
        fb = Btn("View feedback", "accent", small=True)
        fb.bind(on_release=lambda *_: self._show_feedback(self.last_run, target="dash"))
        sm = Btn("Summary", "ghost", small=True)
        sm.bind(on_release=lambda *_: self._show_summary(self.last_run))
        rrow.add_widget(fb)
        rrow.add_widget(sm)
        run_card.add_widget(rrow)
        self.dash_feedback = WrappedLabel(text="", color=TEXT, font_size=sp(11))
        run_card.add_widget(self.dash_feedback)
        box.add_widget(run_card)

        box.add_widget(spacer(dp(6)))
        return scr

    def _stat_tile(self, icon, caption, value, color):
        card = Card(bg=SURFACE, radius=18, padding=[dp(12), dp(12), dp(10), dp(10)], spacing=dp(4), size_hint_x=1 / 3.0)
        card.add_widget(IconGlyph(kind=icon, color=color, size=dp(20)))
        lbl = Label(text=value, font_size=sp(17), bold=True, color=TEXT, size_hint_y=None, height=dp(26), halign="left")
        lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
        cap = Label(text=caption, font_size=sp(9), color=MUTED, size_hint_y=None, height=dp(16), halign="left")
        cap.bind(size=lambda w, s: setattr(w, "text_size", s))
        card.add_widget(lbl)
        card.add_widget(cap)
        return {"card": card, "value": lbl}

    def _build_recon(self):
        scr = Screen()
        box = scr.box

        card = Card()
        card.add_widget(section_title("Recon pipeline", "radar", ACCENT))
        card.add_widget(WrappedLabel(text="Target (domain / IP, must be in scope)", font_size=sp(10.5), color=MUTED))
        self.target_input = TextInput(text="", multiline=False, size_hint_y=None, height=dp(44),
                                      background_normal="", background_active="", background_color=(0.043, 0.063, 0.09, 1),
                                      foreground_color=TEXT, cursor_color=ACCENT, hint_text="example.com",
                                      hint_text_color=rgba(MUTED, 0.7), font_size=sp(13), padding=[dp(10), dp(10)])
        card.add_widget(self.target_input)

        card.add_widget(Label(text="Stages", font_size=sp(10.5), color=MUTED, size_hint_y=None, height=dp(18), halign="left"))
        self.stage_chips = {}
        c1 = BoxLayout(orientation="horizontal", spacing=dp(6), size_hint_y=None, height=dp(34))
        for name, active in (("subs", True), ("http", True), ("urls", True), ("nuclei", False)):
            chip = Chip(name, active)
            self.stage_chips[name] = chip
            c1.add_widget(chip)
        c1.add_widget(Widget())
        card.add_widget(c1)

        card.add_widget(Label(text="Options", font_size=sp(10.5), color=MUTED, size_hint_y=None, height=dp(18), halign="left"))
        self.opt_chips = {}
        c2 = BoxLayout(orientation="horizontal", spacing=dp(6), size_hint_y=None, height=dp(34))
        for name, active in (("deep", False), ("dry-run", False), ("force", False)):
            chip = Chip(name, active)
            self.opt_chips[name] = chip
            c2.add_widget(chip)
        c2.add_widget(Widget())
        card.add_widget(c2)
        c3 = BoxLayout(orientation="horizontal", spacing=dp(6), size_hint_y=None, height=dp(34))
        for name, active in (("offline AI", False), ("no AI tools", False)):
            chip = Chip(name, active)
            self.opt_chips[name] = chip
            c3.add_widget(chip)
        c3.add_widget(Widget())
        card.add_widget(c3)

        card.add_widget(Label(text="Output directory (optional)", font_size=sp(10.5), color=MUTED, size_hint_y=None, height=dp(18), halign="left"))
        self.out_input = TextInput(text="", multiline=False, size_hint_y=None, height=dp(40),
                                   background_normal="", background_active="", background_color=(0.043, 0.063, 0.09, 1),
                                   foreground_color=TEXT, cursor_color=ACCENT, hint_text="auto: ./bbkit-runs/<target>-<ts>",
                                   hint_text_color=rgba(MUTED, 0.6), font_size=sp(11.5), padding=[dp(10), dp(8)])
        card.add_widget(self.out_input)
        card.add_widget(Label(text="Scope file (optional — default ~/.bbkit/scope.txt)", font_size=sp(10.5), color=MUTED, size_hint_y=None, height=dp(18), halign="left"))
        self.scope_file_input = TextInput(text="", multiline=False, size_hint_y=None, height=dp(40),
                                          background_normal="", background_active="", background_color=(0.043, 0.063, 0.09, 1),
                                          foreground_color=TEXT, cursor_color=ACCENT, hint_text="",
                                          hint_text_color=rgba(MUTED, 0.6), font_size=sp(11.5), padding=[dp(10), dp(8)])
        card.add_widget(self.scope_file_input)

        brow = BoxLayout(orientation="horizontal", spacing=dp(8), size_hint_y=None, height=dp(46))
        rb = Btn("Run recon", "secondary")
        rb.bind(on_release=lambda *_: self._start_recon(False))
        hb = Btn("Run recon + AI", "primary")
        hb.bind(on_release=lambda *_: self._start_recon(True))
        brow.add_widget(rb)
        brow.add_widget(hb)
        card.add_widget(spacer(2))
        card.add_widget(brow)
        box.add_widget(card)

        fb = Card()
        fb.add_widget(section_title("AI feedback", "spark", PURPLE))
        self.recon_feedback = WrappedLabel(
            text="No feedback yet.\n\nRun a hunt to get prioritized findings, verification steps and an AI-FEEDBACK.md report.",
            color=MUTED, font_size=sp(11.5))
        fb.add_widget(self.recon_feedback)
        box.add_widget(fb)
        return scr

    def _build_ai(self):
        scr = Screen()
        box = scr.box

        card = Card()
        card.add_widget(section_title("Local AI engine", "brain", OK))
        self.server_status = WrappedLabel(text="checking…", font_size=sp(11.5), color=TEXT)
        card.add_widget(self.server_status)
        self.runtime_lbl = WrappedLabel(text="", font_size=sp(10.5), color=MUTED)
        card.add_widget(self.runtime_lbl)
        row1 = BoxLayout(orientation="horizontal", spacing=dp(8), size_hint_y=None, height=dp(42))
        b_rt = Btn("Download runtime", "secondary", small=True)
        b_rt.bind(on_release=lambda *_: self.run_action("/api/models/runtime", {}, "download llama.cpp runtime", "runtime"))
        b_start = Btn("Start server", "primary", small=True)
        b_start.bind(on_release=lambda *_: self._start_server())
        row1.add_widget(b_rt)
        row1.add_widget(b_start)
        card.add_widget(row1)
        row2 = BoxLayout(orientation="horizontal", spacing=dp(8), size_hint_y=None, height=dp(38))
        b_stop = Btn("Stop server", "danger", small=True)
        b_stop.bind(on_release=lambda *_: self.run_action("/api/models/stop", {}, "stop local server", "stop"))
        self.stop_btn = b_stop
        row2.add_widget(b_stop)
        row2.add_widget(Widget())
        card.add_widget(row2)
        card.add_widget(Label(text="MODELS", font_size=sp(10), color=MUTED, bold=True, size_hint_y=None, height=dp(18), halign="left"))
        self.models_box = BoxLayout(orientation="vertical", spacing=dp(8), size_hint_y=None)
        self.models_box.bind(minimum_height=self.models_box.setter("height"))
        card.add_widget(self.models_box)
        box.add_widget(card)

        run_card = Card()
        run_card.add_widget(section_title("Analyze a run", "spark", SKY))
        run_card.add_widget(Label(text="Run directory (contains meta.json)", font_size=sp(10.5), color=MUTED, size_hint_y=None, height=dp(18), halign="left"))
        self.run_dir_input = TextInput(text="", multiline=False, size_hint_y=None, height=dp(42),
                                       background_normal="", background_active="", background_color=(0.043, 0.063, 0.09, 1),
                                       foreground_color=TEXT, cursor_color=ACCENT, hint_text="/path/to/bbkit-runs/...",
                                       hint_text_color=rgba(MUTED, 0.6), font_size=sp(11.5), padding=[dp(10), dp(8)])
        run_card.add_widget(self.run_dir_input)
        opts = BoxLayout(orientation="horizontal", spacing=dp(6), size_hint_y=None, height=dp(34))
        self.ai_offline_chip = Chip("offline", False)
        self.ai_noactions_chip = Chip("no AI tools", False)
        opts.add_widget(self.ai_offline_chip)
        opts.add_widget(self.ai_noactions_chip)
        opts.add_widget(Widget())
        run_card.add_widget(opts)
        srow = BoxLayout(orientation="horizontal", spacing=dp(8), size_hint_y=None, height=dp(42))
        analyze = Btn("Analyze", "primary", small=True)
        analyze.bind(on_release=lambda *_: self._start_analyze())
        show = Btn("Show saved", "ghost", small=True)
        show.bind(on_release=lambda *_: self._show_feedback(self.run_dir_input.text.strip(), target="ai"))
        srow.add_widget(analyze)
        srow.add_widget(show)
        run_card.add_widget(srow)
        self.ai_feedback = WrappedLabel(text="No feedback yet.", color=MUTED, font_size=sp(11.5))
        run_card.add_widget(self.ai_feedback)
        box.add_widget(run_card)
        return scr

    def _build_console(self):
        scr = Screen()
        box = scr.box
        card = Card()
        card.add_widget(section_title("bb command console", "console", ACCENT))
        card.add_widget(WrappedLabel(
            text="Run any bb command: doctor, list --missing, install subfinder httpx, scope check api.example.com, recon example.com --dry-run.",
            color=MUTED, font_size=sp(11)))
        self.console_input = TextInput(text="", multiline=False, size_hint_y=None, height=dp(44),
                                       background_normal="", background_active="", background_color=(0.043, 0.063, 0.09, 1),
                                       foreground_color=TEXT, cursor_color=ACCENT, hint_text="bb doctor",
                                       hint_text_color=rgba(MUTED, 0.6), font_size=sp(12.5), padding=[dp(10), dp(10)])
        card.add_widget(self.console_input)
        run = Btn("Run command", "primary")
        run.bind(on_release=lambda *_: self._run_console())
        card.add_widget(run)
        card.add_widget(Label(text="QUICK COMMANDS", font_size=sp(10), color=MUTED, bold=True, size_hint_y=None, height=dp(20), halign="left"))
        for cmd in ("doctor", "list --missing", "install --all", "env"):
            b = Btn("bb " + cmd, "ghost", small=True)
            b.bind(on_release=lambda _b, c=cmd: self._set_console(c))
            card.add_widget(b)
        box.add_widget(card)
        return scr

    # ------------------------------------------------------------------ state / refresh
    def refresh(self):
        try:
            self.state = webui.build_state(self.ctx)
        except Exception as exc:  # noqa: BLE001
            self._append_log("state error: " + str(exc))
            return
        s = self.state
        self.last_run = s.get("last_run") or self.last_run
        self.ver_lbl.text = "v" + s.get("version", __version__)
        self.pill_platform.set_state(s.get("platform", "?"), SKY, bg=(0.05, 0.14, 0.20, 1), border=rgba(SKY, 0.35))
        tools = s.get("tools", {})
        self.pill_tools.set_state("tools %s/%s" % (tools.get("installed", 0), tools.get("total", 0)), OK,
                                  bg=(0.05, 0.16, 0.12, 1), border=rgba(OK, 0.35))
        ai = s.get("ai", {})
        srv = ai.get("server", {})
        if ai.get("server_running"):
            self.pill_ai.set_state("AI local", OK, bg=(0.05, 0.16, 0.12, 1), border=rgba(OK, 0.35))
        else:
            self.pill_ai.set_state("AI offline", MUTED)

        # stat tiles
        self.stat_tools["value"].text = "%s/%s" % (tools.get("installed", 0), tools.get("total", 0))
        self.stat_ai["value"].text = "local" if ai.get("server_running") else "cloud"
        sc = s.get("scope", {})
        self.stat_scope["value"].text = str(len(sc.get("entries", [])))
        if not self.scope_input.focus and not getattr(self, "_scope_dirty", False):
            self._loading_scope = True
            self.scope_input.text = "\n".join(sc.get("entries", []))
            self._loading_scope = False
        self.scope_status.text = ("%d entries saved" % len(sc.get("entries", []))) if sc.get("exists") else "no scope saved yet"
        self.last_run_lbl.text = self.last_run or "No run yet — start from Recon."
        self.btn_ai_last.disabled = not bool(self.last_run)

        # environment rows
        self.dash_env_box.clear_widgets()
        missing = ", ".join(tools.get("missing") or []) or "none"
        rows = [
            ("platform", s.get("platform", "")),
            ("home", s.get("home", "")),
            ("missing", missing),
            ("llama", ai.get("runtime_binary") or "not downloaded"),
            ("endpoint", srv.get("url") if ai.get("server_running") else ai.get("env_base_url", "")),
        ]
        for k, v in rows:
            self.dash_env_box.add_widget(kv_row(k, WrappedLabel(text=str(v), color=TEXT, font_size=sp(11))))

        # AI screen
        if ai.get("server_running"):
            self.server_status.text = "● Local server running · %s · model %s" % (srv.get("url", ""), srv.get("model", ""))
            self.server_status.color = OK
        else:
            self.server_status.text = "● No local server running — using %s" % ai.get("env_base_url", "")
            self.server_status.color = MUTED
        self.runtime_lbl.text = ("runtime: " + ai["runtime_binary"]) if ai.get("runtime_binary") else "runtime: not downloaded yet (download llama.cpp runtime first)"
        self.stop_btn.disabled = not ai.get("server_running")
        self._render_models(ai.get("models", []))
        if not self.run_dir_input.text and self.last_run:
            self.run_dir_input.text = self.last_run

    def _render_models(self, models_list):
        self.models_box.clear_widgets()
        for m in models_list:
            card = Card(bg=SURFACE2, border=BORDER, radius=14, padding=[dp(12), dp(10), dp(12), dp(10)], spacing=dp(4))
            head = BoxLayout(orientation="horizontal", spacing=dp(6), size_hint_y=None, height=dp(24))
            head.add_widget(Label(text=m["name"], font_size=sp(12), bold=True, color=TEXT, halign="left", valign="middle", shorten=True, shorten_from="right"))
            if m.get("recommended"):
                p = Pill("BEST", ACCENT, halign="center", valign="middle")
                p.set_state("BEST", (0.72, 1.0, 0.96, 1), bg=(0.05, 0.25, 0.24, 1), border=rgba(ACCENT, 0.5))
                head.add_widget(p)
            card.add_widget(head)
            meta = "%s · %s · RAM %s · %s" % (m["quant"], m["size_label"], m["ram"], m["id"])
            card.add_widget(WrappedLabel(text=meta, color=MUTED, font_size=sp(10.5)))
            btn = Btn(("✓ downloaded" if m.get("downloaded") else "Download " + m["size_label"]),
                      "secondary" if not m.get("downloaded") else "ghost", small=True)
            btn.disabled = bool(m.get("downloaded")) or self.job_active
            btn.bind(on_release=lambda _b, mid=m["id"]: self.run_action(
                "/api/models/download", {"model_id": mid}, "download " + mid, "model"))
            card.add_widget(btn)
            self.models_box.add_widget(card)

    # ------------------------------------------------------------------ actions
    def _mark_scope_dirty(self, *_):
        if not getattr(self, "_loading_scope", False):
            self._scope_dirty = True

    def _go_hunt(self):
        self.switch_tab("recon")
        if self.target_input.text.strip():
            self._start_recon(True)
        else:
            self.target_input.focus = True
            self._set_status("Enter a target, then tap Run recon + AI", MUTED)

    def _analyze_last(self):
        if not self.last_run:
            return
        self.switch_tab("ai")
        self.run_dir_input.text = self.last_run
        self._start_analyze()

    def _save_scope(self):
        try:
            res = webui.act_scope_write(self.ctx, {"content": self.scope_input.text}, lambda *_: None)
            self._scope_dirty = False
            self._append_log("scope saved: %d entries → %s" % (len(res["entries"]), res["path"]))
            self._set_status("Scope saved (%d entries)" % len(res["entries"]), OK)
            self.refresh()
        except Exception as exc:  # noqa: BLE001
            self._set_status("Scope error: " + str(exc), BAD)
            self._append_log("ERROR: " + str(exc))

    def _collect_recon(self, hunt):
        stages = [name for name, chip in self.stage_chips.items() if chip.is_active]
        body = {
            "target": self.target_input.text.strip(),
            "stages": ",".join(stages),
            "deep": self.opt_chips["deep"].is_active,
            "dry_run": self.opt_chips["dry-run"].is_active,
            "force": self.opt_chips["force"].is_active,
            "scope": self.scope_file_input.text.strip(),
            "out": self.out_input.text.strip(),
        }
        if hunt:
            body["offline"] = self.opt_chips["offline AI"].is_active
            body["no_actions"] = self.opt_chips["no AI tools"].is_active
        return body

    def _start_recon(self, hunt):
        body = self._collect_recon(hunt)
        if not body["target"]:
            self._set_status("Enter a target first", WARN)
            return
        path = "/api/hunt" if hunt else "/api/recon"
        title = ("hunt " if hunt else "recon ") + body["target"]
        self.run_action(path, body, title, "hunt" if hunt else "recon", tab="recon")

    def _start_analyze(self):
        run_dir = self.run_dir_input.text.strip() or self.last_run
        if not run_dir:
            self._set_status("Run directory required — run recon first", WARN)
            self.switch_tab("recon")
            return
        body = {
            "run_dir": run_dir,
            "offline": self.ai_offline_chip.is_active,
            "no_actions": self.ai_noactions_chip.is_active,
            "max_steps": 6,
        }
        self.run_action("/api/ai", body, "AI analyst", "ai", tab="ai")

    def _start_server(self):
        default_model = self.state.get("ai", {}).get("default_model", "qwen2.5-coder-1.5b")
        self.run_action("/api/models/start", {"model_id": default_model, "port": self.state.get("ai", {}).get("port", 8080)},
                        "start local model server", "start", tab="ai")

    def _set_console(self, cmd):
        self.console_input.text = cmd

    def _run_console(self):
        cmd = self.console_input.text.strip()
        if not cmd:
            return
        self.run_action("/api/console", {"command": cmd}, "bb " + cmd, "console", tab="console")

    ACTIONS = {
        "/api/job/doctor": webui.act_doctor,
        "/api/install": webui.act_install,
        "/api/recon": webui.act_recon,
        "/api/hunt": webui.act_hunt,
        "/api/ai": webui.act_ai,
        "/api/console": webui.act_console,
        "/api/models/download": webui.act_model_download,
        "/api/models/runtime": webui.act_runtime_download,
        "/api/models/start": webui.act_model_start,
        "/api/models/stop": webui.act_model_stop,
    }

    def run_action(self, path, body, title, kind, tab=None):
        if self.job_active:
            self._set_status("A job is already running — wait", WARN)
            return
        fn = self.ACTIONS.get(path)
        if not fn:
            return
        if tab:
            self.switch_tab(tab)
        self._all_log = []
        self._lines_seen = 0
        self._active_job_title = title
        self._active_kind = kind
        try:
            self.ctx.jobs.start(title, lambda log: fn(self.ctx, body, log))
        except RuntimeError as exc:
            self._set_status(str(exc), WARN)
            return
        self.job_active = True
        self._set_status("● " + title + " — running…", WARN)
        self._append_log("▶ " + title)

    # ------------------------------------------------------------------ job polling
    def _set_status(self, text, color=MUTED):
        self.status_title.text = text
        self.status_title.color = color if color != MUTED else TEXT
        self.status_dot.set_color(color)

    def _append_log(self, line):
        self._all_log.append(str(line))
        if len(self._all_log) > 3000:
            self._all_log = self._all_log[-2000:]

    def _poll_job(self, *_dt):
        if not self.job_active:
            return
        job = self.ctx.jobs.snapshot(self._lines_seen)
        lines = job.get("lines", [])
        if lines:
            for line in lines:
                self._append_log(line)
            self._lines_seen += len(lines)
            self._log_text = "\n".join(self._all_log[-120:])
            if self._log_popup is not None:
                self._log_popup.set_text(self._log_text)
        if job.get("status") == "running":
            self._set_status("● %s — running…" % self._active_job_title, WARN)
            return
        self.job_active = False
        status = job.get("status", "done")
        if status == "failed":
            self._append_log("ERROR: " + str(job.get("error") or "failed"))
            self._set_status("✕ " + self._active_job_title + " failed", BAD)
            self._toast_error(job.get("error") or "job failed")
        else:
            self._set_status("✓ " + self._active_job_title + " finished", OK)
        result = job.get("result") or {}
        self._on_job_done(result, self._active_kind)
        self.refresh()

    def _on_job_done(self, result, kind):
        if not isinstance(result, dict):
            result = {}
        if result.get("out"):
            self.last_run = result["out"]
            self.run_dir_input.text = result["out"]
        text = result.get("text")
        if text:
            self._feedback_text = text
            self._set_feedback(text)
        if kind in ("recon", "hunt") and result.get("out") and not text:
            self._show_feedback(result["out"], target="recon")
        if kind == "model":
            self._set_status("Model download finished ✓", OK)

    def _set_feedback(self, text):
        self.recon_feedback.text = text
        self.recon_feedback.color = TEXT
        self.ai_feedback.text = text
        self.ai_feedback.color = TEXT
        self.dash_feedback.text = text
        self.dash_feedback.color = TEXT

    def _show_feedback(self, run_dir, target="recon"):
        if not run_dir:
            self._set_status("No run selected yet", WARN)
            return
        try:
            res = webui.act_feedback(self.ctx, {"dir": [run_dir]})
        except Exception as exc:  # noqa: BLE001
            self._set_status("Feedback error: " + str(exc), BAD)
            return
        if res.get("error"):
            self._set_status(str(res["error"]), WARN)
            return
        if not res.get("feedback"):
            self._set_status("No AI-FEEDBACK.md yet in that run", WARN)
            return
        self._set_feedback(res["feedback"])
        self._feedback_text = res["feedback"]
        if target == "ai":
            self.switch_tab("ai")
        elif target == "recon":
            self.switch_tab("recon")

    def _show_summary(self, run_dir):
        if not run_dir:
            self._set_status("No run selected yet", WARN)
            return
        res = webui.act_feedback(self.ctx, {"dir": [run_dir]})
        if res.get("error"):
            self._set_status(str(res["error"]), WARN)
            return
        if not res.get("summary"):
            self._set_status("No summary.md yet in that run", WARN)
            return
        self.dash_feedback.text = res["summary"]
        self.dash_feedback.color = TEXT
        self.switch_tab("dash")

    # ------------------------------------------------------------------ log popup
    _log_popup = None

    def show_log_popup(self):
        popup = _LogPopup(self._log_text or "No log output yet. Run an action to see live logs here.", self._close_log_popup)
        self._log_popup = popup
        popup.open()

    def _close_log_popup(self):
        self._log_popup = None

    def _toast_error(self, msg):
        self.status_hint.text = "error"

    def on_stop(self):
        try:
            if self._poll_ev:
                self._poll_ev.cancel()
            self.ctx.jobs  # noqa: B018
            webui.models.LlamaServer().stop()
        except Exception:
            pass


class _StatusStrip(ButtonBehavior, BoxLayout):
    def __init__(self, on_tap, **kw):
        super().__init__(**kw)
        self._on_tap = on_tap
        self.bind(on_release=lambda *_: self._on_tap())


class _LogPopup(ModalView):
    def __init__(self, text, on_dismiss, **kw):
        super().__init__(size_hint=(0.92, 0.78), background_color=(0, 0, 0, 0.72), auto_dismiss=True, **kw)
        self._on_dismiss = on_dismiss
        self.bind(on_dismiss=lambda *_: self._on_dismiss())
        card = Card(bg=SURFACE, border=BORDER, radius=18, auto_height=False, size_hint=(1, 1),
                    padding=[dp(14), dp(14), dp(14), dp(14)], spacing=dp(10))
        head = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(30), spacing=dp(8))
        head.add_widget(Label(text="LIVE LOG", font_size=sp(11), bold=True, color=MUTED, halign="left", valign="middle"))
        close = Btn("Close", "ghost", small=True)
        close.width = dp(68)
        close.bind(on_release=lambda *_: self.dismiss())
        head.add_widget(close)
        card.add_widget(head)
        self.scroll = ScrollView(do_scroll_x=False)
        self.label = Label(text=text, font_size=sp(11), color=TEXT, halign="left", valign="top", size_hint_y=None)
        self.label.bind(width=lambda w, s: setattr(w, "text_size", s))
        self.label.bind(texture_size=lambda w, s: setattr(w, "height", s[1]))
        self.scroll.add_widget(self.label)
        card.add_widget(self.scroll)
        self.add_widget(card)

    def set_text(self, text):
        self.label.text = text
        self.scroll.scroll_y = 0


if __name__ == "__main__":
    BbkitApp().run()
