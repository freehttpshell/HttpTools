#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""HttpTools 启动入口。"""

import os
import sys
import time
import traceback

# 打包成无控制台的 GUI 程序后，sys.stdout / sys.stderr 可能是 None，
# 此时 print() / traceback.print_exc() 会抛 AttributeError。先兜一层空写入器。
if sys.stdout is None or sys.stderr is None:
    import io

    class _NullIO(io.TextIOBase):
        def write(self, s):
            return len(s)

        def flush(self):
            pass

    if sys.stdout is None:
        sys.stdout = _NullIO()
    if sys.stderr is None:
        sys.stderr = _NullIO()

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PySide6.QtCore import Qt, QLockFile
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from controllers.config_controller import db_init

# 单开锁文件：放在用户数据目录（数据库同目录），所有运行形态共用一把
# —— 不管 exe 在哪个文件夹、源码跑还是打包跑，同一台机器上只允许一个实例
_LOCK_PATH = os.path.join(os.path.expanduser("~"), ".HttpTools", "HttpTools.lock")

# ---------- 是否允许多开 ----------
# False：只能单开（同一台机器同时只有一个程序在运行，重复打开会把已经在
#        运行的那个切到前台，自己不启动）
# True ：允许多开，不做任何单开检查
ALLOW_MULTI_INSTANCE = False

# 唤起通道的名字（Windows 上就是一个命名管道）。同机同用户只有一个服务端
_IPC_NAME = "HttpTools-single-instance-ipc"
# 第二个实例等第一个实例响应的上限，超时就当对方不支持（老版本/刚启动）直接退出
_IPC_TIMEOUT_MS = 800


def _notify_running_instance(name=None):
    """第二个实例：通知已在运行的实例把窗口叫到前台。

    返回 True 表示通知发出去了；False 表示连不上对方
    （对方还没起好、或是老版本没这个通道）——两种情况都静默退出，
    不弹任何提示。

    name 参数给测试注入独立通道用，生产传 None 走默认。
    """
    # 第一个实例可能正在启动：锁已经拿到、但监听通道还没建好。
    # 失败时短重试几次，避免用户「双击了但什么都没发生」。
    for attempt in range(3):
        sock = QLocalSocket()
        sock.connectToServer(name or _IPC_NAME)
        if sock.waitForConnected(_IPC_TIMEOUT_MS if attempt == 0 else 200):
            break
        sock.abort()
        if attempt < 2:
            time.sleep(0.08)
    else:
        return False
    try:
        sock.write(b"show")                    # 内容不重要，连上就是「唤起」
        sock.flush()
        sock.waitForBytesWritten(_IPC_TIMEOUT_MS)
    finally:
        sock.disconnectFromServer()
    return True


def _start_ipc_server(on_activate, name=None):
    """第一个实例：起本地套接字服务端，收到唤起请求就调 on_activate()。

    用 QLocalServer（Windows 下是命名管道）而不是窗口消息：
    不依赖窗口标题、不怕窗口被托盘藏起来，也不需要提权。
    服务端对象要一直持有（返回值），否则事件循环一跑就被回收了。

    name 参数给测试注入独立通道用，生产传 None 走默认。
    """
    server_name = name or _IPC_NAME
    QLocalServer.removeServer(server_name)     # 清掉上次崩溃残留的管道
    srv = QLocalServer()

    def _on_new_connection():
        while srv.hasPendingConnections():
            conn = srv.nextPendingConnection()
            if conn is None:
                continue
            # 请求体无所谓，读到连接关闭即可；不读的话对端可能写失败
            try:
                conn.waitForReadyRead(_IPC_TIMEOUT_MS)
                while conn.bytesAvailable():
                    conn.readAll()
            except RuntimeError:
                pass
            conn.disconnectFromServer()
            conn.deleteLater()
        try:
            on_activate()
        except Exception:
            # 窗口销毁、状态异常等都不能让唤起通道把主程序带崩
            pass

    srv.newConnection.connect(_on_new_connection)
    if not srv.listen(server_name):
        return None
    return srv


def _acquire_single_instance(lock_path=None):
    """拿单开锁；已经有实例在跑就唤起它并返回 None（本进程随后退出）。

    ALLOW_MULTI_INSTANCE 为 True 时直接返回一个无锁占位，不做检查。

    用 QLockFile 而不是 Windows 命名互斥量：
    - 进程正常退出 / 被杀，锁文件自动释放（Windows 上是独占打开，
      句柄一关别的进程就能锁上）；
    - 程序崩溃残留的旧锁，QLockFile 会按「锁里的进程号还活着吗」
      自动判定为过期并接管，不会出现「上次没退干净就再也打不开」。

    lock_path 参数给测试注入临时路径用，生产传 None 走默认。
    """
    if ALLOW_MULTI_INSTANCE:
        return object()              # 占位，保持调用方「拿锁-持有」的流程不变
    path = lock_path or _LOCK_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    lock = QLockFile(path)
    if not lock.tryLock(0):          # 0 = 不等待，锁不上立刻失败
        # 锁不上 = 已经有一个在跑：让它把窗口切到前台（托盘里的也显示
        # 出来），本进程不弹提示、直接走人
        _notify_running_instance()
        return None
    return lock


def main():
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeMenuBar, True)
    app = QApplication(sys.argv)
    app.setApplicationName("HttpTools")
    app.setOrganizationName("HttpTools")

    # 单开检查要放在建主窗口之前：第二个实例什么资源都不该碰
    #（数据库、配置），唤起完就走
    lock = _acquire_single_instance()
    if lock is None:
        return 0
    # lock 持有到 main 返回（app.exec 结束），进程活着锁就有效

    # 唤起通道：窗口要等 MainWindow 建好之后才有，先用容器占位
    window_holder = {}

    def _activate_existing():
        win = window_holder.get("win")
        if win is not None:
            win.activate_from_second_instance()

    # 多开模式下绝不能建通道：listen() 前会 removeServer 同名管道，
    # 那会把先启动实例的唤起通道一起删掉。
    ipc_server = _start_ipc_server(_activate_existing) \
        if not ALLOW_MULTI_INSTANCE else None

    db_init()

    from models import repo
    repo.ensure_schema()
    repo.seed_demo()

    from views.main_window import MainWindow
    # 全局 logo：任务栏、Alt+Tab、托盘都用它（exe 文件本身的图标由
    # pyside6-deploy 的 icon 参数从 logo.png 转出来的 logo.ico 注入）
    from utils.icon_util import get_logo_icon
    app.setWindowIcon(get_logo_icon())


    from utils.config_util import config_config  # noqa: F401  触发配置加载
    repo.seed_default_global_headers()

    win = MainWindow()
    window_holder["win"] = win          # 唤起通道从这里取窗口
    win.show()
    # ipc_server 持有到 app.exec 结束（局部变量随 main 存活，别删）
    _ = ipc_server
    return app.exec()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException:
        # 兜底：启动期抛到顶层的异常，弹框告诉用户而不是静默退出
        traceback.print_exc()
        try:
            from PySide6.QtWidgets import QApplication, QMessageBox

            from utils.confirm import notify

            QApplication.instance() or QApplication(sys.argv)
            notify(None, "HttpTools 启动失败", traceback.format_exc(),
                   ok_text="退出应用", icon=QMessageBox.Icon.Critical)
        except Exception:
            pass
        raise
