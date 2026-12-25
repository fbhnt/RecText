import QtQuick
import QtQuick.Controls
import ".."

Rectangle {
    id: root

    signal toggleTheme()
    signal openSettings()
    signal openSetup()
    signal openProperties()
    signal reloadEngine()
    signal pickFiles()
    signal pickFolder()
    signal minimizeRequested()
    signal closeRequested()

    property bool showImport: false
    readonly property bool failed: bridge.engineStatus.status === "error"
    readonly property bool downloading: !!bridge.modelTransfer.running
    readonly property bool needsSetup: downloading || (bridge.engineStatus.activeBackend !== "auto"
        && (!!bridge.modelPlan.error || !!bridge.modelPlan.needsCudaRuntime
            || (bridge.modelPlan.missing || []).length > 0 || !!bridge.modelPlan.needsFFmpeg))
    height: 48
    color: Theme.bgSurface

    Rectangle {
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        height: 1
        color: Theme.borderHairline
    }

    Item {
        objectName: "titleDragArea"
        anchors.left: parent.left
        anchors.right: titleActions.left
        height: parent.height
        DragHandler {
            target: null
            acceptedButtons: Qt.LeftButton
            onActiveChanged: if (active) root.Window.window.startSystemMove()
        }
    }

    Row {
        id: brand
        anchors.left: parent.left
        anchors.leftMargin: 16
        anchors.verticalCenter: parent.verticalCenter
        spacing: 9

        Rectangle {
            width: 28
            height: 28
            radius: 7
            color: Theme.brand
            anchors.verticalCenter: parent.verticalCenter

            UiIcon {
                anchors.centerIn: parent
                glyph: "audio-lines"
                size: 19
                color: "#FFFFFF"
            }
        }

        Text {
            text: "RecText"
            font.family: Theme.fontFamily
            font.pixelSize: 17
            font.weight: Font.DemiBold
            color: Theme.textPrimary
            anchors.verticalCenter: parent.verticalCenter
        }
    }

    Rectangle {
        id: gpuStatus
        objectName: "gpuStatus"
        anchors.left: brand.right
        anchors.leftMargin: 16
        anchors.verticalCenter: parent.verticalCenter
        readonly property real fixedWidth: 18 + gpuIcon.width + gpuDivider.width
                                           + vramStatus.width + gpuDetails.spacing * 3
        width: Math.min(titleActions.x - x - 10, fixedWidth + Math.ceil(gpuName.implicitWidth))
        height: 30
        radius: 6
        color: Theme.bgSubtle
        states: State {
            name: "failed"
            when: root.failed || root.needsSetup
            PropertyChanges { target: gpuStatus; color: Theme.accentSoft }
        }
        transitions: Transition {
            ColorAnimation { duration: Theme.motion }
        }

        Row {
            id: gpuDetails
            anchors.centerIn: parent
            spacing: 7

            UiIcon {
                id: gpuIcon
                glyph: root.needsSetup ? "download" : root.failed ? "circle-alert" : "cpu"
                size: 16
                color: root.failed || root.needsSetup ? Theme.accent : bridge.engineStatus.status === "ready" ? Theme.green : Theme.textMuted
                anchors.verticalCenter: parent.verticalCenter
            }

            Text {
                id: gpuName
                width: Math.max(0, gpuStatus.width - gpuStatus.fixedWidth)
                text: bridge.engineStatus.deviceName || "GPU"
                font.family: Theme.latin
                font.pixelSize: 14
                font.weight: Font.Medium
                color: Theme.textPrimary
                elide: Text.ElideMiddle
                anchors.verticalCenter: parent.verticalCenter
            }

            Rectangle {
                id: gpuDivider
                width: 1
                height: 15
                color: Theme.borderStrong
                anchors.verticalCenter: parent.verticalCenter
            }

            Text {
                id: vramStatus
                text: root.downloading ? "下载中 " + Math.floor(bridge.modelTransfer.progress * 100) + "%"
                      : root.needsSetup ? "补齐资源"
                      : root.failed ? (bridge.engineStatus.activeBackend === "auto" ? "检测失败 · 重试" : "加载失败 · 重试")
                      : bridge.engineStatus.status === "loading" && bridge.engineStatus.activeBackend === "auto" ? "检测中"
                      : bridge.engineStatus.status === "loading" ? "加载中"
                      : bridge.engineStatus.vramText || "显存待机"
                font.family: Theme.fontFamily
                font.pixelSize: 13
                color: root.failed || root.needsSetup ? Theme.accent : Theme.textSecondary
                anchors.verticalCenter: parent.verticalCenter
            }
        }

        ToolTip.visible: gpuHover.hovered && (root.needsSetup || root.failed || gpuName.truncated)
        ToolTip.delay: 500
        ToolTip.text: root.needsSetup ? "查看转写资源和下载进度"
                    : root.failed ? (bridge.engineStatus.error || "模型加载失败，点击重试") : gpuName.text
        HoverHandler {
            id: gpuHover
            cursorShape: root.needsSetup || root.failed ? Qt.PointingHandCursor : Qt.ArrowCursor
        }
        TapHandler {
            enabled: root.needsSetup || root.failed
            onTapped: root.needsSetup ? root.openSetup() : root.reloadEngine()
        }
    }

    Row {
        id: titleActions
        anchors.right: parent.right
        anchors.top: parent.top
        height: root.height - 1
        spacing: 2

        PillButton {
            visible: root.showImport
            anchors.verticalCenter: parent.verticalCenter
            glyph: "file-plus-2"
            tip: "添加音视频文件"
            variant: "accent"
            h: 32
            onClicked: root.pickFiles()
        }

        PillButton {
            visible: root.showImport
            anchors.verticalCenter: parent.verticalCenter
            glyph: "folder-plus"
            tip: "导入文件夹"
            variant: "ghost"
            h: 32
            onClicked: root.pickFolder()
        }

        PillButton {
            objectName: "propertiesButton"
            anchors.verticalCenter: parent.verticalCenter
            glyph: "circle-alert"
            tip: "关于 RecText"
            variant: "ghost"
            h: 32
            onClicked: root.openProperties()
        }

        PillButton {
            objectName: "themeButton"
            anchors.verticalCenter: parent.verticalCenter
            glyph: Theme.dark ? "sun" : "moon"
            tip: Theme.dark ? "切换浅色主题" : "切换深色主题"
            variant: "ghost"
            h: 32
            onClicked: root.toggleTheme()
        }

        PillButton {
            anchors.verticalCenter: parent.verticalCenter
            glyph: "settings"
            tip: "设置"
            variant: "ghost"
            h: 32
            onClicked: root.openSettings()
        }

        Rectangle {
            width: 1
            height: 19
            color: Theme.borderHairline
            anchors.verticalCenter: parent.verticalCenter
        }

        PillButton {
            glyph: "minus"
            tip: "最小化"
            variant: "ghost"
            width: root.height - 1
            h: root.height - 1
            radiusVal: 0
            onClicked: root.minimizeRequested()
        }

        PillButton {
            glyph: "x"
            tip: "关闭"
            variant: "close"
            width: root.height - 1
            h: root.height - 1
            radiusVal: 0
            onClicked: root.closeRequested()
        }
    }
}
