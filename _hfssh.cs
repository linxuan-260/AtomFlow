using System;
using System.IO;
using System.Security.Cryptography;
using System.Threading;
using System.Net;
using System.Net.Sockets;
using Renci.SshNet;
using Renci.SshNet.Common;
using Renci.SshNet.Sftp;

// SSH.NET 主机密钥校验：全部同步在 C# 回调里完成（SSH.NET 事件在后台线程触发，不能用 PowerShell ScriptBlock）
// 默认 CanTrust = false；只有指纹与期望值一致才置 true。
public static class HfSsh
{
    public static string Fp(byte[] key)
    {
        using (var sha = SHA256.Create())
        {
            var h = sha.ComputeHash(key);
            return BitConverter.ToString(h).Replace("-", ":");
        }
    }

    private static bool Verify(byte[] key, string expect, out string fp)
    {
        fp = Fp(key);
        return expect != null && string.Equals(fp, expect, StringComparison.OrdinalIgnoreCase);
    }

    // 首次探测：拿到指纹交回 PowerShell，由用户核对（此处不决定信任）
    public static string Probe(string host, int port, string user, string pwd)
    {
        string fp = null;
        var ci = new ConnectionInfo(host, port, user, new PasswordAuthenticationMethod(user, pwd));
        using (var c = new SshClient(ci))
        {
            c.HostKeyReceived += delegate(object s, HostKeyEventArgs e)
            {
                if (fp == null) fp = Fp(e.HostKey);
                e.CanTrust = true;
            };
            c.Connect();
            c.Disconnect();
        }
        return fp;
    }

    public static string Run(string host, int port, string user, string pwd, string expect, string cmd)
    {
        var ci = new ConnectionInfo(host, port, user, new PasswordAuthenticationMethod(user, pwd));
        using (var c = new SshClient(ci))
        {
            string fp = null;
            bool ok = false;
            c.HostKeyReceived += delegate(object s, HostKeyEventArgs e)
            {
                ok = Verify(e.HostKey, expect, out fp);
                e.CanTrust = ok;
            };
            try { c.Connect(); }
            catch (Exception ex) { return "HOSTKEY_OR_CONN_ERR|" + (fp == null ? "no-fp" : fp) + "|" + ex.Message; }
            if (!ok) return "HOSTKEY_MISMATCH|" + fp;
            var r = c.RunCommand(cmd);
            return "OK|" + r.ExitStatus + "|" + r.Result + r.Error;
        }
    }

    public static bool Upload(string host, int port, string user, string pwd, string expect, string local, string remote)
    {
        return Upload(host, port, user, pwd, expect, local, remote, true);
    }

    public static bool Upload(string host, int port, string user, string pwd, string expect, string local, string remote, bool overwrite)
    {
        var ci = new ConnectionInfo(host, port, user, new PasswordAuthenticationMethod(user, pwd));
        using (var c = new SftpClient(ci))
        {
            bool ok = false;
            c.HostKeyReceived += delegate(object s, HostKeyEventArgs e)
            {
                string fp;
                ok = Verify(e.HostKey, expect, out fp);
                e.CanTrust = ok;
            };
            c.Connect();
            if (!ok) { c.Disconnect(); return false; }
            try
            {
                if (!overwrite && c.Exists(remote)) { try { c.Disconnect(); } catch { } return false; }
                using (var fs = File.OpenRead(local)) { c.UploadFile(fs, remote, overwrite); }
            }
            finally { try { c.Disconnect(); } catch { } }
            return true;
        }
    }

    public static bool Download(string host, int port, string user, string pwd, string expect, string remote, string local)
    {
        var ci = new ConnectionInfo(host, port, user, new PasswordAuthenticationMethod(user, pwd));
        using (var c = new SftpClient(ci))
        {
            bool ok = false;
            c.HostKeyReceived += delegate(object s, HostKeyEventArgs e)
            {
                string fp;
                ok = Verify(e.HostKey, expect, out fp);
                e.CanTrust = ok;
            };
            c.Connect();
            if (!ok) { c.Disconnect(); return false; }
            using (var fs = File.Create(local)) { c.DownloadFile(remote, fs); }
            c.Disconnect();
            return true;
        }
    }

    // 不需要密码的回调线程测试：在非 PowerShell 线程上验证指纹判据
    public static string SelfTest()
    {
        byte[] key = new byte[64];
        for (int i = 0; i < key.Length; i++) key[i] = (byte)i;
        string fp = Fp(key);
        string res = "NO_RUN";
        var t = new Thread(delegate()
        {
            string f1, f2;
            bool b1 = Verify(key, fp, out f1);          // 一致 -> true
            bool b2 = Verify(key, "00:11:22", out f2);  // 不一致 -> false
            res = (b1 && !b2) ? ("THREAD_OK " + f1) : "THREAD_FAIL";
        });
        t.Start();
        t.Join();
        return res;
    }

    // ================= 跳板机（ProxyJump：在跳板机上建立本地端口转发） =================
    private static uint FreeLocalPort()
    {
        var l = new TcpListener(IPAddress.Loopback, 0);
        l.Start();
        int p = ((IPEndPoint)l.LocalEndpoint).Port;
        l.Stop();
        return (uint)p;
    }

    private static void CloseQuiet(SshClient c)
    {
        try { if (c != null) c.Disconnect(); } catch { }
    }

    // 首次探测（经跳板机）：不信任任何主机密钥，返回 "OK|<jumpFp>|<targetFp>"；失败抛出异常
    public static string ProbeJump(string host, int port, string user, string pwd,
                                   string jHost, int jPort, string jUser, string jPwd)
    {
        string jfp = null;
        var jci = new ConnectionInfo(jHost, jPort, jUser, new PasswordAuthenticationMethod(jUser, jPwd));
        using (var jc = new SshClient(jci))
        {
            jc.HostKeyReceived += delegate(object s, HostKeyEventArgs e)
            {
                if (jfp == null) jfp = Fp(e.HostKey);
                e.CanTrust = true;
            };
            jc.Connect();
            var fport = new ForwardedPortLocal("127.0.0.1", FreeLocalPort(), host, (uint)port);
            jc.AddForwardedPort(fport);
            fport.Start();
            try
            {
                string tfp = null;
                var tci = new ConnectionInfo("127.0.0.1", (int)fport.BoundPort, user, new PasswordAuthenticationMethod(user, pwd));
                using (var tc = new SshClient(tci))
                {
                    tc.HostKeyReceived += delegate(object s, HostKeyEventArgs e)
                    {
                        if (tfp == null) tfp = Fp(e.HostKey);
                        e.CanTrust = true;
                    };
                    tc.Connect();
                    tc.Disconnect();
                }
                if (tfp == null) throw new Exception("未能获取目标主机指纹");
                return "OK|" + jfp + "|" + tfp;
            }
            finally { try { fport.Stop(); } catch { } }
        }
    }

    // 经跳板机执行命令：分别校验跳板机指纹与目标主机指纹
    public static string RunJump(string host, int port, string user, string pwd, string expect,
                                 string jHost, int jPort, string jUser, string jPwd, string jExpect, string cmd)
    {
        string jfp = null;
        bool jok = false;
        var jci = new ConnectionInfo(jHost, jPort, jUser, new PasswordAuthenticationMethod(jUser, jPwd));
        var jc = new SshClient(jci);
        jc.HostKeyReceived += delegate(object s, HostKeyEventArgs e)
        {
            string f;
            jok = Verify(e.HostKey, jExpect, out f);
            if (jfp == null) jfp = f;
            e.CanTrust = jok;
        };
        try
        {
            try { jc.Connect(); }
            catch (Exception ex) { CloseQuiet(jc); return "HOSTKEY_OR_CONN_ERR|" + (jfp == null ? "jump" : jfp) + "|" + ex.Message; }
            if (!jok) { CloseQuiet(jc); return "JUMP_HOSTKEY_MISMATCH|" + jfp; }
            var fport = new ForwardedPortLocal("127.0.0.1", FreeLocalPort(), host, (uint)port);
            jc.AddForwardedPort(fport);
            fport.Start();
            try
            {
                string fp = null; bool ok = false;
                var tci = new ConnectionInfo("127.0.0.1", (int)fport.BoundPort, user, new PasswordAuthenticationMethod(user, pwd));
                using (var tc = new SshClient(tci))
                {
                    tc.HostKeyReceived += delegate(object s, HostKeyEventArgs e)
                    {
                        string f;
                        ok = Verify(e.HostKey, expect, out f);
                        if (fp == null) fp = f;
                        e.CanTrust = ok;
                    };
                    try { tc.Connect(); }
                    catch (Exception ex) { return "HOSTKEY_OR_CONN_ERR|" + (fp == null ? "no-fp" : fp) + "|" + ex.Message; }
                    if (!ok) return "HOSTKEY_MISMATCH|" + fp;
                    var r = tc.RunCommand(cmd);
                    return "OK|" + r.ExitStatus + "|" + r.Result + r.Error;
                }
            }
            finally { try { fport.Stop(); } catch { } }
        }
        finally { CloseQuiet(jc); }
    }

    public static bool UploadJump(string host, int port, string user, string pwd, string expect,
                                  string jHost, int jPort, string jUser, string jPwd, string jExpect,
                                  string local, string remote)
    {
        return UploadJump(host, port, user, pwd, expect, jHost, jPort, jUser, jPwd, jExpect, local, remote, true);
    }

    public static bool UploadJump(string host, int port, string user, string pwd, string expect,
                                  string jHost, int jPort, string jUser, string jPwd, string jExpect,
                                  string local, string remote, bool overwrite)
    {
        string jfp = null; bool jok = false;
        var jci = new ConnectionInfo(jHost, jPort, jUser, new PasswordAuthenticationMethod(jUser, jPwd));
        using (var jc = new SshClient(jci))
        {
            jc.HostKeyReceived += delegate(object s, HostKeyEventArgs e)
            {
                string f; jok = Verify(e.HostKey, jExpect, out f);
                if (jfp == null) jfp = f;
                e.CanTrust = jok;
            };
            try { jc.Connect(); } catch { return false; }
            if (!jok) return false;
            var fport = new ForwardedPortLocal("127.0.0.1", FreeLocalPort(), host, (uint)port);
            jc.AddForwardedPort(fport);
            fport.Start();
            try
            {
                bool ok = false;
                var tci = new ConnectionInfo("127.0.0.1", (int)fport.BoundPort, user, new PasswordAuthenticationMethod(user, pwd));
                using (var sc = new SftpClient(tci))
                {
                    sc.HostKeyReceived += delegate(object s, HostKeyEventArgs e)
                    {
                        string f; ok = Verify(e.HostKey, expect, out f);
                        e.CanTrust = ok;
                    };
                    try { sc.Connect(); } catch { return false; }
                    if (!ok) { try { sc.Disconnect(); } catch { } return false; }
                    try
                    {
                        if (!overwrite && sc.Exists(remote)) { try { sc.Disconnect(); } catch { } return false; }
                        using (var fs = File.OpenRead(local)) { sc.UploadFile(fs, remote, overwrite); }
                    }
                    finally { try { sc.Disconnect(); } catch { } }
                    return true;
                }
            }
            catch { return false; }
            finally { try { fport.Stop(); } catch { } }
        }
    }

    public static bool DownloadJump(string host, int port, string user, string pwd, string expect,
                                    string jHost, int jPort, string jUser, string jPwd, string jExpect,
                                    string remote, string local)
    {
        string jfp = null; bool jok = false;
        var jci = new ConnectionInfo(jHost, jPort, jUser, new PasswordAuthenticationMethod(jUser, jPwd));
        using (var jc = new SshClient(jci))
        {
            jc.HostKeyReceived += delegate(object s, HostKeyEventArgs e)
            {
                string f; jok = Verify(e.HostKey, jExpect, out f);
                if (jfp == null) jfp = f;
                e.CanTrust = jok;
            };
            try { jc.Connect(); } catch { return false; }
            if (!jok) return false;
            var fport = new ForwardedPortLocal("127.0.0.1", FreeLocalPort(), host, (uint)port);
            jc.AddForwardedPort(fport);
            fport.Start();
            try
            {
                bool ok = false;
                var tci = new ConnectionInfo("127.0.0.1", (int)fport.BoundPort, user, new PasswordAuthenticationMethod(user, pwd));
                using (var sc = new SftpClient(tci))
                {
                    sc.HostKeyReceived += delegate(object s, HostKeyEventArgs e)
                    {
                        string f; ok = Verify(e.HostKey, expect, out f);
                        e.CanTrust = ok;
                    };
                    try { sc.Connect(); } catch { return false; }
                    if (!ok) { try { sc.Disconnect(); } catch { } return false; }
                    using (var fs = File.Create(local)) { sc.DownloadFile(remote, fs); }
                    sc.Disconnect();
                    return true;
                }
            }
            catch { return false; }
            finally { try { fport.Stop(); } catch { } }
        }
    }


    // ================= SFTP 远程文件浏览器（只读列表） =================
    private static string SafeName(string name)
    {
        return (name ?? "").Replace("|", "_").Replace("\r", "").Replace("\n", "");
    }

    private static string FmtEntry(ISftpFile f)
    {
        string t = f.IsDirectory ? "D" : (f.IsSymbolicLink ? "L" : "F");
        long size = 0; try { size = f.Length; } catch { }
        string mt = ""; try { mt = f.LastWriteTimeUtc.ToString("o"); } catch { }
        string nm = SafeName(f.Name);
        return t + "|" + size + "|" + mt + "|" + nm;
    }

    private static string SftpListCore(SftpClient c, string remotePath)
    {
        try
        {
            var sb = new System.Text.StringBuilder();
            var attr = c.GetAttributes(remotePath);
            if (attr.IsSymbolicLink) return "ERR|Symbolic link";
            if (!attr.IsDirectory)
            {
                string nm = remotePath.TrimEnd('/');
                int k = nm.LastIndexOf('/');
                if (k >= 0) nm = nm.Substring(k + 1);
                long sz = 0; try { sz = attr.Size; } catch { }
                string mt = ""; try { mt = attr.LastWriteTimeUtc.ToString("o"); } catch { }
                sb.Append("S|" + sz + "|" + mt + "|" + SafeName(nm) + "\n");
                return sb.ToString();
            }
            foreach (var f in c.ListDirectory(remotePath))
            {
                if (f.Name.Contains("\n") || f.Name.Contains("\r")) continue;
                if (f.Name == "." || f.Name == "..") continue;
                sb.Append(FmtEntry(f) + "\n");
            }
            return sb.ToString();
        }
        catch (Exception ex) { return "ERR|" + ex.Message.Replace("\n", " "); }
    }

    // Only the dedicated files_browse process enables this read-only pipe.
    public static bool BrowsePipe = false;

    private static string ListOrServe(SftpClient c, string remotePath)
    {
        if (!BrowsePipe) return SftpListCore(c, remotePath);
        var utf8 = System.Text.Encoding.UTF8;
        string request;
        while ((request = Console.ReadLine()) != null)
        {
            string path = utf8.GetString(Convert.FromBase64String(request));
            if (path.Length == 0) path = c.WorkingDirectory;
            string result = SftpListCore(c, path);
            if (result.StartsWith("ERR|") && !c.IsConnected) return "";
            Console.WriteLine("@@LIST@@" + Convert.ToBase64String(utf8.GetBytes(path))
                + ":" + Convert.ToBase64String(utf8.GetBytes(result)));
            Console.Out.Flush();
        }
        return "";
    }

    public static string ListFiles(string host, int port, string user, string pwd, string expect, string remotePath)
    {
        var ci = new ConnectionInfo(host, port, user, new PasswordAuthenticationMethod(user, pwd));
        using (var c = new SftpClient(ci))
        {
            bool ok = false;
            c.HostKeyReceived += delegate(object s, HostKeyEventArgs e)
            {
                string fp; ok = Verify(e.HostKey, expect, out fp);
                e.CanTrust = ok;
            };
            try { c.Connect(); } catch (Exception ex) { return "ERR|" + ex.Message; }
            if (!ok) { try { c.Disconnect(); } catch { } return "ERR|HOSTKEY_MISMATCH"; }
            try { return ListOrServe(c, remotePath); }
            finally { try { c.Disconnect(); } catch { } }
        }
    }

    public static string ListFilesJump(string host, int port, string user, string pwd, string expect,
                                       string jHost, int jPort, string jUser, string jPwd, string jExpect,
                                       string remotePath)
    {
        string jfp = null; bool jok = false;
        var jci = new ConnectionInfo(jHost, jPort, jUser, new PasswordAuthenticationMethod(jUser, jPwd));
        using (var jc = new SshClient(jci))
        {
            jc.HostKeyReceived += delegate(object s, HostKeyEventArgs e)
            {
                string f; jok = Verify(e.HostKey, jExpect, out f);
                if (jfp == null) jfp = f;
                e.CanTrust = jok;
            };
            try { jc.Connect(); } catch (Exception ex) { return "ERR|" + ex.Message; }
            if (!jok) return "ERR|JUMP_HOSTKEY_MISMATCH";
            var fport = new ForwardedPortLocal("127.0.0.1", FreeLocalPort(), host, (uint)port);
            jc.AddForwardedPort(fport);
            fport.Start();
            try
            {
                bool ok = false;
                var tci = new ConnectionInfo("127.0.0.1", (int)fport.BoundPort, user, new PasswordAuthenticationMethod(user, pwd));
                using (var sc = new SftpClient(tci))
                {
                    sc.HostKeyReceived += delegate(object s, HostKeyEventArgs e)
                    {
                        string f; ok = Verify(e.HostKey, expect, out f);
                        e.CanTrust = ok;
                    };
                    try { sc.Connect(); } catch (Exception ex) { return "ERR|" + ex.Message; }
                    if (!ok) { try { sc.Disconnect(); } catch { } return "ERR|HOSTKEY_MISMATCH"; }
                    try { return ListOrServe(sc, remotePath); }
                    finally { try { sc.Disconnect(); } catch { } }
                }
            }
            catch (Exception ex) { return "ERR|" + ex.Message; }
            finally { try { fport.Stop(); } catch { } }
        }
    }

}
