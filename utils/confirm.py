#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一的弹窗工具：按钮文字按语境自定义。

为什么不用 QMessageBox.question() / warning()：它们只会给 Qt 的
「标准按钮」，未加载 Qt 中文翻译时按钮显示 Yes / No / OK；而
「是 / 否」放在具体语境里也读不出后果（是关闭？是删除？）。所以
项目里所有弹窗都走这里，按动作给按钮起名字：
「仍然关闭」/「删除」/「清空」/「知道了」……

三种形态：

- ``ask(...)``      确认框（两个按钮），返回 (是否确认, 复选框是否勾选)
- ``notify(...)``   告知框（一个按钮），用于警告 / 成功 / 失败提示
- ``ask_text(...)`` 单行输入框，返回 (文本, 是否确认)

用法::

    ok, _ = ask(self, "删除请求", "确定删除请求「x」吗？", ok_text="删除")
    if not ok:
        return

    notify(self, "文件格式不正确", text, icon=QMessageBox.Icon.Warning)
"""

from PySide6.QtWidgets import QCheckBox, QMessageBox


def run(box):
    """执行一个配好的 QMessageBox，返回是否点了「接受」类按钮。

    ⚠️ 单独抽成函数是为了测试：离屏环境下 exec() 会挂住，
    测试里把本函数替换成固定返回值即可（见 tests/test_tab_close.py）。
    """
    box.exec()
    clicked = box.clickedButton()
    if clicked is None:          # 直接按 Esc 关窗：不是按钮点击
        return False
    return box.buttonRole(clicked) == QMessageBox.ButtonRole.AcceptRole


def ask(parent, title, text, ok_text="确定", cancel_text="取消",
        checkbox_text=None):
    """弹一个确认框，返回 (是否确认, 复选框是否勾选)。

    - ok_text / cancel_text：两个按钮的文案，按当前动作起名。
    - 默认按钮与 Esc 都落在「取消」上：误按回车不会把东西删掉。
    - checkbox_text 传了就加一个复选框（如「以后不再提示」）。
    """
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setText(text)
    box.setIcon(QMessageBox.Icon.Question)

    box.addButton(ok_text, QMessageBox.ButtonRole.AcceptRole)
    cancel_btn = box.addButton(cancel_text, QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(cancel_btn)
    box.setEscapeButton(cancel_btn)

    if checkbox_text:
        box.setCheckBox(QCheckBox(checkbox_text, box))

    confirmed = run(box)
    checked = bool(box.checkBox() is not None and box.checkBox().isChecked())
    return confirmed, checked


def notify(parent, title, text, ok_text="知道了",
           icon=QMessageBox.Icon.Information):
    """弹一个只有一个按钮的告知框（警告 / 错误 / 成功提示）。

    按钮文字同样按语境来：失败类一般「知道了」，启动失败是「退出应用」。
    没有返回值——用户只能看完关掉，不存在「确认/取消」的分支。
    """
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setText(text)
    box.setIcon(icon)
    only_btn = box.addButton(ok_text, QMessageBox.ButtonRole.AcceptRole)
    box.setDefaultButton(only_btn)
    box.setEscapeButton(only_btn)
    run(box)


def _exec_accept(dialog):
    """执行模态对话框，返回是否点了「确定」。

    ⚠️ 与 run() 一样是测试缝：离屏下 exec() 会挂住，测试里替换掉。
    """
    from PySide6.QtWidgets import QDialog
    return dialog.exec() == QDialog.DialogCode.Accepted


def ask_text(parent, title, label, text="", ok_text="确定",
             cancel_text="取消"):
    """单行文本输入框，返回 (文本, 是否确认)。

    等价于 QInputDialog.getText，但确定/取消按钮的文字可以自定义，
    不会出现英文 OK / Cancel。取消时文本返回空串。
    """
    from PySide6.QtWidgets import QInputDialog
    dlg = QInputDialog(parent)
    dlg.setWindowTitle(title)
    dlg.setLabelText(label)
    dlg.setTextValue(text)
    dlg.setOkButtonText(ok_text)
    dlg.setCancelButtonText(cancel_text)
    if not _exec_accept(dlg):
        return "", False
    return dlg.textValue(), True
