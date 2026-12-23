import QtQuick
import QtQuick.Controls
import Qt5Compat.GraphicalEffects
import "."
import "components"

ApplicationWindow {
    id: win

    visible: true
    width: 736
    height: 510
    minimumWidth: 680
    minimumHeight: 460
    title: "RecText"
    flags: Qt.Window | Qt.FramelessWindowHint | Qt.CustomizeWindowHint
           | Qt.WindowMinimizeButtonHint | Qt.WindowCloseButtonHint
    color: Theme.bgCanvas
    onClosing: close => {
        if (detailLoader.item && detailLoader.item.dirty) {
            close.accepted = false
            detailLoader.item.requestLeave("quit")
        } else {
            settingsSheet.open = false
            bridge.shutdown()
        }
    }

    readonly property bool hasTasks: bridge.counts.all > 0
    readonly property bool processing: !!bridge.batchProgress.active
    property string currentFilter: "all"
    property string searchQuery: ""
    property string toastMsg: ""
    property string toastKind: "info"
    property bool toastVisible: false
    property Item dropPromptTarget: null
    property bool startupChecked: false

    function checkSetup() {
        if (!win.visible || !setupDialog.checked)
            return
        if (!setupDialog.needed && setupDialog.visible)
            setupDialog.close()
        if (!startupChecked) {
            startupChecked = true
            if (setupDialog.needed && header.enabled)
                setupDialog.open()
        }
    }
    Component.onCompleted: Qt.callLater(checkSetup)
    onVisibleChanged: if (visible) Qt.callLater(checkSetup)

    Connections {
        target: bridge
        function onModelPlanChanged() { Qt.callLater(win.checkSetup) }
        function onModelsRequested() { setupDialog.open() }
        function onFileDragActiveChanged() {
            if (bridge.fileDragActive) {
                dropPromptHide.stop()
                // Keep the prompt in place if the first import opens the task list.
                win.dropPromptTarget = !win.hasTasks && header.enabled ? emptyDrop : dropOverlay
            } else {
                dropPromptHide.restart()
            }
        }
        function onJobsImported(addedCount) {
            clearAllConfirm.close()
            win.currentFilter = "all"
            searchInput.clear()
            bridge.setFilter("all", "")
            if (!win.processing) {
                jobList.forceLayout()
                jobList.positionViewAtIndex(jobList.count - addedCount, ListView.Contain)
            }
        }

        function onToast(msg, kind) {
            win.toastMsg = msg
            win.toastKind = kind
            win.toastVisible = true
            toastTimer.restart()
        }
        function onBatchCompleted(info) {
            win.toastKind = (info.failed || 0) > 0 ? "error" : "info"
            win.toastMsg = (info.failed || 0) > 0
                           ? "本批完成：" + info.completed + " 成功，" + info.failed + " 失败"
                           : "本批 " + info.completed + " 个任务已完成"
            win.toastVisible = true
            toastTimer.restart()
            bridge.alertWindow()
        }
    }

    Timer {
        id: dropPromptHide
        interval: 50
        onTriggered: win.dropPromptTarget = null
    }

    Timer {
        id: toastTimer
        interval: 3200
        onTriggered: win.toastVisible = false
    }

    Timer {
        id: elapsedTicker
        interval: 1000
        repeat: true
        running: !!bridge.batchProgress.active
        onTriggered: bridge.tickBatchProgress()
    }

    // Keep the popup on the window overlay, outside the blurred surface.
    Rectangle {
        id: mainSurface
        anchors.fill: parent
        color: Theme.bgCanvas
        layer.enabled: setupDialog.visible && GraphicsInfo.api !== GraphicsInfo.Software
        layer.effect: GaussianBlur {
            radius: 8
            samples: 17
        }
    }

    HeaderBar {
        id: header
        parent: mainSurface
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        z: 5
        enabled: !settingsSheet.visible && !mergeDialog.visible && !detailDialog.visible && !clearAllConfirm.visible && !propertiesDialog.visible
        onToggleTheme: {
            Theme.dark = !Theme.dark
            bridge.syncWindowChrome(Theme.dark)
        }
        onOpenSettings: settingsSheet.open = true
        onOpenProperties: propertiesDialog.open()
        onOpenSetup: setupDialog.open()
        onReloadEngine: bridge.retryEngine()
        showImport: win.hasTasks
        onPickFiles: bridge.pickImportFiles()
        onPickFolder: bridge.pickImportFolder()
        onMinimizeRequested: win.showMinimized()
        onCloseRequested: win.close()
    }

    SetupDialog {
        id: setupDialog
        objectName: "setupDialog"
        onManage: settingsSheet.showModels()
    }

    Item {
        id: page
        parent: mainSurface
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.topMargin: header.height
        anchors.bottom: parent.bottom
        scale: 0.95 + 0.05 * win.opacity
        transform: Translate { y: (1 - win.opacity) * 10 }

        DropBanner {
            id: emptyDrop
            dragging: win.dropPromptTarget === emptyDrop
            visible: opacity > 0
            enabled: !win.hasTasks
            opacity: win.hasTasks ? 0 : 1
            scale: win.hasTasks ? 0.985 : 1
            anchors.centerIn: parent
            Behavior on opacity {
                NumberAnimation { duration: Theme.motion; easing.type: Easing.OutCubic }
            }
            Behavior on scale {
                NumberAnimation { duration: Theme.motion; easing.type: Easing.OutCubic }
            }
            onPickFiles: bridge.pickImportFiles()
            onPickFolder: bridge.pickImportFolder()
        }

        Column {
            id: workspace
            visible: opacity > 0
            enabled: win.hasTasks
            opacity: win.hasTasks ? 1 : 0
            anchors.top: parent.top
            anchors.bottom: parent.bottom
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.topMargin: 12
            anchors.bottomMargin: 10
            width: parent.width - 32
            spacing: 8
            Behavior on opacity {
                NumberAnimation { duration: Theme.motion; easing.type: Easing.OutCubic }
            }
            Item {
                id: batchToolbar
                width: parent.width
                height: 36

                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    text: "批量转写"
                    font.family: Theme.fontFamily
                    font.pixelSize: 20
                    font.weight: Font.DemiBold
                    color: Theme.textPrimary
                }

                Row {
                    id: actionRow
                    objectName: "batchActions"
                    // Keep the slot until the queue button has cleared the window.
                    readonly property bool reserveSlot: queueButton.needed || queueButton.slide < 1
                    anchors.right: parent.right
                    anchors.rightMargin: reserveSlot ? queueButton.width + spacing : 0
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 6

                    Behavior on anchors.rightMargin {
                        id: rowMotion
                        NumberAnimation {
                            duration: rowMotion.targetValue === 0 ? 420 : Theme.motion
                            easing.type: rowMotion.targetValue === 0 ? Easing.OutBack : Easing.OutCubic
                            easing.overshoot: 1.4
                        }
                    }

                    Rectangle {
                        height: 36
                        width: formats.width + 6
                        radius: 7
                        color: Theme.bgSurface
                        border.color: Theme.borderStrong
                        Row {
                            id: formats
                            objectName: "batchFormats"
                            anchors.centerIn: parent
                            spacing: 1
                            UiIcon {
                                anchors.verticalCenter: parent.verticalCenter
                                glyph: "download"
                                size: 16
                                color: Theme.textSecondary
                                width: 30
                                fillMode: Image.PreserveAspectFit
                            }
                            Repeater {
                                model: ["TXT", "SRT", "VTT", "JSON"]
                                delegate: PillButton {
                                    required property string modelData
                                    text: modelData
                                    tip: "批量导出 " + modelData
                                    variant: "ghost"
                                    disabled: !bridge.counts.completed
                                    padX: 8
                                    h: 30
                                    onClicked: {
                                        const folder = bridge.pickDirectory("选择批量导出目录")
                                        if (folder)
                                            bridge.batchExportToDir(modelData.toLowerCase(), folder)
                                    }
                                }
                            }
                        }
                    }

                    PillButton {
                        text: "合并"
                        glyph: "combine"
                        tip: "合并已完成的转写文案"
                        variant: "ghost"
                        disabled: (bridge.counts.completed || 0) === 0
                        padX: 9
                        onClicked: mergeDialog.open()
                    }

                    PillButton {
                        text: "清空全部"
                        glyph: "trash-2"
                        tip: "清空整个任务列表"
                        variant: "danger"
                        padX: 9
                        onClicked: clearAllConfirm.open()
                    }
                }

                PillButton {
                    id: queueButton
                    objectName: "queueButton"
                    readonly property bool needed: win.processing || bridge.counts.all > bridge.counts.completed
                    property real slide: needed ? 0 : 1
                    x: parent.width - width + slide * (width + workspace.x)
                    anchors.verticalCenter: parent.verticalCenter
                    visible: slide < 1
                    disabled: !win.processing && !bridge.counts.startable
                    opacity: 1
                    padX: 12

                    // Preserve the last label and color while sliding out.
                    property string queueMode: "start"
                    Binding on queueMode {
                        when: queueButton.needed
                        value: !win.processing ? "start" : bridge.queueState.paused ? "resume" : "pause"
                        restoreMode: Binding.RestoreNone
                    }
                    text: queueMode === "start" ? "开始全部" : queueMode === "pause" ? "暂停队列" : "继续队列"
                    glyph: queueMode === "pause" ? "pause" : "play"
                    variant: queueMode === "pause" ? "accent" : "primary"
                    onClicked: win.processing ? bridge.togglePause() : bridge.startAll()

                    Behavior on slide {
                        id: buttonMotion
                        NumberAnimation {
                            duration: Theme.motion
                            easing.type: buttonMotion.targetValue === 0 ? Easing.OutQuad : Easing.InQuad
                        }
                    }
                }
            }

            Row {
                id: progressRow
                width: parent.width
                height: win.processing ? 24 : 0
                clip: true
                opacity: win.processing ? 1 : 0
                Behavior on height { NumberAnimation { duration: Theme.motion; easing.type: Easing.OutCubic } }
                Behavior on opacity { NumberAnimation { duration: Theme.fast } }
                spacing: 12

                Text {
                    id: progressLabel
                    text: (bridge.queueState.paused ? "队列暂停" : "处理中") + "  "
                          + bridge.batchProgress.finished + " / " + bridge.batchProgress.total
                    font.family: Theme.fontFamily
                    font.pixelSize: 14
                    font.weight: Font.Medium
                    color: bridge.batchProgress.active ? Theme.accent : Theme.textSecondary
                    elide: Text.ElideRight
                    anchors.verticalCenter: parent.verticalCenter
                }

                Rectangle {
                    id: batchTrack
                    width: parent.width - progressLabel.width - eta.width - 24
                    height: 5
                    radius: 2.5
                    color: Theme.borderHairline
                    anchors.verticalCenter: parent.verticalCenter
                    clip: true

                    Rectangle {
                        width: batchTrack.width * (bridge.batchProgress.ratio || 0)
                        height: parent.height
                        radius: parent.radius
                        color: (bridge.batchProgress.failed || 0) > 0 ? Theme.amber : Theme.accent
                        Behavior on width {
                            NumberAnimation { duration: Theme.motion; easing.type: Easing.OutCubic }
                        }
                    }
                }

                Text {
                    id: eta
                    text: bridge.batchProgress.etaText || bridge.batchProgress.elapsedText || "00:00"
                    font.family: Theme.fontFamily
                    font.pixelSize: 13
                    color: Theme.textMuted
                    elide: Text.ElideRight
                    horizontalAlignment: Text.AlignRight
                    anchors.verticalCenter: parent.verticalCenter
                }

            }

            Row {
                id: filterRow
                width: parent.width
                height: 36
                spacing: 10

                JobFilters {
                    width: parent.width - searchBox.width - parent.spacing
                    anchors.verticalCenter: parent.verticalCenter
                    currentFilter: win.currentFilter
                    counts: bridge.counts
                    onPicked: key => {
                        win.currentFilter = key
                        bridge.setFilter(key, win.searchQuery)
                    }
                }

                Rectangle {
                    id: searchBox
                    width: Math.round(parent.width * 0.29)
                    height: 36
                    radius: 8
                    color: Theme.bgSurface
                    border.width: searchInput.activeFocus ? 1.5 : 1
                    border.color: searchInput.activeFocus ? Theme.accent : Theme.borderHairline
                    anchors.verticalCenter: parent.verticalCenter
                    Behavior on border.color { ColorAnimation { duration: Theme.fast } }

                    Row {
                        anchors.fill: parent
                        anchors.leftMargin: 10
                        anchors.rightMargin: 10
                        spacing: 7
                        UiIcon {
                            glyph: "search"
                            size: 17
                            color: Theme.textMuted
                            anchors.verticalCenter: parent.verticalCenter
                        }
                        TextInput {
                            id: searchInput
                            width: parent.width - 27
                            anchors.verticalCenter: parent.verticalCenter
                            font.family: Theme.fontFamily
                            font.pixelSize: 14
                            color: Theme.textPrimary
                            clip: true
                            onTextChanged: {
                                win.searchQuery = text
                                bridge.setFilter(win.currentFilter, text)
                            }
                            Text {
                                anchors.verticalCenter: parent.verticalCenter
                                text: "搜索任务"
                                font.family: Theme.fontFamily
                                font.pixelSize: 14
                                color: Theme.textMuted
                                visible: !parent.text && !parent.activeFocus
                            }
                        }
                    }
                }
            }

            ListView {
                id: jobList
                objectName: "jobList"
                width: parent.width
                height: Math.max(80, parent.height - y)
                spacing: 4
                clip: true
                model: bridge.jobModel
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ScrollBar {
                    policy: ScrollBar.AsNeeded
                }

                add: Transition {
                    NumberAnimation {
                        property: "opacity"
                        from: 0
                        to: 1
                        duration: Theme.motion
                        easing.type: Easing.OutCubic
                    }
                }
                displaced: Transition {
                    NumberAnimation { property: "y"; duration: Theme.motion; easing.type: Easing.OutCubic }
                }
                remove: Transition {
                    ParallelAnimation {
                        NumberAnimation {
                            property: "opacity"
                            to: 0
                            duration: Theme.fast
                            easing.type: Easing.InCubic
                        }
                        NumberAnimation {
                            property: "scale"
                            to: 0.98
                            duration: Theme.fast
                            easing.type: Easing.InCubic
                        }
                    }
                }

                delegate: JobCard {
                    width: jobList.width
                    onOpenRequested: {
                        bridge.selectJob(jobId)
                        detailDialog.open()
                    }
                    onCopyRequested: bridge.copyJobTxt(jobId)
                    onExportRequested: bridge.pickJobExportFile(jobId, "txt")
                    onRetryRequested: bridge.retryJob(jobId)
                    onCancelRequested: bridge.cancelJob(jobId)
                    onDeleteRequested: bridge.deleteJob(jobId)
                }

                footer: Item {
                    width: jobList.width
                    height: jobList.count === 0 ? 120 : 0
                    visible: jobList.count === 0
                    Text {
                        anchors.centerIn: parent
                        width: parent.width - 32
                        text: "没有匹配的任务，请调整搜索或筛选条件"
                        font.family: Theme.fontFamily
                        font.pixelSize: 14
                        color: Theme.textMuted
                        horizontalAlignment: Text.AlignHCenter
                        wrapMode: Text.Wrap
                    }
                }
            }
        }
    }

    AnimatedDialog {
        id: detailDialog
        objectName: "detailDialog"
        readonly property bool dirty: !!detailLoader.item && detailLoader.item.dirty
        closePolicy: dirty ? Popup.NoAutoClose : Popup.CloseOnEscape | Popup.CloseOnPressOutside
        Overlay.onPressed: {
            // The original outside press must not dismiss the new prompt.
            if (dirty) Qt.callLater(() => {
                if (detailDialog.dirty) detailLoader.item.requestLeave("close")
            })
        }
        onClosed: bridge.selectJob("")
        width: Math.min(980, win.width - 32)
        height: Math.min(760, win.height - 32)

        contentItem: Loader {
            id: detailLoader
            active: detailDialog.visible
            asynchronous: true
            sourceComponent: TranscriptView {
                onCloseRequested: detailDialog.close()
                onQuitRequested: win.close()
                onExportRequested: (fmt) => bridge.pickJobExportFile(bridge.selectedJobId, fmt)
            }
        }
    }

    SettingsSheet {
        id: settingsSheet
        parent: mainSurface
        onClosed: settingsSheet.open = false
        onPickAutoSaveDir: {
            const folder = bridge.pickDirectory("选择自动保存目录")
            if (folder)
                bridge.updateSettings({ auto_save_dir: folder })
        }
        onPickMergeExportDir: {
            const folder = bridge.pickDirectory("选择合并文案导出目录")
            if (folder)
                bridge.updateSettings({ merge_export_dir: folder })
        }
    }

    MergeDialog {
        id: mergeDialog
    }

    PropertiesDialog {
        id: propertiesDialog
    }

    AnimatedDialog {
        id: clearAllConfirm
        objectName: "clearAllConfirm"
        width: Math.min(410, win.width - 34)
        padding: 22

        contentItem: Column {
            spacing: 14
            Text {
                text: "清空全部任务？"
                font.family: Theme.fontFamily
                font.pixelSize: 18
                font.weight: Font.DemiBold
                color: Theme.textPrimary
            }
            Text {
                width: parent.width
                text: "将移除 " + (bridge.counts.all || 0) + " 个任务及转写记录，保留原始音视频和已导出的文件。"
                font.family: Theme.fontFamily
                font.pixelSize: 14
                color: Theme.textSecondary
                wrapMode: Text.Wrap
            }

            Row {
                anchors.right: parent.right
                spacing: 8
                PillButton {
                    text: "取消"
                    onClicked: clearAllConfirm.close()
                }
                PillButton {
                    text: "确认清空"
                    variant: "destructive"
                    onClicked: {
                        clearAllConfirm.close()
                        bridge.clearAll()
                    }
                }
            }
        }
    }

    Rectangle {
        id: toast
        parent: win.Overlay.overlay.parent
        visible: opacity > 0 && !win.dropPromptTarget && !setupDialog.visible
        anchors.bottom: parent.bottom
        anchors.bottomMargin: 18
        anchors.horizontalCenter: parent.horizontalCenter
        width: Math.min(toastText.implicitWidth + 34, win.width - 32)
        height: 36
        radius: 8
        z: win.Overlay.overlay.z + 1
        color: win.toastKind === "error" ? Theme.brand
             : Theme.dark ? "#282A2F" : "#252932"
        opacity: win.toastVisible ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: Theme.motion } }

        Text {
            id: toastText
            anchors.centerIn: parent
            width: parent.width - 22
            text: win.toastMsg
            font.family: Theme.fontFamily
            font.pixelSize: 13
            color: "#FFFFFF"
            elide: Text.ElideRight
            horizontalAlignment: Text.AlignHCenter
        }
    }

    Rectangle {
        id: windowBorder
        parent: win.Overlay.overlay.parent
        anchors.fill: parent
        visible: !bridge.win11Rounded
        z: win.Overlay.overlay.z + 1
        color: "transparent"
        border.width: 1
        border.color: Theme.borderStrong
    }

    // Keep ordinary window moves and paint events out of Python.
    DropArea {
        parent: win.Overlay.overlay
        enabled: !setupDialog.visible
        anchors.fill: parent
        z: 100
        onEntered: drag => {
            if (drag.hasUrls && (drag.supportedActions & Qt.CopyAction) && bridge.beginFileDrag(drag.urls))
                drag.accept(Qt.CopyAction)
            else
                drag.accepted = false
        }
        onPositionChanged: drag => drag.accept(Qt.CopyAction)
        onExited: bridge.finishFileDrag()
        onDropped: drop => {
            const urls = (drop.supportedActions & Qt.CopyAction) ? drop.urls : []
            if (bridge.finishFileDrag(urls))
                drop.accept(Qt.CopyAction)
            else
                drop.accepted = false
        }
    }

    Rectangle {
        id: dropOverlay
        parent: win.Overlay.overlay.parent
        anchors.fill: parent
        visible: win.dropPromptTarget === dropOverlay
        z: win.Overlay.overlay.z + 1
        color: "transparent"
        radius: bridge.win11Rounded ? 8 : 0
        border.width: 2
        border.color: Theme.accent

        Rectangle {
            anchors.bottom: parent.bottom
            anchors.bottomMargin: 18
            anchors.horizontalCenter: parent.horizontalCenter
            width: dropHint.width + 36
            height: 40
            radius: 8
            color: Theme.brand

            Row {
                id: dropHint
                anchors.centerIn: parent
                spacing: 8
                UiIcon {
                    anchors.verticalCenter: parent.verticalCenter
                    glyph: "download"
                    size: 18
                    color: "#FFFFFF"
                }
                Text {
                    objectName: "dropHintText"
                    text: emptyDrop.dragPrompt
                    font.family: Theme.fontFamily
                    font.pixelSize: 14
                    font.weight: Font.DemiBold
                    color: "#FFFFFF"
                }
            }
        }
    }
}
