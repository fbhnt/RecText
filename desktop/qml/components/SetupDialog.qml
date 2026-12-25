import QtQuick
import QtQuick.Controls
import ".."

AnimatedDialog {
    id: root
    signal manage()
    readonly property var plan: bridge.modelPlan
    readonly property var transfer: bridge.modelTransfer
    readonly property bool running: !!transfer.running
    readonly property bool cudaRuntime: !!plan.needsCudaRuntime || (running && transfer.kind === "runtime")
    readonly property bool models: (plan.missing || []).length > 0
    readonly property bool tools: !!plan.needsFFmpeg || (running && transfer.kind === "tools")
    readonly property bool checked: !!plan.error || plan.backend === "pytorch" || plan.backend === "onnx_dml"
    readonly property bool needed: running || !!plan.error || cudaRuntime || models || tools
    readonly property bool gpuError: plan.backend === "auto"
    readonly property bool busy: bridge.batchProgress.active || bridge.engineStatus.status === "loading"

    width: Math.min(442, parent.width - 36)
    padding: 24
    closePolicy: Popup.CloseOnEscape

    component Resource: Row {
        id: resource
        required property string glyph
        required property string label
        required property string detail
        required property string sizeText
        width: parent.width
        spacing: 12
        Rectangle {
            anchors.verticalCenter: parent.verticalCenter
            width: 36; height: 36
            radius: 7
            color: Theme.accentSoft
            UiIcon {
                anchors.centerIn: parent
                glyph: resource.glyph
                size: 19
                color: Theme.accent
            }
        }
        Column {
            width: parent.width - 36 - amount.width - 2 * parent.spacing
            spacing: 3
            Text {
                text: resource.label
                font.family: Theme.fontFamily
                font.pixelSize: 14
                font.weight: Font.DemiBold
                color: Theme.textPrimary
            }
            Text {
                width: parent.width
                text: resource.detail
                font.family: Theme.fontFamily
                font.pixelSize: 12
                color: Theme.textSecondary
                wrapMode: Text.Wrap
            }
        }
        Text {
            id: amount
            anchors.verticalCenter: parent.verticalCenter
            text: parent.sizeText
            font.family: Theme.latin
            font.pixelSize: 14
            font.weight: Font.DemiBold
            color: Theme.textPrimary
        }
    }

    contentItem: Column {
        spacing: 18
        Item {
            width: parent.width
            height: 30
            Text {
                objectName: "setupTitle"
                anchors.verticalCenter: parent.verticalCenter
                text: !root.checked ? "正在检测显卡" : root.gpuError ? "显卡检测未通过" : root.plan.error ? "模型目录不可用"
                      : root.running ? "正在下载转写资源"
                      : root.cudaRuntime && !root.models && !root.tools ? "补齐 CUDA 运行库"
                      : root.models && !root.cudaRuntime && !root.tools ? "补齐识别模型"
                      : root.tools && !root.cudaRuntime && !root.models ? "补齐媒体工具" : "补齐必要资源"
                font.family: Theme.fontFamily
                font.pixelSize: 19
                font.weight: Font.DemiBold
                color: Theme.textPrimary
            }
            PillButton {
                anchors.right: parent.right
                visible: !root.running && !root.gpuError
                glyph: "rotate-cw"
                tip: "重新检测本地文件"
                variant: "ghost"; h: 30
                onClicked: bridge.scanModels()
            }
        }
        Resource {
            objectName: "setupCudaRuntime"
            visible: root.cudaRuntime && !root.plan.error && !root.gpuError
            glyph: "cpu"
            label: "CUDA 运行库"
            detail: "PyTorch 2.10 + CUDA 12.8"
            sizeText: root.plan.cudaRuntimeSize || ""
        }
        Resource {
            objectName: "setupScheme"
            visible: root.models && !root.plan.error
            glyph: "file-stack"
            label: root.plan.backend === "onnx_dml" ? "AMD 方案" : "NVIDIA 方案"
            detail: root.plan.modules || ""
            sizeText: root.plan.size || ""
            ToolTip.visible: modelHover.hovered
            ToolTip.delay: 540
            ToolTip.text: (root.plan.missing || []).join("\n")
            HoverHandler { id: modelHover }
        }
        Resource {
            visible: root.tools && !root.plan.error && !root.gpuError
            glyph: "video"
            label: "媒体工具"
            detail: "FFmpeg 和 FFprobe"
            sizeText: root.plan.toolsSize || ""
        }
        Column {
            width: parent.width
            spacing: 7
            visible: root.running
            Row {
                width: parent.width
                spacing: 10
                Text {
                    width: parent.width - percent.width - parent.spacing
                    text: root.transfer.message || ""
                    textFormat: Text.PlainText
                    elide: Text.ElideMiddle
                    font.family: Theme.fontFamily
                    font.pixelSize: 12
                    color: Theme.textSecondary
                }
                Text {
                    id: percent
                    text: Math.floor(root.transfer.progress * 100) + "%"
                    font.family: Theme.latin
                    font.pixelSize: 12
                    color: Theme.accent
                }
            }
            Rectangle {
                width: parent.width; height: 5; radius: 2.5
                color: Theme.bgSubtle
                Rectangle {
                    width: parent.width * root.transfer.progress
                    height: parent.height; radius: parent.radius
                    color: Theme.accent
                }
            }
        }
        Text {
            width: parent.width
            visible: !root.running && text.length > 0
            text: root.plan.error || root.transfer.message || ""
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            maximumLineCount: 3
            elide: Text.ElideRight
            font.family: Theme.fontFamily
            font.pixelSize: 13
            color: root.transfer.paused ? Theme.textSecondary : Theme.accent
            ToolTip.visible: errorHover.hovered && truncated
            ToolTip.text: text
            HoverHandler { id: errorHover }
        }
        Text {
            objectName: "setupHint"
            width: parent.width
            text: (root.gpuError ? "显卡检测通过前" : "补齐前") + "无法开始转写，"
                  + (bridge.counts.completed ? "仍可导入文件、查看和导出历史记录。" : "可先导入文件或调整设置。")
            font.family: Theme.fontFamily
            font.pixelSize: 12
            color: Theme.textSecondary
            wrapMode: Text.Wrap
        }
        Item {
            width: parent.width
            height: 36
            PillButton {
                objectName: "manageModels"
                visible: !root.gpuError && !root.running && (root.models || !!root.plan.error)
                glyph: "folder-plus"; text: "模型设置"
                tip: "选择本地模型目录和功能模块"
                variant: "ghost"; padX: 6; fontSize: 13
                onClicked: {
                    root.close()
                    root.manage()
                }
            }
            Row {
                anchors.right: parent.right
                spacing: 8
                PillButton {
                    objectName: "dismissSetup"
                    text: root.running ? "后台下载" : root.plan.error || root.gpuError ? "关闭" : "暂不下载"
                    onClicked: root.close()
                }
                PillButton {
                    objectName: "downloadSetup"
                    visible: root.gpuError || !root.plan.error
                    disabled: !root.running && root.busy
                    variant: "primary"
                    glyph: root.gpuError ? "rotate-cw" : root.running ? "pause" : "download"
                    text: root.gpuError ? "重新检测" : root.running ? "暂停下载"
                          : root.transfer.paused ? "继续下载" : root.transfer.message ? "重新下载" : "下载补齐"
                    onClicked: root.gpuError ? bridge.retryEngine() : bridge.toggleSetupDownload()
                }
            }
        }
    }
}
