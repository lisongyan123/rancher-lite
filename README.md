# Rancher Lite

最新版 Cluster Explorer 的前端和后端位于 `cluster-explorer/`。

- `clusters.html`：集群管理页面、批量导入和连接、环境切换。
- `cluster_manager.py`：本地 Web 服务、kubeconfig 处理和 Steve 会话管理。
- `build.ps1`：用 PyInstaller 打包 Windows EXE。
- `Rancher-Lite-Diagnose.ps1`（仓库根目录）：独立验签诊断脚本。

构建环境需要 Python，并安装 Flask、Waitress、PyInstaller。进入 cluster-explorer 目录运行 build.ps1。运行时将 steve.exe 和 kubectl.exe 放在生成的 Rancher-Lite.exe 同目录。

legacy-explorer 和 direct-workbench 含先前提交的旧版源码。
