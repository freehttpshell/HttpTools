from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QGridLayout,
    QPushButton, QLabel, QScrollArea, QVBoxLayout
)
from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QStyle

# 全部 QStyle::StandardPixmap 枚举
SP_LIST = [
    ("SP_TitleBarMenuButton", QStyle.StandardPixmap.SP_TitleBarMenuButton),
    ("SP_TitleBarMinButton", QStyle.StandardPixmap.SP_TitleBarMinButton),
    ("SP_TitleBarMaxButton", QStyle.StandardPixmap.SP_TitleBarMaxButton),
    ("SP_TitleBarCloseButton", QStyle.StandardPixmap.SP_TitleBarCloseButton),
    ("SP_TitleBarNormalButton", QStyle.StandardPixmap.SP_TitleBarNormalButton),
    ("SP_TitleBarShadeButton", QStyle.StandardPixmap.SP_TitleBarShadeButton),
    ("SP_TitleBarUnshadeButton", QStyle.StandardPixmap.SP_TitleBarUnshadeButton),
    ("SP_TitleBarContextHelpButton", QStyle.StandardPixmap.SP_TitleBarContextHelpButton),
    ("SP_DockWidgetCloseButton", QStyle.StandardPixmap.SP_DockWidgetCloseButton),

    ("SP_MessageBoxInformation", QStyle.StandardPixmap.SP_MessageBoxInformation),
    ("SP_MessageBoxWarning", QStyle.StandardPixmap.SP_MessageBoxWarning),
    ("SP_MessageBoxCritical", QStyle.StandardPixmap.SP_MessageBoxCritical),
    ("SP_MessageBoxQuestion", QStyle.StandardPixmap.SP_MessageBoxQuestion),

    ("SP_DesktopIcon", QStyle.StandardPixmap.SP_DesktopIcon),
    ("SP_ComputerIcon", QStyle.StandardPixmap.SP_ComputerIcon),
    ("SP_TrashIcon", QStyle.StandardPixmap.SP_TrashIcon),
    ("SP_DirClosedIcon", QStyle.StandardPixmap.SP_DirClosedIcon),
    ("SP_DirOpenIcon", QStyle.StandardPixmap.SP_DirOpenIcon),
    ("SP_DirIcon", QStyle.StandardPixmap.SP_DirIcon),
    ("SP_DirLinkIcon", QStyle.StandardPixmap.SP_DirLinkIcon),
    ("SP_DirHomeIcon", QStyle.StandardPixmap.SP_DirHomeIcon),
    ("SP_FileIcon", QStyle.StandardPixmap.SP_FileIcon),
    ("SP_FileLinkIcon", QStyle.StandardPixmap.SP_FileLinkIcon),

    ("SP_DriveFDIcon", QStyle.StandardPixmap.SP_DriveFDIcon),
    ("SP_DriveHDIcon", QStyle.StandardPixmap.SP_DriveHDIcon),
    ("SP_DriveCDIcon", QStyle.StandardPixmap.SP_DriveCDIcon),
    ("SP_DriveDVDIcon", QStyle.StandardPixmap.SP_DriveDVDIcon),
    ("SP_DriveNetIcon", QStyle.StandardPixmap.SP_DriveNetIcon),

    ("SP_ArrowUp", QStyle.StandardPixmap.SP_ArrowUp),
    ("SP_ArrowDown", QStyle.StandardPixmap.SP_ArrowDown),
    ("SP_ArrowLeft", QStyle.StandardPixmap.SP_ArrowLeft),
    ("SP_ArrowRight", QStyle.StandardPixmap.SP_ArrowRight),
    ("SP_ArrowBack", QStyle.StandardPixmap.SP_ArrowBack),
    ("SP_ArrowForward", QStyle.StandardPixmap.SP_ArrowForward),

    ("SP_DialogOkButton", QStyle.StandardPixmap.SP_DialogOkButton),
    ("SP_DialogCancelButton", QStyle.StandardPixmap.SP_DialogCancelButton),
    ("SP_DialogCloseButton", QStyle.StandardPixmap.SP_DialogCloseButton),
    ("SP_DialogOpenButton", QStyle.StandardPixmap.SP_DialogOpenButton),
    ("SP_DialogSaveButton", QStyle.StandardPixmap.SP_DialogSaveButton),
    ("SP_DialogApplyButton", QStyle.StandardPixmap.SP_DialogApplyButton),
    ("SP_DialogResetButton", QStyle.StandardPixmap.SP_DialogResetButton),
    ("SP_DialogNoButton", QStyle.StandardPixmap.SP_DialogNoButton),
    ("SP_DialogYesButton", QStyle.StandardPixmap.SP_DialogYesButton),
    ("SP_DialogHelpButton", QStyle.StandardPixmap.SP_DialogHelpButton),
    ("SP_DialogDiscardButton", QStyle.StandardPixmap.SP_DialogDiscardButton),

    ("SP_FileDialogBack", QStyle.StandardPixmap.SP_FileDialogBack),
    ("SP_FileDialogNewFolder", QStyle.StandardPixmap.SP_FileDialogNewFolder),
    ("SP_FileDialogDetailedView", QStyle.StandardPixmap.SP_FileDialogDetailedView),
    ("SP_FileDialogListView", QStyle.StandardPixmap.SP_FileDialogListView),
    ("SP_FileDialogContentsView", QStyle.StandardPixmap.SP_FileDialogContentsView),
    ("SP_FileDialogInfoView", QStyle.StandardPixmap.SP_FileDialogInfoView),

    ("SP_BrowserReload", QStyle.StandardPixmap.SP_BrowserReload),
    ("SP_BrowserStop", QStyle.StandardPixmap.SP_BrowserStop),
    ("SP_CommandLink", QStyle.StandardPixmap.SP_CommandLink),
    ("SP_ToolBarHorizontalExtensionButton", QStyle.StandardPixmap.SP_ToolBarHorizontalExtensionButton),
    ("SP_ToolBarVerticalExtensionButton", QStyle.StandardPixmap.SP_ToolBarVerticalExtensionButton),

    ("SP_MediaPlay", QStyle.StandardPixmap.SP_MediaPlay),
    ("SP_MediaPause", QStyle.StandardPixmap.SP_MediaPause),
    ("SP_MediaStop", QStyle.StandardPixmap.SP_MediaStop),
    ("SP_MediaSkipForward", QStyle.StandardPixmap.SP_MediaSkipForward),
    ("SP_MediaSkipBackward", QStyle.StandardPixmap.SP_MediaSkipBackward),
    ("SP_MediaVolume", QStyle.StandardPixmap.SP_MediaVolume),
    ("SP_MediaVolumeMuted", QStyle.StandardPixmap.SP_MediaVolumeMuted),

    ("SP_LineEditClearButton", QStyle.StandardPixmap.SP_LineEditClearButton),
    ("SP_CustomBase", QStyle.StandardPixmap.SP_CustomBase),
]


class IconViewerWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("QStyle StandardPixmap 图标预览器")
        self.resize(1020, 720)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        container = QWidget()
        scroll.setWidget(container)
        self.setCentralWidget(scroll)

        layout = QGridLayout(container)
        layout.setSpacing(14)

        col_count = 4
        style = self.style()

        for idx, (name, enum_val) in enumerate(SP_LIST):
            row = idx // col_count
            col = idx % col_count

            icon: QIcon = style.standardIcon(enum_val)

            btn = QPushButton()
            btn.setIcon(icon)
            btn.setIconSize(QSize(32, 32))
            btn.setFixedSize(64, 64)

            label = QLabel(f"<b>{name}</b><br/>val={enum_val}")
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setWordWrap(True)

            cell_layout = QVBoxLayout()
            cell_layout.addWidget(btn, alignment=Qt.AlignmentFlag.AlignCenter)
            cell_layout.addWidget(label)

            cell_widget = QWidget()
            cell_widget.setLayout(cell_layout)
            layout.addWidget(cell_widget, row, col)


if __name__ == "__main__":
    app = QApplication()
    win = IconViewerWindow()
    win.show()
    app.exec()
