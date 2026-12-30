using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;
using Microsoft.Win32;

namespace AtomFlowUninstall
{
    public static class Uninstaller
    {
        [STAThread]
        public static int Main(string[] args)
        {
            bool silent = false;
            foreach (string a in args)
            {
                if (string.Equals(a, "/S", StringComparison.OrdinalIgnoreCase) || string.Equals(a, "/SILENT", StringComparison.OrdinalIgnoreCase)) silent = true;
            }
            string appDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
            string unins = Path.Combine(appDir, "Uninstall.exe");
            if (!silent)
            {
                DialogResult r = MessageBox.Show("卸载 AtomFlow？\r\n\r\n只移除 AtomFlow 程序文件与快捷方式；\r\n个人配置（config.json）、凭据（%USERPROFILE%\\.hf_assistant）、历史任务与本地计算结果将保留。",
                    "AtomFlow 卸载", MessageBoxButtons.YesNo, MessageBoxIcon.Question);
                if (r != DialogResult.Yes) return 0;
            }
            Process[] running = Process.GetProcessesByName("AtomFlow-Beta5");
            if (running.Length > 0)
            {
                if (!silent) MessageBox.Show("AtomFlow 正在运行，请先退出 AtomFlow 再卸载。", "AtomFlow 卸载", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return 1;
            }
            try
            {
                // Remove uninstall registration only if it points to this installation.
                using (RegistryKey k = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\AtomFlow-Beta5", true))
                {
                    if (k != null)
                    {
                        string loc = Convert.ToString(k.GetValue("InstallLocation") ?? "").TrimEnd(Path.DirectorySeparatorChar);
                        if (loc.Length == 0 || string.Equals(loc, appDir, StringComparison.OrdinalIgnoreCase))
                            Registry.CurrentUser.DeleteSubKeyTree(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\AtomFlow-Beta5", false);
                    }
                }
                RemoveShortcut(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), "AtomFlow Beta 5.0.lnk"), appDir);
                RemoveShortcut(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), "AtomFlow Beta 5.0.lnk"), appDir);

                string[] files = new string[] { "AtomFlow-Beta5.exe", "hf.ps1", "hf.cmd", "_hfssh.cs", "config.example.json", "VERSION", "LICENSE", "THIRD_PARTY_NOTICES.md", "README-BETA.txt",
                    "licenses/echarts-notice.txt", "licenses/echarts.txt", "licenses/element-plus.txt", "licenses/posh-ssh.txt", "licenses/vue.txt" };
                foreach (string f in files)
                {
                    try { string p = Path.Combine(appDir, f); if (File.Exists(p)) File.Delete(p); } catch { }
                }
                string[] dirs = new string[] { "_internal", "runtime" };
                foreach (string d in dirs)
                {
                    try { string p = Path.Combine(appDir, d); if (Directory.Exists(p)) Directory.Delete(p, true); } catch { }
                }
                try { Directory.Delete(Path.Combine(appDir, "licenses"), false); } catch { }
                // config.json and any user files are intentionally preserved; remove app dir only when empty.
                try { if (Directory.Exists(appDir) && Directory.GetFileSystemEntries(appDir).Length == 0) Directory.Delete(appDir, false); } catch { }

                // Self-delete after exit (config.json, if present, remains untouched).
                ProcessStartInfo psi = new ProcessStartInfo();
                psi.FileName = "cmd.exe";
                psi.Arguments = "/c ping 127.0.0.1 -n 2 >nul & del /f /q \"" + unins + "\" >nul 2>nul";
                psi.CreateNoWindow = true;
                psi.UseShellExecute = false;
                psi.WindowStyle = ProcessWindowStyle.Hidden;
                Process.Start(psi);
                return 0;
            }
            catch (Exception ex)
            {
                if (!silent) MessageBox.Show("卸载失败：" + ex.Message, "AtomFlow 卸载", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            }
        }

        private static void RemoveShortcut(string lnk, string appDir)
        {
            try
            {
                if (!File.Exists(lnk)) return;
                string target = "";
                try
                {
                    Type t = Type.GetTypeFromProgID("WScript.Shell");
                    if (t != null)
                    {
                        object sh = Activator.CreateInstance(t);
                        object sc = t.InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, sh, new object[] { lnk });
                        target = Convert.ToString(sc.GetType().InvokeMember("TargetPath", BindingFlags.GetProperty, null, sc, null) ?? "");
                    }
                }
                catch { }
                if (target.Length == 0 || target.StartsWith(appDir + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
                    File.Delete(lnk);
            }
            catch { }
        }
    }
}
