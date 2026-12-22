import json
import os
import re
import sys
from typing import Dict, List, Optional, Tuple
from PyQt6.QtCore import QStringListModel, Qt
from PyQt6.QtGui import (
    QAction,
    QColor,
    QFont,
    QIcon,
    QKeySequence,
    QSyntaxHighlighter,
    QTextCharFormat,
    QTextCursor,
)
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QCompleter,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QToolBar,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from config_manager import ConfigManager, HistoryManager, SavedSQLManager
from connection_dialog import ConnectionDialog
from db_manager import DBManager
from query_worker import (
    DumpWorker,
    ImportSQLWorker,
    QueryWorker,
    export_rows_to_csv,
    export_rows_to_json,
    export_rows_to_sql,
)

MAX_CELL_PREVIEW_LEN = 50  # 超過此長度才在表格內顯示 ... 按鈕

SQL_KEYWORDS = [
    "SELECT", "FROM", "WHERE", "INSERT", "INTO", "VALUES", "UPDATE", "SET",
    "DELETE", "CREATE", "TABLE", "DROP", "ALTER", "DATABASE", "USE", "SHOW",
    "TABLES", "DATABASES", "COLUMNS", "DESCRIBE", "DESC", "ASC", "ORDER", "BY",
    "GROUP", "HAVING", "LIMIT", "OFFSET", "JOIN", "INNER", "LEFT", "RIGHT",
    "OUTER", "ON", "AS", "AND", "OR", "NOT", "IN", "IS", "NULL", "LIKE",
    "BETWEEN", "DISTINCT", "COUNT", "SUM", "AVG", "MIN", "MAX", "UNION", "ALL",
    "INDEX", "PRIMARY", "KEY", "FOREIGN", "REFERENCES", "DEFAULT", "FULL",
    "AUTO_INCREMENT", "ENGINE", "CHARSET", "COLLATE", "EXISTS", "IF", "CASE",
    "WHEN", "THEN", "ELSE", "END", "TRUNCATE", "EXPLAIN", "RENAME", "TO",
    "ORDER BY", "GROUP BY", "LEFT JOIN", "INNER JOIN", "IS NULL", "IS NOT NULL",
]


def resource_path(relative_path: str) -> str:
    """相容 PyInstaller 打包後 (sys._MEIPASS) 與開發環境的資源路徑"""
    if hasattr(sys, "_MEIPASS"):
        return os.path.join(sys._MEIPASS, relative_path)
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), relative_path)


def verify_dangerous_action(parent: QWidget, config: Dict, action_desc: str) -> bool:
    """危險操作前要求重新輸入連線密碼驗證"""
    real_pwd = config.get("password", "") or ""
    if not real_pwd:
        reply = QMessageBox.warning(
            parent,
            "危險操作確認",
            f"{action_desc}\n\n（此連線未設定密碼，請再次確認是否執行？）",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return reply == QMessageBox.StandardButton.Yes

    pwd, ok = QInputDialog.getText(
        parent,
        "安全驗證 - 請重新輸入密碼",
        f"{action_desc}\n\n請輸入連線「{config.get('name', '')}」的密碼以確認執行：",
        QLineEdit.EchoMode.Password,
    )
    if not ok:
        return False
    if pwd != real_pwd:
        QMessageBox.critical(parent, "驗證失敗", "密碼錯誤，已取消危險操作！")
        return False
    return True


def estimate_delete_rows(config: Dict, database: Optional[str], sql: str) -> Optional[int]:
    """針對單條 DELETE 語句，試算預計刪除的筆數（失敗則回傳 None）"""
    cleaned = re.sub(r"--[^\n]*", "", sql)
    cleaned = re.sub(r"#[^\n]*", "", cleaned)
    cleaned = cleaned.strip().rstrip(";").strip()
    m = re.match(
        r"^DELETE\s+(?:LOW_PRIORITY\s+|QUICK\s+|IGNORE\s+)*FROM\s+(.+)$",
        cleaned,
        re.IGNORECASE | re.DOTALL,
    )
    if not m:
        return None
    rest = m.group(1)
    if re.search(r"\bLIMIT\b", rest, re.IGNORECASE):
        return None
    count_sql = f"SELECT COUNT(*) FROM {rest}"
    try:
        res = DBManager.execute_query(config, database, count_sql)
        if res.get("has_result") and res.get("rows"):
            return int(res["rows"][0][0])
    except Exception:
        return None
    return None


class CellDetailDialog(QDialog):
    """彈窗檢視與編輯儲存格完整內容，若是 JSON 自動美化縮排"""

    def __init__(self, col_name: str, full_text: str, can_save: bool = False, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"欄位完整內容 - {col_name}")
        self.resize(720, 540)
        self.raw_text = full_text
        self.saved_value: Optional[str] = None
        self.is_json = False
        self.formatted_json: Optional[str] = None

        stripped = full_text.strip()
        if (stripped.startswith("{") and stripped.endswith("}")) or (
            stripped.startswith("[") and stripped.endswith("]")
        ):
            try:
                parsed = json.loads(stripped)
                self.formatted_json = json.dumps(parsed, ensure_ascii=False, indent=2)
                self.is_json = True
            except Exception:
                self.formatted_json = None

        layout = QVBoxLayout(self)

        info_bar = QHBoxLayout()
        if self.is_json:
            info_label = QLabel(f"欄位：{col_name}（偵測到 JSON，已自動格式化）｜ 共 {len(full_text)} 字元")
            info_label.setStyleSheet("color: #22863A; font-weight: bold;")
        else:
            info_label = QLabel(f"欄位：{col_name} ｜ 共 {len(full_text)} 字元")
            info_label.setStyleSheet("color: #555;")
        info_bar.addWidget(info_label)
        info_bar.addStretch()
        layout.addLayout(info_bar)

        self.text_edit = QTextEdit()
        self.text_edit.setReadOnly(not can_save)
        self.text_edit.setFont(QFont("Consolas", 10))
        if self.is_json and self.formatted_json is not None:
            self.text_edit.setPlainText(self.formatted_json)
        else:
            self.text_edit.setPlainText(full_text)
        layout.addWidget(self.text_edit)

        btn_layout = QHBoxLayout()
        self.format_btn = QPushButton("格式化 JSON")
        self.format_btn.clicked.connect(self._format_json)
        btn_layout.addWidget(self.format_btn)

        self.compact_btn = QPushButton("壓縮 JSON (單行)")
        self.compact_btn.clicked.connect(self._compact_json)
        btn_layout.addWidget(self.compact_btn)

        copy_btn = QPushButton("📋 複製內容")
        copy_btn.clicked.connect(self._copy_content)
        btn_layout.addWidget(copy_btn)

        btn_layout.addStretch()

        if can_save:
            save_btn = QPushButton("💾 保存修改到資料庫")
            save_btn.setStyleSheet("font-weight: bold; color: #22863A; padding: 4px 12px;")
            save_btn.clicked.connect(self._on_save)
            btn_layout.addWidget(save_btn)

        close_btn = QPushButton("關閉")
        close_btn.clicked.connect(self.reject)
        btn_layout.addWidget(close_btn)
        layout.addLayout(btn_layout)

    def _format_json(self):
        text = self.text_edit.toPlainText().strip()
        try:
            parsed = json.loads(text)
            self.text_edit.setPlainText(json.dumps(parsed, ensure_ascii=False, indent=2))
        except Exception as e:
            QMessageBox.warning(self, "JSON 格式錯誤", f"無法解析為有效的 JSON：\n{e}")

    def _compact_json(self):
        text = self.text_edit.toPlainText().strip()
        try:
            parsed = json.loads(text)
            self.text_edit.setPlainText(json.dumps(parsed, ensure_ascii=False, separators=(",", ":")))
        except Exception as e:
            QMessageBox.warning(self, "JSON 格式錯誤", f"無法解析為有效的 JSON：\n{e}")

    def _copy_content(self):
        QApplication.clipboard().setText(self.text_edit.toPlainText())

    def _on_save(self):
        self.saved_value = self.text_edit.toPlainText()
        self.accept()


class SQLHighlighter(QSyntaxHighlighter):
    def __init__(self, document):
        super().__init__(document)
        self.rules = []

        keyword_format = QTextCharFormat()
        keyword_format.setForeground(QColor("#005CC5"))
        keyword_format.setFontWeight(QFont.Weight.Bold)
        keywords = [kw for kw in SQL_KEYWORDS if " " not in kw]
        self.rules.append(
            (re.compile(r"\b(" + "|".join(keywords) + r")\b", re.IGNORECASE), keyword_format)
        )

        number_format = QTextCharFormat()
        number_format.setForeground(QColor("#D73A49"))
        self.rules.append((re.compile(r"\b\d+(\.\d+)?\b"), number_format))

        backtick_format = QTextCharFormat()
        backtick_format.setForeground(QColor("#6F42C1"))
        self.rules.append((re.compile(r"`[^`]*`"), backtick_format))

        string_format = QTextCharFormat()
        string_format.setForeground(QColor("#22863A"))
        self.rules.append((re.compile(r"'[^']*'"), string_format))
        self.rules.append((re.compile(r'"[^"]*"'), string_format))

        comment_format = QTextCharFormat()
        comment_format.setForeground(QColor("#6A737D"))
        comment_format.setFontItalic(True)
        self.rules.append((re.compile(r"--[^\n]*"), comment_format))
        self.rules.append((re.compile(r"#[^\n]*"), comment_format))

    def highlightBlock(self, text: str):
        for pattern, fmt in self.rules:
            for match in pattern.finditer(text):
                self.setFormat(match.start(), match.end() - match.start(), fmt)


class SQLEditor(QTextEdit):
    """支援關鍵字、資料表名稱、欄位名稱（具 SQL 上下文語境判斷）自動補全的編輯器"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFont(QFont("Consolas", 11))
        self.highlighter = SQLHighlighter(self.document())
        self.setPlaceholderText(
            "在此輸入 SQL（FROM/JOIN 提示表名，WHERE/SELECT/ORDER BY 提示欄位，Ctrl+Space 手動觸發，F5 執行）..."
        )

        self._tables: List[str] = []
        self._columns_map: Dict[str, List[str]] = {}
        self._table_loader_cb = None

        self.completer_model = QStringListModel(self)
        self.completer = QCompleter(self.completer_model, self)
        self.completer.setWidget(self)
        self.completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self.completer.activated.connect(self._insert_completion)
        self._rebuild_model(SQL_KEYWORDS)

    def set_schema_context(self, tables: List[str], columns_map: Dict[str, List[str]], loader_cb=None):
        self._tables = list(tables)
        self._columns_map = dict(columns_map)
        self._table_loader_cb = loader_cb

    def _rebuild_model(self, items: List[str]):
        seen = set()
        unique_items = []
        for x in items:
            if x and x not in seen:
                seen.add(x)
                unique_items.append(x)
        self.completer_model.setStringList(unique_items)

    def _insert_completion(self, completion: str):
        if self.completer.widget() is not self:
            return
        tc = self.textCursor()
        prefix = self._text_under_cursor()
        if prefix and prefix != ".":
            tc.movePosition(QTextCursor.MoveOperation.Left, QTextCursor.MoveMode.KeepAnchor, len(prefix))
        tc.insertText(completion)
        self.setTextCursor(tc)

    def _text_under_cursor(self) -> str:
        tc = self.textCursor()
        tc.select(QTextCursor.SelectionType.WordUnderCursor)
        return tc.selectedText()

    def _dot_prefix_table(self) -> Optional[str]:
        """檢查游標前是否剛輸入 `table_name.` 或 `table_name.col_prefix`"""
        tc = self.textCursor()
        pos = tc.positionInBlock()
        block_text = tc.block().text()[:pos]
        m = re.search(r"`?([A-Za-z0-9_]+)`?\.[A-Za-z0-9_]*$", block_text)
        return m.group(1) if m else None

    def _extract_tables_and_aliases(self, full_sql: str) -> Tuple[List[str], Dict[str, str]]:
        """從當前 SQL 文字中解析 FROM / JOIN 後的表名與別名"""
        tables: List[str] = []
        aliases: Dict[str, str] = {}
        pattern = re.compile(
            r"\b(?:FROM|JOIN|UPDATE|INTO)\s+(?:`?[A-Za-z0-9_]+`?\.)?`?([A-Za-z0-9_]+)`?(?:\s+(?:AS\s+)?`?([A-Za-z0-9_]+)`?)?",
            re.IGNORECASE,
        )
        reserved = {
            "WHERE", "SET", "VALUES", "SELECT", "ON", "INNER", "LEFT", "RIGHT",
            "OUTER", "JOIN", "ORDER", "GROUP", "HAVING", "LIMIT", "UNION", "AND", "OR",
        }
        for m in pattern.finditer(full_sql):
            tbl = m.group(1)
            alias = m.group(2)
            if tbl.upper() not in reserved:
                if tbl not in tables:
                    tables.append(tbl)
                if alias and alias.upper() not in reserved:
                    aliases[alias] = tbl
        return tables, aliases

    def _get_columns_for_tables(self, table_names: List[str]) -> List[str]:
        cols: List[str] = []
        for tbl in table_names:
            tbl_cols = self._columns_map.get(tbl)
            if tbl_cols is None and self._table_loader_cb:
                tbl_cols = self._table_loader_cb(tbl)
                if tbl_cols:
                    self._columns_map[tbl] = tbl_cols
            if tbl_cols:
                cols.extend(tbl_cols)
        return cols

    def _get_context_candidates(self) -> List[str]:
        """依據游標前方的 SQL 關鍵字語境，決定要提示表名、欄位名或關鍵字"""
        tc = self.textCursor()
        text_before = self.toPlainText()[: tc.position()]
        full_sql = self.toPlainText()

        stripped_before = re.sub(r"[A-Za-z0-9_`]+$", "", text_before).rstrip()

        # 1. FROM / JOIN / INTO / UPDATE / TABLE / DESCRIBE / DESC 後面 → 只提示表名
        if re.search(r"\b(FROM|JOIN|INTO|UPDATE|TABLE|DESCRIBE|DESC)\s*$", stripped_before, re.IGNORECASE):
            return self._tables

        # 2. 解析這條 SQL 裡使用到的表
        used_tables, _ = self._extract_tables_and_aliases(full_sql)

        # 3. WHERE / AND / OR / ON / SET / ORDER BY / GROUP BY / HAVING / SELECT 後面 → 優先提示該表欄位
        if re.search(
            r"\b(WHERE|AND|OR|ON|SET|SELECT|HAVING|BY|DISTINCT)\s*$",
            stripped_before,
            re.IGNORECASE,
        ) or stripped_before.endswith(","):
            if used_tables:
                return self._get_columns_for_tables(used_tables) + SQL_KEYWORDS
            all_cols: List[str] = []
            for c_list in self._columns_map.values():
                all_cols.extend(c_list)
            return all_cols + SQL_KEYWORDS

        # 4. 其他位置 → 提示關鍵字 + 表名
        return SQL_KEYWORDS + self._tables

    def _show_popup(self, prefix: str):
        self.completer.setCompletionPrefix(prefix)
        popup = self.completer.popup()
        popup.setCurrentIndex(self.completer.completionModel().index(0, 0))
        cr = self.cursorRect()
        cr.setWidth(
            popup.sizeHintForColumn(0)
            + popup.verticalScrollBar().sizeHint().width()
            + 20
        )
        self.completer.complete(cr)

    def keyPressEvent(self, event):
        if self.completer.popup().isVisible():
            if event.key() in (
                Qt.Key.Key_Enter,
                Qt.Key.Key_Return,
                Qt.Key.Key_Escape,
                Qt.Key.Key_Tab,
                Qt.Key.Key_Backtab,
            ):
                event.ignore()
                return

        is_shortcut = (
            event.modifiers() == Qt.KeyboardModifier.ControlModifier
            and event.key() == Qt.Key.Key_Space
        )
        if not is_shortcut:
            super().keyPressEvent(event)

        ctrl_or_shift = event.modifiers() & (
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
        )
        if not is_shortcut and (ctrl_or_shift and not event.text()):
            return

        # A. 若剛輸入 `表名.` 或 `別名.`，只提示該表的欄位
        dot_name = self._dot_prefix_table()
        if dot_name:
            _, aliases = self._extract_tables_and_aliases(self.toPlainText())
            real_table = aliases.get(dot_name, dot_name)
            cols = self._get_columns_for_tables([real_table])
            if cols:
                self._rebuild_model(cols)
                prefix = self._text_under_cursor()
                if prefix == ".":
                    prefix = ""
                self._show_popup(prefix)
                return

        prefix = self._text_under_cursor()
        candidates = self._get_context_candidates()
        if not is_shortcut and len(prefix) < 2:
            self.completer.popup().hide()
            return

        self._rebuild_model(candidates)
        self._show_popup(prefix)


class HistoryDialog(QDialog):
    """查看並載入執行過的 SQL 歷史紀錄"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("SQL 執行歷史紀錄")
        self.resize(750, 480)
        self.selected_sql = None

        layout = QVBoxLayout(self)
        self.list_widget = QListWidget()
        self.items = HistoryManager.load()
        for item in self.items:
            preview = item["sql"].replace("\n", " ")[:90]
            self.list_widget.addItem(
                f"[{item['time']}] ({item['conn']}/{item['db']}) {item['elapsed']}s  |  {preview}"
            )
        self.list_widget.itemDoubleClicked.connect(self._on_use)
        layout.addWidget(self.list_widget)

        btn_layout = QHBoxLayout()
        use_btn = QPushButton("載入到目前頁籤")
        use_btn.clicked.connect(self._on_use)
        close_btn = QPushButton("關閉")
        close_btn.clicked.connect(self.reject)
        btn_layout.addStretch()
        btn_layout.addWidget(use_btn)
        btn_layout.addWidget(close_btn)
        layout.addLayout(btn_layout)

    def _on_use(self):
        row = self.list_widget.currentRow()
        if 0 <= row < len(self.items):
            self.selected_sql = self.items[row]["sql"]
            self.accept()


class QueryTab(QWidget):
    def __init__(
        self,
        main_window: "MainWindow",
        conn_config: Optional[Dict] = None,
        database: Optional[str] = None,
        initial_sql: str = "",
        script_name: Optional[str] = None,
        table_name: Optional[str] = None,
    ):
        super().__init__()
        self.main_window = main_window
        self.conn_config = conn_config
        self.database = database
        self.script_name = script_name
        self.bound_table = table_name

        self.worker: Optional[QueryWorker] = None
        self.last_columns: List[str] = []
        self.last_rows: List[Tuple] = []

        self.current_page = 1
        self.page_size = 100
        self.sort_col: Optional[str] = None
        self.sort_dir = "ASC"

        self.pending_edits: Dict[Tuple[int, int], Tuple] = {}
        self._is_populating = False
        self._has_checkbox_col = False
        self._last_sql = ""

        self._init_ui(initial_sql)
        self._sync_editor_schema()

    def _init_ui(self, initial_sql: str):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)

        top_bar = QHBoxLayout()
        top_bar.addWidget(QLabel("連線："))
        self.conn_combo = QComboBox()
        self.conn_combo.setMinimumWidth(130)
        self._load_conn_combo()
        self.conn_combo.currentIndexChanged.connect(self._on_conn_changed)
        top_bar.addWidget(self.conn_combo)

        top_bar.addWidget(QLabel("資料庫："))
        self.db_combo = QComboBox()
        self.db_combo.setMinimumWidth(130)
        self.db_combo.currentTextChanged.connect(self._on_db_changed)
        top_bar.addWidget(self.db_combo)
        self._load_db_combo()

        self.run_btn = QPushButton("▶ 執行 (F5)")
        self.run_btn.clicked.connect(self.run_query)

        self.save_btn = QPushButton("💾 儲存 SQL (Ctrl+S)")
        self.save_btn.clicked.connect(self.save_sql_to_db)

        self.commit_btn = QPushButton("✔ 提交修改 (0)")
        self.commit_btn.setEnabled(False)
        self.commit_btn.setStyleSheet("font-weight: bold; color: #22863A;")
        self.commit_btn.clicked.connect(self.commit_edits)

        self.delete_selected_btn = QPushButton("🗑 刪除選取 (0)")
        self.delete_selected_btn.setEnabled(False)
        self.delete_selected_btn.setStyleSheet("font-weight: bold; color: #D73A49;")
        self.delete_selected_btn.clicked.connect(self.delete_checked_rows)

        self.export_btn = QPushButton("匯出結果 ▾")
        self.export_btn.setEnabled(False)
        export_menu = QMenu(self)
        export_menu.addAction("匯出 CSV (.csv)", lambda: self.export_result("csv"))
        export_menu.addAction("匯出 JSON (.json)", lambda: self.export_result("json"))
        export_menu.addAction("匯出 SQL INSERT (.sql)", lambda: self.export_result("sql"))
        self.export_btn.setMenu(export_menu)

        top_bar.addStretch()
        top_bar.addWidget(self.run_btn)
        top_bar.addWidget(self.save_btn)
        top_bar.addWidget(self.commit_btn)
        top_bar.addWidget(self.delete_selected_btn)
        top_bar.addWidget(self.export_btn)
        layout.addLayout(top_bar)

        splitter = QSplitter(Qt.Orientation.Vertical)

        self.sql_editor = SQLEditor(self)
        if initial_sql:
            self.sql_editor.setPlainText(initial_sql)
        splitter.addWidget(self.sql_editor)

        result_container = QWidget()
        result_layout = QVBoxLayout(result_container)
        result_layout.setContentsMargins(0, 0, 0, 0)

        filter_bar = QHBoxLayout()
        filter_bar.addWidget(QLabel("快速篩選 (當前結果)："))
        self.filter_input = QLineEdit()
        self.filter_input.setPlaceholderText("輸入關鍵字即時篩選顯示列...")
        self.filter_input.textChanged.connect(self._apply_local_filter)
        filter_bar.addWidget(self.filter_input)
        result_layout.addLayout(filter_bar)

        self.table_widget = QTableWidget()
        self.table_widget.setAlternatingRowColors(True)
        self.table_widget.setSortingEnabled(False)
        self.table_widget.setEditTriggers(QTableWidget.EditTrigger.DoubleClicked)
        self.table_widget.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table_widget.horizontalHeader().setDefaultSectionSize(180)
        self.table_widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table_widget.customContextMenuRequested.connect(self._show_cell_context_menu)
        self.table_widget.itemChanged.connect(self._on_cell_edited)
        self.table_widget.horizontalHeader().sectionClicked.connect(self._on_header_clicked)
        result_layout.addWidget(self.table_widget)

        bottom_bar = QHBoxLayout()
        self.status_label = QLabel("就緒")
        self.status_label.setStyleSheet("color: #555;")
        bottom_bar.addWidget(self.status_label)
        bottom_bar.addStretch()

        self.prev_page_btn = QPushButton("◀ 上一頁")
        self.prev_page_btn.clicked.connect(lambda: self._change_page(-1))
        self.page_label = QLabel("第 1 頁")
        self.next_page_btn = QPushButton("下一頁 ▶")
        self.next_page_btn.clicked.connect(lambda: self._change_page(1))

        self.page_size_combo = QComboBox()
        self.page_size_combo.addItems(["50", "100", "200", "500"])
        self.page_size_combo.setCurrentText("100")
        self.page_size_combo.currentTextChanged.connect(self._on_page_size_changed)

        self.page_size_label = QLabel("每頁：")
        bottom_bar.addWidget(self.page_size_label)
        bottom_bar.addWidget(self.page_size_combo)
        bottom_bar.addWidget(self.prev_page_btn)
        bottom_bar.addWidget(self.page_label)
        bottom_bar.addWidget(self.next_page_btn)
        result_layout.addLayout(bottom_bar)

        self._update_paging_visibility()

        splitter.addWidget(result_container)
        splitter.setSizes([180, 440])
        layout.addWidget(splitter)

        run_action = QAction(self)
        run_action.setShortcuts([QKeySequence("F5"), QKeySequence("Ctrl+Return")])
        run_action.triggered.connect(self.run_query)
        self.addAction(run_action)

        save_action = QAction(self)
        save_action.setShortcut(QKeySequence("Ctrl+S"))
        save_action.triggered.connect(self.save_sql_to_db)
        self.addAction(save_action)

    def _sync_editor_schema(self):
        if not self.conn_config or not self.database:
            self.sql_editor.set_schema_context([], {}, None)
            return
        conn_id = self.conn_config.get("id", "")
        tables = self.main_window.get_cached_tables(self.conn_config, self.database)
        cols_map = self.main_window.columns_cache.get((conn_id, self.database), {})
        if self.bound_table and self.last_columns:
            cols_map = dict(cols_map)
            cols_map[self.bound_table] = self.last_columns

        def _load_cols(tbl_name: str) -> List[str]:
            return self.main_window.get_cached_columns(self.conn_config, self.database, tbl_name)

        self.sql_editor.set_schema_context(tables, cols_map, _load_cols)

    def _get_checked_row_indices(self) -> List[int]:
        if not self._has_checkbox_col:
            return []
        checked = []
        for r in range(self.table_widget.rowCount()):
            cb_item = self.table_widget.item(r, 0)
            if cb_item and cb_item.checkState() == Qt.CheckState.Checked:
                checked.append(r)
        return checked

    def _update_delete_btn(self):
        cnt = len(self._get_checked_row_indices())
        self.delete_selected_btn.setText(f"🗑 刪除選取 ({cnt})")
        self.delete_selected_btn.setEnabled(cnt > 0 and self.bound_table is not None)

    def delete_checked_rows(self):
        if not self.bound_table or not self.last_columns:
            return
        rows_to_delete = self._get_checked_row_indices()
        if not rows_to_delete:
            return

        cnt = len(rows_to_delete)
        pk_col = self.last_columns[0]
        if cnt > 10:
            if not verify_dangerous_action(
                self,
                self.conn_config,
                f"⚠️ 警告：即將從 `{self.database}`.`{self.bound_table}` 刪除 {cnt} 筆資料（已超過 10 筆上限）！",
            ):
                return
        else:
            reply = QMessageBox.warning(
                self,
                "確認刪除",
                f"確定要從 `{self.database}`.`{self.bound_table}` 刪除已勾選的 {cnt} 筆資料嗎？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return

        pk_vals = [self.last_rows[r][0] for r in rows_to_delete if r < len(self.last_rows)]
        conn = None
        try:
            conn = DBManager._new_connection(self.conn_config, database=self.database)
            with conn.cursor() as cursor:
                placeholders = ", ".join(["%s"] * len(pk_vals))
                sql = f"DELETE FROM `{self.database}`.`{self.bound_table}` WHERE `{pk_col}` IN ({placeholders})"
                cursor.execute(sql, tuple(pk_vals))
                affected = cursor.rowcount
            conn.commit()
            QMessageBox.information(self, "刪除成功", f"已成功刪除 {affected} 筆資料。")
            self.run_query()
        except Exception as e:
            if conn:
                try:
                    conn.rollback()
                except Exception:
                    pass
            QMessageBox.critical(self, "刪除失敗", str(e))
        finally:
            if conn:
                conn.close()

    def _open_cell_detail_and_save(self, r_idx: int, data_col: int):
        offset = 1 if self._has_checkbox_col else 0
        col_idx = data_col + offset
        item = self.table_widget.item(r_idx, col_idx)
        full_text = item.data(Qt.ItemDataRole.UserRole) if item else ""
        if full_text is None:
            full_text = item.text() if item else ""

        col_name = self.last_columns[data_col] if data_col < len(self.last_columns) else f"欄位 {data_col + 1}"
        can_save = self.bound_table is not None and len(self.last_columns) > 0

        dlg = CellDetailDialog(col_name, full_text, can_save=can_save, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted and can_save and dlg.saved_value is not None:
            new_val = None if dlg.saved_value == "NULL" else dlg.saved_value
            pk_col = self.last_columns[0]
            pk_val = self.last_rows[r_idx][0] if r_idx < len(self.last_rows) else None
            try:
                DBManager.update_cell(
                    self.conn_config, self.database, self.bound_table,
                    pk_col, pk_val, col_name, new_val
                )
                row_list = list(self.last_rows[r_idx])
                row_list[data_col] = new_val
                self.last_rows[r_idx] = tuple(row_list)

                # 若此格先前曾在 pending_edits 中有未提交修改，清除它
                self.pending_edits.pop((r_idx, data_col), None)
                self.commit_btn.setText(f"✔ 提交修改 ({len(self.pending_edits)})")
                self.commit_btn.setEnabled(len(self.pending_edits) > 0)

                # 更新表格顯示與 UserRole（暫時關閉 itemChanged 觸發，避免誤加入 pending_edits 或清空資料）
                self._is_populating = True
                try:
                    self._render_cell(r_idx, data_col, new_val)
                finally:
                    self._is_populating = False

                self.status_label.setText(f"已成功保存「{col_name}」的修改至資料庫")
                QMessageBox.information(self, "保存成功", f"已成功更新 `{self.bound_table}` 的「{col_name}」欄位！")
            except Exception as e:
                QMessageBox.critical(self, "保存失敗", str(e))

    def _show_cell_context_menu(self, position):
        item = self.table_widget.itemAt(position)
        if not item:
            return
        col = item.column()
        if self._has_checkbox_col and col == 0:
            return
        data_col = col - 1 if self._has_checkbox_col else col
        r_idx = item.row()
        full_text = item.data(Qt.ItemDataRole.UserRole)
        if full_text is None:
            full_text = item.text()
        col_name = self.last_columns[data_col] if data_col < len(self.last_columns) else f"欄位 {data_col + 1}"

        menu = QMenu(self)
        view_a = menu.addAction("🔍 檢視 / 編輯完整內容 (JSON 自動格式化)")
        copy_a = menu.addAction("📋 複製完整內容")
        act = menu.exec(self.table_widget.viewport().mapToGlobal(position))
        if act == view_a:
            self._open_cell_detail_and_save(r_idx, data_col)
        elif act == copy_a:
            QApplication.clipboard().setText(full_text)
            self.status_label.setText(f"已複製「{col_name}」完整內容")

    def _update_paging_visibility(self):
        visible = self.bound_table is not None
        self.page_size_label.setVisible(visible)
        self.prev_page_btn.setVisible(visible)
        self.page_label.setVisible(visible)
        self.next_page_btn.setVisible(visible)
        self.page_size_combo.setVisible(visible)
        self.delete_selected_btn.setVisible(visible)

    def _build_table_sql(self) -> str:
        sql = f"SELECT * FROM `{self.database}`.`{self.bound_table}`"
        if self.sort_col:
            sql += f" ORDER BY `{self.sort_col}` {self.sort_dir}"
        offset = (self.current_page - 1) * self.page_size
        sql += f" LIMIT {self.page_size} OFFSET {offset};"
        return sql

    def _change_page(self, delta: int):
        new_page = max(1, self.current_page + delta)
        if new_page == self.current_page:
            return
        self.current_page = new_page
        self.page_label.setText(f"第 {self.current_page} 頁")
        if self.bound_table:
            self.sql_editor.setPlainText(self._build_table_sql())
            self.run_query()

    def _on_page_size_changed(self, size_str: str):
        self.page_size = int(size_str)
        self.current_page = 1
        self.page_label.setText("第 1 頁")
        if self.bound_table:
            self.sql_editor.setPlainText(self._build_table_sql())
            self.run_query()

    def _on_header_clicked(self, logical_index: int):
        if not self.bound_table:
            return
        if self._has_checkbox_col and logical_index == 0:
            self._is_populating = True
            all_checked = (
                self.table_widget.rowCount() > 0
                and len(self._get_checked_row_indices()) == self.table_widget.rowCount()
            )
            new_state = Qt.CheckState.Unchecked if all_checked else Qt.CheckState.Checked
            for r in range(self.table_widget.rowCount()):
                cb_item = self.table_widget.item(r, 0)
                if cb_item:
                    cb_item.setCheckState(new_state)
            self._is_populating = False
            self._update_delete_btn()
            return

        data_col = logical_index - 1 if self._has_checkbox_col else logical_index
        if data_col >= len(self.last_columns):
            return
        col_name = self.last_columns[data_col]
        if self.sort_col == col_name:
            self.sort_dir = "DESC" if self.sort_dir == "ASC" else "ASC"
        else:
            self.sort_col = col_name
            self.sort_dir = "ASC"
        self.current_page = 1
        self.page_label.setText("第 1 頁")
        self.sql_editor.setPlainText(self._build_table_sql())
        self.run_query()

    def _apply_local_filter(self, keyword: str):
        kw = keyword.strip().lower()
        start_col = 1 if self._has_checkbox_col else 0
        self.table_widget.setUpdatesEnabled(False)
        for r in range(self.table_widget.rowCount()):
            if not kw:
                self.table_widget.setRowHidden(r, False)
                continue
            match = False
            for c in range(start_col, self.table_widget.columnCount()):
                item = self.table_widget.item(r, c)
                if not item:
                    continue
                full_text = item.data(Qt.ItemDataRole.UserRole)
                if full_text is None:
                    full_text = item.text()
                if kw in full_text.lower():
                    match = True
                    break
            self.table_widget.setRowHidden(r, not match)
        self.table_widget.setUpdatesEnabled(True)

    def _on_cell_edited(self, item: QTableWidgetItem):
        if self._is_populating:
            return
        row = item.row()
        col = item.column()

        if self._has_checkbox_col and col == 0:
            self._update_delete_btn()
            return

        if not self.bound_table or not self.last_columns:
            return

        data_col = col - 1 if self._has_checkbox_col else col
        pk_col = self.last_columns[0]
        pk_val = self.last_rows[row][0] if row < len(self.last_rows) else None
        target_col = self.last_columns[data_col]
        new_text = item.text()
        new_val = None if new_text == "NULL" else new_text

        self._is_populating = True
        item.setData(Qt.ItemDataRole.UserRole, new_text)
        self._is_populating = False

        self.pending_edits[(row, data_col)] = (pk_col, pk_val, target_col, new_val)
        item.setBackground(QColor("#FFF3CD"))
        self.commit_btn.setText(f"✔ 提交修改 ({len(self.pending_edits)})")
        self.commit_btn.setEnabled(True)

    def commit_edits(self):
        if not self.pending_edits or not self.bound_table:
            return
        success = 0
        try:
            for _, (pk_col, pk_val, target_col, new_val) in list(self.pending_edits.items()):
                DBManager.update_cell(
                    self.conn_config, self.database, self.bound_table,
                    pk_col, pk_val, target_col, new_val
                )
                success += 1
            self.pending_edits.clear()
            self.commit_btn.setText("✔ 提交修改 (0)")
            self.commit_btn.setEnabled(False)
            QMessageBox.information(self, "提交成功", f"已成功更新 {success} 筆欄位資料。")
            self.run_query()
        except Exception as e:
            QMessageBox.critical(self, "更新失敗", str(e))

    def _load_conn_combo(self):
        self.conn_combo.blockSignals(True)
        self.conn_combo.clear()
        self.all_conns = self.main_window.config_manager.get_connections()
        target_idx = 0
        for idx, c in enumerate(self.all_conns):
            self.conn_combo.addItem(c["name"], c)
            if self.conn_config and c["id"] == self.conn_config.get("id"):
                target_idx = idx
        if self.all_conns:
            self.conn_combo.setCurrentIndex(target_idx)
            self.conn_config = self.all_conns[target_idx]
        self.conn_combo.blockSignals(False)

    def _load_db_combo(self):
        self.db_combo.blockSignals(True)
        self.db_combo.clear()
        if self.conn_config:
            conn_id = self.conn_config.get("id")
            try:
                default_db = self.conn_config.get("database", "").strip()
                if default_db:
                    dbs = [default_db]
                elif conn_id in self.main_window.db_cache:
                    dbs = self.main_window.db_cache[conn_id]
                else:
                    dbs = DBManager.get_databases(self.conn_config)
                    self.main_window.db_cache[conn_id] = dbs

                self.db_combo.addItems(dbs)
                if self.database and self.database in dbs:
                    self.db_combo.setCurrentText(self.database)
                elif dbs:
                    self.database = dbs[0]
            except Exception:
                if self.database:
                    self.db_combo.addItem(self.database)
        self.db_combo.blockSignals(False)

    def _on_conn_changed(self, idx: int):
        if 0 <= idx < len(self.all_conns):
            self.conn_config = self.all_conns[idx]
            self.database = None
            self._load_db_combo()
            self._sync_editor_schema()

    def _on_db_changed(self, db_name: str):
        self.database = db_name
        self._sync_editor_schema()

    def save_sql_to_db(self):
        if not self.conn_config or not self.database:
            QMessageBox.warning(self, "無法儲存", "請先選擇連線與資料庫。")
            return
        sql = self.sql_editor.toPlainText()
        if not self.script_name:
            name, ok = QInputDialog.getText(
                self, "按庫儲存 SQL 腳本",
                f"將儲存到資料庫「{self.database}」：\n請輸入腳本名稱（不需填 .sql）："
            )
            if not ok or not name.strip():
                return
            self.script_name = name.strip()
            if not self.script_name.endswith(".sql"):
                self.script_name += ".sql"

        path = SavedSQLManager.save_script(self.conn_config["id"], self.database, self.script_name, sql)
        idx = self.main_window.tabs.indexOf(self)
        if idx >= 0:
            self.main_window.tabs.setTabText(idx, f"{self.script_name}")
        self.status_label.setText(f"已儲存至：{path}")
        self.main_window.refresh_saved_sql_in_tree()

    def run_query(self):
        if not self.conn_config:
            QMessageBox.warning(self, "提示", "請先新增並選擇一個資料庫連線。")
            return
        sql = self.sql_editor.textCursor().selectedText().replace("\u2029", "\n").strip()
        if not sql:
            sql = self.sql_editor.toPlainText().strip()
        if not sql:
            QMessageBox.warning(self, "提示", "請輸入要執行的 SQL 語句。")
            return

        if self.worker and self.worker.isRunning():
            return

        upper_sql = re.sub(r"^\s*(--[^\n]*\n|#[^\n]*\n)*", "", sql).strip().upper()
        if upper_sql.startswith(("DROP ", "TRUNCATE ")):
            if not verify_dangerous_action(
                self,
                self.conn_config,
                f"偵測到危險 SQL 指令：\n{sql[:120]}{'...' if len(sql) > 120 else ''}",
            ):
                return

        if upper_sql.startswith("DELETE "):
            est_rows = estimate_delete_rows(self.conn_config, self.database, sql)
            if est_rows is not None and est_rows > 10:
                if not verify_dangerous_action(
                    self,
                    self.conn_config,
                    f"⚠️ 警告：此 DELETE 語句預計將刪除 {est_rows} 筆資料（已超過 10 筆上限）！",
                ):
                    return

        self._last_sql = sql
        self.pending_edits.clear()
        self.commit_btn.setText("✔ 提交修改 (0)")
        self.commit_btn.setEnabled(False)
        self.delete_selected_btn.setText("🗑 刪除選取 (0)")
        self.delete_selected_btn.setEnabled(False)
        self.run_btn.setEnabled(False)
        self.export_btn.setEnabled(False)
        self.status_label.setText("執行中...")

        self.worker = QueryWorker(self.conn_config, self.database, sql)
        self.worker.finished_signal.connect(self._on_query_finished)
        self.worker.error_signal.connect(self._on_query_error)
        self.worker.start()

    def _on_query_finished(self, result: Dict, elapsed: float):
        self.run_btn.setEnabled(True)
        HistoryManager.add(self.conn_config["name"], self.database or "", self._last_sql, elapsed)
        if result["has_result"]:
            self.last_columns = result["columns"]
            self.last_rows = result["rows"]
            self._populate_table(self.last_columns, self.last_rows)
            self._sync_editor_schema()
            self.export_btn.setEnabled(len(self.last_rows) > 0)
            self.status_label.setText(f"查詢完成，共 {len(self.last_rows)} 筆資料（耗時 {elapsed:.3f} 秒）")
        else:
            self.table_widget.clear()
            self.table_widget.setRowCount(0)
            self.table_widget.setColumnCount(0)
            self._has_checkbox_col = False
            self.last_columns = []
            self.last_rows = []
            self.status_label.setText(f"執行成功，影響 {result['affected_rows']} 筆資料（耗時 {elapsed:.3f} 秒）")

    def _on_query_error(self, error_msg: str):
        self.run_btn.setEnabled(True)
        self.status_label.setText("執行失敗")
        QMessageBox.critical(self, "SQL 執行錯誤", error_msg)

    def _render_cell(self, r_idx: int, c_idx: int, val):
        prev_state = self._is_populating
        self._is_populating = True
        try:
            offset = 1 if self._has_checkbox_col else 0
            col_idx = c_idx + offset
            full_text = "NULL" if val is None else str(val)
            single_line = full_text.replace("\r", " ").replace("\n", " ")

            item = QTableWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, full_text)

            if len(single_line) > MAX_CELL_PREVIEW_LEN:
                item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                item.setText("")
                self.table_widget.setItem(r_idx, col_idx, item)

                container = QWidget()
                h_layout = QHBoxLayout(container)
                h_layout.setContentsMargins(4, 0, 2, 0)
                h_layout.setSpacing(2)

                lbl = QLabel(single_line[:MAX_CELL_PREVIEW_LEN])
                lbl.setToolTip("點擊右側「...」按鈕查看與編輯完整內容")
                btn = QPushButton("...")
                btn.setFixedWidth(28)
                btn.setFixedHeight(22)
                btn.setToolTip("展開並編輯完整內容 (JSON 自動格式化)")
                btn.setStyleSheet(
                    "QPushButton { background: #E1E4E8; border: 1px solid #C8CCD0; border-radius: 3px; font-weight: bold; }"
                    "QPushButton:hover { background: #D1D5DA; }"
                )
                btn.clicked.connect(lambda _, r=r_idx, c=c_idx: self._open_cell_detail_and_save(r, c))

                h_layout.addWidget(lbl, 1)
                h_layout.addWidget(btn, 0)
                self.table_widget.setCellWidget(r_idx, col_idx, container)
            else:
                self.table_widget.removeCellWidget(r_idx, col_idx)
                item.setText(single_line)
                if val is None:
                    item.setForeground(Qt.GlobalColor.gray)
                self.table_widget.setItem(r_idx, col_idx, item)
        finally:
            self._is_populating = prev_state

    def _populate_table(self, columns: List[str], rows: List[Tuple]):
        self._is_populating = True
        self._has_checkbox_col = self.bound_table is not None
        offset = 1 if self._has_checkbox_col else 0

        self.table_widget.setUpdatesEnabled(False)
        self.table_widget.clear()
        self.table_widget.setColumnCount(len(columns) + offset)
        self.table_widget.setRowCount(len(rows))
        headers = (["選取"] + columns) if self._has_checkbox_col else columns
        self.table_widget.setHorizontalHeaderLabels(headers)
        if self._has_checkbox_col:
            self.table_widget.setColumnWidth(0, 50)

        for r_idx, row in enumerate(rows):
            if self._has_checkbox_col:
                cb_item = QTableWidgetItem()
                cb_item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
                cb_item.setCheckState(Qt.CheckState.Unchecked)
                self.table_widget.setItem(r_idx, 0, cb_item)

            for c_idx, val in enumerate(row):
                self._render_cell(r_idx, c_idx, val)

        self.table_widget.setUpdatesEnabled(True)
        self._is_populating = False
        self._update_delete_btn()
        if self.filter_input.text():
            self._apply_local_filter(self.filter_input.text())

    def export_result(self, fmt: str):
        if not self.last_columns:
            return
        ext_map = {
            "csv": ("CSV Files (*.csv)", "result.csv"),
            "json": ("JSON Files (*.json)", "result.json"),
            "sql": ("SQL Files (*.sql)", "result.sql"),
        }
        filter_str, default_name = ext_map[fmt]
        path, _ = QFileDialog.getSaveFileName(self, f"匯出 {fmt.upper()}", default_name, filter_str)
        if not path:
            return
        try:
            if fmt == "csv":
                export_rows_to_csv(path, self.last_columns, self.last_rows)
            elif fmt == "json":
                export_rows_to_json(path, self.last_columns, self.last_rows)
            elif fmt == "sql":
                table_name, ok = QInputDialog.getText(
                    self, "匯出 SQL", "請輸入目標資料表名稱：", text=self.bound_table or "exported_table"
                )
                if not ok or not table_name.strip():
                    return
                export_rows_to_sql(path, table_name.strip(), self.last_columns, self.last_rows)
            QMessageBox.information(self, "匯出成功", f"已匯出至：\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "匯出失敗", str(e))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.config_manager = ConfigManager()
        self.db_cache: Dict[str, List[str]] = {}
        self.tables_cache: Dict[Tuple[str, str], List[str]] = {}
        self.columns_cache: Dict[Tuple[str, str], Dict[str, List[str]]] = {}
        self.dump_worker: Optional[DumpWorker] = None
        self.import_worker: Optional[ImportSQLWorker] = None
        self.setWindowTitle("PyMySQL Studio - 完整版")
        self.resize(1280, 780)

        self._init_toolbar()
        self._init_ui()
        self.load_connections()

    def get_cached_tables(self, config: Dict, db_name: str) -> List[str]:
        key = (config.get("id", ""), db_name)
        if key not in self.tables_cache:
            try:
                self.tables_cache[key] = DBManager.get_tables(config, db_name)
            except Exception:
                return []
        return self.tables_cache[key]

    def get_cached_columns(self, config: Dict, db_name: str, table_name: str) -> List[str]:
        db_key = (config.get("id", ""), db_name)
        if db_key not in self.columns_cache:
            self.columns_cache[db_key] = {}
        if table_name not in self.columns_cache[db_key]:
            try:
                _, rows = DBManager.get_table_structure(config, db_name, table_name)
                self.columns_cache[db_key][table_name] = [r[0] for r in rows]
            except Exception:
                return []
        return self.columns_cache[db_key][table_name]

    def _init_toolbar(self):
        toolbar = QToolBar("主工具列")
        self.addToolBar(toolbar)

        add_conn_action = QAction("➕ 新增連線", self)
        add_conn_action.triggered.connect(self.add_connection)
        toolbar.addAction(add_conn_action)

        new_sql_action = QAction("📄 新建 SQL 頁籤", self)
        new_sql_action.setShortcut(QKeySequence("Ctrl+N"))
        new_sql_action.triggered.connect(lambda: self.open_query_tab(None, None, "新建查詢"))
        toolbar.addAction(new_sql_action)

        history_action = QAction("🕒 歷史紀錄", self)
        history_action.triggered.connect(self.show_history)
        toolbar.addAction(history_action)

        refresh_action = QAction("🔄 重新整理", self)
        refresh_action.triggered.connect(self.refresh_all)
        toolbar.addAction(refresh_action)

    def _init_ui(self):
        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabel("資料庫連線與腳本")
        self.tree.setMinimumWidth(280)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.show_tree_context_menu)
        self.tree.itemExpanded.connect(self.on_item_expanded)
        self.tree.itemDoubleClicked.connect(self.on_item_double_clicked)
        splitter.addWidget(self.tree)

        self.tabs = QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.tabBar().setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tabs.tabBar().customContextMenuRequested.connect(self.show_tab_context_menu)
        splitter.addWidget(self.tabs)

        splitter.setSizes([300, 980])
        self.setCentralWidget(splitter)

    def show_tab_context_menu(self, position):
        tab_bar = self.tabs.tabBar()
        index = tab_bar.tabAt(position)
        if index < 0:
            return

        menu = QMenu(self)
        close_cur_a = menu.addAction("關閉目前選項卡")
        close_others_a = menu.addAction("關閉除目前以外的所有選項卡")
        close_others_a.setEnabled(self.tabs.count() > 1)
        menu.addSeparator()
        close_all_a = menu.addAction("關閉所有選項卡")

        action = menu.exec(tab_bar.mapToGlobal(position))
        if action == close_cur_a:
            self.close_tab(index)
        elif action == close_others_a:
            self.close_other_tabs(index)
        elif action == close_all_a:
            self.close_all_tabs()

    def close_other_tabs(self, keep_index: int):
        for i in range(self.tabs.count() - 1, -1, -1):
            if i != keep_index:
                self.close_tab(i)

    def close_all_tabs(self):
        while self.tabs.count() > 0:
            self.close_tab(0)

    def refresh_all(self):
        self.db_cache.clear()
        self.tables_cache.clear()
        self.columns_cache.clear()
        self.load_connections()

    def load_connections(self):
        self.tree.clear()
        for conn in self.config_manager.get_connections():
            item = QTreeWidgetItem(self.tree, [conn["name"]])
            item.setData(0, Qt.ItemDataRole.UserRole, {"type": "connection", "config": conn})
            item.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)

    def add_connection(self):
        dialog = ConnectionDialog(self)
        if dialog.exec():
            self.config_manager.add_connection(dialog.get_data())
            self.refresh_all()

    def edit_connection(self, conn_config: Dict):
        dialog = ConnectionDialog(self, conn_data=conn_config)
        if dialog.exec():
            self.config_manager.update_connection(conn_config["id"], dialog.get_data())
            self.db_cache.pop(conn_config["id"], None)
            self.load_connections()

    def delete_connection(self, conn_config: Dict):
        reply = QMessageBox.question(
            self,
            "確認刪除",
            f"確定要刪除連線「{conn_config['name']}」嗎？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.config_manager.delete_connection(conn_config["id"])
            self.db_cache.pop(conn_config["id"], None)
            self.load_connections()

    def show_history(self):
        dlg = HistoryDialog(self)
        if dlg.exec() and dlg.selected_sql:
            cur = self.tabs.currentWidget()
            if isinstance(cur, QueryTab):
                cur.sql_editor.setPlainText(dlg.selected_sql)
            else:
                self.open_query_tab(None, None, "歷史查詢", dlg.selected_sql)

    def dump_to_sql(self, config: Dict, db_name: str, tables: Optional[List[str]] = None, include_data: bool = True):
        default_name = f"{tables[0]}.sql" if tables and len(tables) == 1 else f"{db_name}_dump.sql"
        path, _ = QFileDialog.getSaveFileName(self, "匯出 SQL Dump", default_name, "SQL Files (*.sql)")
        if not path:
            return

        self.dump_worker = DumpWorker(config, db_name, path, tables=tables, include_data=include_data)
        self.dump_worker.progress_signal.connect(lambda msg: self.statusBar().showMessage(msg))
        self.dump_worker.finished_signal.connect(
            lambda p: (
                self.statusBar().showMessage("Dump 完成"),
                QMessageBox.information(self, "匯出成功", f"已成功匯出 SQL Dump 至：\n{p}"),
            )
        )
        self.dump_worker.error_signal.connect(
            lambda err: (
                self.statusBar().showMessage("Dump 失敗"),
                QMessageBox.critical(self, "匯出失敗", err),
            )
        )
        self.statusBar().showMessage("開始匯出 SQL Dump...")
        self.dump_worker.start()

    def import_sql_file(self, config: Dict, db_name: str, db_item: QTreeWidgetItem):
        path, _ = QFileDialog.getOpenFileName(
            self, f"導入 SQL 檔案至 `{db_name}`", "", "SQL Files (*.sql);;All Files (*)"
        )
        if not path:
            return

        reply = QMessageBox.question(
            self,
            "確認導入 SQL",
            f"確定要將以下檔案導入資料庫「{db_name}」嗎？\n\n{path}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        self.import_worker = ImportSQLWorker(config, db_name, path)
        self.import_worker.progress_signal.connect(lambda msg: self.statusBar().showMessage(msg))
        self.import_worker.finished_signal.connect(
            lambda cnt, elapsed: (
                self.statusBar().showMessage(f"導入完成：共 {cnt} 條語句（{elapsed:.2f}s）"),
                self._populate_db_node(db_item, config, db_name),
                QMessageBox.information(
                    self, "導入成功", f"已成功導入 SQL 檔案！\n共執行 {cnt} 條語句，耗時 {elapsed:.2f} 秒。"
                ),
            )
        )
        self.import_worker.error_signal.connect(
            lambda err: (
                self.statusBar().showMessage("導入失敗"),
                QMessageBox.critical(self, "導入失敗", err),
            )
        )
        self.statusBar().showMessage("開始導入 SQL 檔案...")
        self.import_worker.start()

    def _populate_db_node(self, db_item: QTreeWidgetItem, config: Dict, db_name: str):
        db_item.takeChildren()
        sql_folder = QTreeWidgetItem(db_item, ["📁 已保存 SQL"])
        sql_folder.setData(0, Qt.ItemDataRole.UserRole, {
            "type": "sql_folder", "config": config, "database": db_name
        })
        for script_file in SavedSQLManager.list_scripts(config["id"], db_name):
            s_item = QTreeWidgetItem(sql_folder, [f"📄 {script_file}"])
            s_item.setData(0, Qt.ItemDataRole.UserRole, {
                "type": "saved_sql", "config": config, "database": db_name, "filename": script_file
            })

        tbl_folder = QTreeWidgetItem(db_item, ["🗂 資料表"])
        tbl_folder.setData(0, Qt.ItemDataRole.UserRole, {
            "type": "table_folder", "config": config, "database": db_name
        })
        tables = DBManager.get_tables(config, db_name)
        self.tables_cache[(config.get("id", ""), db_name)] = tables
        for table_name in tables:
            t_item = QTreeWidgetItem(tbl_folder, [table_name])
            t_item.setData(0, Qt.ItemDataRole.UserRole, {
                "type": "table", "config": config, "database": db_name, "table": table_name
            })
        tbl_folder.setExpanded(True)
        sql_folder.setExpanded(True)

    def refresh_saved_sql_in_tree(self):
        root = self.tree.invisibleRootItem()
        for i in range(root.childCount()):
            conn_item = root.child(i)
            for j in range(conn_item.childCount()):
                db_item = conn_item.child(j)
                data = db_item.data(0, Qt.ItemDataRole.UserRole)
                if data and data.get("type") == "database" and db_item.childCount() > 0:
                    sql_folder = db_item.child(0)
                    sql_folder.takeChildren()
                    for sf in SavedSQLManager.list_scripts(data["config"]["id"], data["database"]):
                        s_item = QTreeWidgetItem(sql_folder, [f"📄 {sf}"])
                        s_item.setData(0, Qt.ItemDataRole.UserRole, {
                            "type": "saved_sql",
                            "config": data["config"],
                            "database": data["database"],
                            "filename": sf,
                        })

    def on_item_expanded(self, item: QTreeWidgetItem):
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data or item.childCount() > 0:
            return
        item_type = data["type"]
        config = data["config"]

        if item_type == "connection":
            try:
                default_db = config.get("database", "").strip()
                dbs = [default_db] if default_db else DBManager.get_databases(config)
                self.db_cache[config["id"]] = dbs
                for db_name in dbs:
                    db_item = QTreeWidgetItem(item, [db_name])
                    db_item.setData(0, Qt.ItemDataRole.UserRole, {
                        "type": "database", "config": config, "database": db_name
                    })
                    db_item.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
            except Exception as e:
                QMessageBox.critical(self, "連線失敗", str(e))

        elif item_type == "database":
            try:
                self._populate_db_node(item, config, data["database"])
            except Exception as e:
                QMessageBox.critical(self, "讀取資料庫失敗", str(e))

    def on_item_double_clicked(self, item: QTreeWidgetItem, column: int):
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        if data["type"] == "table":
            sql = f"SELECT * FROM `{data['database']}`.`{data['table']}` LIMIT 100 OFFSET 0;"
            self.open_query_tab(
                data["config"], data["database"], data["table"], sql,
                auto_run=True, table_name=data["table"]
            )
        elif data["type"] == "saved_sql":
            sql = SavedSQLManager.load_script(data["config"]["id"], data["database"], data["filename"])
            self.open_query_tab(
                data["config"], data["database"], data["filename"], sql,
                auto_run=False, script_name=data["filename"]
            )

    def _exec_ddl(self, config: Dict, db_name: Optional[str], sql: str, success_msg: str) -> bool:
        try:
            DBManager.execute_query(config, db_name, sql)
            self.statusBar().showMessage(success_msg, 4000)
            QMessageBox.information(self, "操作成功", success_msg)
            return True
        except Exception as e:
            QMessageBox.critical(self, "執行失敗", str(e))
            return False

    def show_tree_context_menu(self, position):
        item = self.tree.itemAt(position)
        if not item:
            return
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return

        menu = QMenu()
        item_type = data["type"]
        config = data["config"]

        if item_type == "connection":
            new_q = menu.addAction("新建 SQL 頁籤")
            edit_a = menu.addAction("編輯連線")
            del_a = menu.addAction("刪除連線")
            act = menu.exec(self.tree.viewport().mapToGlobal(position))
            if act == new_q:
                self.open_query_tab(config, config.get("database") or None, f"{config['name']}")
            elif act == edit_a:
                self.edit_connection(config)
            elif act == del_a:
                self.delete_connection(config)

        elif item_type == "database":
            db_name = data["database"]
            new_q = menu.addAction("在此庫新建 SQL 頁籤")
            new_tbl_a = menu.addAction("➕ 建立新資料表 (SQL 模板)")
            ref_a = menu.addAction("🔄 重新整理")
            menu.addSeparator()
            import_sql_a = menu.addAction("📥 導入 SQL 檔案 (.sql)")
            dump_all_a = menu.addAction("📦 匯出整個資料庫 (結構+資料)")
            dump_struct_a = menu.addAction("📄 匯出整個資料庫 (僅結構)")
            menu.addSeparator()
            drop_db_a = menu.addAction("🗑 刪除資料庫 (DROP DATABASE)")

            act = menu.exec(self.tree.viewport().mapToGlobal(position))
            if act == new_q:
                self.open_query_tab(config, db_name, f"{db_name} - 查詢")
            elif act == new_tbl_a:
                template = (
                    f"CREATE TABLE `{db_name}`.`new_table` (\n"
                    "  `id` INT NOT NULL AUTO_INCREMENT,\n"
                    "  `name` VARCHAR(255) DEFAULT NULL,\n"
                    "  `created_at` DATETIME DEFAULT CURRENT_TIMESTAMP,\n"
                    "  PRIMARY KEY (`id`)\n"
                    ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;\n"
                )
                self.open_query_tab(config, db_name, f"{db_name} - 新建表", template)
            elif act == ref_a:
                self._populate_db_node(item, config, db_name)
            elif act == import_sql_a:
                self.import_sql_file(config, db_name, item)
            elif act == dump_all_a:
                self.dump_to_sql(config, db_name, tables=None, include_data=True)
            elif act == dump_struct_a:
                self.dump_to_sql(config, db_name, tables=None, include_data=False)
            elif act == drop_db_a:
                if verify_dangerous_action(
                    self, config, f"確定要「刪除整個資料庫 `{db_name}`」嗎？此操作無法復原！"
                ):
                    if self._exec_ddl(config, None, f"DROP DATABASE `{db_name}`;", f"已刪除資料庫：{db_name}"):
                        self.db_cache.pop(config["id"], None)
                        self.load_connections()

        elif item_type == "saved_sql":
            open_a = menu.addAction("開啟腳本")
            del_a = menu.addAction("刪除腳本")
            act = menu.exec(self.tree.viewport().mapToGlobal(position))
            if act == open_a:
                sql = SavedSQLManager.load_script(config["id"], data["database"], data["filename"])
                self.open_query_tab(config, data["database"], data["filename"], sql, script_name=data["filename"])
            elif act == del_a:
                SavedSQLManager.delete_script(config["id"], data["database"], data["filename"])
                self.refresh_saved_sql_in_tree()

        elif item_type == "table":
            db_name, table_name = data["database"], data["table"]
            sel_a = menu.addAction("檢視資料 (分頁/排序/可編輯)")
            str_a = menu.addAction("檢視欄位結構")
            ddl_a = menu.addAction("檢視建表語法 (DDL)")
            copy_a = menu.addAction("📋 複製表名")
            menu.addSeparator()
            dump_tbl_a = menu.addAction("📦 匯出此表 (結構+資料)")
            dump_tbl_struct_a = menu.addAction("📄 匯出此表 (僅結構)")
            menu.addSeparator()
            rename_a = menu.addAction("✏️ 重新命名資料表 (RENAME)")
            trunc_a = menu.addAction("🧹 清空資料表 (TRUNCATE)")
            drop_a = menu.addAction("🗑 刪除資料表 (DROP TABLE)")

            act = menu.exec(self.tree.viewport().mapToGlobal(position))
            if act == sel_a:
                sql = f"SELECT * FROM `{db_name}`.`{table_name}` LIMIT 100 OFFSET 0;"
                self.open_query_tab(config, db_name, table_name, sql, auto_run=True, table_name=table_name)
            elif act == str_a:
                self.open_query_tab(
                    config, db_name, f"{table_name} (結構)",
                    f"SHOW FULL COLUMNS FROM `{db_name}`.`{table_name}`;", auto_run=True
                )
            elif act == ddl_a:
                try:
                    ddl = DBManager.get_create_table_sql(config, db_name, table_name)
                    self.open_query_tab(config, db_name, f"{table_name} (DDL)", ddl)
                except Exception as e:
                    QMessageBox.critical(self, "錯誤", str(e))
            elif act == copy_a:
                QApplication.clipboard().setText(table_name)
                self.statusBar().showMessage(f"已複製表名：{table_name}", 3000)
            elif act == dump_tbl_a:
                self.dump_to_sql(config, db_name, tables=[table_name], include_data=True)
            elif act == dump_tbl_struct_a:
                self.dump_to_sql(config, db_name, tables=[table_name], include_data=False)
            elif act == rename_a:
                new_name, ok = QInputDialog.getText(
                    self, "重新命名資料表", f"將 `{table_name}` 重新命名為：", text=table_name
                )
                if ok and new_name.strip() and new_name.strip() != table_name:
                    sql = f"RENAME TABLE `{db_name}`.`{table_name}` TO `{db_name}`.`{new_name.strip()}`;"
                    if self._exec_ddl(config, db_name, sql, f"已重新命名為：{new_name.strip()}"):
                        db_item = item.parent().parent()
                        self._populate_db_node(db_item, config, db_name)
            elif act == trunc_a:
                if verify_dangerous_action(
                    self, config,
                    f"確定要「清空」資料表 `{db_name}`.`{table_name}` 的所有資料嗎？(保留表結構，資料無法復原)",
                ):
                    sql = f"TRUNCATE TABLE `{db_name}`.`{table_name}`;"
                    self._exec_ddl(config, db_name, sql, f"已清空資料表：{table_name}")
            elif act == drop_a:
                if verify_dangerous_action(
                    self, config,
                    f"確定要「刪除」資料表 `{db_name}`.`{table_name}` 嗎？(表結構與所有資料都會消失，無法復原)",
                ):
                    sql = f"DROP TABLE `{db_name}`.`{table_name}`;"
                    if self._exec_ddl(config, db_name, sql, f"已刪除資料表：{table_name}"):
                        db_item = item.parent().parent()
                        self._populate_db_node(db_item, config, db_name)

    def open_query_tab(
        self,
        conn_config: Optional[Dict],
        database: Optional[str],
        title: str,
        initial_sql: str = "",
        auto_run: bool = False,
        script_name: Optional[str] = None,
        table_name: Optional[str] = None,
    ):
        tab = QueryTab(
            self, conn_config, database, initial_sql,
            script_name=script_name, table_name=table_name
        )
        idx = self.tabs.addTab(tab, title)
        self.tabs.setCurrentIndex(idx)
        if auto_run:
            tab.run_query()

    def close_tab(self, index: int):
        widget = self.tabs.widget(index)
        self.tabs.removeTab(index)
        if widget:
            widget.deleteLater()

    def closeEvent(self, event):
        DBManager.close_all()
        super().closeEvent(event)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    icon_path = resource_path("app_icon.ico")
    if os.path.exists(icon_path):
        app_icon = QIcon(icon_path)
        app.setWindowIcon(app_icon)

    window = MainWindow()
    if os.path.exists(icon_path):
        window.setWindowIcon(QIcon(icon_path))
    window.show()
    sys.exit(app.exec())