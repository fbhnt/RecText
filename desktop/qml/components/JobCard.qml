import QtQuick
import ".."

Rectangle {
    id: root

    required property string jobId
    required property string name
    required property string mediaType
    required property string sourcePath
    required property string sizeText
    required property string durationText
    required property string status
    required property real progress
    required property string stage
    required property string partialText
    required property string previewText
    required property int charCount
    required property string langLabel
    required property string speedText
    required property string errorMsg
    required property int savedCount

    signal openRequested()
    signal copyRequested()
    signal exportRequested()
    signal retryRequested()
    signal cancelRequested()
    signal deleteRequested()

    readonly property bool running: status === "extracting" || status === "transcribing"
    readonly property bool complete: status === "completed"
    readonly property bool failed: status === "failed" || status === "cancelled"
    readonly property int percent: Math.round(Math.max(0, Math.min(1, progress)) * 100)
    readonly property bool saveFailed: complete && !!errorMsg
    readonly property string stateIcon: saveFailed ? "circle-alert"
                                               : complete ? "circle-check"
                                               : failed ? "circle-alert"
                                               : running ? "audio-lines"
                                               : "clock-3"
    readonly property string stateLabel: saveFailed ? "保存失败"
                                                : complete ? "已完成"
                                                : status === "failed" ? "识别失败"
                                                : status === "cancelled" ? "已取消"
                                                : status === "extracting" ? "提取音频"
                                                : status === "transcribing" ? percent + "%"
                                                : status === "queued" ? "等待中" : "待开始"
    readonly property color stateColor: saveFailed ? Theme.amber : complete ? Theme.green : failed ? Theme.accent
                                                : running ? Theme.accent : Theme.textSecondary

    width: parent ? parent.width : 720
    height: 60
    radius: 8
    color: Theme.bgSurface
    border.width: 1
    border.color: Theme.borderHairline

    Behavior on border.color {
        ColorAnimation { duration: Theme.motion }
    }

    Rectangle {
        anchors.fill: parent
        anchors.margins: 1
        radius: 7
        color: Theme.accentSoft
        opacity: rowHover.hovered ? 0.65 : 0
        Behavior on opacity {
            NumberAnimation { duration: Theme.fast; easing.type: Easing.OutCubic }
        }
    }

    HoverHandler {
        id: rowHover
        cursorShape: Qt.PointingHandCursor
    }

    MouseArea {
        anchors.fill: parent
        acceptedButtons: Qt.LeftButton
        onClicked: root.openRequested()
    }

    Row {
        anchors.fill: parent
        anchors.leftMargin: 12
        anchors.rightMargin: 12
        spacing: 10

        Rectangle {
            id: fileIcon
            width: 36
            height: 36
            radius: 7
            color: root.mediaType === "video" ? Theme.blueSoft : Theme.accentSoft
            anchors.verticalCenter: parent.verticalCenter

            UiIcon {
                anchors.centerIn: parent
                glyph: root.mediaType === "video" ? "file-video-2" : "file-audio-2"
                size: 21
                color: root.mediaType === "video" ? Theme.blue : Theme.accent
            }
        }

        Column {
            width: parent.width - fileIcon.width - stateSlot.width - actions.width - parent.spacing * 3
            anchors.verticalCenter: parent.verticalCenter
            spacing: 2

            Text {
                width: parent.width
                text: root.name
                font.family: Theme.fontFamily
                font.pixelSize: 16
                font.weight: Font.Medium
                color: Theme.textPrimary
                elide: Text.ElideMiddle
            }

            Text {
                width: parent.width
                text: [root.durationText === "--:--" ? "" : root.durationText, root.sizeText,
                       root.langLabel, root.complete ? root.charCount + " 字" : ""].filter(Boolean).join("  ·  ")
                font.family: Theme.fontFamily
                font.pixelSize: 13
                color: Theme.textMuted
                elide: Text.ElideRight
            }
        }

        Item {
            id: stateSlot
            width: 96
            height: parent.height

            Row {
                anchors.centerIn: parent
                spacing: 6
                UiIcon {
                    glyph: root.stateIcon
                    size: 17
                    color: root.stateColor
                    anchors.verticalCenter: parent.verticalCenter
                }
                Text {
                    text: root.stateLabel
                    font.family: Theme.fontFamily
                    font.pixelSize: 14
                    font.weight: Font.Medium
                    color: root.stateColor
                    elide: Text.ElideRight
                    anchors.verticalCenter: parent.verticalCenter
                }
            }
        }

        Item {
            id: actions
            width: 112
            height: parent.height

            Row {
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                spacing: 2

                PillButton {
                    visible: root.complete
                    glyph: "copy"
                    tip: "复制文案"
                    variant: "ghost"
                    onClicked: root.copyRequested()
                }
                PillButton {
                    visible: root.complete
                    glyph: "download"
                    tip: "导出此任务"
                    variant: "ghost"
                    onClicked: root.exportRequested()
                }
                PillButton {
                    visible: root.status === "pending" || root.failed
                    glyph: root.failed ? "rotate-cw" : "play"
                    tip: root.failed ? "重新识别" : "开始转写"
                    variant: "accent"
                    onClicked: root.retryRequested()
                }
                PillButton {
                    visible: root.running || root.status === "queued"
                    glyph: "circle-stop"
                    tip: "取消任务"
                    variant: "danger"
                    onClicked: root.cancelRequested()
                }
                PillButton {
                    visible: !root.running && root.status !== "queued"
                    glyph: "trash-2"
                    tip: "从列表移除"
                    variant: "ghost"
                    onClicked: root.deleteRequested()
                }
            }
        }
    }

    Rectangle {
        visible: root.running
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        height: 3
        radius: 1.5
        color: Theme.bgSubtle
        clip: true

        Rectangle {
            width: root.status === "extracting" ? parent.width * 0.22
                                                : parent.width * Math.max(0.04, root.progress)
            height: parent.height
            radius: 1.5
            color: Theme.accent
            x: root.status === "extracting" ? movingX : 0
            property real movingX: 0
            SequentialAnimation on movingX {
                running: root.status === "extracting"
                loops: Animation.Infinite
                NumberAnimation { from: -root.width; to: root.width; duration: 1200 }
            }
            Behavior on width { NumberAnimation { duration: 180 } }
        }
    }
}
