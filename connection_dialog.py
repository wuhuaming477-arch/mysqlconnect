from typing import Dict, Optional
from PyQt6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)
from db_manager import DBManager


class ConnectionDialog(QDialog):
    def __init__(self, parent=None, conn_data: Optional[Dict] = None):
        super().__init__(parent)
        self.setWindowTitle("編輯連線" if conn_data else "新增連線")
        self.setMinimumWidth(380)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("例如：本機 MySQL")

        self.host_input = QLineEdit("127.0.0.1")

        self.port_input = QSpinBox()
        self.port_input.setRange(1, 65535)
        self.port_input.setValue(3306)

        self.user_input = QLineEdit("root")

        self.password_input = QLineEdit()
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)

        self.db_input = QLineEdit()
        self.db_input.setPlaceholderText("選填，留空則顯示所有資料庫")

        form.addRow("連線名稱：", self.name_input)
        form.addRow("主機 (Host)：", self.host_input)
        form.addRow("連接埠 (Port)：", self.port_input)
        form.addRow("使用者名稱：", self.user_input)
        form.addRow("密碼：", self.password_input)
        form.addRow("預設資料庫：", self.db_input)
        layout.addLayout(form)

        # 若為編輯模式，填入既有資料
        if conn_data:
            self.name_input.setText(conn_data.get("name", ""))
            self.host_input.setText(conn_data.get("host", "127.0.0.1"))
            self.port_input.setValue(int(conn_data.get("port", 3306)))
            self.user_input.setText(conn_data.get("user", "root"))
            self.password_input.setText(conn_data.get("password", ""))
            self.db_input.setText(conn_data.get("database", ""))

        # 按鈕列
        btn_layout = QHBoxLayout()
        self.test_btn = QPushButton("測試連線")
        self.test_btn.clicked.connect(self._on_test)

        self.save_btn = QPushButton("儲存")
        self.save_btn.clicked.connect(self._on_save)

        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.clicked.connect(self.reject)

        btn_layout.addWidget(self.test_btn)
        btn_layout.addStretch()
        btn_layout.addWidget(self.save_btn)
        btn_layout.addWidget(self.cancel_btn)
        layout.addLayout(btn_layout)

    def get_data(self) -> Dict:
        host = self.host_input.text().strip()
        name = self.name_input.text().strip() or host
        return {
            "name": name,
            "host": host,
            "port": self.port_input.value(),
            "user": self.user_input.text().strip(),
            "password": self.password_input.text(),
            "database": self.db_input.text().strip(),
        }

    def _on_test(self):
        ok, msg = DBManager.test_connection(self.get_data())
        if ok:
            QMessageBox.information(self, "測試結果", msg)
        else:
            QMessageBox.warning(self, "測試結果", msg)

    def _on_save(self):
        data = self.get_data()
        if not data["host"]:
            QMessageBox.warning(self, "欄位未填", "請輸入主機位址 (Host)。")
            return
        if not data["user"]:
            QMessageBox.warning(self, "欄位未填", "請輸入使用者名稱。")
            return
        self.accept()