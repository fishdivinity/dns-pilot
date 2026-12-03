"""主窗口的三个页面：账号、批量迁移、解析管理。

每页是一个 QWidget，自己管控件与渲染；窗口（cloud_dns_manager.MainWindow）
负责调度网络动作、维护全局状态（账号、已登录的 provider、迁移计划）。
"""
