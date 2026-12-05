using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

class Installer : Form
{
    const string APP = "澎湃妙播";
    const string VER = "1.1.0";
    const string CABLE_URL = "https://vb-audio.com/Cable/";

    static readonly Color BG = Color.FromArgb(245, 245, 247);
    static readonly Color CARD = Color.White;
    static readonly Color LINE = Color.FromArgb(227, 227, 232);
    static readonly Color ON = Color.FromArgb(29, 29, 31);
    static readonly Color MUT = Color.FromArgb(110, 110, 115);
    static readonly Color FILL = Color.FromArgb(240, 240, 243);
    static readonly Color PRIM = Color.FromArgb(0, 113, 227);
    static readonly Color WARN = Color.FromArgb(255, 159, 10);
    static readonly Color OKC = Color.FromArgb(52, 199, 89);

    TextBox pathBox;
    Button installB, browseB, cableB, recheckB;
    Label status, cableState, cableHint;
    ProgressBar bar;
    CheckBox launchBox;
    bool cableOk;

    public Installer()
    {
        Text = APP + " 安装程序 " + VER;
        ClientSize = new Size(640, 520);
        StartPosition = FormStartPosition.CenterScreen;
        FormBorderStyle = FormBorderStyle.FixedSingle;
        MaximizeBox = false;
        BackColor = BG;
        Font = new Font("Microsoft YaHei UI", 9.5F);

        Label t = new Label();
        t.Text = APP;
        t.Font = new Font("Microsoft YaHei UI", 24F, FontStyle.Bold);
        t.ForeColor = ON;
        t.SetBounds(28, 24, 500, 46);
        Controls.Add(t);

        Label sub = new Label();
        sub.Text = "四台小米音箱 · 真 4.0 声道 · 版本 " + VER;
        sub.ForeColor = MUT;
        sub.Font = new Font("Microsoft YaHei UI", 9.5F);
        sub.SetBounds(32, 72, 500, 22);
        Controls.Add(sub);

        // 卡片一：虚拟声卡
        Panel c1 = Card(28, 108, 584, 132);
        Label h1 = new Label();
        h1.Text = "① 多声道虚拟声卡";
        h1.Font = new Font("Microsoft YaHei UI", 10.5F, FontStyle.Bold);
        h1.ForeColor = ON;
        h1.SetBounds(18, 14, 300, 24);
        c1.Controls.Add(h1);

        cableState = new Label();
        cableState.Text = "正在检测…";
        cableState.ForeColor = MUT;
        cableState.Font = new Font("Microsoft YaHei UI", 10F, FontStyle.Bold);
        cableState.SetBounds(18, 42, 540, 24);
        c1.Controls.Add(cableState);

        cableHint = new Label();
        cableHint.Text = "需要一张能被系统识别为 4 声道的虚拟线（VB-CABLE A+B 或 Hi-Fi Cable）。本程序不分发、不打包该驱动，请到官网自行安装。";
        cableHint.ForeColor = MUT;
        cableHint.SetBounds(18, 68, 540, 34);
        c1.Controls.Add(cableHint);

        cableB = Small("打开 VB-Audio 官网", 18, 100);
        cableB.Click += (s, e) => { try { Process.Start(CABLE_URL); } catch { } };
        c1.Controls.Add(cableB);

        recheckB = Small("重新检测", 172, 100);
        recheckB.Click += (s, e) => CheckCable();
        c1.Controls.Add(recheckB);
        Controls.Add(c1);

        // 卡片二：安装位置
        Panel c2 = Card(28, 252, 584, 104);
        Label h2 = new Label();
        h2.Text = "② 安装位置";
        h2.Font = new Font("Microsoft YaHei UI", 10.5F, FontStyle.Bold);
        h2.ForeColor = ON;
        h2.SetBounds(18, 14, 300, 24);
        c2.Controls.Add(h2);

        pathBox = new TextBox();
        pathBox.Text = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs\\" + APP);
        pathBox.BorderStyle = BorderStyle.FixedSingle;
        pathBox.BackColor = FILL;
        pathBox.ForeColor = ON;
        pathBox.SetBounds(18, 46, 460, 26);
        pathBox.Font = new Font("Microsoft YaHei UI", 9.5F);
        c2.Controls.Add(pathBox);

        browseB = Small("浏览…", 490, 45);
        browseB.Width = 76;
        browseB.Click += (s, e) =>
        {
            using (FolderBrowserDialog fd = new FolderBrowserDialog())
            {
                if (fd.ShowDialog() == DialogResult.OK) pathBox.Text = Path.Combine(fd.SelectedPath, APP);
            }
        };
        c2.Controls.Add(browseB);

        launchBox = new CheckBox();
        launchBox.Text = "安装完成后立即启动";
        launchBox.ForeColor = MUT;
        launchBox.Checked = true;
        launchBox.SetBounds(18, 74, 300, 22);
        c2.Controls.Add(launchBox);
        Controls.Add(c2);

        // 底部
        bar = new ProgressBar();
        bar.SetBounds(28, 372, 584, 6);
        bar.Style = ProgressBarStyle.Continuous;
        bar.Maximum = 100;
        Controls.Add(bar);

        status = new Label();
        status.Text = "准备就绪";
        status.ForeColor = MUT;
        status.SetBounds(28, 386, 584, 22);
        Controls.Add(status);

        installB = new Button();
        installB.Text = "开始安装";
        installB.Font = new Font("Microsoft YaHei UI", 10F, FontStyle.Bold);
        installB.FlatStyle = FlatStyle.Flat;
        installB.FlatAppearance.BorderSize = 0;
        installB.BackColor = PRIM;
        installB.ForeColor = Color.White;
        installB.SetBounds(28, 424, 300, 44);
        installB.Cursor = Cursors.Hand;
        installB.Click += (s, e) => DoInstall();
        Controls.Add(installB);

        Button quit = new Button();
        quit.Text = "退出";
        quit.FlatStyle = FlatStyle.Flat;
        quit.FlatAppearance.BorderSize = 1;
        quit.FlatAppearance.BorderColor = LINE;
        quit.BackColor = CARD;
        quit.ForeColor = ON;
        quit.SetBounds(340, 424, 120, 44);
        quit.Click += (s, e) => Close();
        Controls.Add(quit);

        Label foot = new Label();
        foot.Text = "非官方作品 · 与小米公司无关联 · 仅用于个人研究与自建音响系统";
        foot.ForeColor = Color.FromArgb(166, 166, 171);
        foot.Font = new Font("Microsoft YaHei UI", 8F);
        foot.SetBounds(28, 484, 584, 20);
        Controls.Add(foot);

        Load += (s, e) => { ThreadPool.QueueUserWorkItem(_ => CheckCable()); };
    }

    Button Small(string text, int x, int y)
    {
        Button b = new Button();
        b.Text = text;
        b.FlatStyle = FlatStyle.Flat;
        b.FlatAppearance.BorderSize = 1;
        b.FlatAppearance.BorderColor = LINE;
        b.BackColor = FILL;
        b.ForeColor = ON;
        b.Font = new Font("Microsoft YaHei UI", 9F);
        b.SetBounds(x, y, 146, 26);
        b.Cursor = Cursors.Hand;
        return b;
    }

    Panel Card(int x, int y, int w, int h)
    {
        Panel p = new Panel();
        p.SetBounds(x, y, w, h);
        p.BackColor = CARD;
        p.Paint += (s, e) =>
        {
            using (Pen pen = new Pen(LINE))
                e.Graphics.DrawRectangle(pen, 0, 0, p.Width - 1, p.Height - 1);
        };
        return p;
    }

    static bool CableInstalled()
    {
        try
        {
            using (RegistryKey k = Registry.LocalMachine.OpenSubKey(
                @"SYSTEM\CurrentControlSet\Control\Class\{4d36e96c-e325-11ce-bfc1-08002be10318}"))
            {
                if (k != null)
                    foreach (string n in k.GetSubKeyNames())
                        using (RegistryKey sk = k.OpenSubKey(n))
                        {
                            if (sk == null) continue;
                            string d = (sk.GetValue("DriverDesc") as string) ?? "";
                            if (d.ToUpperInvariant().Contains("CABLE") || d.ToUpperInvariant().Contains("VB-AUDIO"))
                                return true;
                        }
            }
        }
        catch { }
        return false;
    }

    void CheckCable()
    {
        cableOk = CableInstalled();
        BeginInvoke((MethodInvoker)(() =>
        {
            if (cableOk)
            {
                cableState.Text = "已检测到 VB-CABLE 音频设备";
                cableState.ForeColor = OKC;
                cableHint.Text = "在 Windows 声音设置里把这张卡的「播放」设为 4 声道 / 48 kHz，再在这里安装。";
                cableB.Enabled = false; recheckB.Enabled = true;
            }
            else
            {
                cableState.Text = "未检测到虚拟声卡";
                cableState.ForeColor = WARN;
                cableHint.Text = "先去官网装 VB-CABLE A+B（4 声道），装完重启一次再回来点「重新检测」。也可以先装本程序，装完再补驱动。";
                cableB.Enabled = true; recheckB.Enabled = true;
            }
        }));
    }

    void Step(string text, int pct)
    {
        BeginInvoke((MethodInvoker)(() => { status.Text = text; bar.Value = Math.Min(100, pct); }));
    }

    void DoInstall()
    {
        installB.Enabled = false;
        browseB.Enabled = false; pathBox.Enabled = false; launchBox.Enabled = false;
        string dir = pathBox.Text.Trim();
        ThreadPool.QueueUserWorkItem(_ =>
        {
            try
            {
                Step("准备目录…", 5);
                Directory.CreateDirectory(dir);

                Step("解压运行环境与程序…", 10);
                using (Stream st = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip"))
                {
                    if (st == null) throw new Exception("安装包内缺少 payload");
                    using (ZipArchive zip = new ZipArchive(st, ZipArchiveMode.Read))
                    {
                        int total = zip.Entries.Count, i = 0;
                        foreach (ZipArchiveEntry en in zip.Entries)
                        {
                            i++;
                            if (i % 60 == 0) Step("解压运行环境与程序… " + (i * 100 / total) + "%", 10 + i * 70 / Math.Max(1, total));
                            string dst = Path.Combine(dir, en.FullName);
                            if (string.IsNullOrEmpty(en.Name))
                            {
                                Directory.CreateDirectory(dst);
                                continue;
                            }
                            Directory.CreateDirectory(Path.GetDirectoryName(dst));
                            en.ExtractToFile(dst, true);
                        }
                    }
                }

                Step("清理旧的音频会话状态…", 84);
                foreach (string f in new string[] { "engine_last.log", "abr.log", "abr.err", "engine.pid", "stopall.flag" })
                {
                    try { File.Delete(Path.Combine(dir, "engine", f)); } catch { }
                }

                Step("创建快捷方式…", 90);
                string exe = Path.Combine(dir, APP + ".exe");
                CreateShortcut(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), APP + ".lnk"), exe, dir);
                string sm = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), APP);
                Directory.CreateDirectory(sm);
                CreateShortcut(Path.Combine(sm, APP + ".lnk"), exe, dir);

                Step("完成。", 100);
                BeginInvoke((MethodInvoker)(() =>
                {
                    installB.Text = "安装完成";
                    installB.BackColor = OKC;
                    status.Text = cableOk
                        ? "已装到 " + dir + " · 双击桌面「" + APP + "」启动"
                        : "已装到 " + dir + " · 还差虚拟声卡，装完 VB-CABLE 再启动";
                    if (launchBox.Checked && File.Exists(exe))
                    {
                        try { Process.Start(new ProcessStartInfo(exe) { WorkingDirectory = dir }); } catch { }
                    }
                }));
            }
            catch (Exception ex)
            {
                BeginInvoke((MethodInvoker)(() =>
                {
                    installB.Enabled = true; installB.Text = "重试安装";
                    browseB.Enabled = true; pathBox.Enabled = true;
                    status.Text = "安装失败：" + ex.Message;
                }));
            }
        });
    }

    static void CreateShortcut(string lnk, string target, string workdir)
    {
        try
        {
            Type t = Type.GetTypeFromProgID("WScript.Shell");
            object sh = Activator.CreateInstance(t);
            object sc = t.InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, sh, new object[] { lnk });
            sc.GetType().InvokeMember("TargetPath", BindingFlags.SetProperty, null, sc, new object[] { target });
            sc.GetType().InvokeMember("WorkingDirectory", BindingFlags.SetProperty, null, sc, new object[] { workdir });
            sc.GetType().InvokeMember("IconLocation", BindingFlags.SetProperty, null, sc, new object[] { Path.Combine(workdir, "icon.ico") });
            sc.GetType().InvokeMember("Save", BindingFlags.InvokeMethod, null, sc, null);
        }
        catch { }
    }

    [STAThread]
    static void Main()
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new Installer());
    }
}