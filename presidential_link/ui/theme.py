STYLE = """
* { font-family: 'Inter', '.AppleSystemUIFont', 'Segoe UI', sans-serif; font-size: 13px; }
QMainWindow, QDialog { background: #101216; color: #edf0f5; }
QWidget { color: #edf0f5; }
QWidget#sidebar { background: #15181e; border-right: 1px solid #272b34; }
QLabel#brand { font-size: 16px; font-weight: 700; letter-spacing: 2px; }
QLabel#eyebrow { color: #8c96a8; font-size: 10px; font-weight: 600; letter-spacing: 2px; }
QLabel#title { font-size: 30px; font-weight: 650; letter-spacing: -1px; }
QLabel#subtitle, QLabel#muted { color: #929baa; }
QLabel#subtitle { font-size: 14px; }
QLabel#metric { font-size: 28px; font-weight: 650; }
QLabel#section { font-size: 17px; font-weight: 600; }
QLabel#pill { background: #20352e; color: #a4e6bf; border: 1px solid #345043; border-radius: 10px; padding: 4px 10px; font-size: 11px; }
QLabel#warning { color: #e8c38b; }
QFrame#card { background: #1a1e25; border: 1px solid #2b303b; border-radius: 12px; }
QFrame#hero { background: #1b2726; border: 1px solid #344b43; border-radius: 14px; }
QPushButton { background: #252a34; color: #dce3ed; border: 1px solid #383f4c; border-radius: 7px; padding: 8px 14px; font-weight: 550; }
QPushButton:hover { background: #323a46; border-color: #6e7d91; }
QPushButton:pressed { background: #20262d; }
QPushButton:disabled { color: #626b7a; background: #1d222b; border-color: #2b3039; }
QPushButton#primary { background: #b7edcb; color: #15251b; border: 1px solid #b7edcb; }
QPushButton#primary:hover { background: #d0f6de; }
QPushButton#primary:disabled { background: #35493e; color: #7b9183; border-color: #35493e; }
QPushButton#nav { text-align: left; border: none; background: transparent; padding: 12px 16px; color: #939eaf; }
QPushButton#nav:hover { background: #222832; color: #e7edf6; }
QPushButton#nav:checked { background: #28352f; color: #bcf0cf; }
QPushButton#danger { color: #efacac; }
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QComboBox { background: #11151c; border: 1px solid #343d4a; border-radius: 6px; padding: 8px; selection-background-color: #365c4b; }
QLineEdit:focus, QPlainTextEdit:focus { border-color: #a2d5b5; }
QComboBox { min-width: 90px; }
QComboBox QAbstractItemView { background: #202630; selection-background-color: #365c4b; }
QTableWidget { background: #171b22; border: 1px solid #303744; border-radius: 8px; gridline-color: #252c37; selection-background-color: #2a4237; alternate-background-color: #1b2029; }
QTableWidget::item { padding: 8px; border: none; }
QHeaderView::section { background: #202630; color: #9ba8ba; border: none; padding: 10px; font-size: 11px; font-weight: 600; }
QTabWidget::pane { border: 1px solid #303743; border-radius: 8px; background: #151920; }
QTabBar::tab { background: #191e26; color: #99a7ba; padding: 11px 20px; border-bottom: 2px solid transparent; }
QTabBar::tab:selected { color: #c4f0d4; border-bottom: 2px solid #b7edcb; background: #232c2a; }
QTabWidget#collaborationTabs QTabBar::tab { padding-left: 14px; padding-right: 14px; }
QScrollArea { background: transparent; border: none; }
QScrollBar:vertical { width: 8px; background: transparent; }
QScrollBar::handle:vertical { background: #3b4553; border-radius: 4px; min-height: 25px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QProgressBar { background: #2a303a; border: none; border-radius: 3px; max-height: 6px; text-align: center; }
QProgressBar::chunk { background: #a7dfbd; border-radius: 3px; }
QStatusBar { background: #15191f; color: #9ca8b8; border-top: 1px solid #272e38; }
QToolTip { background: #303a45; color: #ffffff; border: 1px solid #657687; padding: 6px; }
QSplitter::handle { background: #252c35; }
QCheckBox { spacing: 8px; }
QWidget#simpleChat { background: #fbfcf8; }
QWidget#simpleChat QSplitter::handle { background: #dce4da; }
QWidget#chatRail { background: #edf1e9; }
QWidget#chatHeader { background: #fbfcf8; border-bottom: 1px solid #dce4da; }
QLabel#chatBrand { font-size: 16px; font-weight: 700; color: #244b36; padding: 3px 4px 8px; }
QListWidget#chatList, QListWidget#agentList { background: transparent; color: #202b25; border: none; outline: none; }
QListWidget#chatList::item, QListWidget#agentList::item { border-radius: 8px; padding: 8px 10px; }
QListWidget#chatList::item:hover, QListWidget#agentList::item:hover { background: #e1eae0; }
QListWidget#chatList::item:selected, QListWidget#agentList::item:selected { color: #174d37; background: #dce9df; }
QLabel#chatTitle { font-size: 20px; font-weight: 650; color: #202b25; }
QWidget#simpleChat QLabel#muted { color: #56665d; }
QWidget#chatCanvas { background: #fbfcf8; color: #202b25; border: none; }
QWidget#chatComposer { background: white; border: 1px solid #bdcbbf; border-radius: 12px; }
QWidget#chatActivity { background: #eef2ec; border: 1px solid #dce4da; border-radius: 8px; }
QWidget#chatActivity QPlainTextEdit { background: #fbfcf8; color: #202b25; border-color: #dce4da; }
QPlainTextEdit#chatInput { background: white; color: #202b25; border-color: transparent; }
QPlainTextEdit#chatInput:focus { border-color: #48856a; }
QWidget#simpleChat QPushButton { background: #f5f7f2; color: #244b36; border-color: #c8d6ca; }
QWidget#simpleChat QPushButton:hover, QWidget#simpleChat QPushButton:checked { background: #dce9df; }
QWidget#simpleChat QPushButton#chatNew { text-align: left; }
QWidget#simpleChat QPushButton#primary { background: #174d37; color: white; border-color: #174d37; }
QWidget#simpleChat QPushButton#primary:hover { background: #24664c; }
QWidget#simpleChat QPushButton:disabled { color: #607267; background: #e7eee7; border-color: #dbe5dc; }
QWidget#simpleChat QPushButton#primary:disabled { color: #607267; background: #e7eee7; border-color: #dbe5dc; }
QWidget#simpleChat QScrollBar::handle:vertical { background: #b3c3b6; }
QTableWidget#teamRoster QHeaderView { background: #202630; }
QLineEdit#teamField { margin: 5px 7px; padding: 4px 8px; }
"""
