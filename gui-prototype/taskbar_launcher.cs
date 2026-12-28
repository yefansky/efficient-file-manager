using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

class EfficientFileManager {
    [STAThread]
    static int Main() {
        var gui = Directory.GetParent(AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar)).FullName;
        try {
            var start = new ProcessStartInfo(Path.Combine(Environment.SystemDirectory, "cmd.exe"),
                "/d /c 高效文件管理器.bat") {
                WorkingDirectory = gui, UseShellExecute = false, CreateNoWindow = true
            };
            start.EnvironmentVariables["YAZI_GUI_NONINTERACTIVE"] = "1";
            using (var child = Process.Start(start)) {
                child.WaitForExit();
                if (child.ExitCode == 0) return 0;
                throw new Exception("启动检查未通过，请运行高效文件管理器.bat 查看详情。");
            }
        } catch (Exception e) {
            if (Environment.GetEnvironmentVariable("YAZI_GUI_CHECK_ONLY") != "1")
                MessageBox.Show(e.Message, "高效文件管理器");
            return 1;
        }
    }
}
