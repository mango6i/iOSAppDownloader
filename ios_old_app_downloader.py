# -*- coding: utf-8 -*-
"""
iOS Old App Downloader

Tabs:
  1. Search   - iTunes Search API
  2. History  - local and Apple history sources
  3. Download - download queue and live log
  4. Packages - installed IPA management

Window frame is adapted from the desktop "IP Batch Converter" tool.
"""
import sys, os, json, time, subprocess, io, re, base64, shutil, threading, ctypes, socket, ssl, atexit, html, unicodedata
import math, zipfile, plistlib, urllib.parse, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from ctypes import windll
from engine_adapter import (ENGINE_VERSION, EngineSession, auth_result as _engine_auth_result,
                            account_country as _engine_account_country,
                            json_records as _engine_json_records, version_rows as _engine_version_rows,
                            redact_output as _engine_redact_output)

_QT_DLL_HANDLES = []
_QT_PRELOAD_HANDLES = []
if getattr(sys, "frozen", False) and os.name == "nt":
    _frozen_root = getattr(sys, "_MEIPASS", "")
    _qt_bin = os.path.join(_frozen_root, "PyQt6", "Qt6", "bin")
    if os.path.isdir(_frozen_root):
        _QT_DLL_HANDLES.append(os.add_dll_directory(_frozen_root))
    if os.path.isdir(_qt_bin):
        _QT_DLL_HANDLES.append(os.add_dll_directory(_qt_bin))
        os.environ["PATH"] = _qt_bin + os.pathsep + os.environ.get("PATH", "")
        for _qt_dll in ("Qt6Core.dll", "Qt6Gui.dll", "Qt6Widgets.dll"):
            try:
                _QT_PRELOAD_HANDLES.append(ctypes.WinDLL(os.path.join(_qt_bin, _qt_dll)))
            except Exception:
                pass

def _show_error(title, msg):
    try:
        windll.user32.MessageBoxW(0, msg, title, 0x10)
    except Exception:
        try:
            import tkinter.messagebox as mb
            mb.showerror(title, msg)
        except Exception:
            pass

try:
    from importlib import import_module
    import_module("PyQt6")
except Exception as _e:
    if getattr(sys, "frozen", False):
        _show_error(
            "启动失败",
            "程序自带的界面组件未能载入。\n\n"
            "最常见原因是杀毒软件（火绒 / 360 / 电脑管家 / Windows Defender 等）"
            "拦截了本程序的自解压过程，把运行组件隔离了。\n\n"
            "请按以下顺序处理：\n"
            "① 把本程序加入杀毒软件的白名单（信任列表），并恢复被隔离的文件；\n"
            "② 重新运行；若仍失败，把程序复制到另一个目录（如 D:\\Tools）再试；\n"
            "③ 也可以右键 → 「以管理员身份运行」。\n\n"
            "原始错误：%s" % _e)
    else:
        _show_error("依赖缺失",
                    "当前缺少 PyQt6 依赖。\n\n"
                    "你运行的是源码文件，请先安装依赖：\npip install PyQt6\n\n"
                    "如果你想要无需安装的版本，请使用打包好的 "
                    "iOSAppDownloader_v1.0.11.exe。\n\n原始错误：%s" % _e)
    sys.exit(1)

from PyQt6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
                             QLabel, QPushButton, QSystemTrayIcon, QMenu, QMessageBox,
                             QScrollArea, QFrame,
                             QProgressBar,
                             QLineEdit, QDialog, QComboBox, QListWidget, QListWidgetItem,
                             QListView, QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView,
                             QStackedWidget, QSizePolicy, QFileDialog)
from PyQt6.QtGui import (QColor, QLinearGradient,
                         QBrush, QPainter, QPainterPath, QFont, QIcon, QPixmap,
                         QPen, QDesktopServices)
from PyQt6.QtCore import (Qt, QPoint, QPointF, QRect, QTimer, pyqtSignal, QObject, QThread,
                         QUrl, QSize, QStandardPaths, QLocale)

# ─────────────────────────────────────────────
# ─────────────────────────────────────────────

# ─────────────────────────────────────────────
# ─────────────────────────────────────────────
if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(os.path.abspath(sys.argv[0]))
    _MEIPASS = getattr(sys, "_MEIPASS", None)
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))
    _MEIPASS = None

_LOCAL_DATA_ROOT = os.environ.get("LOCALAPPDATA") or os.path.join(APP_DIR, "data")
IPATOOL_SEED_ROOT = (os.path.join(_MEIPASS, "engine_seed") if _MEIPASS else
                     os.path.join(APP_DIR, "ipatool", "engine_seed"))
_ENGINE_SESSION = EngineSession(os.path.join(_LOCAL_DATA_ROOT, "iOSOldAppDownloader"),
                                IPATOOL_SEED_ROOT, _MEIPASS or "")
IPATOOL_SESSION_HOME = str(_ENGINE_SESSION.home)
IPATOOL_PROCESS_LOCK = threading.Lock()
_LOGIN_CHALLENGE_PROXY = None
_LOGIN_CHALLENGE_PROXY_LOCK = threading.Lock()
_ACTIVE_TOOL_WORKERS = set()
_AUTH_REVISION = 0
_AUTH_RESET_PENDING = threading.Event()
_DIAGNOSTIC_LOCK = threading.Lock()
_DIAGNOSTIC_PATH = os.path.join(
    _LOCAL_DATA_ROOT, "iOSOldAppDownloader", "last_runtime_error.log")
_ICON_CACHE = {}
_ICON_CACHE_LOCK = threading.Lock()
_ICON_CACHE_LIMIT = 256
_ICON_CACHE_BYTE_LIMIT = 16 * 1024 * 1024


def _diagnostic(event, detail=""):
    try:
        safe = _log_output(str(detail or ""))
        safe = re.sub(r'("(?:password|password_token)"\s*:\s*)"(?:[^"\\]|\\.)*"',
                      r'\1"***"', safe, flags=re.IGNORECASE)
        with _DIAGNOSTIC_LOCK:
            os.makedirs(os.path.dirname(_DIAGNOSTIC_PATH), exist_ok=True)
            if os.path.isfile(_DIAGNOSTIC_PATH) and os.path.getsize(_DIAGNOSTIC_PATH) > 1048576:
                os.replace(_DIAGNOSTIC_PATH, _DIAGNOSTIC_PATH + ".old")
            with open(_DIAGNOSTIC_PATH, "a", encoding="utf-8") as fh:
                fh.write("%s | %s | %s\n" %
                         (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), event, safe[:2000]))
    except Exception:
        pass


def _unhandled_exception(exc_type, exc_value, exc_traceback):
    try:
        import traceback
        detail = "".join(traceback.format_exception(exc_type, exc_value, exc_traceback))
    except Exception:
        detail = repr(exc_value)
    _diagnostic("unhandled_exception", detail)
    try:
        _show_error("软件运行错误", "程序遇到未处理的异常，已阻止闪退。\n\n%s" % str(exc_value))
    except Exception:
        pass


sys.excepthook = _unhandled_exception

def find_ipatool():
    """Use only the pinned component; a broken package cannot use a stale neighbor."""
    import hashlib
    from prepare_engine import EXE_SHA256
    if _MEIPASS:
        cands = [os.path.join(_MEIPASS, "ipatool", "majd", "ipatool.exe")]
    else:
        cands = [os.path.join(APP_DIR, "ipatool", "majd", "ipatool.exe")]
    for c in cands:
        try:
            with open(c, "rb") as source:
                if hashlib.file_digest(source, "sha256").hexdigest() == EXE_SHA256:
                    return c
        except OSError:
            continue
    return None

IPATOOL_PATH = find_ipatool()
def _default_download_dir():
    try:
        d = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation)
        if d and os.path.isdir(d):
            return d
    except Exception:
        pass
    return os.path.join(os.path.expanduser("~"), "Desktop")
# Packaged validation never enumerates or creates the user's download directory.
if "--self-test" in sys.argv:
    import tempfile as _tempfile
    _selftest_downloads = _tempfile.TemporaryDirectory(prefix="iosapp-selftest-")
    IPAS_DIR = _selftest_downloads.name
else:
    IPAS_DIR = _default_download_dir()
    os.makedirs(IPAS_DIR, exist_ok=True)

PROXY_MODE = "auto"
PROXY_CUSTOM = ""



def _ht(text):
    return html.escape(str(text or "")).replace("\n", "<br>")


def _normalize_2fa_code(value):
    normalized = unicodedata.normalize("NFKC", str(value or "").strip())
    return re.sub(r"[\s-]+", "", normalized)


# ─────────────────────────────────────────────
# 语言设置
# 修改中文/英文界面文案时，优先在下面的 TRANSLATIONS 中修改；
# 首页“请先登录”弹窗的完整内容在 startup_login_message() 中修改。
# ─────────────────────────────────────────────
LANGUAGE_MODE = "auto"  # auto: 跟随 Windows 系统语言；zh: 中文；en: English
STARTUP_REPO_URL = "https://github.com/mango6i/iOSAppDownloader"
APP_VERSION = "1.0.11"

TRANSLATIONS = {
    "zh": {
        "window_title": "iOS旧版应用下载 v%s" % APP_VERSION,
        "app_title": "iOS 旧版应用下载",
        "tray_tip": "iOS旧版应用下载",
        "show_window": "显示窗口",
        "exit": "退出",
        "not_logged": "未登录",
        "checking": "检测中...",
        "logged_in_prefix": "已登录：",
        "settings_tip": "设置 / 登录 Apple ID",
        "minimize": "最小化",
        "close": "关闭",
        "tab_search": "APP搜索",
        "tab_history": "历史版本",
        "tab_download": "下载应用",
        "tab_install": "安装包管理",
        "settings_title": "设置 / 登录 Apple ID",
        "password_label": "密码:",
        "backend_label": "登录后端:",
        "code_label": "验证码:",
        "email_placeholder": "你的 Apple ID 邮箱或手机号",
        "password_placeholder": "Apple ID 密码",
        "code_placeholder": "6 位验证码",
        "submit_code": "提交验证码",
        "login": "登录 / 重新登录",
        "logout": "注销登录",
        "logging_in": "登录中...",
        "confirm_login": "确认登录状态...",
        "download_dir": "下载目录:",
        "open": "打开",
        "change": "更改",
        "proxy": "代理:",
        "proxy_auto": "跟随系统",
        "proxy_direct": "直连（ipatool）",
        "proxy_custom": "自定义",
        "custom_proxy_placeholder": "自定义代理地址，如 http://127.0.0.1:7890",
        "network_diag": "网络诊断:",
        "start_diag": "开始诊断",
        "diagnosing": "诊断中…",
        "diag_hint": "检测当前网络能否通过 Apple 登录认证",
        "done": "完成",
        "language": "界面语言:",
        "software_version": "软件版本：v%s" % APP_VERSION,
        "language_auto": "跟随系统（自动）",
        "language_zh": "简体中文",
        "language_en": "English",
        "search_placeholder": "输入应用名称 / 关键词",
        "region_cn": "中国区",
        "region_hk": "中国香港",
        "region_mo": "中国澳门",
        "region_tw": "中国台湾",
        "region_us": "美区",
        "region_jp": "日区",
        "region_gb": "英国",
        "region_kr": "韩国",
        "region_sg": "新加坡",
        "show_label": "显示:",
        "limit_prefix": "前",
        "search": "搜索",
        "search_flow": "流程：登录 Apple ID（右上角⚙）→ 搜索应用 → 双击进入历史版本 → 双击版本号直接下载。右键可前往 App Store / 复制链接。",
        "startup_title": "请先登录",
        "startup_message": "使用前请先登录 Apple ID。<br><br>"
                          "点击右上角「⚙ 设置」→ 填写 Apple ID 和 Apple ID 密码 → 点「登录 / 重新登录」。<br>"
                          "若账号开启双重认证，会直接在设置窗口内输入 6 位验证码，不会跳转到其他窗口。<br><br>"
                          "登录成功后即可：搜索应用 → 选择历史版本 → 直接下载旧版 IPA。<br><br>",
        "open_source_notice": "本软件以开源并且免费，切勿上当受骗！！！",
        "open_source_link": "开源地址",
        "status_loading": "正在读取登录状态...",
        "status_logged": "当前状态：已登录<br>账号：",
        "status_logged_out": "当前状态：未登录<br>填写 Apple ID 和密码后点「登录 / 重新登录」，若开启双重认证，会在下方输入 6 位验证码。",
        "confirm_exit_title": "确认退出",
        "confirm_exit_message": "确定要退出程序吗？",
        "ok": "确定",
        "cancel": "取消",
        "official_versions": "官方版本列表",
        "login_free_lookup": "免登录查询",
        "select": "选择",
        "version": "版本号",
        "version_id": "版本ID",
        "size": "大小",
        "updated": "更新日期",
        "name": "名称",
        "downloaded_total": "已下载 / 总大小",
        "speed": "速度",
        "progress": "进度",
        "time_remaining": "用时 / 剩余",
        "actions": "操作",
        "account_prefix": "当前账号：",
        "fill_email_title": "提示",
        "fill_email_message": "请填写 Apple ID 邮箱或手机号。",
        "fill_password_message": "请填写 Apple ID 密码。",
        "component_error_title": "软件组件异常",
        "component_error_message": "登录组件缺失，当前程序可能不完整。\n请重新下载完整的软件。",
        "login_reading": "正在读取登录状态...",
        "login_code_status": "正在验证双重认证码...<br>请稍候。",
        "login_start_status": "正在准备安全认证并连接 Apple...<br>首次初始化可能较慢，请勿重复点击。关闭设置可取消。",
        "need_2fa_title": "需要双重认证",
        "need_2fa_message": "Apple 正在尝试向你的受信任设备发送验证码。\n如果手机没有弹出通知，请在手机上手动获取 6 位验证码，然后点“提交验证码”。",
        "twofa_status_html": "<p style='margin:0 0 4px 0'><b>🔐 需要双重认证</b></p><p style='margin:0'>请查看受信任设备上的 Apple 通知；若没有弹出，请在手机上手动获取 6 位验证码，再在下方输入。</p>",
        "login_success_title": "登录成功",
        "login_success_message": "Apple ID 登录成功，账号状态已经确认。",
        "logout_progress": "正在注销...",
        "logged_out_title": "已注销",
        "logged_out_message": "已退出登录。",
        "download_signin_title": "尚未登录",
        "download_signin_message": "下载前需要先登录 Apple ID。\n\n请点击右上角“设置”按钮，填写 Apple ID 和密码完成登录。若账号开启双重认证，会在设置窗口内输入 6 位验证码。",
        "code_invalid": "请输入完整的 6 位数字验证码。",
        "password_expired": "密码已过期，请重新输入密码后点登录。",
        "search_empty_title": "提示",
        "search_empty_message": "请输入要搜索的应用名称！",
        "region_notice_title": "区域账号提示",
        "region_notice_message": "你选择了%s。\n\n免登录查询可以继续使用；如果要加载官方版本列表或下载，请确保登录的 Apple ID 拥有该区域 App Store 账号或购买权限。\n\n没有对应区域账号时，可能无法获取版本或下载 IPA。",
        "download_queue_hint": "下载队列（任务加入后自动开始；最多同时下载 10 个）：",
        "start_all": "开始 / 继续全部",
        "clear_finished": "清理已结束",
        "waiting_download": "等待下载",
        "download_status_queued": "等待下载",
        "download_status_downloading": "下载中",
        "download_status_paused": "已暂停",
        "download_status_completed": "已完成",
        "download_status_failed": "下载失败",
        "download_status_cancelled": "已取消",
        "task_open": "打开",
        "task_resume": "继续",
        "task_retry": "重试",
        "task_pause": "暂停",
        "task_remove": "删除",
        "searching": "搜索中：%s（%s，前 %d 个）...",
        "search_results_hint": "找到 %d 个结果。双击任意应用进入「历史版本」，选择版本后即可直接下载旧版。",
        "search_failed": "搜索失败",
        "open_store": "前往 App Store",
        "copy_link": "复制链接",
        "find_versions_local": "查找版本 ID（免登录）",
        "copied_title": "已复制",
        "copied_message": "App Store 链接已复制到剪贴板。",
        "no_rating": "暂无评分",
        "price": "价格 %s",
        "free": "免费",
        "version_value": "版本 %s",
        "not_available": "暂未获取",
        "developer": "开发者 %s",
        "bundle": "包名 %s",
        "category": "分类 %s  |  ",
        "no_app_selected": "尚未选择应用。请到「APP搜索」中双击任意应用。",
        "history_mode_label": "查找版本 ID 模式:",
        "load_history": "加载历史版本",
        "select_all": "全选",
        "invert": "反选",
        "download_selected": "下载选中版本",
        "cancel_select_all": "取消全选",
        "choose_app_title": "提示",
        "choose_app_message": "请先到「APP搜索」中双击选择一个应用。",
        "current_app": "当前应用：%s  (包名 %s  |  App ID %s)",
        "history_count": "%s  共 %d 个历史版本（勾选或双击行即可下载）。",
        "history_failed": "获取历史版本失败",
        "load_failed": "获取失败",
        "fetch_on_download": "下载时获取",
        "reading_size": "读取中",
        "overall_progress": "总进度 %d%%（已完成 %d / %d）",
        "active_waiting": "正在下载 %d 个，等待 %d 个",
        "recent_complete": "最近一个下载任务已完成",
        "download_failed_hint": "有下载任务失败，请点“重试”",
        "download_closed": "下载窗口已关闭",
        "empty_queue_title": "提示",
        "empty_queue_message": "下载队列为空，请到「历史版本」勾选或双击要下载的版本。",
        "genuine_suffix": "（正版）",
        "copy_version_id": "复制版本 ID",
        "export_version_ids": "导出全部版本 ID 到剪贴板",
        "version_id_copied": "版本 ID %s 已复制。",
        "version_ids_copied": "%d 条版本 ID 已复制到剪贴板。",
        "install_header": "已下载的安装包（目录: %s）：",
        "open_folder": "打开目录",
        "delete_selected": "删除选中",
        "clear_all": "清空全部",
        "refresh": "刷新",
        "install_tip": "安装到手机（真实有效）：\n1. 手机「卸载 App」（设置→通用→iPhone 储存空间→卸载，保留数据）；\n2. 电脑用 iMazing 3.4.0 或 爱思助手「导入安装」选择上方 IPA；\n3. 装完：设置→App Store→关闭「App 更新」，避免被覆盖回新版。\n操作：双击=打开所在文件夹；可多选后点「删除选中」；右键可「在文件夹中打开 / 删除 / 复制路径」。",
        "no_downloaded_ipa": "（暂无已下载的 IPA，先到「下载应用」执行下载）",
        "open_folder_context": "在文件夹中打开",
        "copy_path": "复制路径",
        "delete": "删除",
        "path_copied": "路径已复制：\n%s",
        "confirm_delete_one": "确定删除该 IPA？\n%s",
        "delete_failed": "删除失败",
        "select_packages": "请先选中要删除的安装包（可配合 Ctrl / Shift 多选）。",
        "confirm_delete_many": "确定删除以下 %d 个安装包？\n\n%s\n\n删除后无法恢复。",
        "partial_delete_failed": "部分删除失败",
        "deleted_packages": "已删除 %d 个安装包。",
        "nothing_to_clear": "当前没有可清空的安装包。",
        "confirm_clear": "确定清空全部 %d 个安装包？\n\n目录：%s\n\n删除后无法恢复。",
        "clear_result": "已清空，其中 %d 个删除失败。",
        "cleared_packages": "已清空 %d 个安装包。",
    },
    "en": {
        "window_title": "iOS Old App Downloader v%s" % APP_VERSION,
        "app_title": "iOS Old App Downloader",
        "tray_tip": "iOS Old App Downloader",
        "show_window": "Show window",
        "exit": "Exit",
        "not_logged": "Not signed in",
        "checking": "Checking...",
        "logged_in_prefix": "Signed in: ",
        "settings_tip": "Settings / Sign in Apple ID",
        "minimize": "Minimize",
        "close": "Close",
        "tab_search": "App Search",
        "tab_history": "Version History",
        "tab_download": "Downloads",
        "tab_install": "Package Manager",
        "settings_title": "Settings / Sign in Apple ID",
        "password_label": "Password:",
        "backend_label": "Sign-in engine:",
        "code_label": "Verification code:",
        "email_placeholder": "Your Apple ID email or phone number",
        "password_placeholder": "Apple ID password",
        "code_placeholder": "6-digit code",
        "submit_code": "Submit code",
        "login": "Sign in / Sign in again",
        "logout": "Sign out",
        "logging_in": "Signing in...",
        "confirm_login": "Confirming sign-in...",
        "download_dir": "Download folder:",
        "open": "Open",
        "change": "Change",
        "proxy": "Proxy:",
        "proxy_auto": "Use system setting",
        "proxy_direct": "Direct (ipatool)",
        "proxy_custom": "Custom",
        "custom_proxy_placeholder": "Custom proxy, e.g. http://127.0.0.1:7890",
        "network_diag": "Network check:",
        "start_diag": "Run check",
        "diagnosing": "Checking...",
        "diag_hint": "Check whether this network can reach Apple sign-in services",
        "done": "Done",
        "language": "Language:",
        "software_version": "Version: v%s" % APP_VERSION,
        "language_auto": "Follow system (Auto)",
        "language_zh": "简体中文",
        "language_en": "English",
        "search_placeholder": "App name / keyword",
        "region_cn": "China Mainland",
        "region_hk": "Hong Kong",
        "region_mo": "Macau",
        "region_tw": "Taiwan",
        "region_us": "United States",
        "region_jp": "Japan",
        "region_gb": "United Kingdom",
        "region_kr": "South Korea",
        "region_sg": "Singapore",
        "show_label": "Show:",
        "limit_prefix": "First",
        "search": "Search",
        "search_flow": "Flow: sign in Apple ID (⚙ at top right) → search an app → double-click to open version history → double-click a version to download. Right-click to open the App Store page or copy its link.",
        "startup_title": "Sign in first",
        "startup_message": "Please sign in with an Apple ID before using the app.<br><br>"
                          "Click the top-right 「⚙ Settings」 button → enter your Apple ID and password → click 「Sign in / Sign in again」.<br>"
                          "If two-factor authentication is enabled, enter the 6-digit code directly in the Settings window; no other window will open.<br><br>"
                          "After signing in: search an app → choose Version History → download the old IPA.<br><br>",
        "open_source_notice": "This software is open-source and free. Beware of scams!!!",
        "open_source_link": "Open-source repository",
        "status_loading": "Reading sign-in status...",
        "status_logged": "Status: signed in<br>Account: ",
        "status_logged_out": "Status: not signed in<br>Enter your Apple ID and password, then click 「Sign in / Sign in again」. If two-factor authentication is enabled, enter the 6-digit code below.",
        "confirm_exit_title": "Confirm exit",
        "confirm_exit_message": "Are you sure you want to exit?",
        "ok": "OK",
        "cancel": "Cancel",
        "official_versions": "Official version list",
        "login_free_lookup": "Login-free lookup",
        "select": "Select",
        "version": "Version",
        "version_id": "Version ID",
        "size": "Size",
        "updated": "Updated",
        "name": "Name",
        "downloaded_total": "Downloaded / Total",
        "speed": "Speed",
        "progress": "Progress",
        "time_remaining": "Time / Remaining",
        "actions": "Actions",
        "account_prefix": "Account: ",
        "fill_email_title": "Notice",
        "fill_email_message": "Please enter your Apple ID email or phone number.",
        "fill_password_message": "Please enter your Apple ID password.",
        "component_error_title": "Component error",
        "component_error_message": "The sign-in component is missing or incomplete.\nPlease download the complete package again.",
        "login_reading": "Reading sign-in status...",
        "login_code_status": "Verifying the two-factor code...<br>Please wait.",
        "login_start_status": "Preparing secure authentication and connecting to Apple...<br>First-time setup may take longer. Close settings to cancel.",
        "need_2fa_title": "Two-factor authentication required",
        "need_2fa_message": "Apple is trying to send a code to your trusted device.\nIf no notification appears, manually get a 6-digit code on your phone, then click Submit code.",
        "twofa_status_html": "<p style='margin:0 0 4px 0'><b>🔐 Two-factor authentication required</b></p><p style='margin:0'>Check your trusted Apple device; if no notification appears, manually get a 6-digit code and enter it below.</p>",
        "login_success_title": "Sign-in successful",
        "login_success_message": "Apple ID sign-in succeeded and the account status was confirmed.",
        "logout_progress": "Signing out...",
        "logged_out_title": "Signed out",
        "logged_out_message": "You have been signed out.",
        "download_signin_title": "Not signed in",
        "download_signin_message": "You must sign in with an Apple ID before downloading.\n\nClick Settings at the top right and enter your Apple ID and password. If two-factor authentication is enabled, enter the 6-digit code in the Settings window.",
        "code_invalid": "Please enter the complete 6-digit verification code.",
        "password_expired": "The password entry has expired. Enter it again and click Sign in.",
        "search_empty_title": "Notice",
        "search_empty_message": "Please enter an app name to search.",
        "region_notice_title": "Regional account notice",
        "region_notice_message": "You selected %s.\n\nLogin-free lookup can still be used. To load the official version list or download an IPA, the signed-in Apple ID must have an App Store account or purchase permission for this region.\n\nWithout a matching regional account, versions or downloads may be unavailable.",
        "download_queue_hint": "Download queue (tasks start automatically; up to 10 at once):",
        "start_all": "Start / resume all",
        "clear_finished": "Clear finished",
        "waiting_download": "Waiting",
        "download_status_queued": "Waiting",
        "download_status_downloading": "Downloading",
        "download_status_paused": "Paused",
        "download_status_completed": "Completed",
        "download_status_failed": "Failed",
        "download_status_cancelled": "Cancelled",
        "task_open": "Open",
        "task_resume": "Resume",
        "task_retry": "Retry",
        "task_pause": "Pause",
        "task_remove": "Remove",
        "searching": "Searching: %s (%s, first %d items)...",
        "search_results_hint": "Found %d result(s). Double-click an app to open Version History and download an older version.",
        "search_failed": "Search failed",
        "open_store": "Open App Store",
        "copy_link": "Copy link",
        "find_versions_local": "Find version IDs (login-free)",
        "copied_title": "Copied",
        "copied_message": "The App Store link was copied to the clipboard.",
        "no_rating": "No rating",
        "price": "Price %s",
        "free": "Free",
        "version_value": "Version %s",
        "not_available": "Not available",
        "developer": "Developer %s",
        "bundle": "Bundle %s",
        "category": "Category %s  |  ",
        "no_app_selected": "No app selected. Double-click an app in App Search first.",
        "history_mode_label": "Version ID source:",
        "load_history": "Load version history",
        "select_all": "Select all",
        "invert": "Invert",
        "download_selected": "Download selected",
        "cancel_select_all": "Clear selection",
        "choose_app_title": "Notice",
        "choose_app_message": "Please select an app by double-clicking it in App Search first.",
        "current_app": "Current app: %s  (Bundle %s  |  App ID %s)",
        "history_count": "%s  %d historical version(s) (check or double-click a row to download).",
        "history_failed": "Failed to get version history",
        "load_failed": "Load failed",
        "fetch_on_download": "Fetch on download",
        "reading_size": "Reading",
        "overall_progress": "Overall %d%% (%d / %d completed)",
        "active_waiting": "Downloading %d, waiting %d",
        "recent_complete": "The most recent download task completed",
        "download_failed_hint": "A download failed. Click Retry to try again.",
        "download_closed": "Download window closed",
        "empty_queue_title": "Notice",
        "empty_queue_message": "The download queue is empty. Select or double-click a version in Version History first.",
        "genuine_suffix": " (App Store)",
        "copy_version_id": "Copy version ID",
        "export_version_ids": "Export all version IDs to clipboard",
        "version_id_copied": "Version ID %s was copied.",
        "version_ids_copied": "%d version ID(s) were copied to the clipboard.",
        "install_header": "Downloaded packages (folder: %s):",
        "open_folder": "Open folder",
        "delete_selected": "Delete selected",
        "clear_all": "Clear all",
        "refresh": "Refresh",
        "install_tip": "Install on an iPhone:\n1. Offload the app on the phone (Settings → General → iPhone Storage → Offload App) to keep its data.\n2. On the computer, use iMazing 3.4.0 or another IPA installer to import the IPA above.\n3. After installation, turn off App Updates in Settings → App Store to avoid an automatic upgrade.\nDouble-click an item to open its folder; use multi-select and Delete selected; right-click for folder, delete, or copy-path actions.",
        "no_downloaded_ipa": "(No downloaded IPA yet. Start a download from Downloads.)",
        "open_folder_context": "Open containing folder",
        "copy_path": "Copy path",
        "delete": "Delete",
        "path_copied": "Path copied:\n%s",
        "confirm_delete_one": "Delete this IPA?\n%s",
        "delete_failed": "Delete failed",
        "select_packages": "Select at least one package first (Ctrl / Shift can select multiple).",
        "confirm_delete_many": "Delete these %d packages?\n\n%s\n\nThis cannot be undone.",
        "partial_delete_failed": "Some deletions failed",
        "deleted_packages": "%d package(s) deleted.",
        "nothing_to_clear": "There are no packages to clear.",
        "confirm_clear": "Clear all %d packages?\n\nFolder: %s\n\nThis cannot be undone.",
        "clear_result": "Cleared; %d package(s) could not be deleted.",
        "cleared_packages": "%d package(s) cleared.",
    },
}


def detect_system_language():
    """Use the Windows/Qt system locale to choose Chinese or English."""
    try:
        locale_name = (QLocale.system().name() or "").lower()
        if locale_name.startswith("zh") or QLocale.system().language() == QLocale.Language.Chinese:
            return "zh"
    except Exception:
        pass
    return "en"


def current_language():
    return LANGUAGE_MODE if LANGUAGE_MODE in ("zh", "en") else detect_system_language()


def tr(key):
    lang = current_language()
    return TRANSLATIONS.get(lang, TRANSLATIONS["zh"]).get(key, key)


def localized(zh, en):
    """Return a short runtime message in the currently selected language."""
    return en if current_language() == "en" else zh


def region_name(code):
    code = str(code or "cn").lower()
    key = "region_" + code
    value = tr(key)
    return code.upper() if value == key else value


def limit_name(number):
    return "%s %d %s" % (tr("limit_prefix"), number, "items" if current_language() == "en" else "个")


def startup_login_message():
    """Homepage sign-in dialog text; edit the two language entries above to change it."""
    return (tr("startup_message")
            + "<span style='font-size:16px;color:#d00000;font-weight:700;'>"
            + tr("open_source_notice") + "</span><br>"
            + "<a href='%s' style='font-size:16px;color:#1677ff;'>%s</a>"
            % (STARTUP_REPO_URL, tr("open_source_link")))

# ─────────────────────────────────────────────
# ─────────────────────────────────────────────
BG_MODE = "dual"
BG_DIRECTION = "diagonal"
BG_EFFECTIVE_DIR = "diagonal"
BG_RANDOM_PARAMS = {}
BG_COLORS = [QColor(255,209,220), QColor(180,210,255), QColor(200,245,230), QColor(255,240,200)]
WINDOW_WIDTH = 1000
WINDOW_HEIGHT = 720

COMBO_STYLE = (
    "QComboBox{background:rgba(255,255,255,80);border:1px solid rgba(255,255,255,130);"
    "border-radius:8px;padding:6px 10px;font-size:13px;color:#222;min-width:90px;}"
    "QComboBox:hover{background:rgba(255,255,255,120);}"
    "QComboBox::drop-down{border:none;width:24px;background:transparent;}"
    "QComboBox::down-arrow{image:none;border:none;width:0px;height:0px;}"
    "QComboBox QAbstractItemView{background:#ffffff;border:none;border-radius:8px;"
    "padding:4px;outline:none;}"
    "QComboBox QAbstractItemView::item{min-height:28px;padding:6px 10px;"
    "border-radius:6px;color:#222;background:#ffffff;}"
    "QComboBox QAbstractItemView::item:selected{background:rgba(0,122,255,170);color:#fff;}"
    "QComboBox QAbstractItemView::item:hover{background:rgba(0,122,255,90);color:#222;}"
)


class ChevronComboBox(QComboBox):
    """A font-independent open chevron, not the QSS zero-size border block."""
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = QColor(65, 65, 65, 210 if self.isEnabled() else 90)
        pen = QPen(color, 1.8, Qt.PenStyle.SolidLine,
                   Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        center_x, center_y = self.width() - 16, self.height() / 2
        path = QPainterPath(QPointF(center_x - 4.5, center_y - 2))
        path.lineTo(center_x, center_y + 2.5)
        path.lineTo(center_x + 4.5, center_y - 2)
        painter.drawPath(path)


def style_combo_clean(combo):
    combo.setStyleSheet(COMBO_STYLE)
    combo.setView(QListView())
    combo.setMaxVisibleItems(10)
    combo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    view = combo.view()
    if view:
        view.setStyleSheet("QListView{background:#ffffff;border:none;outline:none;padding:4px;}")
        view.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        w = view.window()
        if w:
            w.setWindowFlags(Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint |
                             Qt.WindowType.NoDropShadowWindowHint)
            w.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

APPLE_ID_SAVE = ""
COUNTRY_SAVE = "cn"

# ─────────────────────────────────────────────
# ─────────────────────────────────────────────
def get_stops_for_mode(mode, colors):
    if mode == "single":
        return [colors[0]] if colors else [QColor(240, 240, 240)]
    elif mode == "dual":
        c0 = colors[0] if colors else QColor(240, 240, 240)
        c1 = colors[1] if len(colors) > 1 else c0
        return [c0, c1]
    else:
        c0 = colors[0] if len(colors) > 0 else QColor(255, 255, 255)
        c1 = colors[1] if len(colors) > 1 else c0
        c2 = colors[2] if len(colors) > 2 else c0
        c3 = colors[3] if len(colors) > 3 else c1
        return [c0, c1, c2, c3]

def apply_gradient_stops(gradient, mode, colors):
    stops = get_stops_for_mode(mode, colors)
    if mode == "single":
        gradient.setColorAt(0.0, stops[0])
    elif mode == "dual":
        gradient.setColorAt(0.0, stops[0]); gradient.setColorAt(1.0, stops[1])
    else:
        gradient.setColorAt(0.0, stops[0]); gradient.setColorAt(0.33, stops[1])
        gradient.setColorAt(0.66, stops[2]); gradient.setColorAt(1.0, stops[3])

def paint_background(painter, x, y, w, h, mode, colors, direction, params=None):
    if not colors:
        painter.fillRect(x, y, w, h, QBrush(QColor(240, 240, 240))); return
    if mode == "single":
        painter.fillRect(x, y, w, h, QBrush(colors[0])); return
    if direction == "diagonal":
        g = QLinearGradient(x, y, x + w, y + h); apply_gradient_stops(g, mode, colors)
        painter.fillRect(x, y, w, h, QBrush(g))
    elif direction == "reverse":
        g = QLinearGradient(x + w, y + h, x, y); apply_gradient_stops(g, mode, colors)
        painter.fillRect(x, y, w, h, QBrush(g))
    else:
        g = QLinearGradient(x, y, x + w, y + h); apply_gradient_stops(g, mode, colors)
        painter.fillRect(x, y, w, h, QBrush(g))

# ─────────────────────────────────────────────
# ─────────────────────────────────────────────
def _icon_file_candidates():
    paths = []
    if _MEIPASS:
        paths.append(os.path.join(_MEIPASS, "appstore.ico"))
    paths.append(os.path.join(APP_DIR, "appstore.ico"))
    paths.append(os.path.join(APP_DIR, "appstore.png"))
    return paths


def generate_app_icon(size=256):
    for path in _icon_file_candidates():
        try:
            if not os.path.isfile(path):
                continue
            icon = QIcon(path)
            if not icon.isNull():
                return icon
        except Exception:
            continue
    try:
        from PIL import Image, ImageDraw, ImageFont
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        try:
            font = ImageFont.truetype("seguiemj.ttf", int(size * 0.78))
        except Exception:
            font = ImageFont.load_default()
        emoji = "\U0001F4E5"
        bbox = draw.textbbox((0, 0), emoji, font=font)
        tw = bbox[2] - bbox[0]; th = bbox[3] - bbox[1]
        x = (size - tw) / 2 - bbox[0]; y = (size - th) / 2 - bbox[1]
        draw.text((x, y), emoji, font=font, embedded_color=True)
        buf = io.BytesIO(); img.save(buf, format="PNG"); buf.seek(0)
        pm = QPixmap(); pm.loadFromData(buf.read()); pm.setDevicePixelRatio(1.0)
        return QIcon(pm)
    except Exception:
        pm = QPixmap(64, 64); pm.fill(QColor(80, 120, 255))
        return QIcon(pm)

_app_icon_cache = None
def get_app_icon():
    global _app_icon_cache
    if _app_icon_cache is None:
        _app_icon_cache = generate_app_icon()
    return _app_icon_cache

# ─────────────────────────────────────────────
# ─────────────────────────────────────────────
class CustomToolTip(QWidget):
    def __init__(self, text, parent=None):
        super().__init__(parent, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedHeight(24)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        lbl = QLabel(text)
        lbl.setStyleSheet("QLabel{color:#000;font-size:12px;background:transparent;}")
        layout.addWidget(lbl)
        self.opacity = 0.0
        self.setWindowOpacity(self.opacity)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._fade_in)
        self._timer.start(10)

    def _fade_in(self):
        self.opacity += 0.1
        if self.opacity >= 1.0:
            self.opacity = 1.0
            self._timer.stop()
        self.setWindowOpacity(self.opacity)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(255, 255, 200, 220)))
        p.drawRoundedRect(self.rect(), 6, 6)


class ControlButton(QPushButton):
    def __init__(self, icon_text, tooltip_text, parent=None):
        super().__init__(icon_text, parent)
        self._tip_text = tooltip_text
        self._tip = None
        self.setFixedSize(40, 40)
        self.setStyleSheet("""
            QPushButton{background-color:rgba(255,255,255,51);color:rgba(0,0,0,179);
                       border-radius:20px;border:1px solid rgba(255,255,255,77);font-size:18px;font-weight:bold;}
            QPushButton:hover{background-color:rgba(255,255,255,77);}
        """)
        self.setMouseTracking(True)

    def enterEvent(self, event):
        if not self._tip:
            self._tip = CustomToolTip(self._tip_text)
            self._tip.adjustSize()
            rect = self.rect()
            global_pos = self.mapToGlobal(rect.center())
            self._tip.move(global_pos.x() - self._tip.width() // 2,
                          global_pos.y() + rect.height() // 2 + 6)
            self._tip.show()
        return super().enterEvent(event)

    def leaveEvent(self, event):
        if self._tip:
            self._tip.hide()
            self._tip.deleteLater()
            self._tip = None
        return super().leaveEvent(event)


class GradientFrame(QWidget):
    """"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet("background:transparent;border:none;")
        self.setMouseTracking(True)
        self._resize_active = False
        self._dragging = False
        self._drag_start = QPoint()
        self._last_cursor_edge = None

    def _get_main_window(self):
        w = self.window()
        return w if isinstance(w, TransparentMacWindow) else None

    def mousePressEvent(self, event):
        main = self._get_main_window()
        if main and event.button() == Qt.MouseButton.LeftButton:
            pos = self.mapTo(main, event.position().toPoint())
            edge = main._detect_edge(pos)
            if edge:
                self._resize_active = True
                main._resizing = True
                main._resize_edge = edge
                main._resize_start_pos = event.globalPosition().toPoint()
                main._resize_start_geom = main.geometry()
            else:
                self._dragging = True
                self._drag_start = event.globalPosition().toPoint()

    def mouseMoveEvent(self, event):
        main = self._get_main_window()
        if not main:
            return
        if self._resize_active and main._resizing:
            main._do_resize(event.globalPosition().toPoint())
        elif self._dragging:
            delta = event.globalPosition().toPoint() - self._drag_start
            main.move(main.pos() + delta)
            self._drag_start = event.globalPosition().toPoint()
        else:
            pos = self.mapTo(main, event.position().toPoint())
            m = main.RESIZE_MARGIN
            if pos.x() < m or pos.x() > main.width() - m or pos.y() < m or pos.y() > main.height() - m:
                edge = main._detect_edge(pos)
                if edge != self._last_cursor_edge:
                    self._last_cursor_edge = edge
                    main._apply_edge_cursor(edge)
            elif self._last_cursor_edge is not None:
                self._last_cursor_edge = None
                main.unsetCursor()

    def mouseReleaseEvent(self, event):
        main = self._get_main_window()
        if main and event.button() == Qt.MouseButton.LeftButton:
            if self._resize_active:
                self._resize_active = False
                main._resizing = False
                main._resize_edge = None
            self._dragging = False

    def leaveEvent(self, event):
        main = self._get_main_window()
        if main and not self._resize_active and not self._dragging:
            main.unsetCursor()
            self._last_cursor_edge = None

    def paintEvent(self, event):
        try:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            painter.eraseRect(self.rect())
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            path = QPainterPath()
            r = self.rect()
            path.addRoundedRect(r.x(), r.y(), r.width(), r.height(), 30, 30)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setClipPath(path)
            paint_background(painter, r.x(), r.y(), r.width(), r.height(),
                             BG_MODE, BG_COLORS, BG_EFFECTIVE_DIR, BG_RANDOM_PARAMS)
            painter.setClipping(False)
        except Exception:
            pass

class MacStyleMessageBox(QDialog):
    """"""
    MAX_HEIGHT = 620
    MAX_WIDTH = 520

    def __init__(self, parent=None, title="提示", message="", icon_type="info", buttons=None,
                 rich_message=False):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedWidth(self.MAX_WIDTH)
        self._dragging = False
        self._drag_start = QPoint()
        self.title = title
        self.message = message
        self.icon_type = icon_type
        self.btn_labels = buttons or [tr("ok")]
        self.rich_message = bool(rich_message)
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        header = QHBoxLayout()
        icons = {"info": "\u2139\uFE0F", "success": "\u2705", "warning": "\u26A0\uFE0F", "question": "\u2753"}
        icon_lbl = QLabel(icons.get(self.icon_type, "\u2139\uFE0F"))
        icon_lbl.setStyleSheet("QLabel{font-size:32px;background:transparent;}")
        title_lbl = QLabel(self.title)
        title_lbl.setStyleSheet("QLabel{font-size:18px;font-weight:bold;color:#333;background:transparent;}")
        header.addWidget(icon_lbl)
        header.addWidget(title_lbl)
        header.addStretch()
        layout.addLayout(header)
        msg = QLabel(self.message)
        msg.setWordWrap(True)
        msg.setStyleSheet("QLabel{color:#555;font-size:13px;background:transparent;padding:4px 0;}")
        if self.rich_message:
            msg.setTextFormat(Qt.TextFormat.RichText)
            msg.setOpenExternalLinks(True)
            msg.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse)
        else:
            msg.setTextFormat(Qt.TextFormat.PlainText)
        msg.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        msg.ensurePolished()  # Apply the final QSS font before measuring text.
        # Rich-text links and mixed-size spans need the styled font's height,
        # not the unpolished QLabel metrics (which clipped the last link).
        text_height = max(26, msg.heightForWidth(self.MAX_WIDTH - 48) + 12)
        self.message_label = msg
        msg.setMinimumHeight(text_height)
        total_height = max(240, text_height + 160)
        self._scroll_host = None
        if total_height > self.MAX_HEIGHT:
            holder = QScrollArea()
            holder.setWidgetResizable(True)
            holder.setFrameShape(QFrame.Shape.NoFrame)
            holder.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            holder.setStyleSheet(
                "QScrollArea{background:transparent;border:none;}"
                "QScrollArea > QWidget > QWidget{background:transparent;}")
            holder.setWidget(msg)
            layout.addWidget(holder, 1)
            self._scroll_host = holder
        else:
            layout.addWidget(msg)
            layout.addStretch()
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()
        btn_style = "QPushButton{background:rgba(80,80,80,200);color:#fff;border-radius:8px;font-size:14px;font-weight:600;}"
        btn_style += "QPushButton:hover{background:rgba(40,40,40,220);}"
        cancel_style = "QPushButton{background:rgba(200,200,200,200);color:#333;border-radius:8px;font-size:14px;}"
        cancel_style += "QPushButton:hover{background:rgba(170,170,170,220);}"
        for label in self.btn_labels:
            btn = QPushButton(label)
            btn.setFixedSize(90, 34)
            if label in ("取消", "否", "Cancel", "No"):
                btn.setStyleSheet(cancel_style)
                btn.clicked.connect(self.reject)
            else:
                btn.setStyleSheet(btn_style)
                btn.clicked.connect(self.accept)
            btn_layout.addWidget(btn)
        layout.addLayout(btn_layout)
        self.setFixedHeight(min(self.MAX_HEIGHT, total_height))
        center_window(self)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._drag_start = event.globalPosition().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging:
            delta = event.globalPosition().toPoint() - self._drag_start
            self.move(self.pos() + delta)
            self._drag_start = event.globalPosition().toPoint()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        r = self.rect()
        path.addRoundedRect(r.x() + 1, r.y() + 1, r.width() - 2, r.height() - 2, 15, 15)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(QColor(255, 255, 255, 255)))
        painter.drawPath(path)
        border_path = QPainterPath()
        border_path.addRoundedRect(r.x() + 1, r.y() + 1, r.width() - 2, r.height() - 2, 15, 15)
        painter.setPen(QPen(QColor(0, 0, 0, 30), 0.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(border_path)
        super().paintEvent(event)


FIELD_LABEL_WIDTH = 96

INPUT_STYLE = (
    "QLineEdit{background:rgba(255,255,255,215);"
    "border:1.5px solid rgba(60,60,60,110);"
    "border-radius:10px;padding:8px 12px;font-size:13px;color:#222;"
    "selection-background-color:rgba(0,122,255,180);}"
    "QLineEdit:hover{border:1.5px solid rgba(40,40,40,160);}"
    "QLineEdit:focus{border:1.5px solid rgba(0,122,255,225);"
    "background:rgba(255,255,255,240);}"
)


def center_window(win):
    parent = win.parent()
    if parent is not None:
        try:
            g = parent.frameGeometry()
            win.move(g.center().x() - win.width() // 2, g.center().y() - win.height() // 2)
            return
        except Exception:
            pass
    try:
        scr = QApplication.primaryScreen()
    except Exception:
        scr = None
    if scr:
        g = scr.availableGeometry()
        win.move(g.center().x() - win.width() // 2, g.center().y() - win.height() // 2)


def make_field_label(text):
    lbl = QLabel(text)
    lbl.setProperty("formField", True)
    lbl.setWordWrap(False)
    lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    lbl.setStyleSheet("QLabel{font-size:13px;color:#444;background:transparent;}")
    lbl.ensurePolished()
    lbl.setFixedWidth(max(FIELD_LABEL_WIDTH, lbl.fontMetrics().horizontalAdvance(text) + 4))
    return lbl


class SettingsDialog(QDialog):
    """"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        # The 2FA status card and code row are shown dynamically. Keep enough
        # vertical room for the rich text so it cannot be clipped.
        self.setMinimumSize(580, 600)
        self.resize(580, 600)
        self._dragging = False
        self._drag_start = QPoint()
        self._threads = []
        self._login_busy = False
        self._logout_busy = False
        self._closing = False
        self._pending_pwd = ""
        self._pending_email = ""
        self._login_phase = "idle"
        self._login_attempt = 0
        self._cancel_workers = set()
        self._cancel_cleanup_started = False
        self._login_started_at = None
        self._login_clock = QTimer(self)
        self._login_clock.setInterval(1000)
        self._login_clock.timeout.connect(self._update_login_elapsed)
        self._i18n_widgets = []
        self._i18n_placeholders = []
        self._language_refreshing = False
        try:
            self.setWindowIcon(get_app_icon())
        except Exception:
            pass
        self._setup_ui()
        self._refresh_status()

    def _i18n_text(self, widget, key):
        self._i18n_widgets.append((widget, key))
        widget.setText(tr(key))
        return widget

    def _i18n_placeholder(self, widget, key):
        self._i18n_placeholders.append((widget, key))
        widget.setPlaceholderText(tr(key))
        return widget

    def _field_label(self, key):
        return self._i18n_text(make_field_label(tr(key)), key)

    def _retranslate_ui(self):
        for widget, key in self._i18n_widgets:
            try:
                widget.setText(tr(key))
                if widget.property("formField"):
                    widget.ensurePolished()
                    widget.setFixedWidth(max(FIELD_LABEL_WIDTH,
                        widget.fontMetrics().horizontalAdvance(widget.text()) + 4))
            except Exception:
                pass
        for widget, key in self._i18n_placeholders:
            try:
                widget.setPlaceholderText(tr(key))
            except Exception:
                pass
        if hasattr(self, "proxy_mode_combo"):
            current = self.proxy_mode_combo.currentData()
            self.proxy_mode_combo.blockSignals(True)
            self.proxy_mode_combo.clear()
            self.proxy_mode_combo.addItem(tr("proxy_auto"), "auto")
            self.proxy_mode_combo.addItem(tr("proxy_direct"), "direct")
            self.proxy_mode_combo.addItem(tr("proxy_custom"), "custom")
            self.proxy_mode_combo.setCurrentIndex({"auto": 0, "direct": 1, "custom": 2}.get(current, 0))
            self.proxy_mode_combo.blockSignals(False)
        if hasattr(self, "language_combo"):
            current = self.language_combo.currentData() or LANGUAGE_MODE
            self.language_combo.blockSignals(True)
            self.language_combo.clear()
            self.language_combo.addItem(tr("language_auto"), "auto")
            self.language_combo.addItem(tr("language_zh"), "zh")
            self.language_combo.addItem(tr("language_en"), "en")
            idx = self.language_combo.findData(current)
            self.language_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self.language_combo.blockSignals(False)
        self._sync_auth_controls()

    def _on_language_changed(self, index):
        global LANGUAGE_MODE
        if self._language_refreshing or index < 0:
            return
        LANGUAGE_MODE = self.language_combo.itemData(index) or "auto"
        self._language_refreshing = True
        try:
            self._retranslate_ui()
        finally:
            self._language_refreshing = False
        parent = self.parent()
        if parent is not None and hasattr(parent, "_apply_language"):
            parent._apply_language()
        if self._login_phase == "idle":
            self._refresh_status()

    def _run_tool_async(self, args, callback, timeout=60, proxy=None, cleanup=False):
        w = AuthCleanupWorker() if cleanup else ToolWorker(args, timeout, proxy=proxy)
        revision = _AUTH_REVISION
        attempt = self._login_attempt
        if list(args[:2]) == ["auth", "login"]:
            w.progress.connect(lambda line: self._on_login_progress(line)
                               if attempt == self._login_attempt else None)
        self._threads.append(w)
        _ACTIVE_TOOL_WORKERS.add(w)

        def _slot(rc, out):
            if (self._closing or attempt != self._login_attempt or
                    (list(args[:2]) == ["auth", "info"] and revision != _AUTH_REVISION)):
                return
            try:
                callback(rc, out)
            except Exception as exc:
                _diagnostic("settings_callback_exception", repr(exc))
                try:
                    self._login_busy = False
                    self._login_phase = "idle"
                    self._pending_pwd = ""
                    self._sync_auth_controls()
                    self.login_btn.setEnabled(True)
                    self.login_btn.setText(tr("login"))
                    self.status_card.setText(localized(
                        "登录处理发生异常，已阻止程序退出。<br>%s",
                        "Sign-in error; the app remained open.<br>%s") % _ht(exc))
                    MacStyleMessageBox(self, title=localized("登录处理异常", "Sign-in error"),
                                       message=(localized("已阻止软件闪退。\n\n%s",
                                                          "The app remained open.\n\n%s") % str(exc)),
                                       icon_type="warning").exec()
                except Exception:
                    pass

        def _finished():
            if w in self._threads:
                self._threads.remove(w)
            _ACTIVE_TOOL_WORKERS.discard(w)
            self._cancel_workers.discard(w)
            if self._login_phase == "cancelling" and not self._cancel_workers:
                self._start_cancel_cleanup()
            w.deleteLater()

        w.done.connect(_slot)
        w.finished.connect(_finished)
        w.start()
        return w

    def _on_login_progress(self, output):
        if self._closing or self._login_phase not in ("verifying_password", "verifying_code"):
            return
        records = [r for r in _json_records(output) if isinstance(r, dict)]
        messages = [str(r.get("message", "")).strip() for r in records]
        detail = next((m for m in reversed(messages) if m), "")
        if detail:
            if detail.lower().startswith("preparing authentication"):
                detail = localized("正在准备安全认证，首次登录可能需要几分钟。",
                                   "Preparing secure authentication; first login may take a few minutes.")
            elif current_language() == "zh" and detail.isascii():
                detail = "正在处理 Apple 的认证请求，请稍候。"
            self.status_card.setText(localized(
                "正在连接 Apple…<br>%s<br>关闭设置可取消。",
                "Connecting to Apple…<br>%s<br>Close settings to cancel.") % _ht(detail[-600:]))

    def _sync_auth_controls(self):
        waiting = self._login_phase == "waiting_code"
        busy = self._login_busy or self._logout_busy
        self.email_edit.setReadOnly(busy or waiting)
        self.pwd_edit.setReadOnly(busy or waiting)
        self.login_btn.setEnabled(not busy and not waiting and self._login_phase != "cleanup_failed")
        self.login_btn.setText(tr("confirm_login") if self._login_phase == "confirming" else
                               tr("logging_in") if self._login_busy else tr("login"))
        self.logout_btn.setEnabled(not busy)
        self.twofa_edit.setReadOnly(busy)
        self.twofa_btn.setEnabled(waiting and not busy and
            bool(re.fullmatch(r"[0-9]{6}", _normalize_2fa_code(self.twofa_edit.text()))))
        self.login_progress.setVisible(self._login_busy)
        self.cancel_login_btn.setVisible(self._login_busy or waiting)
        self.cancel_login_btn.setEnabled(self._login_phase != "cancelling")
        self.cancel_login_btn.setText(localized("取消登录", "Cancel sign-in"))
        if hasattr(self, "language_combo"):
            self.language_combo.setEnabled(not busy)
        if self._login_busy:
            if self._login_started_at is None:
                self._login_started_at = time.monotonic()
            self._login_clock.start()
        else:
            self._login_clock.stop()
        self._update_login_elapsed()

    def _update_login_elapsed(self):
        if self._closing or not self._login_busy:
            self.login_elapsed.hide()
            return
        elapsed = max(0, int(time.monotonic() - (self._login_started_at or time.monotonic())))
        phase = {
            "verifying_password": localized("正在验证账号", "Verifying account"),
            "verifying_code": localized("正在验证验证码", "Verifying code"),
            "confirming": localized("正在确认登录状态", "Confirming sign-in"),
            "cancelling": localized("正在停止并清理本次登录", "Stopping and clearing this sign-in"),
        }.get(self._login_phase, localized("正在处理", "Working"))
        self.login_elapsed.setText(localized("%s · 已等待 %d 秒", "%s · %d s elapsed") % (phase, elapsed))
        self.login_elapsed.show()

    def _cancel_login(self):
        if self._closing or self._logout_busy or self._login_phase == "cancelling":
            return
        if not self._login_busy and self._login_phase != "waiting_code":
            return
        self._login_attempt += 1
        _AUTH_RESET_PENDING.set()
        self._invalidate_account_status()
        self._login_phase = "cancelling"
        self._login_busy = True
        self._cancel_cleanup_started = False
        self._pending_pwd = self._pending_email = ""
        self.pwd_edit.clear()
        self.twofa_edit.clear()
        self.twofa_row_widget.hide()
        _clear_login_challenge_proxy()
        self._cancel_workers = {worker for worker in self._threads if worker.isRunning()}
        for worker in list(self._threads):
            worker.stop()
        self.status_card.setText(localized("正在取消登录，请稍候…", "Cancelling sign-in. Please wait…"))
        self._sync_auth_controls()
        if not self._cancel_workers:
            self._start_cancel_cleanup()

    def _start_cancel_cleanup(self):
        if self._cancel_cleanup_started:
            return
        self._cancel_cleanup_started = True
        self._run_tool_async([], self._on_login_cancelled, cleanup=True)

    def _on_login_cancelled(self, rc, out):
        self._login_busy = False
        self._login_phase = "idle" if rc == 0 else "cleanup_failed"
        self._login_started_at = None
        self.login_btn.setText(tr("login"))
        self.status_card.setText(localized("已取消登录，可重新填写账号和密码。",
                                          "Sign-in cancelled. You can enter your account and password again.")
                                 if rc == 0 else _ht(out))
        self._sync_auth_controls()
        if rc != 0:
            self.login_btn.setEnabled(False)
        else:
            self.pwd_edit.setFocus()

    def _setup_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        header = QHBoxLayout()
        icon_lbl = QLabel("\u2699\uFE0F")
        icon_lbl.setStyleSheet("QLabel{font-size:26px;background:transparent;}")
        title_lbl = self._i18n_text(QLabel(), "settings_title")
        title_lbl.setStyleSheet("QLabel{font-size:18px;font-weight:bold;color:#333;background:transparent;}")
        header.addWidget(icon_lbl)
        header.addWidget(title_lbl)
        header.addStretch()
        close_btn = QPushButton("×")
        close_btn.setFixedSize(32, 32)
        close_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        close_btn.setStyleSheet(
            "QPushButton{background:rgba(255,255,255,80);color:#333;border:none;border-radius:16px;"
            "font-size:20px;font-weight:bold;}QPushButton:hover{background:rgba(255,120,120,160);color:#fff;}")
        close_btn.clicked.connect(self.reject)
        header.addWidget(close_btn)
        root.addLayout(header)

        self.status_card = QLabel()
        self.status_card.setWordWrap(True)
        self.status_card.setMinimumHeight(110)
        self.status_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.status_card.setStyleSheet(
            "QLabel{font-size:14px;color:#222;background:rgba(255,255,255,85);"
            "border:1px solid rgba(0,122,255,90);border-radius:12px;"
            "padding:14px 16px;}")
        self.status_card.setTextFormat(Qt.TextFormat.RichText)
        self.status_scroll = QScrollArea()
        self.status_scroll.setWidgetResizable(True)
        self.status_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.status_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.status_scroll.setStyleSheet(
            "QScrollArea{background:transparent;border:none;}"
            "QScrollArea > QWidget > QWidget{background:transparent;}")
        self.status_scroll.setWidget(self.status_card)
        self.status_scroll.setMinimumHeight(110)
        self.status_scroll.setMaximumHeight(200)
        root.addWidget(self.status_scroll)
        self.login_progress = QProgressBar()
        self.login_progress.setRange(0, 0)
        self.login_progress.setTextVisible(False)
        self.login_progress.setFixedHeight(5)
        self.login_progress.setStyleSheet("QProgressBar{border:none;background:#e3eafa;border-radius:2px;}"
                                         "QProgressBar::chunk{background:#2589fa;border-radius:2px;}")
        self.login_progress.hide()
        root.addWidget(self.login_progress)
        self.login_elapsed = QLabel()
        self.login_elapsed.setStyleSheet("QLabel{font-size:12px;color:#666;background:transparent;}")
        self.login_elapsed.hide()
        root.addWidget(self.login_elapsed)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(make_field_label("Apple ID:"))
        self.email_edit = QLineEdit()
        self._i18n_placeholder(self.email_edit, "email_placeholder")
        self.email_edit.setText(APPLE_ID_SAVE)
        self.email_edit.setStyleSheet(INPUT_STYLE)
        row.addWidget(self.email_edit, 1)
        root.addLayout(row)

        pwd_row = QHBoxLayout()
        pwd_row.setSpacing(8)
        pwd_row.addWidget(self._field_label("password_label"))
        self.pwd_edit = QLineEdit()
        self._i18n_placeholder(self.pwd_edit, "password_placeholder")
        self.pwd_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.pwd_edit.setStyleSheet(INPUT_STYLE)
        self.pwd_edit.returnPressed.connect(self._do_login)
        pwd_row.addWidget(self.pwd_edit, 1)
        root.addLayout(pwd_row)

        mode_row = QHBoxLayout()
        mode_row.setSpacing(8)
        mode_row.addWidget(self._field_label("backend_label"))
        mode_label = QLabel(localized("官方 majd/ipatool v", "Official majd/ipatool v") + ENGINE_VERSION)
        mode_label.setStyleSheet(
            "QLabel{font-size:13px;color:#333;background:rgba(255,255,255,70);"
            "border-radius:8px;padding:8px 12px;}")
        mode_row.addWidget(mode_label, 1)
        mode_box = QWidget()
        mode_box.setLayout(mode_row)
        mode_box.setVisible(False)
        root.addWidget(mode_box)

        self.twofa_row = QHBoxLayout()
        self.twofa_row.setContentsMargins(0, 0, 0, 0)
        self.twofa_row.setSpacing(8)
        self.twofa_row.addWidget(self._field_label("code_label"))
        self.twofa_edit = QLineEdit()
        self._i18n_placeholder(self.twofa_edit, "code_placeholder")
        # Allow pasted codes containing a space or hyphen; submission normalizes
        # them to the six ASCII digits accepted by Apple.
        self.twofa_edit.setMaxLength(12)
        self.twofa_edit.setStyleSheet(INPUT_STYLE)
        self.twofa_edit.returnPressed.connect(self._do_login_with_2fa)
        self.twofa_row.addWidget(self.twofa_edit, 1)
        self.twofa_btn = self._i18n_text(QPushButton(), "submit_code")
        self.twofa_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.twofa_btn.setStyleSheet(
            "QPushButton{background:rgba(0,122,255,215);color:#fff;border:none;border-radius:10px;"
            "font-size:13px;font-weight:600;padding:8px 20px;}"
            "QPushButton:hover{background:rgba(0,100,220,235);}")
        self.twofa_btn.clicked.connect(self._do_login_with_2fa)
        self.twofa_row.addWidget(self.twofa_btn)
        self.twofa_row_widget = QWidget()
        self.twofa_row_widget.setLayout(self.twofa_row)
        self.twofa_row_widget.setVisible(False)
        root.addWidget(self.twofa_row_widget)

        ops = QHBoxLayout()
        ops.setSpacing(10)
        ops.addStretch()
        self.login_btn = self._i18n_text(QPushButton(), "login")
        self.login_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.login_btn.setStyleSheet(
            "QPushButton{background:#20a957;color:#fff;border:1px solid #168542;border-radius:10px;"
             "font-size:13px;font-weight:600;padding:8px 20px;}"
            "QPushButton:hover{background:#168b46;}QPushButton:disabled{background:#9bc9ac;color:#f5fff8;}")
        self.login_btn.clicked.connect(self._do_login)
        ops.addWidget(self.login_btn)
        self.logout_btn = self._i18n_text(QPushButton(), "logout")
        self.logout_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.logout_btn.setStyleSheet(
            "QPushButton{background:#e5484d;color:#fff;border:1px solid #bd2f35;border-radius:10px;"
            "font-size:13px;font-weight:600;padding:8px 20px;}"
            "QPushButton:hover{background:#c9363d;}QPushButton:disabled{background:#e5a2a5;color:#fff;}")
        self.logout_btn.clicked.connect(self._do_logout)
        ops.addWidget(self.logout_btn)
        self.cancel_login_btn = QPushButton(localized("取消登录", "Cancel sign-in"))
        self.cancel_login_btn.setStyleSheet("QPushButton{color:#555;background:#eef1f6;border:1px solid #ccd3df;"
                                           "border-radius:10px;font-size:13px;padding:8px 14px;}")
        self.cancel_login_btn.clicked.connect(self._cancel_login)
        self.cancel_login_btn.hide()
        ops.addWidget(self.cancel_login_btn)
        ops.addStretch()
        root.addLayout(ops)

        dir_row = QHBoxLayout()
        dir_row.setSpacing(8)
        dir_row.addWidget(self._field_label("download_dir"))
        self.dir_lbl = QLabel(IPAS_DIR)
        self.dir_lbl.setStyleSheet("QLabel{font-size:12px;color:#555;background:transparent;}")
        self.dir_lbl.setWordWrap(True)
        dir_row.addWidget(self.dir_lbl, 1)
        open_dir_btn = self._i18n_text(QPushButton(), "open")
        open_dir_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        open_dir_btn.setStyleSheet(
            "QPushButton{background:rgba(255,255,255,90);color:#333;border:1px solid rgba(255,255,255,140);"
            "border-radius:8px;font-size:12px;font-weight:600;padding:5px 14px;}"
            "QPushButton:hover{background:rgba(255,255,255,140);}")
        open_dir_btn.clicked.connect(self._open_dir)
        dir_row.addWidget(open_dir_btn)
        change_dir_btn = self._i18n_text(QPushButton(), "change")
        change_dir_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        change_dir_btn.setStyleSheet(
            "QPushButton{background:rgba(255,255,255,90);color:#333;border:1px solid rgba(255,255,255,140);"
            "border-radius:8px;font-size:12px;font-weight:600;padding:5px 14px;}"
            "QPushButton:hover{background:rgba(255,255,255,140);}")
        change_dir_btn.clicked.connect(self._change_dir)
        dir_row.addWidget(change_dir_btn)
        root.addLayout(dir_row)

        proxy_row = QHBoxLayout()
        proxy_row.setSpacing(8)
        proxy_row.addWidget(self._field_label("proxy"))
        self.proxy_mode_combo = ChevronComboBox()
        self.proxy_mode_combo.setStyleSheet(COMBO_STYLE)
        self.proxy_mode_combo.addItem(tr("proxy_auto"), "auto")
        self.proxy_mode_combo.addItem(tr("proxy_direct"), "direct")
        self.proxy_mode_combo.addItem(tr("proxy_custom"), "custom")
        self.proxy_mode_combo.setCurrentIndex({"auto": 0, "direct": 1, "custom": 2}.get(PROXY_MODE, 0))
        self.proxy_mode_combo.currentIndexChanged.connect(self._on_proxy_mode_changed)
        proxy_row.addWidget(self.proxy_mode_combo)
        self.proxy_custom_edit = QLineEdit()
        self._i18n_placeholder(self.proxy_custom_edit, "custom_proxy_placeholder")
        self.proxy_custom_edit.setText(PROXY_CUSTOM)
        self.proxy_custom_edit.setStyleSheet(INPUT_STYLE)
        self.proxy_custom_edit.textChanged.connect(self._on_proxy_custom_changed)
        self.proxy_custom_edit.setEnabled(PROXY_MODE == "custom")
        proxy_row.addWidget(self.proxy_custom_edit, 1)
        proxy_box = QWidget()
        proxy_box.setLayout(proxy_row)
        proxy_box.setContentsMargins(0, 0, 0, 0)
        # 代理仍由程序内部自动探测和使用，普通用户无需配置。
        proxy_box.setVisible(False)
        root.addWidget(proxy_box)

        diag_row = QHBoxLayout()
        diag_row.setSpacing(8)
        diag_row.addWidget(self._field_label("network_diag"))
        self.diag_btn = self._i18n_text(QPushButton(), "start_diag")
        self.diag_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.diag_btn.setStyleSheet(
            "QPushButton{background:rgba(255,255,255,90);color:#333;border:1px solid rgba(255,255,255,140);"
            "border-radius:8px;font-size:12px;font-weight:600;padding:5px 14px;}"
            "QPushButton:hover{background:rgba(255,255,255,140);}")
        self.diag_btn.clicked.connect(self._run_network_diag)
        diag_row.addWidget(self.diag_btn)
        self.diag_hint = self._i18n_text(QLabel(), "diag_hint")
        self.diag_hint.setStyleSheet("QLabel{font-size:11px;color:#777;background:transparent;}")
        diag_row.addWidget(self.diag_hint, 1)
        diag_box = QWidget()
        diag_box.setLayout(diag_row)
        diag_box.setContentsMargins(0, 0, 0, 0)
        diag_box.setVisible(False)
        root.addWidget(diag_box)

        root.addStretch()

        bottom = QHBoxLayout()
        bottom.addStretch()
        ok_btn = self._i18n_text(QPushButton(), "done")
        ok_btn.setFixedSize(100, 34)
        ok_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        ok_btn.setStyleSheet(
            "QPushButton{background:rgba(80,80,80,205);color:#fff;border:none;border-radius:9px;"
            "font-size:13px;font-weight:600;}QPushButton:hover{background:rgba(40,40,40,225);}")
        ok_btn.clicked.connect(self.accept)
        bottom.addWidget(ok_btn)
        root.addLayout(bottom)

        language_row = QHBoxLayout()
        language_row.setSpacing(8)
        language_row.addWidget(self._field_label("language"))
        self.language_combo = ChevronComboBox()
        self.language_combo.setStyleSheet(COMBO_STYLE)
        self.language_combo.addItem(tr("language_auto"), "auto")
        self.language_combo.addItem(tr("language_zh"), "zh")
        self.language_combo.addItem(tr("language_en"), "en")
        language_index = self.language_combo.findData(LANGUAGE_MODE)
        self.language_combo.setCurrentIndex(language_index if language_index >= 0 else 0)
        style_combo_clean(self.language_combo)
        self.language_combo.currentIndexChanged.connect(self._on_language_changed)
        language_row.addWidget(self.language_combo, 1)
        root.insertLayout(root.count() - 1, language_row)

        version_label = self._i18n_text(QLabel(), "software_version")
        version_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        version_label.setStyleSheet(
            "QLabel{font-size:11px;color:#666;background:transparent;padding-top:2px;}")
        root.addWidget(version_label)

        signature = QLabel('<a href="https://github.com/mango6i/iOSAppDownloader">by：果果</a>')
        signature.setOpenExternalLinks(True)
        signature.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse)
        signature.setAlignment(Qt.AlignmentFlag.AlignCenter)
        signature.setStyleSheet(
            "QLabel{font-size:11px;color:#777;background:transparent;padding-top:2px;}"
            "QLabel a{color:#777;text-decoration:none;}QLabel a:hover{color:#1677ff;}")
        root.addWidget(signature)
        self.twofa_edit.textChanged.connect(lambda _text: self._sync_auth_controls())
        self._sync_auth_controls()
        center_window(self)

    def _refresh_status(self):
        if self._login_phase != "idle":
            return
        self.status_card.setText(tr("status_loading"))
        self._run_tool_async(["auth", "info", "--format", "json"], self._on_status_done, timeout=45)

    def _on_status_done(self, rc, out):
        if self._login_phase != "idle":
            return
        logged, _, who = _auth_result(rc, out)
        if logged:
            self.status_card.setText(tr("status_logged") + _ht(who or "Apple ID"))
        else:
            self.status_card.setText(tr("status_logged_out"))

    def _do_login(self):
        if self._downloads_prevent_auth_change():
            return
        if self._login_busy or self._logout_busy or self._closing:
            return
        if self._login_phase in ("waiting_code", "cleanup_failed"):
            return
        global APPLE_ID_SAVE
        email = self.email_edit.text().strip()
        pwd = self.pwd_edit.text()
        if not email:
            MacStyleMessageBox(self, title=tr("fill_email_title"), message=tr("fill_email_message"), icon_type="warning").exec()
            return
        if not pwd:
            MacStyleMessageBox(self, title=tr("fill_email_title"), message=tr("fill_password_message"), icon_type="warning").exec()
            return
        if not IPATOOL_PATH or not os.path.exists(IPATOOL_PATH):
            MacStyleMessageBox(self, title=tr("component_error_title"),
                               message=tr("component_error_message"),
                               icon_type="warning").exec()
            return
        APPLE_ID_SAVE = email
        self._pending_pwd = pwd
        self._run_login(email, pwd)

    def _run_login(self, email, pwd, code=""):
        if self._login_busy or self._logout_busy or self._closing:
            return
        if not code:
            self._login_attempt += 1
            self._login_started_at = time.monotonic()
            self._pending_pwd = pwd
            for worker in list(self._threads):
                worker.stop()
            self._invalidate_account_status()
            # Clear the old local state in run_tool before the password request.
            # Apple, not this client, decides whether a new 2FA challenge follows.
            _clear_login_challenge_proxy()
            self._pending_email = email
        self._login_busy = True
        self._login_phase = "verifying_code" if code else "verifying_password"
        self.login_btn.setEnabled(False)
        self.login_btn.setText(tr("logging_in"))
        self.logout_btn.setEnabled(False)
        self.twofa_btn.setEnabled(False)
        if not code:
            self.twofa_row_widget.setVisible(False)
        self.status_card.setText(tr("login_code_status") if code else tr("login_start_status"))
        self._sync_auth_controls()
        args = ["auth", "login", "--email", email, "--password", pwd,
                "--non-interactive", "--format", "json"]
        if code:
            args += ["--auth-code", code]
        # A 2FA challenge can be tied to the route that created it. Force the
        # verification request through that exact route instead of probing a
        # different proxy and invalidating the freshly generated code.
        proxy = _get_login_challenge_proxy() if code else None
        _diagnostic("login_request", "with_2fa=%s mode=non_interactive" % bool(code))
        self._run_tool_async(
            args, lambda rc, out: self._on_login_done(rc, out, bool(code)),
            timeout=120 if code else 300, proxy=proxy)

    def _on_login_done(self, rc, out, had_code):
        _diagnostic("login_response", "rc=%s with_2fa=%s output_length=%s" %
                    (rc, bool(had_code), len(out or "")))
        if self._closing:
            self._login_busy = False
            self._login_phase = "idle"
            return
        if rc == -4:
            self._cancel_login()
            return
        self._login_busy = False
        self.login_btn.setEnabled(True)
        self.login_btn.setText(tr("login"))
        self.logout_btn.setEnabled(True)
        self.twofa_btn.setEnabled(True)
        authenticated, needs_code, _ = _auth_result(rc, out)
        if authenticated:
            self._begin_login_confirmation(had_code, out)
            return
        if needs_code:
            self._login_phase = "waiting_code"
            self.twofa_row_widget.setVisible(True)
            self.twofa_edit.clear()
            self.twofa_edit.setFocus()
            self.status_card.setText(localized(
                "Apple 尚未完成验证，请使用设备上最新的 6 位验证码。",
                "Apple did not complete verification. Use a fresh 6-digit code.")
                if had_code else tr("twofa_status_html"))
            self._sync_auth_controls()
            return
        # A transport/signature/setup failure is not evidence of a wrong code.
        self._login_phase = "waiting_code" if had_code else "idle"
        if had_code:
            self.twofa_edit.clear()
        else:
            self._pending_pwd = self._pending_email = ""
        self.twofa_row_widget.setVisible(bool(had_code))
        self._sync_auth_controls()
        if rc == -1:
            message = tr("component_error_message")
        elif rc == -2:
            message = localized(
                "认证准备或连接超时，已停止本次请求。请检查网络或代理后重试。",
                "Authentication setup or connection timed out; the request was stopped. Check your network or proxy and retry.")
        else:
            message = _friendly_auth_error(out)
        self.status_card.setText(localized("登录未完成<br>%s", "Sign-in did not complete<br>%s") % _ht(message))
        MacStyleMessageBox(self, title=localized("登录未完成", "Sign-in did not complete"),
                           message=message, icon_type="warning").exec()

    def _begin_login_confirmation(self, had_code, auth_out=""):
        if self._closing:
            return
        self._login_busy = True
        self._login_phase = "confirming"
        self.login_btn.setEnabled(False)
        self.login_btn.setText(tr("confirm_login"))
        self.logout_btn.setEnabled(False)
        self.twofa_btn.setEnabled(False)
        self.status_card.setText(localized(
            "验证码已提交<br>正在确认真实登录状态，请稍候。" if had_code else
            "认证已通过<br>正在确认账号登录状态，请稍候。",
            "Code submitted<br>Confirming the actual sign-in status..." if had_code else
            "Authentication accepted<br>Confirming account status..."))
        self._sync_auth_controls()
        self._run_tool_async(
            ["auth", "info", "--format", "json"],
            lambda info_rc, info_out: self._on_login_verified(
                info_rc, info_out, bool(had_code), auth_out),
            timeout=45,
            proxy=_get_login_challenge_proxy())

    def _on_login_verified(self, rc, out, had_code, auth_out=""):
        _diagnostic("login_status_confirmation", "rc=%s with_2fa=%s output_length=%s" %
                    (rc, bool(had_code), len(out or "")))
        if self._closing:
            self._login_busy = False
            self._login_phase = "idle"
            return
        if rc == -4:
            self._cancel_login()
            return
        self._login_busy = False
        self.login_btn.setEnabled(True)
        self.login_btn.setText(tr("login"))
        self.logout_btn.setEnabled(True)
        self.twofa_btn.setEnabled(True)
        logged, needs_code, who = _auth_result(rc, out)
        if logged:
            self._login_phase = "idle"
            self.status_card.setText(tr("status_logged") + _ht(who or self.email_edit.text().strip()))
            parent = self.parent()
            if parent is not None and hasattr(parent, "_on_login_status"):
                parent._on_login_status(rc, out, force_region_sync=True)
            self.pwd_edit.clear()
            self.twofa_edit.clear()
            self._pending_pwd = ""
            self._pending_email = ""
            _clear_login_challenge_proxy()
            self.twofa_row_widget.setVisible(False)
            self._sync_auth_controls()
            confirmation = MacStyleMessageBox(self, title=tr("login_success_title"),
                                             message=tr("login_success_message"),
                                             icon_type="success")
            if confirmation.exec() == QDialog.DialogCode.Accepted:
                self.accept()
            return
        if had_code and needs_code:
            self._login_phase = "waiting_code"
            self.login_btn.setEnabled(True)
            self.login_btn.setText(tr("login"))
            self.logout_btn.setEnabled(True)
            self.twofa_btn.setEnabled(True)
            self.twofa_row_widget.setVisible(True)
            self.twofa_edit.clear()
            self.twofa_edit.setFocus()
            self.status_card.setText(localized(
                "Apple 仍要求双重认证<br>请在手机上重新生成最新 6 位验证码后再提交。",
                "Apple still requires two-factor authentication<br>Generate a new 6-digit code on your device before submitting again."))
            self._sync_auth_controls()
            return
        self._login_phase = "waiting_code" if had_code else "idle"
        if had_code:
            self.twofa_edit.clear()
        else:
            self._pending_pwd = self._pending_email = ""
        self.twofa_row_widget.setVisible(bool(had_code))
        self._sync_auth_controls()
        message = localized(
            "认证请求已返回，但账号状态确认失败，因此没有判定为登录成功。\n\n%s",
            "The authentication request returned, but the account status could not be confirmed, so sign-in was not marked successful.\n\n%s") % _friendly_auth_error(out)
        self.status_card.setText(localized(
            "认证请求已返回，但账号状态确认失败，因此没有判定为登录成功。<br><br>%s",
            "The authentication request returned, but the account status could not be confirmed.<br><br>%s") % _ht(_friendly_auth_error(out)))
        MacStyleMessageBox(self, title=localized("登录未完成", "Sign-in did not complete"), message=message, icon_type="warning").exec()

    def _do_login_with_2fa(self):
        if self._login_busy or self._logout_busy or self._closing:
            return
        if self._login_phase != "waiting_code":
            return
        email = self.email_edit.text().strip()
        if email != self._pending_email:
            MacStyleMessageBox(self, title=tr("fill_email_title"),
                               message=localized("账号已更改，请先点击登录，重新发起认证。",
                                                 "The Apple ID changed. Start sign-in again before submitting a code."),
                               icon_type="warning").exec()
            return
        code = _normalize_2fa_code(self.twofa_edit.text())
        if not re.fullmatch(r"[0-9]{6}", code):
            MacStyleMessageBox(self, title=tr("fill_email_title"), message=tr("code_invalid"), icon_type="warning").exec()
            return
        self.twofa_edit.setText(code)
        pwd = getattr(self, "_pending_pwd", "")
        if not pwd:
            MacStyleMessageBox(self, title=tr("fill_email_title"), message=tr("password_expired"),
                               icon_type="warning").exec()
            return
        self._run_login(email, pwd, code)

    def _do_logout(self):
        if self._downloads_prevent_auth_change():
            return
        if self._logout_busy or self._login_busy or self._closing:
            return
        if not IPATOOL_PATH or not os.path.exists(IPATOOL_PATH):
            MacStyleMessageBox(self, title=tr("component_error_title"),
                               message=localized("注销组件缺失，请重新下载完整的软件。",
                                                 "The sign-out component is missing. Download the complete package again."),
                               icon_type="warning").exec()
            return
        self._logout_busy = True
        self._invalidate_account_status()
        self.twofa_btn.setEnabled(False)
        self.twofa_row_widget.setVisible(False)
        self._login_phase = "logging_out"
        self._sync_auth_controls()
        self.logout_btn.setEnabled(False)
        self.logout_btn.setText(tr("logout_progress"))
        self.login_btn.setEnabled(False)
        self.status_card.setText(localized("正在注销...", "Signing out..."))
        self._run_tool_async(["auth", "revoke", "--format", "json"], self._on_logout_done, timeout=60)

    def _on_logout_done(self, rc, out):
        self._logout_busy = False
        self._login_phase = "idle"
        self._sync_auth_controls()
        self.logout_btn.setEnabled(True)
        self.logout_btn.setText(tr("logout"))
        self.login_btn.setEnabled(True)
        self.twofa_btn.setEnabled(True)
        low = (out or "").lower()
        cleaned = _clear_runtime_auth(revoke=(rc != 0))
        global APPLE_ID_SAVE
        APPLE_ID_SAVE = ""
        self.email_edit.clear()
        self.pwd_edit.clear()
        self.twofa_edit.clear()
        self._pending_pwd = ""
        self._pending_email = ""
        _clear_login_challenge_proxy()
        parent = self.parent()
        if parent is not None and hasattr(parent, "_on_login_status"):
            parent._on_login_status(1, "")
        if not cleaned:
            self.status_card.setText(localized("本地凭据清理失败，请完全退出软件后重试。",
                                               "Local credentials could not be cleared. Fully exit the app and retry."))
            MacStyleMessageBox(self, title=localized("注销未完成", "Sign-out incomplete"),
                               message=self.status_card.text(), icon_type="warning").exec()
            return
        if rc == 0:
            MacStyleMessageBox(self, title=tr("logged_out_title"), message=tr("logged_out_message"), icon_type="success").exec()
        elif any(k in low for k in ("not logged", "not authenticated", "could not find",
                                    "no session", "keychain", "not signed")):
            MacStyleMessageBox(self, title=tr("choose_app_title"),
                               message=localized("当前未登录或凭据已失效。", "You are not signed in or the credentials have expired."),
                               icon_type="info").exec()
        else:
            MacStyleMessageBox(self, title=localized("注销结果", "Sign-out result"),
                               message=localized("返回码 %s\n%s", "Return code %s\n%s") %
                                       (rc, (out or "")[-400:]),
                               icon_type="info").exec()
        self._refresh_status()

    def _invalidate_account_status(self):
        global _AUTH_REVISION
        _AUTH_REVISION += 1
        parent = self.parent()
        if parent is not None and hasattr(parent, "_on_login_status"):
            parent._pre_check_busy = False
            parent._on_login_status(1, "")
            if hasattr(parent, "_reset_catalog"):
                parent._reset_catalog()

    def _downloads_prevent_auth_change(self):
        parent = self.parent()
        if parent is not None and getattr(parent, "_download_workers", None):
            MacStyleMessageBox(self, title=localized("下载正在运行", "Downloads are running"),
                               message=localized("请先暂停或结束下载，再重新登录或注销，避免清理正在使用的账号凭据。",
                                                 "Pause or finish downloads before signing in again or signing out, so active credentials are not removed."),
                               icon_type="info").exec()
            return True
        return False

    def _open_dir(self):
        try:
            os.startfile(IPAS_DIR)
        except Exception:
            QDesktopServices.openUrl(QUrl.fromLocalFile(IPAS_DIR))

    def accept(self):
        self._cancel_login()
        self._closing = True
        self._login_clock.stop()
        for worker in list(self._threads):
            worker.stop()
        self._pending_pwd = ""
        self.pwd_edit.clear()
        self.twofa_edit.clear()
        super().accept()

    def reject(self):
        self._cancel_login()
        self._closing = True
        self._login_clock.stop()
        for worker in list(self._threads):
            worker.stop()
        self._pending_pwd = ""
        self.pwd_edit.clear()
        self.twofa_edit.clear()
        super().reject()

    def _change_dir(self):
        global IPAS_DIR
        d = QFileDialog.getExistingDirectory(
            self, localized("选择下载目录", "Choose download folder"), IPAS_DIR)
        if d:
            IPAS_DIR = d
            self.dir_lbl.setText(d)

    def _on_proxy_mode_changed(self, idx):
        global PROXY_MODE
        PROXY_MODE = ["auto", "direct", "custom"][idx]
        self.proxy_custom_edit.setEnabled(PROXY_MODE == "custom")

    def _on_proxy_custom_changed(self, text):
        global PROXY_CUSTOM
        PROXY_CUSTOM = text.strip()

    def _run_network_diag(self):
        thread = getattr(self, "_diag_thread", None)
        if thread is not None and thread.isRunning():
            return
        self.diag_btn.setEnabled(False)
        self.diag_btn.setText(tr("diagnosing"))
        self.diag_hint.setText(localized("正在检测 Apple 各端点，约需十几秒…",
                                         "Checking Apple endpoints; this may take a few seconds..."))
        self._diag_thread = NetworkDiagWorker()
        worker = self._diag_thread
        self._threads.append(worker)
        _ACTIVE_TOOL_WORKERS.add(worker)
        def finished():
            if worker in self._threads:
                self._threads.remove(worker)
            _ACTIVE_TOOL_WORKERS.discard(worker)
            if self._diag_thread is worker:
                self._diag_thread = None
            worker.deleteLater()
        worker.done.connect(self._on_network_diag_done)
        worker.finished.connect(finished)
        worker.start()

    def _on_network_diag_done(self, results):
        if self._closing:
            return
        self.diag_btn.setEnabled(True)
        self.diag_btn.setText(tr("start_diag"))
        self.diag_hint.setText(tr("diag_hint"))
        proxy = _resolve_proxy()
        route = (localized("走代理：%s", "Proxy: %s") % proxy
                 if proxy else localized("直连（当前未使用代理）", "Direct connection (no proxy)"))
        label_names = {
            "商店配置 bag": localized("商店配置 bag", "Store configuration bag"),
            "认证端点（传统）": localized("认证端点（传统）", "Legacy sign-in endpoint"),
            "认证端点（新版）": localized("认证端点（新版）", "Native sign-in endpoint"),
            "应用查询接口": localized("应用查询接口", "App lookup API"),
        }
        lines = [route, ""]
        for item in results:
            label = label_names.get(item["label"], item["label"])
            if item["error"]:
                lines.append(localized("● %s：连接失败（%s，%dms）",
                                       "● %s: connection failed (%s, %d ms)")
                             % (label, item["error"][:60], item["ms"]))
            else:
                extra = localized("，已返回跳转地址", ", redirect received") if item.get("location") else ""
                lines.append(localized("● %s：HTTP %d（%dms）%s",
                                       "● %s: HTTP %d (%d ms)%s")
                             % (label, item["status"], item["ms"], extra))
        lines.append("")
        level, conclusion = _diag_conclusion(results)
        lines.append(conclusion)
        MacStyleMessageBox(self, title=localized("网络诊断结果", "Network check result"),
                           message="\n".join(lines),
                           icon_type="success" if level == "ok" else "warning").exec()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._drag_start = event.globalPosition().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging:
            delta = event.globalPosition().toPoint() - self._drag_start
            self.move(self.pos() + delta)
            self._drag_start = event.globalPosition().toPoint()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        r = self.rect()
        path.addRoundedRect(r.x() + 1, r.y() + 1, r.width() - 2, r.height() - 2, 15, 15)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(QColor(255, 255, 255, 242)))
        painter.drawPath(path)
        border_path = QPainterPath()
        border_path.addRoundedRect(r.x() + 1, r.y() + 1, r.width() - 2, r.height() - 2, 15, 15)
        painter.setPen(QPen(QColor(0, 0, 0, 30), 0.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(border_path)
        super().paintEvent(event)

# ─────────────────────────────────────────────
# ─────────────────────────────────────────────
import urllib.request, urllib.parse


def _http_route_candidates():
    """"""
    _check_custom_http_proxy()
    try:
        values = _candidate_proxies()
    except Exception:
        values = [""]
    routes = []
    for value in values or [""]:
        value = str(value or "").strip()
        if value.lower().startswith("socks"):
            continue
        if value not in routes:
            routes.append(value)
    return routes or [""]


class RequestCancelled(InterruptedError):
    """An intentionally stopped search/history request, not a network error."""


def _check_request_cancelled(cancel):
    if cancel is not None and cancel.is_set():
        raise RequestCancelled("request cancelled")


def _http_get_bytes(url, timeout=25, cancel=None, max_bytes=8 * 1024 * 1024):
    """Bound the complete retry/read budget and the response allocation."""
    last_error = None
    deadline = time.monotonic() + timeout
    routes = _http_route_candidates()
    for route_index, proxy in enumerate(routes):
        for attempt in range(2):
            _check_request_cancelled(cancel)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("request timeout")
            try:
                req = urllib.request.Request(
                    url,
                    headers={
                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                      "AppleWebKit/537.36 iOSAppDownloader/1.0",
                        "Accept": "application/json,text/plain,*/*",
                        "Connection": "close",
                    })
                opener = _build_opener(proxy)
                with opener.open(req, timeout=min(5, remaining)) as response:
                    chunks, received = [], 0
                    read_chunk = getattr(response, "read1", response.read)
                    while True:
                        _check_request_cancelled(cancel)
                        if time.monotonic() >= deadline:
                            raise TimeoutError("request timeout")
                        chunk = read_chunk(min(65536, max_bytes + 1 - received))
                        if not chunk:
                            break
                        received += len(chunk)
                        if received > max_bytes:
                            raise ValueError("response exceeds size limit")
                        chunks.append(chunk)
                    data = b"".join(chunks)
                if not data:
                    raise urllib.error.URLError("Apple 返回空响应")
                return data
            except RequestCancelled:
                raise
            except (urllib.error.URLError, urllib.error.HTTPError, ssl.SSLError,
                    TimeoutError, OSError, ValueError) as exc:
                last_error = exc
                if attempt == 0:
                    if cancel is not None:
                        cancel.wait(min(0.35, max(0, deadline - time.monotonic())))
                    else:
                        time.sleep(min(0.35, max(0, deadline - time.monotonic())))
        if route_index + 1 < len(routes):
            if cancel is not None:
                cancel.wait(min(0.45, max(0, deadline - time.monotonic())))
            else:
                time.sleep(min(0.45, max(0, deadline - time.monotonic())))
    if last_error is not None:
        raise last_error
    raise urllib.error.URLError("Apple 接口没有可用线路")


def _get_cached_icon(url, cancel=None):
    """Fetch a search result icon once and reuse it across repeated searches."""
    address = str(url or "").strip()
    if not address:
        return None
    with _ICON_CACHE_LOCK:
        cached = _ICON_CACHE.get(address)
        if cached is not None:
            _ICON_CACHE.pop(address)
            _ICON_CACHE[address] = cached
    if cached is not None:
        return cached
    try:
        data = _http_get_bytes(address, timeout=15, cancel=cancel, max_bytes=2 * 1024 * 1024)
    except Exception:
        return None
    if not data:
        return None
    with _ICON_CACHE_LOCK:
        if len(data) > _ICON_CACHE_BYTE_LIMIT:
            return data
        _ICON_CACHE.pop(address, None)
        while _ICON_CACHE and (len(_ICON_CACHE) >= _ICON_CACHE_LIMIT or
                               sum(map(len, _ICON_CACHE.values())) + len(data) > _ICON_CACHE_BYTE_LIMIT):
            _ICON_CACHE.pop(next(iter(_ICON_CACHE)))
        _ICON_CACHE[address] = data
    return data


def _http_get_json(url, timeout=25, cancel=None):
    data = _http_get_bytes(url, timeout=timeout, cancel=cancel)
    try:
        return json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise urllib.error.URLError("Apple 返回的搜索数据无法解析：%s" % exc)

def safe_filename(name, version, app_id, version_id=""):
    def component(value, limit, fallback):
        value = unicodedata.normalize("NFC", str(value or ""))
        cleaned = "".join(c for c in value if c.isalnum() or c in "._-").strip(" .")
        # Windows limits a filename in UTF-16 units, not Python characters.
        cleaned = cleaned.encode("utf-16-le")[:limit * 2].decode("utf-16-le", errors="ignore")
        return cleaned.rstrip(" .") or fallback
    # IDs keep identically named apps and versions with missing labels distinct.
    return "%s_%s_%s_%s.ipa" % (
        component(name, 70, "app"), component(version, 35, "unknown"),
        component(app_id, 24, "app"), component(version_id, 24, "version"))


def _is_valid_ipa(path, bundle_identifier=""):
    try:
        with zipfile.ZipFile(path) as archive:
            info = next((entry for entry in archive.infolist()
                         if re.fullmatch(r"Payload/[^/]+\.app/Info\.plist", entry.filename)), None)
            if info is None or info.file_size > 1024 * 1024:
                return False
            metadata = plistlib.loads(archive.read(info))
            identifier = metadata.get("CFBundleIdentifier") if isinstance(metadata, dict) else None
            return bool(identifier) and (not bundle_identifier or identifier == bundle_identifier)
    except Exception:
        return False

def format_size(b):
    if not b:
        # Apple 的历史接口经常不公开旧 IPA 的大小，下载时会用实际文件大小补齐。
        return tr("fetch_on_download")
    b = float(b)
    if b >= 1073741824:
        return "%.2f GB" % (b / 1073741824)
    return "%.1f MB" % (b / 1048576)


class NumericTableWidgetItem(QTableWidgetItem):
    """Display text normally while sorting the underlying value numerically."""

    def __init__(self, text, number=0):
        super().__init__(str(text))
        try:
            self._sort_number = int(number)
        except Exception:
            self._sort_number = 0

    def __lt__(self, other):
        if isinstance(other, NumericTableWidgetItem):
            return self._sort_number < other._sort_number
        return super().__lt__(other)


def format_transfer_size(b):
    try:
        b = max(0, int(b or 0))
    except Exception:
        b = 0
    if b >= 1073741824:
        return "%.2f GB" % (b / 1073741824.0)
    return "%.2f MB" % (b / 1048576.0)

def format_duration(seconds):
    try:
        seconds = max(0, int(seconds or 0))
    except Exception:
        seconds = 0
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    if hours:
        return "%02d:%02d:%02d" % (hours, minutes, seconds)
    return "%02d:%02d" % (minutes, seconds)


def _catalog_integer(value):
    """Accept bounded JSON integers or ASCII decimal strings, never truncate IDs."""
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,20}", value):
        value = int(value)
    # bool is an int subclass. Reject it, fractions, and values too large for Qt.
    return value if type(value) is int and 0 < value < 2**63 else 0


def api_search_apps(keyword, country="cn", limit=50, cancel=None):
    """"""
    query = urllib.parse.urlencode({
        "term": keyword,
        "country": str(country or "cn").upper(),
        "entity": "software",
        "limit": int(limit or 50),
    })
    url = "https://itunes.apple.com/search?%s" % query
    d = _http_get_json(url, timeout=18, cancel=cancel)
    rows = d.get("results") if isinstance(d, dict) else None
    if not isinstance(rows, list):
        raise ValueError(localized("Apple 返回的应用搜索数据格式无效。",
                                   "Apple returned an invalid app search response."))
    out = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        track_id = _catalog_integer(r.get("trackId"))
        if not track_id:
            continue

        def text(key):
            value = r.get(key)
            return value if isinstance(value, str) else ""

        try:
            rating = float(r.get("averageUserRating") or 0)
            if not math.isfinite(rating) or not 0 <= rating <= 5:
                rating = 0
        except (TypeError, ValueError, OverflowError):
            rating = 0
        raw_price = r.get("price")
        try:
            numeric_price = float(raw_price) if not isinstance(raw_price, bool) else -1
        except (TypeError, ValueError, OverflowError):
            numeric_price = -1
        price = text("formattedPrice")
        if not price:
            if not math.isfinite(numeric_price) or numeric_price < 0:
                price = tr("not_available")
            else:
                price = tr("free") if numeric_price == 0 else str(raw_price)
        genres = r.get("genres")
        out.append({
            "track_name": text("trackName"),
            "bundle_id": text("bundleId"),
            "track_id": track_id,
            "version": text("version"),
            "icon_100": text("artworkUrl100"),
            "icon_512": text("artworkUrl512") or text("artworkUrl100"),
            "size": _catalog_integer(r.get("fileSizeBytes")),
            "seller": text("sellerName"),
            "rating": rating,
            "rating_count": _catalog_integer(r.get("userRatingCount")),
            "track_view_url": text("trackViewUrl"),
            "price": price,
            "is_free": numeric_price == 0,
            "genres": ", ".join(g for g in genres if isinstance(g, str)) if isinstance(genres, list) else "",
            "description": text("description").replace("\n", " ").strip(),
            "release_date": text("currentVersionReleaseDate")[:19].replace("T", " "),
            "min_os": text("minimumOsVersion"),
        })
    return out

def api_fetch_history_local(app_id, cancel=None):
    """"""
    out = []
    seen = set()
    received = 0
    deadline = time.monotonic() + 45
    for page in range(1, 61):
        _check_request_cancelled(cancel)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            if out:
                break
            raise TimeoutError("history lookup timeout")
        try:
            url = "https://apis.bilin.eu.org/history/%s?page=%d" % (app_id, page)
            d = _http_get_json(url, timeout=min(15, remaining), cancel=cancel)
        except RequestCancelled:
            raise
        except Exception:
            if out:
                break
            raise
        if not isinstance(d, dict) or d.get("code") != 200:
            break
        rows = d.get("data") or []
        if not isinstance(rows, list) or not rows:
            break
        received += len(rows)
        before = len(seen)
        for it in rows:
            if not isinstance(it, dict):
                continue
            bv = it.get("bundle_version")
            identifier = str(it.get("external_identifier") or "")
            if not bv or not re.fullmatch(r"[0-9]{1,20}", identifier) or int(identifier) <= 0:
                continue
            identifier = str(int(identifier))
            if identifier in seen:
                continue
            seen.add(identifier)
            date = it.get("created_at")
            out.append({
                "version": str(bv),
                "external_id": identifier,
                "date": date[:19].replace("T", " ") if isinstance(date, str) else "",
                "size": _catalog_integer(it.get("size")),
            })
        try:
            total = int(d.get("total") or 0)
        except (ValueError, TypeError, OverflowError):
            total = 0
        if len(seen) == before or (total > 0 and received >= total):
            break
    return out

def _is_empty_song_list_response(output):
    low = (output or "").lower()
    return ("empty songlist" in low or "license is required" in low or
            "license required" in low or "failed to get version identifiers" in low or
            ("failed to list versions" in low and "unexpected response" in low))


def _history_local_fallback_notice():
    return localized(
        "Apple 没有返回该账号的官方版本列表，已自动改用“免登录查询”。这些版本 ID 可继续勾选下载；如果下载失败，通常是该 Apple ID 未获取过该应用或商店区域不一致。",
        "Apple did not return the official version list for this account, so the app automatically used Login-free lookup. These version IDs can still be selected for download; if downloading fails, the Apple ID may not own the app or may use a different storefront.")


def _fetch_history_local_fallback(app_id, cancel=None):
    rows = api_fetch_history_local(app_id, cancel=cancel)
    if rows:
        rows[0]["_notice"] = _history_local_fallback_notice()
    return rows


def _official_version_list_args(app_id, bundle_identifier=""):
    args = ["list-versions", "--platform", "iphone"]
    if app_id:
        args.extend(["--app-id", str(app_id)])
    bundle_identifier = str(bundle_identifier or "").strip()
    if bundle_identifier:
        args.extend(["--bundle-identifier", bundle_identifier])
    args.extend(["--format", "json", "--non-interactive"])
    return args


def api_fetch_history_apple(app_id, bundle_identifier="", allow_auto_purchase=False, cancel=None):
    """"""
    if not IPATOOL_PATH:
        raise RuntimeError("软件内部查询组件不可用，请重新下载完整的软件")
    bundle_identifier = str(bundle_identifier or "").strip()
    version_args = _official_version_list_args(app_id, bundle_identifier)
    _check_request_cancelled(cancel)
    rc, out = run_tool(version_args, timeout=90, cancel=cancel)
    _check_request_cancelled(cancel)

    # Browsing is read-only, regardless of a free or unknown price.
    if rc != 0:
        if _is_empty_song_list_response(out):
            return _fetch_history_local_fallback(app_id, cancel=cancel)
        raise RuntimeError(_friendly_auth_error(out) or "历史版本查询失败")
    rows = _engine_version_rows(out)
    if not rows:
        raise RuntimeError("没有收到有效的历史版本数据")

    # ipatool 的官方 list-versions 是版本 ID 的权威来源，但 Apple 在该接口里
    # 通常不返回可读版本号、文件大小和日期。用公开版本资料按同一官方 ID 补齐；
    # 即使资料源暂时不可用，也绝不再把版本 ID 冒充为版本号。
    try:
        metadata_rows = api_fetch_history_local(app_id, cancel=cancel)
    except RequestCancelled:
        raise
    except Exception:
        metadata_rows = []
    metadata_by_id = {}
    for meta in metadata_rows:
        key = str(meta.get("external_id") or "").strip()
        if key and key not in metadata_by_id:
            metadata_by_id[key] = meta
    for row in rows:
        meta = metadata_by_id.get(str(row["external_id"]))
        if not meta:
            # Keep missing metadata empty. The table renders an aligned dash;
            # it must not invent a version or place a status phrase in a data column.
            row["version"] = row.get("version") or ""
            continue
        row["version"] = str(meta.get("version") or row.get("version") or "")
        row["date"] = str(meta.get("date") or "")
        row["size"] = meta.get("size") or 0
    # v2.7 can resolve real display versions from Apple. Limit enrichment to
    # three recent missing rows and a shared 15-second budget, not all 200+ IDs.
    deadline = time.monotonic() + 15
    missing = [row for row in rows if not row["version"]][:3]
    for row in missing:
        _check_request_cancelled(cancel)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        metadata_args = ["get-version-metadata", "--app-id", str(app_id),
                         "--external-version-id", row["external_id"],
                         "--platform", "iphone", "--format", "json", "--non-interactive"]
        meta_rc, meta_out = run_tool(metadata_args, timeout=min(5, remaining), cancel=cancel)
        if meta_rc != 0:
            break
        for metadata in _json_records(meta_out):
            if (isinstance(metadata, dict) and metadata.get("success") is True
                    and str(metadata.get("externalVersionID")) == row["external_id"]):
                row["version"] = str(metadata.get("displayVersion") or "")
                row["date"] = str(metadata.get("releaseDate") or "")[:19].replace("T", " ")
    return rows

# ---------------------------------------------------------------- HTTP proxy handling

def _build_opener(proxy=""):
    """"""
    handlers = []
    value = str(proxy or "").strip()
    if value:
        handlers.append(urllib.request.ProxyHandler({"http": value, "https": value}))
    else:
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)


def _windows_system_proxy():
    if os.name != "nt":
        return ""
    try:
        import winreg
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            enabled = int(winreg.QueryValueEx(key, "ProxyEnable")[0])
            server = str(winreg.QueryValueEx(key, "ProxyServer")[0]).strip()
        if not enabled or not server:
            return ""
        if ";" in server or "=" in server:
            values = {}
            for item in server.split(";"):
                if "=" in item:
                    name, value = item.split("=", 1)
                    values[name.strip().lower()] = value.strip()
            server = values.get("https") or values.get("http") or values.get("socks") or ""
        if not server:
            return ""
        return server if "://" in server else "http://" + server
    except Exception:
        return ""


# Shared by normal sign-in routing as well as local proxy discovery. This is
# not part of the removed synthetic-login route probe.
_LOCAL_PROXY_PORTS = (
    7890, 7891, 7897, 7898, 7899,
    1080, 1081, 1087, 10808, 10809, 10810,
    20171, 2080, 2081, 8888, 8889, 8080, 8081, 4780,
)
_local_proxy_cache = None


def _normalize_proxy(value):
    value = (value or "").strip().strip('"').strip("'")
    if not value:
        return ""
    return value if "://" in value else "http://" + value


def _check_custom_http_proxy():
    # Unsupported proxy schemes must not turn an explicit user choice into a
    # direct request. Automatic mode keeps its existing route fallback policy.
    if PROXY_MODE == "custom" and _normalize_proxy(PROXY_CUSTOM).lower().startswith("socks"):
        raise ValueError(localized(
            "搜索和下载组件不支持自定义 SOCKS 代理。请改用 HTTP(S) 代理；没有改用直连。",
            "Search and the download component do not support a custom SOCKS proxy. Use an HTTP(S) proxy. No direct connection was attempted."))


def _http_proxy_for_ipatool(proxy_url):
    if not proxy_url:
        return ""
    low = proxy_url.lower()
    if low.startswith("http://") or low.startswith("https://"):
        return proxy_url
    if not low.startswith("socks"):
        return proxy_url
    # HTTP_PROXY/HTTPS_PROXY accepts an HTTP proxy URL here.  A SOCKS
    # endpoint must not be mislabeled as HTTP; doing so causes confusing
    # connection resets and was the source of several failed sign-ins.
    return ""


def _env_proxy():
    for name in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy",
                 "HTTP_PROXY", "http_proxy"):
        value = _normalize_proxy(os.environ.get(name) or "")
        if value:
            return value
    return ""


def _detect_local_proxy():
    global _local_proxy_cache
    if _local_proxy_cache is not None:
        return _local_proxy_cache
    found = ""
    for port in _LOCAL_PROXY_PORTS:
        sock = socket.socket()
        sock.settimeout(0.35)
        try:
            sock.connect(("127.0.0.1", port))
            found = "http://127.0.0.1:%d" % port
        except Exception:
            pass
        finally:
            try:
                sock.close()
            except Exception:
                pass
        if found:
            break
    _local_proxy_cache = found
    return found


def _resolve_proxy(use_proxy=True):
    if not use_proxy:
        return ""
    if PROXY_MODE == "direct":
        return ""
    if PROXY_MODE == "custom":
        return _normalize_proxy(PROXY_CUSTOM)
    system = _windows_system_proxy()
    if system:
        return system
    env = _env_proxy()
    if env:
        return env
    return _detect_local_proxy()


def _candidate_proxies():
    """"""
    if PROXY_MODE == "direct":
        return [""]
    if PROXY_MODE == "custom":
        value = _normalize_proxy(PROXY_CUSTOM)
        return [value] if value else [""]
    ordered = []
    for value in (_windows_system_proxy(), _env_proxy(), _detect_local_proxy()):
        if value and value not in ordered:
            ordered.append(value)
    ordered.append("")
    return ordered


_LAST_LOGIN_ROUTES = []


def _get_login_challenge_proxy():
    """Return the route that created the current Apple 2FA challenge."""
    with _LOGIN_CHALLENGE_PROXY_LOCK:
        return _LOGIN_CHALLENGE_PROXY


def _set_login_challenge_proxy(proxy):
    global _LOGIN_CHALLENGE_PROXY
    with _LOGIN_CHALLENGE_PROXY_LOCK:
        _LOGIN_CHALLENGE_PROXY = proxy or ""


def _clear_login_challenge_proxy():
    global _LOGIN_CHALLENGE_PROXY
    with _LOGIN_CHALLENGE_PROXY_LOCK:
        _LOGIN_CHALLENGE_PROXY = None




# ─────────────────────────────────────────────
# ─────────────────────────────────────────────

def _parse_proxy_url(proxy_url):
    from urllib.parse import urlparse, unquote
    if not proxy_url or not str(proxy_url).strip():
        return None
    try:
        raw = str(proxy_url).strip()
        if "://" not in raw:
            raw = "http://" + raw
        parsed = urlparse(raw)
        scheme = (parsed.scheme or "").lower()
        host = parsed.hostname
        if not host:
            return None
        default_port = 1080 if scheme.startswith("socks") else 80
        return {
            "scheme": scheme,
            "host": host,
            "port": parsed.port or default_port,
            "user": unquote(parsed.username) if parsed.username else "",
            "pwd": unquote(parsed.password) if parsed.password else "",
        }
    except Exception:
        return None


def _socks5_connect(proxy, host, port, timeout=15):
    sock = socket.create_connection((proxy["host"], proxy["port"]), timeout=timeout)
    try:
        if proxy["user"]:
            sock.sendall(b"\x05\x02\x00\x02")
        else:
            sock.sendall(b"\x05\x01\x00")
        reply = sock.recv(2)
        if len(reply) < 2 or reply[0] != 5:
            raise IOError("SOCKS5 握手失败")
        if reply[1] == 2:
            user_bytes = proxy["user"].encode("utf-8")
            pwd_bytes = proxy["pwd"].encode("utf-8")
            sock.sendall(b"\x05" + bytes([len(user_bytes)]) + user_bytes +
                         bytes([len(pwd_bytes)]) + pwd_bytes)
            auth_reply = sock.recv(2)
            if len(auth_reply) < 2 or auth_reply[1] != 0:
                raise IOError("SOCKS5 账号密码认证失败")
        try:
            host_bytes = host.encode("idna")
        except Exception:
            host_bytes = host.encode("utf-8")
        sock.sendall(b"\x05\x01\x00\x03" + bytes([len(host_bytes)]) + host_bytes +
                     port.to_bytes(2, "big"))
        head = sock.recv(4)
        if len(head) < 4 or head[1] != 0:
            raise IOError("SOCKS5 连接被拒绝")
        if head[3] == 1:
            sock.recv(6)
        elif head[3] == 3:
            length = sock.recv(1)
            if length:
                sock.recv(length[0] + 2)
        elif head[3] == 4:
            sock.recv(18)
        return sock
    except Exception:
        try:
            sock.close()
        except Exception:
            pass
        raise


def _proxy_socket(host, port, proxy_url, timeout=15):
    proxy = _parse_proxy_url(proxy_url)
    if not proxy:
        return socket.create_connection((host, port), timeout=timeout)
    if proxy["scheme"].startswith("socks"):
        return _socks5_connect(proxy, host, port, timeout=timeout)
    sock = socket.create_connection((proxy["host"], proxy["port"]), timeout=timeout)
    try:
        request = "CONNECT %s:%d HTTP/1.1\r\nHost: %s:%d\r\n" % (host, port, host, port)
        if proxy["user"]:
            credential = base64.b64encode(
                ("%s:%s" % (proxy["user"], proxy["pwd"])).encode("utf-8")).decode()
            request += "Proxy-Authorization: Basic %s\r\n" % credential
        request += "User-Agent: ios-old-app-downloader\r\nProxy-Connection: keep-alive\r\n\r\n"
        sock.sendall(request.encode("latin1"))
        data = b""
        while b"\r\n\r\n" not in data and len(data) < 65536:
            chunk = sock.recv(4096)
            if not chunk:
                break
            data += chunk
        first_line = data.split(b"\r\n")[0].decode("latin1", "replace")
        if " 200 " not in first_line:
            raise IOError("代理拒绝连接：%s" % first_line[:70])
        return sock
    except Exception:
        try:
            sock.close()
        except Exception:
            pass
        raise


_DIAG_PLIST = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
    '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">'
    '<plist version="1.0"><dict>'
    '<key>appleId</key><string>probe@example.com</string>'
    '<key>password</key><string>probe</string>'
    '<key>attempt</key><string>1</string>'
    '<key>guid</key><string>0000000000000000000000000000000000000000</string>'
    '</dict></plist>'
)


def _diag_request(host, path, proxy_url, method="GET", body=None, timeout=15):
    sock = _proxy_socket(host, 443, proxy_url, timeout=timeout)
    try:
        context = ssl.create_default_context()
        sock = context.wrap_socket(sock, server_hostname=host)
        payload = (body or "").encode("utf-8")
        header = "%s %s HTTP/1.1\r\nHost: %s\r\n" % (method, path, host)
        header += ("User-Agent: Configurator/2.15 (Macintosh; OS X 12.6; 16G29) "
                   "AppleWebKit/2603.1.30.0.1\r\n")
        header += "Accept: */*\r\n"
        if payload:
            header += "Content-Type: application/x-www-form-urlencoded\r\n"
            header += "Content-Length: %d\r\n" % len(payload)
        header += "Connection: close\r\n\r\n"
        sock.settimeout(timeout)
        sock.sendall(header.encode("latin1") + payload)
        data = b""
        while b"\r\n\r\n" not in data and len(data) < 65536:
            chunk = sock.recv(8192)
            if not chunk:
                break
            data += chunk
        head_text = data.partition(b"\r\n\r\n")[0]
        lines = head_text.split(b"\r\n")
        status = 0
        if lines:
            parts = lines[0].split()
            if len(parts) >= 2:
                try:
                    status = int(parts[1])
                except Exception:
                    status = 0
        headers = {}
        for line in lines[1:]:
            if b":" in line:
                key, value = line.split(b":", 1)
                headers[key.strip().lower().decode("latin1", "replace")] = \
                    value.strip().decode("latin1", "replace")
        return status, headers
    finally:
        try:
            sock.close()
        except Exception:
            pass


_DIAG_TARGETS = (
    ("商店配置 bag", "init.itunes.apple.com", "/bag.xml", "GET", None),
    ("认证端点（传统）", "buy.itunes.apple.com",
     "/WebObjects/MZFinance.woa/wa/authenticate", "POST", _DIAG_PLIST),
    ("认证端点（新版）", "auth.itunes.apple.com",
     "/auth/v1/native/fast/", "POST", _DIAG_PLIST),
    ("应用查询接口", "itunes.apple.com", "/lookup?id=310633997&country=US", "GET", None),
)


def diagnose_apple_network(proxy_url="", cancel=None):
    results = []
    for label, host, path, method, body in _DIAG_TARGETS:
        if cancel is not None and cancel.is_set():
            break
        started = time.time()
        try:
            status, headers = _diag_request(host, path, proxy_url,
                                            method=method, body=body, timeout=5)
            results.append({
                "label": label, "host": host, "status": status,
                "ms": int((time.time() - started) * 1000),
                "location": headers.get("location", ""), "error": "",
            })
        except Exception as exc:
            results.append({
                "label": label, "host": host, "status": 0,
                "ms": int((time.time() - started) * 1000),
                "location": "", "error": str(exc),
            })
    return results


def _diag_conclusion(results):
    mapped = {}
    for item in results:
        mapped[item["label"]] = item
    bag = mapped.get("商店配置 bag")
    legacy = mapped.get("认证端点（传统）")
    native = mapped.get("认证端点（新版）")
    lookup = mapped.get("应用查询接口")

    blocked_status = (204, 301, 404, 503)
    if all(item["error"] for item in results):
        return ("blocked", localized(
            "当前网络完全无法连通 Apple 服务。\n请检查：① 代理地址与端口是否正确；② 代理软件是否已开启；③ 防火墙是否拦截。",
            "This network cannot reach Apple services.\nCheck the proxy address and port, whether the proxy is running, and whether a firewall is blocking the app."))

    if bag and not bag["error"] and bag["status"] != 200:
        return ("blocked", localized(
            "Apple 商店配置接口返回 HTTP %d，当前网络出口不被 Apple 接受。\n建议更换代理节点（优先选择美国 / 日本 / 香港等海外节点）后重新诊断。",
            "Apple's store configuration endpoint returned HTTP %d, so this network exit was not accepted.\nTry another proxy route and run the check again.") % bag["status"])

    auth_ok = False
    if legacy and not legacy["error"]:
        if legacy["status"] in (200, 302) or legacy["location"]:
            auth_ok = True
    if native and not native["error"] and native["status"] in (200, 302):
        auth_ok = True

    if auth_ok:
        detail = []
        if legacy and legacy["status"] == 302 and legacy["location"]:
            detail.append("传统认证端点已正常返回跳转地址")
        if native and native["status"] in (200, 302):
            detail.append("新版认证端点响应正常")
        suffix = ("（%s）" % "、".join(detail)) if detail else ""
        suffix_en = (" (%s)" % ", ".join(
            "legacy sign-in endpoint returned a redirect" if "传统" in item else
            "native sign-in endpoint responded normally" for item in detail)) if detail else ""
        return ("ok", localized(
            "网络检查通过，Apple 登录认证链路可用%s。\n可以直接回到主界面登录；若仍失败，多为账号本身需要验证码或条款确认。" % suffix,
            "Network check passed; Apple sign-in is reachable%s.\nReturn to the main window and sign in. If it still fails, the account may need a code or terms confirmation." % suffix_en))

    rejected = []
    for item in (legacy, native):
        if item and not item["error"] and item["status"] in blocked_status:
            rejected.append("%s HTTP %d" % (item["host"], item["status"]))
    if rejected:
        return ("blocked", localized(
            "Apple 认证服务拒绝了当前网络出口：%s。\n这正是登录报「something went wrong」/「failed to retrieve redirect location」的原因。\n\n解决办法：在上方「代理」里填入一个海外代理节点（美国 / 日本 / 新加坡等），保存后重新诊断，直到这里显示「认证端点」正常，再登录。",
            "Apple's sign-in service rejected this network exit: %s.\nThis causes errors such as \"something went wrong\" or \"failed to retrieve redirect location\".\n\nUse a working overseas proxy route, run the check again, and sign in after the endpoint passes.") % ", ".join(rejected))

    if lookup and lookup["error"]:
        return ("blocked", localized("应用查询接口无法连通（%s）。\n请更换代理节点后重新诊断。",
                                     "The app lookup API is unreachable (%s).\nTry another proxy route and run the check again.") % lookup["error"])

    return ("warning", localized("各端点响应存在异常，建议更换代理节点后重新诊断；若多次仍失败，请把诊断结果截图反馈。",
                                 "Some endpoints responded unexpectedly. Try another proxy route and run the check again; if it still fails, share a screenshot of the result."))


def _ipatool_command(args):
    return _ENGINE_SESSION.command(IPATOOL_PATH, list(args))


def _clear_runtime_auth(revoke=True):
    # The official Windows engine uses a file keychain in our per-run home.
    # Removing that home removes credentials AND cookies without a network call.
    _clear_login_challenge_proxy()
    try:
        _ENGINE_SESSION.clear_credentials()
        return True
    except Exception as exc:
        _diagnostic("auth_session_cleanup_exception", repr(exc))
        return False


def _shutdown_engine():
    for worker in list(_ACTIVE_TOOL_WORKERS):
        worker.stop()
    _ENGINE_SESSION.terminate_all()
    for worker in list(_ACTIVE_TOOL_WORKERS):
        try:
            worker.wait(1500)
        except RuntimeError:
            pass
    _clear_runtime_auth()


atexit.register(_shutdown_engine)


def _ipatool_env(for_login=False, use_proxy=True, proxy=None):
    _check_custom_http_proxy()
    if proxy is None:
        proxy = _resolve_proxy(use_proxy)
    return _ENGINE_SESSION.environment(_http_proxy_for_ipatool(proxy))


def _json_records(text):
    yield from _engine_json_records(text or "")


def _auth_result(rc, out):
    return _engine_auth_result(rc, out)


def _is_retryable_login_error(out):
    low = (out or "").lower()
    if _is_transient_apple_edge_error(out):
        return True
    return any(k in low for k in (
        "unexpected eof", "eof occurred", "connection reset", "connection refused",
        "connection closed", "timed out", "timeout", "network is unreachable",
        "no such host", "tls handshake", "ssl error", "failed to fetch bag",
        "failed to establish a sap signing session", "failed to retrieve redirect",
        "empty response", "empty or non-plist body", "http 408", "http 409",
        "http 425", "http 429", "http 500", "http 502", "http 503", "http 504",
    )) or not low.strip()




def _friendly_auth_error(out):
    text = _log_output((out or "").strip())
    messages = []
    for record in _json_records(text):
        if isinstance(record, dict):
            value = str(record.get("error") or record.get("message") or "").strip()
            if value.lower().startswith("preparing authentication"):
                continue
            if value and value not in messages:
                messages.append(value)
    detail = "\n".join(messages)[-1600:] if messages else text[-1600:]
    low = detail.lower()
    if "manual app store terms review required" in low:
        return localized("需本人到苹果官方 App Store 阅读并决定是否接受条款，本工具没有代为同意。", "Review the terms yourself in the official App Store. This tool has not accepted them.")
    if "download apple root" in low:
        return localized(
            "准备认证失败：Apple 官方根证书下载未完成，尚未完成账号密码验证。\n"
            "新版已内置经校验的认证证书，无需手动安装系统证书；请确认已运行最新成品。",
            "Authentication setup failed while obtaining Apple's root certificate; account verification has not completed.\n"
            "The current build bundles its verified certificate privately and needs no system certificate installation.")
    if any(word in low for word in ("not logged in", "no account", "could not find account", "no such file")):
        return localized("当前尚未登录，或本次会话已被清理。", "Not signed in, or this session was cleared.")
    if any(word in low for word in ("signed authentication request", "no usable authentication response",
                                    "redirect location", "something went wrong")):
        return localized(
            "Apple 认证没有完成；仅凭此错误不能确定是账号、网络还是认证协议的问题。\n%s",
            "Apple authentication did not complete; this error alone cannot identify an account, network, or protocol cause.\n%s") % detail
    return detail or localized("没有收到可确认的登录结果，请重新尝试。",
                               "No confirmable sign-in result was received. Try again.")


def _is_transient_apple_edge_error(out):
    low = (out or "").lower()
    if re.search(r"http[)\s:]*\s*(204|301|302|307|404|429|500|502|503|504)", low):
        return True
    if re.search(r"\b(204|301|302|404|500|502|503|504)\b[^\n]{0,24}(forbidden|not found|"
                 r"unavailable|no content|moved permanently|bad gateway)", low):
        return True
    return any(k in low for k in (
        "empty or non-plist body",
        "failed to retrieve redirect location",
        "authentication edge returned no account response",
        "invalid type: string \"<html>\"",
        "expected a map",
        "something went wrong"))


def _log_output(out, secrets=()):
    # Sanitize logs only: structured account data is not a diagnostic.
    value = _redact_engine_output(out, secrets)
    value = re.sub(r'("(?:email|accountName|appleId|phone(?:Number)?|name)"\s*:\s*)"(?:(?:[^"\\])|(?:\\.))*"', r'\1"***"', value, flags=re.I)
    value = re.sub(r"[\w.+-]+@[\w.-]+", "***", value)
    return re.sub(r"(?<![\w])\+?\d[\d .()-]{5,}\d(?![\w])", "***", value)


def _redact_engine_output(out, secrets=()):
    return _engine_redact_output(out, secrets)


def run_tool(args, timeout=120, proxy=None, cancel=None, progress=None):
    deadline = time.monotonic() + timeout
    if not IPATOOL_PATH or not os.path.exists(IPATOOL_PATH):
        return -1, "ipatool.exe not found"
    try:
        _check_custom_http_proxy()
    except ValueError as exc:
        return -3, str(exc)
    args = list(args)
    command = _ipatool_command(args)
    is_login = args[:2] == ["auth", "login"]
    has_auth_code = is_login and "--auth-code" in args
    secrets = []
    for flag in ("--password", "--auth-code"):
        if flag in args and args.index(flag) + 1 < len(args):
            secrets.append(args[args.index(flag) + 1])
    if proxy is not None:
        routes = [proxy]
    elif has_auth_code:
        challenge = _get_login_challenge_proxy()
        routes = [challenge if challenge is not None else _resolve_proxy()]
    elif is_login:
        routes = _candidate_proxies() or [""]
    else:
        routes = [_resolve_proxy()]
    if is_login:
        _LAST_LOGIN_ROUTES[:] = []
    # One total deadline includes waiting for another CLI operation and routes.
    acquired = False
    try:
        while is_login and not has_auth_code and _AUTH_RESET_PENDING.is_set():
            if cancel and cancel.is_set():
                return -4, "login cancelled"
            if time.monotonic() >= deadline:
                return -2, "timeout waiting for previous sign-in cleanup"
            if cancel is not None:
                cancel.wait(0.1)
            else:
                time.sleep(0.1)
        while not acquired:
            if cancel and cancel.is_set():
                return -4, "login cancelled"
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return -2, "timeout waiting for authentication component"
            acquired = IPATOOL_PROCESS_LOCK.acquire(timeout=min(0.2, remaining))
        if is_login and not has_auth_code:
            # Explicit password sign-in must not reuse this process's previous
            # cookies/account. Keep state only for the matching code continuation.
            try:
                _ENGINE_SESSION.clear_credentials()
                _clear_login_challenge_proxy()
            except Exception:
                return -3, localized(
                    "无法清理上次的本地登录状态，本次登录已停止。请完全退出软件后重试。",
                    "Previous local sign-in state could not be cleared. Sign-in was stopped; fully exit the app and retry.")
        last_rc, last_out = -3, ""
        for index, route in enumerate(routes):
            if cancel and cancel.is_set():
                return -4, "login cancelled"
            if is_login:
                _LAST_LOGIN_ROUTES.append(route)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return -2, "timeout after %ss" % timeout
            # Initial runtime downloads may need more than a minute. Retry a
            # different route only on a returned error, within the same budget.
            budget = remaining
            try:
                env = _ipatool_env(for_login=is_login, proxy=route)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return -2, "timeout preparing authentication component"
                execute_args = (command, env, min(budget, remaining), cancel)
                if progress:
                    def report(line):
                        progress(_log_output(line, secrets))
                    rc, out = _ENGINE_SESSION.execute(*execute_args, on_output=report)
                else:
                    rc, out = _ENGINE_SESSION.execute(*execute_args)
            except Exception as exc:
                rc, out = -3, str(exc)
            out = _redact_engine_output(re.sub(r"\x1b\[[0-9;]*m", "", out).strip(), secrets)
            last_rc, last_out = rc, out
            if rc == -4:
                return rc, out
            if is_login:
                logged, needs_code, _ = _auth_result(rc, out)
                if needs_code or logged:
                    _set_login_challenge_proxy(route)
                    return rc, out
                # Never replay a submitted verification code on a new route.
                if not has_auth_code and index + 1 < len(routes) and (
                        rc == -2 or _is_retryable_login_error(out)):
                    continue
                if not has_auth_code:
                    _clear_login_challenge_proxy()
            return rc, out
        return last_rc, last_out or "登录请求未完成"
    finally:
        if acquired:
            IPATOOL_PROCESS_LOCK.release()


def check_login_status(ipatool_path=None):
    """"""
    tool = ipatool_path or IPATOOL_PATH
    if not tool or not os.path.exists(tool):
        return False, ""
    if tool != IPATOOL_PATH:
        return False, ""
    rc, out = run_tool(["auth", "info", "--format", "json"], timeout=60)
    logged, _, who = _auth_result(rc, out)
    return logged, ((who or "Apple ID") if logged else "")

# ─────────────────────────────────────────────
# ─────────────────────────────────────────────
class WorkerSignals(QObject):
    progress = pyqtSignal(int, int)
    result_line = pyqtSignal(str)
    finished = pyqtSignal()
    error = pyqtSignal(str)
    data = pyqtSignal(object)

class ToolWorker(QThread):
    done = pyqtSignal(int, str)
    progress = pyqtSignal(str)

    def __init__(self, args, timeout=60, proxy=None):
        super().__init__()
        self.args = args
        self.timeout = timeout
        self.proxy = proxy
        self._cancel = threading.Event()

    def stop(self):
        self._cancel.set()

    def run(self):
        try:
            rc, out = run_tool(self.args, timeout=self.timeout, proxy=self.proxy,
                               cancel=self._cancel, progress=self.progress.emit)
        except Exception as exc:
            _diagnostic("tool_worker_exception", repr(exc))
            rc, out = -3, str(exc)
        self.args = []
        self.done.emit(rc, out)


class AuthCleanupWorker(QThread):
    """Clear a cancelled challenge after its CLI has stopped; never block Qt."""
    done = pyqtSignal(int, str)

    def stop(self):
        pass  # Cleanup must finish even when its settings dialog is closed.

    def run(self):
        acquired = False
        try:
            acquired = IPATOOL_PROCESS_LOCK.acquire(timeout=10)
            if not acquired:
                self.done.emit(-2, localized("登录清理超时，请完全退出软件后重试。",
                                             "Sign-in cleanup timed out. Fully exit the app and retry."))
                return
            cleaned = _clear_runtime_auth()
        finally:
            if acquired:
                IPATOOL_PROCESS_LOCK.release()
            _AUTH_RESET_PENDING.clear()
        self.done.emit(0 if cleaned else -3, "" if cleaned else localized(
            "登录状态未能清理，请完全退出软件后重试。",
            "Sign-in state could not be cleared. Fully exit the app and retry."))


class NetworkDiagWorker(QThread):
    done = pyqtSignal(object)

    def __init__(self):
        super().__init__()
        self._cancel = threading.Event()

    def stop(self):
        self._cancel.set()

    def run(self):
        try:
            results = diagnose_apple_network(_resolve_proxy(), cancel=self._cancel)
        except Exception as exc:
            results = [{
                "label": "诊断异常", "host": "", "status": 0, "ms": 0,
                "location": "", "error": str(exc),
            }]
        if not self._cancel.is_set():
            self.done.emit(results)


class SearchWorker(QThread):
    def __init__(self, keyword, country="cn", limit=5):
        super().__init__()
        self.keyword = keyword
        self.country = country
        self.limit = limit
        self.signals = WorkerSignals()
        self._cancel = threading.Event()

    def stop(self):
        self._cancel.set()

    def run(self):
        try:
            self.signals.progress.emit(0, 1)
            apps = api_search_apps(self.keyword, self.country, limit=self.limit, cancel=self._cancel)
            if self._cancel.is_set():
                return
            targets = [a for a in apps if a.get("icon_100")]
            for a in apps:
                a["icon_bytes"] = None
            if targets:
                with ThreadPoolExecutor(
                        max_workers=min(8, len(targets)),
                        thread_name_prefix="app-icon") as pool:
                    futures = {
                        pool.submit(_get_cached_icon, a.get("icon_100"), self._cancel): a
                        for a in targets
                    }
                    for future in as_completed(futures):
                        if self._cancel.is_set():
                            for pending in futures:
                                pending.cancel()
                            break
                        app = futures[future]
                        try:
                            app["icon_bytes"] = future.result()
                        except Exception:
                            app["icon_bytes"] = None
            if not self._cancel.is_set():
                self.signals.data.emit(apps)
        except Exception as e:
            if not self._cancel.is_set():
                import traceback
                _diagnostic("search_exception", traceback.format_exc())
                self.signals.error.emit(str(e))
        finally:
            self.signals.finished.emit()

class HistoryWorker(QThread):
    def __init__(self, app_id, mode="local", bundle_identifier="",
                 allow_auto_purchase=False):
        super().__init__()
        self.app_id = app_id
        self.mode = mode
        self.bundle_identifier = bundle_identifier
        self.allow_auto_purchase = allow_auto_purchase
        self.signals = WorkerSignals()
        self._cancel = threading.Event()

    def stop(self):
        self._cancel.set()

    def run(self):
        try:
            if self.mode == "apple":
                rows = api_fetch_history_apple(
                    self.app_id, self.bundle_identifier, self.allow_auto_purchase, cancel=self._cancel)
            else:
                rows = api_fetch_history_local(self.app_id, cancel=self._cancel)
            if not self._cancel.is_set():
                self.signals.data.emit(rows)
        except Exception as e:
            if not self._cancel.is_set():
                self.signals.error.emit(str(e))
        finally:
            self.signals.finished.emit()

class DownloadWorker(QThread):
    progress = pyqtSignal(str)
    progress_pct = pyqtSignal(int)
    task_update = pyqtSignal(str, object)
    finished = pyqtSignal(object)
    error = pyqtSignal(str)

    def __init__(self, email, task):
        super().__init__()
        self.email = email
        self.task = task
        self._stop_requested = threading.Event()
        self._proc_lock = threading.Lock()
        self._action = ""
        self._proc = None
        self._last_activity = time.monotonic()

    def pause(self):
        self._action = "paused"
        self._stop_process()

    def cancel(self):
        self._action = "cancelled"
        self._stop_process()

    def _stop_process(self):
        self._stop_requested.set()
        with self._proc_lock:
            proc = self._proc
            if proc and proc.poll() is None:
                try:
                    proc.terminate()
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass

    def run(self):
        q = self.task
        task_id = q["id"]
        result = {"id": task_id, "ok": False, "status": "failed", "path": q["out"],
                  "name": q.get("name", ""), "version": q.get("version", ""), "reason": ""}
        try:
            os.makedirs(os.path.dirname(q["out"]) or ".", exist_ok=True)
            existing = self._current_size(q)
            total = int(q.get("total") or 0)
            free = shutil.disk_usage(os.path.dirname(q["out"]) or ".").free
            remaining = max(0, total - existing) if total else 512 * 1024 * 1024
            reserve = max(64 * 1024 * 1024, min(256 * 1024 * 1024, int(total * 0.05))) if total else 0
            if free < remaining + reserve:
                need = remaining + reserve
                result["reason"] = localized(
                    "磁盘空间不足：当前可用 %s，本任务至少需要 %s。",
                    "Not enough disk space: %s is available, but this task needs at least %s.") % (
                        format_transfer_size(free), format_transfer_size(need))
                self.task_update.emit(task_id, {"status": "failed", "error": result["reason"]})
                self.progress.emit("[FAIL] " + result["reason"])
                self.finished.emit(result)
                return

            self.progress.emit("[START] %s %s ..." % (q.get("name", ""), q.get("version", "")))
            self.task_update.emit(task_id, {"status": "downloading", "error": ""})
            args = [
                "download",
                "--app-id", str(q["app_id"]),
                "--bundle-identifier", q["bundle"],
                "--external-version-id", str(q["version_id"]),
                "--platform", "iphone",
                "--output", q["out"],
                "--format", "json",
                "--non-interactive",
            ]
            status, reason = self._stream(q, args)
            result["status"] = status
            result["ok"] = status == "completed"
            result["reason"] = reason
        except Exception as e:
            result["reason"] = str(e)
            self.task_update.emit(task_id, {"status": "failed", "error": str(e)})
            self.error.emit(str(e))
        self.finished.emit(result)

    @staticmethod
    def _candidate_paths(q):
        # The official engine downloads into .tmp before applying IPA patches.
        return (q["out"] + ".tmp", q["out"] + ".part", q["out"])

    def _current_size(self, q):
        for path in self._candidate_paths(q):
            try:
                if os.path.isfile(path):
                    return os.path.getsize(path)
            except OSError:
                pass
        return 0

    def _stream(self, q, args):
        if self._stop_requested.is_set():
            return self._action or "cancelled", ""
        env = _ipatool_env(for_login=False)
        command = _ipatool_command(args)
        with self._proc_lock:
            if self._stop_requested.is_set():
                return self._action or "cancelled", ""
            proc = _ENGINE_SESSION.launch(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, env=env, text=True,
                                    encoding="utf-8", errors="replace", bufsize=1)
            self._proc = proc
        self._last_activity = time.monotonic()
        stall_timeout = 600
        monitor_stop = threading.Event()
        output_lines = []

        def _monitor_file():
            started = time.monotonic()
            last_t = started
            last_size = self._current_size(q)
            speed = 0.0
            while not monitor_stop.wait(0.5):
                now = time.monotonic()
                size = self._current_size(q)
                delta_t = max(0.001, now - last_t)
                if size > last_size:
                    instant = (size - last_size) / delta_t
                    speed = instant if speed <= 0 else (speed * 0.65 + instant * 0.35)
                    self._last_activity = now
                elif size < last_size:
                    speed = 0.0
                total = int(q.get("total") or 0)
                percent = min(99, int(size * 100 / total)) if total > 0 else -1
                eta = int((total - size) / speed) if total > size and speed > 1 else -1
                self.task_update.emit(q["id"], {
                    "status": "downloading", "downloaded": size, "total": total,
                    "speed": speed, "percent": percent,
                    "elapsed": int(now - started), "eta": eta,
                })
                if percent >= 0:
                    self.progress_pct.emit(percent)
                if proc.poll() is None and now - self._last_activity > stall_timeout:
                    self._action = "timeout"
                    self._stop_process()
                    self.progress.emit(localized("[TIMEOUT] 10 分钟没有收到数据，已停止本任务。",
                                                 "[TIMEOUT] No data was received for 10 minutes; this task was stopped."))
                    return
                last_t, last_size = now, size

        monitor = threading.Thread(target=_monitor_file, daemon=True)
        monitor.start()
        try:
            for raw in iter(lambda: proc.stdout.readline(65536), ""):
                piece = _log_output(raw.strip())
                if piece:
                    self._last_activity = time.monotonic()
                    output_lines.append(piece)
                    if len(output_lines) > 80:
                        del output_lines[:20]
                    m = re.search(r"(\d{1,3})\s*%", piece)
                    if m:
                        self.progress_pct.emit(int(m.group(1)))
                        continue
                    if not re.fullmatch(r"[\s\W]+", piece):
                        self.progress.emit(piece)
            rc = proc.wait()
        finally:
            monitor_stop.set()
            try:
                if proc.poll() is None:
                    try:
                        proc.kill()
                    except OSError:
                        pass
                    proc.wait(timeout=5)
            finally:
                try:
                    proc.stdout.close()
                finally:
                    monitor.join(timeout=2)
                    with self._proc_lock:
                        self._proc = None
        ok = rc == 0 and _is_valid_ipa(q["out"], q.get("bundle", ""))
        if ok:
            self.progress.emit("[OK] %s" % q["out"])
            self.progress_pct.emit(100)
            final_size = os.path.getsize(q["out"])
            self.task_update.emit(q["id"], {"status": "completed", "downloaded": final_size,
                                             "total": final_size, "speed": 0.0,
                                             "percent": 100, "eta": 0, "error": ""})
            return "completed", ""
        if self._action == "paused":
            self.task_update.emit(q["id"], {"status": "paused", "speed": 0.0})
            return "paused", ""
        if self._action == "cancelled":
            self.task_update.emit(q["id"], {"status": "cancelled", "speed": 0.0})
            return "cancelled", ""

        combined = "\n".join(output_lines)
        low = combined.lower()
        if "manual app store terms review required" in low:
            reason = _friendly_auth_error(combined)
        elif "license is required" in low or "license required" in low:
            reason = localized("此账号尚无该应用的许可。请在官方 App Store 自行决定是否获取，再返回重试。本工具不会代领许可或同意条款。",
                               "This account does not own the app. Open the official App Store to review and obtain it yourself, then retry. No license or terms were accepted by this tool.")
        elif "os error 112" in low or "存储空间不足" in combined or "磁盘空间不足" in combined:
            reason = localized("磁盘空间不足，未能写完 IPA。请更换下载目录或释放空间后继续。",
                               "There is not enough disk space to finish the IPA. Change the download folder or free space, then retry.")
        elif self._action == "timeout":
            reason = localized("下载长时间没有收到数据，请检查网络或代理后继续。",
                               "No data was received for a long time. Check the network or proxy, then retry.")
        elif rc == 0:
            reason = localized("下载组件已结束，但文件不是有效的目标 IPA，请重试。",
                               "The component finished, but the file is not a valid IPA for this app. Retry the download.")
        else:
            reason = localized("下载失败（返回码 %s）。%s",
                               "Download failed (return code %s). %s") % (rc, output_lines[-1] if output_lines else "")
        self.progress.emit("[FAIL] %s %s：%s" % (q.get("name", ""), q.get("version", ""), reason))
        self.progress_pct.emit(0)
        self.task_update.emit(q["id"], {"status": "failed", "speed": 0.0, "error": reason})
        return "failed", reason

# ─────────────────────────────────────────────
# ─────────────────────────────────────────────
class TransparentMacWindow(QMainWindow):
    RESIZE_MARGIN = 7

    def __init__(self):
        super().__init__()
        self.current_app = None
        self.download_queue = []
        self.search_results = []
        self.history_rows = []
        self.history_mode = "apple"
        self._resizing = False
        self._resize_edge = None
        self._resize_start_pos = QPoint()
        self._resize_start_geom = QRect()
        self.dragging = False
        self.drag_start = QPoint()
        self.worker = None
        self._content_workers = set()
        self._search_generation = 0
        self._history_generation = 0
        self.download_monitor = None
        self._download_workers = {}
        self._download_session_ids = set()
        self._download_max_parallel = 10
        self.logged_in = False
        self._startup_login_tip = False
        self._threads = []
        self._pre_check_busy = False
        self._setup_window()
        self._setup_tray()
        self._init_ui()

    def _arm_startup_login_tip(self):
        self._startup_login_tip = True

    def _show_startup_login_tip(self):
        if not self._startup_login_tip or self.logged_in:
            return
        self._startup_login_tip = False
        MacStyleMessageBox(
            self, title=tr("startup_title"), message=startup_login_message(),
            icon_type="info", rich_message=True).exec()

    def _setup_window(self):
        self.setWindowTitle(tr("window_title"))
        self.setMinimumSize(820, 600)
        self.resize(WINDOW_WIDTH, WINDOW_HEIGHT)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowIcon(get_app_icon())
        self._first_show = True

    def showEvent(self, event):
        super().showEvent(event)
        if self._first_show:
            self._first_show = False
            QTimer.singleShot(100, self._bring_to_front)

    def _bring_to_front(self):
        self.raise_()
        self.activateWindow()

    def _setup_tray(self):
        try:
            self.tray_icon = QSystemTrayIcon(self)
            self.tray_icon.setIcon(get_app_icon())
            self.tray_icon.setToolTip(tr("tray_tip"))
            menu = QMenu()
            menu.addAction(tr("show_window"), self._show_normal)
            menu.addAction(tr("exit"), self._exit_app)
            self.tray_icon.setContextMenu(menu)
            self.tray_icon.show()
        except Exception:
            self.tray_icon = None

    def _detect_edge(self, pos):
        m = self.RESIZE_MARGIN
        parts = []
        if pos.y() < m:
            parts.append("top")
        if pos.y() > self.height() - m:
            parts.append("bottom")
        if pos.x() < m:
            parts.append("left")
        if pos.x() > self.width() - m:
            parts.append("right")
        return "_".join(parts) if parts else None

    _CURSOR_MAP = {
        "left": Qt.CursorShape.SizeHorCursor, "right": Qt.CursorShape.SizeHorCursor,
        "top": Qt.CursorShape.SizeVerCursor, "bottom": Qt.CursorShape.SizeVerCursor,
        "top_left": Qt.CursorShape.SizeFDiagCursor, "bottom_right": Qt.CursorShape.SizeFDiagCursor,
        "top_right": Qt.CursorShape.SizeBDiagCursor, "bottom_left": Qt.CursorShape.SizeBDiagCursor,
    }

    def _apply_edge_cursor(self, edge):
        if edge and edge in self._CURSOR_MAP:
            self.setCursor(self._CURSOR_MAP[edge])
        else:
            self.unsetCursor()

    def _do_resize(self, global_pos):
        delta = global_pos - self._resize_start_pos
        geom = QRect(self._resize_start_geom)
        if "left" in self._resize_edge:
            nl = geom.left() + delta.x()
            if nl > geom.right() - self.minimumWidth() + 1:
                nl = geom.right() - self.minimumWidth() + 1
            geom.setLeft(nl)
        if "right" in self._resize_edge:
            nr = geom.right() + delta.x()
            if nr < geom.left() + self.minimumWidth() - 1:
                nr = geom.left() + self.minimumWidth() - 1
            geom.setRight(nr)
        if "top" in self._resize_edge:
            nt = geom.top() + delta.y()
            if nt > geom.bottom() - self.minimumHeight() + 1:
                nt = geom.bottom() - self.minimumHeight() + 1
            geom.setTop(nt)
        if "bottom" in self._resize_edge:
            nb = geom.bottom() + delta.y()
            if nb < geom.top() + self.minimumHeight() - 1:
                nb = geom.top() + self.minimumHeight() - 1
            geom.setBottom(nb)
        self.setGeometry(geom)

    def _show_normal(self):
        self.show()
        self.raise_()
        self.activateWindow()

    def _exit_app(self):
        if getattr(self, "_closing", False):
            return
        self._closing = True
        for dialog in self.findChildren(SettingsDialog):
            dialog.reject()
        self._stop_content_worker()
        self._exit_workers = list(set(self._content_workers) | set(self._threads) |
                                  set(_ACTIVE_TOOL_WORKERS) | set(self._download_workers.values()))
        for worker in list(self._content_workers):
            worker.stop()
        for worker in list(self._download_workers.values()):
            worker.cancel()
        if self.tray_icon:
            self.tray_icon.hide()
        _shutdown_engine()
        self._finish_exit()

    def _finish_exit(self):
        # Never destroy a QThread still inside a network call. Cancellation is
        # cooperative; keep the Qt loop alive until the last worker returns.
        for worker in self._exit_workers:
            try:
                if worker.isRunning():
                    QTimer.singleShot(100, self._finish_exit)
                    return
            except RuntimeError:
                pass  # The finished callback already deleted this Qt object.
        QApplication.quit()

    def _stop_content_worker(self):
        """Stop an active search/history worker without blocking the UI thread."""
        self._search_generation += 1
        self._history_generation += 1
        worker = self.worker
        self.worker = None
        if hasattr(self, "search_btn"):
            self.search_btn.setEnabled(True)
        if hasattr(self, "history_load_btn"):
            self.history_load_btn.setEnabled(True)
        if worker is None:
            return
        try:
            worker.stop()
        except Exception:
            pass
        try:
            worker.quit()
        except Exception:
            pass

    def _track_content_worker(self, worker):
        self._content_workers.add(worker)

        def cleanup():
            self._content_workers.discard(worker)
            worker.deleteLater()

        worker.finished.connect(cleanup)

    def closeEvent(self, event):
        dlg = MacStyleMessageBox(self, title=tr("confirm_exit_title"), message=tr("confirm_exit_message"),
                                 icon_type="question", buttons=[tr("ok"), tr("cancel")])
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._exit_app()
        event.ignore()

    def _init_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)

        self.gradient_frame = GradientFrame()
        frame_layout = QVBoxLayout(self.gradient_frame)
        frame_layout.setContentsMargins(0, 0, 0, 0)

        title_bar = QHBoxLayout()
        title_bar.setContentsMargins(20, 15, 20, 0)
        self.app_title = QLabel(tr("app_title"))
        self.app_title.setStyleSheet("QLabel{font-size:20px;font-weight:bold;color:#333;background:transparent;}")
        title_bar.addWidget(self.app_title)
        title_bar.addStretch()
        self.login_status_lbl = QLabel(tr("not_logged"))
        self.login_status_lbl.setStyleSheet(
            "QLabel{font-size:12px;color:#666;background:rgba(255,255,255,70);"
            "border-radius:8px;padding:4px 10px;}")
        title_bar.addWidget(self.login_status_lbl)
        self.settings_btn = ControlButton("⚙", tr("settings_tip"))
        self.settings_btn.clicked.connect(self._open_settings)
        title_bar.addWidget(self.settings_btn)
        self.min_btn = ControlButton("-", tr("minimize"))
        self.min_btn.clicked.connect(self.showMinimized)
        self.close_btn = ControlButton("×", tr("close"))
        self.close_btn.clicked.connect(self.close)
        title_bar.addWidget(self.min_btn)
        title_bar.addWidget(self.close_btn)
        frame_layout.addLayout(title_bar)

        nav = QHBoxLayout()
        nav.setContentsMargins(20, 8, 20, 0)
        nav.setSpacing(8)
        self.nav_btns = []
        nav.setSpacing(14)
        for i, key in enumerate(["tab_search", "tab_history", "tab_download", "tab_install"]):
            name = tr(key)
            b = QPushButton(name)
            b.setProperty("i18n_key", key)
            b.setFixedHeight(36)
            b.setMinimumWidth(90)
            b.setCheckable(True)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(lambda _checked, idx=i: self._switch_tab(idx))
            self.nav_btns.append(b)
            nav.addWidget(b)
        nav.addStretch()
        frame_layout.addLayout(nav)

        self.stack = QStackedWidget()
        self.stack.setStyleSheet("background:transparent;")
        self.stack.addWidget(self._build_search_tab())
        self.stack.addWidget(self._build_history_tab())
        self.stack.addWidget(self._build_download_tab())
        self.stack.addWidget(self._build_install_tab())
        frame_layout.addWidget(self.stack, 1)

        bottom_pad = QWidget()
        bottom_pad.setFixedHeight(10)
        bottom_pad.setStyleSheet("background:transparent;")
        frame_layout.addWidget(bottom_pad)

        main_layout.addWidget(self.gradient_frame)
        self._switch_tab(0)
        self._refresh_login_status()

    def _apply_language(self):
        """Refresh visible static labels after the language selector changes."""
        self.setWindowTitle(tr("window_title"))
        self.app_title.setText(tr("app_title"))
        self.settings_btn.setToolTip(tr("settings_tip"))
        self.min_btn.setToolTip(tr("minimize"))
        self.close_btn.setToolTip(tr("close"))
        for key, button in zip(("tab_search", "tab_history", "tab_download", "tab_install"), self.nav_btns):
            button.setText(tr(key))
        if getattr(self, "tray_icon", None) is not None:
            self.tray_icon.setToolTip(tr("tray_tip"))
            menu = self.tray_icon.contextMenu()
            if menu is not None:
                actions = menu.actions()
                if len(actions) >= 2:
                    actions[0].setText(tr("show_window"))
                    actions[1].setText(tr("exit"))
        if hasattr(self, "search_input"):
            self.search_input.setPlaceholderText(tr("search_placeholder"))
        if hasattr(self, "show_label"):
            self.show_label.setText(tr("show_label"))
        if hasattr(self, "limit_combo"):
            current = self.limit_combo.currentData() or 5
            self.limit_combo.blockSignals(True)
            self.limit_combo.clear()
            for n in [5, 10, 20, 30, 50, 100]:
                self.limit_combo.addItem(limit_name(n), n)
            idx = self.limit_combo.findData(current)
            self.limit_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self.limit_combo.blockSignals(False)
        if hasattr(self, "country_combo"):
            current = self.country_combo.currentData() or "cn"
            self.country_combo.blockSignals(True)
            self.country_combo.clear()
            for code in ("cn", "hk", "mo", "tw", "us", "jp", "gb", "kr", "sg"):
                self.country_combo.addItem(region_name(code), code)
            if self.country_combo.findData(current) < 0:
                self.country_combo.addItem(region_name(current), current)
            idx = self.country_combo.findData(current)
            self.country_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self.country_combo.blockSignals(False)
        if hasattr(self, "search_hint") and not self.search_results:
            self.search_hint.setText(tr("search_flow"))
        if hasattr(self, "history_mode_combo"):
            if hasattr(self, "history_mode_label"):
                self.history_mode_label.setText(tr("history_mode_label"))
            current = self.history_mode_combo.currentData() or "apple"
            self.history_mode_combo.blockSignals(True)
            self.history_mode_combo.clear()
            self.history_mode_combo.addItem(tr("official_versions"), "apple")
            self.history_mode_combo.addItem(tr("login_free_lookup"), "local")
            idx = self.history_mode_combo.findData(current)
            self.history_mode_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self.history_mode_combo.blockSignals(False)
        if hasattr(self, "history_load_btn"):
            self.history_load_btn.setText(tr("load_history"))
        if hasattr(self, "history_select_all_btn"):
            self.history_select_all_btn.setText(tr("select_all"))
        if hasattr(self, "history_invert_btn"):
            self.history_invert_btn.setText(tr("invert"))
        if hasattr(self, "history_enqueue_btn"):
            self.history_enqueue_btn.setText(tr("download_selected"))
        if hasattr(self, "history_app_info") and not self.current_app:
            self.history_app_info.setText(tr("no_app_selected"))
        if hasattr(self, "history_table"):
            self.history_table.setHorizontalHeaderLabels([
                tr("select"), tr("version"), tr("version_id"), tr("size"), tr("updated")])
        if hasattr(self, "download_queue_table"):
            self.download_queue_table.setHorizontalHeaderLabels([
                tr("select"), tr("name"), tr("downloaded_total"), tr("speed"),
                tr("progress"), tr("time_remaining"), tr("actions")])
        if hasattr(self, "download_account_lbl"):
            self.download_account_lbl.setText(
                tr("account_prefix") + (getattr(self, "_last_login_who", "Apple ID")
                                         if self.logged_in else tr("not_logged")))
        if hasattr(self, "login_tip_btn"):
            self.login_tip_btn.setText(tr("login"))
        if hasattr(self, "download_queue_hint_lbl"):
            self.download_queue_hint_lbl.setText(tr("download_queue_hint"))
        if hasattr(self, "download_start_btn"):
            self.download_start_btn.setText(tr("start_all"))
        if hasattr(self, "download_clear_btn"):
            self.download_clear_btn.setText(tr("clear_finished"))
        if hasattr(self, "download_progress"):
            self.download_progress.setFormat(tr("waiting_download"))
        if hasattr(self, "download_queue_table"):
            self._refresh_download_queue()
        if hasattr(self, "install_header_lbl"):
            self.install_header_lbl.setText(tr("install_header") % IPAS_DIR)
        if hasattr(self, "install_open_dir_btn"):
            self.install_open_dir_btn.setText(tr("open_folder"))
        if hasattr(self, "install_delete_btn"):
            self.install_delete_btn.setText(tr("delete_selected"))
        if hasattr(self, "install_clear_btn"):
            self.install_clear_btn.setText(tr("clear_all"))
        if hasattr(self, "install_refresh_btn"):
            self.install_refresh_btn.setText(tr("refresh"))
        if hasattr(self, "install_tip"):
            self.install_tip.setText(tr("install_tip"))
        if hasattr(self, "install_list"):
            self._refresh_install_list()

    def _switch_tab(self, idx):
        for i, b in enumerate(self.nav_btns):
            b.setChecked(i == idx)
            b.setStyleSheet(self._nav_style(i == idx))
        self.stack.setCurrentIndex(idx)

    def _nav_style(self, active):
        if active:
            return ("QPushButton{background:rgba(0,122,255,210);color:#fff;border:none;border-radius:10px;"
                    "font-size:14px;font-weight:600;padding:6px 18px;min-width:70px;outline:none;}")
        return ("QPushButton{background:rgba(255,255,255,60);color:#333;border:1px solid rgba(255,255,255,90);"
                "border-radius:10px;font-size:14px;padding:6px 18px;min-width:70px;outline:none;}")

    # ═════════════════════════════════════════
    # ═════════════════════════════════════════
    def _open_settings(self):
        """"""
        self._stop_content_worker()
        dlg = SettingsDialog(self)
        dlg.exec()
        self._apply_language()
        self._refresh_login_status()

    def _run_tool_async(self, args, callback, timeout=60):
        w = ToolWorker(args, timeout)
        revision = _AUTH_REVISION
        self._threads.append(w)
        _ACTIVE_TOOL_WORKERS.add(w)

        def _slot(rc, out):
            if getattr(self, "_closing", False) or revision != _AUTH_REVISION:
                return
            try:
                callback(rc, out)
            except Exception as exc:
                _diagnostic("main_callback_exception", repr(exc))
                try:
                    MacStyleMessageBox(self, title="软件处理异常",
                                       message="已阻止软件闪退。\n\n%s" % str(exc),
                                       icon_type="warning").exec()
                except Exception:
                    pass

        def _finished():
            if w in self._threads:
                self._threads.remove(w)
            _ACTIVE_TOOL_WORKERS.discard(w)
            w.deleteLater()

        w.done.connect(_slot)
        w.finished.connect(_finished)
        w.start()
        return w

    def _refresh_login_status(self):
        """"""
        self.login_status_lbl.setText(tr("checking"))
        self.login_status_lbl.setStyleSheet(
            "QLabel{font-size:12px;color:#888;background:rgba(255,255,255,70);"
            "border-radius:8px;padding:4px 10px;}")
        self._run_tool_async(["auth", "info", "--format", "json"], self._on_login_status, timeout=45)

    def _on_login_status(self, rc, out, force_region_sync=False):
        logged, _, who = _auth_result(rc, out)
        self.logged_in = logged
        self._last_login_who = who or "Apple ID"
        if logged:
            self._sync_account_region(rc, out, who, force=force_region_sync)
            self.login_status_lbl.setText(tr("logged_in_prefix") + self._last_login_who)
            self.login_status_lbl.setStyleSheet(
                "QLabel{font-size:12px;color:#0a7;font-weight:600;background:rgba(255,255,255,90);"
                "border-radius:8px;padding:4px 10px;}")
        else:
            self._last_account_region = None
            self.login_status_lbl.setText(tr("not_logged"))
            self.login_status_lbl.setStyleSheet(
                "QLabel{font-size:12px;color:#c33;background:rgba(255,255,255,70);"
                "border-radius:8px;padding:4px 10px;}")
        if hasattr(self, "download_account_lbl"):
            self.download_account_lbl.setText(tr("account_prefix") + (who if logged else tr("not_logged")))
        if not logged and self._startup_login_tip:
            QTimer.singleShot(400, self._show_startup_login_tip)

    def _sync_account_region(self, rc, out, who, force=False):
        """Update before showing login success; preserve a later manual choice."""
        country = _engine_account_country(rc, out)
        if not country:
            return
        account_region = (str(who).casefold(), country)
        if not force and account_region == getattr(self, "_last_account_region", None):
            return
        self._last_account_region = account_region
        global COUNTRY_SAVE
        COUNTRY_SAVE = country
        combo = self.country_combo
        previous = combo.currentData()
        blocked = combo.blockSignals(True)
        try:
            index = combo.findData(country)
            if index < 0:
                combo.addItem(region_name(country), country)
                index = combo.findData(country)
            combo.setCurrentIndex(index)
        finally:
            combo.blockSignals(blocked)
        if previous != country:
            self._stop_content_worker()
            self.search_results = []
            self.current_app = None
            self.history_rows = []
            self.search_list.clear()
            self.history_table.setRowCount(0)
            self.search_btn.setEnabled(True)
            self.history_load_btn.setEnabled(True)
            self.search_hint.setText(localized(
                "已按登录账号切换到%s，请重新搜索应用。",
                "Switched to %s for this account. Search again.") % region_name(country))
            self.history_app_info.setText(tr("choose_app_message"))

    # ═════════════════════════════════════════
    # ═════════════════════════════════════════
    def _build_search_tab(self):
        w = QWidget()
        w.setStyleSheet("background:transparent;")
        layout = QVBoxLayout(w)
        layout.setContentsMargins(20, 12, 20, 12)
        layout.setSpacing(10)

        input_style = INPUT_STYLE.replace("font-size:13px", "font-size:14px")
        btn_blue = ("QPushButton{background:rgba(0,122,255,210);color:#fff;border:none;border-radius:10px;"
                   "font-size:14px;font-weight:600;padding:6px 22px;outline:none;}"
                   "QPushButton:hover{background:rgba(0,100,220,230);}"
                   "QPushButton:disabled{background:rgba(150,150,150,200);}")
        hint_style = "QLabel{color:#666;font-size:12px;background:transparent;}"
        list_style = ("QListWidget{background:rgba(255,255,255,55);border:1px solid rgba(255,255,255,100);"
                      "border-radius:12px;padding:6px;font-size:13px;color:#222;outline:none;}"
                      "QListWidget::item{padding:8px 6px;border-bottom:1px solid rgba(0,0,0,20);}"
                      "QListWidget::item:selected{background:rgba(0,122,255,60);border-radius:8px;}"
                      "QListWidget::item:hover{background:rgba(0,122,255,35);}"
                      "QScrollBar:vertical{background:transparent;width:8px;border-radius:4px;margin:0px 2px;}"
                      "QScrollBar::handle:vertical{background:rgba(130,130,130,150);border-radius:4px;min-height:32px;}"
                      "QScrollBar::handle:vertical:hover{background:rgba(100,100,100,200);}"
                      "QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0px;background:none;}")

        top = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText(tr("search_placeholder"))
        self.search_input.setStyleSheet(input_style)
        self.search_input.returnPressed.connect(self._do_search)
        top.addWidget(self.search_input, 1)

        self.country_combo = ChevronComboBox()
        for code in ("cn", "hk", "mo", "tw", "us", "jp", "gb", "kr", "sg"):
            self.country_combo.addItem(region_name(code), code)
        idx = self.country_combo.findData(COUNTRY_SAVE)
        if idx >= 0:
            self.country_combo.setCurrentIndex(idx)
        style_combo_clean(self.country_combo)
        self.country_combo.currentIndexChanged.connect(self._on_country_changed)
        top.addWidget(self.country_combo)

        self.show_label = QLabel(tr("show_label"))
        top.addWidget(self.show_label)
        self.limit_combo = ChevronComboBox()
        for n in [5, 10, 20, 30, 50, 100]:
            self.limit_combo.addItem(limit_name(n), n)
        self.limit_combo.setCurrentIndex(0)
        style_combo_clean(self.limit_combo)
        top.addWidget(self.limit_combo)

        self.search_btn = QPushButton(tr("search"))
        self.search_btn.setFixedHeight(36)
        self.search_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.search_btn.setStyleSheet(btn_blue)
        self.search_btn.clicked.connect(self._do_search)
        top.addWidget(self.search_btn)
        layout.addLayout(top)

        self.search_hint = QLabel(tr("search_flow"))
        self.search_hint.setStyleSheet(hint_style)
        layout.addWidget(self.search_hint)

        self.search_list = QListWidget()
        self.search_list.setStyleSheet(list_style)
        self.search_list.setIconSize(QSize(48, 48))
        self.search_list.itemDoubleClicked.connect(self._on_app_double_clicked)
        self.search_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.search_list.customContextMenuRequested.connect(self._on_search_context_menu)
        layout.addWidget(self.search_list, 1)
        return w

    def _do_search(self):
        kw = self.search_input.text().strip()
        if not kw:
            MacStyleMessageBox(self, title=tr("search_empty_title"), message=tr("search_empty_message"), icon_type="warning").exec()
            return
        country = self.country_combo.currentData()
        limit = self.limit_combo.currentData() or 5
        global COUNTRY_SAVE
        COUNTRY_SAVE = country
        self._reset_catalog()
        self.search_btn.setEnabled(False)
        self.search_hint.setText(
            tr("searching") % (kw, self.country_combo.currentText(), limit))
        generation = self._search_generation
        worker = SearchWorker(kw, country, limit)
        self.worker = worker
        self._track_content_worker(worker)
        worker.signals.data.connect(
            lambda apps, token=generation: self._on_search_data(apps, token))
        worker.signals.error.connect(
            lambda msg, token=generation: self._on_search_error(msg, token))
        worker.signals.finished.connect(
            lambda token=generation, current=worker: self._on_search_finished(token, current))
        worker.start()

    def _on_country_changed(self, index):
        """非国区搜索仍可免登录，但官方版本和下载需要对应区域账号。"""
        if index < 0:
            return
        country = self.country_combo.itemData(index)
        global COUNTRY_SAVE
        COUNTRY_SAVE = country or "cn"
        self._reset_catalog()
        if not country or country == "cn":
            return
        region = self.country_combo.itemText(index)
        MacStyleMessageBox(
            self,
            title=tr("region_notice_title"),
            message=tr("region_notice_message") % region,
            icon_type="info").exec()

    def _reset_catalog(self):
        self._stop_content_worker()
        self.current_app = None
        self.search_results = []
        self.history_rows = []
        self.search_list.clear()
        self.history_table.setRowCount(0)
        self.search_btn.setEnabled(True)
        self.history_load_btn.setEnabled(True)
        self.history_select_all_btn.setText(tr("select_all"))
        self.search_hint.setText(localized("请搜索应用。", "Search for an app."))
        self.history_app_info.setText(tr("choose_app_message"))

    def _make_app_item_widget(self, a):
        """"""
        w = QWidget()
        w.setStyleSheet("background:transparent;")
        root = QHBoxLayout(w)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(12)

        icon_lbl = QLabel()
        icon_lbl.setFixedSize(58, 58)
        icon_lbl.setStyleSheet("QLabel{background:transparent;border-radius:12px;}")
        if a.get("icon_bytes"):
            pm = QPixmap()
            if pm.loadFromData(a["icon_bytes"]):
                icon_lbl.setPixmap(pm.scaled(58, 58, Qt.AspectRatioMode.KeepAspectRatio,
                                             Qt.TransformationMode.SmoothTransformation))
        else:
            icon_lbl.setText("\U0001F4F1")
            icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            icon_lbl.setStyleSheet("QLabel{font-size:26px;background:transparent;}")
        root.addWidget(icon_lbl)

        info = QVBoxLayout()
        info.setSpacing(3)
        name_lbl = QLabel(a.get("track_name", ""))
        name_lbl.setStyleSheet("QLabel{font-size:14px;font-weight:bold;color:#222;background:transparent;}")
        info.addWidget(name_lbl)

        rating = a.get("rating", 0) or 0
        rating_count = a.get("rating_count", 0) or 0
        if rating:
            rating_txt = "\u2605 %.1f (%s)" % (rating, self._fmt_count(rating_count))
        else:
            rating_txt = tr("no_rating")
        meta_parts = [
            rating_txt,
            tr("price") % (a.get("price") or tr("not_available")),
            tr("version_value") % (a.get("version") or tr("not_available")),
            "%s %s" % (tr("size"), format_size(a.get("size"))),
        ]
        if a.get("seller"):
            meta_parts.append(tr("developer") % a["seller"])
        meta_lbl = QLabel("  |  ".join(meta_parts))
        meta_lbl.setStyleSheet("QLabel{font-size:12px;color:#666;background:transparent;}")
        meta_lbl.setWordWrap(True)
        info.addWidget(meta_lbl)

        desc = a.get("description", "") or ""
        if len(desc) > 110:
            desc = desc[:110] + "..."
        extra = tr("bundle") % (a.get("bundle_id") or "")
        if a.get("genres"):
            extra = tr("category") % a["genres"] + extra
        sub2 = extra + ("\n%s" % desc if desc else "")
        sub_lbl = QLabel(sub2)
        sub_lbl.setStyleSheet("QLabel{font-size:11px;color:#888;background:transparent;}")
        sub_lbl.setWordWrap(True)
        info.addWidget(sub_lbl)

        root.addLayout(info, 1)
        return w

    @staticmethod
    def _fmt_count(n):
        try:
            n = int(n)
        except Exception:
            return "0"
        if n >= 10000:
            return "%.1f 万" % (n / 10000.0)
        return str(n)

    def _on_search_data(self, apps, generation=None):
        if generation is not None and generation != self._search_generation:
            return
        self.search_results = apps
        self.search_list.clear()
        for a in apps:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, a)
            item.setSizeHint(QSize(0, 92))
            self.search_list.addItem(item)
            self.search_list.setItemWidget(item, self._make_app_item_widget(a))
        self.search_hint.setText(tr("search_results_hint") % len(apps))

    def _on_search_finished(self, generation=None, worker=None):
        if generation is not None and generation != self._search_generation:
            return
        if worker is None or self.worker is worker:
            self.worker = None
        self.search_btn.setEnabled(True)

    def _on_search_error(self, msg, generation=None):
        if generation is not None and generation != self._search_generation:
            return
        self.search_btn.setEnabled(True)
        self.search_hint.setText(tr("search_failed") + ": " + msg)
        MacStyleMessageBox(self, title=tr("search_failed"), message=msg, icon_type="warning").exec()

    def _on_app_double_clicked(self, item):
        app = item.data(Qt.ItemDataRole.UserRole)
        if not app:
            return
        self.current_app = app
        self._switch_tab(1)
        self._load_history_for_current()

    def _on_search_context_menu(self, pos):
        item = self.search_list.itemAt(pos)
        if not item:
            return
        app = item.data(Qt.ItemDataRole.UserRole)
        menu = QMenu(self)
        act_store = menu.addAction(tr("open_store"))
        act_copy = menu.addAction(tr("copy_link"))
        act_ver = menu.addAction(tr("find_versions_local"))
        chosen = menu.exec(self.search_list.mapToGlobal(pos))
        if chosen == act_store:
            url = app.get("track_view_url", "")
            if url:
                QDesktopServices.openUrl(QUrl(url))
        elif chosen == act_copy:
            QApplication.clipboard().setText(app.get("track_view_url", ""))
            MacStyleMessageBox(self, title=tr("copied_title"),
                               message=tr("copied_message"), icon_type="success").exec()
        elif chosen == act_ver:
            self.current_app = app
            self._switch_tab(1)
            self._load_history_for_current()

    # ═════════════════════════════════════════
    # ═════════════════════════════════════════
    def _build_history_tab(self):
        w = QWidget()
        w.setStyleSheet("background:transparent;")
        layout = QVBoxLayout(w)
        layout.setContentsMargins(20, 12, 20, 12)
        layout.setSpacing(10)

        btn_gray = ("QPushButton{background:rgba(255,255,255,70);color:#333;border:1px solid rgba(255,255,255,110);"
                    "border-radius:10px;font-size:13px;font-weight:600;padding:6px 16px;}"
                    "QPushButton:hover{background:rgba(255,255,255,120);}")
        btn_blue = ("QPushButton{background:rgba(0,122,255,210);color:#fff;border:none;border-radius:10px;"
                   "font-size:13px;font-weight:600;padding:6px 18px;}"
                   "QPushButton:hover{background:rgba(0,100,220,230);}")
        table_style = ("QTableWidget{background:rgba(255,255,255,55);border:1px solid rgba(255,255,255,100);"
                       "border-radius:12px;font-size:13px;color:#222;gridline-color:rgba(0,0,0,0);}"
                       "QHeaderView::section{background:rgba(0,122,255,120);color:#fff;padding:7px 6px;border:none;"
                       "font-weight:bold;}"
                       "QHeaderView::section:horizontal{border-right:1px solid rgba(255,255,255,60);}"
                       "QTableWidget::item{padding:7px 6px;border:none;"
                       "border-bottom:1px solid rgba(0,0,0,22);}"
                       "QTableWidget::item:selected{background:rgba(0,122,255,55);}"
                       "QScrollBar:vertical{background:transparent;width:8px;border-radius:4px;margin:0px 2px;}"
                       "QScrollBar::handle:vertical{background:rgba(130,130,130,150);border-radius:4px;min-height:32px;}"
                       "QScrollBar::handle:vertical:hover{background:rgba(100,100,100,200);}"
                       "QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0px;background:none;}")

        self.history_app_info = QLabel(tr("no_app_selected"))
        self.history_app_info.setStyleSheet(
            "QLabel{font-size:14px;color:#333;background:rgba(255,255,255,65);"
            "border:1px solid rgba(255,255,255,110);border-radius:10px;padding:10px 14px;font-weight:600;}"
        )
        self.history_app_info.setWordWrap(True)
        layout.addWidget(self.history_app_info)

        ctrl = QHBoxLayout()
        ctrl.setSpacing(8)
        self.history_mode_label = QLabel(tr("history_mode_label"))
        ctrl.addWidget(self.history_mode_label)
        self.history_mode_combo = ChevronComboBox()
        self.history_mode_combo.addItem(tr("official_versions"), "apple")
        self.history_mode_combo.addItem(tr("login_free_lookup"), "local")
        style_combo_clean(self.history_mode_combo)
        self.history_mode_combo.currentIndexChanged.connect(
            self._on_history_mode_changed)
        ctrl.addWidget(self.history_mode_combo)
        self.history_load_btn = QPushButton(tr("load_history"))
        self.history_load_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.history_load_btn.setStyleSheet(btn_blue)
        self.history_load_btn.clicked.connect(self._load_history_for_current)
        ctrl.addWidget(self.history_load_btn)
        ctrl.addStretch()
        self.history_select_all_btn = QPushButton(tr("select_all"))
        self.history_select_all_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.history_select_all_btn.setStyleSheet(btn_gray)
        self.history_select_all_btn.clicked.connect(self._history_toggle_select_all)
        ctrl.addWidget(self.history_select_all_btn)
        self.history_invert_btn = QPushButton(tr("invert"))
        self.history_invert_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.history_invert_btn.setStyleSheet(btn_gray)
        self.history_invert_btn.clicked.connect(self._history_invert_selection)
        ctrl.addWidget(self.history_invert_btn)
        self.history_enqueue_btn = QPushButton(tr("download_selected"))
        self.history_enqueue_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.history_enqueue_btn.setStyleSheet(btn_blue)
        self.history_enqueue_btn.clicked.connect(self._download_selected_versions)
        ctrl.addWidget(self.history_enqueue_btn)
        layout.addLayout(ctrl)

        self.history_table = QTableWidget(0, 5)
        self.history_table.setHorizontalHeaderLabels([
            tr("select"), tr("version"), tr("version_id"), tr("size"), tr("updated")])
        self.history_table.setStyleSheet(table_style)
        self.history_table.setSortingEnabled(True)
        self.history_table.verticalHeader().setVisible(False)
        self.history_table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.history_table.horizontalHeader().setMinimumSectionSize(50)
        self.history_table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignCenter)
        self.history_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.history_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.history_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.history_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.history_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.history_table.setColumnWidth(0, 50)
        self.history_table.setColumnWidth(1, 110)
        self.history_table.setColumnWidth(2, 135)
        self.history_table.setColumnWidth(3, 125)
        self.history_table.horizontalHeader().setStretchLastSection(True)
        self.history_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.history_table.customContextMenuRequested.connect(self._on_history_context_menu)
        self.history_table.cellDoubleClicked.connect(self._on_history_row_double_clicked)
        layout.addWidget(self.history_table, 1)
        return w

    def _on_history_mode_changed(self, _index):
        self.history_mode = self.history_mode_combo.currentData()
        self._stop_content_worker()
        self.history_rows = []
        self.history_table.setRowCount(0)
        self.history_select_all_btn.setText(tr("select_all"))

    def _load_history_for_current(self):
        if not self.current_app:
            MacStyleMessageBox(self, title=tr("choose_app_title"),
                               message=tr("choose_app_message"), icon_type="warning").exec()
            return
        app = self.current_app
        self.history_app_info.setText(
            tr("current_app") % (app["track_name"], app["bundle_id"], app["track_id"]))
        self._stop_content_worker()
        self.history_load_btn.setEnabled(False)
        self.history_table.setRowCount(0)
        generation = self._history_generation
        worker = HistoryWorker(
            app["track_id"], self.history_mode,
            bundle_identifier=app.get("bundle_id", ""),
            allow_auto_purchase=False,
        )
        self.worker = worker
        self._track_content_worker(worker)
        worker.signals.data.connect(
            lambda rows, token=generation: self._on_history_data(rows, token))
        worker.signals.error.connect(
            lambda msg, token=generation: self._on_history_error(msg, token))
        worker.signals.finished.connect(
            lambda token=generation, current=worker: self._on_history_finished(token, current))
        worker.start()

    def _on_history_data(self, rows, generation=None):
        if generation is not None and generation != self._history_generation:
            return
        notice = ""
        if rows:
            notice = str(rows[0].pop("_notice", "") or "").strip()
        self.history_rows = rows
        self.history_table.setSortingEnabled(False)
        self.history_table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            cb = QTableWidgetItem()
            cb.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            cb.setCheckState(Qt.CheckState.Unchecked)
            cb.setData(Qt.ItemDataRole.UserRole, {
                "app_id": self.current_app["track_id"], "bundle": self.current_app["bundle_id"],
                "version_id": row["external_id"], "version": row["version"],
                "name": self.current_app["track_name"], "size": row.get("size") or 0,
                "date": row.get("date") or "",
            })
            self.history_table.setItem(r, 0, cb)
            version_item = QTableWidgetItem(str(row.get("version") or "—"))
            version_id = str(row.get("external_id") or "")
            version_id_item = NumericTableWidgetItem(version_id, version_id)
            size_value = row.get("size") or 0
            size_item = QTableWidgetItem(format_size(size_value) if size_value else "—")
            date_item = QTableWidgetItem(str(row.get("date") or "—"))
            for item in (version_item, version_id_item, size_item, date_item):
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.history_table.setItem(r, 1, version_item)
            self.history_table.setItem(r, 2, version_id_item)
            self.history_table.setItem(r, 3, size_item)
            self.history_table.setItem(r, 4, date_item)
        self.history_table.setSortingEnabled(True)
        self.history_table.sortItems(2, Qt.SortOrder.DescendingOrder)
        count_text = tr("history_count") % (
            tr("current_app") % (self.current_app["track_name"],
                                  self.current_app["bundle_id"],
                                  self.current_app["track_id"]), len(rows))
        self.history_app_info.setText(
            "%s\n%s" % (notice, count_text) if notice else count_text)

    def _on_history_finished(self, generation=None, worker=None):
        if generation is not None and generation != self._history_generation:
            return
        if worker is None or self.worker is worker:
            self.worker = None
        self.history_load_btn.setEnabled(True)

    def _on_history_error(self, msg, generation=None):
        if generation is not None and generation != self._history_generation:
            return
        self.history_load_btn.setEnabled(True)
        self.history_app_info.setText(tr("history_failed") + ": " + msg)
        MacStyleMessageBox(self, title=tr("load_failed"), message=msg, icon_type="warning").exec()

    def _history_select_all(self):
        """"""
        for r in range(self.history_table.rowCount()):
            cb = self.history_table.item(r, 0)
            if cb:
                cb.setCheckState(Qt.CheckState.Checked)
        self.history_select_all_btn.setText(tr("cancel_select_all"))

    def _history_toggle_select_all(self):
        """"""
        rows = self.history_table.rowCount()
        if rows == 0:
            return
        checked = 0
        for r in range(rows):
            cb = self.history_table.item(r, 0)
            if cb and cb.checkState() == Qt.CheckState.Checked:
                checked += 1
        if checked >= rows:
            for r in range(rows):
                cb = self.history_table.item(r, 0)
                if cb:
                    cb.setCheckState(Qt.CheckState.Unchecked)
            self.history_select_all_btn.setText(tr("select_all"))
        else:
            for r in range(rows):
                cb = self.history_table.item(r, 0)
                if cb:
                    cb.setCheckState(Qt.CheckState.Checked)
            self.history_select_all_btn.setText(tr("cancel_select_all"))

    def _history_invert_selection(self):
        """"""
        for r in range(self.history_table.rowCount()):
            cb = self.history_table.item(r, 0)
            if not cb:
                continue
            cb.setCheckState(Qt.CheckState.Unchecked
                             if cb.checkState() == Qt.CheckState.Checked
                             else Qt.CheckState.Checked)
        rows = self.history_table.rowCount()
        checked = sum(1 for r in range(rows)
                      if self.history_table.item(r, 0)
                      and self.history_table.item(r, 0).checkState() == Qt.CheckState.Checked)
        self.history_select_all_btn.setText(
            tr("cancel_select_all") if (rows and checked >= rows) else tr("select_all"))

    def _get_checked_versions(self):
        """"""
        out = []
        for r in range(self.history_table.rowCount()):
            cb = self.history_table.item(r, 0)
            if cb and cb.checkState() == Qt.CheckState.Checked:
                d = cb.data(Qt.ItemDataRole.UserRole)
                if d:
                    out.append(d)
        return out

    # ═════════════════════════════════════════
    # ═════════════════════════════════════════
    def _start_download(self, picked):
        if not IPATOOL_PATH or not os.path.exists(IPATOOL_PATH):
            MacStyleMessageBox(self, title=tr("component_error_title"),
                               message=localized("下载组件缺失，当前程序可能不完整。\n请重新下载完整的软件。",
                                                 "The download component is missing. Download the complete package again."),
                               icon_type="warning").exec()
            return
        tasks = []
        for item in picked:
            if item.get("id") and item.get("out"):
                task = item
            else:
                self._enqueue(item)
                task_id = "%s:%s" % (item["app_id"], item["version_id"])
                task = next((q for q in self.download_queue if q["id"] == task_id), None)
            if task and task.get("status") in ("queued", "failed", "cancelled"):
                task["status"] = "queued"
                task["error"] = ""
                tasks.append(task)
        self._refresh_download_queue()
        if not tasks:
            self._launch_pending_downloads(getattr(self, "_download_email", APPLE_ID_SAVE or ""))
            return
        if getattr(self, "_pre_check_busy", False):
            return
        self._pre_check_busy = True
        self._run_tool_async(["auth", "info", "--format", "json"],
                             lambda rc, out: self._on_pre_download_check(rc, out, tasks),
                             timeout=45)

    def _on_pre_download_check(self, rc, out, picked):
        global APPLE_ID_SAVE
        self._pre_check_busy = False
        logged, _, who = _auth_result(rc, out)
        self._on_login_status(rc, out)

        if not logged:
            MacStyleMessageBox(
                self, title=tr("download_signin_title"),
                message=tr("download_signin_message"),
                icon_type="warning").exec()
            self._open_settings()
            return

        if not APPLE_ID_SAVE:
            APPLE_ID_SAVE = who or ""

        self._download_email = APPLE_ID_SAVE or who or ""
        self._download_session_ids.update(q["id"] for q in picked)
        self._launch_pending_downloads(self._download_email)

    def _launch_pending_downloads(self, email=""):
        if not email or getattr(self, "_closing", False) or not self.logged_in:
            return
        while len(self._download_workers) < self._download_max_parallel:
            task = next((q for q in self.download_queue if q.get("status") == "queued"
                         and q["id"] not in self._download_workers), None)
            if not task:
                break
            task["status"] = "downloading"
            task["error"] = ""
            worker = DownloadWorker(email, dict(task))
            task_id = task["id"]
            worker.progress.connect(self._download_log_line)
            worker.progress_pct.connect(self._on_download_progress)
            worker.task_update.connect(self._on_download_task_update)
            worker.error.connect(lambda m: self._download_log_line("[错误] " + m))
            worker.finished.connect(lambda result, w=worker: self._on_single_download_done(result, w))
            self._download_workers[task_id] = worker
            self._update_download_queue_row(task_id)
            worker.start()
        self._update_overall_download_progress()

    def _on_download_task_update(self, task_id, update):
        task = next((q for q in self.download_queue if q["id"] == task_id), None)
        if not task:
            return
        update = dict(update or {})
        if task.get("status") in ("paused", "cancelled", "queued") and update.get("status") == "downloading":
            update.pop("status", None)
            update["speed"] = 0.0
        task.update(update)
        self._update_download_queue_row(task_id)
        self._update_overall_download_progress()

    def _on_single_download_done(self, result, worker):
        task_id = result.get("id", "")
        task = next((q for q in self.download_queue if q["id"] == task_id), None)
        if task:
            task["status"] = result.get("status") or ("completed" if result.get("ok") else "failed")
            task["error"] = result.get("reason") or ""
            task["speed"] = 0.0
            resume = task.pop("_resume_when_done", False)
            if resume and task["status"] != "completed" and not task.get("_remove_when_done"):
                task["status"] = "queued"
        self._update_download_queue_row(task_id)
        QTimer.singleShot(80, lambda tid=task_id, w=worker: self._finalize_download_worker(tid, w))

    def _finalize_download_worker(self, task_id, worker):
        if worker.isRunning():
            QTimer.singleShot(80, lambda tid=task_id, w=worker: self._finalize_download_worker(tid, w))
            return
        is_current = self._download_workers.get(task_id) is worker
        if is_current:
            self._download_workers.pop(task_id)
        worker.deleteLater()
        if not is_current:
            return
        task = next((q for q in self.download_queue if q["id"] == task_id), None)
        if task and task.pop("_remove_when_done", False):
            # Honor the requested queue deletion only once the engine has
            # stopped writing; never remove the final .ipa from this action.
            self._remove_partial_files(task)
            self.download_queue = [q for q in self.download_queue if q["id"] != task_id]
            self._download_session_ids.discard(task_id)
            if not getattr(self, "_closing", False):
                self._refresh_download_queue()
        if getattr(self, "_closing", False):
            return
        if hasattr(self, "_refresh_install_list"):
            self._refresh_install_list()
        self._launch_pending_downloads(getattr(self, "_download_email", ""))
        if not self._download_workers and not any(q.get("status") == "queued" for q in self.download_queue):
            self._show_download_summary()

    def _show_download_summary(self):
        tasks = [q for q in self.download_queue if q["id"] in self._download_session_ids]
        if not tasks or any(q.get("status") == "paused" for q in tasks):
            return
        self._download_session_ids.clear()
        ok_list = [q for q in tasks if q.get("status") == "completed"]
        fail_list = [q for q in tasks if q.get("status") == "failed"]
        if not ok_list and not fail_list:
            return
        if ok_list:
            msg = localized("下载任务已结束。\n\n", "Download tasks finished.\n\n") + "\n".join(
                "✅ %s %s" % (q["name"], q["version"]) for q in ok_list)
            if fail_list:
                msg += localized("\n\n未成功：\n", "\n\nFailed:\n") + "\n".join(
                    "❌ %s %s: %s" % (q["name"], q["version"],
                                      q.get("error") or tr("download_status_failed"))
                    for q in fail_list)
            msg += localized(
                "\n\n保存位置：\n%s\n\n安装可使用 iMazing 或爱思助手导入 IPA。\n是否现在打开文件夹？",
                "\n\nSaved to:\n%s\n\nUse iMazing or another IPA installer to import the file.\nOpen the folder now?") % IPAS_DIR
            dlg = MacStyleMessageBox(self, title=localized("下载完成", "Download complete"), message=msg,
                                     icon_type="success", buttons=[localized("是", "Yes"), localized("否", "No")])
            if dlg.exec() == QDialog.DialogCode.Accepted:
                try:
                    os.startfile(IPAS_DIR)
                except Exception:
                    QDesktopServices.openUrl(QUrl.fromLocalFile(IPAS_DIR))
        else:
            msg = localized("本次没有成功下载到 IPA。\n\n", "No IPA was downloaded successfully.\n\n") + "\n".join(
                "❌ %s %s: %s" % (q["name"], q["version"],
                                  q.get("error") or tr("download_status_failed"))
                for q in fail_list)
            MacStyleMessageBox(self, title=localized("下载未完成", "Download incomplete"),
                               message=msg, icon_type="warning").exec()

    def _download_selected_versions(self):
        """"""
        picked = self._get_checked_versions()
        if not picked:
            MacStyleMessageBox(self, title=tr("choose_app_title"),
                               message=localized("请先勾选要下载的版本（可点「全选」或双击某行）。",
                                                 "Select a version first (use Select all or double-click a row)."),
                               icon_type="info").exec()
            return
        for d in picked:
            self._enqueue(d)
        self._refresh_download_queue()
        self._switch_tab(2)
        self._download_start()

    def _add_checked_to_queue(self):
        """"""
        added = 0
        for d in self._get_checked_versions():
            if self._enqueue(d):
                added += 1
        self._refresh_download_queue()
        if added > 0:
            MacStyleMessageBox(self, title=localized("已加入", "Added"),
                               message=localized("已将 %d 个版本加入下载队列，可到「下载应用」Tab 执行下载。",
                                                 "%d version(s) were added to the download queue. Open Downloads to start.") % added,
                               icon_type="success").exec()
        else:
            MacStyleMessageBox(self, title=tr("choose_app_title"),
                               message=localized("请先勾选要下载的版本。", "Select at least one version first."),
                               icon_type="info").exec()

    def _enqueue(self, d):
        key = (str(d["app_id"]), str(d["version_id"]))
        for q in self.download_queue:
            if (str(q["app_id"]), str(q["version_id"])) == key:
                if q.get("status") == "completed" and not _is_valid_ipa(q["out"], q.get("bundle", "")):
                    q["status"] = "queued"
                    q["downloaded"] = 0
                    q["percent"] = 0
                    return True
                if q.get("status") in ("failed", "cancelled"):
                    q["status"] = "queued"
                    q["error"] = ""
                    return True
                return False
        out = os.path.join(IPAS_DIR, safe_filename(d["name"], d["version"], d["app_id"], d["version_id"]))
        task_id = "%s:%s" % key
        downloaded = 0
        for path in (out + ".tmp", out + ".part", out):
            try:
                if os.path.isfile(path):
                    downloaded = os.path.getsize(path)
                    break
            except OSError:
                pass
        status = "completed" if _is_valid_ipa(out, d.get("bundle", "")) else "queued"
        if status == "completed":
            downloaded = os.path.getsize(out)
        self.download_queue.append({
            "id": task_id,
            "app_id": d["app_id"], "bundle": d["bundle"], "version_id": d["version_id"],
            "version": d["version"], "name": d["name"], "out": out,
            "total": int(d.get("size") or 0), "downloaded": downloaded,
            "speed": 0.0, "percent": 100 if status == "completed" else 0,
            "elapsed": 0, "eta": -1, "status": status, "error": "",
        })
        return True

    def _on_history_row_double_clicked(self, row, _col):
        """"""
        cb = self.history_table.item(row, 0)
        if not cb:
            return
        d = cb.data(Qt.ItemDataRole.UserRole)
        if not d:
            return
        self._enqueue(d)
        self._refresh_download_queue()
        self._switch_tab(2)
        self._download_start()

    def _on_history_context_menu(self, pos):
        item = self.history_table.itemAt(pos)
        if not item:
            return
        row = item.row()
        cb = self.history_table.item(row, 0)
        d = cb.data(Qt.ItemDataRole.UserRole) if cb else None
        menu = QMenu(self)
        act_copy = menu.addAction(tr("copy_version_id"))
        act_all = menu.addAction(tr("export_version_ids"))
        chosen = menu.exec(self.history_table.mapToGlobal(pos))
        if chosen == act_copy and d:
            QApplication.clipboard().setText(str(d["version_id"]))
            MacStyleMessageBox(self, title=tr("copied_title"),
                               message=tr("version_id_copied") % d["version_id"],
                               icon_type="success").exec()
        elif chosen == act_all:
            lines = ["%s\t%s\t%s" % (r["version"], r["date"], r["external_id"]) for r in self.history_rows]
            QApplication.clipboard().setText("\n".join(lines))
            MacStyleMessageBox(self, title=tr("copied_title"),
                               message=tr("version_ids_copied") % len(lines),
                               icon_type="success").exec()

    # ═════════════════════════════════════════
    # ═════════════════════════════════════════
    def _build_download_tab(self):
        w = QWidget()
        w.setStyleSheet("background:transparent;")
        layout = QVBoxLayout(w)
        layout.setContentsMargins(20, 12, 20, 12)
        layout.setSpacing(10)

        btn_blue = ("QPushButton{background:rgba(0,122,255,210);color:#fff;border:none;border-radius:10px;"
                   "font-size:14px;font-weight:600;padding:6px 22px;}"
                   "QPushButton:hover{background:rgba(0,100,220,230);}"
                   "QPushButton:disabled{background:rgba(150,150,150,200);}")
        btn_gray = ("QPushButton{background:rgba(255,255,255,70);color:#333;border:1px solid rgba(255,255,255,110);"
                   "border-radius:10px;font-size:13px;font-weight:600;padding:6px 16px;}"
                   "QPushButton:hover{background:rgba(255,255,255,120);}")
        table_style = ("QTableWidget{background:rgba(255,255,255,55);border:1px solid rgba(255,255,255,100);"
                       "border-radius:12px;font-size:12px;color:#222;gridline-color:rgba(0,0,0,18);outline:none;}"
                       "QHeaderView::section{background:rgba(255,255,255,80);color:#333;padding:7px 4px;"
                       "border:none;border-bottom:1px solid rgba(0,0,0,24);font-weight:600;}"
                       "QTableWidget::item{padding:5px 5px;border:none;border-bottom:1px solid rgba(0,0,0,20);}"
                       "QTableWidget::item:selected{background:rgba(0,122,255,35);}"
                       "QScrollBar:vertical{background:transparent;width:8px;margin:0px 2px;}"
                       "QScrollBar::handle:vertical{background:rgba(130,130,130,150);border-radius:4px;min-height:32px;}"
                       "QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0px;background:none;}")
        cfg = QHBoxLayout()
        cfg.setSpacing(8)
        self.download_account_lbl = QLabel(tr("account_prefix"))
        self.download_account_lbl.setStyleSheet("QLabel{font-size:13px;color:#333;background:transparent;font-weight:600;}")
        cfg.addWidget(self.download_account_lbl)
        self.login_tip_btn = QPushButton(tr("login"))
        self.login_tip_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.login_tip_btn.setStyleSheet(btn_gray)
        self.login_tip_btn.clicked.connect(self._open_settings)
        cfg.addWidget(self.login_tip_btn)
        cfg.addStretch()
        layout.addLayout(cfg)

        self.download_queue_hint_lbl = QLabel(tr("download_queue_hint"))
        layout.addWidget(self.download_queue_hint_lbl)
        self.download_queue_table = QTableWidget(0, 7)
        self.download_queue_table.setHorizontalHeaderLabels(
            [tr("select"), tr("name"), tr("downloaded_total"), tr("speed"),
             tr("progress"), tr("time_remaining"), tr("actions")])
        self.download_queue_table.setStyleSheet(table_style)
        self.download_queue_table.setSortingEnabled(False)
        self.download_queue_table.verticalHeader().setVisible(False)
        self.download_queue_table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.download_queue_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        header = self.download_queue_table.horizontalHeader()
        header.setMinimumSectionSize(42)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        self.download_queue_table.setColumnWidth(0, 46)
        self.download_queue_table.setColumnWidth(2, 180)
        self.download_queue_table.setColumnWidth(3, 92)
        self.download_queue_table.setColumnWidth(4, 180)
        self.download_queue_table.setColumnWidth(5, 118)
        self.download_queue_table.setColumnWidth(6, 132)
        layout.addWidget(self.download_queue_table, 3)

        op = QHBoxLayout()
        op.setSpacing(8)
        self.download_start_btn = QPushButton(tr("start_all"))
        self.download_start_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.download_start_btn.setStyleSheet(btn_blue)
        self.download_start_btn.clicked.connect(self._download_start)
        op.addWidget(self.download_start_btn)
        self.download_clear_btn = QPushButton(tr("clear_finished"))
        self.download_clear_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.download_clear_btn.setStyleSheet(btn_gray)
        self.download_clear_btn.clicked.connect(self._download_clear)
        op.addWidget(self.download_clear_btn)
        op.addStretch()
        layout.addLayout(op)

        self.download_progress = QProgressBar()
        self.download_progress.setRange(0, 100)
        self.download_progress.setValue(0)
        self.download_progress.setFormat(tr("waiting_download"))
        self.download_progress.setStyleSheet(
            "QProgressBar{background:rgba(0,0,0,45);border:1px solid rgba(255,255,255,120);"
            "border-radius:8px;font-size:12px;color:#fff;text-align:center;}"
            "QProgressBar::chunk{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,"
            "stop:0 rgba(0,122,255,220),stop:1 rgba(50,180,255,220));border-radius:7px;}")
        layout.addWidget(self.download_progress)

        self.download_current_lbl = QLabel("")
        self.download_current_lbl.setStyleSheet(
            "QLabel{font-size:12px;color:#444;background:transparent;}")
        layout.addWidget(self.download_current_lbl)

        self._refresh_download_queue()
        return w

    def _refresh_download_queue(self):
        if not hasattr(self, "download_queue_table"):
            return
        table = self.download_queue_table
        table.setRowCount(len(self.download_queue))
        for row, task in enumerate(self.download_queue):
            select_item = QTableWidgetItem()
            select_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            select_item.setCheckState(Qt.CheckState.Checked if task.get("selected") else Qt.CheckState.Unchecked)
            select_item.setData(Qt.ItemDataRole.UserRole, task["id"])
            select_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            table.setItem(row, 0, select_item)
            for col in (1, 2, 3, 5):
                item = QTableWidgetItem()
                item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                table.setItem(row, col, item)

            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setTextVisible(True)
            bar.setStyleSheet(
                "QProgressBar{background:rgba(0,0,0,22);border:none;border-radius:3px;"
                "height:6px;text-align:center;color:#444;font-size:10px;}"
                "QProgressBar::chunk{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,"
                "stop:0 #7b61ff,stop:1 #27a8ff);border-radius:3px;}")
            table.setCellWidget(row, 4, bar)

            action_box = QWidget()
            action_box.setStyleSheet("background:transparent;")
            action_layout = QHBoxLayout(action_box)
            action_layout.setContentsMargins(2, 3, 2, 3)
            action_layout.setSpacing(4)
            primary = QPushButton()
            primary.setObjectName("taskPrimary")
            primary.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            primary.setFixedSize(58, 28)
            primary.setStyleSheet(
                "QPushButton{background:rgba(255,255,255,80);border:1px solid rgba(0,0,0,25);"
                "border-radius:7px;color:#333;font-size:12px;}"
                "QPushButton:hover{background:rgba(255,255,255,150);}")
            primary.clicked.connect(lambda _checked=False, tid=task["id"]: self._download_task_pause_resume(tid))
            remove = QPushButton(tr("task_remove"))
            remove.setObjectName("taskRemove")
            remove.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            remove.setFixedSize(50, 28)
            remove.setStyleSheet(
                "QPushButton{background:transparent;border:none;color:#666;font-size:12px;}"
                "QPushButton:hover{color:#e53935;background:rgba(255,255,255,80);border-radius:7px;}")
            remove.clicked.connect(lambda _checked=False, tid=task["id"]: self._download_task_delete(tid))
            action_layout.addWidget(primary)
            action_layout.addWidget(remove)
            table.setCellWidget(row, 6, action_box)
            table.setRowHeight(row, 44)
            self._write_download_queue_row(row, task)
        self._update_overall_download_progress()

    def _download_status_text(self, status):
        return {
            "queued": tr("download_status_queued"),
            "downloading": tr("download_status_downloading"),
            "paused": tr("download_status_paused"),
            "completed": tr("download_status_completed"),
            "failed": tr("download_status_failed"),
            "cancelled": tr("download_status_cancelled"),
        }.get(status, tr("waiting_download"))

    def _write_download_queue_row(self, row, task):
        table = self.download_queue_table
        status = task.get("status", "queued")
        downloaded = int(task.get("downloaded") or 0)
        total = int(task.get("total") or 0)
        name_item = table.item(row, 1)
        if name_item:
            name_item.setText("📱 %s_%s%s" %
                              (task.get("name", ""), task.get("version", ""),
                               tr("genuine_suffix")))
            name_item.setToolTip(self._download_status_text(status))
            if task.get("error"):
                name_item.setToolTip("%s\n%s" % (self._download_status_text(status), task["error"]))
        size_item = table.item(row, 2)
        if size_item:
            size_item.setText("%s / %s" %
                              (format_transfer_size(downloaded),
                               format_transfer_size(total) if total else
                               tr("fetch_on_download")))
        speed_item = table.item(row, 3)
        if speed_item:
            speed = float(task.get("speed") or 0)
            speed_item.setText((format_transfer_size(speed) + "/s") if speed > 0 else "--")
            speed_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        bar = table.cellWidget(row, 4)
        if isinstance(bar, QProgressBar):
            percent = int(task.get("percent") if task.get("percent") is not None else -1)
            if status == "completed":
                percent = 100
            if percent < 0:
                # 未知总大小时不能使用 0,0 忙碌条，否则每行都会显示成半条假进度。
                bar.setRange(0, 100)
                bar.setValue(0)
                bar.setFormat(tr("reading_size"))
            else:
                bar.setRange(0, 100)
                bar.setValue(max(0, min(100, percent)))
                bar.setFormat("%d%%" % max(0, min(100, percent)))
        time_item = table.item(row, 5)
        if time_item:
            elapsed = format_duration(task.get("elapsed") or 0)
            eta = int(task.get("eta") if task.get("eta") is not None else -1)
            time_item.setText("%s / %s" % (elapsed, format_duration(eta) if eta >= 0 else "--:--"))
            time_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        action_box = table.cellWidget(row, 6)
        if action_box:
            primary = action_box.findChild(QPushButton, "taskPrimary")
            if primary:
                if status == "completed":
                    primary.setText(tr("task_open"))
                elif status in ("paused", "failed", "cancelled"):
                    primary.setText(tr("task_resume") if status == "paused" else tr("task_retry"))
                else:
                    primary.setText(tr("task_pause"))

    def _update_download_queue_row(self, task_id):
        if not hasattr(self, "download_queue_table"):
            return
        task = next((q for q in self.download_queue if q["id"] == task_id), None)
        if not task:
            return
        for row in range(self.download_queue_table.rowCount()):
            item = self.download_queue_table.item(row, 0)
            if item and item.data(Qt.ItemDataRole.UserRole) == task_id:
                self._write_download_queue_row(row, task)
                return

    @staticmethod
    def _remove_partial_files(task):
        for path in (task["out"] + ".tmp", task["out"] + ".part"):
            try:
                if os.path.isfile(path):
                    os.remove(path)
            except OSError:
                pass

    def _download_task_pause_resume(self, task_id):
        task = next((q for q in self.download_queue if q["id"] == task_id), None)
        if not task:
            return
        status = task.get("status")
        if status == "completed" and _is_valid_ipa(task["out"], task.get("bundle", "")):
            try:
                os.startfile(os.path.dirname(task["out"]) or IPAS_DIR)
            except Exception:
                QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(task["out"]) or IPAS_DIR))
            return
        if status == "downloading":
            task["status"] = "paused"
            task.pop("_resume_when_done", None)
            worker = self._download_workers.get(task_id)
            if worker:
                worker.pause()
            self._update_download_queue_row(task_id)
            return
        if status == "queued":
            task["status"] = "paused"
            task.pop("_resume_when_done", None)
            worker = self._download_workers.get(task_id)
            if worker:
                worker.pause()
            self._update_download_queue_row(task_id)
            return
        task["status"] = "queued"
        task["error"] = ""
        if task_id in self._download_workers:
            task["_resume_when_done"] = True
            self._update_download_queue_row(task_id)
            return
        self._download_session_ids.add(task_id)
        self._update_download_queue_row(task_id)
        self._start_download([task])

    def _download_task_delete(self, task_id):
        task = next((q for q in self.download_queue if q["id"] == task_id), None)
        if not task:
            return
        worker = self._download_workers.get(task_id)
        if worker:
            task["_remove_when_done"] = True
            task["status"] = "cancelled"
            worker.cancel()
            self._update_download_queue_row(task_id)
            return
        self._remove_partial_files(task)
        self.download_queue = [q for q in self.download_queue if q["id"] != task_id]
        self._download_session_ids.discard(task_id)
        self._refresh_download_queue()

    def _download_clear(self):
        keep = []
        for task in self.download_queue:
            if task["id"] in self._download_workers or task.get("status") in ("queued", "downloading", "paused"):
                keep.append(task)
            else:
                if task.get("status") != "completed":
                    self._remove_partial_files(task)
                self._download_session_ids.discard(task["id"])
        self.download_queue = keep
        self._refresh_download_queue()

    def _download_start(self):
        """"""
        if not self.download_queue:
            MacStyleMessageBox(self, title=tr("empty_queue_title"),
                               message=tr("empty_queue_message"), icon_type="warning").exec()
            return
        tasks = []
        for task in self.download_queue:
            if task.get("status") == "completed" and not _is_valid_ipa(task["out"], task.get("bundle", "")):
                task["status"] = "queued"
                task["downloaded"] = 0
                task["percent"] = 0
            if task.get("status") in ("paused", "failed", "cancelled"):
                task["status"] = "queued"
                task["error"] = ""
                if task["id"] in self._download_workers:
                    task["_resume_when_done"] = True
            if task.get("status") == "queued":
                tasks.append(task)
                self._download_session_ids.add(task["id"])
        if not tasks:
            self._launch_pending_downloads(getattr(self, "_download_email", ""))
            return
        self._refresh_download_queue()
        self._start_download(tasks)

    def _download_log_line(self, line):
        # 下载区只保留一行简短状态，避免展示后端原始输出造成乱码和界面过高。
        text = str(line or "").strip()
        if not text or not hasattr(self, "download_current_lbl"):
            return
        if text.startswith(("[START]", "开始下载")):
            self.download_current_lbl.setText(text.replace("[START]", "", 1).replace(" ...", "").strip())
        elif text.startswith("[OK]"):
            self.download_current_lbl.setText(tr("recent_complete"))
        elif text.startswith(("[FAIL]", "[TIMEOUT]", "[错误]", "[失败]")):
            self.download_current_lbl.setText(tr("download_failed_hint"))

    def _on_download_progress(self, value):
        self._update_overall_download_progress()

    def _update_overall_download_progress(self):
        if not hasattr(self, "download_progress"):
            return
        tasks = self.download_queue
        if not tasks:
            self.download_progress.setRange(0, 100)
            self.download_progress.setValue(0)
            self.download_progress.setFormat(tr("waiting_download"))
            if hasattr(self, "download_current_lbl"):
                self.download_current_lbl.setText("")
            return
        values = []
        for task in tasks:
            if task.get("status") == "completed":
                values.append(100)
                continue
            total = int(task.get("total") or 0)
            downloaded = int(task.get("downloaded") or 0)
            if total > 0:
                values.append(max(0, min(100, int(downloaded * 100 / total))))
                continue
            # Unknown-size tasks must not be counted as a false 0% while
            # their size is still being read.
            pct = int(task.get("percent") if task.get("percent") is not None else -1)
            if pct >= 0:
                values.append(max(0, min(100, pct)))
        overall = int(sum(values) / len(values)) if values else 0
        done = sum(1 for q in tasks if q.get("status") == "completed")
        active = sum(1 for q in tasks if q.get("status") == "downloading")
        waiting = sum(1 for q in tasks if q.get("status") == "queued")
        self.download_progress.setRange(0, 100)
        self.download_progress.setValue(overall)
        self.download_progress.setFormat(
            tr("overall_progress") % (overall, done, len(tasks)))
        if hasattr(self, "download_current_lbl"):
            self.download_current_lbl.setText(tr("active_waiting") % (active, waiting))

    def _download_finished(self):
        self.download_start_btn.setEnabled(True)
        if hasattr(self, "download_current_lbl"):
            self.download_current_lbl.setText(tr("download_closed"))
        if hasattr(self, "_refresh_install_list"):
            self._refresh_install_list()

    # ═════════════════════════════════════════
    # ═════════════════════════════════════════
    def _build_install_tab(self):
        w = QWidget()
        w.setStyleSheet("background:transparent;")
        layout = QVBoxLayout(w)
        layout.setContentsMargins(20, 12, 20, 12)
        layout.setSpacing(10)

        btn_gray = ("QPushButton{background:rgba(255,255,255,70);color:#333;border:1px solid rgba(255,255,255,110);"
                   "border-radius:10px;font-size:13px;font-weight:600;padding:6px 16px;}"
                   "QPushButton:hover{background:rgba(255,255,255,120);}")
        list_style = ("QListWidget{background:rgba(255,255,255,55);border:1px solid rgba(255,255,255,100);"
                      "border-radius:12px;padding:6px;font-size:13px;color:#222;outline:none;}"
                      "QListWidget::item{padding:6px 8px;border-bottom:1px solid rgba(0,0,0,20);}"
                      "QListWidget::item:selected{background:rgba(0,122,255,60);border-radius:8px;}"
                      "QScrollBar:vertical{background:transparent;width:8px;border-radius:4px;margin:0px 2px;}"
                      "QScrollBar::handle:vertical{background:rgba(130,130,130,150);border-radius:4px;min-height:32px;}"
                      "QScrollBar::handle:vertical:hover{background:rgba(100,100,100,200);}"
                      "QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0px;background:none;}")

        head = QHBoxLayout()
        head.setSpacing(8)
        self.install_header_lbl = QLabel(tr("install_header") % IPAS_DIR)
        head.addWidget(self.install_header_lbl)
        head.addStretch()
        self.install_open_dir_btn = QPushButton(tr("open_folder"))
        self.install_open_dir_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.install_open_dir_btn.setStyleSheet(btn_gray)
        self.install_open_dir_btn.clicked.connect(self._install_open_dir)
        head.addWidget(self.install_open_dir_btn)
        self.install_delete_btn = QPushButton(tr("delete_selected"))
        self.install_delete_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.install_delete_btn.setStyleSheet(btn_gray)
        self.install_delete_btn.clicked.connect(self._install_delete_selected)
        head.addWidget(self.install_delete_btn)
        self.install_clear_btn = QPushButton(tr("clear_all"))
        self.install_clear_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.install_clear_btn.setStyleSheet(btn_gray)
        self.install_clear_btn.clicked.connect(self._install_clear_all)
        head.addWidget(self.install_clear_btn)
        self.install_refresh_btn = QPushButton(tr("refresh"))
        self.install_refresh_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.install_refresh_btn.setStyleSheet(btn_gray)
        self.install_refresh_btn.clicked.connect(self._refresh_install_list)
        head.addWidget(self.install_refresh_btn)
        layout.addLayout(head)

        self.install_list = QListWidget()
        self.install_list.setStyleSheet(list_style)
        self.install_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.install_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.install_list.customContextMenuRequested.connect(self._on_install_context_menu)
        self.install_list.itemDoubleClicked.connect(self._install_open_folder)
        layout.addWidget(self.install_list, 1)

        self.install_tip = QLabel(tr("install_tip"))
        tip = self.install_tip
        tip.setStyleSheet("QLabel{font-size:12px;color:#555;background:rgba(255,255,255,40);"
                         "border-radius:10px;padding:10px;}")
        tip.setWordWrap(True)
        layout.addWidget(tip)

        self._refresh_install_list()
        return w

    def _refresh_install_list(self):
        self.install_list.clear()
        if not os.path.isdir(IPAS_DIR):
            return
        files = []
        for fn in os.listdir(IPAS_DIR):
            if fn.lower().endswith(".ipa"):
                full = os.path.join(IPAS_DIR, fn)
                try:
                    if not os.path.isfile(full):
                        continue
                    st = os.stat(full)
                except OSError:
                    continue  # Another task or user may have removed it.
                files.append((fn, st.st_size, st.st_mtime))
        files.sort(key=lambda x: x[2], reverse=True)
        for fn, size, mtime in files:
            dt = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M")
            item = QListWidgetItem("%s\n%s %s  |  %s" %
                                  (fn, tr("size"), format_size(size), dt))
            item.setData(Qt.ItemDataRole.UserRole, os.path.join(IPAS_DIR, fn))
            self.install_list.addItem(item)
        if not files:
            self.install_list.addItem(tr("no_downloaded_ipa"))

    def _on_install_context_menu(self, pos):
        item = self.install_list.itemAt(pos)
        if not item:
            return
        path = item.data(Qt.ItemDataRole.UserRole)
        if not path or not os.path.exists(path):
            return
        menu = QMenu(self)
        act_open = menu.addAction(tr("open_folder_context"))
        act_copy = menu.addAction(tr("copy_path"))
        act_del = menu.addAction(tr("delete"))
        chosen = menu.exec(self.install_list.mapToGlobal(pos))
        if chosen == act_open:
            self._install_open_folder(item)
        elif chosen == act_copy:
            QApplication.clipboard().setText(path)
            MacStyleMessageBox(self, title=tr("copied_title"),
                               message=tr("path_copied") % path, icon_type="success").exec()
        elif chosen == act_del:
            self._install_delete_one(path)

    def _confirm_package_delete(self, paths, title, message):
        # Qt can start AND finish a queued download during the modal dialog.
        # Validate the whole set before deleting even the first unchanged file.
        def snapshot():
            entries = []
            for path in paths:
                try:
                    info = os.lstat(path)
                except OSError:
                    return None
                entries.append((info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns))
            return entries

        if self._package_paths_in_use(paths):
            return False
        before = snapshot()
        if before is not None:
            dlg = MacStyleMessageBox(self, title=title, message=message,
                                     icon_type="question", buttons=[tr("ok"), tr("cancel")])
            if dlg.exec() != QDialog.DialogCode.Accepted or self._package_paths_in_use(paths):
                return False
            if snapshot() == before:
                return True
        MacStyleMessageBox(self, title=tr("delete_failed"), message=localized(
            "安装包已更改或无法读取，未删除任何文件。请重新选择后再试。",
            "A package changed or could not be read. No files were deleted. Select the packages again."),
            icon_type="warning").exec()
        return False

    def _install_delete_one(self, path):
        if not self._confirm_package_delete([path], localized("确认删除", "Confirm deletion"),
                                            tr("confirm_delete_one") % os.path.basename(path)):
            return
        try:
            os.remove(path)
            self._refresh_install_list()
        except OSError as e:
            MacStyleMessageBox(self, title=tr("delete_failed"), message=str(e), icon_type="warning").exec()

    def _install_open_folder(self, item):
        path = item.data(Qt.ItemDataRole.UserRole) if item else None
        if not path:
            return
        folder = os.path.dirname(path)
        try:
            os.startfile(folder)
        except Exception:
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    def _install_open_dir(self):
        """"""
        try:
            os.startfile(IPAS_DIR)
        except Exception:
            QDesktopServices.openUrl(QUrl.fromLocalFile(IPAS_DIR))

    def _install_collect_selected_paths(self):
        """"""
        paths = []
        for item in self.install_list.selectedItems():
            p = item.data(Qt.ItemDataRole.UserRole)
            if p and os.path.exists(p):
                paths.append(p)
        return paths

    def _install_delete_selected(self):
        """"""
        paths = self._install_collect_selected_paths()
        if not paths:
            MacStyleMessageBox(self, title=tr("choose_app_title"), message=tr("select_packages"),
                               icon_type="info").exec()
            return
        names = "\n".join(os.path.basename(p) for p in paths)
        if not self._confirm_package_delete(paths, localized("确认删除", "Confirm deletion"),
                                            tr("confirm_delete_many") % (len(paths), names)):
            return
        failed = []
        for p in paths:
            try:
                os.remove(p)
            except Exception as e:
                failed.append("%s：%s" % (os.path.basename(p), e))
        self._refresh_install_list()
        if failed:
            MacStyleMessageBox(self, title=tr("partial_delete_failed"),
                               message="\n".join(failed), icon_type="warning").exec()
        else:
            MacStyleMessageBox(self, title=localized("已删除", "Deleted"),
                               message=tr("deleted_packages") % len(paths),
                               icon_type="success").exec()

    def _install_clear_all(self):
        """"""
        if not os.path.isdir(IPAS_DIR):
            return
        files = [os.path.join(IPAS_DIR, f) for f in os.listdir(IPAS_DIR)
                 if f.lower().endswith(".ipa") and os.path.isfile(os.path.join(IPAS_DIR, f))]
        if not files:
            MacStyleMessageBox(self, title=tr("choose_app_title"), message=tr("nothing_to_clear"),
                               icon_type="info").exec()
            return
        if not self._confirm_package_delete(files, localized("确认清空", "Confirm clear"),
                                            tr("confirm_clear") % (len(files), IPAS_DIR)):
            return
        failed = 0
        for p in files:
            try:
                os.remove(p)
            except Exception:
                failed += 1
        self._refresh_install_list()
        if failed:
            MacStyleMessageBox(self, title=localized("清空结果", "Clear result"),
                               message=tr("clear_result") % failed,
                               icon_type="warning").exec()
        else:
            MacStyleMessageBox(self, title=localized("已清空", "Cleared"),
                               message=tr("cleared_packages") % len(files),
                               icon_type="success").exec()

# ─────────────────────────────────────────────
# ─────────────────────────────────────────────
    def _package_paths_in_use(self, paths):
        selected = {os.path.normcase(os.path.abspath(path)) for path in paths}
        active = {os.path.normcase(os.path.abspath(task["out"])) for task in self.download_queue
                  if task["id"] in self._download_workers}
        if selected & active:
            MacStyleMessageBox(self, title=localized("文件正在使用", "File is in use"),
                               message=localized("请先暂停或结束相关下载，再删除安装包。",
                                                 "Pause or finish the matching download before deleting its package."),
                               icon_type="info").exec()
            return True
        return False


def _frozen_smoke_test(report_path):
    """Opt-in packaging check. No Apple credentials or network requests."""
    from pathlib import Path
    import hashlib
    from prepare_engine import EXE_SHA256
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance() or QApplication([])
    # The offscreen platform does not enumerate Windows fallback fonts.
    from PyQt6.QtGui import QFontDatabase
    for name in ("msyh.ttc", "seguiemj.ttf"):
        font_path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / name
        if font_path.is_file():
            QFontDatabase.addApplicationFont(str(font_path))
    app.setFont(QFont("Microsoft YaHei"))
    class TestSettings(SettingsDialog):
        def _refresh_status(self):
            pass
    settings = TestSettings()
    settings.twofa_row_widget.setVisible(True)
    settings.status_card.setText(tr("twofa_status_html"))
    settings.show()
    app.processEvents()
    # Exercise the same automatic route discovery used by the login button.
    # The CLI checks below deliberately use direct mode and cannot cover it.
    auto_routes = _candidate_proxies()
    automatic_proxy = _resolve_proxy()
    https_ready, https_error = False, ""
    try:
        context = ssl.create_default_context()
        _build_opener("")
        https_ready = context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
    except Exception as exc:
        https_error = str(exc)
    version_rc, version_out = run_tool(["--version"], timeout=15, proxy="")
    info_rc, info_out = run_tool(["auth", "info", "--format", "json", "--non-interactive"], timeout=15, proxy="")
    startup = MacStyleMessageBox(title=tr("startup_title"), message=startup_login_message(),
                                 icon_type="info", rich_message=True)
    startup.show()
    app.processEvents()
    startup_label = startup.message_label
    report = {
        "application_version": APP_VERSION,
        "engine_version": version_out,
        "engine_sha256": hashlib.sha256(Path(IPATOOL_PATH).read_bytes()).hexdigest() if IPATOOL_PATH else "",
        "qt_widgets_loaded": True,
        "https_context_ready": https_ready,
        "https_context_error": https_error,
        "automatic_proxy_detection_completed": bool(auto_routes) and isinstance(automatic_proxy, str),
        "fresh_session_not_logged_in": info_rc == 1 and "keyring" in info_out.lower(),
        "status_text_fits": settings.status_card.height() >= settings.status_card.heightForWidth(settings.status_card.width()),
        "startup_text_fits": startup_label.height() >= startup_label.heightForWidth(startup_label.width()),
        "settings_version_label_clean": "ipatool" not in tr("software_version").lower() and APP_VERSION in tr("software_version"),
        "account_region_metadata_ready": _engine_account_country(0,
            '{"success":true,"email":"check@example.invalid","storeFront":"143441-1,34","countryCode":"US"}') == "us",
        "uses_independent_python_sap": False,
    }
    report["passed"] = (version_rc == 0 and ENGINE_VERSION in version_out and
                        report["https_context_ready"] and
                        report["fresh_session_not_logged_in"] and report["status_text_fits"] and
                        report["startup_text_fits"] and report["settings_version_label_clean"] and
                        report["account_region_metadata_ready"] and
                        report["automatic_proxy_detection_completed"] and
                        report["engine_sha256"] == EXE_SHA256)
    target = Path(report_path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    settings.grab().save(str(target.with_suffix(".png")))
    startup.grab().save(str(target.with_name(target.stem + "-startup.png")))
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    settings.reject()
    startup.reject()
    _shutdown_engine()
    return 0 if report["passed"] else 1


def _search_smoke_test(report_path):
    """Opt-in public API check through the packaged search worker, no account."""
    from pathlib import Path
    import traceback
    report = {"application_version": APP_VERSION, "passed": False}
    try:
        captured, errors = [], []
        worker = SearchWorker("iplayer", "us", 5)
        worker.signals.data.connect(captured.append)
        worker.signals.error.connect(errors.append)
        worker.run()
        report.update(result_count=len(captured[0]) if captured else 0, errors=errors)
        report["passed"] = bool(captured and captured[0] and not errors)
    except Exception:
        report["traceback"] = traceback.format_exc()
    Path(report_path).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    _shutdown_engine()
    return 0 if report["passed"] else 1


def main():
    if "--search-test" in sys.argv:
        index = sys.argv.index("--search-test")
        if index + 1 >= len(sys.argv):
            raise ValueError("--search-test requires a report file path")
        sys.exit(_search_smoke_test(sys.argv[index + 1]))
    if "--self-test" in sys.argv:
        index = sys.argv.index("--self-test")
        if index + 1 >= len(sys.argv):
            raise ValueError("--self-test requires a report file path")
        sys.exit(_frozen_smoke_test(sys.argv[index + 1]))
    try:
        _clear_runtime_auth()
        app = QApplication(sys.argv)
        try:
            from PyQt6.QtCore import QTranslator
            import PyQt6 as _pq
            _td = os.path.join(os.path.dirname(_pq.__file__), "Qt6", "translations")
            for _qm in ("qt_zh_CN.qm", "qtbase_zh_CN.qm"):
                _tr = QTranslator()
                if _tr.load(_qm, _td):
                    app.installTranslator(_tr)
        except Exception:
            pass
        app.setQuitOnLastWindowClosed(False)
        font = QFont()
        font.setFamily("Microsoft YaHei")
        app.setFont(font)
        app.setStyleSheet("""""")
        win = TransparentMacWindow()
        win.show()
        win.raise_()
        win.activateWindow()
        if not IPATOOL_PATH:
            QTimer.singleShot(600, lambda: MacStyleMessageBox(
                win, title="软件组件异常",
                message="内部下载组件缺失，当前程序可能不完整。\n请重新下载完整的软件。",
                icon_type="warning").exec())
        else:
            win._arm_startup_login_tip()
        sys.exit(app.exec())
    except Exception as e:
        QMessageBox.critical(None, "错误", "程序发生错误:\n%s" % e)

if __name__ == "__main__":
    try:
        main()
    except Exception as _f:
        import traceback
        _show_error("致命错误", "%s\n\n%s" % (_f, traceback.format_exc()))
