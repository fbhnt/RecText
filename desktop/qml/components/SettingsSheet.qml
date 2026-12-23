import QtQuick
import QtQuick.Controls
import ".."

Item {
    id: root
    objectName: "settingsSheet"
    property bool open: false
    readonly property bool amd: bridge.engineStatus.activeBackend === "onnx_dml"
    signal closed()
    signal pickAutoSaveDir()
    signal pickMergeExportDir()

    property real reveal: open ? 1 : 0
    visible: open || reveal > 0
    anchors.fill: parent
    z: 50

    function boundedScrollY(value) {
        const limit = Math.max(0, scroll.contentHeight - scroll.height)
        return Math.max(0, Math.min(Number(value) || 0, limit))
    }

    function showModels() {
        if (!bridge.settings.ui_engine_expanded)
            bridge.updateSettings({ui_engine_expanded: true})
        open = true
        scroll.contentItem.contentY = 0
    }

    onOpenChanged: {
        const saved = bridge.settings.ui_settings_scroll_y
        if (open) {
            bridge.scanModels()
            scroll.contentItem.contentY = boundedScrollY(saved)
        } else {
            const y = Math.round(boundedScrollY(scroll.contentItem.contentY))
            if (y !== saved)
                bridge.updateSettings({ ui_settings_scroll_y: y })
        }
    }

    Behavior on reveal {
        NumberAnimation {
            duration: root.open ? Theme.motion : 180
            easing.type: root.open ? Easing.OutCubic : Easing.InQuad
        }
    }

    Shortcut {
        sequence: "Esc"
        enabled: root.open
        onActivated: root.closed()
    }

    // Dim backdrop
    Rectangle {
        anchors.fill: parent
        color: "#000000"
        opacity: 0.36 * root.reveal
        MouseArea {
            anchors.fill: parent
            onClicked: root.closed()
        }
    }

    // Drawer panel
    Rectangle {
        x: parent.width - width * root.reveal
        enabled: root.open
        anchors.top: parent.top
        anchors.bottom: parent.bottom
        width: Math.min(430, parent.width - 40)
        color: Theme.bgSurface

        Rectangle {
            anchors.left: parent.left; anchors.top: parent.top; anchors.bottom: parent.bottom
            width: 1; color: Theme.borderHairline
        }

        Column {
            anchors.fill: parent

            // Header
            Item {
                width: parent.width
                height: 62
                Column {
                    anchors.left: parent.left; anchors.leftMargin: 22
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 2
                    Text {
                        text: "识别与导出设置"
                        font.family: Theme.fontFamily
                        font.pixelSize: 15
                        font.weight: Font.DemiBold
                        color: Theme.textPrimary
                    }
                    Text {
                        text: "修改引擎参数后点击「重新加载模型」生效"
                        font.family: Theme.fontFamily
                        font.pixelSize: 11
                        color: Theme.textMuted
                    }
                }
                PillButton {
                    anchors.right: parent.right; anchors.rightMargin: 16
                    anchors.verticalCenter: parent.verticalCenter
                    text: "关闭"
                    variant: "ghost"
                    h: 30; padX: 10
                    onClicked: root.closed()
                }
                Rectangle {
                    anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom
                    height: 1; color: Theme.borderHairline
                }
            }

            // Scrollable Settings Body
            ScrollView {
                id: scroll
                objectName: "settingsScroll"
                width: parent.width
                height: parent.height - 124
                clip: true
                contentWidth: availableWidth
                contentHeight: settingsCol.implicitHeight

                Column {
                    id: settingsCol
                    width: scroll.availableWidth - 44
                    x: 22
                    topPadding: 6
                    bottomPadding: 12
                    spacing: 4

                    SettingsSection {
                        viewport: scroll.contentItem
                        expandedKey: "ui_engine_expanded"
                        title: "引擎功能模块"

                        Text {
                            objectName: "detectedEngine"
                            width: parent.width
                            visible: bridge.engineStatus.activeBackend !== "auto"
                            text: (root.amd ? "AMD DirectML" : "NVIDIA CUDA") + " · " + bridge.engineStatus.deviceName
                            elide: Text.ElideMiddle
                            font.family: Theme.fontFamily
                            font.pixelSize: 13
                            font.weight: Font.DemiBold
                            color: Theme.textPrimary
                        }
                        Row {
                            objectName: "decoderOptions"
                            visible: root.amd
                            width: parent.width
                            spacing: 6
                            Repeater {
                                model: ["aed", "ctc"]
                                delegate: PillButton {
                                    required property string modelData
                                    objectName: "decoder_" + modelData
                                    width: (parent.width - 6) / 2
                                    h: 32; fontSize: 12
                                    text: modelData === "aed" ? "AED 高精度" : "CTC 极速"
                                    variant: bridge.settings.onnx_decoder_mode === modelData ? "accent" : "secondary"
                                    disabled: bridge.batchProgress.active || bridge.engineStatus.status === "loading" || bridge.modelTransfer.running
                                    onClicked: bridge.updateSettings({ onnx_decoder_mode: modelData })
                                }
                            }
                        }
                        ModelFiles {}
                        SwitchRow {
                            objectName: "cudaHalf"
                            visible: bridge.engineStatus.activeBackend === "pytorch"
                            label: "半精度推理 (BF16 / FP16)"
                            description: "降低 NVIDIA 显存占用"
                            checked: !!bridge.settings.use_half
                            onToggled: (v) => bridge.updateSettings({ use_half: v })
                        }
                        SwitchRow {
                            label: "智能语音分段 (FireRedVAD)"
                            description: "自动过滤静音与背景噪声"
                            checked: !!bridge.settings.enable_vad
                            onToggled: (v) => bridge.updateSettings({ enable_vad: v })
                        }
                        SwitchRow {
                            label: "语种与方言识别 (FireRedLID)"
                            description: "标注普通话、粤语、吴语、西南官话等"
                            checked: !!bridge.settings.enable_lid
                            onToggled: (v) => bridge.updateSettings({ enable_lid: v })
                        }
                        SwitchRow {
                            label: "智能标点恢复 (FireRedPunc)"
                            description: "SOTA 中英文标点符号预测"
                            checked: !!bridge.settings.enable_punc
                            onToggled: (v) => bridge.updateSettings({ enable_punc: v })
                        }
                        SwitchRow {
                            label: "生成句级/词级时间戳"
                            description: "用于 SRT 字幕与点击播放定位"
                            checked: !!bridge.settings.return_timestamp
                            onToggled: (v) => bridge.updateSettings({ return_timestamp: v })
                        }
                        SwitchRow {
                            label: "启动时自动预加载模型"
                            description: "打开软件后立即载入显存"
                            checked: !!bridge.settings.auto_load_model
                            onToggled: (v) => bridge.updateSettings({ auto_load_model: v })
                        }
                    }

                    Rectangle { width: parent.width; height: 1; color: Theme.borderHairline }

                    SettingsSection {
                        viewport: scroll.contentItem
                        expandedKey: "ui_txt_expanded"
                        title: "TXT 排版与自动保存"

                        // Paragraph mode selector
                        Row {
                            width: parent.width
                            spacing: 6
                            Repeater {
                                model: [
                                    { key: "gap", label: "按停顿分段" },
                                    { key: "newline", label: "逐句换行" },
                                    { key: "single", label: "合并整段" }
                                ]
                                delegate: Rectangle {
                                    required property var modelData
                                    readonly property bool active: (bridge.settings.txt_paragraph_mode || "gap") === modelData.key
                                    height: 32
                                    width: (parent.width - 12) / 3
                                    radius: 6
                                    color: active ? Theme.accentSoft : Theme.bgSubtle
                                    border.width: 1
                                    border.color: active ? Theme.accentBorder : Theme.borderHairline
                                    Text {
                                        anchors.centerIn: parent
                                        text: modelData.label
                                        font.family: Theme.fontFamily
                                        font.pixelSize: 11
                                        font.weight: active ? Font.DemiBold : Font.Normal
                                        color: active ? Theme.accent : Theme.textSecondary
                                    }
                                    MouseArea {
                                        anchors.fill: parent
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: bridge.updateSettings({ txt_paragraph_mode: modelData.key })
                                    }
                                }
                            }
                        }

                        SwitchRow {
                            label: "TXT 中包含语种标签"
                            description: "例如：[普通话] 今天我们来聊一聊…"
                            checked: !!bridge.settings.txt_include_lang_tag
                            onToggled: (v) => bridge.updateSettings({ txt_include_lang_tag: v })
                        }
                        SwitchRow {
                            label: "完成后自动保存到原文件同目录"
                            description: "自动生成同名 .txt 文件"
                            checked: !!bridge.settings.auto_save_next_to_source
                            onToggled: (v) => bridge.updateSettings({ auto_save_next_to_source: v })
                        }

                        Row {
                            width: parent.width
                            spacing: 6
                            Rectangle {
                                width: parent.width - autoBrowseBtn.width - 6 - (autoClearBtn.visible ? autoClearBtn.width + 6 : 0)
                                height: 34
                                radius: 6
                                color: Theme.bgSubtle
                                border.width: 1
                                border.color: Theme.borderHairline
                                Text {
                                    anchors.fill: parent
                                    anchors.leftMargin: 10
                                    anchors.rightMargin: 10
                                    verticalAlignment: Text.AlignVCenter
                                    text: (bridge.settings.auto_save_dir || "").length > 0 ? bridge.settings.auto_save_dir : "或选择统一自动保存目录（可选）"
                                    font.family: Theme.fontFamily
                                    font.pixelSize: 11
                                    color: (bridge.settings.auto_save_dir || "").length > 0 ? Theme.textPrimary : Theme.textMuted
                                    elide: Text.ElideMiddle
                                }
                            }
                            PillButton {
                                id: autoBrowseBtn
                                text: "浏览"
                                variant: "secondary"
                                h: 34; padX: 14
                                onClicked: root.pickAutoSaveDir()
                            }
                            PillButton {
                                id: autoClearBtn
                                objectName: "autoClearBtn"
                                visible: !!bridge.settings.auto_save_dir
                                text: "清除"
                                variant: "ghost"
                                h: 34; padX: 10
                                onClicked: bridge.updateSettings({ auto_save_dir: "" })
                            }
                        }
                    }

                    Rectangle { width: parent.width; height: 1; color: Theme.borderHairline }

                    SettingsSection {
                        viewport: scroll.contentItem
                        expandedKey: "ui_merge_expanded"
                        title: "合并文案导出"

                        SwitchRow {
                            label: "合并 TXT 默认取导入文件夹名"
                            description: "开启后以导入文件夹名命名（如：素材目录.txt）"
                            checked: !!bridge.settings.merge_use_folder_name
                            onToggled: (v) => bridge.updateSettings({ merge_use_folder_name: v })
                        }

                        Row {
                            id: mergeDirectory
                            width: parent.width
                            spacing: 6
                            readonly property bool hasMergeDir: (bridge.settings.merge_export_dir || "").length > 0
                            Rectangle {
                                width: Math.max(80, parent.width - mergeBrowseBtn.width - (mergeClearBtn.visible ? (mergeClearBtn.width + 12) : 6))
                                height: 34
                                radius: 6
                                color: Theme.bgSubtle
                                border.width: 1
                                border.color: Theme.borderHairline
                                Text {
                                    anchors.fill: parent
                                    anchors.leftMargin: 10
                                    anchors.rightMargin: 10
                                    verticalAlignment: Text.AlignVCenter
                                    text: mergeDirectory.hasMergeDir ? bridge.settings.merge_export_dir : "预设合并导出目录（设置后免弹窗直接保存）"
                                    font.family: Theme.fontFamily
                                    font.pixelSize: 11
                                    color: mergeDirectory.hasMergeDir ? Theme.textPrimary : Theme.textMuted
                                    elide: Text.ElideMiddle
                                }
                            }
                            PillButton {
                                id: mergeBrowseBtn
                                text: "浏览"
                                variant: "secondary"
                                h: 34; padX: 14
                                onClicked: root.pickMergeExportDir()
                            }
                            PillButton {
                                id: mergeClearBtn
                                visible: parent.hasMergeDir
                                text: "清除"
                                variant: "ghost"
                                h: 34; padX: 10
                                onClicked: bridge.updateSettings({ merge_export_dir: "" })
                            }
                        }
                    }

                    Rectangle { width: parent.width; height: 1; color: Theme.borderHairline }

                    SettingsSection {
                        viewport: scroll.contentItem
                        expandedKey: "ui_batch_expanded"
                        title: "批次行为"

                        SwitchRow {
                            label: "批量导出后清空已导出的任务"
                            description: "仅在导出成功后移除对应的已完成任务"
                            checked: !!bridge.settings.clear_exported_jobs
                            onToggled: (v) => bridge.updateSettings({ clear_exported_jobs: v })
                        }
                    }
                }
            }

            // Footer
            Rectangle {
                width: parent.width
                height: 62
                color: Theme.bgCanvas

                Rectangle {
                    anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                    height: 1; color: Theme.borderHairline
                }

                PillButton {
                    anchors.left: parent.left; anchors.leftMargin: 22
                    anchors.verticalCenter: parent.verticalCenter
                    text: "释放显存"
                    variant: "danger"
                    disabled: bridge.batchProgress.active || bridge.engineStatus.status !== "ready"
                    h: 34; padX: 12
                    onClicked: bridge.unloadEngine()
                }
                PillButton {
                    anchors.right: parent.right; anchors.rightMargin: 22
                    anchors.verticalCenter: parent.verticalCenter
                    text: "重新加载模型"
                    variant: "primary"
                    disabled: bridge.batchProgress.active || bridge.engineStatus.status === "loading" || bridge.modelTransfer.running
                    h: 34; padX: 16
                    onClicked: bridge.reloadEngine()
                }
            }
        }
    }
}
