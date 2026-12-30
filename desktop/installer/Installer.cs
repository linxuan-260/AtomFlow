using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Windows.Forms;
using Microsoft.Win32;
using System.Runtime.InteropServices;
using System.Threading;

namespace AtomFlowSetup
{
    public class InstallerForm : Form
    {
        private TextBox pathBox;
        private Button browseBtn;
        private Button installBtn;
        private Label statusLabel;
        private CheckBox launchBox;
        private bool silent;
        private string cliDir;

        public InstallerForm(bool silentMode, string dir)
        {
            silent = silentMode;
            cliDir = dir;
            InitUi();
        }

        private void InitUi()
        {
            Text = "AtomFlow " + Installer.AppVersion + " 安装程序";
            Font = new Font("Microsoft YaHei UI", 9F);
            ClientSize = new Size(580, 270);
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = Color.FromArgb(248, 250, 252);

            Label title = new Label();
            title.Text = "安装 AtomFlow 桌面版";
            title.Font = new Font("Microsoft YaHei UI", 14F, FontStyle.Bold);
            title.ForeColor = Color.FromArgb(15, 23, 42);
            title.SetBounds(24, 18, 520, 32);
            Controls.Add(title);

            Label desc = new Label();
            desc.Text = "独立运行环境（内置 Python 运行时与 SSH 组件）。不会安装或修改系统 Python、pip、Git，也不会更改 PATH 或影响 Anaconda。\r\n安装仅写入当前用户目录，不需要管理员权限；升级/卸载保留个人配置、凭据和历史数据。";
            desc.ForeColor = Color.FromArgb(71, 85, 105);
            desc.SetBounds(24, 56, 530, 48);
            Controls.Add(desc);

            Label pathLabel = new Label();
            pathLabel.Text = "安装目录：";
            pathLabel.SetBounds(24, 120, 80, 24);
            Controls.Add(pathLabel);

            pathBox = new TextBox();
            pathBox.SetBounds(102, 117, 370, 26);
            pathBox.Text = cliDir != null && cliDir.Length > 0 ? cliDir : Installer.DefaultDir;
            Controls.Add(pathBox);

            browseBtn = new Button();
            browseBtn.Text = "浏览…";
            browseBtn.SetBounds(480, 116, 74, 28);
            browseBtn.Click += delegate
            {
                using (FolderBrowserDialog dlg = new FolderBrowserDialog())
                {
                    dlg.Description = "选择 AtomFlow 安装目录";
                    dlg.SelectedPath = pathBox.Text;
                    if (dlg.ShowDialog() == DialogResult.OK) pathBox.Text = dlg.SelectedPath;
                }
            };
            Controls.Add(browseBtn);

            launchBox = new CheckBox();
            launchBox.Text = "安装完成后启动 AtomFlow";
            launchBox.Checked = true;
            launchBox.SetBounds(102, 154, 300, 24);
            Controls.Add(launchBox);

            statusLabel = new Label();
            statusLabel.Text = "准备就绪。";
            statusLabel.ForeColor = Color.FromArgb(71, 85, 105);
            statusLabel.SetBounds(24, 188, 530, 22);
            Controls.Add(statusLabel);

            installBtn = new Button();
            installBtn.Text = "安装 AtomFlow";
            installBtn.SetBounds(430, 222, 124, 32);
            installBtn.BackColor = Color.FromArgb(37, 99, 235);
            installBtn.ForeColor = Color.White;
            installBtn.FlatStyle = FlatStyle.Flat;
            installBtn.Click += delegate { DoInstallUi(); };
            Controls.Add(installBtn);
        }

        private void DoInstallUi()
        {
            string dir = pathBox.Text.Trim();
            if (dir.Length == 0)
            {
                MessageBox.Show(this, "请选择安装目录。", "AtomFlow 安装", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }
            installBtn.Enabled = false;
            browseBtn.Enabled = false;
            pathBox.Enabled = false;
            statusLabel.Text = "正在安装，请稍候…";
            Application.DoEvents();
            string err = Installer.Install(dir, delegate(string msg)
            {
                statusLabel.Text = msg;
                Application.DoEvents();
            });
            if (err != null)
            {
                statusLabel.Text = "安装失败。";
                installBtn.Enabled = true;
                browseBtn.Enabled = true;
                pathBox.Enabled = true;
                MessageBox.Show(this, "安装失败：" + err, "AtomFlow 安装", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return;
            }
            statusLabel.Text = "安装完成。";
            if (launchBox.Checked)
            {
                try { Process.Start(Path.Combine(dir, "AtomFlow-Beta5.exe")); } catch { }
            }
            MessageBox.Show(this, "AtomFlow 已安装完成。\r\n\r\n安装目录：" + dir + "\r\n请从桌面或开始菜单打开 AtomFlow，填写服务器信息并连接。",
                "AtomFlow 安装", MessageBoxButtons.OK, MessageBoxIcon.Information);
            Close();
        }
    }

    public static class Installer
    {
        public const string AppName = "AtomFlow";
        public const string AppVersion = "1.0.0-beta.5";
        public static string DefaultDir
        {
            get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "AtomFlow-Beta5"); }
        }

        [STAThread]
        public static int Main(string[] args)
        {
            bool silent = false;
            string dir = null;
            for (int i = 0; i < args.Length; i++)
            {
                string a = args[i] ?? "";
                if (a.Equals("/S", StringComparison.OrdinalIgnoreCase) || a.Equals("/SILENT", StringComparison.OrdinalIgnoreCase) || a.Equals("/VERYSILENT", StringComparison.OrdinalIgnoreCase)) silent = true;
                else if (a.StartsWith("/DIR=", StringComparison.OrdinalIgnoreCase)) dir = a.Substring(5).Trim('"');
            }
            if (dir == null || dir.Length == 0) dir = DefaultDir;
            try { dir = Path.GetFullPath(dir); }
            catch (Exception ex) { if (!silent) MessageBox.Show("安装目录无效：" + ex.Message); return 2; }

            if (silent)
            {
                string err = Install(dir, null);
                if (err != null) {
                    try { File.WriteAllText(Path.Combine(Path.GetTempPath(), "AtomFlowSetupError.log"), err); } catch { }
                    return 1;
                }
                return 0;
            }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new InstallerForm(false, dir));
            return 0;
        }

        public static string Install(string dir, Action<string> progress)
        {
            try
            {
                dir = Path.GetFullPath(dir).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
                string root = Path.GetPathRoot(dir);
                if (string.IsNullOrEmpty(dir) || dir == root.TrimEnd(Path.DirectorySeparatorChar)) return "不能安装到磁盘根目录。";
                // Refuse to install into a path that is clearly a system directory.
                string win = Environment.GetFolderPath(Environment.SpecialFolder.Windows);
                if (dir.StartsWith(win + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase)) return "不能安装到 Windows 系统目录。";

                Process[] running = Process.GetProcessesByName("AtomFlow-Beta5");
                if (running.Length > 0) return "AtomFlow 正在运行，请先退出 AtomFlow 后重试安装（未终止任何进程）。";

                if (progress != null) progress("正在创建安装目录…");
                Directory.CreateDirectory(dir);
                string payloadPath = Path.Combine(Path.GetTempPath(), "atomflow_setup_payload_" + Guid.NewGuid().ToString("N") + ".zip");
                try
                {
                    using (Stream res = Assembly.GetExecutingAssembly().GetManifestResourceStream("AtomFlow.Payload.zip"))
                    {
                        if (res == null) return "安装包缺少 Payload 资源。";
                        using (FileStream fs = File.Create(payloadPath)) res.CopyTo(fs);
                    }
                    if (progress != null) progress("正在解压程序文件…");
                    using (ZipArchive zip = ZipFile.OpenRead(payloadPath))
                    {
                        foreach (ZipArchiveEntry e in zip.Entries)
                        {
                            string name = (e.FullName ?? "").Replace('/', Path.DirectorySeparatorChar);
                            if (name.Length == 0) continue;
                            string dest = Path.GetFullPath(Path.Combine(dir, name));
                            if (!dest.StartsWith(dir + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase)) return "安装包路径越界。";
                            if (e.FullName.EndsWith("/")) { Directory.CreateDirectory(dest); continue; }
                            Directory.CreateDirectory(Path.GetDirectoryName(dest));
                            using (Stream s = e.Open()) using (FileStream o = new FileStream(dest, FileMode.Create, FileAccess.Write)) s.CopyTo(o);
                        }
                    }
                }
                finally
                {
                    try { if (File.Exists(payloadPath)) File.Delete(payloadPath); } catch { }
                }
                // First-run placeholder config.json only; never overwrite an existing user config.
                string cfg = Path.Combine(dir, "config.json");
                string example = Path.Combine(dir, "config.example.json");
                if (!File.Exists(cfg) && File.Exists(example)) File.Copy(example, cfg, false);

                if (progress != null) progress("正在创建快捷方式…");
                string exe = Path.Combine(dir, "AtomFlow-Beta5.exe");
                try
                {
                    string desktop = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), "AtomFlow Beta 5.0.lnk");
                    string programs = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), "AtomFlow Beta 5.0.lnk");
                    CreateShortcut(desktop, exe, dir, exe, "AtomFlow — 通用科研计算任务管理");
                    CreateShortcut(programs, exe, dir, exe, "AtomFlow — 通用科研计算任务管理");
                }
                catch (Exception ex)
                {
                    if (progress != null) progress("快捷方式创建失败（不影响程序文件）：" + ex.Message);
                }

                if (progress != null) progress("正在注册卸载信息…");
                try { RegisterUninstall(dir, exe); } catch { }
                return null;
            }
            catch (Exception ex) { return ex.Message; }
        }

        private static void CreateShortcut(string lnk, string target, string workdir, string icon, string desc)
        {
            Type t = Type.GetTypeFromProgID("WScript.Shell");
            if (t == null) return;
            object sh = Activator.CreateInstance(t);
            object sc = t.InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, sh, new object[] { lnk });
            Type sct = sc.GetType();
            sct.InvokeMember("TargetPath", BindingFlags.SetProperty, null, sc, new object[] { target });
            sct.InvokeMember("WorkingDirectory", BindingFlags.SetProperty, null, sc, new object[] { workdir });
            sct.InvokeMember("IconLocation", BindingFlags.SetProperty, null, sc, new object[] { icon + ",0" });
            sct.InvokeMember("Description", BindingFlags.SetProperty, null, sc, new object[] { desc });
            sct.InvokeMember("Save", BindingFlags.InvokeMethod, null, sc, null);
        }

        private static void RegisterUninstall(string dir, string exe)
        {
            string unins = Path.Combine(dir, "Uninstall.exe");
            using (RegistryKey k = Registry.CurrentUser.CreateSubKey(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\AtomFlow-Beta5"))
            {
                if (k == null) return;
                k.SetValue("DisplayName", "AtomFlow " + AppVersion);
                k.SetValue("DisplayVersion", AppVersion);
                k.SetValue("Publisher", "AtomFlow");
                k.SetValue("InstallLocation", dir);
                k.SetValue("DisplayIcon", exe + ",0");
                k.SetValue("UninstallString", "\"" + unins + "\"");
                k.SetValue("QuietUninstallString", "\"" + unins + "\" /S");
                k.SetValue("NoModify", 1, RegistryValueKind.DWord);
                k.SetValue("NoRepair", 1, RegistryValueKind.DWord);
            }
        }
    }
}
