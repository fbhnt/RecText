import QtQuick
import QtQuick.Controls
import QtMultimedia
import ".."

Item {
    id: root
    signal exportRequested(string fmt)
    signal closeRequested()
    signal quitRequested()

    property string currentTab: "plain" // plain | segments | srt
    property bool editing: false
    readonly property bool dirty: editing && editArea.text !== (job.plainText || "")
    property string pendingAction: ""
    property string searchQuery: ""

    readonly property var job: bridge.selectedJob
    readonly property string jobId: job.id || ""
    readonly property string status: job.status || ""
    readonly property string mediaUrl: job.mediaUrl || ""
    readonly property bool isVideo: (job.mediaType || "audio") === "video"
    readonly property var sentences: job.sentences || []

    function saveChanges() {
        if (dirty && !bridge.saveEditedText(jobId, editArea.text))
            return false
        editing = false
        return true
    }

    function requestLeave(action) {
        if (leaveConfirm.visible) return
        if (dirty) {
            pendingAction = action
            leaveConfirm.open()
        } else {
            finishLeave(action)
        }
    }

    function finishLeave(action) {
        editing = false
        if (action === "close") closeRequested()
        else if (action === "quit") quitRequested()
        else currentTab = action
    }

    Shortcut {
        sequence: "Esc"
        enabled: root.dirty && !leaveConfirm.visible
        onActivated: root.requestLeave("close")
    }

    AnimatedDialog {
        id: leaveConfirm
        objectName: "leaveConfirm"
        width: Math.min(390, root.width - 32)
        padding: 20
        contentItem: Column {
            spacing: 20
            Text {
                text: "保存对文案的修改？"
                font.family: Theme.fontFamily
                font.pixelSize: 17
                font.weight: Font.DemiBold
                color: Theme.textPrimary
            }
            Row {
                anchors.right: parent.right
                spacing: 6
                PillButton {
                    text: "继续编辑"
                    variant: "ghost"
                    onClicked: leaveConfirm.close()
                }
                PillButton {
                    objectName: "discardDraft"
                    text: "放弃修改"
                    variant: "danger"
                    onClicked: {
                        leaveConfirm.close()
                        root.finishLeave(root.pendingAction)
                    }
                }
                PillButton {
                    objectName: "saveDraft"
                    text: "保存"
                    variant: "primary"
                    onClicked: {
                        leaveConfirm.close()
                        if (root.saveChanges()) root.finishLeave(root.pendingAction)
                    }
                }
            }
        }
    }

    function formatMs(ms) {
        var total = Math.max(0, Math.floor(ms / 1000))
        var h = Math.floor(total / 3600)
        var m = Math.floor((total % 3600) / 60)
        var s = total % 60
        var mm = (m < 10 ? "0" : "") + m
        var ss = (s < 10 ? "0" : "") + s
        return h > 0 ? (h + ":" + mm + ":" + ss) : (mm + ":" + ss)
    }

    function escapeHtml(s) {
        return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    }

    function highlightHtml(text) {
        var safe = escapeHtml(text || "")
        var q = searchQuery.trim()
        if (!q) return safe.replace(/\n/g, "<br/>")
        var qSafe = escapeHtml(q)
        var reg = new RegExp("(" + qSafe.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + ")", "gi")
        var bg = Theme.dark ? "#854D0E" : "#FDE68A"
        return safe.replace(reg, "<span style='background-color:" + bg + ";border-radius:3px;'>$1</span>").replace(/\n/g, "<br/>")
    }

    onJobIdChanged: {
        editing = false
        searchQuery = ""
        searchInput.text = ""
        player.stop()
    }
    onVisibleChanged: if (!visible) player.pause()

    PillButton {
        anchors.top: parent.top
        anchors.right: parent.right
        anchors.margins: 10
        z: 1
        glyph: "x"
        tip: "关闭预览"
        variant: "ghost"
        h: 32
        onClicked: root.requestLeave("close")
    }

    // Native Hardware-Accelerated MediaPlayer (NO browser!)
    MediaPlayer {
        id: player
        source: root.status === "completed" ? root.mediaUrl : ""
        audioOutput: AudioOutput { id: audioOut; volume: 1.0 }
        videoOutput: videoOut
    }

    // Empty state
    Item {
        anchors.fill: parent
        visible: !root.jobId

        Column {
            anchors.centerIn: parent
            spacing: 12
            width: 320

            Rectangle {
                width: 60
                height: 60
                radius: 10
                color: Theme.bgSubtle
                anchors.horizontalCenter: parent.horizontalCenter
                Text {
                    anchors.centerIn: parent
                    text: "♪"
                    font.pixelSize: 26
                    color: Theme.textMuted
                }
            }
            Text {
                text: "选择一个任务查看转写结果"
                font.family: Theme.fontFamily
                font.pixelSize: 15
                font.weight: Font.DemiBold
                color: Theme.textPrimary
                anchors.horizontalCenter: parent.horizontalCenter
            }
            Text {
                text: "点击左侧任意音视频，即可预览与编辑 TXT、按句核对时间戳、原生 GPU 播放定位或导出 SRT 字幕。"
                font.family: Theme.fontFamily
                font.pixelSize: 12
                lineHeight: 1.5
                color: Theme.textSecondary
                wrapMode: Text.Wrap
                horizontalAlignment: Text.AlignHCenter
                width: parent.width
            }
        }
    }

    // Non-completed state
    Item {
        anchors.fill: parent
        visible: root.jobId.length > 0 && root.status !== "completed"

        Rectangle {
            anchors.centerIn: parent
            width: Math.min(440, parent.width - 60)
            height: pendingCol.implicitHeight + 40
            radius: 8
            color: Theme.bgSurface
            border.width: 1
            border.color: Theme.borderHairline

            Column {
                id: pendingCol
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                anchors.margins: 20
                spacing: 10

                Text {
                    text: root.job.name || ""
                    font.family: Theme.fontFamily
                    font.pixelSize: 14
                    font.weight: Font.DemiBold
                    color: Theme.textPrimary
                    horizontalAlignment: Text.AlignHCenter
                    width: parent.width
                    elide: Text.ElideMiddle
                }

                Text {
                    text: root.status === "extracting" || root.status === "transcribing"
                          ? (root.job.stage || "处理中…")
                          : root.status === "failed" ? "识别过程中发生错误"
                          : root.status === "cancelled" ? "任务已取消"
                          : root.status === "queued" ? "正在排队等待处理…"
                          : "任务尚未开始识别"
                    font.family: Theme.fontFamily
                    font.pixelSize: 12
                    color: Theme.textSecondary
                    horizontalAlignment: Text.AlignHCenter
                    width: parent.width
                }

                Rectangle {
                    visible: root.status === "extracting" || root.status === "transcribing"
                    width: parent.width
                    height: 8
                    radius: 4
                    color: Theme.bgSubtle
                    clip: true
                    Rectangle {
                        height: parent.height
                        radius: 4
                        color: Theme.accent
                        width: Math.max(12, parent.width * (root.job.progress || 0.08))
                        Behavior on width { NumberAnimation { duration: 220 } }
                    }
                }

                Rectangle {
                    visible: (root.job.partialText || "").length > 0
                    width: parent.width
                    height: Math.min(180, pText.implicitHeight + 22)
                    radius: 8
                    color: Theme.bgSubtle
                    Text {
                        id: pText
                        anchors.fill: parent
                        anchors.margins: 11
                        text: root.job.partialText || ""
                        font.family: Theme.fontFamily
                        font.pixelSize: 12
                        lineHeight: 1.5
                        color: Theme.textSecondary
                        wrapMode: Text.Wrap
                        elide: Text.ElideLeft
                    }
                }

                Rectangle {
                    visible: root.status === "failed" && (root.job.errorMsg || "").length > 0
                    width: parent.width
                    height: eText.implicitHeight + 18
                    radius: 7
                    color: Theme.accentSoft
                    Text {
                        id: eText
                        anchors.fill: parent
                        anchors.margins: 9
                        text: root.job.errorMsg || ""
                        font.family: Theme.fontFamily
                        font.pixelSize: 11
                        color: Theme.accent
                        wrapMode: Text.Wrap
                    }
                }

                PillButton {
                    visible: root.status === "pending" || root.status === "failed" || root.status === "cancelled"
                    text: root.status === "pending" ? "立即开始转文字" : "重新识别"
                    variant: "primary"
                    h: 36; padX: 20; radiusVal: 11
                    anchors.horizontalCenter: parent.horizontalCenter
                    onClicked: bridge.retryJob(root.jobId)
                }
            }
        }
    }

    // Completed view
    Column {
        anchors.fill: parent
        visible: root.jobId.length > 0 && root.status === "completed"

        // Top Detail Header + Media Player + Tabs
        Rectangle {
            width: parent.width
            id: detailHeader
            height: headerCol.implicitHeight + 20
            color: Theme.bgSurface
            radius: 8

            Rectangle {
                anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom
                height: 1; color: Theme.borderHairline
            }

            Column {
                id: headerCol
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.leftMargin: 16
                anchors.rightMargin: 16
                anchors.topMargin: 10
                spacing: 8

                // Title & Export Row
                Row {
                    width: parent.width - 38
                    spacing: 12

                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        width: parent.width - exportRow.width - parent.spacing
                        text: root.job.name || ""
                        font.family: Theme.fontFamily
                        font.pixelSize: 16
                        font.weight: Font.DemiBold
                        color: Theme.textPrimary
                        elide: Text.ElideMiddle
                    }

                    Row {
                        id: exportRow
                        spacing: 6
                        anchors.top: parent.top

                        PillButton {
                            glyph: "copy"
                            tip: "复制文本"
                            variant: "ghost"
                            h: 32
                            onClicked: bridge.copyText(root.editing ? editArea.text : root.currentTab === "srt" ? (root.job.srtText || "") : (root.job.plainText || ""))
                        }
                        PillButton {
                            text: "TXT"
                            glyph: "download"
                            tip: "导出 TXT"
                            disabled: root.dirty
                            variant: "secondary"
                            h: 32; padX: 10
                            onClicked: root.exportRequested("txt")
                        }
                        PillButton {
                            text: "SRT"
                            tip: "导出 SRT"
                            variant: "secondary"
                            h: 32; padX: 11
                            onClicked: root.exportRequested("srt")
                        }
                        PillButton {
                            glyph: "ellipsis"
                            tip: "其他导出格式"
                            variant: "ghost"
                            h: 32
                            onClicked: moreMenu.open()

                            Menu {
                                id: moreMenu
                                objectName: "exportMenu"
                                y: parent.height + 4
                                x: parent.width - width
                                width: 150
                                transformOrigin: Item.TopRight
                                enter: Transition {
                                    NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.fast }
                                    NumberAnimation { property: "scale"; from: 0.94; to: 1; duration: Theme.fast; easing.type: Easing.OutCubic }
                                }
                                exit: Transition {
                                    NumberAnimation { property: "opacity"; to: 0; duration: 100 }
                                    NumberAnimation { property: "scale"; to: 0.97; duration: 100 }
                                }
                                background: Rectangle {
                                    color: Theme.bgSurface
                                    border.width: 1
                                    border.color: Theme.borderHairline
                                    radius: 6
                                }
                                MenuItem { text: "TXT 带时间戳"; onTriggered: root.exportRequested("txt_ts") }
                                MenuItem { text: "VTT 网页字幕"; onTriggered: root.exportRequested("vtt") }
                                MenuItem { text: "JSON 完整数据"; onTriggered: root.exportRequested("json") }
                            }
                        }
                    }
                }

                Text {
                    width: parent.width
                    text: root.job.saveError ? "转写已完成，自动保存失败：" + root.job.saveError
                          : [root.job.durationText, (root.job.charCount || 0) + " 字",
                           (root.job.sentenceCount || 0) + " 句", root.job.langLabel,
                           root.job.speedText ? "耗时 " + root.job.speedText : "",
                           root.job.confidenceText ? "置信度 " + root.job.confidenceText : ""]
                          .filter(Boolean).join("  ·  ")
                    elide: Text.ElideRight
                    font.family: Theme.fontFamily
                    font.pixelSize: 13
                    color: root.job.saveError ? Theme.amber : Theme.textSecondary
                }

                // Native Video Output (shown only for videos)
                Rectangle {
                    visible: root.isVideo && !!root.mediaUrl
                    width: parent.width
                    height: Math.min(170, Math.round(root.height * 0.25))
                    radius: 8
                    color: "#000000"
                    clip: true
                    VideoOutput {
                        id: videoOut
                        anchors.fill: parent
                        fillMode: VideoOutput.PreserveAspectFit
                    }
                }

                Rectangle {
                    visible: !!root.mediaUrl
                    width: parent.width
                    height: 36
                    radius: 8
                    color: Theme.bgSubtle
                    border.width: 1
                    border.color: Theme.borderHairline

                    Row {
                        anchors.fill: parent
                        anchors.leftMargin: 8
                        anchors.rightMargin: 12
                        spacing: 10

                        PillButton {
                            h: 28
                            radiusVal: 14
                            variant: "primary"
                            iconSize: 15
                            readonly property bool playing: player.playbackState === MediaPlayer.PlayingState
                            glyph: playing ? "pause" : "play"
                            tip: playing ? "暂停" : "播放"
                            anchors.verticalCenter: parent.verticalCenter
                            onClicked: playing ? player.pause() : player.play()
                        }

                        Text {
                            anchors.verticalCenter: parent.verticalCenter
                            text: root.formatMs(player.position)
                            font.family: Theme.fontFamily
                            font.pixelSize: 13
                            color: Theme.textSecondary
                            width: 60
                        }

                        // Custom GPU seek bar
                        Item {
                            id: seekWrap
                            width: Math.max(80, parent.width - 178)
                            height: 24
                            anchors.verticalCenter: parent.verticalCenter

                            Rectangle {
                                anchors.left: parent.left; anchors.right: parent.right
                                anchors.verticalCenter: parent.verticalCenter
                                height: 5; radius: 2.5
                                color: Theme.dark ? "#334155" : "#CBD5E1"

                                Rectangle {
                                    height: parent.height; radius: 2.5
                                    color: Theme.accent
                                    width: player.duration > 0 ? parent.width * Math.min(1, player.position / player.duration) : 0
                                }
                            }

                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: (mouse) => {
                                    if (player.duration > 0) {
                                        player.position = Math.floor((mouse.x / width) * player.duration)
                                    }
                                }
                                onPositionChanged: (mouse) => {
                                    if (pressed && player.duration > 0) {
                                        const ratio = Math.max(0, Math.min(1, mouse.x / width))
                                        player.position = Math.floor(ratio * player.duration)
                                    }
                                }
                            }
                        }

                        Text {
                            anchors.verticalCenter: parent.verticalCenter
                            text: root.formatMs(player.duration)
                            font.family: Theme.fontFamily
                            font.pixelSize: 13
                            color: Theme.textMuted
                            width: 60
                            horizontalAlignment: Text.AlignRight
                        }
                    }
                }

                // Tabs + Search + Edit row
                Row {
                    width: parent.width
                    spacing: 12

                    Rectangle {
                        height: 34
                        radius: 6
                        color: Theme.bgSubtle
                        width: tabsRow.implicitWidth + 6

                        Row {
                            id: tabsRow
                            objectName: "transcriptTabs"
                            anchors.centerIn: parent
                            spacing: 2

                            Repeater {
                                model: [
                                    { key: "plain", label: "纯净文本" },
                                    { key: "segments", label: "逐句时间戳" },
                                    { key: "srt", label: "SRT 字幕" }
                                ]
                                delegate: Rectangle {
                                    required property var modelData
                                    objectName: "transcriptTab_" + modelData.key
                                    readonly property bool active: root.currentTab === modelData.key
                                    height: 28
                                    width: tabLbl.implicitWidth + 24
                                    radius: 8
                                    color: active ? Theme.bgSurface : "transparent"
                                    Behavior on color { ColorAnimation { duration: 120 } }

                                    Text {
                                        id: tabLbl
                                        anchors.centerIn: parent
                                        text: modelData.label
                                        font.family: Theme.fontFamily
                                        font.pixelSize: 12
                                        font.weight: active ? Font.DemiBold : Font.Normal
                                        color: active ? Theme.textPrimary : Theme.textSecondary
                                    }
                                    MouseArea {
                                        anchors.fill: parent
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: {
                                            if (modelData.key !== root.currentTab)
                                                root.requestLeave(modelData.key)
                                        }
                                    }
                                }
                            }
                        }
                    }

                    Item { width: Math.max(0, parent.width - tabsRow.width - rightTools.width - 30); height: 1 }

                    Row {
                        id: rightTools
                        spacing: 8
                        anchors.verticalCenter: parent.verticalCenter

                        Rectangle {
                            visible: !root.editing && root.currentTab !== "srt"
                            width: 158
                            height: 32
                            radius: 7
                            color: Theme.bgSubtle
                            border.width: searchInput.activeFocus ? 1 : 0
                            border.color: Theme.accentBorder

                            TextInput {
                                id: searchInput
                                anchors.fill: parent
                                anchors.leftMargin: 10
                                anchors.rightMargin: 10
                                verticalAlignment: TextInput.AlignVCenter
                                font.family: Theme.fontFamily
                                font.pixelSize: 12
                                color: Theme.textPrimary
                                clip: true
                                onTextChanged: root.searchQuery = text

                                Text {
                                    anchors.verticalCenter: parent.verticalCenter
                                    text: "高亮查找…"
                                    color: Theme.textMuted
                                    font.family: Theme.fontFamily
                                    font.pixelSize: 12
                                    visible: !parent.text && !parent.activeFocus
                                }
                            }
                        }

                        PillButton {
                            objectName: "editTranscript"
                            visible: root.currentTab === "plain" && !root.editing
                            text: "编辑"
                            variant: "ghost"
                            h: 32; padX: 12
                            onClicked: {
                                editArea.text = root.job.plainText || ""
                                root.editing = true
                                editArea.forceActiveFocus()
                            }
                        }
                        PillButton {
                            visible: root.currentTab === "plain" && root.editing
                            text: "取消"
                            variant: "ghost"
                            h: 32; padX: 10
                            onClicked: root.requestLeave("plain")
                        }
                        PillButton {
                            visible: root.currentTab === "plain" && root.editing
                            text: "保存"
                            variant: "success"
                            h: 32; padX: 14
                            onClicked: root.saveChanges()
                        }
                    }
                }
            }
        }

        // Scrollable Transcript Content
        Item {
            width: parent.width
            height: parent.height - detailHeader.height

            // Plain TXT View
            ScrollView {
                id: plainScroll
                visible: root.currentTab === "plain" && !root.editing
                anchors.fill: parent
                anchors.margins: 12
                clip: true
                contentWidth: availableWidth

                Rectangle {
                    width: plainScroll.availableWidth
                    implicitHeight: Math.max(120, plainTextDisplay.implicitHeight + (root.job.isEdited ? 52 : 24))
                    radius: 8
                    color: Theme.bgSurface
                    border.width: 1
                    border.color: Theme.borderHairline

                    TextEdit {
                        id: plainTextDisplay
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.top: parent.top
                        anchors.margins: 12
                        readOnly: true
                        selectByMouse: true
                        wrapMode: TextEdit.Wrap
                        textFormat: TextEdit.RichText
                        text: (root.job.plainText || "").length > 0
                              ? root.highlightHtml(root.job.plainText)
                              : "<span style='color:" + Theme.textMuted + "'>未检测到有效语音内容</span>"
                        font.family: Theme.fontFamily
                        font.pixelSize: 15
                        color: Theme.textPrimary
                    }

                    Text {
                        visible: !!root.job.isEdited
                        anchors.left: parent.left
                        anchors.bottom: parent.bottom
                        anchors.margins: 14
                        text: "已包含手动编辑内容（导出 TXT 时将使用此版本）"
                        font.family: Theme.fontFamily
                        font.pixelSize: 11
                        color: Theme.textMuted
                    }
                }
            }

            // Inline Editor
            Rectangle {
                visible: root.currentTab === "plain" && root.editing
                anchors.fill: parent
                anchors.margins: 12
                radius: 8
                color: Theme.bgSurface
                border.width: 1.5
                border.color: Theme.accentBorder

                ScrollView {
                    anchors.fill: parent
                    anchors.margins: 16
                    contentWidth: availableWidth
                    TextArea {
                        id: editArea
                        objectName: "transcriptEditor"
                        textFormat: TextEdit.PlainText
                        wrapMode: TextArea.Wrap
                        font.family: Theme.fontFamily
                        font.pixelSize: 15
                        color: Theme.textPrimary
                        background: null
                    }
                }
            }

            // Timestamped Sentences List
            ListView {
                visible: root.currentTab === "segments"
                anchors.fill: parent
                anchors.margins: 12
                spacing: 8
                clip: true
                model: root.sentences

                delegate: Rectangle {
                    required property var modelData
                    readonly property bool isActive: player.duration > 0 && player.position >= modelData.startMs && player.position <= modelData.endMs + 150
                    width: ListView.view.width
                    height: segRow.implicitHeight + 22
                    radius: 8
                    color: isActive ? Theme.accentSoft : Theme.bgSurface
                    border.width: 1
                    border.color: isActive ? Theme.accentBorder : Theme.borderHairline

                    Row {
                        id: segRow
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.verticalCenter: parent.verticalCenter
                        anchors.leftMargin: 14
                        anchors.rightMargin: 14
                        spacing: 12

                        Rectangle {
                            width: 52
                            height: 22
                            radius: 6
                            color: isActive ? Theme.accent : Theme.bgSubtle
                            anchors.top: parent.top
                            Text {
                                anchors.centerIn: parent
                                text: modelData.timeLabel
                                font.family: Theme.fontFamily
                                font.pixelSize: 11
                                font.weight: Font.Medium
                                color: isActive ? "#FFFFFF" : Theme.textSecondary
                            }
                        }

                        Text {
                            width: parent.width - 64 - (segLangBadge.visible ? segLangBadge.width + 12 : 0)
                            textFormat: Text.RichText
                            text: root.highlightHtml(modelData.text)
                            font.family: Theme.fontFamily
                            font.pixelSize: 13
                            lineHeight: 1.5
                            color: Theme.textPrimary
                            wrapMode: Text.Wrap
                        }

                        Rectangle {
                            id: segLangBadge
                            visible: (modelData.langLabel || "").length > 0
                            height: 20
                            width: slTxt.implicitWidth + 12
                            radius: 6
                            color: Theme.bgSubtle
                            anchors.top: parent.top
                            Text {
                                id: slTxt
                                anchors.centerIn: parent
                                text: modelData.langLabel
                                font.family: Theme.fontFamily
                                font.pixelSize: 10
                                color: Theme.textMuted
                            }
                        }
                    }

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            player.position = modelData.startMs
                            player.play()
                        }
                    }
                }
            }

            // SRT View
            ScrollView {
                id: srtScroll
                visible: root.currentTab === "srt"
                anchors.fill: parent
                anchors.margins: 12
                clip: true
                contentWidth: availableWidth

                Rectangle {
                    width: srtScroll.availableWidth
                    implicitHeight: Math.max(160, srtDisplay.implicitHeight + 40)
                    radius: 8
                    color: Theme.bgSurface
                    border.width: 1
                    border.color: Theme.borderHairline

                    TextEdit {
                        id: srtDisplay
                        anchors.fill: parent
                        anchors.margins: 20
                        readOnly: true
                        selectByMouse: true
                        wrapMode: TextEdit.Wrap
                        text: root.job.srtText || "暂无字幕数据"
                        font.family: "Consolas"
                        font.pixelSize: 12
                        color: Theme.textSecondary
                    }
                }
            }
        }
    }
}
