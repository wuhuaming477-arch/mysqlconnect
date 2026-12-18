import threading
import pymysql
from typing import Any, Dict, List, Optional, Tuple


class DBManager:
    # 連線快取：{(host, port, user, db_key): connection}
    _connections: Dict[Tuple, pymysql.connections.Connection] = {}
    _lock = threading.Lock()

    @classmethod
    def _make_key(cls, config: Dict, database: Optional[str] = None) -> Tuple:
        db = database if database else (config.get("database") or None)
        return (
            config.get("host", "127.0.0.1"),
            int(config.get("port", 3306)),
            config.get("user", "root"),
            db or "",
        )

    @staticmethod
    def _new_connection(config: Dict, database: Optional[str] = None):
        return pymysql.connect(
            host=config.get("host", "127.0.0.1"),
            port=int(config.get("port", 3306)),
            user=config.get("user", "root"),
            password=config.get("password", ""),
            database=database if database else (config.get("database") or None),
            charset="utf8mb4",
            connect_timeout=5,
            cursorclass=pymysql.cursors.Cursor,
        )

    @classmethod
    def _get_connection(cls, config: Dict, database: Optional[str] = None):
        key = cls._make_key(config, database)
        with cls._lock:
            conn = cls._connections.get(key)
            if conn is not None:
                try:
                    # 檢查連線是否存活，若斷線則自動重連
                    conn.ping(reconnect=True)
                    return conn
                except Exception:
                    try:
                        conn.close()
                    except Exception:
                        pass
                    cls._connections.pop(key, None)

            conn = cls._new_connection(config, database)
            cls._connections[key] = conn
            return conn

    @classmethod
    def close_all(cls) -> None:
        with cls._lock:
            for conn in cls._connections.values():
                try:
                    conn.close()
                except Exception:
                    pass
            cls._connections.clear()

    @classmethod
    def test_connection(cls, config: Dict) -> Tuple[bool, str]:
        try:
            conn = cls._new_connection(config)
            try:
                with conn.cursor() as cursor:
                    cursor.execute("SELECT VERSION()")
                    version = cursor.fetchone()[0]
                return True, f"連線成功！MySQL 版本：{version}"
            finally:
                conn.close()
        except Exception as e:
            return False, f"連線失敗：{str(e)}"

    @classmethod
    def get_databases(cls, config: Dict) -> List[str]:
        conn = cls._get_connection(config)
        with conn.cursor() as cursor:
            cursor.execute("SHOW DATABASES")
            return [row[0] for row in cursor.fetchall()]

    @classmethod
    def get_tables(cls, config: Dict, database: str) -> List[str]:
        conn = cls._get_connection(config, database=database)
        with conn.cursor() as cursor:
            cursor.execute("SHOW TABLES")
            return [row[0] for row in cursor.fetchall()]

    @classmethod
    def get_table_structure(cls, config: Dict, database: str, table: str) -> Tuple[List[str], List[Tuple]]:
        conn = cls._get_connection(config, database=database)
        with conn.cursor() as cursor:
            cursor.execute(f"SHOW FULL COLUMNS FROM `{table}`")
            columns = [desc[0] for desc in cursor.description]
            rows = cursor.fetchall()
            return columns, list(rows)

    @classmethod
    def get_create_table_sql(cls, config: Dict, database: str, table: str) -> str:
        conn = cls._get_connection(config, database=database)
        with conn.cursor() as cursor:
            cursor.execute(f"SHOW CREATE TABLE `{table}`")
            row = cursor.fetchone()
            return row[1] if row and len(row) > 1 else ""

    @classmethod
    def execute_query(cls, config: Dict, database: Optional[str], sql: str) -> Dict[str, Any]:
        # 查詢可能在背景執行緒執行，使用獨立連線避免與 UI 執行緒衝突
        conn = cls._new_connection(config, database=database)
        try:
            with conn.cursor() as cursor:
                cursor.execute(sql)
                if cursor.description:
                    columns = [desc[0] for desc in cursor.description]
                    rows = cursor.fetchall()
                    return {
                        "has_result": True,
                        "columns": columns,
                        "rows": list(rows),
                        "affected_rows": len(rows),
                    }
                else:
                    conn.commit()
                    return {
                        "has_result": False,
                        "columns": [],
                        "rows": [],
                        "affected_rows": cursor.rowcount,
                    }
        finally:
            conn.close()

    @classmethod
    def update_cell(
        cls,
        config: Dict,
        database: str,
        table: str,
        pk_column: str,
        pk_value: Any,
        target_column: str,
        new_value: Any,
    ) -> int:
        conn = cls._get_connection(config, database=database)
        with conn.cursor() as cursor:
            sql = f"UPDATE `{database}`.`{table}` SET `{target_column}` = %s WHERE `{pk_column}` = %s"
            cursor.execute(sql, (new_value, pk_value))
            conn.commit()
            return cursor.rowcount