"""bbkit standalone Android app (Kivy host around the bbkit web console).

The app bundles the Python toolkit and starts the local web console; it opens the
console in the device browser. Tools (Go binaries) and the local llama.cpp runtime
+ GGUF model are downloaded into the app's private ~/.bbkit directory on demand.
"""
import os
import sys
import tempfile
import threading
import webbrowser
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

from bbkit import __version__, catalog, util, webui  # noqa: E402
from bbkit.platform import detect  # noqa: E402

from kivy.app import App  # noqa: E402
from kivy.clock import Clock  # noqa: E402
from kivy.core.window import Window  # noqa: E402
from kivy.uix.boxlayout import BoxLayout  # noqa: E402
from kivy.uix.button import Button  # noqa: E402
from kivy.uix.label import Label  # noqa: E402
from kivy.uix.scrollview import ScrollView  # noqa: E402
from kivy.uix.textinput import TextInput  # noqa: E402


class BbkitApp(App):
    title = "bbkit"

    def build(self):
        Window.clearcolor = (0.043, 0.059, 0.078, 1)
        root = BoxLayout(orientation="vertical", padding=14, spacing=10)

        root.add_widget(Label(
            text=f"bbkit {__version__}", font_size="24sp", bold=True,
            size_hint_y=None, height=40, color=(0.9, 0.95, 1, 1),
        ))
        root.add_widget(Label(
            text="bug bounty toolkit + local AI analyst",
            font_size="13sp", size_hint_y=None, height=24, color=(0.55, 0.62, 0.72, 1),
        ))

        self.open_btn = Button(
            text="Open bbkit console", font_size="18sp",
            size_hint_y=None, height=60,
            background_normal="", background_color=(0.075, 0.38, 0.36, 1),
        )
        self.open_btn.bind(on_release=self.open_ui)
        root.add_widget(self.open_btn)

        self.apply_btn = Button(
            text="Apply setup (download tools + model)", font_size="14sp",
            size_hint_y=None, height=46,
            background_normal="", background_color=(0.1, 0.15, 0.2, 1),
        )
        self.apply_btn.bind(on_release=self.setup_hint)
        root.add_widget(self.apply_btn)

        self.log = TextInput(
            text="", readonly=True, font_size="12sp",
            background_color=(0.05, 0.075, 0.1, 1), foreground_color=(0.8, 0.88, 0.95, 1),
        )
        scroll = ScrollView()
        scroll.add_widget(self.log)
        root.add_widget(scroll)
        return root

    def append_log(self, line: str):
        def _do(*_):
            self.log.text = (self.log.text + "\n" + line).strip()
        Clock.schedule_once(_do, 0)

    def on_start(self):
        self.ensure_server()
        self.append_log("Tap 'Open bbkit console' to run recon, install tools and download the local model.")
        self.append_log("Or use 'Apply setup' to install downloadable tools now.")

    def ensure_server(self):
        if getattr(self, "server", None) is not None:
            return self.url
        try:
            server = webui.create_server(port=8787, bind="127.0.0.1")
        except OSError:
            server = webui.create_server(port=0, bind="127.0.0.1")
        self.server = server
        self.url = f"http://127.0.0.1:{server.server_address[1]}/"
        threading.Thread(target=server.serve_forever, daemon=True, name="bbkit-web").start()
        info = detect()
        self.append_log(f"platform: {info.label}")
        self.append_log(f"home: {os.environ['BBKIT_HOME']}")
        self.append_log(f"server: {self.url}")
        missing = [t.name for t in catalog.TOOLS if not util.which_tool(t.name)]
        self.append_log(f"tools installed: {len(catalog.TOOLS) - len(missing)}/{len(catalog.TOOLS)}")
        self.append_log("model status: open the console -> AI & Models tab")
        return self.url

    def open_ui(self, *_):
        url = self.ensure_server()
        try:
            from jnius import autoclass

            intent_cls = autoclass("android.content.Intent")
            uri_cls = autoclass("android.net.Uri")
            activity = autoclass("org.kivy.android.PythonActivity").mActivity
            intent = intent_cls(intent_cls.ACTION_VIEW, uri_cls.parse(url))
            activity.startActivity(intent)
        except Exception:
            try:
                webbrowser.open(url)
            except Exception:
                self.append_log(f"open in your browser: {url}")

    def setup_hint(self, *_):
        url = self.ensure_server()
        self.append_log("Downloadable tools + model are set up from the console UI:")
        self.append_log(f"1) open {url}")
        self.append_log("2) Dashboard -> 'Install all tools'")
        self.append_log("3) AI & Models -> download llama.cpp runtime, pick a model, Start local server")
        self.open_ui()

    def on_stop(self):
        try:
            if getattr(self, "server", None):
                self.server.shutdown()
        except Exception:
            pass


if __name__ == "__main__":
    BbkitApp().run()
