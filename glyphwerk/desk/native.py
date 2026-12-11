"""Optional desktop window around Studio's loopback server."""

import sys


def open_native(url: str) -> bool:
    """Run the native GUI on the main thread, or ask the caller to use its fallback."""
    if sys.platform not in {"win32", "darwin"}:
        return False
    try:
        import webview

        webview.create_window("Glyphwerk Studio", url, width=1440, height=920,
                              min_size=(800, 600), text_select=True)
        webview.start(gui="edgechromium" if sys.platform == "win32" else None, private_mode=True)
    except Exception as exc:
        print(f"Glyphwerk Studio: natives Fenster nicht verfügbar ({type(exc).__name__})", file=sys.stderr)
        return False
    return True
