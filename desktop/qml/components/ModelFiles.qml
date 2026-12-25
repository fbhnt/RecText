import QtQuick
import QtQuick.Controls
import ".."

Column {
    id: files
    width: parent.width
    spacing: 6
    readonly property var plan: bridge.modelPlan
    readonly property var transfer: bridge.modelTransfer
    readonly property bool missing: (plan.missing || []).length > 0
    readonly property bool busy: bridge.batchProgress.active || bridge.engineStatus.status === "loading"
    readonly property bool installingRuntime: transfer.running && transfer.kind === "runtime"
    readonly property bool installingTools: transfer.running && transfer.kind === "tools"

    Row {
        width: parent.width
        spacing: 4
        Text {
            width: parent.width - browse.width - refresh.width - 8 - (reset.visible ? reset.width + 4 : 0)
            anchors.verticalCenter: parent.verticalCenter
            text: "模型目录  " + (files.plan.root || "")
            textFormat: Text.PlainText
            elide: Text.ElideMiddle
            font.family: Theme.fontFamily
            font.pixelSize: 12
            color: Theme.textSecondary
            ToolTip.visible: hovered.hovered && truncated
            ToolTip.text: files.plan.root || ""
            HoverHandler { id: hovered }
        }
        PillButton {
            id: browse
            glyph: "folder-plus"; h: 30
            tip: "选择模型目录"
            variant: "ghost"
            disabled: files.transfer.running || files.busy
            onClicked: {
                const folder = bridge.pickDirectory("选择模型根目录")
                if (folder) bridge.updateSettings({models_dir: folder})
            }
        }
        PillButton {
            id: reset
            visible: !!bridge.settings.models_dir
            glyph: "rotate-ccw"; h: 30
            tip: "恢复默认模型目录"
            variant: "ghost"
            disabled: files.transfer.running || files.busy
            onClicked: bridge.updateSettings({models_dir: ""})
        }
        PillButton {
            id: refresh
            glyph: "rotate-cw"; h: 30
            tip: "重新扫描本地模型"
            variant: "ghost"
            disabled: files.transfer.running
            onClicked: bridge.scanModels()
        }
    }
    Row {
        width: parent.width
        spacing: 8
        Text {
            width: parent.width - (download.visible ? download.width + 8 : 0)
            anchors.verticalCenter: parent.verticalCenter
            color: Theme.textPrimary
            font.family: Theme.fontFamily
            font.pixelSize: 12
            textFormat: Text.PlainText
            elide: Text.ElideMiddle
            text: files.transfer.running && !files.installingTools && !files.installingRuntime ? Math.floor(files.transfer.progress * 100) + "%  " + files.transfer.message
                : files.plan.error ? "检测失败"
                : files.plan.backend === "auto" ? "正在检测显卡…"
                : files.missing ? "缺少 " + files.plan.missing.length + " 个文件 · " + files.plan.size
                : "所需模型已就绪"
            ToolTip.visible: details.hovered && files.missing
            ToolTip.text: (files.plan.missing || []).join("\n")
            HoverHandler { id: details }
        }
        PillButton {
            id: download
            objectName: "downloadModels"
            visible: !files.installingTools && !files.installingRuntime && (files.missing || files.transfer.running)
            disabled: !files.transfer.running && files.busy
            glyph: files.transfer.running ? "pause" : "download"
            text: files.transfer.running ? "暂停" : "下载缺失模型"
            variant: "accent"
            h: 30; fontSize: 12; iconSize: 15; padX: 9
            onClicked: files.transfer.running ? bridge.toggleSetupDownload() : bridge.toggleModelDownload()
        }
    }
    Row {
        objectName: "cudaRuntimeRow"
        visible: !!files.plan.needsCudaRuntime || files.installingRuntime
        width: parent.width
        spacing: 8
        Text {
            anchors.verticalCenter: parent.verticalCenter
            width: parent.width - runtimeButton.width - 8
            text: files.installingRuntime ? "CUDA 运行库 · " + Math.floor(files.transfer.progress * 100) + "%"
                  : "缺少 CUDA 运行库 · " + (files.plan.cudaRuntimeSize || "")
            font.family: Theme.fontFamily
            font.pixelSize: 12
            color: Theme.textPrimary
            elide: Text.ElideRight
        }
        PillButton {
            id: runtimeButton
            objectName: "installCudaRuntime"
            disabled: !files.installingRuntime && (files.busy || files.transfer.running)
            glyph: files.installingRuntime ? "pause" : "download"
            text: files.installingRuntime ? "暂停" : "补齐运行库"
            variant: "accent"
            h: 30; fontSize: 12; iconSize: 15; padX: 9
            onClicked: bridge.toggleRuntimeDownload()
        }
    }
    Row {
        visible: !!files.plan.needsFFmpeg || !!files.plan.needsProbe || files.installingTools
        width: parent.width
        spacing: 8
        Text {
            anchors.verticalCenter: parent.verticalCenter
            width: parent.width - toolsButton.width - 8
            text: files.installingTools ? "媒体工具 · " + Math.floor(files.transfer.progress * 100) + "%"
                  : (files.plan.needsFFmpeg ? "缺少 FFmpeg" : "缺少 FFprobe（可选）") + " · " + files.plan.toolsSize
            font.family: Theme.fontFamily
            font.pixelSize: 12
            color: Theme.textPrimary
            elide: Text.ElideRight
        }
        PillButton {
            id: toolsButton
            objectName: "installTools"
            disabled: !files.installingTools && (files.busy || files.transfer.running)
            glyph: files.installingTools ? "pause" : "download"
            text: files.installingTools ? "暂停" : "补齐工具"
            variant: "accent"
            h: 30; fontSize: 12; iconSize: 15; padX: 9
            onClicked: bridge.toggleToolsDownload()
        }
    }
    Rectangle {
        visible: files.transfer.running
        width: parent.width; height: 3
        color: Theme.bgSubtle
        Rectangle { width: parent.width * files.transfer.progress; height: 3; color: Theme.accent }
    }
    Text {
        width: parent.width
        visible: !files.transfer.running && text.length > 0
        text: files.transfer.message || files.plan.error || bridge.engineStatus.error || ""
        color: Theme.accent
        font.family: Theme.fontFamily
        font.pixelSize: 12
        wrapMode: Text.Wrap
        textFormat: Text.PlainText
    }
}
