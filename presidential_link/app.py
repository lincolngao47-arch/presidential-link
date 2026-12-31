from __future__ import annotations

import sys


def main():
    if "--agent" in sys.argv:
        sys.argv.remove("--agent")
        from .agent import main as agent_main

        return agent_main()
    from PySide6.QtWidgets import QApplication

    from .ui.theme import STYLE
    from .ui.window import Window

    app = QApplication(sys.argv)
    app.setApplicationName("Presidential Link")
    app.setOrganizationName("Presidential Link")
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    window = Window()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
