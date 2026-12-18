@echo off
chcp 65001 >nul
title PyMySQL Studio 一鍵打包工具

cd /d "%~dp0"

echo ========================================
echo   PyMySQL Studio 一鍵自動打包腳本
echo ========================================
echo.

:: 1. 檢查並啟用虛擬環境（支援 venv 或 .venv）
if exist "venv\Scripts\activate.bat" (
    echo [1/4] 正在啟用虛擬環境: venv ...
    call "venv\Scripts\activate.bat"
) else if exist ".venv\Scripts\activate.bat" (
    echo [1/4] 正在啟用虛擬環境: .venv ...
    call ".venv\Scripts\activate.bat"
) else (
    echo [提示] 找不到 venv 或 .venv，將建立新的虛擬環境 venv ...
    python -m venv venv
    if errorlevel 1 (
        echo [錯誤] 建立虛擬環境失敗，請確認已安裝 Python。
        pause
        exit /b 1
    )
    call "venv\Scripts\activate.bat"
)

:: 2. 檢查並安裝相依套件
if exist "requirements.txt" (
    echo [2/4] 正在檢查/安裝相依套件...
    python -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [錯誤] 套件安裝失敗！
        pause
        exit /b 1
    )
) else (
    echo [2/4] 找不到 requirements.txt，跳過套件安裝。
)

:: 3. 檢查 spec 檔並執行 PyInstaller 打包
echo [3/4] 開始打包 PyMySQLStudio.exe ...
if exist "PyMySQLStudio.spec" (
    pyinstaller --clean PyMySQLStudio.spec
) else (
    echo [錯誤] 找不到 PyMySQLStudio.spec，請確認檔案在同一個資料夾！
    pause
    exit /b 1
)

if errorlevel 1 (
    echo.
    echo [錯誤] 打包失敗，請查看上方錯誤訊息。
    pause
    exit /b 1
)

:: 4. 打包完成提示並開啟 dist 資料夾
echo.
echo ========================================
echo   [4/4] 打包成功！
echo   執行檔位置: %~dp0dist\PyMySQLStudio.exe
echo ========================================
echo.
explorer "%~dp0dist"
pause