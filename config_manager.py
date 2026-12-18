import json
import os
import re
import sys
import uuid
from datetime import datetime
from typing import Dict, List

import keyring

if getattr(sys, "frozen", False):
    # 打包成 .exe 後，指向 .exe 所在的真實資料夾
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    # 直接用 python 執行時，指向程式碼所在的資料夾
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

CONFIG_FILE = os.path.join(BASE_DIR, "connections.json")
SAVED_SQL_DIR = os.path.join(BASE_DIR, "saved_sql")
HISTORY_FILE = os.path.join(BASE_DIR, "sql_history.json")
KEYRING_SERVICE = "PyMySQLStudio"


class ConfigManager:
    def __init__(self, filepath: str = CONFIG_FILE):
        self.filepath = filepath
        if not os.path.exists(self.filepath):
            self._save_all([])

    def _save_all(self, data: List[Dict]) -> None:
        with open(self.filepath, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def _load_raw(self) -> List[Dict]:
        try:
            with open(self.filepath, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, FileNotFoundError):
            return []

    def get_connections(self) -> List[Dict]:
        conns = self._load_raw()
        migrated = False

        for conn in conns:
            conn_id = conn.get("id")
            if not conn_id:
                continue

            # 若 JSON 中仍有舊的明文密碼，自動遷移至系統認證管理員並移除明文
            if "password" in conn:
                plain_pwd = conn.pop("password", "")
                if plain_pwd:
                    keyring.set_password(KEYRING_SERVICE, conn_id, plain_pwd)
                migrated = True

        if migrated:
            self._save_all(conns)

        # 從系統保險庫取回密碼放入記憶體（不寫回檔案）
        result = []
        for conn in conns:
            item = dict(conn)
            conn_id = item.get("id")
            item["password"] = keyring.get_password(KEYRING_SERVICE, conn_id) or "" if conn_id else ""
            result.append(item)
        return result

    def add_connection(self, conn_data: Dict) -> Dict:
        conns = self._load_raw()
        conn_id = str(uuid.uuid4())
        item = dict(conn_data)
        password = item.pop("password", "")
        item["id"] = conn_id

        if password:
            keyring.set_password(KEYRING_SERVICE, conn_id, password)

        conns.append(item)
        self._save_all(conns)

        item_with_pwd = dict(item)
        item_with_pwd["password"] = password
        return item_with_pwd

    def update_connection(self, conn_id: str, new_data: Dict) -> bool:
        conns = self._load_raw()
        for i, conn in enumerate(conns):
            if conn.get("id") == conn_id:
                item = dict(new_data)
                password = item.pop("password", "")
                item["id"] = conn_id

                if password:
                    keyring.set_password(KEYRING_SERVICE, conn_id, password)
                else:
                    try:
                        keyring.delete_password(KEYRING_SERVICE, conn_id)
                    except keyring.errors.PasswordDeleteError:
                        pass

                conns[i] = item
                self._save_all(conns)
                return True
        return False

    def delete_connection(self, conn_id: str) -> bool:
        conns = self._load_raw()
        new_conns = [c for c in conns if c.get("id") != conn_id]
        if len(new_conns) != len(conns):
            try:
                keyring.delete_password(KEYRING_SERVICE, conn_id)
            except keyring.errors.PasswordDeleteError:
                pass
            self._save_all(new_conns)
            return True
        return False


class SavedSQLManager:
    """依照 連線ID / 資料庫名稱 分資料夾保存 .sql 腳本"""

    @staticmethod
    def _safe_name(name: str) -> str:
        return re.sub(r'[\\/:*?"<>|]+', "_", name).strip()

    @classmethod
    def _get_db_dir(cls, conn_id: str, database: str) -> str:
        db_name = cls._safe_name(database) if database else "_default"
        path = os.path.join(SAVED_SQL_DIR, cls._safe_name(conn_id), db_name)
        os.makedirs(path, exist_ok=True)
        return path

    @classmethod
    def list_scripts(cls, conn_id: str, database: str) -> List[str]:
        folder = cls._get_db_dir(conn_id, database)
        return sorted([f for f in os.listdir(folder) if f.endswith(".sql")])

    @classmethod
    def save_script(cls, conn_id: str, database: str, filename: str, sql: str) -> str:
        if not filename.endswith(".sql"):
            filename += ".sql"
        filename = cls._safe_name(filename)
        path = os.path.join(cls._get_db_dir(conn_id, database), filename)
        with open(path, "w", encoding="utf-8") as f:
            f.write(sql)
        return path

    @classmethod
    def load_script(cls, conn_id: str, database: str, filename: str) -> str:
        path = os.path.join(cls._get_db_dir(conn_id, database), filename)
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                return f.read()
        return ""

    @classmethod
    def delete_script(cls, conn_id: str, database: str, filename: str) -> None:
        path = os.path.join(cls._get_db_dir(conn_id, database), filename)
        if os.path.exists(path):
            os.remove(path)


class HistoryManager:
    """保存最近 200 筆執行過的 SQL"""

    MAX_ITEMS = 200

    @classmethod
    def load(cls) -> List[Dict]:
        if not os.path.exists(HISTORY_FILE):
            return []
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, FileNotFoundError):
            return []

    @classmethod
    def add(cls, conn_name: str, database: str, sql: str, elapsed: float) -> None:
        items = cls.load()
        items.insert(0, {
            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "conn": conn_name,
            "db": database or "",
            "elapsed": round(elapsed, 3),
            "sql": sql.strip(),
        })
        items = items[:cls.MAX_ITEMS]
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=2)