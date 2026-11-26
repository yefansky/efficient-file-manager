# 图形垂直原型（只读实验）

Windows 上使用本机 Python 3（含 Tkinter），无需安装其他依赖：

```powershell
python gui-prototype/app.py "G:\路径一" "G:\路径二"
```

省略路径时使用当前目录。左右分别选择目录，双击目录进入，双击文件打开只读阅读工作区，返回双栏保留面板位置；在列表键入开始定位，输入框支持上下切换匹配、Enter 打开、Esc 清除；Tab 切换两侧列表。路径框可输入路径后回车，上一级按钮返回。多个文件可打开为阅读标签，同一路径不重复打开。

这是早期实验，不写入用户文件、不提供保存或文件操作。只读预览支持 UTF-8 和带 BOM 的 UTF-16，二进制、其他编码及大于 2 MiB 的文件明确拒绝；不具备后续编辑器、持久化、预览分页、收藏和盘符卷名。输入法组合、中英文真实交互、屏幕缩放、权限与网络故障、用户试用未完成验证；当前 Python/Tk 路线尚非最终技术选型。原型没有连接 Yazi 核心及插件，不代表两者不可复用。

测试只在指定隔离目录建立和清理测试数据。运行：

```powershell
$env:PROTOTYPE_TEST_ROOT = 'G:\指定的空闲测试目录'
$env:PYTHONDONTWRITEBYTECODE = '1'
python gui-prototype/test_prototype.py
```
